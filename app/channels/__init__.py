"""Channels module - messaging adapters and ChannelGateway."""
from app.channels.base import (
    ChannelAdapter,
    ChannelGateway,
    InboundMessage,
    OutboundMessage,
)
from app.channels.whatsapp import WhatsAppAdapter

__all__ = [
    "ChannelAdapter",
    "ChannelGateway",
    "InboundMessage",
    "OutboundMessage",
    "WhatsAppAdapter",
]
