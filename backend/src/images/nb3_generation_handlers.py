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
"""NB3 generation orchestration, input loading, and shared helpers."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from enum import Enum
import inspect
import io
import logging
import time
from typing import TYPE_CHECKING, Any
import uuid

from fastapi import HTTPException
from PIL import Image as PILImage, UnidentifiedImageError

from src.brand_guidelines.repository.brand_guideline_repository import (
    BrandGuidelineRepository,
)
from src.common import base_dto as bd
from src.common.media_utils import generate_image_thumbnail_from_gcs
from src.common.schema import media_item_model as mm
from src.common.secret_redaction import install_secret_redaction
from src.common.storage_service import GcsService
from src.common.vertex_error_utils import format_vertex_model_error
from src.config.config_service import config_service
from src.database import WorkerDatabase
from src.galleries import revision_lineage as rl
from src.galleries.dto.gallery_response_dto import MediaItemResponse
from src.images import nb3_validation as nv
from src.images.dto.create_imagen_dto import CreateImagenDto
from src.images.nano_banana_3_adapter import (
    NanoBanana3Adapter,
    NanoBanana3ApiError,
    scrub_auth_secrets,
)
from src.images.repository.media_item_repository import MediaRepository
from src.lineage.lineage_service import record_lineage_safely
from src.lineage.schema.item_lineage_model import LineageItemTypeEnum
from src.multimodal.gemini_service import (
    GeminiService,
    PromptTargetEnum,
    build_gemini_image_prompt,
)
from src.source_assets.repository.source_asset_repository import (
    SourceAssetRepository,
)
from src.users.user_model import UserModel
from src.workspaces import generation_workspace as gw

if TYPE_CHECKING:
    from src.images.imagen_service import ImagenService

logger = install_secret_redaction(logging.getLogger(__name__))
MAX_INLINE_IMAGE_BYTES = 50 * 1024 * 1024
_PASSTHROUGH_FIELDS = {
    "output_format",
    "thinking_level",
    "ultra_high_reference_detail",
    "image_search",
    "url_context",
    "style",
    "lighting",
    "color_and_tone",
    "composition",
    "add_watermark",
    "negative_prompt",
    "google_search",
    "resolution",
    "titles",
    "descriptions",
}
_GEN_KW_FIELDS = {
    "thinking_level",
    "google_search",
    "image_search",
    "url_context",
    "ultra_high_reference_detail",
}


def _check_img_bounds(w: int, h: int) -> None:
    if w <= 0 or h <= 0:
        raise ValueError("Image width and height must be positive.")
    if w * h > nv.UPSAMPLE_MAX_PIXELS or max(w, h) > nv.UPSAMPLE_MAX_SIDE:
        raise ValueError("Image dimensions exceed 67.1MP / 16384px limit.")


def _has_img_alpha(img: PILImage.Image) -> bool:
    return (
        img.mode in ("RGBA", "LA", "PA", "RGBa", "La")
        or "transparency" in img.info
    )


def extract_mime_str(mime: Any, default: str = "image/png") -> str:
    """Safely extracts string MIME value from an Enum or string attribute."""
    return mime.value if isinstance(mime, Enum) else str(mime or default)


def inspect_image_header(
    raw: bytes, *, max_bytes: int | None = MAX_INLINE_IMAGE_BYTES
) -> tuple[int, int, bool, str]:
    """Reads image dimensions and alpha header without decoding pixels."""
    if max_bytes is not None and len(raw) > max_bytes:
        mb = max_bytes // (1024 * 1024)
        raise ValueError(f"Image payload exceeds {mb}MB limit.")
    try:
        with PILImage.open(io.BytesIO(raw)) as img:
            _check_img_bounds(*img.size)
            return (
                img.width,
                img.height,
                _has_img_alpha(img),
                str(img.format or "").upper(),
            )
    except (
        UnidentifiedImageError,
        OSError,
        PILImage.DecompressionBombError,
    ) as exc:
        raise ValueError(f"Invalid image bytes: {exc}") from exc


def to_media_response(
    item: mm.MediaItemModel, batch: list[MediaItemResponse] | None = None
) -> MediaItemResponse:
    return MediaItemResponse(
        **item.model_dump(),
        presigned_urls=[],
        presigned_thumbnail_urls=[],
        batch_items=batch,
    )


def _make_nb3_adapter() -> NanoBanana3Adapter:
    return NanoBanana3Adapter(
        project_id=config_service.PROJECT_ID,
        model_id=config_service.NANO_BANANA_3_MODEL_ID,
        location=config_service.NANO_BANANA_3_LOCATION,
    )


def upload_bytes_and_thumb(
    gcs: GcsService,
    data: bytes,
    folder: str,
    ext: str,
    mime: str,
    thumb: bool = True,
) -> tuple[str, str]:
    blob = f"{folder}/{uuid.uuid4().hex}{ext}"
    uri = gcs.upload_bytes_to_gcs(data, blob, mime)
    if not uri:
        raise RuntimeError(f"Failed to upload {blob} to GCS.")
    return uri, (
        (generate_image_thumbnail_from_gcs(gcs, uri) if thumb else None) or uri
    )


def gcs_get_bytes(gcs: GcsService, uri: str, label: str) -> bytes:
    raw = gcs.download_bytes_from_gcs(uri)
    if not raw:
        raise ValueError(f"Failed to download {label} from GCS.")
    return raw


def inherit_folder_if_same_ws(
    req: int | None, eff: int | None, ws: int, parent: mm.MediaItemModel | None
) -> int | None:
    if req is None and eff is None and parent and parent.workspace_id == ws:
        return parent.folder_id
    return eff


def run_worker_coro(coro_fn: Callable[[], Awaitable[None]]) -> None:
    loop = asyncio.new_event_loop()
    try:
        asyncio.set_event_loop(loop)
        loop.run_until_complete(coro_fn())
    except Exception:
        logger.error("Unhandled NB3 worker failure.", exc_info=True)
        raise
    finally:
        asyncio.set_event_loop(None)
        loop.close()


async def maybe_rollback(db: Any) -> None:
    """Safely rolls back a sync/async session inside error cleanup."""
    try:
        rb = db.rollback()
        if inspect.isawaitable(rb):
            await rb
    except Exception:
        logger.warning("Session rollback failed during cleanup.", exc_info=True)


def resolve_nb3_model_location(
    adapter: NanoBanana3Adapter | None = None,
) -> tuple[str, str]:
    """Resolves Vertex model ID and location for NB3 error attribution."""
    raw_model = getattr(adapter, "model_id", None) if adapter else None
    model_name = (
        raw_model.strip()
        if isinstance(raw_model, str) and raw_model.strip()
        else bd.resolve_nano_banana_3_vertex_model(
            config_service.NANO_BANANA_3_MODEL_ID
        )
    )
    raw_loc = getattr(adapter, "location", None) if adapter else None
    location = (
        raw_loc.strip()
        if isinstance(raw_loc, str) and raw_loc.strip()
        else (config_service.NANO_BANANA_3_LOCATION or "global").strip()
        or "global"
    )
    return model_name, location


def format_nb3_vertex_error(
    exc: Exception,
    *,
    model_name: str | None = None,
    location: str | None = None,
) -> str | None:
    """Formats Vertex 403/404 model errors and redacts auth secrets."""
    default_model, default_loc = resolve_nb3_model_location()
    eff_model = (
        model_name.strip()
        if isinstance(model_name, str) and model_name.strip()
        else default_model
    )
    eff_loc = (
        location.strip()
        if isinstance(location, str) and location.strip()
        else default_loc
    )
    friendly = format_vertex_model_error(
        exc,
        model_name=eff_model,
        location=eff_loc,
    )
    if (
        friendly is None
        and isinstance(exc, NanoBanana3ApiError)
        and exc.status_code in (403, 404)
    ):
        friendly = format_vertex_model_error(
            RuntimeError({"code": exc.status_code, "message": exc.message}),
            model_name=eff_model,
            location=eff_loc,
        )
    if friendly is None:
        return None
    return scrub_auth_secrets(friendly)[:1000]


async def fail_rows(
    repo: MediaRepository,
    ids: list[int],
    exc: Exception,
    *,
    model_name: str | None = None,
    location: str | None = None,
) -> None:
    friendly = format_nb3_vertex_error(
        exc,
        model_name=model_name,
        location=location,
    )
    raw = (
        friendly
        if friendly is not None
        else (exc.message if isinstance(exc, NanoBanana3ApiError) else str(exc))
    )
    clean_msg = scrub_auth_secrets(raw)[:1000]
    logger.error(
        "NB3 worker failed for items %s: %s", ids, clean_msg, exc_info=exc
    )
    await maybe_rollback(repo.db)
    payload = {"status": mm.JobStatusEnum.FAILED, "error_message": clean_msg}
    for mid in ids:
        await repo.update(mid, payload)


async def req_active_item(
    repo: MediaRepository, mid: int, label: str = "Media item"
) -> mm.MediaItemModel:
    item = await gw.get_active_media_item(repo, mid)
    if item is None:
        raise HTTPException(404, detail=f"{label} {mid} not found.")
    return item


async def create_placeholders(
    repo: MediaRepository,
    *,
    ctx: gw.GenerationContext,
    user: UserModel,
    folder_id: int | None,
    lin: rl.RevisionLineage,
    single: bool,
    common: dict[str, Any],
    per_row: list[dict[str, Any]],
) -> list[mm.MediaItemModel]:
    base = {
        "workspace_id": ctx.output_workspace_id,
        "folder_id": folder_id,
        "revision_root_id": lin.revision_root_id if single else None,
        "revision_parent_id": lin.revision_parent_id if single else None,
        "revision_number": lin.revision_number if single else 1,
        "user_email": user.email,
        "user_id": user.id,
        "status": mm.JobStatusEnum.PROCESSING,
        "num_media": 1,
        "gcs_uris": [],
        **common,
    }
    return [
        await repo.create(mm.MediaItemModel(**base, **extra))
        for extra in per_row
    ]


def _compose_nb3_prompt(dto: CreateImagenDto, rewritten: str) -> str:
    parts = [rewritten]
    if not dto.enhance_prompt:
        mods = [
            f"{lbl}: {val.value if isinstance(val, Enum) else str(val)}"
            for lbl, val in (
                ("Style", dto.style),
                ("Lighting", dto.lighting),
                ("Color and tone", dto.color_and_tone),
                ("Composition", dto.composition),
            )
            if val
        ]
        if mods:
            parts.append("Visual modifiers — " + "; ".join(mods) + ".")
    neg = (dto.negative_prompt or "").strip()
    if neg:
        parts.append(f"Avoid: {neg}")
    return "\n".join(parts)


async def validate_nb3_request(
    service: ImagenService, dto: CreateImagenDto
) -> mm.MediaItemModel | None:
    if dto.external_url:
        raise HTTPException(
            400,
            detail="External video URLs are not supported with Nano Banana 3.",
        )
    if dto.parent_media_item_id is not None:
        return await req_active_item(
            service.media_repo, dto.parent_media_item_id, "Parent media item"
        )
    return None


async def start_nb3_generation_job(
    service: ImagenService,
    request_dto: CreateImagenDto,
    user: UserModel,
    executor: ThreadPoolExecutor,
    *,
    ctx: gw.GenerationContext | None = None,
    lineage: rl.RevisionLineage | None = None,
    effective_folder_id: int | None = None,
    folder_parent: mm.MediaItemModel | None = None,
    validated: bool = False,
) -> MediaItemResponse:
    """Validates NB3 inputs, creates independent rows, and queues work."""
    db = service.media_repo.db
    parent_id = request_dto.parent_media_item_id
    if ctx is None:
        m_ids, a_ids = service._collect_imagen_input_ids(request_dto)
        await gw.ensure_can_reference_inputs(
            db, user, media_item_ids=m_ids, source_asset_ids=a_ids
        )
        ctx = await gw.resolve_generation_context(
            db,
            request_dto.workspace_id,
            user,
            requested_folder_id=request_dto.folder_id,
            context_workspace_id=request_dto.context_workspace_id,
        )
    if not validated:
        folder_parent = await validate_nb3_request(service, request_dto)

    count = max(1, request_dto.number_of_media)
    batch_id = uuid.uuid4().hex if count > 1 else None
    if lineage is None:
        lineage = await rl.resolve_revision_lineage(
            db,
            user,
            ctx.output_workspace_id,
            explicit_parent_id=parent_id if count == 1 else None,
            source_media_items=(
                request_dto.source_media_items if count == 1 else None
            ),
            requested_folder_id=request_dto.folder_id,
            resolved_folder_id=ctx.resolved_folder_id,
        )
        effective_folder_id = rl.effective_revision_folder(
            request_dto.folder_id, ctx.resolved_folder_id, lineage
        )
    folder_id = inherit_folder_if_same_ws(
        request_dto.folder_id,
        effective_folder_id,
        ctx.output_workspace_id,
        folder_parent,
    )
    out_mime = (
        bd.MimeTypeEnum.IMAGE_JPEG
        if request_dto.output_format == "image/jpeg"
        else bd.MimeTypeEnum.IMAGE_PNG
    )
    common = {
        **request_dto.model_dump(include=_PASSTHROUGH_FIELDS),
        "mime_type": out_mime,
        "model": request_dto.generation_model,
        "original_prompt": request_dto.prompt,
        "aspect_ratio": request_dto.aspect_ratio,
        "comment": request_dto.file_name,
        "batch_id": batch_id,
        "background_mode": request_dto.background,
        "output_format": request_dto.output_format,
        "has_alpha": request_dto.background == "TRANSPARENT",
    }
    created = await create_placeholders(
        service.media_repo,
        ctx=ctx,
        user=user,
        folder_id=folder_id,
        lin=lineage,
        single=count == 1,
        common=common,
        per_row=[{} for _ in range(count)],
    )
    w_dto = request_dto.model_copy(
        update={
            "workspace_id": ctx.output_workspace_id,
            "context_workspace_id": ctx.brand_workspace_id,
        }
    )
    executor.submit(
        _process_nb3_generation_in_background,
        media_item_ids=[c.id for c in created if c.id is not None],
        request_dto=w_dto,
        current_user=user,
    )
    resps = [to_media_response(c) for c in created]
    return to_media_response(created[0], resps if len(resps) > 1 else None)


def _process_nb3_generation_in_background(
    media_item_ids: list[int],
    request_dto: CreateImagenDto,
    current_user: UserModel,
) -> None:
    """Executes NB3 generation requests independently per batch row."""

    async def _run() -> None:
        async with WorkerDatabase() as db_factory:
            gcs = GcsService()
            adapter = _make_nb3_adapter()
            async with db_factory() as prep_db:
                prep_repo = MediaRepository(prep_db)
                auth = gw.WorkerReferenceAuthorizer(
                    prep_db,
                    request_dto.workspace_id,
                    context_workspace_id=request_dto.context_workspace_id,
                    user=current_user,
                )
                try:
                    prep = await _prepare_nb3_inputs(
                        request_dto,
                        prep_repo,
                        SourceAssetRepository(prep_db),
                        gcs,
                        GeminiService(
                            brand_guideline_repo=BrandGuidelineRepository(
                                prep_db
                            )
                        ),
                        auth,
                    )
                except Exception as exc:
                    await fail_rows(
                        prep_repo,
                        media_item_ids,
                        exc,
                        model_name=config_service.GEMINI_MODEL_ID,
                        location="global",
                    )
                    return
            await _dispatch_nb3_rows(
                media_item_ids,
                request_dto,
                prep,
                gcs,
                adapter,
                media_repo=None,
                db_factory=db_factory,
            )

    run_worker_coro(_run)


async def _load_sa(
    repo: SourceAssetRepository,
    gcs: GcsService,
    auth: gw.WorkerReferenceAuthorizer,
    aid: int,
    lbl: str,
) -> tuple[bytes, str]:
    sa = await repo.get_by_id(aid)
    if (
        not sa
        or gw.is_asset_deleted(sa)
        or not await auth.is_allowed(sa, allow_system_scope=True)
    ):
        raise ValueError(f"{lbl} {aid} not found or not accessible.")
    if not sa.gcs_uri:
        raise ValueError(f"{lbl} {aid} has no GCS URI.")
    raw = await asyncio.to_thread(
        gcs_get_bytes, gcs, sa.gcs_uri, f"{lbl} {aid}"
    )
    return raw, extract_mime_str(sa.mime_type)


async def _load_media_bytes(
    repo: MediaRepository,
    gcs: GcsService,
    auth: gw.WorkerReferenceAuthorizer,
    mid: int,
    idx: int,
    lbl: str,
) -> tuple[mm.MediaItemModel, bytes, str]:
    it = await gw.get_active_media_item(repo, mid)
    if (
        not it
        or not await auth.is_allowed(it)
        or not it.gcs_uris
        or not (0 <= idx < len(it.gcs_uris))
    ):
        raise ValueError(f"{lbl} {mid} index {idx} missing or not accessible.")
    raw = await asyncio.to_thread(
        gcs_get_bytes, gcs, it.gcs_uris[idx], f"{lbl} {mid}"
    )
    return it, raw, extract_mime_str(it.mime_type)


async def _collect_worker_inputs(
    dto: CreateImagenDto,
    m_repo: MediaRepository,
    sa_repo: SourceAssetRepository,
    gcs: GcsService,
    auth: gw.WorkerReferenceAuthorizer,
) -> dict[str, Any]:
    ref_img, ref_vid, sa_links, mi_links = [], [], [], []
    for aid in dto.source_asset_ids or []:
        raw, mime = await _load_sa(sa_repo, gcs, auth, aid, "Source asset")
        (ref_vid if mime.lower().startswith("video/") else ref_img).append(
            (raw, mime)
        )
        sa_links.append(
            mm.SourceAssetLink(asset_id=aid, role=mm.AssetRoleEnum.INPUT)
        )
    for lk in dto.source_media_items or []:
        _, raw, mime = await _load_media_bytes(
            m_repo, gcs, auth, lk.media_item_id, lk.media_index, "Media item"
        )
        (ref_vid if mime.lower().startswith("video/") else ref_img).append(
            (raw, mime)
        )
        mi_links.append(lk)
    if dto.reference_video is not None:
        rv, r_idx = dto.reference_video, dto.reference_video.index or 0
        if rv.type == "media_item":
            _, v_raw, v_mime = await _load_media_bytes(
                m_repo, gcs, auth, rv.id, r_idx, "Reference video media"
            )
            ref_vid.append((v_raw, v_mime or "video/mp4"))
            mi_links.append(
                mm.SourceMediaItemLink(
                    media_item_id=rv.id,
                    media_index=r_idx,
                    role=mm.AssetRoleEnum.VIDEO_REFERENCE,
                )
            )
        else:
            v_raw, v_mime = await _load_sa(
                sa_repo, gcs, auth, rv.id, "Reference video asset"
            )
            ref_vid.append((v_raw, v_mime))
            sa_links.append(
                mm.SourceAssetLink(
                    asset_id=rv.id, role=mm.AssetRoleEnum.VIDEO_REFERENCE
                )
            )

    return {
        "ref_images": ref_img,
        "ref_videos": ref_vid,
        "sa_links": sa_links,
        "mi_links": mi_links,
    }


def _persist_nb3_outputs_sync(
    gcs: GcsService,
    res: Any,
    bg: str | None,
) -> tuple[list[str], list[str], bool]:
    uris, thumbs, alpha = [], [], bg == "TRANSPARENT"
    for out_img in res.images:
        _, _, img_alpha, _ = inspect_image_header(out_img.data, max_bytes=None)
        alpha = alpha or img_alpha
        ext = ".jpg" if out_img.mime_type == "image/jpeg" else ".png"
        u, t = upload_bytes_and_thumb(
            gcs, out_img.data, "generated_images", ext, out_img.mime_type
        )
        uris.append(u)
        thumbs.append(t)
    if not uris:
        snippet = "; ".join(
            t.strip()
            for t in (res.text_parts or [])
            if isinstance(t, str) and t.strip()
        )[:200]
        raise ValueError(
            f"NB3 returned no output images.{f' {snippet}' if snippet else ''}"
        )
    return uris, thumbs, alpha


async def _prepare_nb3_inputs(
    request_dto: CreateImagenDto,
    media_repo: MediaRepository,
    sa_repo: SourceAssetRepository,
    gcs: GcsService,
    gemini: GeminiService,
    auth: gw.WorkerReferenceAuthorizer,
) -> dict[str, Any]:
    t0 = time.monotonic()
    raw_user_prompt = request_dto.prompt
    inputs = await _collect_worker_inputs(
        request_dto, media_repo, sa_repo, gcs, auth
    )
    if request_dto.enhance_prompt:
        rewritten = await gemini.enhance_prompt_from_dto(
            dto=request_dto, target_type=PromptTargetEnum.IMAGE
        )
    elif request_dto.use_brand_guidelines:
        rewritten = await gemini.apply_brand_guidelines_to_dto(request_dto)
    else:
        rewritten = request_dto.prompt
    composed_prompt = _compose_nb3_prompt(request_dto, rewritten)
    effective_prompt = build_gemini_image_prompt(
        composed_prompt,
        has_reference_images=bool(inputs["ref_images"]),
        preserve_reference_text=True,
    )
    out_mime = request_dto.output_format or "image/png"
    gen_kw = {
        **request_dto.model_dump(include=_GEN_KW_FIELDS),
        "prompt": effective_prompt,
        "reference_images": inputs["ref_images"] or None,
        "reference_videos": inputs["ref_videos"] or None,
        "aspect_ratio": request_dto.aspect_ratio.value,
        "image_size": request_dto.resolution,
        "background": request_dto.background,
        "output_mime_type": (
            "image/jpeg" if out_mime == "image/jpeg" else "image/png"
        ),
    }
    return {
        "t0": t0,
        "inputs": inputs,
        "gen_kw": gen_kw,
        "prompt": composed_prompt,
        "bg": request_dto.background,
        "out_mime": out_mime,
        "raw_user_prompt": raw_user_prompt,
    }


async def _finalize_nb3_row(
    mid: int,
    row_repo: MediaRepository,
    request_dto: CreateImagenDto,
    prep: dict[str, Any],
    res: Any,
    outputs: tuple[list[str], list[str], bool],
) -> None:
    uris, thumbs, alpha = outputs
    inputs = prep["inputs"]
    m_enum = (
        bd.MimeTypeEnum.IMAGE_JPEG
        if prep["out_mime"] == "image/jpeg"
        else bd.MimeTypeEnum.IMAGE_PNG
    )
    sa_d = [s.model_dump() for s in inputs["sa_links"]] or None
    mi_d = [m.model_dump() for m in inputs["mi_links"]] or None
    upd = await row_repo.update(
        mid,
        {
            "status": mm.JobStatusEnum.COMPLETED,
            "prompt": prep["prompt"],
            "gcs_uris": uris,
            "thumbnail_uris": thumbs,
            "generation_time": time.monotonic() - prep["t0"],
            "num_media": 1,
            "mime_type": m_enum,
            "grounding_metadata": res.grounding_metadata,
            "has_alpha": alpha,
            "source_assets": sa_d,
            "source_media_items": mi_d,
        },
    )
    if upd is not None:
        await record_lineage_safely(
            row_repo.db,
            workspace_id=request_dto.workspace_id,
            child_type=LineageItemTypeEnum.MEDIA_ITEM,
            child_id=mid,
            child_mime_type=m_enum,
            user_prompt=prep["raw_user_prompt"],
            source_assets=inputs["sa_links"] or None,
            source_media_items=inputs["mi_links"] or None,
        )


async def _dispatch_nb3_rows(
    media_item_ids: list[int],
    request_dto: CreateImagenDto,
    prep: dict[str, Any],
    gcs: GcsService,
    adapter: NanoBanana3Adapter,
    *,
    media_repo: MediaRepository | None,
    db_factory: Any = None,
) -> None:
    shared_lock = asyncio.Lock()
    nb3_model, nb3_location = resolve_nb3_model_location(adapter)

    async def _run_one(mid: int) -> None:
        if db_factory is not None:
            try:
                res = await adapter.generate_content(**prep["gen_kw"])
                outputs = await asyncio.to_thread(
                    _persist_nb3_outputs_sync,
                    gcs,
                    res,
                    prep["bg"],
                )
                async with db_factory() as row_db:
                    row_repo = MediaRepository(row_db)
                    await _finalize_nb3_row(
                        mid, row_repo, request_dto, prep, res, outputs
                    )
            except Exception as exc:
                async with db_factory() as err_db:
                    await fail_rows(
                        MediaRepository(err_db),
                        [mid],
                        exc,
                        model_name=nb3_model,
                        location=nb3_location,
                    )
            return

        assert media_repo is not None
        async with shared_lock:
            try:
                res = await adapter.generate_content(**prep["gen_kw"])
                outputs = await asyncio.to_thread(
                    _persist_nb3_outputs_sync,
                    gcs,
                    res,
                    prep["bg"],
                )
                await _finalize_nb3_row(
                    mid, media_repo, request_dto, prep, res, outputs
                )
            except Exception as exc:
                await fail_rows(
                    media_repo,
                    [mid],
                    exc,
                    model_name=nb3_model,
                    location=nb3_location,
                )

    await asyncio.gather(*(_run_one(mid) for mid in media_item_ids))


async def _execute_nb3_batch(
    media_item_ids: list[int],
    request_dto: CreateImagenDto,
    current_user: UserModel,
    media_repo: MediaRepository,
    sa_repo: SourceAssetRepository,
    gcs: GcsService,
    gemini: GeminiService,
    adapter: NanoBanana3Adapter,
    auth: gw.WorkerReferenceAuthorizer,
    *,
    db_factory: Any = None,
) -> None:
    _ = current_user
    try:
        prep = await _prepare_nb3_inputs(
            request_dto, media_repo, sa_repo, gcs, gemini, auth
        )
    except Exception as exc:
        await fail_rows(
            media_repo,
            media_item_ids,
            exc,
            model_name=config_service.GEMINI_MODEL_ID,
            location="global",
        )
        return
    if db_factory is not None:
        await maybe_rollback(media_repo.db)
    await _dispatch_nb3_rows(
        media_item_ids,
        request_dto,
        prep,
        gcs,
        adapter,
        media_repo=media_repo,
        db_factory=db_factory,
    )
