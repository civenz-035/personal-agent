"""Delivery flags on every ChannelGateway reply path.

Regression test for the WhatsApp double-reply bug: reply paths that returned
without ``delivered`` made the Node gateway (``agent-bridge.ts``) believe the
Python side never sent anything, so it sent the same answer a second time.
"""
import asyncio
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

from app.channels import ChannelAdapter, ChannelGateway, InboundMessage, OutboundMessage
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
    monkeypatch.setenv("BAILEYS_GATEWAY_URL", "http://localhost:3001")
    get_settings.cache_clear()
    return policy_path


class _CaptureAdapter(ChannelAdapter):
    """Adapter that records every outbound message."""

    channel_name = "baileys"

    def __init__(self, fail: bool = False) -> None:
        self.sent: List[OutboundMessage] = []
        self.fail = fail

    def parse_webhook(self, payload: Dict[str, Any]) -> List[InboundMessage]:
        return []

    async def send_message(self, message: OutboundMessage) -> Dict[str, Any]:
        self.sent.append(message)
        return {"error": "gateway unreachable"} if self.fail else {"ok": True}


class _EchoProvider(BaseProvider):
    async def __aenter__(self) -> "_EchoProvider":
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
        return ProviderResponse(
            message=ProviderMessage(role="assistant", content="Pong"),
            model=model or "test-model",
            finish_reason="stop",
        )


def test_command_reply_reports_delivery_exactly_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    _setup_env(tmp_path, monkeypatch)
    adapter = _CaptureAdapter()
    gateway = ChannelGateway(adapter=adapter)

    result = asyncio.run(
        gateway.handle_message(
            InboundMessage(
                channel="baileys",
                sender_id="66812345678",
                chat_id="66812345678",
                text="/help",
            )
        )
    )

    assert result["stop_reason"] == "command"
    assert result["delivered"] is True
    assert len(adapter.sent) == 1
    assert adapter.sent[0].text == result["reply"]
    get_settings.cache_clear()


def test_agent_reply_reports_delivery_exactly_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    _setup_env(tmp_path, monkeypatch)
    monkeypatch.setattr(
        "app.channels.base.BedrockMantleProvider",
        lambda *a, **kw: _EchoProvider(),
    )
    adapter = _CaptureAdapter()
    gateway = ChannelGateway(adapter=adapter)

    result = asyncio.run(
        gateway.handle_message(
            InboundMessage(
                channel="baileys",
                sender_id="66812345678",
                chat_id="66812345678",
                text="ping dup check",
            )
        )
    )

    assert result["reply"] == "Pong"
    assert result["delivered"] is True
    assert len(adapter.sent) == 1
    get_settings.cache_clear()


def test_failed_channel_delivery_reports_delivered_false(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    _setup_env(tmp_path, monkeypatch)
    adapter = _CaptureAdapter(fail=True)
    gateway = ChannelGateway(adapter=adapter)

    result = asyncio.run(
        gateway.handle_message(
            InboundMessage(
                channel="baileys",
                sender_id="66812345678",
                chat_id="66812345678",
                text="/help",
            )
        )
    )

    # Python attempted the send but the gateway rejected it -> Node may retry.
    assert result["delivered"] is False
    assert len(adapter.sent) == 1
    get_settings.cache_clear()


def test_policy_denied_without_reply_text_sends_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    policy_path = _setup_env(tmp_path, monkeypatch)
    policy_path.write_text(
        """
defaults:
  dm_policy: owner_only
  group_policy: disabled
  owner_ids: ["owner_1"]
  unknown_sender_reply: null
channels:
  baileys:
    dm_policy: owner_only
    owner_ids: ["owner_1"]
""",
        encoding="utf-8",
    )

    adapter = _CaptureAdapter()
    gateway = ChannelGateway(adapter=adapter)

    result = asyncio.run(
        gateway.handle_message(
            InboundMessage(
                channel="baileys",
                sender_id="stranger",
                chat_id="stranger",
                text="hello",
            )
        )
    )

    assert result["stop_reason"] == "policy_denied"
    assert result["reply"] == ""
    assert result["delivered"] is False
    assert adapter.sent == []
    get_settings.cache_clear()
