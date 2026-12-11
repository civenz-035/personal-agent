"""Bedrock Mantle Proxy provider - OpenAI-compatible API.

This provider connects to a local Bedrock Mantle proxy that exposes
multiple LLM models through an OpenAI-compatible /v1/chat/completions endpoint.
"""
from typing import Any, AsyncIterator, Awaitable, Callable, Dict, List, Optional
import httpx

from app.config import get_settings
from app.providers.base import (
    BaseProvider,
    ProviderMessage,
    ProviderResponse,
    ToolCall,
)


class BedrockMantleProvider(BaseProvider):
    """Async client for Bedrock Mantle Proxy (OpenAI-compatible)."""

    def __init__(
        self,
        base_url: Optional[str] = None,
        default_model: Optional[str] = None,
        timeout: Optional[float] = None,
    ):
        """Initialize the provider.

        Args:
            base_url: Optional override for the configured model proxy URL.
            default_model: Optional override for the configured model name.
            timeout: Optional override for the configured request timeout.
        """
        settings = get_settings()
        self.base_url = (base_url or settings.model_base_url).rstrip("/")
        self.default_model = default_model or settings.model_name
        self.timeout = timeout if timeout is not None else settings.model_timeout_sec
        self.api_key = settings.model_api_key
        self._client: Optional[httpx.AsyncClient] = None

    def _headers(self) -> Dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    async def __aenter__(self) -> "BedrockMantleProvider":
        """Create async client on context entry."""
        self._client = httpx.AsyncClient(timeout=self.timeout)
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:
        """Close async client on context exit."""
        if self._client:
            await self._client.aclose()
            self._client = None

    def _get_client(self) -> httpx.AsyncClient:
        """Get or create the HTTP client."""
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=self.timeout)
        return self._client

    async def health_check(self) -> Dict[str, Any]:
        """Check proxy health status.

        Returns:
            Health check response with status, region, profile info
        """
        client = self._get_client()
        response = await client.get(f"{self.base_url}/health", headers=self._headers())
        response.raise_for_status()
        return response.json()

    _US_EAST_1_PREFIXES = (
        "anthropic.",
        "xai.",
        "openai.gpt-5",
        "openai.gpt-6",
        "google.gemma-4",
    )

    async def list_models(self) -> List[Dict[str, Any]]:
        """Fetch available models from the proxy's /v1/models endpoint."""
        client = self._get_client()
        response = await client.get(
            f"{self.base_url}/v1/models", headers=self._headers()
        )
        response.raise_for_status()
        raw_items = response.json().get("data") or []
        models: List[Dict[str, Any]] = []
        for item in raw_items:
            model_id = item.get("id")
            if not model_id:
                continue
            models.append(
                {
                    "id": model_id,
                    "owned_by": item.get("owned_by", "system"),
                    "status": item.get("status", "available"),
                    "region": (
                        "us-east-1"
                        if model_id.startswith(self._US_EAST_1_PREFIXES)
                        else "default"
                    ),
                }
            )
        return models

    def _build_endpoint(self, model: str) -> str:
        """Build the correct endpoint URL for a model.

        Some models (anthropic, xai, openai.gpt-5/6, google.gemma-4) 
        need to be routed through us-east-1.

        Args:
            model: Model identifier (e.g., "deepseek.v3.1", "anthropic.claude-sonnet-5")

        Returns:
            Full endpoint URL
        """
        # Models that need us-east-1 region
        us_east_1_prefixes = (
            "anthropic.",
            "xai.",
            "openai.gpt-5",
            "openai.gpt-6",
            "google.gemma-4",
        )

        if model.startswith(us_east_1_prefixes):
            return f"{self.base_url}/us-east-1/v1/chat/completions"
        else:
            return f"{self.base_url}/v1/chat/completions"

    async def chat(
        self,
        messages: List[Dict[str, str]],
        model: Optional[str] = None,
        temperature: float = 0.7,
        max_tokens: int = 4096,
        stream: bool = False,
        **kwargs,
    ) -> Dict[str, Any]:
        """Send a chat completion request (non-streaming).

        Args:
            messages: List of message dicts with "role" and "content"
            model: Model to use (default: self.default_model)
            temperature: Sampling temperature (0.0 - 2.0)
            max_tokens: Maximum tokens to generate
            stream: Whether to stream the response
            **kwargs: Additional parameters to pass to the API

        Returns:
            OpenAI-compatible response dict with choices, usage, etc.
        """
        model = model or self.default_model
        endpoint = self._build_endpoint(model)

        payload = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": stream,
            **kwargs,
        }

        client = self._get_client()
        response = await client.post(
            endpoint,
            json=payload,
            headers=self._headers(),
        )
        response.raise_for_status()
        return response.json()

    async def complete(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        model: Optional[str] = None,
        temperature: float = 0.7,
        max_tokens: int = 4096,
        **kwargs,
    ) -> ProviderResponse:
        """Send a completion request and normalize the response (including tool_calls)."""
        extra = dict(kwargs)
        if tools:
            extra["tools"] = tools

        raw = await self.chat(
            messages=messages,
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
            stream=False,
            **extra,
        )

        choice = raw["choices"][0]
        raw_msg = choice.get("message", {})
        raw_tool_calls = raw_msg.get("tool_calls") or []
        parsed_calls = [
            ToolCall.from_openai_tool_call(tc) for tc in raw_tool_calls
        ]

        return ProviderResponse(
            message=ProviderMessage(
                role=raw_msg.get("role", "assistant"),
                content=raw_msg.get("content"),
                tool_calls=parsed_calls,
            ),
            model=raw.get("model", model or self.default_model),
            finish_reason=choice.get("finish_reason"),
            usage=raw.get("usage") or {},
            raw=raw,
        )

    async def complete_stream(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        model: Optional[str] = None,
        temperature: float = 0.7,
        max_tokens: int = 4096,
        on_delta: Optional[Callable[[str], Awaitable[None]]] = None,
        **kwargs,
    ) -> ProviderResponse:
        """Stream a completion, forwarding text deltas, then return the full response.

        Tool-call fragments are accumulated across chunks so callers get the same
        ProviderResponse shape as ``complete``.
        """
        extra = dict(kwargs)
        if tools:
            extra["tools"] = tools

        content_parts: List[str] = []
        calls: Dict[int, Dict[str, str]] = {}
        finish_reason: Optional[str] = None
        usage: Dict[str, Any] = {}

        async for chunk in self.chat_stream(
            messages=messages,
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
            **extra,
        ):
            if chunk.get("usage"):
                usage = chunk["usage"]

            for choice in chunk.get("choices") or []:
                if choice.get("finish_reason"):
                    finish_reason = choice["finish_reason"]

                delta = choice.get("delta") or {}

                text = delta.get("content")
                if text:
                    content_parts.append(text)
                    if on_delta is not None:
                        await on_delta(text)

                for raw_call in delta.get("tool_calls") or []:
                    index = int(raw_call.get("index", 0))
                    slot = calls.setdefault(
                        index, {"id": "", "name": "", "arguments": ""}
                    )
                    if raw_call.get("id"):
                        slot["id"] = raw_call["id"]

                    function = raw_call.get("function") or {}
                    if function.get("name") and not slot["name"]:
                        slot["name"] = function["name"]
                    if function.get("arguments"):
                        slot["arguments"] += function["arguments"]

        parsed_calls = [
            ToolCall.from_openai_tool_call(
                {
                    "id": slot["id"] or f"call_{index}",
                    "function": {
                        "name": slot["name"],
                        "arguments": slot["arguments"],
                    },
                }
            )
            for index, slot in sorted(calls.items())
            if slot["name"]
        ]

        content = "".join(content_parts) or None

        return ProviderResponse(
            message=ProviderMessage(
                role="assistant",
                content=content,
                tool_calls=parsed_calls,
            ),
            model=model or self.default_model,
            finish_reason=finish_reason,
            usage=usage,
        )

    async def chat_stream(
        self,
        messages: List[Dict[str, str]],
        model: Optional[str] = None,
        temperature: float = 0.7,
        max_tokens: int = 4096,
        **kwargs,
    ) -> AsyncIterator[Dict[str, Any]]:
        """Stream chat completion response.

        Yields OpenAI-compatible streaming chunks.

        Args:
            messages: List of message dicts with "role" and "content"
            model: Model to use (default: self.default_model)
            temperature: Sampling temperature
            max_tokens: Maximum tokens to generate
            **kwargs: Additional parameters

        Yields:
            Streaming response chunks
        """
        model = model or self.default_model
        endpoint = self._build_endpoint(model)

        payload = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": True,
            **kwargs,
        }

        client = self._get_client()
        async with client.stream(
            "POST",
            endpoint,
            json=payload,
            headers=self._headers(),
        ) as response:
            response.raise_for_status()
            async for line in response.aiter_lines():
                if line.startswith("data: "):
                    data = line[6:]  # Remove "data: " prefix
                    if data == "[DONE]":
                        break
                    import json
                    try:
                        yield json.loads(data)
                    except json.JSONDecodeError:
                        continue

    async def simple_chat(
        self,
        prompt: str,
        model: Optional[str] = None,
        temperature: float = 0.7,
        max_tokens: int = 4096,
    ) -> str:
        """Simple chat: send a prompt, get the response text.

        Convenience method for single-turn conversations.

        Args:
            prompt: User prompt
            model: Model to use
            temperature: Sampling temperature
            max_tokens: Maximum tokens

        Returns:
            Generated text content
        """
        messages = [{"role": "user", "content": prompt}]
        response = await self.chat(
            messages=messages,
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
        )
        return response["choices"][0]["message"]["content"]

    async def simple_chat_stream(
        self,
        prompt: str,
        model: Optional[str] = None,
        temperature: float = 0.7,
        max_tokens: int = 4096,
    ) -> AsyncIterator[str]:
        """Simple streaming chat: yield text chunks.

        Args:
            prompt: User prompt
            model: Model to use
            temperature: Sampling temperature
            max_tokens: Maximum tokens

        Yields:
            Text content chunks
        """
        messages = [{"role": "user", "content": prompt}]
        async for chunk in self.chat_stream(
            messages=messages,
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
        ):
            if "choices" in chunk and chunk["choices"]:
                delta = chunk["choices"][0].get("delta", {})
                if "content" in delta:
                    yield delta["content"]
