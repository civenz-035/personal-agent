# Personal Agent Runtime (PAR) v0.1

A modular, model-independent personal AI agent built with Python + FastAPI on Ubuntu 24.04.

## M0 Quick Start

    source .venv/bin/activate
    uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload

Health check:

    curl http://127.0.0.1:8000/api/health
