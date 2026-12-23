#!/usr/bin/env bash
set -euo pipefail

sudo apt-get update
sudo apt-get install -y python3 python3-venv python3-pip

python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r requirements.txt
.venv/bin/playwright install chromium
.venv/bin/playwright install-deps chromium

[ -f .env ] || cp .env.example .env
[ -f config/settings.yaml ] || cp config/settings.example.yaml config/settings.yaml

echo "[DONE] Linux installation complete."
