# Session handoff — Personal Agent Runtime

บันทึกสถานะล่าสุด (รอบ M7: Web UI)

## ภาพรวมโปรเจกต์

- Workspace: `C:\Users\User\personal-agent`
- Agent: Python 3.9 + FastAPI, agent loop และ tool registry อยู่ใน `app/`
- Model proxy: `C:\Users\User\bedrock-mantle-proxy` ให้บริการ Bedrock Mantle แบบ OpenAI-compatible ผ่าน Tailscale ที่ `http://100.119.5.0:4098`
- โมเดล default คือ `deepseek.v3.1`
- UI: เปิดที่ `http://127.0.0.1:8000/ui/` (static ล้วน ไม่มี build step, ไม่ใช้ CDN)

## วิธีรัน (Windows)

```powershell
python -m pip install -r requirements-dev.txt
./run.ps1
```

`run.ps1` โหลด `.env` เข้า process แล้วรัน uvicorn ตาม `APP_HOST`/`APP_PORT`

- `.env` ของเครื่องนี้ตั้ง `APP_HOST=100.69.181.45` (Tailscale IP ของ node `window`)
- เปิดจากเครื่องไหนใน tailnet ก็ได้ที่ `http://100.69.181.45:8000/ui/`
- เมื่อ bind เฉพาะ Tailscale IP แล้ว `127.0.0.1` จะใช้ไม่ได้ (กัน LAN เข้าถึง)
- แอปไม่มีระบบ login — ใครอยู่ใน tailnet และเข้าถึง port ได้จะใช้ agent และอนุมัติ tool ได้ ควรจำกัดด้วย Tailscale ACL

## งานล่าสุด: M7 Web UI

### UI v2 — chat-first layout

- รื้อ layout เป็นแบบ ChatGPT/Claude: เต็มจอ `100dvh` ไม่มี scroll ของหน้าเว็บ (scroll เฉพาะแชท)
- โทนเทาเข้มแบบ OpenCode: พื้น #0b0b0b, surface #151515, border #2a2a2a, accent ขาวนวล, สี amber เฉพาะรายการรออนุมัติ
- Sidebar เป็น slide-over (ปุ่ม ☰): เปิดบน desktop อัตโนมัติ, มือถือเปิดเป็น drawer พร้อม backdrop
- เครื่องมือ + ตั้งค่า ย้ายไปเป็น dropdown ใน topbar
- รายการรออนุมัติเป็น drawer สไลด์จากขวา เปิดอัตโนมัติเมื่อ agent หยุดรอ
- ข้อความ assistant แบบเรียบ ไม่มี bubble; user message ชิดขวา; worklog เป็น `<details>` พับได้ พร้อมสรุปจำนวนรายการ
- แสดง meta ท้ายคำตอบ: model · จำนวน step · tokens
- แก้ปัญหา Thai title ถูก clip จาก `overflow:hidden` (เพิ่ม line-height/padding)

### Streaming + typography (รอบล่าสุด)

- **Token streaming จริง**: provider มี `complete_stream()` (SSE จาก OpenAI-compatible endpoint) แล้ว `AgentLoop._complete_step()` forward text deltas เป็น event `token` ก่อน `final_answer`
- ถ้า stream ล้มเหลวก่อนมี token ออกไป จะ fallback ไป `complete()` ตามปกติ (ถ้าออกไปแล้วจะ raise เพื่อไม่ให้ข้อความซ้ำ)
- `app/core/types.py`: เพิ่ม `token` ใน `AgentEventType`
- UI: typed effect ด้วย `requestAnimationFrame` (ปล่อยข้อความทีละส่วนต่อ frame) + caret กะพริบ; `final_answer` จะรอให้ queue พิมพ์จบก่อนแล้วค่อยแทนที่ด้วยข้อความจริง
- ข้อความกลางทาง (ถ้าโมเดลพูดก่อนเรียก tool) ถูกเก็บเป็น log entry `💬 ข้อความระหว่างทำงาน` แล้วงานยังเดินต่อ
- Typography: body 13.5px / line-height 1.45 / letter-spacing -0.01em, แชท 13.5px/1.55, worklog 10px, meta 10px, sidebar 12px
- เพิ่ม test `test_agent_loop_streams_tokens_before_final_answer` (ScriptedTokenProvider) → รวม 48 tests

