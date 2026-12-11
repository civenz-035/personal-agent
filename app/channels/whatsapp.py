"""WhatsApp Cloud API ChannelAdapter (Meta Graph API)."""
import hashlib
import hmac
from typing import Any, Dict, List, Optional, Set

import httpx

from app.channels.base import ChannelAdapter, InboundMessage, OutboundMessage
from app.config import get_settings

_WHATSAPP_TEXT_LIMIT = 4096


def _chunk_text(text: str, limit: int = _WHATSAPP_TEXT_LIMIT) -> List[str]:
    if not text:
        return [""]
    if len(text) <= limit:
        return [text]
    return [text[i : i + limit] for i in range(0, len(text), limit)]


class WhatsAppAdapter(ChannelAdapter):
    """Adapter for Meta WhatsApp Business Cloud API webhooks and outbound replies."""

    channel_name = "whatsapp"

    def __init__(
        self,
        verify_token: Optional[str] = None,
        access_token: Optional[str] = None,
        phone_number_id: Optional[str] = None,
        app_secret: Optional[str] = None,
        api_version: Optional[str] = None,
        allowed_senders: Optional[Set[str]] = None,
        http_transport: Optional[httpx.AsyncBaseTransport] = None,
    ) -> None:
        cfg = get_settings()
        self.verify_token = (
            verify_token if verify_token is not None else cfg.whatsapp_verify_token
        )
        self.access_token = (
            access_token if access_token is not None else cfg.whatsapp_access_token
        )
        self.phone_number_id = (
            phone_number_id
            if phone_number_id is not None
            else cfg.whatsapp_phone_number_id
        )
        self.app_secret = (
            app_secret if app_secret is not None else cfg.whatsapp_app_secret
        )
        self.api_version = api_version or cfg.whatsapp_api_version
        if allowed_senders is not None:
            self.allowed_senders = set(allowed_senders)
        elif cfg.whatsapp_allowed_senders:
            self.allowed_senders = {
                s.strip() for s in cfg.whatsapp_allowed_senders.split(",") if s.strip()
            }
        else:
            self.allowed_senders = set()
        self._http_transport = http_transport

    def is_configured(self) -> bool:
        return bool(self.access_token and self.phone_number_id)

    def status(self) -> Dict[str, Any]:
        return {
            "configured": self.is_configured(),
            "verify_token_set": bool(self.verify_token),
            "signature_check_enabled": bool(self.app_secret),
            "api_version": self.api_version,
            "allowed_senders_count": len(self.allowed_senders),
        }

    def verify_webhook(
        self,
        mode: Optional[str],
        token: Optional[str],
        challenge: Optional[str],
    ) -> str:
        """Validate Meta GET webhook challenge."""
        if not self.verify_token:
            raise PermissionError("WHATSAPP_VERIFY_TOKEN is not configured.")
        if mode != "subscribe" or not token or not hmac.compare_digest(token, self.verify_token):
            raise PermissionError("Invalid WhatsApp webhook verification token.")
        return challenge or ""

    def verify_signature(self, raw_body: bytes, signature_header: Optional[str]) -> bool:
        """Verify Meta X-Hub-Signature-256 HMAC-SHA256 header when app_secret is set."""
        if not self.app_secret:
            return True
        if not signature_header or not signature_header.startswith("sha256="):
            return False
        provided = signature_header.split("=", 1)[1].strip()
        expected = hmac.new(
            self.app_secret.encode("utf-8"), raw_body, hashlib.sha256
        ).hexdigest()
        return hmac.compare_digest(provided, expected)

    @staticmethod
    def _extract_text(msg: Dict[str, Any]) -> str:
        msg_type = msg.get("type")
        if msg_type == "text":
            return str((msg.get("text") or {}).get("body") or "").strip()
        if msg_type == "button":
            return str((msg.get("button") or {}).get("text") or "").strip()
        if msg_type == "interactive":
            interactive = msg.get("interactive") or {}
            reply = interactive.get("button_reply") or interactive.get("list_reply") or {}
            return str(reply.get("title") or reply.get("id") or "").strip()
        return ""

    def parse_webhook(self, payload: Dict[str, Any]) -> List[InboundMessage]:
        """Extract normalized InboundMessages from a Meta WhatsApp webhook payload."""
        inbound: List[InboundMessage] = []
        for entry in payload.get("entry") or []:
            for change in entry.get("changes") or []:
                value = change.get("value") or {}
                contacts = {
                    c.get("wa_id"): (c.get("profile") or {}).get("name")
                    for c in (value.get("contacts") or [])
                    if c.get("wa_id")
                }
                metadata = value.get("metadata") or {}
                for msg in value.get("messages") or []:
                    sender_id = str(msg.get("from") or "").strip()
                    if not sender_id:
                        continue
                    if self.allowed_senders and sender_id not in self.allowed_senders:
                        continue
                    text = self._extract_text(msg)
                    if not text:
                        continue
                    inbound.append(
                        InboundMessage(
                            channel=self.channel_name,
                            sender_id=sender_id,
                            chat_id=sender_id,
                            text=text,
                            message_id=msg.get("id"),
                            sender_name=contacts.get(sender_id),
                            metadata={
                                "phone_number_id": metadata.get("phone_number_id"),
                                "timestamp": msg.get("timestamp"),
                                "type": msg.get("type"),
                            },
                        )
                    )
        return inbound

    async def send_message(self, message: OutboundMessage) -> Dict[str, Any]:
        """Send a text message via Meta WhatsApp Cloud API."""
        if not self.access_token or not self.phone_number_id:
            raise RuntimeError(
                "WHATSAPP_ACCESS_TOKEN and WHATSAPP_PHONE_NUMBER_ID must be configured."
            )

        url = (
            f"https://graph.facebook.com/{self.api_version}/"
            f"{self.phone_number_id}/messages"
        )
        headers = {
            "Authorization": f"Bearer {self.access_token}",
            "Content-Type": "application/json",
        }
        responses: List[Dict[str, Any]] = []
        async with httpx.AsyncClient(
            timeout=20.0, transport=self._http_transport
        ) as client:
            for chunk in _chunk_text(message.text):
                body: Dict[str, Any] = {
                    "messaging_product": "whatsapp",
                    "recipient_type": "individual",
                    "to": message.chat_id,
                    "type": "text",
                    "text": {"preview_url": False, "body": chunk},
                }
                if message.reply_to_message_id:
                    body["context"] = {"message_id": message.reply_to_message_id}
                resp = await client.post(url, headers=headers, json=body)
                resp.raise_for_status()
                responses.append(resp.json())

        return {"sent": len(responses), "responses": responses}
