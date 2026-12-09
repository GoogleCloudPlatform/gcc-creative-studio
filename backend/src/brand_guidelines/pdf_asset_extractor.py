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
"""Pure image normalization and PDF embedded visual asset extraction helpers."""

from __future__ import annotations

import dataclasses
import hashlib
import io
import logging
import re
from typing import Any, Literal

from PIL import Image, ImageOps, UnidentifiedImageError
from pydantic import BaseModel, Field
from pypdf import PdfReader

logger = logging.getLogger(__name__)

MAX_BRAND_ASSET_UPLOAD_BYTES = 20 * 1024 * 1024  # 20 MB
MAX_BRAND_ASSET_PIXELS = 40_000_000
MAX_BRAND_ASSET_EDGE = 2048
THUMBNAIL_MAX_EDGE = 400
CURATION_THUMB_MAX_EDGE = 512

PDF_MIN_EDGE_PX = 96
PDF_MIN_AREA_PX = 16_000
PDF_MAX_ASPECT_RATIO = 8.0
PDF_MIN_QUANTIZED_COLORS = 4
PDF_MAX_CANDIDATES = 16
PDF_MAX_CURATED_ASSETS = 8
PDF_RASTER_CURATION_BATCH_SIZE = 16
PDF_ASSET_ONLY_MAX_CANDIDATES = 32

PDF_VECTOR_MAX_PAGES = 6
PDF_VECTOR_BATCH_PAGES = 6
PDF_VECTOR_SCAN_MAX_PAGES = 30
PDF_ASSET_ONLY_VECTOR_MAX_PAGES = 12
PDF_ASSET_ONLY_VECTOR_SCAN_MAX_PAGES = 40
PDF_VECTOR_RENDER_DPI = 200.0
PDF_VECTOR_MAX_PAGE_EDGE = 2200
PDF_VECTOR_PREVIEW_MAX_EDGE = 1024
PDF_VECTOR_MIN_CROP_EDGE = 48
PDF_VECTOR_MIN_CROP_AREA = 4_000
PDF_VECTOR_MAX_ASPECT_RATIO = 10.0

_VECTOR_PRIMARY_KEYWORDS = (
    "logo",
    "wordmark",
    "logotype",
    "monogram",
    "brand mark",
    "lockup",
    "emblem",
    "approved logo",
    "logo variant",
    "symbol",
)
_VECTOR_SECONDARY_KEYWORDS = (
    "product",
    "packaging",
    "photography",
    "visual identity",
    "reference asset",
    "merchandise",
)
_VECTOR_MISUSE_KEYWORDS = (
    "logo misuse",
    "incorrect usage",
    "strictly prohibited",
    "do not stretch",
    "negative rules",
)

_SAFE_SLUG_RE = re.compile(r"[^a-zA-Z0-9._-]+")


@dataclasses.dataclass(frozen=True)
class NormalizedImageAsset:
    """Validated, normalized full-size image and thumbnail bytes."""

    image_bytes: bytes
    mime_type: str
    extension: str
    thumbnail_bytes: bytes
    thumbnail_mime_type: str
    thumbnail_extension: str
    width: int
    height: int
    has_alpha: bool


@dataclasses.dataclass
class ExtractedPdfImageCandidate:
    """Candidate raster image extracted from a Brand Guideline PDF."""

    candidate_index: int
    content_hash: str
    raw_bytes: bytes
    curation_preview_bytes: bytes
    curation_preview_mime: str
    width: int
    height: int
    has_alpha: bool
    first_page: int
    occurrence_count: int = 1
    source_name: str = ""


class CuratedPdfAssetSelection(BaseModel):
    """Structured Gemini curation decision for a single extracted PDF image."""

    candidate_index: int = Field(
        ge=0, description="Zero-based index of the candidate image."
    )
    role: Literal["logo", "product", "style_reference"] = Field(
        description="Best brand role for this visual asset."
    )
    is_primary_logo: bool = Field(
        default=False,
        description="True for at most one primary official brand logo.",
    )
    label: str = Field(
        min_length=1,
        max_length=80,
        description="Short descriptive name for the asset (e.g. 'Primary Wordmark Logo').",
    )
    notes: str | None = Field(
        default=None,
        max_length=250,
        description="Concise guidance on what the asset depicts and how to use it.",
    )


class CuratedPdfAssetsPayload(BaseModel):
    """Structured Gemini response listing the curated top brand assets from a PDF."""

    assets: list[CuratedPdfAssetSelection] = Field(default_factory=list)


@dataclasses.dataclass(frozen=True)
class RenderedPdfPage:
    """High-resolution rendered PDF page plus downscaled preview for Gemini."""

    page_number: int
    full_image: Image.Image
    preview_bytes: bytes
    preview_mime: str
    width: int
    height: int


