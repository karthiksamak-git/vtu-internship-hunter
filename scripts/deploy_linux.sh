#!/usr/bin/env bash
set -euo pipefail

SERVICE_FILE="deployment/vtu-internship-hunter.service"
sudo cp "$SERVICE_FILE" /etc/systemd/system/vtu-internship-hunter.service
sudo systemctl daemon-reload
sudo systemctl enable vtu-internship-hunter
sudo systemctl restart vtu-internship-hunter
sudo systemctl status vtu-internship-hunter --no-pager
