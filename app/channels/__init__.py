"""Channels module - messaging adapters, registry, and ChannelGateway."""
from app.channels.baileys import BaileysAdapter
from app.channels.base import (
    ChannelAdapter,
    ChannelGateway,
    InboundMessage,
    OutboundMessage,
)
from app.channels.policies import ChannelPolicyStore, ChannelRule, PolicyDecision
from app.channels.registry import ChannelRegistry, default_channel_registry
from app.channels.whatsapp import WhatsAppAdapter

__all__ = [
    "BaileysAdapter",
    "ChannelAdapter",
    "ChannelGateway",
    "ChannelPolicyStore",
    "ChannelRegistry",
    "ChannelRule",
    "InboundMessage",
    "OutboundMessage",
    "PolicyDecision",
    "WhatsAppAdapter",
    "default_channel_registry",
]
