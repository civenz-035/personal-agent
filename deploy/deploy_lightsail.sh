#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP_DIR="${APP_DIR:-$SCRIPT_DIR}"
SERVICE_NAME="${SERVICE_NAME:-personal-agent}"
UNIT_SRC="$APP_DIR/deploy/${SERVICE_NAME}.service"
UNIT_DST="/etc/systemd/system/${SERVICE_NAME}.service"

cd "$APP_DIR"
git pull --ff-only

if [ ! -x ".venv/bin/python" ]; then
    rm -rf .venv
    python3 -m venv .venv
fi

if ! .venv/bin/python -m pip --version >/dev/null 2>&1; then
    .venv/bin/python -m ensurepip --upgrade
fi

.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements.txt
if [ -f requirements-dev.txt ]; then
    .venv/bin/python -m pip install -r requirements-dev.txt
fi

if [ ! -f ".env" ]; then
    cp .env.example .env
    echo "Created .env from .env.example — set PAR_API_TOKEN and APP_HOST before starting!"
fi

# Guard: duplicate keys and trailing commas silently break systemd EnvironmentFile.
dupes="$(grep -E '^[A-Za-z_][A-Za-z0-9_]*=' .env | cut -d= -f1 | sort | uniq -d || true)"
if [ -n "$dupes" ]; then
    echo "WARNING duplicate keys in .env: $(echo "$dupes" | tr '\n' ' ')"
fi
if grep -nE '^[A-Za-z_][A-Za-z0-9_]*=.*,[[:space:]]*$' .env; then
    echo "WARNING values above end with a comma — check .env"
fi

mkdir -p data

.venv/bin/python -m pytest -q

if ! command -v systemctl >/dev/null 2>&1; then
    echo "systemctl not available — start manually:"
    echo "  .venv/bin/python -m uvicorn app.main:app --host \${APP_HOST} --port \${APP_PORT}"
    exit 0
fi

if [ ! -f "$UNIT_SRC" ]; then
    echo "Missing unit template: $UNIT_SRC"
    exit 1
fi

if ! cmp -s "$UNIT_SRC" "$UNIT_DST"; then
    echo "Installing unit -> $UNIT_DST"
    sudo install -m 644 "$UNIT_SRC" "$UNIT_DST"
    sudo systemctl daemon-reload
fi

sudo systemctl enable "$SERVICE_NAME" >/dev/null 2>&1 || true
sudo systemctl restart "$SERVICE_NAME"
sleep 2
sudo systemctl --no-pager --full status "$SERVICE_NAME" | head -15

if command -v curl >/dev/null 2>&1; then
    host="$(grep -E '^APP_HOST=' .env | tail -1 | cut -d= -f2 | tr -d ' \r')"
    port="$(grep -E '^APP_PORT=' .env | tail -1 | cut -d= -f2 | tr -d ' \r')"
    [ -n "$host" ] || host="127.0.0.1"
    [ -n "$port" ] || port="8000"
    echo "Health check: http://${host}:${port}/api/health"
    curl -s -m 5 "http://${host}:${port}/api/health" || echo "health check failed"
    echo
fi
