"""Slash command handler for viewing and updating channel policies (/policy)."""
from typing import List

from app.channels.policies import ChannelPolicyStore, ChannelRule

_VALID_DM = {"owner_only", "allowlist", "open", "disabled"}
_VALID_GROUP = {"disabled", "mention_only", "allowlist", "open"}


def _format_rule(target: str, rule: ChannelRule) -> str:
    owners = ", ".join(rule.owner_ids) if rule.owner_ids else "(none)"
    senders = ", ".join(rule.allowed_senders) if rule.allowed_senders else "(none)"
    groups = ", ".join(rule.allowed_groups) if rule.allowed_groups else "(none)"
    return (
        f"*Channel Policy (`{target}`)*\n"
        f"- dm_policy: `{rule.dm_policy}`\n"
        f"- group_policy: `{rule.group_policy}`\n"
        f"- guest_read_only: `{rule.guest_read_only}`\n"
        f"- owner_ids: {owners}\n"
        f"- allowed_senders: {senders}\n"
        f"- allowed_groups: {groups}"
    )


def _policy_usage() -> str:
    return (
        "Usage:\n"
        "- `/policy show [channel]`\n"
        "- `/policy dm <owner_only|allowlist|open|disabled> [channel]`\n"
        "- `/policy group <disabled|mention_only|allowlist|open> [channel]`\n"
        "- `/policy guest <on|off> [channel]`\n"
        "- `/policy add-owner <id> [channel]`\n"
        "- `/policy allow <id> [channel]`\n"
        "- `/policy allow-group <id> [channel]`\n"
        "- `/policy remove <id> [channel]`"
    )


def handle_policy_command(args: str, default_channel: str = "defaults") -> str:
    """Parse and execute a ``/policy`` subcommand against ``ChannelPolicyStore``."""
    store = ChannelPolicyStore()
    store.ensure_defaults()
    tokens: List[str] = args.split() if args.strip() else []
    fallback_target = (
        "defaults" if default_channel in {"web", "chat", ""} else default_channel
    )

    if not tokens or tokens[0].lower() == "show":
        target = tokens[1].lower() if len(tokens) > 1 else fallback_target
        rule = store.load().defaults if target == "defaults" else store.rule_for(target)
        return _format_rule(target, rule)

    action = tokens[0].lower()

    if action == "dm" and len(tokens) >= 2:
        mode = tokens[1].lower()
        if mode not in _VALID_DM:
            return f"Invalid dm_policy `{mode}`. Allowed: {', '.join(sorted(_VALID_DM))}"
        target = tokens[2].lower() if len(tokens) >= 3 else fallback_target
        rule = store.set_field(target, "dm_policy", mode)
        return f"Updated `dm_policy` -> `{mode}` for `{target}`.\n\n{_format_rule(target, rule)}"

    if action == "group" and len(tokens) >= 2:
        mode = tokens[1].lower()
        if mode not in _VALID_GROUP:
            return f"Invalid group_policy `{mode}`. Allowed: {', '.join(sorted(_VALID_GROUP))}"
        target = tokens[2].lower() if len(tokens) >= 3 else fallback_target
        rule = store.set_field(target, "group_policy", mode)
        return f"Updated `group_policy` -> `{mode}` for `{target}`.\n\n{_format_rule(target, rule)}"

    if action == "guest" and len(tokens) >= 2:
        flag = tokens[1].lower()
        if flag not in {"on", "off", "true", "false"}:
            return "Invalid value for guest. Use `on` or `off`."
        enabled = flag in {"on", "true"}
        target = tokens[2].lower() if len(tokens) >= 3 else fallback_target
        rule = store.set_field(target, "guest_read_only", enabled)
        return f"Updated `guest_read_only` -> `{enabled}` for `{target}`."

    if action in {"add-owner", "allow", "allow-group"} and len(tokens) >= 2:
        item = tokens[1]
        target = tokens[2].lower() if len(tokens) >= 3 else fallback_target
        field_map = {
            "add-owner": "owner_ids",
            "allow": "allowed_senders",
            "allow-group": "allowed_groups",
        }
        field = field_map[action]
        rule = store.add_list_item(target, field, item)
        return f"Added `{item}` to `{field}` for `{target}`.\n\n{_format_rule(target, rule)}"

    if action == "remove" and len(tokens) >= 2:
        item = tokens[1]
        target = tokens[2].lower() if len(tokens) >= 3 else fallback_target
        store.remove_list_item(target, "allowed_senders", item)
        rule = store.remove_list_item(target, "allowed_groups", item)
        return f"Removed `{item}` from `{target}` allowlists.\n\n{_format_rule(target, rule)}"

    return _policy_usage()
