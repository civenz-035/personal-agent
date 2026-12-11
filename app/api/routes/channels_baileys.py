"""Baileys WhatsApp Gateway HTTP routes (webhook, status, outbound)."""
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Request
import httpx

from app.api.routes.channels_whatsapp import WhatsAppSendRequest
from app.channels import BaileysAdapter, ChannelGateway, OutboundMessage
from app.security import Role, require_auth

router = APIRouter()


@router.post("/channels/baileys/webhook")
async def receive_baileys_webhook(
    request: Request,
    authorization: Optional[str] = Header(default=None, alias="Authorization"),
) -> Dict[str, Any]:
    """Receive incoming WhatsApp messages from Baileys Node.js gateway."""
    adapter = BaileysAdapter()
    if not adapter.is_configured():
        raise HTTPException(
            status_code=400,
            detail="BAILEYS_GATEWAY_URL must be configured.",
        )
    if adapter.gateway_token and authorization != f"Bearer {adapter.gateway_token}":
        raise HTTPException(status_code=401, detail="Invalid gateway token")

    try:
        payload = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid JSON payload: {exc}") from exc

    gateway = ChannelGateway(adapter=adapter)
    outcomes = await gateway.handle_webhook(payload)
    return {
        "status": "ok",
        "processed": len(outcomes),
        "replies": outcomes,
    }


@router.get("/channels/baileys/status", dependencies=[Depends(require_auth(Role.READER))])
async def get_baileys_status() -> Dict[str, Any]:
    """Query live connection status and QR code from the Baileys Node.js gateway."""
    adapter = BaileysAdapter()
    if not adapter.is_configured():
        return {
            "configured": False,
            "gateway_url": adapter.gateway_url,
            "online": False,
            "connected": False,
            "phoneNumber": None,
            "qrCode": None,
            "qrDataUrl": None,
            "error": "BAILEYS_GATEWAY_URL is not configured.",
        }

    headers: Dict[str, str] = {}
    if adapter.gateway_token:
        headers["Authorization"] = f"Bearer {adapter.gateway_token}"

    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(f"{adapter.gateway_url}/status", headers=headers)
            resp.raise_for_status()
            data = resp.json()
        return {
            "configured": True,
            "gateway_url": adapter.gateway_url,
            "online": True,
            "connected": bool(data.get("connected")),
            "phoneNumber": data.get("phoneNumber"),
            "qrCode": data.get("qrCode"),
            "qrDataUrl": data.get("qrDataUrl"),
            "error": data.get("error"),
        }
    except Exception as exc:
        return {
            "configured": True,
            "gateway_url": adapter.gateway_url,
            "online": False,
            "connected": False,
            "phoneNumber": None,
            "qrCode": None,
            "qrDataUrl": None,
            "error": str(exc),
        }


@router.post("/channels/baileys/reset", dependencies=[Depends(require_auth(Role.ADMIN))])
async def reset_baileys_session() -> Dict[str, Any]:
    """Clear stale Baileys auth state and request a fresh QR code."""
    adapter = BaileysAdapter()
    if not adapter.is_configured():
        raise HTTPException(
            status_code=400,
            detail="BAILEYS_GATEWAY_URL must be configured.",
        )

    headers: Dict[str, str] = {}
    if adapter.gateway_token:
        headers["Authorization"] = f"Bearer {adapter.gateway_token}"

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(f"{adapter.gateway_url}/reset", headers=headers)
            resp.raise_for_status()
            return resp.json()
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("/channels/baileys/send")
async def send_baileys_message(request: WhatsAppSendRequest) -> Dict[str, Any]:
    """Manually send a WhatsApp message via Baileys gateway."""
    adapter = BaileysAdapter()
    if not adapter.is_configured():
        raise HTTPException(
            status_code=400,
            detail="BAILEYS_GATEWAY_URL must be configured.",
        )
    return await adapter.send_message(
        OutboundMessage(
            chat_id=request.to,
            text=request.text,
            reply_to_message_id=request.reply_to_message_id,
        )
    )