class VectorPdfAssetCrop(BaseModel):
    """Structured Gemini spatial detection for a vector graphic on a PDF page."""

    page_number: int = Field(
        ge=1, description="1-based page number where the graphic appears."
    )
    box_2d: list[int] = Field(
        min_length=4,
        max_length=4,
        description=(
            "Tight bounding box [ymin, xmin, ymax, xmax] in normalized 0..1000 "
            "page coordinates (0=top/left, 1000=bottom/right)."
        ),
    )
    role: Literal["logo", "product", "style_reference"] = Field(
        description="Best brand role for this visual asset."
    )
    is_primary_logo: bool = Field(
        default=False,
        description="True for at most one cleanest official primary brand logo.",
    )
    label: str = Field(
        min_length=1,
        max_length=80,
        description="Short descriptive name (e.g. 'Primary Wordmark Logo').",
    )
    notes: str | None = Field(
        default=None,
        max_length=250,
        description="Concise usage guidance for this visual asset.",
    )


class VectorPdfAssetsPayload(BaseModel):
    """Structured Gemini response listing detected vector brand assets."""

    assets: list[VectorPdfAssetCrop] = Field(default_factory=list)


@dataclasses.dataclass(frozen=True)
class CroppedVectorPdfAsset:
    """Cropped PNG bytes and metadata for a vector asset extracted from a PDF page."""

    raw_bytes: bytes
    role: Literal["logo", "product", "style_reference"]
    is_primary_logo: bool
    label: str
    notes: str | None
    page_number: int
    width: int
    height: int


def _has_meaningful_alpha(img: Image.Image) -> bool:
    if img.mode in ("RGBA", "LA"):
        alpha = img.getchannel("A")
        lo, _ = alpha.getextrema()
        return lo < 250
    if img.mode == "P" and "transparency" in img.info:
        rgba = img.convert("RGBA")
        lo, _ = rgba.getchannel("A").getextrema()
        return lo < 250
    return False


def _resize_to_max_edge(img: Image.Image, max_edge: int) -> Image.Image:
    width, height = img.size
    longest = max(width, height)
    if longest <= max_edge:
        return img
    scale = max_edge / float(longest)
    new_size = (
        max(1, int(round(width * scale))),
        max(1, int(round(height * scale))),
    )
    return img.resize(new_size, Image.Resampling.LANCZOS)


def _encode_image(
    img: Image.Image, *, prefer_png: bool, jpeg_quality: int = 92
) -> tuple[bytes, str, str]:
    buf = io.BytesIO()
    if prefer_png:
        out_img = img if img.mode in ("RGBA", "RGB") else img.convert("RGBA")
        out_img.save(buf, format="PNG", optimize=True)
        return buf.getvalue(), "image/png", "png"
    rgb = img if img.mode == "RGB" else img.convert("RGB")
    rgb.save(buf, format="JPEG", quality=jpeg_quality, optimize=True)
    return buf.getvalue(), "image/jpeg", "jpg"


def _image_fingerprint_hash(
    img: Image.Image,
    *,
    force_rgb: bool = False,
) -> str:
    """Computes a normalized 64x64 pixel SHA-256 fingerprint for deduplication."""
    target = img.convert("RGB") if force_rgb and img.mode != "RGB" else img
    fp_img = target.resize((64, 64), Image.Resampling.BILINEAR)
    return hashlib.sha256(fp_img.tobytes()).hexdigest()


