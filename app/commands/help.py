"""Categorized /help formatter for slash commands, policies, workflows, and settings."""
from typing import Dict

from app.commands.policy import _policy_usage


def format_help(
    topic: str,
    builtin_descriptions: Dict[str, str],
    prompt_commands: Dict[str, object],
) -> str:
    """Render ``/help`` overview or category/command-specific help."""
    key = (topic or "").strip().lower().lstrip("/")

    unique_workflows: Dict[str, object] = {}
    for cmd in prompt_commands.values():
        unique_workflows[cmd.name] = cmd

    if not key:
        lines = [
            "*System Commands:*",
            *[f"- `/{name}` — {desc}" for name, desc in builtin_descriptions.items()],
        ]
        if unique_workflows:
            lines.append("\n*Workflow Commands (`data/commands/`):*")
            for name in sorted(unique_workflows):
                cmd = unique_workflows[name]
                lines.append(f"- `/{cmd.name}` — {cmd.description}")
        lines.append(
            "\n*Help Categories:* `/help policy` · `/help setting` · `/help workflow` · `/help system`"
        )
        return "\n".join(lines)

    if key in {"policy", "policies"}:
        return (
            "*Policy Commands (`/policy` — owner only)*\n"
            + _policy_usage()
            + "\n\n*Modes:*\n"
            + "- `dm`: `owner_only`, `allowlist`, `open`, `disabled`\n"
            + "- `group`: `disabled`, `mention_only`, `allowlist`, `open`"
        )

    if key in {"setting", "settings", "config", "channel", "channels", "persona"}:
        return (
            "*Settings & Configuration*\n"
            "- Persona & Rules: `data/prompts/SOUL.md` & `AGENTS.md` (แก้ได้ใน Web UI → ตั้งค่า)\n"
            "- Channel Policies: `data/channel_policies.yaml` หรือใช้ `/policy` (hot-reload)\n"
            "- Workflow Commands: `data/commands/*.md` (เพิ่ม/แก้ไฟล์แล้วใช้ได้ทันที)\n"
            "- WhatsApp / QR: Web UI → ตั้งค่า → `สถานะ WhatsApp / QR`\n"
            "- Session Info: พิมพ์ `/status` เพื่อดู session, model และรายการรออนุมัติ"
        )

    if key in {"workflow", "workflows", "command", "commands"}:
        if not unique_workflows:
            return "No workflow commands found in `data/commands/`."
        lines = ["*Workflow Commands (`data/commands/`):*"]
        for name in sorted(unique_workflows):
            cmd = unique_workflows[name]
            aliases = f" (aliases: {', '.join('/' + a for a in cmd.aliases)})" if cmd.aliases else ""
            lines.append(f"- `/{cmd.name}`{aliases} — {cmd.description}")
        return "\n".join(lines)

    if key in {"system", "approval", "approvals"}:
        lines = ["*System Commands:*"]
        for name, desc in builtin_descriptions.items():
            lines.append(f"- `/{name}` — {desc}")
        return "\n".join(lines)

    if key in builtin_descriptions:
        if key == "policy":
            return format_help("policy", builtin_descriptions, prompt_commands)
        return f"`/{key}` — {builtin_descriptions[key]}"

    if key in prompt_commands:
        cmd = prompt_commands[key]
        return f"`/{cmd.name}` — {cmd.description}\nSource: `{cmd.path}`"

    return (
        f"Unknown help topic `{key}`.\n"
        "Available categories: `/help policy`, `/help setting`, `/help workflow`, `/help system`"
    )
