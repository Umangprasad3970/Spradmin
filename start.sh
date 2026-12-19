#!/usr/bin/env bash
set -euo pipefail

echo "============================================"
echo "  Exact Text Extractor - Local Setup & Run"
echo "============================================"

if [ ! -d ".venv" ]; then
  echo "Creating Python virtual environment..."
  python3 -m venv .venv
fi

source .venv/bin/activate

echo "Installing/updating dependencies..."
python -m pip install --upgrade pip >/dev/null
pip install -r requirements.txt

if [ ! -f ".env" ]; then
  cp .env.example .env
  echo ""
  echo "[IMPORTANT] Created .env from .env.example."
  echo "Please open .env and set your GEMINI_API_KEY, or enter it in the UI Override box."
  echo ""
fi

echo "Starting local server at http://127.0.0.1:5000"
echo "Press Ctrl+C to stop."
python app.py
