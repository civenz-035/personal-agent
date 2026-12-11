"""Baileys WhatsApp Channel Adapter.

This adapter connects the Baileys WhatsApp Gateway (Node.js)
to the Personal-Agent's ChannelGateway system.

The Node.js gateway sends messages to this adapter via REST API.
"""

import logging
from typing import Any, Dict, List, Optional

import httpx

from app.channels.base import ChannelAdapter, InboundMessage, OutboundMessage
from app.config import get_settings

logger = logging.getLogger(__name__)


class BaileysAdapter(ChannelAdapter):
    """Adapter for Baileys WhatsApp Gateway.

    This adapter:
    - Receives webhook-like messages from the Node.js Baileys gateway
    - Sends replies back to the Node.js gateway via REST API
    """

    channel_name = "baileys"

    def __init__(
        self,
        gateway_url: Optional[str] = None,
        gateway_token: Optional[str] = None,
        allowed_senders: Optional[List[str]] = None,
    ) -> None:
        cfg = get_settings()
        self.gateway_url = gateway_url or cfg.baileys_gateway_url or "http://localhost:3001"
        self.gateway_token = gateway_token or cfg.baileys_gateway_token
        self.allowed_senders = set(allowed_senders or [])

    def parse_webhook(self, payload: Dict[str, Any]) -> List[InboundMessage]:
        """Parse incoming message from Baileys Gateway.

        Expected payload format from Node.js gateway:
        {
            "id": "message_id",
            "from": "66812345678",
            "to": "66823456789",
            "text": "Hello!",
            "timestamp": 1234567890,
            "type": "text",
            "quotedMessageId": null,
            "senderName": "John"
        }
        """
        messages: List[InboundMessage] = []

        # Handle single message
        if "id" in payload:
            msg = self._parse_single_message(payload)
            if msg:
                messages.append(msg)

        # Handle batch messages
        elif "messages" in payload:
            for msg_data in payload.get("messages", []):
                msg = self._parse_single_message(msg_data)
                if msg:
                    messages.append(msg)

        return messages

    def _parse_single_message(self, data: Dict[str, Any]) -> Optional[InboundMessage]:
        """Parse a single message from Baileys format."""
        sender_id = str(data.get("from", "")).strip()
        text = str(data.get("text", "")).strip()

        if not sender_id or not text:
            return None

        # Check allowed senders
        if self.allowed_senders and sender_id not in self.allowed_senders:
            logger.info(f"Ignoring message from unauthorized sender: {sender_id}")
            return None

        return InboundMessage(
            channel=self.channel_name,
            sender_id=sender_id,
            chat_id=sender_id,  # WhatsApp = DM, so chat_id = sender_id
            text=text,
            message_id=str(data.get("id", "")),
            sender_name=data.get("senderName"),
            metadata={
                "timestamp": data.get("timestamp"),
                "type": data.get("type", "text"),
                "quoted_message_id": data.get("quotedMessageId"),
                "to": data.get("to"),
            },
        )

    async def send_message(self, message: OutboundMessage) -> Dict[str, Any]:
        """Send message back to Baileys Gateway.

        Calls the Node.js gateway's REST API to send the WhatsApp message.
        """
        url = f"{self.gateway_url}/send"
        headers = {"Content-Type": "application/json"}

        if self.gateway_token:
            headers["Authorization"] = f"Bearer {self.gateway_token}"

        payload = {
            "to": message.chat_id,
            "text": message.text,
            "quotedMessageId": message.reply_to_message_id,
        }

        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                response = await client.post(url, json=payload, headers=headers)
                response.raise_for_status()
                result = response.json()
                logger.info(f"Sent WhatsApp message to {message.chat_id}")
                return result

        except httpx.HTTPStatusError as e:
            detail = str(e)
            try:
                err_body = e.response.json()
                if isinstance(err_body, dict) and err_body.get("error"):
                    detail = str(err_body["error"])
            except Exception:
                pass
            logger.error(f"HTTP error sending to Baileys gateway: {detail}")
            return {"error": detail, "success": False}
        except Exception as e:
            logger.error(f"Error sending to Baileys gateway: {e}")
            return {"error": str(e), "success": False}

    def is_configured(self) -> bool:
        """Check if Baileys gateway is configured."""
        return bool(self.gateway_url)

    def status(self) -> Dict[str, Any]:
        """Return non-sensitive Baileys adapter configuration status."""
        return {
            "configured": self.is_configured(),
            "gateway_url": self.gateway_url,
        }
