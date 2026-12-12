# Session handoff — Personal Agent Runtime

> **กติกาการจัดโค้ด:** อ่าน `AGENTS.md` ก่อนเพิ่มฟีเจอร์ (1 ฟีเจอร์ = 1 โมดูล, ไฟล์ไม่เกิน ~600 บรรทัด, ห้ามทำ UI พัง)
> ไฟล์นี้คือจุดเริ่มงานของ session ใหม่ — อ่านแล้วทำงานต่อได้เลย ไม่ต้องเดา

<!-- HANDOFF:FACTS:START -->
> **อัปเดตล่าสุด:** 2026-12-12 03:16 · commit `f360771` (master)
> **ไฟล์ค้างแก้:** 29 · **commit ล่าสุด:** docs: session summary 2026-12-12
> **tests:** 136 passed
<!-- HANDOFF:FACTS:END -->

## เปิด session ใหม่ ทำ 4 อย่างนี้ (60 วินาที)

```powershell
cd C:\Users\User\personal-agent
python scripts/handoff.py --check      # block ตรงกับ commit ล่าสุดไหม
python -m pytest -q                    # baseline ต้องเขียว
./run.ps1                              # เปิด http://100.69.181.45:8000/ui/
```

1. ถ้า `--check` ฟ้อง stale → `git log --oneline -5` ดูว่ามีอะไรเปลี่ยนหลัง block
2. อ่านหัวข้อ **ต้องทำด่วน** ด้านล่าง แล้วเริ่มจากข้อ 1
3. ถ้าแก้ JS/CSS แล้วหน้าไม่เปลี่ยน → `Ctrl+F5` (static ถูก cache)
4. ถ้า `127.0.0.1:8000` ไม่ตอบ = ถูกต้อง เพราะ bind เฉพาะ Tailscale IP

## สถานะปัจจุบัน (เสร็จแล้ว)

- **Core:** M0–M16 ครบ — AgentLoop, tools, memory (short/long), skills, mesh, HITL approval, traces, lifecycle/cancel, streaming
- **ช่องทาง:** Web UI + Modular Channel Gateway (`app/channels/` + `ChannelRegistry`) — แยก route รายแพลตฟอร์ม (`channels_whatsapp.py`, `channels_baileys.py`) พร้อมรองรับ Discord / Telegram ต่อได้ทันที
- **Channel Policies:** `data/channel_policies.yaml` (`ChannelPolicyStore`, hot-reload) คุม `dm_policy` / `group_policy` / `guest_read_only` (non-owner จำกัดเฉพาะ `READ_ONLY` tools) + ตั้งค่าผ่าน `/policy` ได้
- **Slash Commands:** `app/commands/` (`CommandRegistry`, Single Source of Truth ทั้ง Web UI และทุก Channel) — คำสั่งระบบ (`/help <หมวดหมู่>`, `/status`, `/clear`, `/approve`, `/reject`, `/policy`) + workflow templates ใน `data/commands/*.md` (`git-update.md`, `handoffs.md`)
- **WhatsApp Gateway:** Node.js gateway (`whatsapp-gateway/`) รันบน dice-lab ด้วย systemd, Auto-start เมื่อ boot, เบอร์ 66918758443, ส่ง `typing...` ระหว่างรอตอบ, รองรับ `GATEWAY_TOKEN` / `BAILEYS_GATEWAY_TOKEN`
- **Persona:** `SOUL.md` + `AGENTS.md` ใน `data/prompts/` แก้จาก UI ได้ (hot reload, เพดาน 8,000 ตัวอักษร) และเชื่อมเข้า `ChannelGateway` แล้ว
- **UI:** ธีมเทา OpenCode, ไม่มี page scroll, stream token, markdown, approval drawer, composer มี `+` แนบไฟล์ workspace + model picker, prompt editor, หน้าสถานะ WhatsApp / QR & ทดสอบส่งใน Settings (`web/js/channels.js`)
- **ความจำฝั่ง UI:** เปิดกลับมาที่ session ล่าสุด + จำ model / step / mesh / sidebar (`localStorage`)
- **Deploy:** `dice-lab` (LightSail) รันด้วย systemd, deploy คำสั่งเดียว — Windows กับ dice-lab ใช้โค้ดชุดเดียวกันแล้ว (123 tests ผ่านทั้งคู่)

## บริการที่รันอยู่

| เครื่อง | URL | โหมด |
|---|---|---|
| `window` (Windows) | <http://100.69.181.45:8000/ui/> | dev, uvicorn `--reload` ผ่าน `run.ps1` |
| `dice-lab` (LightSail) | <http://100.119.5.0:8000/ui/> | production, `personal-agent.service` (systemd) |

## ต้องทำด่วน (ทำก่อนฟีเจอร์ใหม่)

