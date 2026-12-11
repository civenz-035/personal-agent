"""Tests for M13: Model Catalog endpoint and Web UI Model Picker."""
import asyncio
from fastapi.testclient import TestClient
import httpx

from app.main import app
from app.providers.bedrock_mantle import BedrockMantleProvider

client = TestClient(app)


def test_list_models_parses_regions_and_metadata(monkeypatch):
    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {
                "data": [
                    {"id": "deepseek.v3.1", "owned_by": "system", "status": "available"},
                    {"id": "anthropic.claude-sonnet-5", "owned_by": "system", "status": "available"},
                ]
            }

    class FakeClient:
        async def get(self, url, headers=None):
            return FakeResponse()

    provider = BedrockMantleProvider()
    monkeypatch.setattr(provider, "_get_client", lambda: FakeClient())
    models = asyncio.run(provider.list_models())

    assert len(models) == 2
    by_id = {m["id"]: m for m in models}
    assert by_id["deepseek.v3.1"]["region"] == "default"
    assert by_id["anthropic.claude-sonnet-5"]["region"] == "us-east-1"


def test_models_endpoint_proxy_and_fallback(monkeypatch):
    class ProxyProvider:
        default_model = "deepseek.v3.1"

        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def list_models(self):
            return [
                {"id": "qwen.qwen3-coder-30b-a3b-instruct", "owned_by": "system", "status": "available", "region": "default"},
                {"id": "deepseek.v3.1", "owned_by": "system", "status": "available", "region": "default"},
            ]

    monkeypatch.setattr("app.api.routes.agent.BedrockMantleProvider", ProxyProvider)
    resp = client.get("/api/agent/models")
    assert resp.status_code == 200
    data = resp.json()
    assert data["source"] == "proxy"
    assert data["default_model"] == "deepseek.v3.1"
    # Default model sorted first
    assert data["models"][0]["id"] == "deepseek.v3.1"

    # Fallback when proxy is unreachable
    class OfflineProvider:
        default_model = "deepseek.v3.1"

        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def list_models(self):
            raise httpx.ConnectError("proxy offline")

    monkeypatch.setattr("app.api.routes.agent.BedrockMantleProvider", OfflineProvider)
    resp_fb = client.get("/api/agent/models")
    assert resp_fb.status_code == 200
    fb_data = resp_fb.json()
    assert fb_data["source"] == "fallback"
    assert fb_data["models"][0]["id"] == "deepseek.v3.1"


def test_ui_includes_model_picker():
    html = client.get("/ui/").text
    js = client.get("/ui/js/app.js").text
    composer = client.get("/ui/js/composer.js").text
    assert 'id="model-picker"' in html
    assert 'id="model-menu"' in html
    assert 'id="attach-btn"' in html
    assert 'id="model-select"' not in html
    assert "/api/agent/models" in js
    assert "par_selected_model" in composer
    assert "/api/agent/workspace/file" in composer
    assert "workspace_context" in js
    assert "getWorkspaceContext" in js
