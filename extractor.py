"""Exact verbatim text extraction module powered by the Google Gemini API (google-genai)."""

from __future__ import annotations

import base64
import io
import logging
import os
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

import pymupdf
import numpy as np
from google import genai
from PIL import Image

logger = logging.getLogger("exact_text_extractor")

# Threshold above which a section is uploaded via the Gemini Files API instead of inline base64
INLINE_SIZE_LIMIT_BYTES = 4 * 1024 * 1024  # 4 MB
DEFAULT_PER_CALL_TIMEOUT_SECONDS = 60.0  # Fast per-section timeout
DEFAULT_MAX_TOTAL_SECONDS = 230.0  # Keep total extraction under 4 minutes (240s)
PDF_RENDER_DPI = 175
MAX_SECTIONS_AUTO = 10
MAX_PARALLEL_WORKERS = int(os.getenv("MAX_PARALLEL_WORKERS") or ("6" if os.getenv("RENDER") else "12"))

SUPPORTED_MIME_TYPES: dict[str, str] = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".bmp": "image/bmp",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
}

ALLOWED_MODELS = [
    "gemini-3.8-flash",
    "gemini-3.7-flash",
    "gemini-4-hydrogen",
    "gemini-4-carbon",
    "gemini-3.5-flash-lite",
]

SYSTEM_INSTRUCTION = (
    "You are a precise optical character recognition (OCR) and document transcription assistant.\n"
    "Your task is to transcribe the text from the provided image section faithfully.\n\n"
    "Transcription guidelines:\n"
    "1. Include every line of text from start to finish, including headers, footers, page numbers, "
    "table cells, captions, footnotes, labels, stamps, and handwritten notes.\n"
    "2. Keep every word, number, symbol, punctuation mark, abbreviation, and capitalization "
    "exactly as it appears in the source.\n"
    "3. Preserve original spelling as written; do not auto-correct typos or introduce spelling errors.\n"
    "4. Do not paraphrase, summarize, or omit any text.\n"
    "5. Output only the transcribed text itself, without introductions, markdown code fences, or closing remarks. "
    "If the section is completely blank with no text, output an empty string."
)

BASE_USER_PROMPT = (
    "Please transcribe all text from this image section verbatim, line by line and word for word, "
    "preserving the exact original spelling and wording without omitting any lines."
)


@dataclass
class ExtractionResult:
    """Result returned by exact text extraction."""

    text: str
    model: str
    elapsed_seconds: float
    line_count: int
    word_count: int
    char_count: int
    page_count: int = 1
    section_count: int = 1


def resolve_mime_type(filename: str, provided_mime: Optional[str] = None) -> str:
    """Resolve and validate the MIME type for an uploaded PDF or image file."""
    ext = Path(filename).suffix.lower()
    if ext in SUPPORTED_MIME_TYPES:
        return SUPPORTED_MIME_TYPES[ext]

    if provided_mime and (
        provided_mime == "application/pdf" or provided_mime.startswith("image/")
    ):
        return provided_mime

    supported_list = ", ".join(sorted(SUPPORTED_MIME_TYPES.keys()))
    raise ValueError(
        f"Unsupported file type '{ext or provided_mime}'. Supported formats: {supported_list}"
    )


def build_prompt(
    custom_prompt: Optional[str] = None,
    section_info: Optional[tuple[int, int, int, int]] = None,
) -> str:
    """Combine the strict verbatim extraction prompt with any user-supplied prompt changes."""
    parts = [BASE_USER_PROMPT]
    if section_info is not None:
        page_num, total_pages, sec_num, total_secs = section_info
        parts.append(
            f"(Segment context: Page {page_num} of {total_pages}, Section {sec_num} of {total_secs}. "
            "Transcribe every visible line in this section completely.)"
        )

    cleaned = (custom_prompt or "").strip()
    if cleaned:
        parts.append(
            "ADDITIONAL USER INSTRUCTIONS / PROMPT CHANGES (apply while preserving verbatim accuracy):\n"
            f"{cleaned}"
        )
    return "\n\n".join(parts)


