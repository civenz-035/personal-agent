"""Builtin tool for reading the current system date and time."""
from datetime import datetime, timezone
from app.tools.base import BaseTool, EmptyArgs


class GetCurrentTimeTool(BaseTool):
    """Return the current local and UTC date/time in ISO-8601 format."""

    name = "get_current_time"
    description = "Get the current date and time in both UTC and local timezone."
    args_schema = EmptyArgs

    async def run(self) -> str:
        now_utc = datetime.now(timezone.utc)
        now_local = datetime.now().astimezone()
        return (
            f"UTC: {now_utc.isoformat()}\n"
            f"Local: {now_local.isoformat()}"
        )
