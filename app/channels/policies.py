"""Per-channel access and group behavior policies (WhatsApp, Discord, Telegram, ...)."""
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Tuple

from pydantic import BaseModel, Field
import yaml

from app.config import get_settings

DmPolicy = Literal["owner_only", "allowlist", "open", "disabled"]
GroupPolicy = Literal["disabled", "mention_only", "allowlist", "open"]

DEFAULT_POLICIES_YAML = """# Channel access & group rules (Single Source of Truth across all channels)
# Hot-reloaded on file change — no server restart required.
#
# dm_policy:
#   owner_only : only IDs in owner_ids can message the agent
#   allowlist  : owner_ids + allowed_senders can message the agent
#   open       : anyone can DM (if owner_ids is set, non-owners run in guest_read_only mode)
#   disabled   : ignore all direct messages
#
# group_policy:
#   disabled     : ignore all group/channel messages (safest default)
#   mention_only : reply in groups only when @mentioned or prefixed with mention_prefixes
#   allowlist    : reply only in groups listed in allowed_groups
#   open         : reply to all group messages

defaults:
  dm_policy: allowlist
  group_policy: disabled
  guest_read_only: true
  unknown_sender_reply: null
  mention_prefixes:
    - "@agent"
    - "@cupid"
    - "/agent"
  owner_ids: []
  allowed_senders: []
  allowed_groups: []

channels:
  baileys:
    dm_policy: open
    group_policy: disabled
    guest_read_only: true
    owner_ids: []
    allowed_senders: []
    allowed_groups: []

  whatsapp:
    dm_policy: allowlist
    group_policy: disabled
    guest_read_only: true
    owner_ids: []
    allowed_senders: []
    allowed_groups: []

  discord:
    dm_policy: allowlist
    group_policy: mention_only
    guest_read_only: true
    owner_ids: []
    allowed_senders: []
    allowed_groups: []

  telegram:
    dm_policy: allowlist
    group_policy: mention_only
    guest_read_only: true
    owner_ids: []
    allowed_senders: []
    allowed_groups: []
"""


class ChannelRule(BaseModel):
    """Effective policy rule for a single channel."""

    dm_policy: DmPolicy = "allowlist"
    group_policy: GroupPolicy = "disabled"
    guest_read_only: bool = True
    unknown_sender_reply: Optional[str] = None
    mention_prefixes: List[str] = Field(
        default_factory=lambda: ["@agent", "@cupid", "/agent"]
    )
    owner_ids: List[str] = Field(default_factory=list)
    allowed_senders: List[str] = Field(default_factory=list)
    allowed_groups: List[str] = Field(default_factory=list)


class ChannelPoliciesFile(BaseModel):
    """Top-level schema for ``data/channel_policies.yaml``."""

    defaults: ChannelRule = Field(default_factory=ChannelRule)
    channels: Dict[str, Dict[str, Any]] = Field(default_factory=dict)


class PolicyDecision(BaseModel):
    """Result of evaluating an inbound message against channel policies."""

    allowed: bool
    is_owner: bool = True
    read_only_only: bool = False
    reply_text: Optional[str] = None
    reason: str = "allowed"


def _normalize_id(raw: Optional[str]) -> str:
    value = (raw or "").strip().lower()
    if "@" in value:
        value = value.split("@", 1)[0]
    return value


