"""Builtin tools package and default registry factory."""
from pathlib import Path
from typing import Optional
from app.config import get_settings
from app.memory.long_term import SQLiteMemoryStore
from app.skills.loader import SkillRegistry

from app.tools.builtin.calculator import CalculatorTool
from app.tools.builtin.file_tools import (
    ListDirTool,
    ReadFileTool,
    SearchTextTool,
    WriteFileTool,
)
from app.tools.builtin.memory_tools import SaveMemoryTool, SearchMemoryTool
from app.tools.builtin.remote_tools import (
    RemoteExecTool,
    RemoteListDirTool,
    RemoteNodesTool,
    RemoteReadFileTool,
    resolve_ssot_dir,
)
from app.tools.builtin.shell_tool import RunCommandTool
from app.tools.builtin.skill_tools import LoadSkillTool
from app.tools.builtin.time_tool import GetCurrentTimeTool
from app.tools.registry import ToolRegistry


def create_default_registry(
    workspace_root: Optional[Path] = None,
    memory_store: Optional[SQLiteMemoryStore] = None,
    session_id: Optional[str] = None,
    skill_registry: Optional[SkillRegistry] = None,
    ssot_dir: Optional[Path] = None,
) -> ToolRegistry:
    """Create a ToolRegistry pre-populated with general-purpose builtin tools."""
    registry = ToolRegistry()
    registry.register(GetCurrentTimeTool())
    registry.register(CalculatorTool())
    root = Path(workspace_root).resolve() if workspace_root else get_settings().workspace_root
    protected = [get_settings().prompts_dir]
    registry.register(ReadFileTool(workspace_root=root))
    registry.register(WriteFileTool(workspace_root=root, protected_dirs=protected))
    registry.register(ListDirTool(workspace_root=root))
    registry.register(SearchTextTool(workspace_root=root))
    registry.register(RunCommandTool(workspace_root=root, protected_dirs=protected))
    store = memory_store or SQLiteMemoryStore()
    registry.register(SaveMemoryTool(memory_store=store, session_id=session_id))
    registry.register(SearchMemoryTool(memory_store=store))
    registry.register(LoadSkillTool(skill_registry=skill_registry or SkillRegistry()))
    resolved_ssot = resolve_ssot_dir(ssot_dir)
    if (resolved_ssot / "bootstrap" / "nodes").is_dir():
        registry.register(RemoteNodesTool(ssot_dir=resolved_ssot))
        registry.register(RemoteListDirTool(ssot_dir=resolved_ssot))
        registry.register(RemoteReadFileTool(ssot_dir=resolved_ssot))
        registry.register(RemoteExecTool(ssot_dir=resolved_ssot))
    return registry


__all__ = [
    "CalculatorTool",
    "GetCurrentTimeTool",
    "ListDirTool",
    "LoadSkillTool",
    "ReadFileTool",
    "RemoteExecTool",
    "RemoteListDirTool",
    "RemoteNodesTool",
    "RemoteReadFileTool",
    "RunCommandTool",
    "SaveMemoryTool",
    "SearchMemoryTool",
    "SearchTextTool",
    "WriteFileTool",
    "create_default_registry",
]
