"""Slash command registry supporting builtin system commands and markdown templates."""
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from pydantic import BaseModel, Field

from app.commands.approvals import resolve_chat_approval
from app.commands.help import format_help
from app.commands.model import handle_model_command, handle_reset_command
from app.commands.policy import handle_policy_command
from app.config import get_settings
from app.memory import SQLiteSessionStore
from app.security import SQLiteApprovalStore
from app.skills.loader import _split_frontmatter

DEFAULT_COMMANDS: Dict[str, str] = {
    "git-update.md": """---
description: Stage all changes, commit with a concise message, and push to origin
---
Run a git update workflow in the workspace:
1. Check `git status` and `git diff --stat` using `run_command` to see what changed.
2. If there are no changes, report that the working tree is clean and stop.
3. Otherwise, stage all changes (`git add -A`), create a clear conventional commit message summarizing the changes (or use the user's note if provided: $ARGUMENTS), commit, and `git push`.
4. Reply concisely with the commit hash, branch, and pushed files.
""",
    "handoffs.md": """---
description: Summarize session progress, issues, and urgent next steps for handoff
---
Create a concise end-of-session handoff summary for this project:
1. Check `git status` and `git log --oneline -5` using `run_command`.
2. Summarize:
   - What was completed in this session
   - Issues or blockers encountered
   - Urgent next steps for the next session
3. If `scripts/handoff.py` exists, run `python scripts/handoff.py --write --tests` to update `session_joint.md` facts block.
4. Keep the reply crisp and actionable. Extra context from user: $ARGUMENTS
""",
}

BUILTIN_DESCRIPTIONS: Dict[str, str] = {
    "help": "Show commands or category help (`/help policy`, `/help setting`, `/help workflow`)",
    "status": "Show current session status, model, and pending approvals",
    "clear": "Clear conversation history (alias: /new)",
    "reset": "Reset session history & model override (or `/reset whatsapp`)",
    "model": "Show or switch active model (`/model`, `/model <id>`, `/model default`)",
    "approve": "Approve the latest pending tool call (or `/approve <run_id>`)",
    "reject": "Reject the latest pending tool call (or `/reject <run_id>`)",
    "policy": "View or update channel DM/group/guest policies (e.g. `/policy show`)",
}


class PromptCommand(BaseModel):
    """Markdown-backed slash command loaded from ``data/commands/<name>.md``."""

    name: str
    description: str
    body: str
    path: str
    aliases: List[str] = Field(default_factory=list)

    def render(self, arguments: str = "") -> str:
        """Render the command prompt with optional user arguments."""
        args = arguments.strip()
        if "$ARGUMENTS" in self.body:
            return self.body.replace("$ARGUMENTS", args or "(none)").strip()
        if args:
            return f"{self.body.strip()}\n\nUser arguments: {args}"
        return self.body.strip()


class CommandResult(BaseModel):
    """Outcome of dispatching a slash command."""

    handled: bool
    reply_text: Optional[str] = None
    expanded_prompt: Optional[str] = None
    stop_reason: str = "command"


