"""Builtin tools for inspecting and executing commands on SSOT mesh nodes over SSH."""
import asyncio
import os
import re
import shlex
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional

from pydantic import BaseModel, Field

from app.security.policy import RiskLevel
from app.tools.base import BaseTool

DEFAULT_REMOTE_TIMEOUT = 30
DEFAULT_REMOTE_MAX_CHARS = 8000

_EXPORT_RE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)=(.+?)\s*$")
_VAR_DEFAULT_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*):-([^}]*)\}")
_VAR_SIMPLE_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")

_SENSITIVE_PATTERNS = (
    ".env",
    ".env.secret",
    ".env.bak",
    "auth_info_baileys",
    "data/prompts",
    ".ssh/id_",
    ".pem",
    ".key",
)


@dataclass(frozen=True)
class NodeInfo:
    """Resolved mesh node metadata from SSOT bootstrap/nodes/*.node.env."""

    name: str
    host: str
    ip: str
    user: str
    port: int
    description: str = ""

    @property
    def target_host(self) -> str:
        return self.host or self.ip


def resolve_ssot_dir(ssot_dir: Optional[Path] = None) -> Path:
    """Return the SSOT root directory from argument, $SSOT, or ~/ssot."""
    if ssot_dir is not None:
        return Path(ssot_dir).expanduser().resolve()
    env_val = os.environ.get("SSOT", "").strip()
    if env_val:
        return Path(env_val).expanduser().resolve()
    return (Path.home() / "ssot").resolve()


def _strip_quotes(raw: str) -> str:
    val = raw.strip()
    if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
        return val[1:-1]
    return val


def _expand_vars(value: str, env_map: Dict[str, str]) -> str:
    def _replace_default(match: re.Match) -> str:
        var_name, default_val = match.group(1), match.group(2)
        resolved = env_map.get(var_name, "")
        return resolved if resolved else _expand_vars(default_val, env_map)

    expanded = _VAR_DEFAULT_RE.sub(_replace_default, value)
    expanded = _VAR_SIMPLE_RE.sub(lambda m: env_map.get(m.group(1), ""), expanded)
    return expanded


def _parse_env_file(path: Path, base_env: Dict[str, str]) -> Dict[str, str]:
    parsed = dict(base_env)
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        match = _EXPORT_RE.match(stripped)
        if not match:
            continue
        key, raw_val = match.group(1), match.group(2)
        # Never ingest Syncthing API keys or secrets into tool state.
        if "KEY" in key or "SECRET" in key or "TOKEN" in key:
            continue
        val = _strip_quotes(raw_val)
        parsed[key] = _expand_vars(val, parsed)
    return parsed


def _extract_description(path: Path) -> str:
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines()[:5]:
        stripped = line.strip()
        if stripped.startswith("#"):
            cleaned = stripped.lstrip("#").strip("- ").rstrip("- ").strip()
            if cleaned:
                return cleaned
    return ""


class SSOTNodeRegistry:
    """Read-only loader for mesh node profiles defined in SSOT."""

    def __init__(self, ssot_dir: Optional[Path] = None) -> None:
        self.ssot_dir = ssot_dir

    def load_nodes(self) -> Dict[str, NodeInfo]:
        root = resolve_ssot_dir(self.ssot_dir)
        nodes_dir = root / "bootstrap" / "nodes"
        if not nodes_dir.is_dir():
            return {}

        base_env: Dict[str, str] = {}
        mesh_file = root / "core" / "node-mesh.sh"
        if mesh_file.is_file():
            base_env = _parse_env_file(mesh_file, {})

        nodes: Dict[str, NodeInfo] = {}
        for env_file in sorted(nodes_dir.glob("*.node.env")):
            if not env_file.is_file():
                continue
            raw_name = env_file.name[: -len(".node.env")]
            node_name = raw_name.lower()
            env_map = _parse_env_file(env_file, base_env)

            prefix = f"NODE_{raw_name.upper().replace('-', '_')}"
            if node_name == "window" and not env_map.get(f"{prefix}_HOST"):
                prefix = "NODE_WIN"

            host = env_map.get(f"{prefix}_HOST", "").strip()
            ip = env_map.get(f"{prefix}_IP", "").strip()
            user = env_map.get(f"{prefix}_USER", "").strip()
            port_raw = env_map.get(f"{prefix}_PORT", "22").strip()
            try:
                port = int(port_raw) if port_raw else 22
            except ValueError:
                port = 22

            if not (host or ip) or not user:
                continue

            nodes[node_name] = NodeInfo(
                name=node_name,
                host=host,
                ip=ip,
                user=user,
                port=port,
                description=_extract_description(env_file),
            )
        return nodes

    def get(self, node_name: str) -> Optional[NodeInfo]:
        return self.load_nodes().get(node_name.strip().lower())


