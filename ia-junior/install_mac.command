#!/bin/bash
set -e
cd "$(dirname "$0")"
echo "=== Installation de IA Junior (macOS) ==="
if ! command -v python3 >/dev/null 2>&1; then
  echo "Python 3 est requis : https://www.python.org/downloads/"
  exit 1
fi
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install --upgrade pip
python3 -m pip install -r requirements.txt
python3 setup_model.py
python3 ia_junior.py
