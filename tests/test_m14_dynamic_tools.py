"""Tests for M14: Dynamic Tool Architecture (PluginLoader + MCP stdio/HTTP Client + API)."""
import asyncio
import json
from pathlib import Path
import sys
from typing import Any, Dict, List

from fastapi.testclient import TestClient
import httpx
import pytest

from app.config import get_settings
from app.main import app
from app.security.policy import RiskLevel, SecurityPolicy
from app.tools import (
    MCPClient,
    MCPClientManager,
    MCPConfigStore,
    MCPServerConfig,
    PluginLoader,
    ToolRegistry,
    create_default_registry,
)
from app.providers.base import ToolCall


def test_plugin_loader_registers_tools_and_isolates_errors(tmp_path: Path):
    plugins_dir = tmp_path / "plugins"
    plugins_dir.mkdir()

    # Valid plugin using TOOLS list
    (plugins_dir / "greet_plugin.py").write_text(
        """
from pydantic import BaseModel
from app.tools.base import BaseTool

class GreetArgs(BaseModel):
    name: str

class GreetTool(BaseTool):
    name = "plugin_greet"
    description = "Greet a user by name."
    args_schema = GreetArgs

    async def run(self, name: str) -> str:
        return f"Hello, {name}!"

TOOLS = [GreetTool()]
""",
        encoding="utf-8",
    )

    # Valid package plugin using register_tools(registry)
    pkg_dir = plugins_dir / "math_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "plugin.py").write_text(
        """
from pydantic import BaseModel
from app.tools.base import BaseTool

class DoubleArgs(BaseModel):
    x: int

class DoubleTool(BaseTool):
    name = "plugin_double"
    description = "Double an integer."
    args_schema = DoubleArgs

    async def run(self, x: int) -> str:
        return str(x * 2)

def register_tools(registry):
    registry.register(DoubleTool())
""",
        encoding="utf-8",
    )

    # Broken plugin should be recorded in report.errors without crashing
    (plugins_dir / "broken_plugin.py").write_text(
        "raise RuntimeError('boom on import')\n", encoding="utf-8"
    )

    registry = ToolRegistry()
    report = PluginLoader(plugins_dir=plugins_dir).load_into(registry)

    assert set(report.loaded_plugins) == {"greet_plugin", "math_pkg"}
    assert set(report.registered_tools) == {"plugin_greet", "plugin_double"}
    assert "broken_plugin" in report.errors
    assert "boom on import" in report.errors["broken_plugin"]

    out1 = asyncio.run(registry.execute(ToolCall(id="1", name="plugin_greet", arguments={"name": "World"})))
    out2 = asyncio.run(registry.execute(ToolCall(id="2", name="plugin_double", arguments={"x": 21})))
    assert out1 == "Hello, World!"
    assert out2 == "42"


def test_mcp_stdio_client_and_manager_end_to_end(tmp_path: Path):
    server_script = tmp_path / "fake_mcp_server.py"
    server_script.write_text(
        """
import json
import sys

for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    req = json.loads(line)
    method = req.get("method")
    req_id = req.get("id")
    if method == "initialize":
        resp = {"jsonrpc": "2.0", "id": req_id, "result": {"protocolVersion": "2024-11-05", "capabilities": {}}}
    elif method == "notifications/initialized":
        continue
    elif method == "tools/list":
        resp = {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "tools": [
                    {
                        "name": "echo_upper",
                        "description": "Uppercase input text.",
                        "inputSchema": {
                            "type": "object",
                            "properties": {"text": {"type": "string"}},
                            "required": ["text"],
                        },
                    }
                ]
            },
        }
    elif method == "tools/call":
        args = req.get("params", {}).get("arguments", {})
        text = str(args.get("text", "")).upper()
        resp = {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {"content": [{"type": "text", "text": text}]},
        }
    else:
        resp = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": "Method not found"}}
    sys.stdout.write(json.dumps(resp) + "\\n")
    sys.stdout.flush()
""",
        encoding="utf-8",
    )

    store = MCPConfigStore(config_path=tmp_path / "mcp_servers.json")
    store.upsert_server(
        MCPServerConfig(
            name="local_echo",
            transport="stdio",
            command=sys.executable,
            args=[str(server_script)],
            risk_level=RiskLevel.READ_ONLY,
        )
    )

    async def _run():
        registry = create_default_registry(workspace_root=tmp_path)
        manager = MCPClientManager(config_store=store)
        registered = await manager.connect_and_register(registry)
        try:
            assert registered == ["mcp_local_echo_echo_upper"]
            assert manager.errors == {}
            result = await registry.execute(
                ToolCall(
                    id="mc1",
                    name="mcp_local_echo_echo_upper",
                    arguments={"text": "hello mcp"},
                )
            )
            assert result == "HELLO MCP"
        finally:
            await manager.close_all()

    asyncio.run(_run())


