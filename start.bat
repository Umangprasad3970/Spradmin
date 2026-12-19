@echo off
setlocal

echo ============================================
echo   Exact Text Extractor - Local Setup ^& Run
echo ============================================

if not exist ".venv" (
    echo Creating Python virtual environment...
    python -m venv .venv
)

call .venv\Scripts\activate.bat

echo Installing/updating dependencies...
python -m pip install --upgrade pip >nul
pip install -r requirements.txt

if not exist ".env" (
    copy .env.example .env >nul
    echo.
    echo [IMPORTANT] Created .env from .env.example.
    echo Please open .env and set your GEMINI_API_KEY, or enter it in the UI Override box.
    echo.
)

echo Starting local server at http://127.0.0.1:5000
echo Press Ctrl+C to stop.
python app.py
