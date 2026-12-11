"""Tests for per-channel DM, group, and guest read-only policies."""
import asyncio
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

from app.channels import (
    ChannelAdapter,
    ChannelGateway,
    ChannelPolicyStore,
    InboundMessage,
    OutboundMessage,
)
from app.config import get_settings
from app.providers.base import BaseProvider, ProviderMessage, ProviderResponse


def _setup_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    policy_path = tmp_path / "channel_policies.yaml"
    monkeypatch.setenv("CHANNEL_POLICIES_PATH", str(policy_path))
    monkeypatch.setenv("COMMANDS_DIR", str(tmp_path / "commands"))
    monkeypatch.setenv("PROMPTS_DIR", str(tmp_path / "prompts"))
    monkeypatch.setenv("SESSIONS_DB_PATH", str(tmp_path / "sessions.db"))
    monkeypatch.setenv("MEMORY_DB_PATH", str(tmp_path / "memory.db"))
    monkeypatch.setenv("APPROVALS_DB_PATH", str(tmp_path / "approvals.db"))
    monkeypatch.setenv("TRACES_DB_PATH", str(tmp_path / "traces.db"))
    get_settings.cache_clear()
    return policy_path


def test_policy_defaults_and_dm_rules(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    policy_path = _setup_env(tmp_path, monkeypatch)
    store = ChannelPolicyStore()
    assert store.ensure_defaults() is True
    assert policy_path.exists()

    policy_path.write_text(
        """
defaults:
  dm_policy: allowlist
  group_policy: disabled
  guest_read_only: true
  unknown_sender_reply: "Sorry, private bot."
  owner_ids: ["66811111111"]
  allowed_senders: ["66822222222"]
channels:
  discord:
    dm_policy: open
    group_policy: mention_only
    mention_prefixes: ["@cupid"]
  telegram:
    dm_policy: owner_only
    group_policy: allowlist
    allowed_groups: ["grp_1"]
""",
        encoding="utf-8",
    )

    # Owner allowed with full access
    d_owner = store.evaluate("whatsapp", "66811111111@s.whatsapp.net", "hi")
    assert d_owner.allowed is True
    assert d_owner.is_owner is True
    assert d_owner.read_only_only is False

    # Allowlisted guest allowed in read-only mode
    d_guest = store.evaluate("whatsapp", "66822222222", "hi")
    assert d_guest.allowed is True
    assert d_guest.is_owner is False
    assert d_guest.read_only_only is True

    # Stranger blocked with unknown_sender_reply
    d_stranger = store.evaluate("whatsapp", "66899999999", "hi")
    assert d_stranger.allowed is False
    assert d_stranger.reply_text == "Sorry, private bot."

    # Telegram owner_only blocks allowlisted non-owner
    d_tg = store.evaluate("telegram", "66822222222", "hi")
    assert d_tg.allowed is False
    assert d_tg.reason == "dm_owner_only"

    # Discord mention_only group rule
    g_no = store.evaluate("discord", "66822222222", "hello", is_group=True)
    assert g_no.allowed is False
    g_yes = store.evaluate("discord", "66822222222", "@cupid status", is_group=True)
    assert g_yes.allowed is True
    assert g_yes.read_only_only is True

    # Telegram group allowlist
    tg_no = store.evaluate(
        "telegram", "66811111111", "hi", is_group=True, group_id="grp_other"
    )
    assert tg_no.allowed is False
    tg_yes = store.evaluate(
        "telegram", "66811111111", "hi", is_group=True, group_id="grp_1"
    )
    assert tg_yes.allowed is True
    get_settings.cache_clear()


class _CaptureAdapter(ChannelAdapter):
    channel_name = "discord"

    def __init__(self) -> None:
        self.sent: List[OutboundMessage] = []

    def parse_webhook(self, payload: Dict[str, Any]) -> List[InboundMessage]:
        return []

    async def send_message(self, message: OutboundMessage) -> Dict[str, Any]:
        self.sent.append(message)
        return {"ok": True}


def test_channel_gateway_enforces_guest_readonly_and_denies_approve(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    policy_path = _setup_env(tmp_path, monkeypatch)
    policy_path.write_text(
        """
defaults:
  dm_policy: open
  group_policy: disabled
  guest_read_only: true
  owner_ids: ["owner_1"]
""",
        encoding="utf-8",
    )

    seen_tool_names: List[str] = []

    class _ToolInspectProvider(BaseProvider):
        async def __aenter__(self) -> "_ToolInspectProvider":
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        async def complete(
            self,
            messages: List[ProviderMessage],
            model: Optional[str] = None,
            temperature: float = 0.7,
            max_tokens: int = 4096,
            tools: Optional[List[Dict[str, Any]]] = None,
        ) -> ProviderResponse:
            seen_tool_names.extend(
                t["function"]["name"] for t in (tools or []) if "function" in t
            )
            return ProviderResponse(
                message=ProviderMessage(role="assistant", content="Guest reply"),
                model=model or "test-model",
                finish_reason="stop",
            )

    monkeypatch.setattr(
        "app.channels.base.BedrockMantleProvider",
        lambda *a, **kw: _ToolInspectProvider(),
    )

    adapter = _CaptureAdapter()
    gateway = ChannelGateway(adapter=adapter)

    # Guest cannot /approve
    denied = asyncio.run(
        gateway.handle_message(
            InboundMessage(
                channel="discord",
                sender_id="guest_1",
                chat_id="guest_1",
                text="/approve",
            )
        )
    )
    assert denied["stop_reason"] == "policy_denied"

    # Guest normal message only receives READ_ONLY tools
    ok = asyncio.run(
        gateway.handle_message(
            InboundMessage(
                channel="discord",
                sender_id="guest_1",
                chat_id="guest_1",
                text="what time is it?",
            )
        )
    )
    assert ok["reply"] == "Guest reply"
    assert "get_current_time" in seen_tool_names
    assert "run_command" not in seen_tool_names
    assert "write_file" not in seen_tool_names
    get_settings.cache_clear()


def test_policy_slash_command_updates_yaml_and_blocks_guests(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from app.commands import CommandRegistry

    _setup_env(tmp_path, monkeypatch)
    reg = CommandRegistry()

    show = asyncio.run(
        reg.dispatch("/policy show baileys", session_id="baileys:owner", channel_name="baileys")
    )
    assert show is not None and show.handled is True
    assert "dm_policy: `open`" in (show.reply_text or "")

    asyncio.run(
        reg.dispatch("/policy add-owner owner_1 baileys", session_id="baileys:owner", channel_name="baileys")
    )
    asyncio.run(
        reg.dispatch("/policy dm allowlist baileys", session_id="baileys:owner", channel_name="baileys")
    )
    asyncio.run(
        reg.dispatch("/policy allow guest_1 baileys", session_id="baileys:owner", channel_name="baileys")
    )
    asyncio.run(
        reg.dispatch("/policy group mention_only discord", session_id="baileys:owner", channel_name="baileys")
    )

    store = ChannelPolicyStore()
    assert store.rule_for("baileys").dm_policy == "allowlist"
    assert "owner_1" in store.rule_for("baileys").owner_ids
    assert "guest_1" in store.rule_for("baileys").allowed_senders
    assert store.rule_for("discord").group_policy == "mention_only"

    # Guest cannot execute /policy through ChannelGateway
    adapter = _CaptureAdapter()
    gateway = ChannelGateway(adapter=adapter)
    denied = asyncio.run(
        gateway.handle_message(
            InboundMessage(
                channel="baileys",
                sender_id="guest_1",
                chat_id="guest_1",
                text="/policy dm open baileys",
            )
        )
    )
    assert denied["stop_reason"] == "policy_denied"
    assert store.rule_for("baileys").dm_policy == "allowlist"
    get_settings.cache_clear()
