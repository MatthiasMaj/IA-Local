#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
echo "=== Installation de IA Junior (Linux) ==="
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install --upgrade pip
python3 -m pip install -r requirements.txt
python3 setup_model.py
python3 ia_junior.py
