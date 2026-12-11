"""Builtin sandboxed file reading, writing, listing, and searching tools."""
from pathlib import Path
import re
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field

from app.security.policy import RiskLevel
from app.tools.base import BaseTool

DEFAULT_MAX_CHARS = 8000
IGNORED_DIRS = {".git", ".venv", "venv", "__pycache__", "node_modules", ".pytest_cache"}


def _resolve_in_workspace(workspace_root: Path, rel_path: str) -> Path:
    """Resolve a relative path and ensure it stays inside workspace_root."""
    candidate = (workspace_root / rel_path).resolve()
    try:
        candidate.relative_to(workspace_root)
    except ValueError as exc:
        raise PermissionError(
            f"Access denied: '{rel_path}' is outside workspace root"
        ) from exc
    return candidate


class ReadFileArgs(BaseModel):
    path: str = Field(
        ...,
        description="Relative path to the file inside the workspace (e.g. 'README.md').",
    )
    start_line: Optional[int] = Field(
        default=None,
        ge=1,
        description="Optional 1-based start line number.",
    )
    end_line: Optional[int] = Field(
        default=None,
        ge=1,
        description="Optional 1-based inclusive end line number.",
    )


class ReadFileTool(BaseTool):
    """Read a UTF-8 text file safely within a configured workspace root."""

    name = "read_file"
    description = (
        "Read the contents of a text file inside the workspace. "
        "Supports optional start_line and end_line."
    )
    args_schema = ReadFileArgs

    def __init__(
        self,
        workspace_root: Optional[Path] = None,
        max_chars: int = DEFAULT_MAX_CHARS,
    ) -> None:
        self.workspace_root = (workspace_root or Path.cwd()).resolve()
        self.max_chars = max_chars

    def _resolve_safe_path(self, rel_path: str) -> Path:
        """Resolve path and verify it stays inside workspace_root."""
        candidate = (self.workspace_root / rel_path).resolve()
        try:
            candidate.relative_to(self.workspace_root)
        except ValueError as exc:
            raise PermissionError(
                f"Access denied: '{rel_path}' is outside workspace root"
            ) from exc
        return candidate

    async def run(
        self,
        path: str,
        start_line: Optional[int] = None,
        end_line: Optional[int] = None,
    ) -> str:
        try:
            target = self._resolve_safe_path(path)
        except PermissionError as exc:
            return f"Error: {exc}"

        if not target.exists():
            return f"Error: file not found: '{path}'"
        if not target.is_file():
            return f"Error: '{path}' is not a regular file"

        try:
            lines = target.read_text(encoding="utf-8").splitlines()
        except UnicodeDecodeError:
            return f"Error: '{path}' is not a valid UTF-8 text file"

        s_idx = (start_line - 1) if start_line else 0
        e_idx = end_line if end_line else len(lines)
        if s_idx >= len(lines):
            return f"Error: start_line {start_line} exceeds total lines ({len(lines)})"

        selected = lines[s_idx:e_idx]
        numbered = [
            f"{idx}: {line}"
            for idx, line in enumerate(selected, start=s_idx + 1)
        ]
        output = "\n".join(numbered)

        if len(output) > self.max_chars:
            output = (
                output[: self.max_chars]
                + f"\n... [truncated at {self.max_chars} chars; use start_line/end_line]"
            )
        return output


class WriteFileArgs(BaseModel):
    path: str = Field(
        ...,
        description="Relative path to the file inside the workspace (e.g. 'notes/todo.txt').",
    )
    content: str = Field(
        ...,
        description="Full text content to write to the file.",
    )
    overwrite: bool = Field(
        default=False,
        description="Whether to overwrite the file if it already exists.",
    )


