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

### Deploy on the Linux box (LightSail + systemd)

The host `dice-lab` keeps the repo at `/home/ubuntu/personal-agent`. One command does the whole deploy:

```bash
cd /home/ubuntu/personal-agent
./deploy/deploy_lightsail.sh
```

It pulls `master`, refreshes `.venv`, warns about duplicate keys or trailing commas in `.env`, runs the tests, installs `deploy/personal-agent.service` when it changed, restarts the unit, then health-checks it.

The unit hard-codes real paths, so update it whenever the repo moves:

| Setting | Value |
| --- | --- |
| `WorkingDirectory` | `/home/ubuntu/personal-agent` |
| `EnvironmentFile` | `/home/ubuntu/personal-agent/.env` |
| `ExecStart` | `.venv/bin/python -m uvicorn app.main:app --host ${APP_HOST} --port ${APP_PORT}` |

Systemd gotchas that each cost a debug session:

- `Environment=` lines placed before `EnvironmentFile=` act as defaults; the file wins.
- Duplicate keys in `.env`: the **last** one wins. A trailing comma (`APP_HOST=100.119.5.0,`) is not stripped and becomes an invalid bind address.
- `APP_ENV=production` with an empty `PAR_API_TOKEN` fails validation at startup and crash-loops. A tailnet-only box without auth uses `APP_ENV=development`.
- `Failed to load environment files: No such file or directory` usually means the paths in the unit are wrong, not that `.env` is broken.

Logs and status:

```bash
sudo journalctl -u personal-agent -n 50 -o cat
systemctl status personal-agent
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
| `PROMPTS_DIR` | `data/prompts` | Folder holding `SOUL.md` and `AGENTS.md` (system prompt files) |
| `PAR_API_TOKEN` | unset | Optional Admin Bearer/API-Key token (enables auth when set) |
| `PAR_READONLY_TOKEN` | unset | Optional Read-Only Bearer/API-Key token (`READER` role) |

Relative paths are resolved from the process working directory. Keep `.env` private; it is ignored by Git.

### System prompt files (SOUL.md / AGENTS.md)

The core prompt is built from three layers:

1. `DEFAULT_SYSTEM_PROMPT` in `app/core/agent.py` — tool and safety rules (never removed).
2. `SOUL.md` — identity, language, and tone.
3. `AGENTS.md` — working rules and conventions.

Both files live in `PROMPTS_DIR` (default `data/prompts`, git-ignored so each machine keeps its own persona) and are created from a Thai template on first start. Edit them in the UI: **ตั้งค่า → แก้ system prompt (SOUL / AGENTS)**. Saving applies to the next run without a restart; the layer is capped at 8,000 characters.

Tool guardrails: `write_file` refuses any path inside the prompt folder, and `run_command` rejects commands that mention it, so the agent cannot rewrite its own rules. That guard is best-effort for the shell; treat prompt edits as human-only.

The Bedrock Mantle proxy at `100.119.5.0:4098` currently does not validate an incoming API key, so leave `MODEL_API_KEY` empty when using it. Restrict proxy access with Tailscale ACLs: its `/shutdown` control endpoint is also unauthenticated.

## Runtime capabilities

- **Web UI:** chat-first single-page UI at `/ui/` in a dark neutral theme (OpenCode-style grays). Full-height layout with no page scroll: sidebar slides in/out, tools and settings live in dropdown menus, pending approvals slide over from the right, and only the transcript scrolls. Answers stream token by token with a typing caret, the transcript auto-follows new output until you scroll up (then a jump-to-latest button appears), and the work log stays collapsed per message. No build step and no CDN, so it works offline.
- **Agent loop:** bounded tool-use cycle, configurable step limit, provider abstraction, run-level timeout, active run cancellation, and event streaming over Server-Sent Events.
- **Auth & RBAC:** optional `PAR_API_TOKEN` (`ADMIN`) and `PAR_READONLY_TOKEN` (`READER`) via `Authorization: Bearer` or `X-API-Key`. Open in local dev mode when unset.
- **Model catalog:** `GET /api/agent/models` queries the proxy `/v1/models` with safe fallback; the Web UI composer has a persistent model picker (next to `+`).
- **Composer attachments:** `+` attaches a workspace file as context. It is sent as `workspace_context` with the next message, then cleared (max 5 files, 64KB each).
- **Tools:** calculator, current time, workspace file read/write/list/search, and shell command execution. File and shell tools are rooted at `WORKSPACE_ROOT`.
- **Tool access:** `enabled_tools` limits both the schemas shown to the model and the tools the runtime will execute. Unknown tool names are rejected.
- **Human approval:** write and dangerous tools pause for approval. Pending runs retain their tool allowlist and mesh setting when resumed.
- **Memory:** optional multi-turn sessions stored in SQLite; context history and tool output are capped.
- **Observability:** retry policy and SQLite traces record run timing, token usage, tool names, and errors.
- **Agent mesh:** optional coordinator delegation to read-only researcher and math specialist profiles.
- **Editable persona:** `SOUL.md` (identity, language, tone) and `AGENTS.md` (working rules) are appended to the system prompt and edited from Settings > "แก้ system prompt" in the UI.
- **Channel Gateway:** receive and send messages via WhatsApp (Cloud API or Baileys). See below.

## WhatsApp Gateway

Personal-Agent supports WhatsApp integration through two channels:

### Option 1: WhatsApp Cloud API (Official)

Uses Meta's official Business API. Requires:
- Meta Business account
- Verified phone number
- WhatsApp Business app

See `docs/WHATSAPP_SETUP.md` for setup instructions.

### Option 2: Baileys Gateway (Unofficial, Free)

Self-hosted WhatsApp Web connection using [@whiskeysockets/baileys](https://github.com/WhiskeySockets/Baileys).

**Features:**
- Free - No API costs
- No Meta Business account required
- Works with personal WhatsApp number
- QR code authentication

**Setup:**

```bash
# 1. Install and start the Node.js gateway
cd whatsapp-gateway
npm install
npm run dev

