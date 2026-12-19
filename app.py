"""Local-only FastAPI server for exact PDF & image text extraction."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from extractor import ALLOWED_MODELS, SYSTEM_INSTRUCTION, ExtractionResult, extract_exact_text

load_dotenv()
logger = logging.getLogger("exact_text_extractor")

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"

app = FastAPI(
    title="Exact Text Extractor",
    description="Local-only verbatim PDF & image text extraction using Gemini API",
    version="1.0.0",
)

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


def _safe_txt_filename(source_filename: str) -> str:
    """Build a sanitized '<stem>_extracted.txt' filename."""
    stem = Path(source_filename or "extracted").stem
    cleaned = re.sub(r"[^\w\-. ]+", "_", stem).strip() or "extracted"
    return f"{cleaned}_extracted.txt"


class DownloadRequest(BaseModel):
    text: str
    filename: str = "extracted.txt"


async def _run_extraction(
    file: UploadFile,
    custom_prompt: Optional[str],
    model: Optional[str],
    api_key: Optional[str],
    sections_mode: str = "auto",
) -> ExtractionResult:
    """Read uploaded file bytes and invoke exact text extraction with structured error mapping."""
    file_bytes = await file.read()
    if not file_bytes:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")

    try:
        return await run_in_threadpool(
            extract_exact_text,
            file_bytes=file_bytes,
            filename=file.filename or "upload",
            mime_type=file.content_type,
            custom_prompt=custom_prompt,
            model=model,
            api_key=api_key,
            sections_mode=sections_mode,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Extraction failed for %s", file.filename)
        msg = str(exc)
        lowered = msg.lower()
        if "timed out" in lowered or "timeout" in lowered:
            raise HTTPException(status_code=504, detail=f"Gemini API request timed out: {msg}") from exc
        if "429" in msg or "rate limit" in lowered or "quota" in lowered:
            raise HTTPException(status_code=429, detail=f"Gemini API rate limit/quota error: {msg}") from exc
        if "400" in msg or "invalid_request" in lowered or "unable to process input" in lowered:
            raise HTTPException(status_code=400, detail=f"Gemini API rejected the input: {msg}") from exc
        raise HTTPException(status_code=502, detail=f"Gemini API extraction failed: {msg}") from exc


@app.get("/")
async def index() -> FileResponse:
    """Serve the single-page web UI."""
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/favicon.ico", include_in_schema=False)
async def favicon() -> Response:
    """Return empty 204 for browser favicon requests to avoid 404 log noise."""
    return Response(status_code=204)


@app.get("/api/health")
async def health() -> JSONResponse:
    """Report server health and whether GEMINI_API_KEY is configured."""
    env_key = (os.getenv("GEMINI_API_KEY") or "").strip()
    configured = bool(env_key and env_key != "your_gemini_api_key_here")
    default_model = (os.getenv("GEMINI_MODEL") or "gemini-3.8-flash").strip()
    return JSONResponse(
        {
            "status": "ok",
            "api_key_configured": configured,
            "default_model": default_model,
            "models": ALLOWED_MODELS,
            "system_rules": SYSTEM_INSTRUCTION,
        }
    )


@app.post("/api/extract")
async def extract_endpoint(
    file: UploadFile = File(...),
    custom_prompt: Optional[str] = Form(default=""),
    model: Optional[str] = Form(default=None),
    api_key: Optional[str] = Form(default=None),
    sections_mode: str = Form(default="auto"),
) -> JSONResponse:
    """Extract exact verbatim text from an uploaded PDF or image."""
    result = await _run_extraction(file, custom_prompt, model, api_key, sections_mode)
    txt_filename = _safe_txt_filename(file.filename or "extracted")
    return JSONResponse(
        {
            "source_filename": file.filename,
            "filename": txt_filename,
            "text": result.text,
            "model": result.model,
            "elapsed_seconds": result.elapsed_seconds,
            "line_count": result.line_count,
            "word_count": result.word_count,
            "char_count": result.char_count,
            "page_count": result.page_count,
            "section_count": result.section_count,
        }
    )


@app.post("/api/extract-stream")
async def extract_stream_endpoint(
    file: UploadFile = File(...),
    custom_prompt: Optional[str] = Form(default=""),
    model: Optional[str] = Form(default=None),
    api_key: Optional[str] = Form(default=None),
    sections_mode: str = Form(default="auto"),
) -> StreamingResponse:
    """Stream real-time extraction log events (NDJSON) followed by final result or error."""
    file_bytes = await file.read()
    if not file_bytes:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")

    filename = file.filename or "upload"
    mime_type = file.content_type
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[Optional[str]] = asyncio.Queue()

    def emit(level: str, message: str) -> None:
        event = {
            "type": "log",
            "timestamp": datetime.now().strftime("%H:%M:%S"),
            "level": level,
            "message": message,
        }
        loop.call_soon_threadsafe(queue.put_nowait, json.dumps(event) + "\n")

    async def worker() -> None:
        try:
            result = await run_in_threadpool(
                extract_exact_text,
                file_bytes=file_bytes,
                filename=filename,
                mime_type=mime_type,
                custom_prompt=custom_prompt,
                model=model,
                api_key=api_key,
                sections_mode=sections_mode,
                on_event=emit,
            )
            payload = {
                "type": "result",
                "data": {
                    "source_filename": filename,
                    "filename": _safe_txt_filename(filename),
                    "text": result.text,
                    "model": result.model,
                    "elapsed_seconds": result.elapsed_seconds,
                    "line_count": result.line_count,
                    "word_count": result.word_count,
                    "char_count": result.char_count,
                    "page_count": result.page_count,
                    "section_count": result.section_count,
                },
            }
            await queue.put(json.dumps(payload) + "\n")
        except Exception as exc:
            logger.exception("Streaming extraction failed for %s", filename)
            await queue.put(json.dumps({"type": "error", "detail": str(exc)}) + "\n")
        finally:
            await queue.put(None)

    async def event_generator():
        task = asyncio.create_task(worker())
        try:
            while True:
                item = await queue.get()
                if item is None:
                    break
                yield item
        finally:
            if not task.done():
                task.cancel()

    return StreamingResponse(event_generator(), media_type="application/x-ndjson")


@app.post("/api/extract-txt")
async def extract_txt_endpoint(
    file: UploadFile = File(...),
    custom_prompt: Optional[str] = Form(default=""),
    model: Optional[str] = Form(default=None),
    api_key: Optional[str] = Form(default=None),
    sections_mode: str = Form(default="auto"),
) -> Response:
    """Extract exact verbatim text and return it directly as a downloadable .txt file."""
    result = await _run_extraction(file, custom_prompt, model, api_key, sections_mode)
    txt_filename = _safe_txt_filename(file.filename or "extracted")
    return Response(
        content=result.text.encode("utf-8"),
        media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{txt_filename}"'},
    )


@app.post("/api/download-txt")
async def download_txt_endpoint(payload: DownloadRequest) -> Response:
    """Return provided text as a UTF-8 .txt file download."""
    txt_filename = _safe_txt_filename(payload.filename)
    return Response(
        content=payload.text.encode("utf-8"),
        media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{txt_filename}"'},
    )


if __name__ == "__main__":
    import uvicorn

    default_host = "0.0.0.0" if os.getenv("RENDER") else "127.0.0.1"
    host = os.getenv("HOST", default_host)
    port = int(os.getenv("PORT", "5000"))
    uvicorn.run("app:app", host=host, port=port, reload=False)
