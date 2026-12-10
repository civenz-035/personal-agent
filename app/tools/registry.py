"""ToolRegistry for registering, exporting schemas, and dispatching tool calls."""
from typing import Dict, List, Optional

from app.providers.base import ToolCall
from app.tools.base import BaseTool


class ToolRegistry:
    """Central registry that manages available tools and executes ToolCalls."""

    def __init__(self) -> None:
        self._tools: Dict[str, BaseTool] = {}

    def register(self, tool: BaseTool) -> None:
        """Register a tool instance. Raises ValueError on duplicate names."""
        if not tool.name or not tool.name.strip():
            raise ValueError("Tool name must not be empty")
        if tool.name in self._tools:
            raise ValueError(f"Tool '{tool.name}' is already registered")
        self._tools[tool.name] = tool

    def get(self, name: str) -> Optional[BaseTool]:
        """Return a registered tool by name, or None if not found."""
        return self._tools.get(name)

    def list_tools(self) -> List[str]:
        """Return all registered tool names."""
        return list(self._tools.keys())

    def list_tool_info(self) -> List[Dict[str, str]]:
        """Return name, description, and risk level for every registered tool."""
        return [
            {
                "name": tool.name,
                "description": tool.description,
                "risk_level": tool.risk_level.value,
            }
            for tool in self._tools.values()
        ]

    def to_openai_tools(
        self, allowed_names: Optional[List[str]] = None
    ) -> List[Dict]:
        """Export registered tools as OpenAI-compatible tool schemas."""
        if allowed_names is None:
            tools = self._tools.values()
        else:
            tools = [
                self._tools[name]
                for name in allowed_names
                if name in self._tools
            ]
        return [tool.to_openai_schema() for tool in tools]

    async def execute(
        self, tool_call: ToolCall, allowed_names: Optional[List[str]] = None
    ) -> str:
        """Dispatch a ToolCall, optionally enforcing a per-run allowlist."""
        if allowed_names is not None and tool_call.name not in allowed_names:
            return f"Error: tool '{tool_call.name}' is not enabled for this run."
        tool = self.get(tool_call.name)
        if tool is None:
            available = ", ".join(self.list_tools()) or "(none)"
            return (
                f"Error: unknown tool '{tool_call.name}'. "
                f"Available tools: {available}"
            )
        return await tool.invoke(tool_call.arguments)
