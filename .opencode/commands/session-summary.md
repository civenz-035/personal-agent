---
description: ปิด session — รัน script สรุปสถานะและอัปเดต session_joint.md
---

Summarise this session for the next agent. Follow the steps in order; do not skip step 1.

1. Run the helper script that owns the mechanical facts:
   `python scripts/handoff.py --write --tests`
   It rewrites the block between `HANDOFF:FACTS:START` and `HANDOFF:FACTS:END` in
   `session_joint.md` with today's date, current commit, dirty-file count and the
   pytest result. Never edit that block by hand.

2. Read `session_joint.md` and update only the sections whose facts changed:
   - **สถานะปัจจุบัน** — what works now that did not before
   - **ต้องทำด่วน** — max 3 items, each naming a file path
   - **ปัญหา / ข้อจำกัด** — new limits, risks, failed attempts
   - **Backlog** — reorder only if priorities changed
   - **Changelog** — one line per commit created today
   Delete stale lines instead of piling up history; the file must stay readable
   in two minutes.

3. Verify the block is fresh: `python scripts/handoff.py --check` must exit 0.

4. Commit and push:
   `git add -A && git commit -m "docs: session summary <date>" && git push`

5. Reply with a 6-line summary: done / broken / next 3 / files touched / tests / commit.

Rules:
- Never put secrets (tokens, `.env` values) in `session_joint.md`.
- If tests fail, say so in **ต้องทำด่วน** — do not hide it.
- If work is half-finished, leave the exact file path and the next action.
