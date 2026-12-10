"""Builtin tools package and default registry factory."""
from pathlib import Path
from typing import Optional
from app.config import get_settings

from app.tools.builtin.calculator import CalculatorTool
from app.tools.builtin.file_tools import (
    ListDirTool,
    ReadFileTool,
    SearchTextTool,
    WriteFileTool,
)
from app.tools.builtin.shell_tool import RunCommandTool
from app.tools.builtin.time_tool import GetCurrentTimeTool
from app.tools.registry import ToolRegistry


def create_default_registry(workspace_root: Optional[Path] = None) -> ToolRegistry:
    """Create a ToolRegistry pre-populated with general-purpose builtin tools."""
    registry = ToolRegistry()
    registry.register(GetCurrentTimeTool())
    registry.register(CalculatorTool())
    root = Path(workspace_root).resolve() if workspace_root else get_settings().workspace_root
    registry.register(ReadFileTool(workspace_root=root))
    registry.register(WriteFileTool(workspace_root=root))
    registry.register(ListDirTool(workspace_root=root))
    registry.register(SearchTextTool(workspace_root=root))
    registry.register(RunCommandTool(workspace_root=root))
    return registry


__all__ = [
    "CalculatorTool",
    "GetCurrentTimeTool",
    "ListDirTool",
    "ReadFileTool",
    "RunCommandTool",
    "SearchTextTool",
    "WriteFileTool",
    "create_default_registry",
]
