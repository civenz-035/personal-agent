# Session handoff — Personal Agent Runtime

> **กติกาการจัดโค้ด:** อ่าน `AGENTS.md` ก่อนเพิ่มฟีเจอร์ (1 ฟีเจอร์ = 1 โมดูล, ไฟล์ไม่เกิน ~600 บรรทัด, ห้ามทำ UI พัง)

> ไฟล์นี้คือจุดเริ่มงานสำหรับ fresh session — ครบทุก Milestone (**M0–M16 + Channel Gateway**) แล้ว พร้อม deploy บน Lightsail (`dice-lab`)
> อัปเดตล่าสุด: 11 ธ.ค. 2026 (หลังจบ M8–M16 + Channel Gateway WhatsApp)

## เริ่มงานใน 60 วินาที

```powershell
cd C:\Users\User\personal-agent
git status --short
python -m pytest                    # baseline ล่าสุด: 88 passed
./run.ps1                           # เปิด http://100.69.181.45:8000/ui/
```

- เปิด UI: <http://100.69.181.45:8000/ui/> (Tailscale IP ของ node `window`)
- ถ้า `127.0.0.1:8000` ไม่ตอบ = ถูกต้อง เพราะ `.env` bind เฉพาะ Tailscale IP
- ถ้าแก้ JS/CSS แล้วหน้าไม่เปลี่ยน → `Ctrl+F5` (static ถูก cache)
- ถ้าแก้ Python แล้ว server ค้าง/ไม่ reload → ปิด process ที่ port 8000 แล้ว `./run.ps1` ใหม่

## ภาพรวมสถานะปัจจุบัน (M0–M16 + Channel Gateway เสร็จแล้ว)

- **Workspace:** `C:\Users\User\personal-agent` (Python 3.9.13 — **ห้ามใช้ PEP 604 `X | Y`**, ใช้ `Optional[X]` / `Union`), FastAPI, SQLite
- **Model proxy:** `http://100.119.5.0:4098` (OpenAI-compatible Bedrock Mantle proxy), default `deepseek.v3.1`
- **Tests:** **88 passed** (`tests/` ใช้ scripted/mocked providers ไม่ต้องต่อ proxy จริง; ล่าสุดหลัง M16)
- **M8 (AuthN & RBAC):** `app/security/auth.py` — `PAR_API_TOKEN` (`ADMIN`), `PAR_READONLY_TOKEN` (`READER`); ถ้าไม่ตั้งค่า = open local dev mode; Web UI ส่ง `Bearer` header และ prompt ถาม token เมื่อเจอ `401`
- **M9 (Run Lifecycle):** `app/core/lifecycle.py` (`RunManager`), `run_timeout_sec`, `POST /api/agent/runs/{run_id}/cancel`, `RunCommandTool` cleanup on `CancelledError`, และ `POST /api/agent/approvals/{run_id}/stream` (SSE resume)
- **M13 (Model Catalog):** `BedrockMantleProvider.list_models()`, `GET /api/agent/models` (พร้อม fallback), และ Model Picker (`#model-select`) ในเมนูตั้งค่าของ Web UI
- **M10 (Context Engineering):** `ContextManager` ประกอบ Core Rules / Workspace / Memory / Earlier Conversation Summary เป็น system prompt, จำกัด context ตามงบ system/memory/history, summarize history เก่าเมื่อเกิน threshold และ cap tool output; `AgentRunRequest` รับ `workspace_context` / `memory_context`; ข้อความ history ดิบถูกส่งให้ assembler ก่อนตัดงบ และ approval resume คง context เดิม

## โครงสร้างไฟล์สำคัญ

| ไฟล์ | หน้าที่ |
|---|---|
| `app/config.py` | `AppSettings.from_env()` (รวม `PAR_API_TOKEN`, `PAR_READONLY_TOKEN`) |
| `app/core/agent.py` | `AgentLoop`: `run` / `run_stream` / `resume`, `run_timeout_sec`, `cancel_event`, token streaming, security gate |
| `app/core/lifecycle.py` | `RunManager` + `get_run_manager()` ติดตาม/ยกเลิก run ที่กำลังทำงาน |
| `app/core/types.py` | `AgentEvent` (`run_started`, `step_started`, `token`, `tool_call`, `tool_result`, `awaiting_approval`, `final_answer`, `max_steps`, `cancelled`, `timeout`, `error`), `AgentStep`, `AgentResult` |
| `app/providers/bedrock_mantle.py` | `complete()`, `complete_stream()`, `list_models()` |
| `app/memory/store.py` | `SQLiteSessionStore` (short-term conversation history ต่อ `session_id`) |
| `app/memory/context.py` | `ContextManager` (layered prompt assembly, per-section context budgets, auto-summarization, safe history trimming, tool output cap) |
| `app/tools/builtin/` | `get_current_time`, `calculator`, `read_file`, `write_file`, `list_dir`, `search_text`, `run_command` |
| `app/security/` | `auth.py` (`Role`, `require_auth`), `policy.py` (`RiskLevel`, `SecurityPolicy`), `approvals.py` (`SQLiteApprovalStore`) |
| `app/observability/` | `retry.py` (`RetryPolicy`), `tracer.py` (`SQLiteTraceStore`) |
| `app/mesh/` | `profiles.py` (`AgentMeshRegistry`), `delegate.py` (`DelegateTaskTool`) |
| `app/api/routes/agent.py` | HTTP & SSE endpoints ทั้งหมดของ agent |
| `web/` | `index.html`, `css/app.css`, `js/app.js` (static offline UI; อย่าทำลาย `100dvh` no-page-scroll & `autoFollow`) |