1. **ยังไม่มี login** — ใครอยู่ใน tailnet เข้าได้และสั่ง agent รัน tool ได้ (ทั้ง 2 เครื่อง) → จำกัดด้วย Tailscale ACL หรือทำหน้าใส่ token ใน UI
2. **แยกไฟล์ใหญ่ 2 ไฟล์ก่อนเพิ่มของใหม่** — `web/js/app.js` (~1,250 บรรทัด), `app/api/routes/agent.py` (~1,200) แยกแบบไม่เปลี่ยนพฤติกรรม แล้วค่อยต่อฟีเจอร์ (ดู `AGENTS.md`)
3. **Windows agent ไม่ได้รัน** — ถ้าต้องการ dev บน Windows ต้องรัน `run.ps1`

## ปัญหา / ข้อจำกัดที่รู้อยู่

- **WhatsApp Baileys 401 error:** Session ถูก revoke หรือ banned → ต้องสแกน QR ใหม่ หรืออาจต้องใช้เบอร์ใหม่ (Unofficial API risk)
- **Proxy ไม่มี auth:** `http://100.119.5.0:4098` เปิด `/shutdown` ได้ ใครใน tailnet ก็เรียกได้ — อย่า expose ออกนอก tailnet
- **โมเดลบางตัวหลอน tool:** `deepseek.v3.1` บางครั้งอ้างว่าสร้างไฟล์แล้วโดยไม่เรียก tool → ดู worklog ว่ามี `tool_call` จริงหรือไม่
- **Approve endpoint เป็น blocking** (`POST /api/agent/approvals/{run_id}`) — ไม่มี SSE ระหว่าง resume
- **ข้อมูลแยกต่อเครื่อง:** `data/sessions.db` และ `data/prompts/` ของ Windows กับ dice-lab ไม่แชร์กัน
- **localStorage ผูกกับ origin:** `100.69.181.45:8000` กับ `100.119.5.0:8000` คนละที่เก็บ การตั้งค่าไม่ sync
- **Windows Python 3.9.13:** ใช้ `Optional[...]`, `List[...]` เท่านั้น ห้าม `X | None`
- **Static cache:** แก้ JS/CSS แล้วต้อง `Ctrl+F5`
- **แนบไฟล์จำกัดใน `WORKSPACE_ROOT`:** Windows = โฟลเดอร์โปรเจกต์, dice-lab = `/home/ubuntu` (คนละที่) → path ที่พิมพ์ต้องอยู่ใต้ root ของเครื่องนั้น (ไฟล์โปรเจกต์บน dice-lab อยู่ `/mnt/data/...` จึงแนบด้วย path relative ไม่ได้)
- **badge `Free`:** ขึ้นเฉพาะ model id ที่มีคำว่า `free` — proxy ปัจจุบันยังไม่มีโมเดล چنینชื่อ

## Backlog (เรียงตามลำดับที่ควรทำ)

1. แยก `app.js` → `sessions.js` / `stream.js` / `approvals.js` / `settings.js` (ES modules, ไม่มี build step)
2. แยก `agent.py` → `run.py` / `sessions.py` / `tools.py` / `prompt.py`
3. Draft persistence + rename session + export แชท (JSON/MD)
4. Composer: เปลี่ยนจากการพิมพ์ path เป็นตัวเลือกไฟล์ (list จาก workspace) + drag & drop
5. หน้า Settings: จัดการ token, ดู path/DB, health ของ proxy
6. Auth แบบจริงจัง (ถ้าจะเปิดนอก tailnet)
7. เพิ่ม Discord / Telegram adapter ใน `app/channels/` (โครงสร้าง `ChannelRegistry` + `ChannelPolicyStore` พร้อมแล้ว)

## แผนที่ไฟล์สำคัญ

| ไฟล์ | หน้าที่ |
|---|---|
| `app/core/agent.py` | `AgentLoop`: run / run_stream / resume, streaming, security gate |
| `app/core/prompt_files.py` | โหลด/เขียน `SOUL.md`, `AGENTS.md`, เพดานขนาด, hot reload |
| `app/core/lifecycle.py` | `RunManager` (track/cancel run) |
| `app/api/routes/agent.py` | HTTP + SSE ทั้งหมด (ใหญ่ — รอแยก) |
| `app/providers/bedrock_mantle.py` | `complete`, `complete_stream`, `list_models` |
| `app/memory/` | short-term (`store.py`), long-term (`long_term.py`), context (`context.py`) |
| `app/tools/builtin/` | file / shell / calculator / time / memory / skill tools |
| `app/security/` | auth (RBAC), policy (risk), approvals (SQLite) |
| `web/index.html`, `web/css/app.css`, `web/js/app.js`, `web/js/composer.js` | UI static (ไม่มี build/CDN) · composer.js = model picker + แนบไฟล์ |
| `deploy/` | `personal-agent.service` + `deploy_lightsail.sh` |
| `scripts/handoff.py` | อัปเดต block สถานะในไฟล์นี้ |
| `AGENTS.md` | กติกาการจัดโค้ด + invariants |

## UI invariants (ห้ามทำพัง)

