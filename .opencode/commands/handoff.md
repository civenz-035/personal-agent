---
description: ปิด session — อัปเดต session_joint.md ให้ session ใหม่ทำงานต่อได้ทันที
---

You are closing this work session. Do these steps in order, then stop.

1. Run `python scripts/handoff.py --write --tests` (updates the date, commit,
   dirty count and test count inside the HANDOFF:FACTS block).
2. Read `session_joint.md` and update only the sections whose facts changed:
   - **สถานะปัจจุบัน** — what now works that did not before
   - **ต้องทำด่วน** — max 3 items, each naming a file path
   - **ปัญหา / ข้อจำกัด** — new limits or risks found today
   - **Backlog** — reorder if priorities changed
   - **Changelog** — one line per commit created today
3. Verify `python scripts/handoff.py --check` exits 0.
4. Commit and push:
   `git add -A && git commit -m "docs: session handoff <date>" && git push`
5. Reply with a 6-line summary: done / broken / next 3 / files touched / tests / commit.

Rules:
- Keep the file short enough to read in two minutes; delete stale lines instead of piling up history.
- Never put secrets (tokens, `.env` values) in the handoff file.
- If tests fail, the handoff must say so in **ต้องทำด่วน** — do not hide it.
