"""Pluggable registry for messaging channel adapters (WhatsApp, Discord, Telegram, ...)."""
from typing import Any, Callable, Dict, List, Optional

from app.channels.baileys import BaileysAdapter
from app.channels.base import ChannelAdapter
from app.channels.whatsapp import WhatsAppAdapter

AdapterFactory = Callable[[], ChannelAdapter]


class ChannelRegistry:
    """Registry mapping channel names to ChannelAdapter factories."""

    def __init__(self) -> None:
        self._factories: Dict[str, AdapterFactory] = {}

    def register(self, name: str, factory: AdapterFactory) -> None:
        """Register or replace a channel adapter factory."""
        key = name.strip().lower()
        if not key:
            raise ValueError("Channel name cannot be empty")
        self._factories[key] = factory

    def get(self, name: str) -> Optional[ChannelAdapter]:
        """Instantiate an adapter by channel name, or return None."""
        factory = self._factories.get(name.strip().lower())
        return factory() if factory is not None else None

    def list_names(self) -> List[str]:
        """Return registered channel names in registration order."""
        return list(self._factories.keys())

    def status_all(self) -> Dict[str, Dict[str, Any]]:
        """Collect configuration status from every registered channel adapter."""
        return {
            name: factory().status()
            for name, factory in self._factories.items()
        }


def default_channel_registry() -> ChannelRegistry:
    """Build a ChannelRegistry pre-populated with built-in messaging adapters."""
    registry = ChannelRegistry()
    registry.register("whatsapp", WhatsAppAdapter)
    registry.register("baileys", BaileysAdapter)
    return registry
