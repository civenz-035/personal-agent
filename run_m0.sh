#!/usr/bin/env bash
# ------------------------------------------------------------
# File: run_m0.sh
# ------------------------------------------------------------
h="/mnt/data"

set -euo pipefail

PROJECT_DIR="${h}/projects/personal-agent"
cd "${PROJECT_DIR}"

# shellcheck disable=SC1091
source .venv/bin/activate
if [ -f .env ]; then
  set -a
  # shellcheck disable=SC1091
  source .env
  set +a
fi

exec uvicorn app.main:app \
  --host "${APP_HOST:-127.0.0.1}" \
  --port "${APP_PORT:-8000}" \
  --reload 


