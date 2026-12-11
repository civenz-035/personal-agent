"""Tests for pluggable ChannelRegistry and modular channel routes."""
from typing import Any, Dict, List

from fastapi.testclient import TestClient
import pytest

from app.channels import (
    ChannelAdapter,
    ChannelRegistry,
    InboundMessage,
    OutboundMessage,
    default_channel_registry,
)
from app.config import get_settings
from app.main import app


class _MockDiscordAdapter(ChannelAdapter):
    channel_name = "discord"

    def parse_webhook(self, payload: Dict[str, Any]) -> List[InboundMessage]:
        return []

    async def send_message(self, message: OutboundMessage) -> Dict[str, Any]:
        return {"ok": True}

    def is_configured(self) -> bool:
        return True


def test_channel_registry_register_and_status_all():
    reg = default_channel_registry()
    assert reg.list_names() == ["whatsapp", "baileys"]

    reg.register("discord", _MockDiscordAdapter)
    assert reg.list_names() == ["whatsapp", "baileys", "discord"]

    adapter = reg.get("discord")
    assert isinstance(adapter, _MockDiscordAdapter)
    assert reg.get("unknown") is None

    statuses = reg.status_all()
    assert "whatsapp" in statuses
    assert "baileys" in statuses
    assert statuses["discord"] == {"configured": True}


def test_channels_status_endpoint_uses_registry(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("PAR_API_TOKEN", raising=False)
    monkeypatch.delenv("PAR_READONLY_TOKEN", raising=False)
    get_settings.cache_clear()

    client = TestClient(app)
    resp = client.get("/api/channels/status")
    assert resp.status_code == 200
    data = resp.json()["channels"]
    assert "whatsapp" in data
    assert "baileys" in data
    get_settings.cache_clear()
