"""Retry policy with exponential backoff for transient LLM/network errors."""
import asyncio
from typing import Awaitable, Callable, Optional, TypeVar
import httpx

T = TypeVar("T")


class RetryPolicy:
    """Configurable exponential backoff policy for transient failures."""

    def __init__(
        self,
        max_retries: int = 2,
        base_delay_sec: float = 0.5,
        backoff_factor: float = 2.0,
    ) -> None:
        self.max_retries = max_retries
        self.base_delay_sec = base_delay_sec
        self.backoff_factor = backoff_factor

    @staticmethod
    def is_retryable(exc: Exception) -> bool:
        """Return True only for transient network, timeout, 429, or 5xx errors."""
        if isinstance(
            exc,
            (
                httpx.TimeoutException,
                httpx.TransportError,
                TimeoutError,
                ConnectionError,
            ),
        ):
            return True
        if isinstance(exc, httpx.HTTPStatusError):
            status = exc.response.status_code
            return status == 429 or 500 <= status < 600
        return False


async def with_retry(
    operation: Callable[[], Awaitable[T]],
    policy: Optional[RetryPolicy] = None,
) -> T:
    """Execute an async operation with exponential backoff on retryable errors."""
    active_policy = policy or RetryPolicy()
    attempt = 0
    while True:
        try:
            return await operation()
        except Exception as exc:
            if attempt >= active_policy.max_retries or not active_policy.is_retryable(exc):
                raise
            delay = active_policy.base_delay_sec * (
                active_policy.backoff_factor ** attempt
            )
            attempt += 1
            if delay > 0:
                await asyncio.sleep(delay)
