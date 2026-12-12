#!/usr/bin/env bash
# Build and deploy the Baileys WhatsApp gateway on dice-lab.
# Safe to run repeatedly: keeps the paired session (creds on disk survive restarts).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP_DIR="${APP_DIR:-$SCRIPT_DIR}"
GW_DIR="$APP_DIR/whatsapp-gateway"
SERVICE_NAME="${SERVICE_NAME:-whatsapp-gateway}"
UNIT_SRC="$APP_DIR/deploy/${SERVICE_NAME}.service"
UNIT_DST="/etc/systemd/system/${SERVICE_NAME}.service"

cd "$APP_DIR"
git pull --ff-only

if [ ! -d "$GW_DIR/node_modules" ]; then
    (cd "$GW_DIR" && npm ci)
fi

echo "Building gateway (tsc)..."
(cd "$GW_DIR" && npm run build)

if ! cmp -s "$UNIT_SRC" "$UNIT_DST"; then
    echo "Installing unit -> $UNIT_DST"
    sudo install -m 644 "$UNIT_SRC" "$UNIT_DST"
    sudo systemctl daemon-reload
fi

sudo systemctl enable "$SERVICE_NAME" >/dev/null 2>&1 || true
sudo systemctl restart "$SERVICE_NAME"
sleep 4

sudo systemctl --no-pager --full status "$SERVICE_NAME" | head -14
echo
echo "Health:"
curl -s -m 5 http://localhost:3001/health || echo "health check failed"
echo
echo "Tip: logs are in journald now -> journalctl -u $SERVICE_NAME -f"
