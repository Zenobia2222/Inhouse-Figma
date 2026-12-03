#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PORT="${PORT:-8000}"

if [ ! -f "$ROOT/frontend/dist/index.html" ]; then
  echo "[1/2] Building React frontend bundle..."
  (cd "$ROOT/frontend" && npm ci && npm run build)
fi

if [ ! -d "$ROOT/backend/.venv" ]; then
  echo "[setup] Creating Python virtual environment..."
  python3 -m venv "$ROOT/backend/.venv"
  "$ROOT/backend/.venv/bin/pip" install -r "$ROOT/backend/requirements.txt"
fi

echo "[2/2] Starting ProtoForge on http://0.0.0.0:$PORT ..."
cd "$ROOT/backend"
exec "$ROOT/backend/.venv/bin/uvicorn" app.main:app --host 0.0.0.0 --port "$PORT" --workers 1
