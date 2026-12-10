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

- `web/index.html`, `web/css/app.css`, `web/js/app.js` — แชทแบบ single page ใช้ `fetch` + SSE กับ `/api/agent/run/stream`
- แสดง worklog สด: run_started, step, tool_call, tool_result, final_answer, error
- การ์ดอนุมัติ (approve/reject) เรียก `POST /api/agent/approvals/{run_id}` และแสดงผลลัพธ์ที่ resume แล้ว
- เลือก session เดิม/ลบ session, ดู tool ทั้งหมดพร้อม risk badge, ตั้ง max_steps และเปิด mesh
- tool `run_command` (dangerous) ถูกตั้งเป็น opt-in (unchecked) โดยค่าเริ่มต้น
- `app/main.py` mount static ที่ `/ui` และ redirect `/` → `/ui/`
- `/api/agent/tools` เพิ่ม `tool_info` (name, description, risk_level) ให้ UI ใช้เตือนผู้ใช้
- แก้ bug เดิม: `/api/agent/run` คืน `model=request.model` (None) ทำให้ response validation 500 → เปลี่ยนเป็น `result.model`

## สถานะการตรวจสอบ

- `python -m pytest` → **47 passed** (เพิ่ม `tests/test_m7_web_ui.py` 6 tests)
- `pytest.ini` จำกัด collection ที่ `tests/` และ ignore `test_provider.py` (manual live-proxy smoke script)
- ทดสอบจริงผ่าน HTTP: `/`, `/ui/`, CSS/JS ได้ 200; `/api/health`, `/api/agent/tools` ผ่าน
- ทดสอบ SSE จริง: ได้ event `run_started`, `step_started`, `final_answer`
- ทดสอบ UI ใน browser จริง: ไม่มี console error, tool list 7 รายการ, session list แสดงผล, ส่งข้อความแล้วได้คำตอบ "2 + 2 equals 4."
- ทดสอบ approval card: ใส่ pending approval ชั่วคราว → การ์ดแสดงชื่อ tool/arguments/ปุ่มครบ → ลบข้อมูลทดสอบแล้ว
- ทดสอบ bind Tailscale: listener `100.69.181.45:8000`, `/api/health` 200, `/ui/` 200 และ UI โหลดครบ 7 tools โดยไม่มี console error
- ล้างข้อมูลทดสอบ (`qa-web-ui`, `qa-sse`, `s-mxi3lyef`, `qa-approval-test`) ออกจาก SQLite แล้ว

## ประเด็นที่ต้องจำ

- Bedrock proxy ไม่มี inbound authentication และ `/shutdown` ไม่ต้อง auth ควรจำกัดด้วย Tailscale ACL
- โมเดล `deepseek.v3.1` ผ่าน proxy ตอบเพี้ยนเป็นครั้งคราว (เช่นตอบเรื่อง Gröbner basis แทนคำถามคณิตศาสตร์) — เป็นพฤติกรรมฝั่งโมเดล/proxy ไม่ใช่ runtime; ลองใหม่แล้วได้คำตอบถูก
- approval ที่อนุมัติแล้วจะเรียกโมเดลต่อทันที (endpoint เป็น blocking) — UI แสดงสถานะ busy ระหว่างรอ
- อย่าอ่านหรือพิมพ์ค่า secret ใน `.env` หรือ credential ของ proxy

## จุดเริ่มต้นรอบหน้า

1. เปิด `session_joint.md` และ `git status --short` ก่อน
2. `python -m pytest` เพื่อยืนยัน baseline 47 passed
3. ตัวเลือกต่อยอด: markdown rendering ในแชท, ยกเลิก run ที่ค้าง, จำกัด/ยืนยัน approval ซ้ำ, เพิ่ม model picker จาก catalog ของ proxy
4. ถ้าเปิดใช้หลายเครื่อง ให้ทบทวน Tailscale ACL และแยก service ออกจาก proxy
