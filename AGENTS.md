# AGENTS.md — Personal Agent Runtime

Rules for anyone (human or AI) changing this repo. Keep it boring and predictable.

## Architecture map

| Layer | Path | Owns |
|---|---|---|
| API | `app/api/routes/` | HTTP/SSE endpoints only |
| Agent | `app/core/` | `AgentLoop`, lifecycle, prompt files |
| Providers | `app/providers/` | model proxy clients |
| Tools | `app/tools/` | registry + `builtin/` sandboxed tools |
| State | `app/memory/`, `app/security/`, `app/observability/` | SQLite stores, policy, traces |
| UI | `web/` | static HTML/CSS/JS served at `/ui/` |
| Deploy | `deploy/` | systemd unit + deploy script |

## Code organization rules

1. **One feature = one module.** A new capability gets its own file, not another block inside an existing one.
2. **File budget ~600 lines.** Past that, split by domain before adding more.
   Current watchlist: `web/js/app.js` (~1,300) and `app/api/routes/agent.py` (~1,200). They are the next two to split.
3. **Routes stay thin.** `app/api/routes/*` validates input and calls core/services; no business logic, no SQL.
4. **Tools never reach into each other.** Shared helpers live in `app/tools/builtin/_shared.py` or a dedicated module.
5. **UI has no build step and no CDN.** Split JS with native ES modules when needed, not a bundler.
6. **No new dependency** without a line in `requirements.txt` and a reason in the commit message.

## UI invariants (do not break)

- Page never scrolls: `100dvh`, only `#chat` scrolls.
- `autoFollow` flag: scrolling up must not be yanked back.
- Static assets served from `/ui/`; no framework.
- Stream text via `requestAnimationFrame`, keep the caret.

## Security invariants

- `data/prompts/` is human-only: `write_file` and `run_command` must refuse it.
- Write/dangerous tools always pause for approval.
- Never log or echo `.env`, tokens, or secrets.

## Definition of done

1. `python -m pytest -q` passes on Windows **and** on `dice-lab` (Linux).
2. The changed behaviour is checked in a real browser (console errors = 0).
3. Docs updated when behaviour or config changes: `README.md`, `session_joint.md`.
4. Deploy with `./deploy/deploy_lightsail.sh` (it pulls, tests, reinstalls the unit, health-checks).
5. Close the session with `/session-summary` (or `python scripts/handoff.py --write --tests`) so `session_joint.md` matches reality.

## Adding a feature (checklist)

- [ ] New file/module, not a bigger blob
- [ ] Test next to the existing suite (`tests/test_*.py`)
- [ ] UI: new section in Settings or sidebar, not another top-bar button
- [ ] Read/write through existing stores, no duplicate SQLite code
- [ ] Update `session_joint.md` so the next session starts oriented