def _is_transient_error(exc: Exception) -> bool:
    """Return True if an exception is a transient overload/503/429/timeout error worth retrying."""
    msg = str(exc).lower()
    return any(
        token in msg
        for token in (
            "503",
            "service_unavailable",
            "high demand",
            "overloaded",
            "unavailable",
            "429",
            "rate limit",
            "resource_exhausted",
            "timed out",
            "timeout",
            "500",
            "internal",
            "connection",
        )
    )


def _compute_section_count(
    image_height: int,
    sections_mode: str = "auto",
    is_large_pdf: bool = False,
) -> int:
    """Determine how many horizontal sections to divide an image/page into (up to 10)."""
    mode = (sections_mode or "auto").strip().lower()
    if mode.isdigit():
        requested = max(1, min(MAX_SECTIONS_AUTO, int(mode)))
        if image_height < 120:
            return 1
        return min(requested, max(1, image_height // 40))

    # Auto mode: use up to 10 sections for images/short PDFs; cap at 4 for multi-page PDFs for speed
    if image_height < 350:
        return 1
    cap = 4 if is_large_pdf else MAX_SECTIONS_AUTO
    return min(cap, max(2, round(image_height / 350)))


def _image_to_png_bytes(img: Image.Image) -> bytes:
    """Encode a PIL Image to fast-compressed PNG bytes."""
    buf = io.BytesIO()
    img.save(buf, format="PNG", compress_level=1)
    return buf.getvalue()


def _has_visible_content(crop: Image.Image) -> bool:
    """Return True if the cropped section contains non-white pixels (skipping blank bands)."""
    gray = np.asarray(crop.convert("L"), dtype=np.uint8)
    return int((gray < 238).sum()) >= 8


def split_image_into_sections(
    img: Image.Image,
    sections_mode: str = "auto",
    is_large_pdf: bool = False,
) -> list[bytes]:
    """Divide an image into horizontal sections along whitespace rows so lines are never cut."""
    rgb_img = img.convert("RGB")
    width, height = rgb_img.size
    num_sections = _compute_section_count(height, sections_mode, is_large_pdf=is_large_pdf)
    if num_sections <= 1:
        return [_image_to_png_bytes(rgb_img)]

    gray = np.asarray(rgb_img.convert("L"), dtype=np.uint8)
    # Fraction of non-white pixels in each row (0.0 = completely blank whitespace row)
    row_ink = (gray < 235).mean(axis=1)

    window = max(20, int(height / (num_sections * 2.5)))
    cuts = [0]
    for k in range(1, num_sections):
        target_y = round(k * height / num_sections)
        low = max(cuts[-1] + 20, target_y - window)
        high = min(height - 20, target_y + window)
        if low >= high:
            cuts.append(target_y)
            continue

        band = row_ink[low : high + 1]
        min_ink = float(band.min())
        # Among rows tied at the minimum ink level, pick the one closest to target_y
        candidates = np.where(band <= min_ink + 1e-6)[0] + low
        best_y = int(candidates[np.argmin(np.abs(candidates - target_y))])
        cuts.append(best_y)
    cuts.append(height)

    sections: list[bytes] = []
    for i in range(len(cuts) - 1):
        top, bottom = cuts[i], cuts[i + 1]
        if bottom - top < 4:
            continue
        crop = rgb_img.crop((0, top, width, bottom))
        if _has_visible_content(crop):
            sections.append(_image_to_png_bytes(crop))
    return sections or [_image_to_png_bytes(rgb_img)]


def render_pdf_to_page_images(pdf_bytes: bytes, dpi: int = PDF_RENDER_DPI) -> list[Image.Image]:
    """Render each page of a PDF into a high-resolution RGB PIL Image."""
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    try:
        zoom = dpi / 72.0
        matrix = pymupdf.Matrix(zoom, zoom)
        pages: list[Image.Image] = []
        for page in doc:
            pix = page.get_pixmap(matrix=matrix, alpha=False)
            img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
            pages.append(img)
        return pages
    finally:
        doc.close()


def _build_media_part(
    client: genai.Client,
    file_bytes: bytes,
    filename: str,
    resolved_mime: str,
    content_type: str,
) -> tuple[dict, Optional[object], Optional[str]]:
    """Prepare inline base64 or Gemini Files API media part."""
    if len(file_bytes) <= INLINE_SIZE_LIMIT_BYTES:
        media_part = {
            "type": content_type,
            "data": base64.b64encode(file_bytes).decode("utf-8"),
            "mime_type": resolved_mime,
            "resolution": "high",
        }
        return media_part, None, None

    suffix = Path(filename).suffix or (".pdf" if content_type == "document" else ".png")
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        tmp.write(file_bytes)
        tmp_path = tmp.name

    uploaded_file = client.files.upload(
        file=tmp_path,
        config={"mime_type": resolved_mime},
    )
    media_part = {
        "type": content_type,
        "uri": uploaded_file.uri,
        "mime_type": uploaded_file.mime_type or resolved_mime,
        "resolution": "high",
    }
    return media_part, uploaded_file, tmp_path


def _extract_part_with_fallback(
    client: genai.Client,
    media_part: dict,
    prompt_text: str,
    primary_model: str,
    timeout_seconds: float,
    on_event: Optional[Callable[[str, str], None]] = None,
    segment_label: str = "Segment",
) -> tuple[str, str]:
    """Call Gemini Interactions API with retries and automatic model fallback on 503/overload."""
    candidate_models = [primary_model] + [m for m in ALLOWED_MODELS if m != primary_model]
    last_exc: Optional[Exception] = None

    for idx, model_name in enumerate(candidate_models):
        max_attempts = 2 if idx == 0 else 1
        for attempt in range(max_attempts):
            try:
                interaction = client.interactions.create(
                    model=model_name,
                    system_instruction=SYSTEM_INSTRUCTION,
                    input=[
                        media_part,
                        {"type": "text", "text": prompt_text},
                    ],
                    generation_config={"temperature": 0.0},
                    store=False,
                    timeout=timeout_seconds,
                )
                label = model_name if model_name == primary_model else f"{model_name} (fallback)"
                if model_name != primary_model and on_event:
                    on_event("warn", f"{segment_label}: switched to fallback model {model_name}")
                return (interaction.output_text or ""), label
            except Exception as exc:
                last_exc = exc
                if not _is_transient_error(exc):
                    raise
                logger.warning(
                    "Transient Gemini error on model=%s attempt=%d: %s",
                    model_name,
                    attempt + 1,
                    exc,
                )
                if on_event:
                    on_event(
                        "warn",
                        f"{segment_label}: transient error on {model_name} (attempt {attempt + 1}) — retrying/falling back",
                    )
                if attempt + 1 < max_attempts:
                    time.sleep(0.5 * (attempt + 1))

    assert last_exc is not None
    raise last_exc


def _extract_single_segment(
    client: genai.Client,
    segment_bytes: bytes,
    filename: str,
    mime_type: str,
    content_type: str,
    custom_prompt: Optional[str],
    section_info: Optional[tuple[int, int, int, int]],
    primary_model: str,
    timeout_seconds: float,
    on_event: Optional[Callable[[str, str], None]] = None,
) -> tuple[str, str]:
    """Extract text from a single image/document segment with cleanup."""
    uploaded_file = None
    tmp_path: Optional[str] = None
    seg_label = (
        f"Page {section_info[0]}/{section_info[1]} Sec {section_info[2]}/{section_info[3]}"
        if section_info
        else "Document"
    )
    if on_event:
        on_event("info", f"Extracting {seg_label} ({len(segment_bytes) // 1024 or 1} KB)...")
    try:
        media_part, uploaded_file, tmp_path = _build_media_part(
            client=client,
            file_bytes=segment_bytes,
            filename=filename,
            resolved_mime=mime_type,
            content_type=content_type,
        )
        prompt_text = build_prompt(custom_prompt, section_info=section_info)
        text, used_lbl = _extract_part_with_fallback(
            client=client,
            media_part=media_part,
            prompt_text=prompt_text,
            primary_model=primary_model,
            timeout_seconds=timeout_seconds,
            on_event=on_event,
            segment_label=seg_label,
        )
        if on_event:
            on_event("success", f"Completed {seg_label} via {used_lbl} ({len(text)} chars)")
        return text, used_lbl
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        if uploaded_file is not None and getattr(uploaded_file, "name", None):
            try:
                client.files.delete(name=uploaded_file.name)
            except Exception:
                pass


def extract_exact_text(
    file_bytes: bytes,
    filename: str,
    mime_type: Optional[str] = None,
    custom_prompt: Optional[str] = None,
    model: Optional[str] = None,
    api_key: Optional[str] = None,
    sections_mode: str = "auto",
    on_event: Optional[Callable[[str, str], None]] = None,
) -> ExtractionResult:
    """Extract exact verbatim text by dividing PDFs into pages -> sections, and images into sections."""
    resolved_key = (api_key or os.getenv("GEMINI_API_KEY") or "").strip()
    if not resolved_key or resolved_key == "your_gemini_api_key_here":
        raise ValueError(
            "GEMINI_API_KEY is not configured. Add your key to the .env file (or enter it in Settings)."
        )

    resolved_mime = resolve_mime_type(filename, mime_type)
    resolved_model = (model or os.getenv("GEMINI_MODEL") or "gemini-3.8-flash").strip()
    per_call_timeout = float(os.getenv("GEMINI_TIMEOUT_SECONDS") or DEFAULT_PER_CALL_TIMEOUT_SECONDS)
    max_total_seconds = float(os.getenv("GEMINI_MAX_TOTAL_SECONDS") or DEFAULT_MAX_TOTAL_SECONDS)

    if on_event:
        on_event(
            "info",
            f"Starting extraction for '{filename}' (model={resolved_model}, sections={sections_mode})",
        )

    client = genai.Client(
        api_key=resolved_key,
        http_options={"timeout": int(per_call_timeout * 1000)},
    )

    start_time = time.perf_counter()
    deadline = start_time + max_total_seconds

    # Build ordered list of (page_index, section_index, bytes, mime, content_type, section_info)
    tasks: list[tuple[int, int, bytes, str, str, Optional[tuple[int, int, int, int]]]] = []
    page_count = 1

    if resolved_mime == "application/pdf":
        try:
            page_images = render_pdf_to_page_images(file_bytes)
            if on_event and page_images:
                on_event("info", f"PDF divided into {len(page_images)} page(s) at {PDF_RENDER_DPI} DPI")
        except Exception as exc:
            logger.warning("PyMuPDF failed to render PDF (%s); falling back to raw PDF", exc)
            if on_event:
                on_event("warn", f"PDF page rendering failed ({exc}); sending raw PDF")
            page_images = []

        if page_images:
            page_count = len(page_images)
            is_large_pdf = page_count > 5
            for p_idx, page_img in enumerate(page_images):
                sec_bytes_list = split_image_into_sections(
                    page_img,
                    sections_mode=sections_mode,
                    is_large_pdf=is_large_pdf,
                )
                total_secs = len(sec_bytes_list)
                if on_event:
                    on_event("info", f"Page {p_idx + 1}/{page_count} divided into {total_secs} active section(s)")
                for s_idx, sec_bytes in enumerate(sec_bytes_list):
                    tasks.append(
                        (
                            p_idx,
                            s_idx,
                            sec_bytes,
                            "image/png",
                            "image",
                            (p_idx + 1, page_count, s_idx + 1, total_secs),
                        )
                    )
        else:
            tasks.append((0, 0, file_bytes, "application/pdf", "document", None))
    else:
        try:
            with Image.open(io.BytesIO(file_bytes)) as img:
                sec_bytes_list = split_image_into_sections(img, sections_mode=sections_mode)
            total_secs = len(sec_bytes_list)
            if on_event:
                on_event("info", f"Image divided into {total_secs} active section(s)")
            for s_idx, sec_bytes in enumerate(sec_bytes_list):
                tasks.append(
                    (
                        0,
                        s_idx,
                        sec_bytes,
                        "image/png",
                        "image",
                        (1, 1, s_idx + 1, total_secs) if total_secs > 1 else None,
                    )
                )
        except Exception:
            tasks.append((0, 0, file_bytes, resolved_mime, "image", None))

    total_sections = len(tasks)
    ordered_results: dict[tuple[int, int], str] = {}
    used_models: list[str] = []

    if len(tasks) == 1:
        p_idx, s_idx, seg_bytes, seg_mime, seg_type, sec_info = tasks[0]
        remaining = max(10.0, deadline - time.perf_counter())
        txt, used_lbl = _extract_single_segment(
            client=client,
            segment_bytes=seg_bytes,
            filename=filename,
            mime_type=seg_mime,
            content_type=seg_type,
            custom_prompt=custom_prompt,
            section_info=sec_info,
            primary_model=resolved_model,
            timeout_seconds=min(per_call_timeout, remaining),
            on_event=on_event,
        )
        ordered_results[(p_idx, s_idx)] = txt
        used_models.append(used_lbl)
    else:
        workers = min(MAX_PARALLEL_WORKERS, len(tasks))
        if on_event:
            on_event("info", f"Processing {total_sections} section(s) with {workers} parallel worker(s)...")
        with ThreadPoolExecutor(max_workers=workers) as pool:
            future_map = {}
            for p_idx, s_idx, seg_bytes, seg_mime, seg_type, sec_info in tasks:
                remaining = max(10.0, deadline - time.perf_counter())
                fut = pool.submit(
                    _extract_single_segment,
                    client,
                    seg_bytes,
                    filename,
                    seg_mime,
                    seg_type,
                    custom_prompt,
                    sec_info,
                    resolved_model,
                    min(per_call_timeout, remaining),
                    on_event,
                )
                future_map[fut] = (p_idx, s_idx)
            for future, key in future_map.items():
                txt, used_lbl = future.result()
                ordered_results[key] = txt
                used_models.append(used_lbl)

    # Reassemble sections per page in exact top-to-bottom order
    page_texts: list[str] = []
    for p_idx in range(page_count):
        sec_keys = sorted(k for k in ordered_results if k[0] == p_idx)
        sec_parts = [ordered_results[k].strip("\r\n") for k in sec_keys if ordered_results[k].strip()]
        if sec_parts:
            page_texts.append("\n".join(sec_parts))

    extracted_text = "\n\n".join(page_texts)
    elapsed = round(time.perf_counter() - start_time, 2)
    lines = extracted_text.splitlines() if extracted_text else []
    words = extracted_text.split() if extracted_text else []

    # Report the primary or fallback model used
    unique_models = list(dict.fromkeys(used_models))
    model_summary = unique_models[0] if len(unique_models) == 1 else ", ".join(unique_models)

    if on_event:
        on_event(
            "success",
            f"Finished in {elapsed}s — {len(lines)} lines, {len(words)} words, {len(extracted_text)} chars",
        )

    return ExtractionResult(
        text=extracted_text,
        model=model_summary,
        elapsed_seconds=elapsed,
        line_count=len(lines),
        word_count=len(words),
        char_count=len(extracted_text),
        page_count=page_count,
        section_count=total_sections,
    )