### Markdown เล็กๆ ในแชท

- `renderMarkdown()` ใน `web/js/app.js` (ไม่มี dependency/CDN): รองรับ `**bold**`, `*italic*`, `` `code` ``, ``` code fence ```, `# heading`, และแปลง bullet/number list เป็น `<ul>/<ol>` จริง
- escape HTML ก่อนทุกครั้งแล้วค่อยใส่ tag เอง → ข้อความจากโมเดล inject HTML ไม่ได้
- re-render ทุก frame ระหว่างสตรีม ทำให้ไม่เห็น `**` หรือ ``` ดิบ; history ที่โหลดซ้ำก็ render แบบเดียวกัน
- CSS: `pre` เป็นกล่องเทาโค้ด, `strong` ขาวขึ้น, bullet marker สีเทา
- ordered list: ตัวเลขเดินต่อเนื่อง (`<ol start=...>`), bullet/number ที่มีบรรทัดว่างคั่นยังรวมเป็น list เดียว

### Scroll + approval UX (รอบล่าสุด)

- **แก้บั๊กเลื่อนขึ้นดูข้อความเก่าไม่ได้**: เดิม `scrollChat()` บังคับเลื่อนลงล่างทุก token (threshold 120px) และ `.chat` มี `scroll-behavior: smooth` ทำให้การเลื่อนขึ้นถูกดึงกลับ
- ใหม่: `autoFollow` flag — ผู้ใช้เลื่อนขึ้นแล้วระบบหยุดตาม (wheel ขึ้น/scroll event < 80px จากล่าง), กลับมาล่างเมื่อไหร่ก็ follow ต่อ
- เพิ่มปุ่มลอย `↓` (`#scroll-bottom`) ไปข้อความล่าสุด, `overscroll-behavior: contain`
- **Approval resume ใช้ bubble เดิม**: ไม่สร้าง bubble ใหม่ทุกครั้งที่อนุมัติ, เพิ่ม log `✅ อนุมัติแล้ว` / `⛔ ปฏิเสธแล้ว`
- หลัง resume (endpoint เป็น blocking ไม่มี SSE) UI replay `result.steps` เป็น log: step, tool_call, tool_result
- `finish()` ซ่อน worklog ที่ว่าง และย่อ worklog อัตโนมัติเมื่อจบ

### Tool calling fixes (สำคัญ)

- **บั๊กใหญ่**: `complete_stream()` ไม่ส่ง `tools` เข้า payload (ลืมใส่ `extra["tools"]`) ทำให้โมเดลไม่เห็น tool แล้ว hallucinate ว่าสร้างไฟล์/รันแล้ว — แก้แล้ว + test `test_complete_stream_forwards_tools_to_payload`
- malformed tool arguments (JSON ขาด) ไม่ต้องรออนุมัติแล้ว: `AgentLoop` ตอบ error observation กลับให้โมเดลแก้เอง (ไม่เปลืองการอนุมัติของผู้ใช้) + test `test_invalid_json_tool_args_skip_approval_and_retry`
- `write_file` รับ alias `file_path` และข้อความ error บอกให้ส่ง `overwrite=true` เมื่อไฟล์มีอยู่
- system prompt แนะนำให้ใช้ `write_file`/`read_file`/`list_dir`/`search_text` ก่อน `run_command`
- ทดสอบจริงผ่าน UI: `write_file` → อนุมัติ → ไฟล์ `cupid_demo.py` ถูกสร้าง (20 bytes) และ `cupid_tool_test.py` รันได้จริง

### ฟังก์ชันเดิม

