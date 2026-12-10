# Session handoff — Personal Agent Runtime

> ไฟล์นี้คือจุดเริ่มงานรอบถัดไป อ่าน 3 หัวข้อแรกแล้วเริ่มได้เลย
> อัปเดตล่าสุด: 11 ธ.ค. 2026 (รอบ M7 — Web UI v2 / streaming / tool fixes)

## เริ่มงานใน 60 วินาที

```powershell
cd C:\Users\User\personal-agent
git status --short
python -m pytest                    # baseline ต้องได้ 50 passed
./run.ps1                           # เปิด http://100.69.181.45:8000/ui/
```

- เปิด UI: <http://100.69.181.45:8000/ui/> (Tailscale IP ของ node `window`)
- ถ้า `127.0.0.1:8000` ไม่ตอบ = ถูกต้อง เพราะ `.env` bind เฉพาะ Tailscale IP
- ถ้าแก้ JS/CSS แล้วหน้าไม่เปลี่ยน → `Ctrl+F5` (static ถูก cache)
- ถ้าแก้ Python แล้ว server ค้าง/ไม่ reload → ปิด process ที่ port 8000 แล้ว `./run.ps1` ใหม่

## ภาพรวม

- Workspace: `C:\Users\User\personal-agent` (Python 3.9.13, FastAPI, SQLite)
- Agent loop: ReAct + bounded steps + tool registry + HITL approval + retry/trace
- Model proxy: `C:\Users\User\bedrock-mantle-proxy` → `http://100.119.5.0:4098` (OpenAI-compatible)
- Model default: `deepseek.v3.1`
- UI: static ล้วน (`web/`) ไม่มี build step ไม่ใช้ CDN ทำงาน offline ได้

## โครงสร้างไฟล์สำคัญ

| ไฟล์ | หน้าที่ |
|---|---|
| `app/core/agent.py` | AgentLoop: run / run_stream / resume, streaming tokens, security gate, invalid-JSON recovery |
| `app/core/types.py` | AgentEvent (รวม event `token`), AgentStep, AgentResult |
| `app/providers/bedrock_mantle.py` | provider: `complete()` + `complete_stream()` (ต้องส่ง `tools` ทั้งคู่) |
| `app/tools/registry.py` | registry, `to_openai_tools()`, `list_tool_info()` |
| `app/tools/builtin/file_tools.py` | read/write/list/search (write ต้องอนุมัติ) |
| `app/security/` | SecurityPolicy, approval store (SQLite) |
| `app/api/routes/agent.py` | HTTP endpoints ทั้งหมดของ agent |
| `web/index.html` | โครง UI (source of truth ของ id/class) |
| `web/css/app.css` | ธีมเทาเข้ม + layout เต็มจอ |
| `web/js/app.js` | fetch + SSE, markdown, scroll, approvals |
| `tests/` | 50 tests, ใช้ scripted provider ไม่ต้องต่อ proxy จริง |

## UI ปัจจุบัน (อย่าเผลอเปลี่ยนพฤติกรรมพวกนี้)

- เต็มจอ `100dvh` — **ห้ามมี scroll ของหน้าเว็บ**, scroll เฉพาะ `#chat`
- Sidebar slide-over (`☰`), tools/settings เป็น dropdown, approvals เป็น drawer ขวา
- ข้อความ assistant เรียบ, user ชิดขวา, worklog เป็น `<details>` พับได้
- **Token streaming**: typed effect ด้วย `requestAnimationFrame`, caret กะพริบ, `final_answer` รอ queue พิมพ์จบก่อน
- **autoFollow**: ผู้ใช้เลื่อนขึ้น = หยุดตามทันที, กลับล่าง = follow ต่อ, มีปุ่มลอย `↓`
- Markdown render เองใน `app.js` (escape ก่อนทุกครั้ง): bold/italic/code/fence/list/heading
- List ตัวเลขเดินต่อเนื่องด้วย `<ol start>` แม้โมเดลจะเริ่ม "1." ใหม่ทุกข้อ
- Approval: ใช้ bubble เดิมต่อ (ไม่สร้างใหม่), replay `result.steps` เป็น log หลัง resume
- Typography: body 13.5px / lh 1.45 / tracking -0.01em (แก้แล้วอย่าเพิ่มกลับ)

## สถานะที่ทำเสร็จแล้ว

