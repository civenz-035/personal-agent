"""Dynamic Python tool plugin loader (M14)."""
import importlib.util
from pathlib import Path
from typing import Dict, List, Optional
from uuid import uuid4

from pydantic import BaseModel, Field

from app.config import get_settings
from app.tools.base import BaseTool
from app.tools.registry import ToolRegistry


class PluginLoadReport(BaseModel):
    """Summary of plugin discovery and registration."""

    loaded_plugins: List[str] = Field(default_factory=list)
    registered_tools: List[str] = Field(default_factory=list)
    errors: Dict[str, str] = Field(default_factory=dict)


class PluginLoader:
    """Discover and load Python tool plugins from a configured directory."""

    def __init__(self, plugins_dir: Optional[Path] = None) -> None:
        self.plugins_dir = (
            Path(plugins_dir).resolve()
            if plugins_dir is not None
            else get_settings().plugins_dir
        )

    def discover_files(self) -> List[Path]:
        """Return sorted plugin Python files (*.py or */plugin.py)."""
        if not self.plugins_dir.exists() or not self.plugins_dir.is_dir():
            return []
        candidates: List[Path] = []
        for entry in sorted(self.plugins_dir.iterdir()):
            if entry.is_file() and entry.suffix == ".py" and not entry.name.startswith("_"):
                candidates.append(entry)
            elif entry.is_dir() and not entry.name.startswith("_"):
                plugin_entry = entry / "plugin.py"
                if plugin_entry.is_file():
                    candidates.append(plugin_entry)
        return candidates

    def load_into(self, registry: ToolRegistry) -> PluginLoadReport:
        """Load all discovered plugins into registry, isolating per-plugin failures."""
        report = PluginLoadReport()
        for path in self.discover_files():
            plugin_label = path.parent.name if path.name == "plugin.py" else path.stem
            try:
                module_name = f"par_plugin_{plugin_label}_{uuid4().hex[:8]}"
                spec = importlib.util.spec_from_file_location(module_name, str(path))
                if spec is None or spec.loader is None:
                    raise ImportError(f"Cannot create module spec for {path}")
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)

                before = set(registry.list_tools())
                register_fn = getattr(module, "register_tools", None)
                if callable(register_fn):
                    register_fn(registry)
                else:
                    tools_attr = getattr(module, "TOOLS", None)
                    if isinstance(tools_attr, (list, tuple)):
                        for tool in tools_attr:
                            if isinstance(tool, BaseTool):
                                registry.register(tool)
                    else:
                        raise ValueError(
                            "Plugin must define register_tools(registry) or TOOLS list."
                        )

                after = set(registry.list_tools())
                report.loaded_plugins.append(plugin_label)
                report.registered_tools.extend(sorted(after - before))
            except Exception as exc:
                report.errors[plugin_label] = str(exc)
        return report