class ChannelPolicyStore:
    """Load, hot-reload, and evaluate per-channel DM/group/guest policies."""

    def __init__(self, path: Optional[Path] = None) -> None:
        self.path = (
            Path(path).resolve()
            if path is not None
            else get_settings().channel_policies_path
        )
        self._cache: Optional[Tuple[int, int, ChannelPoliciesFile]] = None

    def ensure_defaults(self) -> bool:
        """Create starter ``channel_policies.yaml`` if missing. Returns True if created."""
        if self.path.exists():
            return False
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(DEFAULT_POLICIES_YAML, encoding="utf-8")
        self._cache = None
        return True

    def load(self) -> ChannelPoliciesFile:
        """Read and parse the policy YAML file with mtime+size caching."""
        try:
            stat = self.path.stat()
        except OSError:
            return ChannelPoliciesFile()

        if (
            self._cache is not None
            and self._cache[0] == stat.st_mtime_ns
            and self._cache[1] == stat.st_size
        ):
            return self._cache[2]

        try:
            raw = yaml.safe_load(self.path.read_text(encoding="utf-8")) or {}
            parsed = ChannelPoliciesFile.model_validate(raw)
        except Exception:
            parsed = ChannelPoliciesFile()

        self._cache = (stat.st_mtime_ns, stat.st_size, parsed)
        return parsed

    def save(self, cfg: ChannelPoliciesFile) -> None:
        """Persist policy config to YAML and refresh cache."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "defaults": cfg.defaults.model_dump(),
            "channels": cfg.channels,
        }
        text = yaml.safe_dump(payload, sort_keys=False, allow_unicode=True)
        self.path.write_text(text, encoding="utf-8")
        self._cache = None

    def set_field(self, target: str, field: str, value: Any) -> ChannelRule:
        """Set a policy field on ``defaults`` or ``channels[target]`` and save."""
        self.ensure_defaults()
        cfg = self.load()
        key = target.strip().lower()
        if key == "defaults":
            data = cfg.defaults.model_dump()
            data[field] = value
            cfg.defaults = ChannelRule.model_validate(data)
        else:
            ch = dict(cfg.channels.get(key) or {})
            ch[field] = value
            cfg.channels[key] = ch
        self.save(cfg)
        return self.rule_for(key) if key != "defaults" else cfg.defaults

    def add_list_item(self, target: str, field: str, item: str) -> ChannelRule:
        """Append a unique ID to ``owner_ids``, ``allowed_senders``, or ``allowed_groups``."""
        self.ensure_defaults()
        cfg = self.load()
        key = target.strip().lower()
        clean = item.strip()
        if key == "defaults":
            current = list(getattr(cfg.defaults, field, []) or [])
            if clean not in current:
                current.append(clean)
            return self.set_field("defaults", field, current)

        base_rule = self.rule_for(key)
        ch = dict(cfg.channels.get(key) or {})
        current = list(ch.get(field) if field in ch else getattr(base_rule, field, []))
        if clean not in current:
            current.append(clean)
        ch[field] = current
        cfg.channels[key] = ch
        self.save(cfg)
        return self.rule_for(key)

    def remove_list_item(self, target: str, field: str, item: str) -> ChannelRule:
        """Remove an ID from ``owner_ids``, ``allowed_senders``, or ``allowed_groups``."""
        self.ensure_defaults()
        cfg = self.load()
        key = target.strip().lower()
        norm = _normalize_id(item)
        if key == "defaults":
            current = [
                v for v in (getattr(cfg.defaults, field, []) or []) if _normalize_id(v) != norm
            ]
            return self.set_field("defaults", field, current)

        base_rule = self.rule_for(key)
        ch = dict(cfg.channels.get(key) or {})
        raw_list = ch.get(field) if field in ch else getattr(base_rule, field, [])
        ch[field] = [v for v in raw_list if _normalize_id(v) != norm]
        cfg.channels[key] = ch
        self.save(cfg)
        return self.rule_for(key)

    def rule_for(self, channel_name: str) -> ChannelRule:
        """Return merged rule (``defaults`` overlaid with ``channels[channel_name]``)."""
        cfg = self.load()
        base = cfg.defaults.model_dump()
        override = cfg.channels.get(channel_name.strip().lower())
        if isinstance(override, dict):
            for key, val in override.items():
                if key in base and val is not None:
                    base[key] = val
        return ChannelRule.model_validate(base)

    def evaluate(
        self,
        channel: str,
        sender_id: str,
        text: str = "",
        is_group: bool = False,
        group_id: Optional[str] = None,
        is_mentioned: bool = False,
    ) -> PolicyDecision:
        """Evaluate whether an inbound message is allowed and in what privilege mode."""
        rule = self.rule_for(channel)
        sender_norm = _normalize_id(sender_id)
        owners = {_normalize_id(item) for item in rule.owner_ids if _normalize_id(item)}
        senders = {
            _normalize_id(item) for item in rule.allowed_senders if _normalize_id(item)
        }
        groups = {
            _normalize_id(item) for item in rule.allowed_groups if _normalize_id(item)
        }

        # When owner_ids is empty, treat sender as owner to preserve single-user setup.
        is_owner = (sender_norm in owners) if owners else True
        is_allowed_sender = is_owner or (sender_norm in senders)

        if is_group:
            gp = rule.group_policy
            if gp == "disabled":
                return PolicyDecision(
                    allowed=False,
                    is_owner=is_owner,
                    reason="group_disabled",
                )
            if gp == "allowlist":
                grp_norm = _normalize_id(group_id)
                if grp_norm not in groups:
                    return PolicyDecision(
                        allowed=False,
                        is_owner=is_owner,
                        reason="group_not_in_allowlist",
                    )
            elif gp == "mention_only":
                lowered = (text or "").strip().lower()
                prefixed = any(
                    lowered.startswith(prefix.lower())
                    for prefix in rule.mention_prefixes
                )
                if not (is_mentioned or prefixed):
                    return PolicyDecision(
                        allowed=False,
                        is_owner=is_owner,
                        reason="group_not_mentioned",
                    )
            return PolicyDecision(
                allowed=True,
                is_owner=is_owner,
                read_only_only=(not is_owner and rule.guest_read_only),
                reason="group_allowed",
            )

        dp = rule.dm_policy
        if dp == "disabled":
            return PolicyDecision(
                allowed=False,
                is_owner=is_owner,
                reason="dm_disabled",
            )
        if dp == "owner_only" and not is_owner:
            return PolicyDecision(
                allowed=False,
                is_owner=False,
                reply_text=rule.unknown_sender_reply,
                reason="dm_owner_only",
            )
        if dp == "allowlist" and not is_allowed_sender:
            return PolicyDecision(
                allowed=False,
                is_owner=False,
                reply_text=rule.unknown_sender_reply,
                reason="dm_not_in_allowlist",
            )

        return PolicyDecision(
            allowed=True,
            is_owner=is_owner,
            read_only_only=(not is_owner and rule.guest_read_only),
            reason="dm_allowed",
        )
