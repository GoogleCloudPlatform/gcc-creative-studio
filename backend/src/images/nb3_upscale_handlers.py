# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
"""NB3 Clean Upscale 1-14 batch handlers and legacy upscale mapping."""

from __future__ import annotations

import asyncio
import base64
import binascii
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import io
import time
from typing import TYPE_CHECKING, Any
import uuid

from fastapi import HTTPException
from PIL import Image as PILImage, ImageOps, UnidentifiedImageError

from src.common import base_dto as bd
from src.common.schema import media_item_model as mm
from src.common.storage_service import GcsService
from src.config.config_service import config_service
from src.database import WorkerDatabase
from src.galleries import revision_lineage as rl
from src.images import nb3_validation as nv
from src.images.dto import clean_upscale_dto as cud
from src.images.nano_banana_3_adapter import NanoBanana3Adapter
from src.images.nb3_generation_handlers import (
    MAX_INLINE_IMAGE_BYTES,
    _check_img_bounds,
    _has_img_alpha,
    create_placeholders,
    extract_mime_str,
    fail_rows,
    gcs_get_bytes,
    inherit_folder_if_same_ws,
    inspect_image_header,
    req_active_item,
    resolve_nb3_model_location,
    run_worker_coro,
    to_media_response,
    upload_bytes_and_thumb,
)
from src.images.repository.media_item_repository import MediaRepository
from src.lineage.lineage_builder import ExplicitPrimarySpec
from src.lineage.lineage_service import record_lineage_safely
from src.lineage.schema import item_lineage_model as ilm
from src.users.user_model import UserModel
from src.workspaces import generation_workspace as gw

if TYPE_CHECKING:
    from src.images.imagen_service import ImagenService


@dataclass(frozen=True, slots=True)
class _UpscaleInputSpec:
    data: bytes
    mime_type: str
    width: int
    height: int
    has_alpha: bool
    source_asset_id: int | None = None
    media_item_id: int | None = None
    media_index: int = 0
    original_gcs_uri: str | None = None
    titles: list[str] | None = None
    descriptions: list[str] | None = None


MAX_UPSCALE_BATCH_BYTES = 180 * 1024 * 1024

_PRESET_ASPECT_RATIOS: tuple[tuple[bd.AspectRatioEnum, float], ...] = tuple(
    (
        enum_val,
        float(enum_val.value.split(":")[0])
        / float(enum_val.value.split(":")[1]),
    )
    for enum_val in bd.AspectRatioEnum
    if ":" in enum_val.value
)


def _deduce_aspect_ratio(width: int, height: int) -> bd.AspectRatioEnum:
    """Matches pixel dimensions to a preset AspectRatioEnum within 2%."""
    if width <= 0 or height <= 0:
        return bd.AspectRatioEnum.OTHER
    actual = width / height
    closest_enum, closest_val = min(
        _PRESET_ASPECT_RATIOS,
        key=lambda item: abs(item[1] - actual) / item[1],
    )
    if abs(actual - closest_val) / closest_val > 0.02:
        return bd.AspectRatioEnum.OTHER
    return closest_enum


def _pick_slide_text(values: list[str] | None, idx: int) -> list[str] | None:
    """Selects the metadata entry matching slide idx for single-image output."""
    if not values:
        return values
    if 0 <= idx < len(values):
        return [values[idx]]
    return [values[0]]


