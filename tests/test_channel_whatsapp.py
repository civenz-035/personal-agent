"""Tests for Channel Gateway (Adapter Pattern + WhatsApp Cloud API)."""
import asyncio
import hashlib
import hmac
import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi.testclient import TestClient
import httpx
import pytest

from app.channels import OutboundMessage, WhatsAppAdapter
from app.config import get_settings
from app.main import app
from app.memory import SQLiteSessionStore
from app.providers.base import BaseProvider, ProviderMessage, ProviderResponse


def _sample_webhook_payload(sender: str = "66812345678", text: str = "Hello agent!") -> Dict[str, Any]:
    return {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "waba_1",
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {"phone_number_id": "1234567890"},
                            "contacts": [{"wa_id": sender, "profile": {"name": "Somchai"}}],
                            "messages": [
                                {
                                    "from": sender,
                                    "id": "wamid.abc123",
                                    "timestamp": "1700000000",
                                    "type": "text",
                                    "text": {"body": text},
                                }
                            ],
                        },
                    }
                ],
            }
        ],
    }


def test_whatsapp_webhook_verification_and_hmac(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("WHATSAPP_VERIFY_TOKEN", "my-verify-secret")
    monkeypatch.setenv("WHATSAPP_APP_SECRET", "app-hmac-secret")
    get_settings.cache_clear()
    client = TestClient(app)

    ok_resp = client.get(
        "/api/channels/whatsapp/webhook",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "my-verify-secret",
            "hub.challenge": "998877",
        },
    )
    assert ok_resp.status_code == 200
    assert ok_resp.text == "998877"

    bad_resp = client.get(
        "/api/channels/whatsapp/webhook",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "wrong-token",
            "hub.challenge": "998877",
        },
    )
    assert bad_resp.status_code == 403

    # Tampered signature rejected
    bad_sig = client.post(
        "/api/channels/whatsapp/webhook",
        content=b"{}",
        headers={"X-Hub-Signature-256": "sha256=deadbeef"},
    )
    assert bad_sig.status_code == 403
    get_settings.cache_clear()


def test_whatsapp_parse_allowlist_and_send_message():
    sent_requests: List[Dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent_requests.append(
            {
                "url": str(request.url),
                "auth": request.headers.get("Authorization"),
                "body": json.loads(request.content.decode("utf-8")),
            }
        )
        return httpx.Response(200, json={"messages": [{"id": "wamid.reply1"}]})

    adapter = WhatsAppAdapter(
        access_token="wa-token-123",
        phone_number_id="999000",
        allowed_senders={"66812345678"},
        http_transport=httpx.MockTransport(handler),
    )

    # Allowed sender parsed
    msgs = adapter.parse_webhook(_sample_webhook_payload("66812345678", "Hi there"))
    assert len(msgs) == 1
    assert msgs[0].session_id == "whatsapp:66812345678"
    assert msgs[0].sender_name == "Somchai"

    # Unlisted sender ignored
    blocked = adapter.parse_webhook(_sample_webhook_payload("66899999999", "Spam"))
    assert blocked == []

    # Status-only webhook ignored
    status_only = {"entry": [{"changes": [{"value": {"statuses": [{"id": "1"}]}}]}]}
    assert adapter.parse_webhook(status_only) == []

    # Send outbound reply
    result = asyncio.run(
        adapter.send_message(
            OutboundMessage(chat_id="66812345678", text="Reply!", reply_to_message_id="wamid.abc123")
        )
    )
    assert result["sent"] == 1
    assert sent_requests[0]["url"].endswith("/999000/messages")
    assert sent_requests[0]["auth"] == "Bearer wa-token-123"
    assert sent_requests[0]["body"]["text"]["body"] == "Reply!"
    assert sent_requests[0]["body"]["context"]["message_id"] == "wamid.abc123"


def test_whatsapp_webhook_end_to_end_agent_and_clear(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("SESSIONS_DB_PATH", str(tmp_path / "sessions.db"))
    monkeypatch.setenv("MEMORY_DB_PATH", str(tmp_path / "memory.db"))
    monkeypatch.setenv("TRACES_DB_PATH", str(tmp_path / "traces.db"))
    monkeypatch.setenv("APPROVALS_DB_PATH", str(tmp_path / "approvals.db"))
    monkeypatch.setenv("WHATSAPP_APP_SECRET", "secret-key")
    monkeypatch.setenv("WHATSAPP_ACCESS_TOKEN", "wa-access")
    monkeypatch.setenv("WHATSAPP_PHONE_NUMBER_ID", "111222")
    get_settings.cache_clear()

    sent_replies: List[OutboundMessage] = []

    class FakeProvider(BaseProvider):
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return None

        async def complete(
            self,
            messages: List[Dict[str, Any]],
            tools: Optional[List[Dict[str, Any]]] = None,
            model: Optional[str] = None,
            temperature: float = 0.7,
            max_tokens: int = 4096,
        ) -> ProviderResponse:
            return ProviderResponse(
                message=ProviderMessage(role="assistant", content="Sawasdee from Agent!"),
                model="fixture",
            )

    async def fake_send(self, message: OutboundMessage) -> Dict[str, Any]:
        sent_replies.append(message)
        return {"sent": 1}

    monkeypatch.setattr("app.channels.base.BedrockMantleProvider", FakeProvider)
    monkeypatch.setattr(WhatsAppAdapter, "send_message", fake_send)

    client = TestClient(app)

    status_resp = client.get("/api/channels/status")
    assert status_resp.status_code == 200
    assert status_resp.json()["channels"]["whatsapp"]["configured"] is True

    # 1. Send normal message with valid HMAC signature
    raw = json.dumps(_sample_webhook_payload("66811112222", "Hello WhatsApp")).encode("utf-8")
    sig = "sha256=" + hmac.new(b"secret-key", raw, hashlib.sha256).hexdigest()
    post_resp = client.post(
        "/api/channels/whatsapp/webhook",
        content=raw,
        headers={"X-Hub-Signature-256": sig, "Content-Type": "application/json"},
    )
    assert post_resp.status_code == 200
    assert post_resp.json()["processed"] == 1
    assert sent_replies[0].text == "Sawasdee from Agent!"
    assert len(SQLiteSessionStore().get_history("whatsapp:66811112222")) == 2

    # 2. Send /clear command -> clears session
    raw_clear = json.dumps(_sample_webhook_payload("66811112222", "/clear")).encode("utf-8")
    sig_clear = "sha256=" + hmac.new(b"secret-key", raw_clear, hashlib.sha256).hexdigest()
    clear_resp = client.post(
        "/api/channels/whatsapp/webhook",
        content=raw_clear,
        headers={"X-Hub-Signature-256": sig_clear, "Content-Type": "application/json"},
    )
    assert clear_resp.status_code == 200
    assert "Session cleared" in sent_replies[1].text
    assert SQLiteSessionStore().get_history("whatsapp:66811112222") == []
    get_settings.cache_clear()