# 2. Scan QR code with WhatsApp (Settings → Linked Devices)

# 3. Configure Personal-Agent
# Add to .env:
BAILEYS_GATEWAY_URL=http://localhost:3001
```

**How it works:**

```
WhatsApp → Baileys Gateway (Node.js) → Personal-Agent (Python) → AI Response → Baileys → WhatsApp
```

**Endpoints:**

| Method | Endpoint | Purpose |
| --- | --- | --- |
| `POST` | `/api/channels/baileys/webhook` | Receive messages from Baileys gateway |
| `POST` | `/api/channels/baileys/send` | Send message via Baileys gateway |
| `GET` | `/api/channels/status` | Check all channel configurations |

**Environment variables:**

| Variable | Default | Purpose |
| --- | --- | --- |
| `BAILEYS_GATEWAY_URL` | `http://localhost:3001` | URL of the Node.js Baileys gateway |
| `BAILEYS_GATEWAY_TOKEN` | unset | Optional auth token for gateway |
| `LOG_LEVEL` | `warn` | Baileys/pino log level (journald) |

**Operations (Linux / dice-lab):**

```bash
./deploy/deploy_whatsapp_gateway.sh   # pull + tsc build + install unit + restart + health check
journalctl -u whatsapp-gateway -f     # logs (journald rotates automatically)
curl -s localhost:3001/health         # {"status":"ok","connected":true,...}
```

| Behaviour | Detail |
| --- | --- |
| Restart is safe | Shutdown calls `socket.end()`, never `socket.logout()` — restarting no longer unlinks the phone |
| Auth state | `whatsapp-gateway/auth_info_baileys/`; survives restarts |
| Re-pair / "สร้าง QR ใหม่" | Old creds are renamed to `auth_info_baileys.bak.<reason>.<ts>` (last 3 kept), never deleted |
| Session unlinked on the phone (401) | Gateway backs up the dead creds, shows a fresh QR, and stops after 3 cycles until you press reset |
| Reconnect | Single-flight with backoff 5s → 60s; QR rotation no longer restarts the process |
| Crash guards | `uncaughtException`/`unhandledRejection` are logged instead of exiting (Baileys throws `Boom('Connection Closed')` after a socket dies) |

**Warning:** Using unofficial WhatsApp API may violate WhatsApp ToS. Use at your own risk.

## HTTP endpoints

| Method | Endpoint | Purpose |
| --- | --- | --- |
| `GET` | `/api/health` | Service health (public) |
| `GET` | `/api/auth/status` | Auth status check (public) |
| `POST` | `/api/chat` | Direct model chat (`ADMIN`) |
| `POST` | `/api/agent/run` | Run the agent (`ADMIN`) |
| `POST` | `/api/agent/run/stream` | Stream agent events as SSE (`ADMIN`) |
| `GET` | `/api/agent/runs` | List active in-flight runs (`READER`) |
| `POST` | `/api/agent/runs/{run_id}/cancel` | Cancel an active run (`ADMIN`) |
| `GET` | `/api/agent/models` | List available models with fallback (`READER`) |
| `GET` | `/api/agent/workspace/file` | Read one workspace file for attachment (`READER`, max 64KB) |
| `GET` / `PUT` | `/api/agent/prompt` | Read (`READER`) or save (`ADMIN`) SOUL.md / AGENTS.md |
| `GET` | `/api/agent/tools` | List built-in tool schemas (`READER`) |
| `GET` | `/api/agent/mesh` | List specialist profiles (`READER`) |
| `GET` | `/api/agent/sessions` | List saved sessions (`READER`) |
| `GET` / `DELETE` | `/api/agent/sessions/{session_id}` | Read (`READER`) or delete (`ADMIN`) a session |
| `GET` | `/api/agent/approvals` | List pending approvals (`READER`) |
| `POST` | `/api/agent/approvals/{run_id}` | Approve or reject a pending run (`ADMIN`) |
| `POST` | `/api/agent/approvals/{run_id}/stream` | Approve or reject with SSE resume stream (`ADMIN`) |
| `GET` | `/api/agent/traces` | List recent traces (`READER`) |
| `GET` | `/api/agent/traces/{trace_id}` | Inspect one trace (`READER`) |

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