def test_mcp_http_transport_and_default_security_policy():
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        method = body.get("method")
        req_id = body.get("id")
        if method == "initialize":
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": req_id, "result": {"capabilities": {}}})
        if method == "notifications/initialized":
            return httpx.Response(204)
        if method == "tools/list":
            return httpx.Response(
                200,
                json={
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "tools": [
                            {
                                "name": "ping",
                                "description": "Ping remote MCP service.",
                                "inputSchema": {"type": "object", "properties": {}},
                            }
                        ]
                    },
                },
            )
        if method == "tools/call":
            return httpx.Response(
                200,
                json={
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"content": [{"type": "text", "text": "pong"}]},
                },
            )
        return httpx.Response(404)

    cfg = MCPServerConfig(name="remote", transport="http", url="http://mcp.local/rpc")
    # Default risk_level for external MCP servers is WRITE -> require_approval
    assert cfg.risk_level == RiskLevel.WRITE
    assert SecurityPolicy().evaluate("mcp_remote_ping", cfg.risk_level) == "require_approval"

    async def _run():
        transport = httpx.MockTransport(handler)
        async with MCPClient(cfg, http_transport=transport) as client:
            tools = await client.list_tools()
            assert [t.name for t in tools] == ["ping"]
            res = await client.call_tool("ping", {})
            assert res == "pong"

    asyncio.run(_run())


def test_plugins_and_mcp_http_endpoints(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    plugins_dir = tmp_path / "plugins"
    plugins_dir.mkdir()
    (plugins_dir / "hello.py").write_text(
        """
from app.tools.base import BaseTool, EmptyArgs

class HelloTool(BaseTool):
    name = "plugin_hello"
    description = "Hello plugin."
    args_schema = EmptyArgs
    async def run(self) -> str:
        return "hi"

TOOLS = [HelloTool()]
""",
        encoding="utf-8",
    )
    monkeypatch.setenv("PLUGINS_DIR", str(plugins_dir))
    monkeypatch.setenv("MCP_SERVERS_PATH", str(tmp_path / "mcp_servers.json"))
    get_settings.cache_clear()
    client = TestClient(app)

    plugins_resp = client.get("/api/tools/plugins")
    assert plugins_resp.status_code == 200
    assert "plugin_hello" in plugins_resp.json()["registered_tools"]

    tools_resp = client.get("/api/agent/tools")
    assert tools_resp.status_code == 200
    assert "plugin_hello" in tools_resp.json()["tools"]

    upsert_resp = client.post(
        "/api/mcp/servers",
        json={
            "name": "demo",
            "transport": "http",
            "url": "http://127.0.0.1:9999/mcp",
            "enabled": False,
        },
    )
    assert upsert_resp.status_code == 200
    assert upsert_resp.json()["server"]["name"] == "demo"

    list_resp = client.get("/api/mcp/servers")
    assert list_resp.status_code == 200
    assert list_resp.json()["count"] == 1

    del_resp = client.delete("/api/mcp/servers/demo")
    assert del_resp.status_code == 200
    assert del_resp.json()["deleted"] is True

    missing_resp = client.delete("/api/mcp/servers/demo")
    assert missing_resp.status_code == 404
    get_settings.cache_clear()