def _is_sensitive_target(text: str) -> bool:
    normalized = text.lower().replace("\\", "/")
    return any(pat in normalized for pat in _SENSITIVE_PATTERNS)


def _quote_remote_path(path: str) -> str:
    cleaned = path.strip() or "."
    if cleaned == "~":
        return "$HOME"
    if cleaned.startswith("~/"):
        return f"$HOME/{shlex.quote(cleaned[2:])}"
    return shlex.quote(cleaned)


def _cap_output(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    return text[:max_chars] + f"\n... [truncated {len(text) - max_chars} chars]"


async def _run_ssh(
    node: NodeInfo,
    remote_cmd: str,
    timeout_sec: int = DEFAULT_REMOTE_TIMEOUT,
    max_chars: int = DEFAULT_REMOTE_MAX_CHARS,
) -> str:
    target = f"{node.user}@{node.target_host}"
    args = [
        "ssh",
        "-o",
        "BatchMode=yes",
        "-o",
        "ConnectTimeout=5",
        "-o",
        "ServerAliveInterval=15",
        "-p",
        str(node.port),
        target,
        "--",
        remote_cmd,
    ]
    try:
        proc = await asyncio.create_subprocess_exec(
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except FileNotFoundError:
        return "Error: 'ssh' binary not found in PATH."

    try:
        stdout_b, stderr_b = await asyncio.wait_for(
            proc.communicate(), timeout=timeout_sec
        )
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return f"Error: SSH command on '{node.name}' timed out after {timeout_sec}s."

    stdout = stdout_b.decode("utf-8", errors="replace").strip()
    stderr = stderr_b.decode("utf-8", errors="replace").strip()

    parts = [f"node: {node.name} ({target}:{node.port}) | exit_code: {proc.returncode}"]
    if stdout:
        parts.append(f"stdout:\n{stdout}")
    if stderr:
        parts.append(f"stderr:\n{stderr}")
    return _cap_output("\n".join(parts), max_chars)


def _resolve_node_or_error(registry: SSOTNodeRegistry, node_name: str) -> tuple[Optional[NodeInfo], Optional[str]]:
    node = registry.get(node_name)
    if node is not None:
        return node, None
    available = ", ".join(sorted(registry.load_nodes().keys())) or "(none)"
    return None, f"Error: unknown SSOT node '{node_name}'. Available nodes: {available}"


class RemoteNodesArgs(BaseModel):
    check_reachability: bool = Field(
        default=False,
        description="If true, perform a quick TCP check (1.5s timeout) on each node's SSH port.",
    )


class RemoteNodesTool(BaseTool):
    """List mesh nodes registered in SSOT bootstrap/nodes/*.node.env."""

    name = "remote_nodes"
    description = (
        "List all mesh nodes registered in SSOT (name, host, Tailscale IP, user, SSH port, description). "
        "Only nodes listed here can be accessed by remote_ls, remote_read, and remote_exec."
    )
    args_schema = RemoteNodesArgs
    risk_level = RiskLevel.READ_ONLY

    def __init__(self, ssot_dir: Optional[Path] = None) -> None:
        self._registry = SSOTNodeRegistry(ssot_dir=ssot_dir)

    async def _tcp_check(self, host: str, port: int) -> str:
        try:
            _, writer = await asyncio.wait_for(
                asyncio.open_connection(host, port), timeout=1.5
            )
            writer.close()
            await writer.wait_closed()
            return "reachable"
        except Exception:
            return "unreachable"

    async def run(self, check_reachability: bool = False) -> str:
        nodes = self._registry.load_nodes()
        if not nodes:
            return f"No SSOT node profiles found under {resolve_ssot_dir(self._registry.ssot_dir)}/bootstrap/nodes."

        statuses: Dict[str, str] = {}
        if check_reachability:
            checks = await asyncio.gather(
                *(
                    self._tcp_check(n.ip or n.host, n.port)
                    for n in nodes.values()
                )
            )
            statuses = dict(zip(nodes.keys(), checks))

        lines = []
        for name, node in nodes.items():
            desc = f" — {node.description}" if node.description else ""
            reach = f" [{statuses[name]}]" if check_reachability else ""
            lines.append(
                f"- {name}: {node.user}@{node.target_host}:{node.port} (ip={node.ip or '-'}){reach}{desc}"
            )
        return "\n".join(lines)


class RemoteListDirArgs(BaseModel):
    node: str = Field(..., description="SSOT node name (e.g. 'dice-lab', 'wsl2').")
    path: str = Field(default="~", description="Remote directory path (default: '~').")
    max_entries: int = Field(default=100, ge=1, le=500)


class RemoteListDirTool(BaseTool):
    """List files in a directory on a remote SSOT node over SSH."""

    name = "remote_ls"
    description = "List files and directories on a registered SSOT mesh node (READ_ONLY)."
    args_schema = RemoteListDirArgs
    risk_level = RiskLevel.READ_ONLY

    def __init__(self, ssot_dir: Optional[Path] = None, max_chars: int = DEFAULT_REMOTE_MAX_CHARS) -> None:
        self._registry = SSOTNodeRegistry(ssot_dir=ssot_dir)
        self.max_chars = max_chars

    async def run(self, node: str, path: str = "~", max_entries: int = 100) -> str:
        if _is_sensitive_target(path):
            return f"Error: access denied to sensitive path '{path}'."
        node_info, err = _resolve_node_or_error(self._registry, node)
        if err or node_info is None:
            return err or "Error: node not found."
        qpath = _quote_remote_path(path)
        return await _run_ssh(
            node_info,
            f"ls -la {qpath} | head -n {max_entries + 3}",
            max_chars=self.max_chars,
        )


class RemoteReadFileArgs(BaseModel):
    node: str = Field(..., description="SSOT node name (e.g. 'dice-lab', 'wsl2').")
    path: str = Field(..., description="Remote file path to read.")
    start_line: int = Field(default=1, ge=1)
    end_line: int = Field(default=200, ge=1, le=2000)


class RemoteReadFileTool(BaseTool):
    """Read a line range from a file on a remote SSOT node over SSH."""

    name = "remote_read"
    description = "Read lines from a text file or log on a registered SSOT mesh node (READ_ONLY)."
    args_schema = RemoteReadFileArgs
    risk_level = RiskLevel.READ_ONLY

    def __init__(self, ssot_dir: Optional[Path] = None, max_chars: int = DEFAULT_REMOTE_MAX_CHARS) -> None:
        self._registry = SSOTNodeRegistry(ssot_dir=ssot_dir)
        self.max_chars = max_chars

    async def run(
        self, node: str, path: str, start_line: int = 1, end_line: int = 200
    ) -> str:
        if _is_sensitive_target(path):
            return f"Error: access denied to sensitive path '{path}'."
        if end_line < start_line:
            return "Error: end_line must be >= start_line."
        node_info, err = _resolve_node_or_error(self._registry, node)
        if err or node_info is None:
            return err or "Error: node not found."
        qpath = _quote_remote_path(path)
        return await _run_ssh(
            node_info,
            f"sed -n '{start_line},{end_line}p' {qpath}",
            max_chars=self.max_chars,
        )


class RemoteExecArgs(BaseModel):
    node: str = Field(..., description="SSOT node name (e.g. 'dice-lab', 'wsl2').")
    command: str = Field(..., description="Shell command to execute on the remote node.")
    cwd: str = Field(default="~", description="Remote working directory (default: '~').")
    timeout_sec: int = Field(default=DEFAULT_REMOTE_TIMEOUT, ge=1, le=120)


class RemoteExecTool(BaseTool):
    """Execute a shell command on a remote SSOT node over SSH (requires HITL approval)."""

    name = "remote_exec"
    description = (
        "Execute a shell command on a registered SSOT mesh node over SSH. "
        "Classified as DANGEROUS and requires human approval before execution."
    )
    args_schema = RemoteExecArgs
    risk_level = RiskLevel.DANGEROUS

    def __init__(self, ssot_dir: Optional[Path] = None, max_chars: int = DEFAULT_REMOTE_MAX_CHARS) -> None:
        self._registry = SSOTNodeRegistry(ssot_dir=ssot_dir)
        self.max_chars = max_chars

    async def run(
        self,
        node: str,
        command: str,
        cwd: str = "~",
        timeout_sec: int = DEFAULT_REMOTE_TIMEOUT,
    ) -> str:
        if _is_sensitive_target(command) or _is_sensitive_target(cwd):
            return "Error: command targets a sensitive or protected path."
        node_info, err = _resolve_node_or_error(self._registry, node)
        if err or node_info is None:
            return err or "Error: node not found."
        qcwd = _quote_remote_path(cwd)
        return await _run_ssh(
            node_info,
            f"cd {qcwd} && {command}",
            timeout_sec=timeout_sec,
            max_chars=self.max_chars,
        )
