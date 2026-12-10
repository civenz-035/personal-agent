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

exec uvicorn app.main:app \
  --host 127.0.0.1 \
  --port 8000 \
  --reload 