- หน้าเว็บไม่ scroll (`100dvh`) — scroll เฉพาะ `#chat`
- `autoFollow`: ผู้ใช้เลื่อนขึ้นแล้วห้ามกระตุกกลับ
- ข้อความ stream ผ่าน `requestAnimationFrame` + caret
- ไม่มี framework / bundler / CDN
- เมนูใหม่ให้อยู่ใน Settings หรือ sidebar ไม่เพิ่มปุ่มบน top bar

## Workflow

- **แก้โค้ด:** วิเคราะห์ → แก้ → รัน pytest → เช็คในเบราว์เซอร์จริง (console error = 0)
- **Tests:** `python -m pytest -q` ต้องเขียวทั้ง Windows และ dice-lab
- **Deploy:** `ssh dice-lab 'cd /mnt/data/projects/personal-agent && ./deploy/deploy_lightsail.sh'`
- **ปิด session:** ดูหัวข้อถัดไป (ห้ามข้าม)

## ปิด session (Session Summary) — 3 นาที

พิมพ์ **`/session-summary`** ใน OpenCode (หรือทำมือตามลำดับนี้):

1. `python scripts/handoff.py --write --tests` → อัปเดต block วัน/commit/จำนวน test
2. แก้ 3 หัวข้อเฉพาะเมื่อมีอะไรเปลี่ยน: **สถานะปัจจุบัน**, **ปัญหา/ข้อจำกัด**, **ต้องทำด่วน**
3. `git add -A && git commit -m "..." && git push`
4. ถ้าทิ้งงานค้าง: จดไว้ใน **ต้องทำด่วน** พร้อม path ไฟล์ที่แตะ

> เป้าหมาย: session ใหม่เปิดมาแล้วทำงานต่อได้ทันที โดยไม่ต้องถามพี่โจว่า "เมื่อวานทำถึงไหน"

## Changelog (ใหม่ → เก่า)

- `61dbc49` fix: WhatsApp ตอบซ้ำ 2 รอบ — ทุก reply path ใน `ChannelGateway.handle_message` คืน `delivered` ครบ (command / policy / permission) + `agent-bridge.ts` ส่ง fallback เฉพาะ `delivered === false` เท่านั้น + test ชุด `tests/test_channel_delivery.py`
- *(pending commit)* feat: slash commands (`app/commands/`), channel policies (`data/channel_policies.yaml` + `/policy`), modular `ChannelRegistry`, WhatsApp typing/auth + Settings QR UI (`web/js/channels.js`)
- `f3b2c64` fix: skip protocolMessage to prevent double response
- `5bc9687` fix: save WhatsApp QR code as PNG file for easier scanning
- `05eaac8` WhatsApp Gateway: ลบ WebSocket, ใช้ REST API only (`whatsapp-gateway/src/agent-bridge.ts`)
- `13b55b2` WhatsApp Gateway: เปลี่ยน default URL เป็น `100.119.5.0:8000`
- `61a2b4c` WhatsApp Gateway: เก็บ full JID format สำหรับ sending messages
- `0bf655e` WhatsApp Gateway: เพิ่ม `pino-pretty` dependency
- `e70015d` WhatsApp Gateway: เปลี่ยนจาก `ts-node` เป็น `tsx`
- `b0aae15` feat: Add WhatsApp Gateway (Baileys) integration — Node.js gateway + BaileysAdapter + endpoints
- `f2968da` fix: test_whatsapp.py ใช้ `asyncio.run()` แทน `pytest.mark.asyncio`
- `9a7b236` composer: ปุ่ม `+` แนบไฟล์ workspace + model picker ในกล่องพิมพ์ (`web/js/composer.js`, `app/api/routes/workspace.py`, `GET /api/agent/workspace/file`)
- `2fe7153` config ขยาย `$HOME`/`~` ใน `WORKSPACE_ROOT`, `SKILLS_DIR`, `PLUGINS_DIR` (systemd ไม่ขยายให้)
- `32aaab4` docs: handoff block
- `6a926bb` slash command `/session-summary` แทน `/handoff` + tests (`tests/test_handoff.py`)
- `435ad06`, `ebee5fb` handoff ritual + auto facts block (`scripts/handoff.py`)
- `85cca34` UI จำการตั้งค่า + เปิด session ล่าสุดกลับมาอัตโนมัติ
- `c16501a` เพิ่ม `AGENTS.md` (กติกาจัดโค้ด) + handoff block
- `85d1d3f` prompt จากไฟล์ `SOUL.md` / `AGENTS.md` + หน้า Settings
- `045ab11`, `d4b487b`, `3de394a` แก้ deploy (dev req, exec bit) + test ให้รันได้ทั้ง Linux/Windows
- `0a531dc`, `6fb1d9f` แก้ deploy systemd (path `/mnt/data/...`, `.env` ซ้ำ/จุลภาค) + เอกสาร
- `708c263` เขียน handoff ใหม่ + ลบไฟล์ทดสอบชั่วคราว
