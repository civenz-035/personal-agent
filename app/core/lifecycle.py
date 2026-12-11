"""M9 Run Lifecycle manager for tracking and cancelling active agent runs."""
import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import lru_cache
from typing import Any, Dict, List, Optional


@dataclass
class ActiveRun:
    """Represents an in-flight AgentLoop execution."""

    run_id: str
    task: asyncio.Task
    cancel_event: asyncio.Event
    session_id: Optional[str] = None
    started_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )


class RunManager:
    """Tracks in-flight runs so they can be listed or cancelled mid-flight."""

    def __init__(self) -> None:
        self._runs: Dict[str, ActiveRun] = {}

    def register(
        self,
        run_id: str,
        task: asyncio.Task,
        cancel_event: asyncio.Event,
        session_id: Optional[str] = None,
    ) -> ActiveRun:
        active = ActiveRun(
            run_id=run_id,
            task=task,
            cancel_event=cancel_event,
            session_id=session_id,
        )
        self._runs[run_id] = active
        return active

    def unregister(self, run_id: str) -> None:
        self._runs.pop(run_id, None)

    def get(self, run_id: str) -> Optional[ActiveRun]:
        return self._runs.get(run_id)

    def cancel(self, run_id: str) -> bool:
        """Signal cancellation and cancel the underlying asyncio.Task."""
        active = self._runs.get(run_id)
        if active is None:
            return False
        active.cancel_event.set()
        if not active.task.done():
            active.task.cancel()
        return True

    def list_active(self) -> List[Dict[str, Any]]:
        """List currently active (non-finished) runs."""
        items: List[Dict[str, Any]] = []
        for active in self._runs.values():
            if not active.task.done():
                items.append(
                    {
                        "run_id": active.run_id,
                        "session_id": active.session_id,
                        "started_at": active.started_at,
                    }
                )
        return items

    async def shutdown(self, timeout_sec: float = 5.0) -> int:
        """Cancel all active runs and wait for graceful cleanup on app shutdown."""
        pending = [active for active in list(self._runs.values()) if not active.task.done()]
        if not pending:
            return 0
        for active in pending:
            active.cancel_event.set()
            active.task.cancel()
        tasks = [active.task for active in pending]
        try:
            await asyncio.wait_for(
                asyncio.gather(*tasks, return_exceptions=True),
                timeout=timeout_sec,
            )
        except asyncio.TimeoutError:
            pass
        self._runs.clear()
        return len(pending)


@lru_cache(maxsize=1)
def get_run_manager() -> RunManager:
    """Return the process-wide RunManager singleton."""
    return RunManager()
