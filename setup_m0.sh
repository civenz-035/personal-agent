#!/usr/bin/env bash
h="/mnt/data"


set -euo pipefail

PROJECT_DIR="${h}/projects/personal-agent"

echo "=== [PAR v0.1] 1. Updating APT & Installing System Packages ==="
sudo apt update
sudo apt install -y python3 python3-venv python3-pip git curl

echo "=== [PAR v0.1] 2. Creating Project Directory & Virtual Environment ==="
mkdir -p "${PROJECT_DIR}"
cd "${PROJECT_DIR}"

if [ ! -d ".venv" ]; then
  python3 -m venv .venv
fi

# shellcheck disable=SC1091
source .venv/bin/activate

echo "Python version: $(python --version)"
echo "Pip version:    $(pip --version)"

echo "=== [PAR v0.1] 3. Creating Modular Directory Structure ==="
mkdir -p \
  app/api/routes \
  app/core \
  app/providers \
  app/tools/builtin \
  app/memory \
  app/mesh \
  app/security \
  app/observability \
  web/css \
  web/js \
  data \
  tests \
  config

touch \
  app/__init__.py \
  app/api/__init__.py \
  app/api/routes/__init__.py \
  app/core/__init__.py \
  app/providers/__init__.py \
  app/tools/__init__.py \
  app/tools/builtin/__init__.py \
  app/memory/__init__.py \
  app/mesh/__init__.py \
  app/security/__init__.py \
  app/observability/__init__.py \
  tests/__init__.py \
  data/.gitkeep

echo "=== [PAR v0.1] 4. Writing M0 Files ==="
cat <<'EOF' > requirements.txt
fastapi
uvicorn[standard]
EOF

cat <<'EOF' > app/api/routes/health.py
from fastapi import APIRouter

router = APIRouter()


@router.get("/health")
async def health_check():
    return {
        "status": "ok",
        "service": "personal-agent",
        "version": "0.1.0",
    }
EOF

cat <<'EOF' > app/main.py
from fastapi import FastAPI
from app.api.routes import health

app = FastAPI(
    title="Personal Agent Runtime",
    description="My own modular AI Agent",
    version="0.1.0",
)

app.include_router(health.router, prefix="/api")
EOF

cat <<'EOF' > .env.example
APP_NAME="Personal Agent Runtime"
APP_ENV=development
APP_HOST=127.0.0.1
APP_PORT=8000

MODEL_BASE_URL=http://100.119.5.0:4098
MODEL_API_KEY=
MODEL_NAME=deepseek.v3.1
MODEL_TIMEOUT_SEC=300

WORKSPACE_ROOT=.
SESSIONS_DB_PATH=data/sessions.db
APPROVALS_DB_PATH=data/approvals.db
TRACES_DB_PATH=data/traces.db
EOF

if [ ! -f ".env" ]; then
  cp .env.example .env
fi

cat <<'EOF' > .gitignore
.venv/
__pycache__/
*.py[cod]

.env
data/*
!data/.gitkeep

.pytest_cache/
.coverage
EOF

if [ ! -f README.md ]; then
cat <<'EOF' > README.md
# Personal Agent Runtime (PAR) v0.1

A modular, model-independent personal AI agent built with Python + FastAPI on Ubuntu 24.04.

## M0 Quick Start

    source .venv/bin/activate
    uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload

Health check:

    curl http://127.0.0.1:8000/api/health
EOF
fi

echo "=== [PAR v0.1] 5. Installing Python Dependencies ==="
pip install --upgrade pip
pip install -r requirements.txt

if [ ! -d ".git" ]; then
  git init
fi

echo ""
echo "M0 setup complete at: ${PROJECT_DIR}"
echo "Next: run ./run_m0.sh in one terminal, then ./verify_m0.sh in another."