def normalize_and_thumbnail_image(
    raw_bytes: bytes,
    *,
    prefer_png: bool = False,
    max_edge: int = MAX_BRAND_ASSET_EDGE,
    thumb_edge: int = THUMBNAIL_MAX_EDGE,
) -> NormalizedImageAsset:
    """Decodes, validates, normalizes, and thumbnails an uploaded/imported image.

    Raises ValueError for empty, oversized, corrupt, or unsupported payloads.
    """
    if not raw_bytes:
        raise ValueError("Image payload is empty.")
    if len(raw_bytes) > MAX_BRAND_ASSET_UPLOAD_BYTES:
        raise ValueError(
            f"Image exceeds maximum allowed size of "
            f"{MAX_BRAND_ASSET_UPLOAD_BYTES // (1024 * 1024)} MB."
        )

    try:
        with Image.open(io.BytesIO(raw_bytes)) as opened:
            width, height = opened.size
            if (
                width <= 0
                or height <= 0
                or (width * height) > MAX_BRAND_ASSET_PIXELS
            ):
                raise ValueError(
                    f"Image exceeds maximum allowed resolution of "
                    f"{MAX_BRAND_ASSET_PIXELS // 1_000_000} megapixels."
                )
            opened.load()
            img = ImageOps.exif_transpose(opened)
            if img is None:
                raise ValueError("Could not decode image.")
            fmt = (opened.format or "").upper()
            has_alpha = _has_meaningful_alpha(img)
            use_png = has_alpha or prefer_png or fmt == "PNG"

            working = (
                img.convert("RGBA")
                if has_alpha
                else (
                    img.convert("RGB")
                    if img.mode not in ("RGB", "RGBA")
                    else img.copy()
                )
            )
    except (
        UnidentifiedImageError,
        Image.DecompressionBombError,
        OSError,
        ValueError,
    ) as exc:
        raise ValueError(f"Invalid or unsupported image file: {exc}") from exc

    full_img = _resize_to_max_edge(working, max_edge)
    full_bytes, full_mime, full_ext = _encode_image(
        full_img, prefer_png=use_png, jpeg_quality=92
    )

    thumb_img = _resize_to_max_edge(full_img, thumb_edge)
    thumb_bytes, thumb_mime, thumb_ext = _encode_image(
        thumb_img, prefer_png=has_alpha, jpeg_quality=84
    )

    return NormalizedImageAsset(
        image_bytes=full_bytes,
        mime_type=full_mime,
        extension=full_ext,
        thumbnail_bytes=thumb_bytes,
        thumbnail_mime_type=thumb_mime,
        thumbnail_extension=thumb_ext,
        width=full_img.size[0],
        height=full_img.size[1],
        has_alpha=has_alpha,
    )


def _count_quantized_colors(img: Image.Image) -> int:
    """Estimates visual complexity by counting unique 4-bit quantized colors."""
    sample = img.convert("RGB").resize((32, 32), Image.Resampling.BILINEAR)
    raw = sample.tobytes()
    colors: set[tuple[int, int, int]] = set()
    for idx in range(0, len(raw), 3):
        colors.add((raw[idx] >> 4, raw[idx + 1] >> 4, raw[idx + 2] >> 4))
    return len(colors)


def _slugify_label(label: str, extension: str) -> str:
    cleaned = _SAFE_SLUG_RE.sub("-", (label or "").strip().lower()).strip("-.")
    if not cleaned:
        cleaned = "brand-asset"
    cleaned = cleaned[:80].rstrip("-.")
    return f"{cleaned}.{extension}"


def extract_candidate_images_from_pdf(
    pdf_bytes: bytes,
    *,
    max_candidates: int = PDF_MAX_CANDIDATES,
) -> list[ExtractedPdfImageCandidate]:
    """Extracts deduplicated, filtered embedded raster image candidates from a PDF."""
    if not pdf_bytes:
        return []

    try:
        reader = PdfReader(io.BytesIO(pdf_bytes))
    except Exception:  # pylint: disable=broad-exception-caught
        logger.warning(
            "Failed to open PDF for image extraction.", exc_info=True
        )
        return []

    by_hash: dict[str, ExtractedPdfImageCandidate] = {}

    for page_index, page in enumerate(reader.pages):
        try:
            page_images = list(page.images)
        except Exception:  # pylint: disable=broad-exception-caught
            continue

        for image_file in page_images:
            raw = getattr(image_file, "data", None)
            if not raw or len(raw) > MAX_BRAND_ASSET_UPLOAD_BYTES:
                continue
            try:
                with Image.open(io.BytesIO(raw)) as opened:
                    width, height = opened.size
                    if (
                        width <= 0
                        or height <= 0
                        or (width * height) > MAX_BRAND_ASSET_PIXELS
                        or min(width, height) < PDF_MIN_EDGE_PX
                        or (width * height) < PDF_MIN_AREA_PX
                    ):
                        continue
                    aspect = max(width / height, height / width)
                    if aspect > PDF_MAX_ASPECT_RATIO:
                        continue

                    opened.load()
                    has_alpha = _has_meaningful_alpha(opened)
                    normalized = (
                        opened.convert("RGBA")
                        if has_alpha
                        else opened.convert("RGB")
                    )
                    if (
                        _count_quantized_colors(normalized)
                        < PDF_MIN_QUANTIZED_COLORS
                    ):
                        continue

                    # Deduplicate on a normalized 64x64 pixel fingerprint so
                    # re-encoded identical marks collapse cleanly.
                    content_hash = _image_fingerprint_hash(normalized)

                    if content_hash in by_hash:
                        existing = by_hash[content_hash]
                        existing.occurrence_count += 1
                        # Keep higher-res copy if the same graphic appears larger later
                        if (width * height) > (
                            existing.width * existing.height
                        ):
                            existing.width = width
                            existing.height = height
                            existing.raw_bytes = raw
                            existing.has_alpha = has_alpha
                        continue

                    preview_img = _resize_to_max_edge(
                        normalized, CURATION_THUMB_MAX_EDGE
                    )
                    preview_bytes, preview_mime, _ = _encode_image(
                        preview_img,
                        prefer_png=has_alpha,
                        jpeg_quality=82,
                    )
                    by_hash[content_hash] = ExtractedPdfImageCandidate(
                        candidate_index=0,
                        content_hash=content_hash,
                        raw_bytes=raw,
                        curation_preview_bytes=preview_bytes,
                        curation_preview_mime=preview_mime,
                        width=width,
                        height=height,
                        has_alpha=has_alpha,
                        first_page=page_index + 1,
                        occurrence_count=1,
                        source_name=str(getattr(image_file, "name", "") or ""),
                    )
            except Exception:  # pylint: disable=broad-exception-caught
                continue

    if not by_hash:
        return []

    # Prioritize repeated marks (likely logos), early pages, and higher-res photos.
    ranked = sorted(
        by_hash.values(),
        key=lambda c: (
            -(1 if c.occurrence_count >= 2 else 0),
            -(1 if c.has_alpha else 0),
            c.first_page,
            -(c.width * c.height),
        ),
    )[:max_candidates]

    for idx, candidate in enumerate(ranked):
        candidate.candidate_index = idx
    return ranked


