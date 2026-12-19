"""Unit tests for Exact Text Extractor backend and Gemini integration."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from app import app
from extractor import BASE_USER_PROMPT, build_prompt, resolve_mime_type

client = TestClient(app)


def test_health_endpoint() -> None:
    res = client.get("/api/health")
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "ok"
    assert "gemini-3.8-flash" in data["models"]
    assert "Include every line of text" in data["system_rules"]


def test_index_serves_html() -> None:
    res = client.get("/")
    assert res.status_code == 200
    assert "Exact Text Extractor" in res.text
    assert "Prompt Changes / Custom Instructions" in res.text


def test_resolve_mime_type() -> None:
    assert resolve_mime_type("scan.pdf") == "application/pdf"
    assert resolve_mime_type("photo.JPG") == "image/jpeg"
    assert resolve_mime_type("page.png") == "image/png"


def test_build_prompt_combines_custom_instructions() -> None:
    assert build_prompt("") == BASE_USER_PROMPT
    combined = build_prompt("Preserve table columns")
    assert BASE_USER_PROMPT in combined
    assert "Preserve table columns" in combined


@patch("extractor.genai.Client")
def test_extract_endpoint_returns_verbatim_text(mock_client_cls: MagicMock) -> None:
    expected_text = "Line 1: Exact text\nLine 2: Teh misspelled word stays intact."
    mock_client = MagicMock()
    mock_client.interactions.create.return_value = SimpleNamespace(output_text=expected_text)
    mock_client_cls.return_value = mock_client

    res = client.post(
        "/api/extract",
        files={"file": ("sample.png", b"\x89PNG\r\n\x1a\nfake", "image/png")},
        data={
            "custom_prompt": "Keep exact line breaks",
            "model": "gemini-3.8-flash",
            "api_key": "test-key-123",
        },
    )

    assert res.status_code == 200
    payload = res.json()
    assert payload["text"] == expected_text
    assert payload["filename"] == "sample_extracted.txt"
    assert payload["line_count"] == 2
    assert payload["model"] == "gemini-3.8-flash"

    call_kwargs = mock_client.interactions.create.call_args.kwargs
    assert call_kwargs["generation_config"] == {"temperature": 0.0}
    assert call_kwargs["store"] is False
    assert call_kwargs["input"][0]["resolution"] == "high"
    assert call_kwargs["input"][0]["type"] == "image"


@patch("extractor.genai.Client")
def test_extract_txt_endpoint_downloads_txt_file(mock_client_cls: MagicMock) -> None:
    expected_text = "Invoice #1042\nTotal: $99.00"
    mock_client = MagicMock()
    mock_client.interactions.create.return_value = SimpleNamespace(output_text=expected_text)
    mock_client_cls.return_value = mock_client

    res = client.post(
        "/api/extract-txt",
        files={"file": ("invoice.pdf", b"%PDF-1.4 fake", "application/pdf")},
        data={"api_key": "test-key-123"},
    )

    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/plain")
    assert 'filename="invoice_extracted.txt"' in res.headers["content-disposition"]
    assert res.text == expected_text


@patch("extractor.time.sleep", return_value=None)
@patch("extractor.genai.Client")
def test_503_falls_back_to_next_available_model(
    mock_client_cls: MagicMock, _mock_sleep: MagicMock
) -> None:
    expected_text = "Fallback model succeeded."
    mock_client = MagicMock()
    mock_client.interactions.create.side_effect = [
        Exception("Error code: 503 - {'error': {'message': 'high demand', 'code': 'service_unavailable'}}"),
        Exception("Error code: 503 - {'error': {'message': 'high demand', 'code': 'service_unavailable'}}"),
        SimpleNamespace(output_text=expected_text),
    ]
    mock_client_cls.return_value = mock_client

    res = client.post(
        "/api/extract",
        files={"file": ("doc.png", b"\x89PNG\r\n\x1a\nfake", "image/png")},
        data={"model": "gemini-3.8-flash", "api_key": "test-key-123"},
    )

    assert res.status_code == 200
    payload = res.json()
    assert payload["text"] == expected_text
    assert payload["model"] == "gemini-3.7-flash (fallback)"


@patch("extractor.genai.Client")
def test_large_pdf_is_divided_into_pages_and_sections(mock_client_cls: MagicMock) -> None:
    import pymupdf

    doc = pymupdf.open()
    for p in range(2):
        page = doc.new_page(width=400, height=600)
        page.insert_text((40, 60), f"Page {p + 1} Band 1")
        page.insert_text((40, 210), f"Page {p + 1} Band 2")
        page.insert_text((40, 360), f"Page {p + 1} Band 3")
        page.insert_text((40, 510), f"Page {p + 1} Band 4")
    pdf_bytes = doc.tobytes()
    doc.close()

    mock_client = MagicMock()
    mock_client.interactions.create.side_effect = [
        SimpleNamespace(output_text=f"Chunk {i + 1}") for i in range(8)
    ]
    mock_client_cls.return_value = mock_client

    res = client.post(
        "/api/extract",
        files={"file": ("big.pdf", pdf_bytes, "application/pdf")},
        data={"api_key": "test-key-123", "sections_mode": "4"},
    )

    assert res.status_code == 200
    payload = res.json()
    assert payload["page_count"] == 2
    assert payload["section_count"] == 8
    assert mock_client.interactions.create.call_count == 8


@patch("extractor.genai.Client")
def test_single_image_divided_into_10_sections(mock_client_cls: MagicMock) -> None:
    import io
    from PIL import Image

    img = Image.new("RGB", (600, 2000), color="white")
    from PIL import ImageDraw

    draw = ImageDraw.Draw(img)
    for band in range(10):
        y = band * 200 + 80
        draw.rectangle([40, y, 560, y + 20], fill="black")
    buf = io.BytesIO()
    img.save(buf, format="PNG")

    mock_client = MagicMock()
    mock_client.interactions.create.side_effect = [
        SimpleNamespace(output_text=f"Section {i + 1}") for i in range(10)
    ]
    mock_client_cls.return_value = mock_client

    res = client.post(
        "/api/extract",
        files={"file": ("tall.png", buf.getvalue(), "image/png")},
        data={"api_key": "test-key-123", "sections_mode": "10"},
    )

    assert res.status_code == 200
    payload = res.json()
    assert payload["page_count"] == 1
    assert payload["section_count"] == 10
    assert mock_client.interactions.create.call_count == 10
    assert "Section 1" in payload["text"]
    assert "Section 10" in payload["text"]


@patch("extractor.genai.Client")
def test_extract_stream_emits_log_events_and_result(mock_client_cls: MagicMock) -> None:
    import json

    mock_client = MagicMock()
    mock_client.interactions.create.return_value = SimpleNamespace(output_text="Streamed text")
    mock_client_cls.return_value = mock_client

    res = client.post(
        "/api/extract-stream",
        files={"file": ("doc.png", b"\x89PNG\r\n\x1a\nfake", "image/png")},
        data={"api_key": "test-key-123"},
    )

    assert res.status_code == 200
    events = [json.loads(line) for line in res.text.strip().splitlines() if line.strip()]
    log_events = [e for e in events if e["type"] == "log"]
    result_events = [e for e in events if e["type"] == "result"]
    assert len(log_events) >= 3
    assert len(result_events) == 1
    assert result_events[0]["data"]["text"] == "Streamed text"
