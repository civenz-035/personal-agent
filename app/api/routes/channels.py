"""Channel Gateway HTTP routes (WhatsApp Cloud API webhook & outbound send)."""
import json
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from app.channels import ChannelGateway, OutboundMessage, WhatsAppAdapter
from app.channels.baileys import BaileysAdapter
from app.security import Role, require_auth

router = APIRouter()


class WhatsAppSendRequest(BaseModel):
    to: str = Field(..., min_length=1, description="Recipient WhatsApp ID / phone number.")
    text: str = Field(..., min_length=1, description="Message body to send.")
    reply_to_message_id: Optional[str] = None


@router.get("/channels/status", dependencies=[Depends(require_auth(Role.READER))])
async def channels_status() -> Dict[str, Any]:
    """Report configuration status for registered messaging channel adapters."""
    wa = WhatsAppAdapter()
    baileys = BaileysAdapter()
    return {
        "channels": {
            "whatsapp": {
                "configured": wa.is_configured(),
                "verify_token_set": bool(wa.verify_token),
                "signature_check_enabled": bool(wa.app_secret),
                "api_version": wa.api_version,
                "allowed_senders_count": len(wa.allowed_senders),
            },
            "baileys": {
                "configured": baileys.is_configured(),
                "gateway_url": baileys.gateway_url,
            },
        }
    }


@router.get("/channels/whatsapp/webhook")
async def verify_whatsapp_webhook(
    hub_mode: Optional[str] = Query(default=None, alias="hub.mode"),
    hub_verify_token: Optional[str] = Query(default=None, alias="hub.verify_token"),
    hub_challenge: Optional[str] = Query(default=None, alias="hub.challenge"),
) -> PlainTextResponse:
    """Meta WhatsApp Cloud API webhook verification challenge."""
    adapter = WhatsAppAdapter()
    try:
        challenge = adapter.verify_webhook(
            mode=hub_mode,
            token=hub_verify_token,
            challenge=hub_challenge,
        )
        return PlainTextResponse(content=challenge, status_code=200)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.post("/channels/whatsapp/webhook")
async def receive_whatsapp_webhook(
    request: Request,
    x_hub_signature_256: Optional[str] = Header(default=None, alias="X-Hub-Signature-256"),
) -> Dict[str, Any]:
    """Receive incoming WhatsApp messages, run AgentLoop, and send replies."""
    raw_body = await request.body()
    adapter = WhatsAppAdapter()
    if not adapter.verify_signature(raw_body, x_hub_signature_256):
        raise HTTPException(status_code=403, detail="Invalid X-Hub-Signature-256")

    try:
        payload = json.loads(raw_body.decode("utf-8") or "{}")
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid JSON payload: {exc}") from exc

    gateway = ChannelGateway(adapter=adapter)
    outcomes = await gateway.handle_webhook(payload)
    return {
        "status": "ok",
        "processed": len(outcomes),
        "replies": outcomes,
    }


@router.post("/channels/whatsapp/send", dependencies=[Depends(require_auth(Role.ADMIN))])
async def send_whatsapp_message(request: WhatsAppSendRequest) -> Dict[str, Any]:
    """Manually send an outbound WhatsApp message via Cloud API."""
    adapter = WhatsAppAdapter()
    if not adapter.is_configured():
        raise HTTPException(
            status_code=400,
            detail="WHATSAPP_ACCESS_TOKEN and WHATSAPP_PHONE_NUMBER_ID must be configured.",
        )
    result = await adapter.send_message(
        OutboundMessage(
            chat_id=request.to,
            text=request.text,
            reply_to_message_id=request.reply_to_message_id,
        )
    )
    return result


# ============ Baileys WhatsApp Gateway Routes ============

@router.post("/channels/baileys/webhook")
async def receive_baileys_webhook(request: Request) -> Dict[str, Any]:
    """Receive incoming WhatsApp messages from Baileys Node.js gateway.
    
    This endpoint is called by the Node.js Baileys gateway when
    a WhatsApp message is received. No authentication required
    since the gateway is trusted (localhost only).
    """
    try:
        payload = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid JSON payload: {exc}") from exc

    adapter = BaileysAdapter()
    if not adapter.is_configured():
        raise HTTPException(
            status_code=400,
            detail="BAILEYS_GATEWAY_URL must be configured.",
        )

    gateway = ChannelGateway(adapter=adapter)
    outcomes = await gateway.handle_webhook(payload)
    
    return {
        "status": "ok",
        "processed": len(outcomes),
        "replies": outcomes,
    }


@router.post("/channels/baileys/send")
async def send_baileys_message(request: WhatsAppSendRequest) -> Dict[str, Any]:
    """Manually send a WhatsApp message via Baileys gateway."""
    adapter = BaileysAdapter()
    if not adapter.is_configured():
        raise HTTPException(
            status_code=400,
            detail="BAILEYS_GATEWAY_URL must be configured.",
        )
    result = await adapter.send_message(
        OutboundMessage(
            chat_id=request.to,
            text=request.text,
            reply_to_message_id=request.reply_to_message_id,
        )
    )
    return result
