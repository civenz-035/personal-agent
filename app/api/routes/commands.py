"""HTTP routes for listing and inspecting slash commands."""
from typing import Any, Dict, List

from fastapi import APIRouter, Depends

from app.commands.registry import BUILTIN_DESCRIPTIONS, CommandRegistry
from app.security import Role, require_auth

router = APIRouter()


@router.get("/commands", dependencies=[Depends(require_auth(Role.READER))])
async def list_commands() -> Dict[str, Any]:
    """List builtin system commands and markdown workflow commands."""
    registry = CommandRegistry()
    registry.ensure_defaults()
    prompt_cmds = registry.load_prompt_commands()

    seen = set()
    workflows: List[Dict[str, Any]] = []
    for cmd in prompt_cmds.values():
        if cmd.name in seen:
            continue
        seen.add(cmd.name)
        workflows.append(
            {
                "name": cmd.name,
                "description": cmd.description,
                "aliases": cmd.aliases,
                "path": cmd.path,
            }
        )

    builtins = [
        {"name": name, "description": desc}
        for name, desc in BUILTIN_DESCRIPTIONS.items()
    ]
    return {
        "commands_dir": str(registry.commands_dir),
        "builtin": builtins,
        "workflows": sorted(workflows, key=lambda item: item["name"]),
    }
