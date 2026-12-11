"""Slash command handlers for /model and /reset."""
from typing import Dict, List, Optional

import httpx

from app.config import get_settings
from app.memory import SQLiteSessionStore
from app.providers.bedrock_mantle import BedrockMantleProvider


async def handle_model_command(
    args: str,
    session_id: str,
    active_model: Optional[str] = None,
) -> str:
    """View available models or switch the active model for ``session_id``."""
    cfg = get_settings()
    store = SQLiteSessionStore()
    arg = (args or "").strip()

    if not arg:
        session_override = store.get_session_model(session_id)
        current = active_model or session_override or cfg.model_name
        lines = [
            f"*Active Model:* `{current}`",
            f"*Default Model:* `{cfg.model_name}`",
        ]
        if session_override:
            lines.append(f"*Session Override:* `{session_override}`")

        try:
            async with BedrockMantleProvider() as provider:
                models = await provider.list_models()
            if models:
                names = [
                    m.get("id") or m.get("name") or str(m)
                    for m in models
                    if isinstance(m, dict)
                ]
                if names:
                    lines.append("\n*Available Models:*")
                    for mid in names[:20]:
                        marker = " ← current" if mid == current else ""
                        lines.append(f"- `{mid}`{marker}")
        except Exception:
            pass

        lines.append("\nUsage: `/model <model_id>` or `/model default`")
        return "\n".join(lines)

    if arg.lower() in {"default", "clear", "reset"}:
        store.set_session_model(session_id, None)
        return f"Session model reset to default (`{cfg.model_name}`)."

    store.set_session_model(session_id, arg)
    return f"Session model switched to `{arg}`."


async def handle_reset_command(args: str, session_id: str) -> str:
    """Reset session history/model or reset WhatsApp Baileys auth (``/reset whatsapp``)."""
    target = (args or "").strip().lower()

    if target in {"whatsapp", "wa", "baileys"}:
        cfg = get_settings()
        if not cfg.baileys_gateway_url:
            return "BAILEYS_GATEWAY_URL is not configured."
        headers: Dict[str, str] = {}
        if cfg.baileys_gateway_token:
            headers["Authorization"] = f"Bearer {cfg.baileys_gateway_token}"
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(
                    f"{cfg.baileys_gateway_url.rstrip('/')}/reset",
                    headers=headers,
                )
                resp.raise_for_status()
            return "WhatsApp Baileys session reset. Open Settings → สถานะ WhatsApp / QR to scan the new QR code."
        except Exception as exc:
            return f"Failed to reset WhatsApp session: {exc}"

    store = SQLiteSessionStore()
    store.clear_session(session_id)
    store.set_session_model(session_id, None)
    return "Session reset. Conversation history and model override cleared."