def curate_pdf_candidates_with_gemini(
    candidates: list[ExtractedPdfImageCandidate],
    *,
    brand_name: str,
    visual_style_summary: str | None,
    genai_client: Any,
    model_name: str,
    max_selected: int = PDF_MAX_CURATED_ASSETS,
    allow_primary_logo: bool = True,
    batch_size: int = PDF_RASTER_CURATION_BATCH_SIZE,
) -> list[tuple[ExtractedPdfImageCandidate, CuratedPdfAssetSelection]]:
    """Uses batched multimodal Gemini Flash calls to curate and classify PDF image candidates."""
    if not candidates or genai_client is None or max_selected <= 0:
        return []

    from google.genai import types

    effective_batch_size = max(1, batch_size)
    curated: list[
        tuple[ExtractedPdfImageCandidate, CuratedPdfAssetSelection]
    ] = []
    seen_indices: set[int] = set()
    primary_assigned = not allow_primary_logo

    for start in range(0, len(candidates), effective_batch_size):
        remaining_budget = max_selected - len(curated)
        if remaining_budget <= 0:
            break
        batch = candidates[start : start + effective_batch_size]
        batch_cap = min(remaining_budget, len(batch))

        candidate_lines = [
            (
                f"Candidate {c.candidate_index}: page {c.first_page}, "
                f"{c.width}x{c.height}px, repeats={c.occurrence_count}, "
                f"transparent={'yes' if c.has_alpha else 'no'}"
            )
            for c in batch
        ]
        primary_rule = (
            "Mark at most ONE clean official logo as is_primary_logo=true."
            if not primary_assigned
            else "Set is_primary_logo=false on all items (a primary logo already exists)."
        )

        instruction = (
            f"You are curating official visual brand assets extracted from a brand "
            f"PDF for '{brand_name}'.\n"
            f"Visual style context: {(visual_style_summary or 'N/A')[:500]}\n\n"
            "Inspect each numbered candidate image below and select ONLY genuine, "
            f"reusable brand visual assets (up to {batch_cap} winners):\n"
            f"- role='logo': official brand logos, wordmarks, or monograms. {primary_rule}\n"
            "- role='product': hero products, packaging, or merchandise shots.\n"
            "- role='style_reference': approved brand photography, lighting, or "
            "art-direction mood images.\n\n"
            "STRICTLY EXCLUDE:\n"
            "- Decorative page backgrounds, borders, gradients, or color-chart grids\n"
            "- 'Incorrect usage / Don't do this' bad-example illustrations or crossed-out logos\n"
            "- Text-only slides, tables, UI screenshots, or cropped/corrupted masks\n"
            "- Near-duplicate variations of the same photo\n\n"
            "Candidates:\n" + "\n".join(candidate_lines)
        )

        contents: list[Any] = [instruction]
        for candidate in batch:
            contents.append(f"--- Candidate {candidate.candidate_index} ---")
            contents.append(
                types.Part.from_bytes(
                    data=candidate.curation_preview_bytes,
                    mime_type=candidate.curation_preview_mime,
                )
            )

        try:
            response = genai_client.models.generate_content(
                model=model_name,
                contents=contents,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=CuratedPdfAssetsPayload,
                    temperature=0.1,
                ),
            )
            parsed = getattr(response, "parsed", None)
            if not isinstance(parsed, CuratedPdfAssetsPayload):
                raw_text = getattr(response, "text", None) or ""
                if not raw_text.strip():
                    continue
                parsed = CuratedPdfAssetsPayload.model_validate_json(raw_text)
        except Exception:  # pylint: disable=broad-exception-caught
            logger.warning(
                "Gemini PDF brand asset curation batch failed; continuing.",
                exc_info=True,
            )
            continue

        by_idx = {c.candidate_index: c for c in batch}
        for item in parsed.assets:
            if len(curated) >= max_selected:
                break
            if (
                item.candidate_index in seen_indices
                or item.candidate_index not in by_idx
            ):
                continue
            seen_indices.add(item.candidate_index)
            is_primary = bool(item.is_primary_logo) and not primary_assigned
            role = "logo" if is_primary else item.role
            if is_primary:
                primary_assigned = True
            clean_item = item.model_copy(
                update={
                    "role": role,
                    "is_primary_logo": is_primary,
                    "label": item.label.strip()[:80],
                    "notes": (
                        (item.notes.strip()[:250] or None)
                        if isinstance(item.notes, str)
                        else None
                    ),
                }
            )
            curated.append((by_idx[item.candidate_index], clean_item))

    # Keep primary logo first in display order if selected.
    curated.sort(key=lambda pair: (0 if pair[1].is_primary_logo else 1))
    return curated