class CommandRegistry:
    """Discover markdown prompt commands and execute builtin slash commands."""

    def __init__(self, commands_dir: Optional[Path] = None) -> None:
        self.commands_dir = (
            Path(commands_dir).resolve()
            if commands_dir is not None
            else get_settings().commands_dir
        )

    def ensure_defaults(self) -> List[str]:
        """Create starter command templates if missing."""
        created: List[str] = []
        self.commands_dir.mkdir(parents=True, exist_ok=True)
        for filename, content in DEFAULT_COMMANDS.items():
            target = self.commands_dir / filename
            if not target.exists():
                target.write_text(content, encoding="utf-8")
                created.append(filename)
        return created

    def load_prompt_commands(self) -> Dict[str, PromptCommand]:
        """Scan ``commands_dir`` for ``*.md`` command templates."""
        if not self.commands_dir.exists() or not self.commands_dir.is_dir():
            return {}

        commands: Dict[str, PromptCommand] = {}
        for md_path in sorted(self.commands_dir.glob("*.md")):
            raw = md_path.read_text(encoding="utf-8")
            meta, body = _split_frontmatter(raw)
            name = str(meta.get("name") or md_path.stem).strip().lower()
            if not name or not body:
                continue
            description = str(meta.get("description") or "").strip()
            if not description:
                first_line = next(
                    (ln.strip("# ").strip() for ln in body.splitlines() if ln.strip()),
                    "",
                )
                description = first_line or f"Run /{name} workflow"

            raw_aliases = meta.get("aliases") or []
            aliases = (
                [str(a).strip().lower() for a in raw_aliases if str(a).strip()]
                if isinstance(raw_aliases, list)
                else []
            )
            cmd = PromptCommand(
                name=name,
                description=description,
                body=body,
                path=str(md_path),
                aliases=aliases,
            )
            commands[name] = cmd
            for alias in aliases:
                commands.setdefault(alias, cmd)
        return commands

    @staticmethod
    def parse(text: str) -> Optional[Tuple[str, str]]:
        """Parse ``/command [args]`` into ``(name, args)``, or ``None``."""
        stripped = (text or "").strip()
        if not stripped.startswith("/") or len(stripped) < 2:
            return None
        parts = stripped[1:].split(None, 1)
        if not parts:
            return None
        name = parts[0].strip().lower()
        # Ignore filesystem paths like /home/ubuntu or /mnt/data
        if "/" in name or not name:
            return None
        args = parts[1].strip() if len(parts) > 1 else ""
        return name, args

    def format_help(self, topic: str = "") -> str:
        """Render help overview or category/command-specific help."""
        return format_help(
            topic=topic,
            builtin_descriptions=BUILTIN_DESCRIPTIONS,
            prompt_commands=self.load_prompt_commands(),
        )

    async def dispatch(
        self,
        text: str,
        session_id: str,
        channel_name: str = "chat",
        model: Optional[str] = None,
    ) -> Optional[CommandResult]:
        """Execute a builtin command or expand a markdown prompt command."""
        parsed = self.parse(text)
        if parsed is None:
            return None

        name, args = parsed

        if name in {"clear", "new"}:
            SQLiteSessionStore().clear_session(session_id)
            return CommandResult(
                handled=True,
                reply_text="Session cleared. Starting a fresh conversation.",
            )

        if name == "reset":
            reply = await handle_reset_command(args=args, session_id=session_id)
            return CommandResult(handled=True, reply_text=reply)

        if name == "model":
            reply = await handle_model_command(
                args=args, session_id=session_id, active_model=model
            )
            return CommandResult(handled=True, reply_text=reply)

        if name == "help":
            return CommandResult(handled=True, reply_text=self.format_help(args))

        if name == "status":
            cfg = get_settings()
            store = SQLiteSessionStore()
            history_len = len(store.get_history(session_id))
            effective_model = model or store.get_session_model(session_id) or cfg.model_name
            pending = [
                p
                for p in SQLiteApprovalStore().list_pending()
                if p.get("session_id") == session_id
            ]
            reply = (
                f"Session: `{session_id}`\n"
                f"Model: `{effective_model}`\n"
                f"Messages in history: {history_len}\n"
                f"Pending approvals: {len(pending)}"
            )
            return CommandResult(handled=True, reply_text=reply)

        if name in {"approve", "reject"}:
            outcome = await resolve_chat_approval(
                session_id=session_id,
                approved=(name == "approve"),
                run_id=args or None,
                channel_name=channel_name,
            )
            return CommandResult(
                handled=True,
                reply_text=outcome["reply"],
                stop_reason=outcome["stop_reason"],
            )

        if name == "policy":
            return CommandResult(
                handled=True,
                reply_text=handle_policy_command(args=args, default_channel=channel_name),
            )

        prompt_cmds = self.load_prompt_commands()
        cmd = prompt_cmds.get(name)
        if cmd is not None:
            return CommandResult(
                handled=False,
                expanded_prompt=cmd.render(args),
                stop_reason="expanded",
            )

        return None
