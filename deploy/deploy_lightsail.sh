#!/usr/bin/env bash
set -euo pipefail

APP_DIR="${/mnt/data/projects/personal-agent}"
SERVICE_NAME="${SERVICE_NAME:-personal-agent}"
/mnt/data/projects/personal-agent
cd "$APP_DIR"
git pull --ff-only

if [ ! -d ".venv" ]; then
    python3 -m venv .venv
fi

.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r requirements.txt

if [ ! -f ".env" ]; then
    cp .env.example .env
    echo "Created .env from .env.example — set PAR_API_TOKEN and APP_HOST before starting!"
fi

.venv/bin/python -m pytest -q

if command -v systemctl >/dev/null 2>&1 && systemctl list-unit-files | grep -q "^${SERVICE_NAME}.service"; then
    sudo systemctl restart "$SERVICE_NAME"
    sudo systemctl status "$SERVICE_NAME" --no-pager
else
    echo "Service '${SERVICE_NAME}' not installed yet."
    echo "Install with: sudo cp deploy/personal-agent.service /etc/systemd/system/ && sudo systemctl enable --now ${SERVICE_NAME}"
fi