def build_extracted_asset_filename(label: str, extension: str) -> str:
    """Builds a clean filename from a curated label and file extension."""
    return _slugify_label(label, extension)


def select_vector_asset_pages(
    pdf_bytes: bytes,
    *,
    max_pages: int = PDF_VECTOR_MAX_PAGES,
    max_scan_pages: int = PDF_VECTOR_SCAN_MAX_PAGES,
    include_all_non_misuse: bool = False,
) -> list[int]:
    """Selects 1-based page numbers most likely to contain clean vector brand assets."""
    if not pdf_bytes or max_pages <= 0:
        return []
    try:
        reader = PdfReader(io.BytesIO(pdf_bytes))
    except Exception:  # pylint: disable=broad-exception-caught
        logger.warning(
            "Failed to open PDF for vector page selection.", exc_info=True
        )
        return []

    total_pages = len(reader.pages)
    if total_pages == 0:
        return []

    scan_limit = min(total_pages, max_scan_pages)
    scored: list[tuple[int, int]] = []
    for idx in range(1, scan_limit):
        try:
            text = (reader.pages[idx].extract_text() or "").lower()
        except Exception:  # pylint: disable=broad-exception-caught
            text = ""
        score = 0
        for kw in _VECTOR_PRIMARY_KEYWORDS:
            if kw in text:
                score += 3
        for kw in _VECTOR_SECONDARY_KEYWORDS:
            if kw in text:
                score += 1
        for kw in _VECTOR_MISUSE_KEYWORDS:
            if kw in text:
                score -= 5
        scored.append((score, idx + 1))

    selected: list[int] = [1]
    remaining = max_pages - 1
    if remaining > 0 and scored:
        # Prefer pages with positive logo/visual scores; break ties by earlier page.
        positive = sorted(
            [item for item in scored if item[0] > 0],
            key=lambda item: (-item[0], item[1]),
        )
        for _, page_num in positive[:remaining]:
            selected.append(page_num)

        fill_target = (
            min(max_pages, scan_limit)
            if include_all_non_misuse
            else min(4, max_pages, total_pages)
        )
        if len(selected) < fill_target:
            score_by_page = {p: s for s, p in scored}
            for page_num in range(2, scan_limit + 1):
                if len(selected) >= fill_target:
                    break
                if (
                    page_num not in selected
                    and score_by_page.get(page_num, 0) >= 0
                ):
                    selected.append(page_num)

    return sorted(selected)