class WriteFileTool(BaseTool):
    """Write a UTF-8 text file safely within a configured workspace root."""

    @staticmethod
    def _normalize_args(raw: Dict[str, Any]) -> Dict[str, Any]:
        """Accept ``file_path`` as a friendly alias for ``path``."""
        if (
            isinstance(raw, dict)
            and "path" not in raw
            and isinstance(raw.get("file_path"), str)
        ):
            return {**raw, "path": raw["file_path"]}
        return raw

    async def invoke(self, raw_args: Dict[str, Any]) -> str:
        return await super().invoke(self._normalize_args(raw_args))

    name = "write_file"
    description = (
        "Create or overwrite a text file inside the workspace. "
        "Requires approval because it modifies the filesystem."
    )
    args_schema = WriteFileArgs
    risk_level = RiskLevel.WRITE

    def __init__(
        self,
        workspace_root: Optional[Path] = None,
        protected_dirs: Optional[List[Path]] = None,
    ) -> None:
        self.workspace_root = (workspace_root or Path.cwd()).resolve()
        self.protected_dirs = [
            Path(directory).resolve() for directory in (protected_dirs or [])
        ]

    def _resolve_safe_path(self, rel_path: str) -> Path:
        candidate = (self.workspace_root / rel_path).resolve()
        try:
            candidate.relative_to(self.workspace_root)
        except ValueError as exc:
            raise PermissionError(
                f"Access denied: '{rel_path}' is outside workspace root"
            ) from exc
        for protected in self.protected_dirs:
            if candidate == protected or protected in candidate.parents:
                raise PermissionError(
                    f"'{rel_path}' is protected: system prompt files can only be "
                    "edited from Settings > Prompt (SOUL.md / AGENTS.md)"
                )
        return candidate

    async def run(
        self,
        path: str,
        content: str,
        overwrite: bool = False,
    ) -> str:
        try:
            target = self._resolve_safe_path(path)
        except PermissionError as exc:
            return f"Error: {exc}"

        if target.exists() and not overwrite:
            return (
                f"Error: file '{path}' already exists and overwrite=False. "
                "Pass overwrite=true to replace it."
            )

        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return f"Successfully wrote {len(content)} chars to '{path}'."


class ListDirArgs(BaseModel):
    path: str = Field(
        default=".",
        description="Relative directory path inside the workspace (default: '.').",
    )
    max_entries: int = Field(
        default=100,
        ge=1,
        le=500,
        description="Maximum number of entries to return.",
    )


class ListDirTool(BaseTool):
    """List files and subdirectories inside a workspace directory."""

    name = "list_dir"
    description = "List files and directories inside a relative path in the workspace."
    args_schema = ListDirArgs
    risk_level = RiskLevel.READ_ONLY

    def __init__(self, workspace_root: Optional[Path] = None) -> None:
        self.workspace_root = (workspace_root or Path.cwd()).resolve()

    async def run(self, path: str = ".", max_entries: int = 100) -> str:
        try:
            target = _resolve_in_workspace(self.workspace_root, path)
        except PermissionError as exc:
            return f"Error: {exc}"

        if not target.exists():
            return f"Error: directory not found: '{path}'"
        if not target.is_dir():
            return f"Error: '{path}' is not a directory"

        entries: List[str] = []
        for item in sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
            if item.name in IGNORED_DIRS:
                continue
            suffix = "/" if item.is_dir() else f" ({item.stat().st_size} bytes)"
            entries.append(f"{item.name}{suffix}")
            if len(entries) >= max_entries:
                entries.append(f"... [truncated at {max_entries} entries]")
                break
        return "\n".join(entries) if entries else "(empty directory)"


class SearchTextArgs(BaseModel):
    pattern: str = Field(
        ...,
        description="Substring or regex pattern to search for in workspace text files.",
    )
    path: str = Field(
        default=".",
        description="Relative directory or file path to search within (default: '.').",
    )
    max_matches: int = Field(
        default=50,
        ge=1,
        le=200,
        description="Maximum matching lines to return.",
    )


class SearchTextTool(BaseTool):
    """Search for text/regex patterns across files inside the workspace."""

    name = "search_text"
    description = (
        "Search for a text or regex pattern across files in the workspace "
        "(skips .git, .venv, __pycache__, node_modules)."
    )
    args_schema = SearchTextArgs
    risk_level = RiskLevel.READ_ONLY

    def __init__(self, workspace_root: Optional[Path] = None) -> None:
        self.workspace_root = (workspace_root or Path.cwd()).resolve()

    async def run(
        self,
        pattern: str,
        path: str = ".",
        max_matches: int = 50,
    ) -> str:
        try:
            root = _resolve_in_workspace(self.workspace_root, path)
        except PermissionError as exc:
            return f"Error: {exc}"

        if not root.exists():
            return f"Error: path not found: '{path}'"

        try:
            regex = re.compile(pattern)
        except re.error as exc:
            return f"Error: invalid regex pattern '{pattern}': {exc}"

        files = [root] if root.is_file() else sorted(root.rglob("*"))
        matches: List[str] = []

        for file_path in files:
            if not file_path.is_file():
                continue
            if any(part in IGNORED_DIRS for part in file_path.parts):
                continue
            try:
                text = file_path.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue

            rel = file_path.relative_to(self.workspace_root).as_posix()
            for line_no, line in enumerate(text.splitlines(), start=1):
                if regex.search(line):
                    matches.append(f"{rel}:{line_no}: {line.strip()}")
                    if len(matches) >= max_matches:
                        matches.append(f"... [truncated at {max_matches} matches]")
                        return "\n".join(matches)

        return "\n".join(matches) if matches else f"No matches found for '{pattern}'."
