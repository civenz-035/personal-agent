"""Model Context Protocol (MCP) JSON-RPC 2.0 client & dynamic tool wrapper (M14)."""
import asyncio
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional

import httpx
from pydantic import BaseModel, Field

from app.config import get_settings
from app.security.policy import RiskLevel
from app.tools.base import BaseTool
from app.tools.registry import ToolRegistry

MCPTransport = Literal["stdio", "http"]


class MCPServerConfig(BaseModel):
    """Configuration for an external MCP tool server."""

    name: str = Field(..., min_length=1)
    transport: MCPTransport = "stdio"
    command: Optional[str] = None
    args: List[str] = Field(default_factory=list)
    env: Dict[str, str] = Field(default_factory=dict)
    cwd: Optional[str] = None
    url: Optional[str] = None
    headers: Dict[str, str] = Field(default_factory=dict)
    enabled: bool = True
    risk_level: RiskLevel = RiskLevel.WRITE
    timeout_sec: float = Field(default=15.0, ge=1.0, le=120.0)


class MCPToolDefinition(BaseModel):
    """Tool metadata returned by MCP tools/list."""

    name: str
    description: str = ""
    inputSchema: Dict[str, Any] = Field(
        default_factory=lambda: {"type": "object", "properties": {}}
    )


class MCPConfigStore:
    """Persist and manage MCP server configurations in a JSON file."""

    def __init__(self, config_path: Optional[Path] = None) -> None:
        self.config_path = (
            Path(config_path) if config_path is not None else get_settings().mcp_servers_path
        )

    def list_servers(self) -> List[MCPServerConfig]:
        if not self.config_path.exists():
            return []
        raw = json.loads(self.config_path.read_text(encoding="utf-8") or "[]")
        if not isinstance(raw, list):
            return []
        return [MCPServerConfig(**item) for item in raw]

    def _save_all(self, servers: List[MCPServerConfig]) -> None:
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        payload = [s.model_dump() for s in servers]
        self.config_path.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
        )

    def upsert_server(self, config: MCPServerConfig) -> MCPServerConfig:
        servers = [s for s in self.list_servers() if s.name != config.name]
        servers.append(config)
        servers.sort(key=lambda s: s.name.lower())
        self._save_all(servers)
        return config

    def get_server(self, name: str) -> Optional[MCPServerConfig]:
        for s in self.list_servers():
            if s.name == name:
                return s
        return None

    def delete_server(self, name: str) -> bool:
        servers = self.list_servers()
        remaining = [s for s in servers if s.name != name]
        if len(remaining) == len(servers):
            return False
        self._save_all(remaining)
        return True


