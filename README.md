# Exact Text Extractor (Local-Only)

A local-only web application for **exact, verbatim text extraction** from PDFs and images using the **Google Gemini API (`google-genai` Interactions API)** with high-resolution media processing (`resolution: "high"`, `temperature: 0.0`).

## Features

- **Verbatim Text Extraction**: Configured with strict system instructions and `temperature=0.0` so no lines are skipped, no words are modified, and no spellings are altered.
- **PDF & Image Support**: Supports `.pdf`, `.png`, `.jpg`, `.jpeg`, `.webp`, `.gif`, `.bmp`, `.tif`, `.tiff`. Automatically uses inline base64 for files ≤ 10 MB and the Gemini Files API for larger files.
- **Prompt Changes Column**: Dedicated **Prompt Changes / Custom Instructions** panel in the UI where you can add custom extraction instructions or use quick preset chips.
- **Final `.txt` Output**: Live preview with line/word/character counts, one-click clipboard copy, and direct `<filename>_extracted.txt` download.
- **Local-Only & Team-Shareable**: Binds strictly to `127.0.0.1` (`localhost`) by default. Share the project folder or Git repo with teammates and they can run it on their own machine in under a minute.

---

## Quick Start (For You & Teammates)

### Prerequisites
- **Python 3.10+**
- A **Gemini API Key** from [Google AI Studio](https://aistudio.google.com/apikey)

### Option A: One-Click Launch
- **Windows**: Double-click `start.bat` (or run `.\start.bat` in PowerShell/CMD).
- **macOS / Linux**: Run `chmod +x start.sh && ./start.sh`.

### Option B: Manual Setup
```bash
# 1. Create and activate a virtual environment
python -m venv .venv
# Windows:
.venv\Scripts\activate
# macOS/Linux:
source .venv/bin/activate

# 2. Install dependencies
pip install -r requirements.txt

# 3. Configure your API key
cp .env.example .env
# Edit .env and set GEMINI_API_KEY=your_actual_key

# 4. Run the local server
python app.py
```

Open your browser to: **http://127.0.0.1:5000**

---

## Sharing With Teammates

1. Share this project folder (or push to your team's Git repository — `.env` and `.venv/` are already in `.gitignore`).
2. Each teammate creates their own `.env` from `.env.example` and adds their own `GEMINI_API_KEY` (or pastes it in the UI's optional **API Key Override** box).
3. They run `start.bat` (Windows) or `./start.sh` (macOS/Linux) and access `http://127.0.0.1:5000` on their own local machine.

---

## API Endpoints

- `GET /` — Web UI
- `GET /api/health` — Server status, model list, and API key configuration status
- `POST /api/extract` — Multipart upload (`file`, `custom_prompt`, `model`, `api_key`) returning JSON with extracted text & stats
- `POST /api/extract-txt` — Multipart upload returning the final `.txt` file directly as an attachment
- `POST /api/download-txt` — JSON `{ "text": "...", "filename": "..." }` returning a UTF-8 `.txt` download
