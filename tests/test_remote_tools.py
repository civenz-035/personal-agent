"""Tests for SSOT-backed remote mesh tools."""
import asyncio
from pathlib import Path

import pytest

from app.security.policy import RiskLevel
from app.tools.builtin import create_default_registry
from app.tools.builtin.remote_tools import (
    RemoteExecTool,
    RemoteListDirTool,
    RemoteNodesTool,
    RemoteReadFileTool,
    SSOTNodeRegistry,
)


def _make_fake_ssot(tmp_path: Path) -> Path:
    ssot = tmp_path / "ssot"
    (ssot / "core").mkdir(parents=True)
    (ssot / "bootstrap" / "nodes" / "pending").mkdir(parents=True)

    (ssot / "core" / "node-mesh.sh").write_text(
        'export SSH_WSL2_PORT=2223\nexport TAILSCALE_IP_DICE_LAB=100.119.5.0\n',
        encoding="utf-8",
    )
    (ssot / "bootstrap" / "nodes" / "dice-lab.node.env").write_text(
        '# --- Node Profile: dice-lab (AWS Lightsail) ---\n'
        'export NODE_DICE_LAB_IP="${TAILSCALE_IP_DICE_LAB:-100.119.5.0}"\n'
        'export NODE_DICE_LAB_HOST="dice-lab"\n'
        'export NODE_DICE_LAB_USER="ubuntu"\n'
        'export NODE_DICE_LAB_PORT="${NODE_DICE_LAB_PORT:-22}"\n'
        'export NODE_DICE_LAB_ST_KEY="super-secret-key"\n',
        encoding="utf-8",
    )
    (ssot / "bootstrap" / "nodes" / "wsl2.node.env").write_text(
        '# --- Node Profile: WSL2 ---\n'
        'export NODE_WSL2_IP="100.93.45.16"\n'
        'export NODE_WSL2_HOST="wsl2"\n'
        'export NODE_WSL2_USER="joez"\n'
        'export NODE_WSL2_PORT="${SSH_WSL2_PORT:-2223}"\n',
        encoding="utf-8",
    )
    (ssot / "bootstrap" / "nodes" / "window.node.env").write_text(
        '# --- Node Profile: Windows ---\n'
        'export NODE_WIN_IP="100.69.181.45"\n'
        'export NODE_WIN_HOST="window"\n'
        'export NODE_WIN_USER="User"\n'
        'export NODE_WIN_PORT="22"\n',
        encoding="utf-8",
    )
    (ssot / "bootstrap" / "nodes" / "pending" / "ignored.node.env").write_text(
        'export NODE_IGNORED_HOST="ignored"\nexport NODE_IGNORED_USER="nobody"\n',
        encoding="utf-8",
    )
    return ssot


def test_ssot_node_registry_parses_nodes_and_ignores_secrets(tmp_path: Path):
    ssot = _make_fake_ssot(tmp_path)
    nodes = SSOTNodeRegistry(ssot_dir=ssot).load_nodes()

    assert set(nodes.keys()) == {"dice-lab", "window", "wsl2"}
    assert nodes["dice-lab"].user == "ubuntu"
    assert nodes["dice-lab"].port == 22
    assert nodes["dice-lab"].ip == "100.119.5.0"
    assert nodes["wsl2"].port == 2223
    assert nodes["window"].user == "User"


def test_remote_nodes_tool_lists_nodes_without_secrets(tmp_path: Path):
    ssot = _make_fake_ssot(tmp_path)
    tool = RemoteNodesTool(ssot_dir=ssot)
    assert tool.risk_level == RiskLevel.READ_ONLY

    out = asyncio.run(tool.run())
    assert "dice-lab: ubuntu@dice-lab:22" in out
    assert "wsl2: joez@wsl2:2223" in out
    assert "super-secret-key" not in out


def test_remote_tools_enforce_allowlist_and_sensitive_path_guard(tmp_path: Path):
    ssot = _make_fake_ssot(tmp_path)
    ls_tool = RemoteListDirTool(ssot_dir=ssot)
    read_tool = RemoteReadFileTool(ssot_dir=ssot)
    exec_tool = RemoteExecTool(ssot_dir=ssot)

    assert ls_tool.risk_level == RiskLevel.READ_ONLY
    assert read_tool.risk_level == RiskLevel.READ_ONLY
    assert exec_tool.risk_level == RiskLevel.DANGEROUS

    assert "unknown SSOT node" in asyncio.run(ls_tool.run(node="evil-host"))
    assert "access denied" in asyncio.run(read_tool.run(node="dice-lab", path="~/.env"))
    assert "sensitive" in asyncio.run(
        exec_tool.run(node="dice-lab", command="cat .env.secret")
    )


def test_remote_exec_invokes_ssh_with_batch_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    ssot = _make_fake_ssot(tmp_path)
    captured: list[tuple[str, ...]] = []

    class _FakeProc:
        returncode = 0

        async def communicate(self):
            return b"ok\n", b""

    async def _fake_exec(*args, **kwargs):
        captured.append(args)
        return _FakeProc()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", _fake_exec)
    exec_tool = RemoteExecTool(ssot_dir=ssot)
    out = asyncio.run(exec_tool.run(node="wsl2", command="pwd", cwd="~/proj"))

    assert "exit_code: 0" in out
    assert "ok" in out
    assert captured
    cmd = captured[0]
    assert cmd[0] == "ssh"
    assert "BatchMode=yes" in cmd
    assert "2223" in cmd
    assert "joez@wsl2" in cmd
    assert "cd $HOME/proj && pwd" in cmd[-1]


def test_create_default_registry_registers_remote_tools_when_ssot_present(tmp_path: Path):
    ssot = _make_fake_ssot(tmp_path)
    reg_with = create_default_registry(workspace_root=tmp_path, ssot_dir=ssot)
    for name in ("remote_nodes", "remote_ls", "remote_read", "remote_exec"):
        assert name in reg_with.list_tools()

    reg_without = create_default_registry(
        workspace_root=tmp_path, ssot_dir=tmp_path / "missing-ssot"
    )
    assert "remote_nodes" not in reg_without.list_tools()