class MCPClient:
    """Lightweight async MCP JSON-RPC 2.0 client supporting stdio and HTTP."""

    def __init__(
        self,
        config: MCPServerConfig,
        http_transport: Optional[httpx.AsyncBaseTransport] = None,
    ) -> None:
        self.config = config
        self._http_transport = http_transport
        self._process: Optional[asyncio.subprocess.Process] = None
        self._http_client: Optional[httpx.AsyncClient] = None
        self._req_id = 0
        self._initialized = False

    def _next_id(self) -> int:
        self._req_id += 1
        return self._req_id

    async def __aenter__(self) -> "MCPClient":
        await self.connect()
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        await self.close()

    async def connect(self) -> None:
        if self.config.transport == "stdio":
            if not self.config.command:
                raise ValueError(f"MCP server '{self.config.name}' requires 'command'.")
            merged_env = os.environ.copy()
            merged_env.update(self.config.env)
            self._process = await asyncio.create_subprocess_exec(
                self.config.command,
                *self.config.args,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=merged_env,
                cwd=self.config.cwd,
            )
        elif self.config.transport == "http":
            if not self.config.url:
                raise ValueError(f"MCP server '{self.config.name}' requires 'url'.")
            self._http_client = httpx.AsyncClient(
                base_url=self.config.url,
                headers=self.config.headers,
                timeout=self.config.timeout_sec,
                transport=self._http_transport,
            )
        else:
            raise ValueError(f"Unsupported MCP transport: {self.config.transport}")

        await self._rpc(
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "personal-agent-runtime", "version": "1.0.0"},
            },
        )
        await self._notify("notifications/initialized", {})
        self._initialized = True

    async def close(self) -> None:
        if self._http_client is not None:
            await self._http_client.aclose()
            self._http_client = None
        if self._process is not None:
            if self._process.stdin is not None:
                try:
                    self._process.stdin.close()
                except Exception:
                    pass
            if self._process.returncode is None:
                self._process.terminate()
                try:
                    await asyncio.wait_for(self._process.wait(), timeout=2.0)
                except asyncio.TimeoutError:
                    self._process.kill()
                    await self._process.wait()
            self._process = None
        self._initialized = False

    async def _notify(self, method: str, params: Dict[str, Any]) -> None:
        payload = {"jsonrpc": "2.0", "method": method, "params": params}
        if self.config.transport == "stdio":
            if self._process is None or self._process.stdin is None:
                return
            line = (json.dumps(payload) + "\n").encode("utf-8")
            self._process.stdin.write(line)
            await self._process.stdin.drain()
        elif self.config.transport == "http" and self._http_client is not None:
            try:
                await self._http_client.post("", json=payload)
            except Exception:
                # Notifications do not require a response body.
                pass

    async def _rpc(self, method: str, params: Optional[Dict[str, Any]] = None) -> Any:
        req_id = self._next_id()
        payload: Dict[str, Any] = {
            "jsonrpc": "2.0",
            "id": req_id,
            "method": method,
            "params": params or {},
        }
        if self.config.transport == "stdio":
            if (
                self._process is None
                or self._process.stdin is None
                or self._process.stdout is None
            ):
                raise RuntimeError("MCP stdio process is not connected.")
            self._process.stdin.write((json.dumps(payload) + "\n").encode("utf-8"))
            await self._process.stdin.drain()
            while True:
                raw_line = await asyncio.wait_for(
                    self._process.stdout.readline(),
                    timeout=self.config.timeout_sec,
                )
                if not raw_line:
                    stderr_bytes = b""
                    if self._process.stderr is not None:
                        stderr_bytes = await self._process.stderr.read()
                    raise RuntimeError(
                        f"MCP stdio server '{self.config.name}' closed stdout: "
                        f"{stderr_bytes.decode('utf-8', errors='replace').strip()}"
                    )
                text = raw_line.decode("utf-8", errors="replace").strip()
                if not text:
                    continue
                resp = json.loads(text)
                if resp.get("id") == req_id:
                    break
        elif self.config.transport == "http":
            if self._http_client is None:
                raise RuntimeError("MCP HTTP client is not connected.")
            http_resp = await self._http_client.post("", json=payload)
            http_resp.raise_for_status()
            resp = http_resp.json()
        else:
            raise ValueError(f"Unsupported transport: {self.config.transport}")

        if "error" in resp and resp["error"] is not None:
            err = resp["error"]
            raise RuntimeError(f"MCP error ({err.get('code')}): {err.get('message')}")
        return resp.get("result", {})

    async def list_tools(self) -> List[MCPToolDefinition]:
        if not self._initialized:
            await self.connect()
        result = await self._rpc("tools/list", {})
        raw_tools = result.get("tools", []) if isinstance(result, dict) else []
        return [MCPToolDefinition(**item) for item in raw_tools]

    async def call_tool(self, tool_name: str, arguments: Dict[str, Any]) -> str:
        if not self._initialized:
            await self.connect()
        result = await self._rpc(
            "tools/call", {"name": tool_name, "arguments": arguments}
        )
        if not isinstance(result, dict):
            return str(result)
        content_blocks = result.get("content", [])
        if isinstance(content_blocks, list) and content_blocks:
            texts: List[str] = []
            for block in content_blocks:
                if isinstance(block, dict) and "text" in block:
                    texts.append(str(block["text"]))
                else:
                    texts.append(json.dumps(block, ensure_ascii=False))
            output = "\n".join(texts)
        else:
            output = json.dumps(result, ensure_ascii=False)
        if result.get("isError"):
            return f"Error from MCP tool '{tool_name}': {output}"
        return output


class MCPToolWrapper(BaseTool):
    """Adapts a remote MCP tool into a local BaseTool for ToolRegistry."""

    def __init__(
        self,
        server_name: str,
        definition: MCPToolDefinition,
        client: MCPClient,
        risk_level: RiskLevel = RiskLevel.WRITE,
    ) -> None:
        self.server_name = server_name
        self.remote_name = definition.name
        self.name = f"mcp_{server_name}_{definition.name}"
        self.description = definition.description or f"MCP tool {definition.name} ({server_name})"
        self._input_schema = definition.inputSchema or {
            "type": "object",
            "properties": {},
        }
        self._client = client
        self.risk_level = risk_level

    def to_openai_schema(self) -> Dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self._input_schema,
            },
        }

    async def invoke(self, raw_args: Dict[str, Any]) -> str:
        if "_raw_invalid_json" in raw_args:
            return (
                f"Error: invalid JSON arguments for tool '{self.name}': "
                f"{raw_args['_raw_invalid_json']}"
            )
        return await self.run(**raw_args)

    async def run(self, **kwargs: Any) -> str:
        return await self._client.call_tool(self.remote_name, kwargs)


class MCPClientManager:
    """Connects to configured MCP servers, registers their tools, and cleans up."""

    def __init__(self, config_store: Optional[MCPConfigStore] = None) -> None:
        self.config_store = config_store or MCPConfigStore()
        self._clients: List[MCPClient] = []
        self.errors: Dict[str, str] = {}

    async def connect_and_register(self, registry: ToolRegistry) -> List[str]:
        """Connect to all enabled MCP servers and register their tools."""
        registered: List[str] = []
        for server in self.config_store.list_servers():
            if not server.enabled:
                continue
            client = MCPClient(server)
            try:
                await client.connect()
                tools = await client.list_tools()
                self._clients.append(client)
                for definition in tools:
                    wrapper = MCPToolWrapper(
                        server_name=server.name,
                        definition=definition,
                        client=client,
                        risk_level=server.risk_level,
                    )
                    registry.register(wrapper)
                    registered.append(wrapper.name)
            except Exception as exc:
                self.errors[server.name] = str(exc)
                await client.close()
        return registered

    async def close_all(self) -> None:
        for client in self._clients:
            await client.close()
        self._clients.clear()