def decode_b64_bounded(raw: str) -> bytes:
    """Decodes base64 image payload while enforcing strict 50MB byte limit."""
    txt = raw.strip()
    if txt.startswith("data:") and ";base64," in txt:
        txt = txt.split(";base64,", 1)[1]
    if not txt:
        raise ValueError("Empty base64 image data.")
    if len(txt) > MAX_INLINE_IMAGE_BYTES * 4 // 3 + 1024:
        raise ValueError("Base64 image exceeds 50MB limit.")
    try:
        data = base64.b64decode(txt, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("Invalid base64 image data.") from exc
    if len(data) > MAX_INLINE_IMAGE_BYTES:
        raise ValueError("Decoded image exceeds 50MB limit.")
    return data


def normalize_to_png(
    raw: bytes, *, max_bytes: int | None = MAX_INLINE_IMAGE_BYTES
) -> tuple[bytes, str, int, int, bool]:
    """Bounds-checks header before EXIF-normalizing and encoding PNG."""
    if max_bytes is not None and len(raw) > max_bytes:
        mb = max_bytes // (1024 * 1024)
        raise ValueError(f"Image payload exceeds {mb}MB limit.")
    try:
        with PILImage.open(io.BytesIO(raw)) as img:
            _check_img_bounds(*img.size)
            norm = ImageOps.exif_transpose(img)
            _check_img_bounds(*norm.size)
            alpha = _has_img_alpha(norm)
            buf = io.BytesIO()
            norm.convert("RGBA" if alpha else "RGB").save(buf, format="PNG")
            return buf.getvalue(), "image/png", norm.width, norm.height, alpha
    except (
        UnidentifiedImageError,
        OSError,
        PILImage.DecompressionBombError,
    ) as exc:
        raise ValueError(f"Invalid image bytes: {exc}") from exc


def decode_and_normalize_png(
    raw_b64: str,
) -> tuple[bytes, str, int, int, bool]:
    """Decodes bounded base64 upload bytes and normalizes them to PNG."""
    return normalize_to_png(decode_b64_bounded(raw_b64))


async def req_active_sa(repo: Any, aid: int, label: str = "Source asset"):
    sa = await repo.get_by_id(aid)
    if not sa or gw.is_asset_deleted(sa):
        raise HTTPException(404, detail=f"{label} {aid} not found.")
    return sa


def _prepare_upscale_png(raw_out: bytes) -> tuple[bytes, bool]:
    _, _, out_a, fmt = inspect_image_header(raw_out, max_bytes=None)
    if fmt == "PNG":
        return raw_out, out_a
    norm, _, _, _, norm_a = normalize_to_png(raw_out, max_bytes=None)
    return norm, norm_a


def _validate_upscale_spec(
    sp: _UpscaleInputSpec,
    target_res: nv.UpscaleTier,
    batch_bytes: int,
) -> int:
    next_bytes = batch_bytes + len(sp.data)
    if next_bytes > MAX_UPSCALE_BATCH_BYTES:
        raise HTTPException(
            400, detail="Clean upscale batch exceeds 180MB aggregate limit."
        )
    nv.validate_upscale_input_bounds(sp.width, sp.height)
    if nv.is_downscale_or_noop(sp.width, sp.height, target_res):
        raise ValueError(
            f"Image ({sp.width}x{sp.height}) is already at or above "
            f"{target_res}; downscaling is skipped."
        )
    nv.estimate_upscale_dimensions(sp.width, sp.height, target_res)
    return next_bytes


def _make_nb3_adapter() -> NanoBanana3Adapter:
    return NanoBanana3Adapter(
        project_id=config_service.PROJECT_ID,
        model_id=config_service.NANO_BANANA_3_MODEL_ID,
        location=config_service.NANO_BANANA_3_LOCATION,
    )


async def upscale_bytes_via_nb3(
    gcs: GcsService,
    raw_bytes: bytes,
    mime_type: str,
    factor: nv.LegacyUpscaleFactor,
    adapter: NanoBanana3Adapter | None = None,
) -> tuple[bytes, str, str]:
    """Maps legacy x2/x3/x4 upscale factor to NB3 tier with bounds checks."""
    _ = mime_type
    norm, mime, w, h, _ = await asyncio.to_thread(normalize_to_png, raw_bytes)
    nv.validate_upscale_input_bounds(w, h)
    tier = nv.map_legacy_upscale_factor_to_tier(w, h, factor)
    if nv.is_downscale_or_noop(w, h, tier):
        raise ValueError(
            f"Image ({w}x{h}) is already at or above {tier}; skipping downscale."
        )
    outs = await (adapter or _make_nb3_adapter()).upscale_images(
        [(norm, mime)], target_resolution=tier, output_mime_type="image/png"
    )
    out_bytes, _ = outs[0]
    out_png, _ = await asyncio.to_thread(_prepare_upscale_png, out_bytes)
    uri, _ = await asyncio.to_thread(
        upload_bytes_and_thumb,
        gcs,
        out_png,
        "upscaled_images",
        ".png",
        "image/png",
        False,
    )
    return out_png, "image/png", uri


async def start_clean_upscale_job(
    service: ImagenService,
    request_dto: cud.CleanUpscaleDto,
    user: UserModel,
    executor: ThreadPoolExecutor,
) -> cud.CleanUpscaleResponseDto:
    """Validates 1-14 inputs and queues independent Clean Upscale rows."""
    total_inputs = (
        len(request_dto.media_item_ids)
        + len(request_dto.source_media_items)
        + len(request_dto.source_asset_ids)
        + len(request_dto.inline_images_base64)
    )
    if not 1 <= total_inputs <= 14:
        raise HTTPException(
            400, detail="Clean upscale requires between 1 and 14 images."
        )
    db = service.media_repo.db
    auth_m = (
        list(request_dto.media_item_ids)
        + [link.media_item_id for link in request_dto.source_media_items]
        + (
            [request_dto.parent_media_item_id]
            if request_dto.parent_media_item_id
            else []
        )
    )
    await gw.ensure_can_reference_inputs(
        db,
        user,
        media_item_ids=auth_m,
        source_asset_ids=request_dto.source_asset_ids,
    )
    ctx = await gw.resolve_generation_context(
        db,
        request_dto.workspace_id,
        user,
        requested_folder_id=request_dto.folder_id,
    )
    specs: list[_UpscaleInputSpec] = []
    batch_bytes = 0
    parent_it = (
        await gw.get_active_media_item(
            service.media_repo, request_dto.parent_media_item_id
        )
        if request_dto.parent_media_item_id
        else None
    )
    media_targets: list[tuple[int, int]] = [
        (mid, 0) for mid in request_dto.media_item_ids
    ] + [
        (link.media_item_id, link.media_index)
        for link in request_dto.source_media_items
    ]
    for mid, m_idx in media_targets:
        it = await req_active_item(service.media_repo, mid)
        if not it.gcs_uris:
            raise HTTPException(
                400, detail=f"Media item {mid} has no source image URI."
            )
        if not extract_mime_str(it.mime_type, "").lower().startswith("image/"):
            raise HTTPException(
                400, detail=f"Media item {mid} must be an image."
            )
        if m_idx < 0 or m_idx >= len(it.gcs_uris):
            raise HTTPException(
                400,
                detail=(
                    f"Media index {m_idx} out of range for media item {mid}."
                ),
            )
        parent_it = parent_it or it
        orig_uri = it.gcs_uris[m_idx]
        raw = await asyncio.to_thread(
            gcs_get_bytes,
            service.gcs_service,
            orig_uri,
            f"media item {mid}",
        )
        if batch_bytes + len(raw) > MAX_UPSCALE_BATCH_BYTES:
            raise HTTPException(
                400, detail="Clean upscale batch exceeds 180MB aggregate limit."
            )
        sp = _UpscaleInputSpec(
            *(await asyncio.to_thread(normalize_to_png, raw, max_bytes=None)),
            media_item_id=mid,
            media_index=m_idx,
            original_gcs_uri=orig_uri,
            titles=_pick_slide_text(it.titles, m_idx),
            descriptions=_pick_slide_text(it.descriptions, m_idx),
        )
        batch_bytes = _validate_upscale_spec(
            sp, request_dto.target_resolution, batch_bytes
        )
        specs.append(sp)
    for aid in request_dto.source_asset_ids:
        sa = await req_active_sa(service.source_asset_repo, aid)
        if not sa.gcs_uri:
            raise HTTPException(
                400, detail=f"Source asset {aid} has no GCS URI."
            )
        if not extract_mime_str(sa.mime_type, "").lower().startswith("image/"):
            raise HTTPException(
                400, detail=f"Source asset {aid} must be an image."
            )
        raw = await asyncio.to_thread(
            gcs_get_bytes,
            service.gcs_service,
            sa.gcs_uri,
            f"source asset {aid}",
        )
        if batch_bytes + len(raw) > MAX_UPSCALE_BATCH_BYTES:
            raise HTTPException(
                400, detail="Clean upscale batch exceeds 180MB aggregate limit."
            )
        titles = sa.titles or (
            [sa.original_filename] if sa.original_filename else None
        )
        sp = _UpscaleInputSpec(
            *(await asyncio.to_thread(normalize_to_png, raw, max_bytes=None)),
            source_asset_id=aid,
            original_gcs_uri=sa.gcs_uri,
            titles=titles,
            descriptions=sa.descriptions,
        )
        batch_bytes = _validate_upscale_spec(
            sp, request_dto.target_resolution, batch_bytes
        )
        specs.append(sp)
    for b64_img in request_dto.inline_images_base64:
        sp = _UpscaleInputSpec(
            *(await asyncio.to_thread(decode_and_normalize_png, b64_img))
        )
        batch_bytes = _validate_upscale_spec(
            sp, request_dto.target_resolution, batch_bytes
        )
        specs.append(sp)

    single = len(specs) == 1
    single_media_parent = (
        specs[0].media_item_id
        if single and specs[0].media_item_id is not None
        else None
    )
    explicit_parent = request_dto.parent_media_item_id or single_media_parent
    lin = await rl.resolve_revision_lineage(
        db,
        user,
        ctx.output_workspace_id,
        explicit_parent_id=explicit_parent if single else None,
        requested_folder_id=request_dto.folder_id,
        resolved_folder_id=ctx.resolved_folder_id,
    )
    fid = inherit_folder_if_same_ws(
        request_dto.folder_id,
        rl.effective_revision_folder(
            request_dto.folder_id, ctx.resolved_folder_id, lin
        ),
        ctx.output_workspace_id,
        parent_it,
    )
    batch_id = uuid.uuid4().hex
    common = {
        "mime_type": bd.MimeTypeEnum.IMAGE_PNG,
        "model": bd.GenerationModelEnum.GEMINI_NANO_BANANA_3,
        "original_prompt": f"Clean Upscale ({request_dto.target_resolution})",
        "resolution": request_dto.target_resolution,
        "batch_id": batch_id,
    }
    per_row = [
        {
            "aspect_ratio": _deduce_aspect_ratio(sp.width, sp.height),
            "original_gcs_uris": (
                [sp.original_gcs_uri] if sp.original_gcs_uri else []
            ),
            "has_alpha": sp.has_alpha,
            "titles": sp.titles,
            "descriptions": sp.descriptions,
            "source_assets": (
                [
                    mm.SourceAssetLink(
                        asset_id=sp.source_asset_id, role=mm.AssetRoleEnum.INPUT
                    )
                ]
                if sp.source_asset_id is not None
                else None
            ),
            "source_media_items": (
                [
                    mm.SourceMediaItemLink(
                        media_item_id=sp.media_item_id,
                        media_index=sp.media_index,
                        role=mm.AssetRoleEnum.INPUT,
                    )
                ]
                if sp.media_item_id is not None
                else None
            ),
        }
        for sp in specs
    ]
    created = await create_placeholders(
        service.media_repo,
        ctx=ctx,
        user=user,
        folder_id=fid,
        lin=lin,
        single=single,
        common=common,
        per_row=per_row,
    )
    executor.submit(
        _process_clean_upscale_in_background,
        media_item_ids=[r.id for r in created if r.id is not None],
        specs=specs,
        target_resolution=request_dto.target_resolution,
        workspace_id=ctx.output_workspace_id,
    )
    return cud.CleanUpscaleResponseDto(
        batch_id=batch_id, items=[to_media_response(r) for r in created]
    )


async def _execute_clean_upscale_batch(
    media_item_ids: list[int],
    specs: list[_UpscaleInputSpec],
    target_resolution: nv.UpscaleTier,
    workspace_id: int,
    db_factory: Any,
    check_repo: MediaRepository | None = None,
) -> None:
    gcs, adapter, t0 = GcsService(), _make_nb3_adapter(), time.monotonic()
    nb3_model, nb3_location = resolve_nb3_model_location(adapter)
    active = list(zip(media_item_ids, specs, strict=True))

    async def _fail_with_fresh_or_check(ids: list[int], exc: Exception) -> None:
        if check_repo is not None:
            await fail_rows(
                check_repo,
                ids,
                exc,
                model_name=nb3_model,
                location=nb3_location,
            )
        else:
            async with db_factory() as err_db:
                await fail_rows(
                    MediaRepository(err_db),
                    ids,
                    exc,
                    model_name=nb3_model,
                    location=nb3_location,
                )

    if not active:
        return
    try:
        outs = await adapter.upscale_images(
            [(sp.data, sp.mime_type) for _, sp in active],
            target_resolution=target_resolution,
            output_mime_type="image/png",
        )
    except Exception as exc:
        await _fail_with_fresh_or_check([mid for mid, _ in active], exc)
        return

    for (mid, sp), (out_b, _) in zip(active, outs, strict=True):
        try:
            norm, out_a = await asyncio.to_thread(_prepare_upscale_png, out_b)
            uri, thumb = await asyncio.to_thread(
                upload_bytes_and_thumb,
                gcs,
                norm,
                "upscaled_images",
                ".png",
                "image/png",
            )
            sa = (
                [
                    mm.SourceAssetLink(
                        asset_id=sp.source_asset_id,
                        role=mm.AssetRoleEnum.INPUT,
                    ).model_dump()
                ]
                if sp.source_asset_id is not None
                else None
            )
            mi = (
                [
                    mm.SourceMediaItemLink(
                        media_item_id=sp.media_item_id,
                        media_index=sp.media_index,
                        role=mm.AssetRoleEnum.INPUT,
                    ).model_dump()
                ]
                if sp.media_item_id is not None
                else None
            )
            async with db_factory() as row_db:
                row_repo = MediaRepository(row_db)
                upd = await row_repo.update(
                    mid,
                    {
                        "status": mm.JobStatusEnum.COMPLETED,
                        "gcs_uris": [uri],
                        "original_gcs_uris": (
                            [sp.original_gcs_uri] if sp.original_gcs_uri else []
                        ),
                        "thumbnail_uris": [thumb],
                        "generation_time": time.monotonic() - t0,
                        "has_alpha": out_a,
                        "source_assets": sa,
                        "source_media_items": mi,
                    },
                )
                if upd is not None:
                    p_type = (
                        ilm.LineageItemTypeEnum.MEDIA_ITEM
                        if sp.media_item_id is not None
                        else ilm.LineageItemTypeEnum.SOURCE_ASSET
                    )
                    p_id = (
                        sp.media_item_id
                        if sp.media_item_id is not None
                        else sp.source_asset_id
                    )
                    primary = (
                        ExplicitPrimarySpec(
                            p_type,
                            p_id,
                            sp.media_index,
                            ilm.LineageRoleEnum.UPSCALE_SOURCE.value,
                            f"Clean Upscale ({target_resolution})",
                        )
                        if p_id is not None
                        else None
                    )
                    await record_lineage_safely(
                        row_repo.db,
                        workspace_id=workspace_id,
                        child_type=ilm.LineageItemTypeEnum.MEDIA_ITEM,
                        child_id=mid,
                        child_mime_type=bd.MimeTypeEnum.IMAGE_PNG,
                        source_assets=sa,
                        source_media_items=mi,
                        explicit_primary=primary,
                    )
        except Exception as exc:
            await _fail_with_fresh_or_check([mid], exc)


def _process_clean_upscale_in_background(
    media_item_ids: list[int],
    specs: list[_UpscaleInputSpec],
    target_resolution: nv.UpscaleTier,
    workspace_id: int,
) -> None:
    """Executes single-batch NB3 upscale for 1-14 items."""

    async def _run() -> None:
        async with WorkerDatabase() as db_factory:
            await _execute_clean_upscale_batch(
                media_item_ids,
                specs,
                target_resolution,
                workspace_id,
                db_factory,
            )

    run_worker_coro(_run)