def render_pdf_pages_for_vector_extraction(
    pdf_bytes: bytes,
    page_numbers: list[int],
    *,
    dpi: float = PDF_VECTOR_RENDER_DPI,
    max_page_edge: int = PDF_VECTOR_MAX_PAGE_EDGE,
    preview_max_edge: int = PDF_VECTOR_PREVIEW_MAX_EDGE,
) -> list[RenderedPdfPage]:
    """Renders selected 1-based PDF pages via pypdfium2 into Pillow images."""
    if not pdf_bytes or not page_numbers:
        return []
    try:
        import pypdfium2 as pdfium  # pylint: disable=import-outside-toplevel
    except ImportError:
        logger.warning(
            "pypdfium2 is not installed; skipping vector PDF visual asset fallback."
        )
        return []

    rendered: list[RenderedPdfPage] = []
    doc = None
    try:
        doc = pdfium.PdfDocument(pdf_bytes)
        num_pages = len(doc)
        base_scale = max(1.0, dpi / 72.0)
        for page_num in page_numbers:
            idx = page_num - 1
            if idx < 0 or idx >= num_pages:
                continue
            page = None
            bitmap = None
            try:
                page = doc[idx]
                pt_w, pt_h = page.get_size()
                longest_pt = max(float(pt_w), float(pt_h), 1.0)
                scale = min(base_scale, max_page_edge / longest_pt)
                bitmap = page.render(scale=scale)
                full_img = bitmap.to_pil().convert("RGB")
                preview_img = _resize_to_max_edge(full_img, preview_max_edge)
                preview_bytes, preview_mime, _ = _encode_image(
                    preview_img, prefer_png=False, jpeg_quality=85
                )
                rendered.append(
                    RenderedPdfPage(
                        page_number=page_num,
                        full_image=full_img,
                        preview_bytes=preview_bytes,
                        preview_mime=preview_mime,
                        width=full_img.size[0],
                        height=full_img.size[1],
                    )
                )
            except Exception:  # pylint: disable=broad-exception-caught
                logger.warning(
                    "Failed to render PDF page %s for vector asset extraction.",
                    page_num,
                    exc_info=True,
                )
            finally:
                if bitmap is not None and hasattr(bitmap, "close"):
                    bitmap.close()
                if page is not None and hasattr(page, "close"):
                    page.close()
    except Exception:  # pylint: disable=broad-exception-caught
        logger.warning(
            "Failed to open PDF with pypdfium2 for vector extraction.",
            exc_info=True,
        )
        return []
    finally:
        if doc is not None and hasattr(doc, "close"):
            doc.close()

    return rendered


def _is_near_white(pixel: tuple[int, int, int], threshold: int = 246) -> bool:
    return (
        pixel[0] >= threshold
        and pixel[1] >= threshold
        and pixel[2] >= threshold
    )


def _trim_uniform_white_border(img: Image.Image) -> Image.Image:
    """Trims outer near-white margins when a graphic sits on a white page."""
    rgb = img if img.mode == "RGB" else img.convert("RGB")
    w, h = rgb.size
    if w < 16 or h < 16:
        return rgb

    corners = (
        rgb.getpixel((0, 0)),
        rgb.getpixel((w - 1, 0)),
        rgb.getpixel((0, h - 1)),
        rgb.getpixel((w - 1, h - 1)),
    )
    if not all(_is_near_white(c) for c in corners):
        return rgb

    # Build a mask of non-white pixels to find the tight content bounding box.
    # Pixels darker than 246 on any RGB channel count as content.
    r_ch, g_ch, b_ch = rgb.split()
    r_mask = r_ch.point(lambda v: 255 if v < 246 else 0)
    g_mask = g_ch.point(lambda v: 255 if v < 246 else 0)
    b_mask = b_ch.point(lambda v: 255 if v < 246 else 0)
    from PIL import ImageChops  # pylint: disable=import-outside-toplevel

    content_mask = ImageChops.lighter(
        ImageChops.lighter(r_mask, g_mask), b_mask
    )
    bbox = content_mask.getbbox()
    if not bbox:
        return rgb

    left, top, right, bottom = bbox
    trimmed_w = right - left
    trimmed_h = bottom - top
    if (
        trimmed_w < PDF_VECTOR_MIN_CROP_EDGE
        or trimmed_h < PDF_VECTOR_MIN_CROP_EDGE
    ):
        return rgb
    # Guard against collapsing away most of a light-toned image
    if trimmed_w < int(w * 0.45) or trimmed_h < int(h * 0.45):
        return rgb

    # Leave a tiny 2px clean breathing margin when available inside the original crop.
    pad = 2
    return rgb.crop(
        (
            max(0, left - pad),
            max(0, top - pad),
            min(w, right + pad),
            min(h, bottom + pad),
        )
    )