- `web/index.html`, `web/css/app.css`, `web/js/app.js` — แชทแบบ single page ใช้ `fetch` + SSE กับ `/api/agent/run/stream`
- แสดง worklog สด: run_started, step, tool_call, tool_result, final_answer, error
- การ์ดอนุมัติ (approve/reject) เรียก `POST /api/agent/approvals/{run_id}` และแสดงผลลัพธ์ที่ resume แล้ว
- เลือก session เดิม/ลบ session, ดู tool ทั้งหมดพร้อม risk badge, ตั้ง max_steps และเปิด mesh
- tool `run_command` (dangerous) ถูกตั้งเป็น opt-in (unchecked) โดยค่าเริ่มต้น
- `app/main.py` mount static ที่ `/ui` และ redirect `/` → `/ui/`
- `/api/agent/tools` เพิ่ม `tool_info` (name, description, risk_level) ให้ UI ใช้เตือนผู้ใช้
- แก้ bug เดิม: `/api/agent/run` คืน `model=request.model` (None) ทำให้ response validation 500 → เปลี่ยนเป็น `result.model`

## สถานะการตรวจสอบ

- `python -m pytest` → **50 passed** (เพิ่ม streaming token test, tool-forwarding test, invalid-JSON test)
- `pytest.ini` จำกัด collection ที่ `tests/` และ ignore `test_provider.py` (manual live-proxy smoke script)
- ทดสอบจริงผ่าน HTTP: `/`, `/ui/`, CSS/JS ได้ 200; `/api/health`, `/api/agent/tools` ผ่าน
- ทดสอบ SSE จริง: ได้ event `run_started`, `step_started`, `token` (ทีละส่วน), `final_answer`
- ทดสอบ UI ใน browser จริง: ไม่มี console error, tool list 7 รายการ, session list แสดงผล, ส่งข้อความแล้วได้คำตอบ "2 + 2 equals 4."
- ทดสอบ approval card: ใส่ pending approval ชั่วคราว → การ์ดแสดงชื่อ tool/arguments/ปุ่มครบ → ลบข้อมูลทดสอบแล้ว
- ทดสอบ bind Tailscale: listener `100.69.181.45:8000`, `/api/health` 200, `/ui/` 200 และ UI โหลดครบ 7 tools โดยไม่มี console error
- ทดสอบ UI v2 ที่ viewport 597×507: ไม่มี page scroll (body 508px), chat scroll ภายใน, sidebar/dropdown/drawer เปิด-ปิดได้, ส่งข้อความจริงได้คำตอบ 144 พร้อม meta `deepseek.v3.1 · 1 step · 972 tokens`
- ล้างข้อมูลทดสอบ (`qa-web-ui`, `qa-sse`, `s-mxi3lyef`, `qa-approval-test`) ออกจาก SQLite แล้ว

## ประเด็นที่ต้องจำ

- Bedrock proxy ไม่มี inbound authentication และ `/shutdown` ไม่ต้อง auth ควรจำกัดด้วย Tailscale ACL
- โมเดล `deepseek.v3.1` ผ่าน proxy ตอบเพี้ยนเป็นครั้งคราว (เช่นตอบเรื่อง Gröbner basis แทนคำถามคณิตศาสตร์) — เป็นพฤติกรรมฝั่งโมเดล/proxy ไม่ใช่ runtime; ลองใหม่แล้วได้คำตอบถูก
- approval ที่อนุมัติแล้วจะเรียกโมเดลต่อทันที (endpoint เป็น blocking) — UI แสดงสถานะ busy ระหว่างรอ
- อย่าอ่านหรือพิมพ์ค่า secret ใน `.env` หรือ credential ของ proxy

## จุดเริ่มต้นรอบหน้า

1. เปิด `session_joint.md` และ `git status --short` ก่อน
2. `python -m pytest` เพื่อยืนยัน baseline 50 passed
3. ตัวเลือกต่อยอด: markdown rendering ในแชท, ยกเลิก run ที่ค้าง, จำกัด/ยืนยัน approval ซ้ำ, เพิ่ม model picker จาก catalog ของ proxy
4. ถ้าเปิดใช้หลายเครื่อง ให้ทบทวน Tailscale ACL และแยก service ออกจาก proxy