### UI v2
- รื้อ layout แบบ ChatGPT/Claude, โทน OpenCode (#0b0b0b / #151515 / #2a2a2a, accent ขาวนวล)
- แก้ Thai title ถูก clip (`overflow:hidden` ตัดสระ/วรรณยุกต์) ด้วย line-height/padding
- ลดขนาดตัวอักษร/ระยะบรรทัดตามที่ผู้ใช้ขอ

### Streaming + markdown
- provider `complete_stream()` + event `token`; fallback ไป `complete()` เฉพาะเมื่อยังไม่มี token ออก
- markdown renderer ในเบราว์เซอร์ ไม่พึ่ง library
- ข้อความกลางทางก่อนเรียก tool → log `💬 ข้อความระหว่างทำงาน`

### Scroll + approval UX
- แก้บั๊ก "เลื่อนขึ้นดูข้อความเก่าไม่ได้" (auto-follow เดิม + `scroll-behavior: smooth`)
- ปุ่ม `↓` ไปข้อความล่าสุด, `overscroll-behavior: contain`
- Approve/reject ต่อใน bubble เดิม + แสดง step/tool/result ของ resumed run

### Tool calling (บั๊กใหญ่ที่แก้แล้ว)
- `complete_stream()` ไม่ส่ง `tools` → โมเดล hallucinate ว่าสร้างไฟล์แล้ว (ตอนนี้ส่งแล้ว)
- malformed JSON args → ตอบ error กลับให้โมเดลแก้เอง ไม่ถามอนุมัติผู้ใช้
- `write_file` รับ alias `file_path`, error บอกให้ใส่ `overwrite=true`
- system prompt: ใช้ file tools ก่อน `run_command`
- ทดสอบจริงผ่าน UI: สร้าง `cupid_demo.py` + `cupid_tool_test.py` ด้วย `write_file` → อนุมัติ → ไฟล์ถูกสร้างและรันได้ (ลบไฟล์ทดสอบแล้ว)

## การตรวจสอบ (รอบล่าสุด)

- `python -m pytest` → **50 passed**
- UI viewport 597×507: page scroll = 508 vs viewport 507 (ไม่มี scroll หน้าเว็บ), chat scroll ภายในได้จริง
- scroll ขึ้นระหว่างสตรีม: top ไม่ถูกดึงกลับ, ปุ่ม `↓` ทำงาน
- อนุมัติ 1 ครั้ง → ไฟล์เกิดจริง, 1 bubble, worklog ครบ, meta `deepseek.v3.1 · 2 step · 1,072 tokens`
- console error = 0, tool list 7 รายการ, ไม่มี session ค้างใน DB

## API ที่ UI ใช้

| Method | Endpoint | หมายเหตุ |
|---|---|---|
| `POST` | `/api/agent/run/stream` | SSE: `run_started`, `step_started`, `token`, `tool_call`, `tool_result`, `awaiting_approval`, `final_answer`, `max_steps`, `error` |
| `GET` | `/api/agent/tools` | มี `tool_info` (name/description/risk_level) |
| `GET` | `/api/agent/sessions`, `GET/DELETE /api/agent/sessions/{id}` | history |
| `GET` | `/api/agent/approvals` | pending list |
| `POST` | `/api/agent/approvals/{run_id}` | approve/reject — **blocking** (ไม่มี SSE) |

## ข้อควรระวัง / known issues

- **ไม่มี auth**: ใครอยู่ใน tailnet เข้าได้และอนุมัติ tool ได้ → ควรทำ auth หรือ Tailscale ACL
- approval endpoint เป็น blocking: ระหว่าง resume UI แค่โชว์ busy (ยังไม่มี progress สด)
- `deepseek.v3.1` ผ่าน proxy ตอบเพี้ยน/hallucinate เป็นครั้งคราว (รวมถึง "แกล้งทำ" ว่าใช้ tool) — เช็ค worklog ว่ามี `tool_call` จริง
- proxy ไม่มี inbound auth และ `/shutdown` ไม่ต้อง auth
- อย่าพิมพ์/อ่าน secret ใน `.env` หรือ credential ของ proxy
- approval ซ้ำ (กดซ้ำ/ยิงซ้ำ) ฝั่ง backend ตอบ 404 แต่ UI ควรกันการกดซ้ำให้ดีขึ้น
- `data/` เก็บ SQLite 3 ตัว (sessions/approvals/traces) — ล้างข้อมูลทดสอบได้ด้วยสคริปต์ท้ายไฟล์

## งานค้าง / ตัวเลือกต่อยอด (เรียงตามความคุ้ม)

1. **ยกเลิก run ที่ค้าง** (cancel) — ตอนนี้ถ้า agent วนหรือรอ approval จะหยุดได้แค่ปล่อย timeout
2. **Auth ง่ายๆ** — token ใน header หรือ Tailscale-only + Basic auth ก่อนเปิดให้เครื่องอื่นใช้จริง
3. **Model picker** จาก catalog ของ proxy (`GET /v1/models`) แทน hardcode `deepseek.v3.1`
4. **Progress สดตอน resume** — เปลี่ยน approval เป็น background run + SSE/polling เพื่อไม่ให้ UI ค้าง
5. **Approval safety**: แสดง diff/preview ของ write_file, ปุ่ม "อนุมัติทั้งหมดใน run นี้"
6. Markdown เพิ่มเติม: ตาราง, ลิงก์คลิกได้, copy code button
7. UI: dark/light toggle, ปรับความกว้างแชทบนจอใหญ่, keyboard shortcut เปิด drawer

## Workflow แนะนำสำหรับรอบหน้า

1. อ่านไฟล์นี้ + `git status --short`
2. `python -m pytest` (ต้อง 50 passed ก่อนแก้)
3. แก้ตามข้อค้าง → ทดสอบใน browser จริง (ไม่ใช่แค่ unit test) โดยเฉพาะ: scroll, streaming, approval, markdown
4. อัปเดตไฟล์นี้ + `README.md` เมื่อเปลี่ยนพฤติกรรมที่ผู้ใช้เห็น

### ล้างข้อมูลทดสอบ

```powershell
python -c "from app.memory.store import SQLiteSessionStore; s=SQLiteSessionStore(); [s.clear_session(r['session_id']) for r in s.list_sessions()]"
```

## Changelog (ย่อ)

- **M7 UI v2**: chat-first layout, slide sidebar, dropdowns, approval drawer, ไม่มี page scroll
- **Streaming**: token SSE + typed effect + markdown render ระหว่างสตรีม
- **Scroll**: autoFollow + ปุ่มไปข้อความล่าสุด (แก้บั๊กเลื่อนขึ้นไม่ได้)
- **Approvals**: bubble เดิม, replay steps, log การอนุมัติ
- **Tools**: fix tools ไม่ถูกส่งตอน stream, invalid JSON recovery, write_file alias, prompt guidance
