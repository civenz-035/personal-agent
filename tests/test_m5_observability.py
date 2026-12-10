"""Tests for M5: RetryPolicy, SQLiteTraceStore, and AgentLoop observability."""
import asyncio
from pathlib import Path
from typing import Any, Dict, List, Optional
from fastapi.testclient import TestClient
import httpx
import pytest

from app.core.agent import AgentLoop
from app.main import app
from app.observability import RetryPolicy, SQLiteTraceStore, with_retry
from app.providers.base import (
    BaseProvider,
    ProviderMessage,
    ProviderResponse,
    ToolCall,
)


class FlakyThenSuccessProvider(BaseProvider):
    """Simulates transient network failures before succeeding with usage metrics."""

    default_model = "flaky-m5-model"

    def __init__(self, fail_times: int = 2):
        self.fail_times = fail_times
        self.attempts = 0

    async def complete(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        model: Optional[str] = None,
        temperature: float = 0.7,
        max_tokens: int = 4096,
        **kwargs,
    ) -> ProviderResponse:
        self.attempts += 1
        if self.attempts <= self.fail_times:
            raise httpx.ConnectTimeout("simulated proxy timeout")
        return ProviderResponse(
            message=ProviderMessage(role="assistant", content="Recovered!"),
            model="flaky-m5-model",
            usage={"prompt_tokens": 12, "completion_tokens": 8, "total_tokens": 20},
        )


def test_retry_policy_retries_transient_and_stops_on_400():
    policy = RetryPolicy(max_retries=2, base_delay_sec=0.0, backoff_factor=1.0)
    calls = {"count": 0}

    async def flaky_op():
        calls["count"] += 1
        if calls["count"] < 3:
            raise httpx.ConnectTimeout("timeout")
        return "ok"

    assert asyncio.run(with_retry(flaky_op, policy=policy)) == "ok"
    assert calls["count"] == 3

    # Non-retryable 400 Bad Request should fail immediately without retry
    req = httpx.Request("POST", "http://localhost/test")
    resp_400 = httpx.Response(400, request=req)
    bad_calls = {"count": 0}

    async def client_error_op():
        bad_calls["count"] += 1
        raise httpx.HTTPStatusError("bad request", request=req, response=resp_400)

    with pytest.raises(httpx.HTTPStatusError):
        asyncio.run(with_retry(client_error_op, policy=policy))
    assert bad_calls["count"] == 1


def test_agent_loop_retries_and_records_trace(tmp_path: Path):
    trace_store = SQLiteTraceStore(db_path=tmp_path / "traces.db")
    provider = FlakyThenSuccessProvider(fail_times=2)
    policy = RetryPolicy(max_retries=2, base_delay_sec=0.0)

    agent = AgentLoop(
        provider=provider,
        retry_policy=policy,
        trace_store=trace_store,
        session_id="sess-obs",
    )
    result = asyncio.run(agent.run("Ping"))

    assert result.answer == "Recovered!"
    assert provider.attempts == 3
    assert result.trace_id is not None
    assert result.usage == {
        "prompt_tokens": 12,
        "completion_tokens": 8,
        "total_tokens": 20,
    }

    saved = trace_store.get(result.trace_id)
    assert saved is not None
    assert saved.session_id == "sess-obs"
    assert saved.total_steps == 1
    assert saved.total_tokens == 20
    assert saved.total_latency_ms >= 0.0
    assert len(saved.steps) == 1

    recent = trace_store.list_recent(limit=10)
    assert len(recent) == 1
    assert recent[0]["trace_id"] == result.trace_id


def test_agent_loop_trace_captures_tool_errors(tmp_path: Path):
    trace_store = SQLiteTraceStore(db_path=tmp_path / "traces_err.db")

    class TwoStepProvider(BaseProvider):
        default_model = "m5-model"

        def __init__(self):
            self.step = 0

        async def complete(self, messages, tools=None, model=None, **kwargs):
            self.step += 1
            if self.step == 1:
                return ProviderResponse(
                    message=ProviderMessage(
                        role="assistant",
                        content=None,
                        tool_calls=[ToolCall(id="c1", name="broken", arguments={})],
                    ),
                    model="m5-model",
                    usage={"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
                )
            return ProviderResponse(
                message=ProviderMessage(role="assistant", content="Done despite error."),
                model="m5-model",
                usage={"prompt_tokens": 20, "completion_tokens": 10, "total_tokens": 30},
            )

    async def broken_tool(tc: ToolCall) -> str:
        raise RuntimeError("boom")

    agent = AgentLoop(
        provider=TwoStepProvider(),
        tool_executor=broken_tool,
        trace_store=trace_store,
    )
    result = asyncio.run(agent.run("Run broken"))
    saved = trace_store.get(result.trace_id)
    assert saved is not None
    assert saved.total_tokens == 45
    assert saved.steps[0].tool_calls == ["broken"]
    assert saved.steps[0].tool_errors == 1


def test_fastapi_traces_endpoints():
    client = TestClient(app)
    resp = client.get("/api/agent/traces")
    assert resp.status_code == 200
    assert "traces" in resp.json()

    resp_404 = client.get("/api/agent/traces/missing-trace-id")
    assert resp_404.status_code == 404
