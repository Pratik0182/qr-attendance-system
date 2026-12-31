#!/usr/bin/env bash
set -euo pipefail

if [ ! -x "venv/bin/python" ]; then
  echo "Creating virtual environment..."
  python3 -m venv venv
  ./venv/bin/python -m pip install --upgrade pip
  ./venv/bin/python -m pip install -r requirements.txt
fi

export APP_ENV=development
export SEED_DEMO=1
export SKIP_NETWORK_CHECK=true

echo "Initializing demo database (if empty)..."
./venv/bin/python -m scripts.init_db

echo "Starting QR Attendance at http://127.0.0.1:8000 ..."
exec ./venv/bin/python -m uvicorn main:app --reload --host 127.0.0.1 --port 8000