## System prompt จากไฟล์ + หน้า Settings (ทำแล้ว 11 ธ.ค. 2026)

- `app/core/prompt_files.py` — โหลด `SOUL.md` (ตัวตน/ภาษา/โทน) + `AGENTS.md` (กติกางาน) จาก `PROMPTS_DIR` (ค่าเริ่มต้น `data/prompts`, git-ignored) ต่อท้าย `DEFAULT_SYSTEM_PROMPT`
- hot reload ตาม mtime/size → แก้ใน UI แล้วมีผล run ถัดไป ไม่ต้อง restart; เพดาน 8,000 ตัวอักษร
- UI: ตั้งค่า → "แก้ system prompt (SOUL / AGENTS)" เปิด modal มีแท็บ 2 ไฟล์, นับตัวอักษร, เตือน "ยังไม่บันทึก", ปุ่มโหลดใหม่/บันทึก
- API: `GET /api/agent/prompt` (READER), `PUT /api/agent/prompt` (ADMIN) body `{file, content}`
- กัน agent เขียน prompt ตัวเอง: `write_file` ปฏิเสธ path ใน `data/prompts/`, `run_command` ปฏิเสธคำสั่งที่อ้างถึงโฟลเดอร์นี้ (best-effort)
- tests: `tests/test_prompt_files.py` (9 เคส) — รวมถึงพิสูจน์ว่า SOUL.md ถูกส่งเข้า system prompt จริง
- พิสูจน์สด: ใส่คำสั่งใน SOUL.md → `POST /api/agent/run` ตอบ `PROMPT-OK` ตรงตามที่สั่ง

## Deploy บน dice-lab (LightSail + systemd) — แก้แล้ว 11 ธ.ค. 2026

คำสั่งเดียวจบ:
```bash
ssh dice-lab
cd /mnt/data/projects/personal-agent && ./deploy/deploy_lightsail.sh
```

**สาเหตุที่ service ล้ม (แก้แล้วทั้ง 3 ข้อ):**
1. unit ชี้ `/home/ubuntu/personal-agent` ซึ่ง**ไม่มีอยู่จริง** (repo อยู่ `/mnt/data/projects/personal-agent`) → systemd ฟ้อง `Failed to load environment files: No such file or directory` แล้ว restart วน 2,868 ครั้ง
2. `.env` มี key ซ้ำท้ายไฟล์ และมี**จุลภาคต่อท้ายค่า** (`APP_HOST=100.119.5.0,`) → bind address พัง
3. `.env` มี `PAR_API_TOKEN=<secret>` (placeholder ที่ถูก paste มา) → token ปลอม

**สถานะปัจจุบัน:** `active (running)`, bind `100.119.5.0:8000`, health 200, `/ui/` 200, `/api/agent/models` 200, chat ผ่าน proxy ตอบได้จริง
**ไฟล์ที่แก้:** `deploy/personal-agent.service` (path จริง + `Environment=` default ก่อน `EnvironmentFile=`), `deploy/deploy_lightsail.sh` (ติดตั้ง unit อัตโนมัติเมื่อเปลี่ยน, เตือน key ซ้ำ/จุลภาค, health check ท้ายสคริปต์)
**ข้อควรรู้:** `APP_ENV=production` + `PAR_API_TOKEN` ว่าง = startup validation fail → crash loop; กล่องนี้ใช้ `development` (tailnet only, ไม่มี auth)

## บันทึกการออกแบบ: M11 – M12 (เสร็จแล้ว — เก็บไว้อ้างอิง)

### 1. M11 — Memory Architecture (`app/memory/`)
- แยก **Short-term Memory** (`SQLiteSessionStore` ที่มีอยู่) ออกจาก **Long-term Memory** (`data/memory.db`)
- เก็บ User Facts / Preferences / Episodic Summaries ข้าม session
- ค้นคืนด้วย **SQLite FTS5** (keyword/BM25 search เร็วและไม่ต้องพึ่ง Vector DB ภายนอก) + ให้ Agent มี tool หรือ auto-recall ใน Context Assembler (M10)

### 2. M12 — Skills System (`app/skills/` + `skills/`)
- โหลดชุดทักษะเฉพาะทาง (`SKILL.md` ที่มี frontmatter `name`, `description`, `triggers`) แบบ **Progressive Disclosure**:
  - ส่งเฉพาะชื่อ+คำอธิบายสั้นๆ เข้า Context (ประหยัด token)
  - ให้ Agent โหลดเนื้อหาเต็มของ Skill เฉพาะเมื่อตรงกับงานที่ทำ

## ข้อควรระวัง / หมายเหตุ

- **Python 3.9.13:** ใช้ `Optional[...]`, `List[...]`, `Dict[...]` เท่านั้น ห้ามใช้ `str | None`
- **UI constraints:** ห้ามมี scroll ของหน้าเว็บ (`100dvh`), scroll เฉพาะ `#chat`, ห้ามเพิ่มขนาดตัวอักษรเกิน 13.5px/lh 1.45, อย่าเปิด `PAR_API_TOKEN` ทิ้งไว้โดยไม่แจ้งผู้ใช้
- **Proxy safety:** `http://100.119.5.0:4098` แชร์ใช้งานกับ Hermes — ใน unit tests ให้ใช้ scripted/mocked providers เสมอ
- **DB cleanup (ถ้าต้องการล้างข้อมูลทดสอบ):**
  ```powershell
  python -c "from app.memory.store import SQLiteSessionStore; s=SQLiteSessionStore(); [s.clear_session(r['session_id']) for r in s.list_sessions()]"
  ```
