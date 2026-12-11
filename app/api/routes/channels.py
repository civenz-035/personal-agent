"""Channel Gateway HTTP router aggregator and status endpoint."""
from typing import Any, Dict

from fastapi import APIRouter, Depends

from app.api.routes import channels_baileys, channels_whatsapp
from app.channels import default_channel_registry
from app.security import Role, require_auth

router = APIRouter()
router.include_router(channels_whatsapp.router)
router.include_router(channels_baileys.router)


@router.get("/channels/status", dependencies=[Depends(require_auth(Role.READER))])
async def channels_status() -> Dict[str, Any]:
    """Report configuration status for all registered messaging channel adapters."""
    return {"channels": default_channel_registry().status_all()}