def _strip_detached_bottom_caption_sliver(img: Image.Image) -> Image.Image:
    """Removes a tiny detached caption sliver (<12% height) separated by a uniform gap."""
    rgb = img if img.mode == "RGB" else img.convert("RGB")
    w, h = rgb.size
    if w < 32 or h < 48:
        return rgb

    # Sample background color from the bottom-left / bottom-right corners or mid-margins
    bg = rgb.getpixel((0, h - 1))
    bg_right = rgb.getpixel((w - 1, h - 1))
    if any(abs(bg[i] - bg_right[i]) > 14 for i in range(3)):
        return rgb

    def _row_is_uniform_bg(y: int) -> bool:
        for x in range(0, w, max(1, w // 64)):
            px = rgb.getpixel((x, y))
            if any(abs(px[i] - bg[i]) > 14 for i in range(3)):
                return False
        return True

    # Only act when the very bottom edge (last 1..3 rows) has non-bg pixels
    # (indicative of clipped ascenders from a text caption below the logo).
    if all(_row_is_uniform_bg(y) for y in range(max(0, h - 3), h)):
        return rgb

    max_sliver = max(6, int(h * 0.12))
    gap_start = None
    gap_rows = 0
    for y in range(h - 1, max(0, h - max_sliver - 12), -1):
        if _row_is_uniform_bg(y):
            gap_rows += 1
            if gap_rows >= 4:
                gap_start = y
                break
        else:
            if gap_rows > 0:
                gap_rows = 0

    if gap_start is not None and gap_start >= PDF_VECTOR_MIN_CROP_EDGE:
        return rgb.crop((0, 0, w, min(h, gap_start + 4)))
    return rgb


def crop_vector_asset_from_page(
    page: RenderedPdfPage,
    crop: VectorPdfAssetCrop,
) -> CroppedVectorPdfAsset | None:
    """Crops and validates a high-resolution PNG from a rendered PDF page."""
    ymin, xmin, ymax, xmax = crop.box_2d
    if not (0 <= ymin < ymax <= 1000 and 0 <= xmin < xmax <= 1000):
        return None

    # Ignore full-page boxes (likely a mistake selecting the entire page)
    if (ymax - ymin) > 880 and (xmax - xmin) > 880:
        return None

    w, h = page.width, page.height
    pad_x = max(2, int(round(w * 0.002)))
    pad_top = max(2, int(round(h * 0.002)))
    pad_bottom = max(1, int(round(h * 0.001)))

    left = max(0, int(round((xmin / 1000.0) * w)) - pad_x)
    top = max(0, int(round((ymin / 1000.0) * h)) - pad_top)
    right = min(w, int(round((xmax / 1000.0) * w)) + pad_x)
    bottom = min(h, int(round((ymax / 1000.0) * h)) + pad_bottom)

    if right <= left or bottom <= top:
        return None

    cropped = page.full_image.crop((left, top, right, bottom))
    cropped = _strip_detached_bottom_caption_sliver(cropped)
    cropped = _trim_uniform_white_border(cropped)
    cw, ch = cropped.size
    if (
        min(cw, ch) < PDF_VECTOR_MIN_CROP_EDGE
        or (cw * ch) < PDF_VECTOR_MIN_CROP_AREA
    ):
        return None
    aspect = max(cw / ch, ch / cw)
    if aspect > PDF_VECTOR_MAX_ASPECT_RATIO:
        return None
    # Monochrome logos need at least 2 distinct quantized colors (e.g. black + white)
    if _count_quantized_colors(cropped) < 2:
        return None

    png_bytes, _, _ = _encode_image(cropped, prefer_png=True)
    return CroppedVectorPdfAsset(
        raw_bytes=png_bytes,
        role=crop.role,
        is_primary_logo=crop.is_primary_logo,
        label=crop.label,
        notes=crop.notes,
        page_number=page.page_number,
        width=cw,
        height=ch,
    )


def extract_vector_assets_from_pdf_with_gemini(
    pdf_bytes: bytes,
    *,
    brand_name: str,
    visual_style_summary: str | None,
    genai_client: Any,
    model_name: str,
    max_selected: int = 6,
    allow_primary_logo: bool = True,
    max_pages: int = PDF_VECTOR_MAX_PAGES,
    max_scan_pages: int = PDF_VECTOR_SCAN_MAX_PAGES,
    include_all_non_misuse: bool = False,
    batch_pages: int = PDF_VECTOR_BATCH_PAGES,
) -> tuple[list[CroppedVectorPdfAsset], int]:
    """Renders vector-heavy PDF pages in batches and uses Gemini Flash to crop clean brand assets.

    Returns ``(cropped_assets, rendered_page_count)``.
    """
    if not pdf_bytes or genai_client is None or max_selected <= 0:
        return [], 0

    page_numbers = select_vector_asset_pages(
        pdf_bytes,
        max_pages=max_pages,
        max_scan_pages=max_scan_pages,
        include_all_non_misuse=include_all_non_misuse,
    )
    if not page_numbers:
        return [], 0

    from google.genai import types  # pylint: disable=import-outside-toplevel

    effective_batch = max(1, batch_pages)
    results: list[CroppedVectorPdfAsset] = []
    seen_hashes: set[str] = set()
    primary_assigned = not allow_primary_logo
    total_rendered_pages = 0

    for start in range(0, len(page_numbers), effective_batch):
        remaining_budget = max_selected - len(results)
        if remaining_budget <= 0:
            break
        batch_page_nums = page_numbers[start : start + effective_batch]
        batch = render_pdf_pages_for_vector_extraction(
            pdf_bytes, batch_page_nums
        )
        if not batch:
            continue
        total_rendered_pages += len(batch)

        try:
            primary_rule = (
                "Mark at most ONE highest-resolution, cleanest official primary logo "
                "(prefer the large cover/hero logo on Page 1 if present) as is_primary_logo=true."
                if not primary_assigned
                else "Set is_primary_logo=false on all items (a primary logo already exists)."
            )

            instruction = (
                f"You are extracting clean, reusable official brand visual assets from "
                f"rendered pages of a brand PDF for '{brand_name}'.\n"
                f"Visual style context: {(visual_style_summary or 'N/A')[:500]}\n\n"
                f"Inspect each rendered page below and return up to {remaining_budget} "
                "tight bounding boxes `box_2d` in `[ymin, xmin, ymax, xmax]` normalized "
                "0..1000 coordinates (0=top/left, 1000=bottom/right):\n"
                "- role='logo': official brand logos, wordmarks, monograms, and distinct "
                "approved color variants (e.g., Primary, Reversed White, Monochrome Black, "
                "Alternate Background). "
                f"{primary_rule}\n"
                "- role='product': clean standalone product/packaging visuals (if any).\n"
                "- role='style_reference': clean standalone brand photography panels (if any).\n\n"
                "CRITICAL CROPPING & QUALITY RULES:\n"
                "1. Bound ONLY the logo/graphic artwork itself tightly — do NOT include "
                "captions, card titles, hex codes, or text labels below/beside the logo.\n"
                "2. For a reversed/white logo on a dark/colored card, bound tightly around "
                "the logo mark + its clean colored backing WITHOUT text captions underneath.\n"
                "3. Do NOT duplicate the exact same logo variant across pages (if Page 1 "
                "already has the large primary logo, skip a smaller identical repeat on Page 2, "
                "but DO include genuinely distinct approved variants like Reversed White or Monochrome).\n"
                "4. STRICTLY EXCLUDE:\n"
                "   - 'Logo Misuse / Incorrect Usage / Don't' boxes (anything crossed out with X, "
                "distorted, rotated, or labeled DO NOT)\n"
                "   - Clear-space / proportion measurement diagrams with arrows, dashed guides, or '1x'\n"
                "   - Color palette swatch bars/grids, tables, text blocks, video safe-zone wireframes, "
                "page headers/footers, or decorative stripes.\n"
            )

            contents: list[Any] = [instruction]
            for page in batch:
                contents.append(f"--- Page {page.page_number} ---")
                contents.append(
                    types.Part.from_bytes(
                        data=page.preview_bytes,
                        mime_type=page.preview_mime,
                    )
                )

            try:
                response = genai_client.models.generate_content(
                    model=model_name,
                    contents=contents,
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        response_schema=VectorPdfAssetsPayload,
                        temperature=0.1,
                    ),
                )
                parsed = getattr(response, "parsed", None)
                if not isinstance(parsed, VectorPdfAssetsPayload):
                    raw_text = getattr(response, "text", None) or ""
                    if not raw_text.strip():
                        continue
                    parsed = VectorPdfAssetsPayload.model_validate_json(
                        raw_text
                    )
            except Exception:  # pylint: disable=broad-exception-caught
                logger.warning(
                    "Gemini vector PDF brand asset detection batch failed; continuing.",
                    exc_info=True,
                )
                continue

            by_page = {p.page_number: p for p in batch}
            for item in parsed.assets:
                if len(results) >= max_selected:
                    break
                page = by_page.get(item.page_number)
                if page is None:
                    continue

                is_primary = bool(item.is_primary_logo) and not primary_assigned
                role = "logo" if is_primary else item.role
                clean_crop = item.model_copy(
                    update={
                        "role": role,
                        "is_primary_logo": is_primary,
                        "label": item.label.strip()[:80],
                        "notes": (
                            (item.notes.strip()[:250] or None)
                            if isinstance(item.notes, str)
                            else None
                        ),
                    }
                )
                cropped = crop_vector_asset_from_page(page, clean_crop)
                if cropped is None:
                    continue

                # Deduplicate near-identical crops across pages via 64x64 pixel fingerprint
                try:
                    with Image.open(io.BytesIO(cropped.raw_bytes)) as opened:
                        fp_hash = _image_fingerprint_hash(
                            opened, force_rgb=True
                        )
                except Exception:  # pylint: disable=broad-exception-caught
                    fp_hash = hashlib.sha256(cropped.raw_bytes).hexdigest()

                if fp_hash in seen_hashes:
                    continue
                seen_hashes.add(fp_hash)
                if is_primary:
                    primary_assigned = True
                results.append(cropped)
        finally:
            for page in batch:
                if hasattr(page.full_image, "close"):
                    page.full_image.close()

    results.sort(key=lambda asset: (0 if asset.is_primary_logo else 1))
    return results, total_rendered_pages
