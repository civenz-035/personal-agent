# Personal Agent Runtime (PAR)

A small, modular agent runtime built with Python, FastAPI, SQLite, and an OpenAI-compatible Bedrock Mantle proxy. The repository is organized as a learning project: each milestone adds one runtime capability and has focused tests under `tests/`.

## Quick start

Python 3.10+ is recommended.

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
set -a && source .env && set +a
uvicorn app.main:app --host "$APP_HOST" --port "$APP_PORT" --reload
```

On Windows PowerShell, install `requirements-dev.txt` for tests and start the app with:

```powershell
python -m pip install -r requirements-dev.txt
./run.ps1
```

Open <http://127.0.0.1:8000/ui/> for the chat UI. `/` redirects there, and `/docs` still serves the interactive API documentation.

### Access from other Tailscale devices

Bind the app to this machine's Tailscale address so every node in the tailnet can reach it. On this machine the node is `window` at `100.69.181.45`, and `.env` sets:

```
APP_HOST=100.69.181.45
```

Restart with `./run.ps1`, then open <http://100.69.181.45:8000/ui/> from any tailnet device. With this bind address `127.0.0.1` no longer serves the app (tailnet only), which keeps it off the local LAN.

> **Security:** the app has no login. Anyone on the tailnet who can reach the port can use the agent, read/write workspace files, and approve pending tool calls. Restrict it with Tailscale ACLs, or turn Tailscale off on untrusted devices.

The provider connects to the configured model proxy. Set `MODEL_BASE_URL` to the proxy address and `MODEL_NAME` to a model exposed by that proxy. `.env` is a template; the application reads process environment variables and does not load the file itself (`run.ps1` loads it for convenience).

Health check:

```bash
curl http://127.0.0.1:8000/api/health
```

## Configuration

All settings are read by `app.config.AppSettings`. The process takes one settings snapshot when the application starts.

| Variable | Default | Purpose |
| --- | --- | --- |
| `APP_NAME` | `Personal Agent Runtime` | FastAPI application title |
| `APP_ENV` | `development` | Environment label for deployment configuration |
| `APP_HOST` | `127.0.0.1` | Uvicorn bind address |
| `APP_PORT` | `8000` | Uvicorn port |
| `MODEL_BASE_URL` | `http://100.119.5.0:4098` | OpenAI-compatible Bedrock Mantle proxy URL |
| `BEDROCK_PROXY_URL` | unset | Legacy alias; takes precedence over `MODEL_BASE_URL` |
| `MODEL_API_KEY` | unset | Optional Bearer token for proxies that require one |
| `MODEL_NAME` | `deepseek.v3.1` | Default model identifier |
| `MODEL_TIMEOUT_SEC` | `300` | Model request timeout |
| `WORKSPACE_ROOT` | current directory | Root accessible to file and shell tools |
| `SESSIONS_DB_PATH` | `data/sessions.db` | Conversation history database |
| `APPROVALS_DB_PATH` | `data/approvals.db` | Pending human approvals database |
| `TRACES_DB_PATH` | `data/traces.db` | Run trace database |

Relative paths are resolved from the process working directory. Keep `.env` private; it is ignored by Git.

The Bedrock Mantle proxy at `100.119.5.0:4098` currently does not validate an incoming API key, so leave `MODEL_API_KEY` empty when using it. Restrict proxy access with Tailscale ACLs: its `/shutdown` control endpoint is also unauthenticated.

## Runtime capabilities

- **Web UI:** chat-first single-page UI at `/ui/` in a dark neutral theme (OpenCode-style grays). Full-height layout with no page scroll: sidebar slides in/out, tools and settings live in dropdown menus, pending approvals slide over from the right, and only the transcript scrolls. Answers stream token by token with a typing caret, the transcript auto-follows new output until you scroll up (then a jump-to-latest button appears), and the work log stays collapsed per message. No build step and no CDN, so it works offline.
- **Agent loop:** bounded tool-use cycle, configurable step limit, provider abstraction, and event streaming over Server-Sent Events.
- **Tools:** calculator, current time, workspace file read/write/list/search, and shell command execution. File and shell tools are rooted at `WORKSPACE_ROOT`.
- **Tool access:** `enabled_tools` limits both the schemas shown to the model and the tools the runtime will execute. Unknown tool names are rejected.
- **Human approval:** write and dangerous tools pause for approval. Pending runs retain their tool allowlist and mesh setting when resumed.
- **Memory:** optional multi-turn sessions stored in SQLite; context history and tool output are capped.
- **Observability:** retry policy and SQLite traces record run timing, token usage, tool names, and errors.
- **Agent mesh:** optional coordinator delegation to read-only researcher and math specialist profiles.

## HTTP endpoints

| Method | Endpoint | Purpose |
| --- | --- | --- |
| `GET` | `/api/health` | Service health |
| `POST` | `/api/chat` | Direct model chat |
| `POST` | `/api/agent/run` | Run the agent |
| `POST` | `/api/agent/run/stream` | Stream agent events as SSE |
| `GET` | `/api/agent/tools` | List built-in tool schemas |
| `GET` | `/api/agent/mesh` | List specialist profiles |
| `GET` | `/api/agent/sessions` | List saved sessions |
| `GET` / `DELETE` | `/api/agent/sessions/{session_id}` | Read or delete a session |
| `GET` | `/api/agent/approvals` | List pending approvals |
| `POST` | `/api/agent/approvals/{run_id}` | Approve or reject a pending run |
| `GET` | `/api/agent/traces` | List recent traces |
| `GET` | `/api/agent/traces/{trace_id}` | Inspect one trace |

Interactive API documentation is available at `/docs` while the server is running.

## Project status

`session_joint.md` is the working handoff: what is finished, what is known to be rough, and what to pick up next. Read it before changing behavior that the UI depends on (streaming, scrolling, approvals).

## Tests

Install the test dependency and run the project suite with:

```bash
python -m pip install -r requirements-dev.txt
python -m pytest
```

`pytest.ini` limits collection to `tests/` and ignores `test_provider.py`, which is a manual live-proxy smoke script. The suite uses scripted providers for deterministic runtime behavior and does not require a live model proxy.
