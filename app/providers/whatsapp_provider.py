"""WhatsApp Business API provider via AWS End User Messaging Social.

Handles:
- Webhook verification for Meta
- Message receiving from WhatsApp
- Message sending to WhatsApp
- Integration with AgentLoop

Requires:
- AWS End User Messaging Social configured
- Verified phone number in AWS
- Webhook URL configured in AWS console
"""

import logging
from typing import Optional, Dict, Any, Callable
from datetime import datetime

import httpx

logger = logging.getLogger(__name__)
__all__ = ["WhatsAppProvider", "get_whatsapp_provider"]


class WhatsAppProvider:
    """WhatsApp messaging provider using AWS End User Messaging Social."""
    
    def __init__(self, config: Optional[Dict[str, Any]] = None):
        self.config = config or {}
        self.webhook_verify_token = self.config.get("webhook_verify_token", "")
        self.api_key = self.config.get("api_key", "")
        self.api_secret = self.config.get("api_secret", "")
        
        # AWS End User Messaging settings
        self.aws_region = self.config.get("aws_region", "ap-southeast-1")
        self.channel_id = self.config.get("channel_id", "")
        self.phone_number_id = self.config.get("phone_number_id", "")
        
        # AWS API endpoint (will be configured after setup)
        self.api_endpoint = self.config.get(
            "api_endpoint",
            f"https://social-messaging.{self.aws_region}.amazonaws.com"
        )
        
        self.message_handler: Optional[Callable] = None
        
    async def initialize(self) -> bool:
        """Initialize the provider."""
        if not all([self.channel_id, self.api_key]):
            logger.warning("WhatsApp not fully configured - missing channel_id or api_key")
            return False
        
        logger.info(f"WhatsApp provider initialized for channel: {self.channel_id}")
        return True
    
    def set_message_handler(self, handler: Callable[[Dict[str, Any]], Any]):
        """Set callback for incoming messages."""
        self.message_handler = handler
    
    # ============ Webhook Handling ============
    
    def verify_webhook(
        self,
        mode: str,
        token: str,
        challenge: str
    ) -> Optional[str]:
        """Verify webhook subscription from AWS/Meta.
        
        Returns challenge string if verified, None otherwise.
        """
        if mode == "subscribe" and token == self.webhook_verify_token:
            logger.info("Webhook verified successfully")
            return challenge
        logger.warning("Webhook verification failed")
        return None
    
    def process_webhook_payload(self, payload: Dict[str, Any]) -> list[Dict[str, Any]]:
        """Process incoming webhook payload from AWS.
        
        Returns list of parsed messages for the agent to handle.
        """
        messages = []
        
        try:
            # AWS End User Messaging Social format
            events = payload.get("events", [])
            
            for event in events:
                event_type = event.get("type", "")
                
                if event_type == "message.received":
                    msg_data = event.get("message", {})
                    sender = event.get("from", "")
                    
                    message = {
                        "channel": "whatsapp",
                        "sender_id": sender,
                        "sender_phone": sender,
                        "message_id": msg_data.get("id", ""),
                        "timestamp": event.get("timestamp", datetime.utcnow().isoformat()),
                        "type": msg_data.get("type", "text"),
                        "content": self._extract_content(msg_data),
                        "raw": event
                    }
                    messages.append(message)
                    
                elif event_type == "message.status":
                    # Delivery/read status update
                    logger.debug(f"Message status update: {event}")
                    
        except Exception as e:
            logger.error(f"Error processing webhook: {e}")
            
        return messages
    
    def _extract_content(self, msg_data: Dict[str, Any]) -> str:
        """Extract text content from message data."""
        msg_type = msg_data.get("type", "text")
        
        if msg_type == "text":
            return msg_data.get("text", {}).get("body", "")
        elif msg_type == "image":
            caption = msg_data.get("image", {}).get("caption", "")
            return f"[Image]{' '+caption if caption else ''}"
        elif msg_type == "document":
            filename = msg_data.get("document", {}).get("filename", "document")
            return f"[Document: {filename}]"
        elif msg_type == "audio":
            return "[Voice message]"
        elif msg_type == "video":
            return "[Video]"
        else:
            return f"[{msg_type}]"
    
    # ============ Message Sending ============
    
    async def send_message(
        self,
        to_phone: str,
        text: str,
        reply_to: Optional[str] = None
    ) -> Dict[str, Any]:
        """Send text message to WhatsApp number.
        
        Args:
            to_phone: Recipient phone number (with country code)
            text: Message text
            reply_to: Optional message ID to reply to
            
        Returns:
            dict with status and message_id
        """
        url = f"{self.api_endpoint}/v1/channels/{self.channel_id}/messages"
        
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json"
        }
        
        payload = {
            "to": to_phone,
            "type": "text",
            "text": {"body": text}
        }
        
        if reply_to:
            payload["reply_to"] = {"message_id": reply_to}
        
        try:
            async with httpx.AsyncClient() as client:
                response = await client.post(url, json=payload, headers=headers)
                response.raise_for_status()
                
                result = response.json()
                logger.info(f"Message sent to {to_phone}: {result.get('message_id', 'unknown')}")
                
                return {
                    "success": True,
                    "message_id": result.get("message_id"),
                    "status": result.get("status", "sent"),
                    "recipient": to_phone
                }
                
        except httpx.HTTPStatusError as e:
            logger.error(f"HTTP error sending message: {e.response.text}")
            return {
                "success": False,
                "error": f"HTTP {e.response.status_code}: {e.response.text}",
                "recipient": to_phone
            }
        except Exception as e:
            logger.error(f"Error sending message: {e}")
            return {
                "success": False,
                "error": str(e),
                "recipient": to_phone
            }
    
    async def send_template(
        self,
        to_phone: str,
        template_name: str,
        language_code: str = "th",
        components: Optional[list] = None
    ) -> Dict[str, Any]:
        """Send template message (required for first contact or 24h window)."""
        url = f"{self.api_endpoint}/v1/channels/{self.channel_id}/messages"
        
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json"
        }
        
        payload = {
            "to": to_phone,
            "type": "template",
            "template": {
                "name": template_name,
                "language": {"code": language_code}
            }
        }
        
        if components:
            payload["template"]["components"] = components
        
        try:
            async with httpx.AsyncClient() as client:
                response = await client.post(url, json=payload, headers=headers)
                response.raise_for_status()
                
                result = response.json()
                return {
                    "success": True,
                    "message_id": result.get("message_id"),
                    "status": result.get("status", "sent")
                }
                
        except Exception as e:
            logger.error(f"Error sending template: {e}")
            return {"success": False, "error": str(e)}
    
    async def get_message_status(self, message_id: str) -> Dict[str, Any]:
        """Check delivery status of a sent message."""
        url = f"{self.api_endpoint}/v1/channels/{self.channel_id}/messages/{message_id}"
        
        headers = {"Authorization": f"Bearer {self.api_key}"}
        
        try:
            async with httpx.AsyncClient() as client:
                response = await client.get(url, headers=headers)
                response.raise_for_status()
                return response.json()
        except Exception as e:
            logger.error(f"Error getting message status: {e}")
            return {"error": str(e)}


# Singleton instance
_whatsapp_provider: Optional[WhatsAppProvider] = None


def get_whatsapp_provider(config: Optional[Dict[str, Any]] = None) -> WhatsAppProvider:
    """Get or create WhatsApp provider singleton."""
    global _whatsapp_provider
    if _whatsapp_provider is None:
        _whatsapp_provider = WhatsAppProvider(config)
    return _whatsapp_provider
