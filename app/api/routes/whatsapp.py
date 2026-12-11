"""WhatsApp webhook routes.

Handles:
- GET /whatsapp/webhook - Webhook verification
- POST /whatsapp/webhook - Incoming messages
- API endpoints for sending messages
"""

import logging
from typing import Optional
from fastapi import APIRouter, Request, HTTPException, Depends
from fastapi.responses import PlainTextResponse, JSONResponse

from ...providers.whatsapp_provider import get_whatsapp_provider, WhatsAppProvider

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/whatsapp", tags=["whatsapp"])


def get_provider() -> WhatsAppProvider:
    """Dependency to get WhatsApp provider."""
    return get_whatsapp_provider()


# ============ Webhook Endpoints ============

@router.get("/webhook")
async def verify_webhook(
    request: Request,
    provider: WhatsAppProvider = Depends(get_provider)
):
    """Handle webhook verification from AWS/Meta."""
    params = dict(request.query_params)
    
    mode = params.get("hub.mode", "")
    token = params.get("hub.verify_token", "")
    challenge = params.get("hub.challenge", "")
    
    result = provider.verify_webhook(mode, token, challenge)
    
    if result is not None:
        return PlainTextResponse(content=result)
    else:
        raise HTTPException(status_code=403, detail="Verification failed")


@router.post("/webhook")
async def receive_webhook(
    request: Request,
    provider: WhatsAppProvider = Depends(get_provider)
):
    """Handle incoming webhook events from WhatsApp."""
    try:
        payload = await request.json()
        logger.debug(f"Webhook received: {payload}")
        
        # Parse messages from webhook
        messages = provider.process_webhook_payload(payload)
        
        if not messages:
            return JSONResponse(content={"status": "ok", "messages_processed": 0})
        
        # Process messages
        # TODO: Integrate with AgentLoop when external message handler is available
        # For now, messages are logged and stored for manual processing
        logger.info(f"Received {len(messages)} WhatsApp messages")
        for msg in messages:
            logger.info(f"WhatsApp from {msg['sender_id']}: {msg['content'][:100]}")
        
        return JSONResponse(content={
            "status": "ok",
            "messages_received": len(messages),
            "messages_processed": len(messages),
            "note": "Messages logged. Agent integration pending."
        })
        
    except Exception as e:
        logger.error(f"Webhook processing error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ============ API Endpoints ============

@router.post("/send")
async def send_message(
    request: Request,
    provider: WhatsAppProvider = Depends(get_provider)
):
    """Send a WhatsApp message."""
    try:
        data = await request.json()
        
        to_phone = data.get("to")
        text = data.get("text")
        reply_to = data.get("reply_to")
        
        if not to_phone or not text:
            raise HTTPException(status_code=400, detail="Missing 'to' or 'text'")
        
        result = await provider.send_message(to_phone, text, reply_to)
        return JSONResponse(content=result)
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error sending message: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/send-template")
async def send_template(
    request: Request,
    provider: WhatsAppProvider = Depends(get_provider)
):
    """Send a WhatsApp template message."""
    try:
        data = await request.json()
        
        to_phone = data.get("to")
        template_name = data.get("template_name")
        language = data.get("language", "th")
        components = data.get("components")
        
        if not to_phone or not template_name:
            raise HTTPException(status_code=400, detail="Missing 'to' or 'template_name'")
        
        result = await provider.send_template(
            to_phone, template_name, language, components
        )
        return JSONResponse(content=result)
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error sending template: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/status/{message_id}")
async def get_status(
    message_id: str,
    provider: WhatsAppProvider = Depends(get_provider)
):
    """Get status of a sent message."""
    result = await provider.get_message_status(message_id)
    return JSONResponse(content=result)


@router.get("/health")
async def health_check(provider: WhatsAppProvider = Depends(get_provider)):
    """Check WhatsApp provider health."""
    is_ready = provider.channel_id and provider.api_key
    return JSONResponse(content={
        "status": "ready" if is_ready else "not_configured",
        "channel_id": bool(provider.channel_id),
        "api_configured": bool(provider.api_key)
    })
