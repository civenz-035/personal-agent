"""Builtin sandboxed shell command execution tool (requires HITL approval)."""
import asyncio
from pathlib import Path
from typing import List, Optional
from pydantic import BaseModel, Field

from app.security.policy import RiskLevel
from app.tools.base import BaseTool
from app.tools.builtin.file_tools import _resolve_in_workspace

DEFAULT_SHELL_TIMEOUT = 30
DEFAULT_MAX_OUTPUT_CHARS = 8000


class RunCommandArgs(BaseModel):
    command: str = Field(
        ...,
        description="Shell command to execute inside the workspace (e.g. 'git status', 'python -m pytest').",
    )
    cwd: str = Field(
        default=".",
        description="Relative working directory inside workspace_root (default: '.').",
    )
    timeout_sec: int = Field(
        default=DEFAULT_SHELL_TIMEOUT,
        ge=1,
        le=120,
        description="Timeout in seconds before terminating the command.",
    )


class RunCommandTool(BaseTool):
    """Execute a shell command inside the workspace with timeout and output capping."""

    name = "run_command"
    description = (
        "Execute a terminal/shell command inside the workspace (e.g. git, python, pytest, ssh). "
        "Classified as DANGEROUS and requires human approval before execution."
    )
    args_schema = RunCommandArgs
    risk_level = RiskLevel.DANGEROUS

    def __init__(
        self,
        workspace_root: Optional[Path] = None,
        max_chars: int = DEFAULT_MAX_OUTPUT_CHARS,
        protected_dirs: Optional[List[Path]] = None,
    ) -> None:
        self.workspace_root = (workspace_root or Path.cwd()).resolve()
        self.max_chars = max_chars
        self.protected_dirs = [
            Path(directory).resolve() for directory in (protected_dirs or [])
        ]

    def _touches_protected(self, command: str) -> bool:
        """Best-effort guard: refuse commands that name a protected directory."""
        lowered = command.lower().replace("\\", "/")
        for directory in self.protected_dirs:
            hints = {str(directory).lower().replace("\\", "/")}
            try:
                hints.add(
                    str(directory.relative_to(self.workspace_root))
                    .lower()
                    .replace("\\", "/")
                )
            except ValueError:
                pass
            if any(hint and hint in lowered for hint in hints):
                return True
        return False

    async def run(
        self,
        command: str,
        cwd: str = ".",
        timeout_sec: int = DEFAULT_SHELL_TIMEOUT,
    ) -> str:
        if self._touches_protected(command):
            return (
                "Error: command targets a protected directory. System prompt files "
                "can only be edited from Settings > Prompt (SOUL.md / AGENTS.md)."
            )
        try:
            work_dir = _resolve_in_workspace(self.workspace_root, cwd)
        except PermissionError as exc:
            return f"Error: {exc}"

        if not work_dir.exists() or not work_dir.is_dir():
            return f"Error: working directory not found: '{cwd}'"

        proc = await asyncio.create_subprocess_shell(
            command,
            cwd=str(work_dir),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )

        try:
            stdout_b, stderr_b = await asyncio.wait_for(
                proc.communicate(), timeout=timeout_sec
            )
        except asyncio.TimeoutError:
            proc.kill()
            await proc.communicate()
            return f"Error: command timed out after {timeout_sec}s: {command}"
        except asyncio.CancelledError:
            proc.kill()
            await proc.communicate()
            raise

        stdout = stdout_b.decode("utf-8", errors="replace").strip()
        stderr = stderr_b.decode("utf-8", errors="replace").strip()

        parts = [f"exit_code: {proc.returncode}"]
        if stdout:
            parts.append(f"stdout:\n{stdout}")
        if stderr:
            parts.append(f"stderr:\n{stderr}")
        output = "\n".join(parts)

        if len(output) > self.max_chars:
            output = (
                output[: self.max_chars]
                + f"\n... [truncated at {self.max_chars} chars]"
            )
        return output
