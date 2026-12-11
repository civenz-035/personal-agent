"""WhatsApp tools for agent to send messages.

Available tools:
- send_whatsapp_message: Send text message to a phone number
- get_whatsapp_status: Check if WhatsApp is configured
"""

import logging
from typing import Any, Dict

from ...providers.whatsapp_provider import get_whatsapp_provider

logger = logging.getLogger(__name__)


def get_tool_schemas():
    """Return tool schemas for registration."""
    return [
        {
            "name": "send_whatsapp_message",
            "description": "Send a WhatsApp message to a phone number",
            "parameters": {
                "type": "object",
                "properties": {
                    "phone_number": {
                        "type": "string",
                        "description": "Recipient phone number with country code (e.g., +66812345678)"
                    },
                    "message": {
                        "type": "string",
                        "description": "Message text to send"
                    },
                    "reply_to_message_id": {
                        "type": "string",
                        "description": "Optional: Message ID to reply to"
                    }
                },
                "required": ["phone_number", "message"]
            }
        },
        {
            "name": "get_whatsapp_status",
            "description": "Check WhatsApp connection status and configuration",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": []
            }
        },
        {
            "name": "send_whatsapp_template",
            "description": "Send a pre-approved WhatsApp template message (required for first contact or outside 24h window)",
            "parameters": {
                "type": "object",
                "properties": {
                    "phone_number": {
                        "type": "string",
                        "description": "Recipient phone number with country code"
                    },
                    "template_name": {
                        "type": "string",
                        "description": "Name of the pre-approved template"
                    },
                    "language_code": {
                        "type": "string",
                        "description": "Language code (default: th)",
                        "default": "th"
                    }
                },
                "required": ["phone_number", "template_name"]
            }
        }
    ]


async def send_whatsapp_message(
    phone_number: str,
    message: str,
    reply_to_message_id: str = None
) -> Dict[str, Any]:
    """Send WhatsApp message to a phone number.
    
    Args:
        phone_number: Phone number with country code (e.g., +66812345678)
        message: Text message to send
        reply_to_message_id: Optional message ID to reply to
    """
    provider = get_whatsapp_provider()
    
    if not provider.channel_id:
        return {
            "success": False,
            "error": "WhatsApp not configured. Missing channel_id."
        }
    
    result = await provider.send_message(
        to_phone=phone_number,
        text=message,
        reply_to=reply_to_message_id
    )
    
    if result["success"]:
        return {
            "success": True,
            "message": f"Message sent to {phone_number}",
            "message_id": result.get("message_id"),
            "status": result.get("status", "sent")
        }
    else:
        return {
            "success": False,
            "error": result.get("error", "Unknown error"),
            "phone": phone_number
        }


async def get_whatsapp_status() -> Dict[str, Any]:
    """Check WhatsApp configuration status."""
    provider = get_whatsapp_provider()
    
    return {
        "configured": bool(provider.channel_id and provider.api_key),
        "channel_id": bool(provider.channel_id),
        "api_key": bool(provider.api_key),
        "region": provider.aws_region,
        "endpoint": provider.api_endpoint
    }


async def send_whatsapp_template(
    phone_number: str,
    template_name: str,
    language_code: str = "th"
) -> Dict[str, Any]:
    """Send WhatsApp template message.
    
    Templates are required when:
    - Sending first message to a customer
    - More than 24 hours since last customer message
    - Sending promotional/marketing messages
    
    Args:
        phone_number: Phone number with country code
        template_name: Pre-approved template name
        language_code: Language code (default: th)
    """
    provider = get_whatsapp_provider()
    
    if not provider.channel_id:
        return {
            "success": False,
            "error": "WhatsApp not configured. Missing channel_id."
        }
    
    result = await provider.send_template(
        to_phone=phone_number,
        template_name=template_name,
        language_code=language_code
    )
    
    if result["success"]:
        return {
            "success": True,
            "message": f"Template '{template_name}' sent to {phone_number}",
            "message_id": result.get("message_id")
        }
    else:
        return {
            "success": False,
            "error": result.get("error", "Unknown error")
        }


# Tool dispatch mapping
TOOL_MAP = {
    "send_whatsapp_message": send_whatsapp_message,
    "get_whatsapp_status": get_whatsapp_status,
    "send_whatsapp_template": send_whatsapp_template
}
