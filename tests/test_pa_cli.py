"""Tests for the stdlib remote CLI (`scripts/pa.py`)."""
import io
import json
from pathlib import Path

import pytest

from scripts import pa


def test_resolve_base_url_from_ssot_and_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    ssot = tmp_path / "ssot"
    (ssot / "bootstrap" / "nodes").mkdir(parents=True)
    (ssot / "bootstrap" / "nodes" / "dice-lab.node.env").write_text(
        'export NODE_DICE_LAB_IP="${TAILSCALE_IP_DICE_LAB:-100.119.5.0}"\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("SSOT", str(ssot))
    monkeypatch.delenv("PA_URL", raising=False)
    monkeypatch.setenv("PA_PORT", "8000")
    assert pa.resolve_base_url() == "http://100.119.5.0:8000"

    monkeypatch.setenv("PA_URL", "http://127.0.0.1:9000/")
    assert pa.resolve_base_url() == "http://127.0.0.1:9000"
    assert pa.resolve_base_url("http://custom:8080/") == "http://custom:8080"


def test_resolve_token_precedence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.delenv("PA_TOKEN", raising=False)
    monkeypatch.delenv("PAR_API_TOKEN", raising=False)

    cfg = tmp_path / ".config" / "pa"
    cfg.mkdir(parents=True)
    (cfg / "token").write_text("file-tok\n", encoding="utf-8")
    assert pa.resolve_token() == "file-tok"

    monkeypatch.setenv("PAR_API_TOKEN", "env-tok")
    assert pa.resolve_token() == "env-tok"
    assert pa.resolve_token("flag-tok") == "flag-tok"


def test_pa_cli_health_ask_and_approve(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    calls: list[tuple[str, str, dict | None]] = []

    class _FakeResp:
        def __init__(self, body: bytes):
            self._buf = io.BytesIO(body)

        def read(self) -> bytes:
            return self._buf.read()

        def __iter__(self):
            return iter(self._buf)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def _fake_urlopen(req, timeout=60.0):
        raw_body = req.data.decode("utf-8") if req.data else None
        parsed = json.loads(raw_body) if raw_body else None
        path = req.full_url.split(":8000", 1)[1]
        calls.append((req.get_method(), path, parsed))

        if path == "/api/health":
            return _FakeResp(b'{"status":"ok","service":"personal-agent","version":"0.1.0"}')
        if path == "/api/agent/run/stream":
            sse = (
                'event: token\ndata: {"event":"token","data":{"delta":"Hello "}}\n\n'
                'event: token\ndata: {"event":"token","data":{"delta":"world!"}}\n\n'
                'event: done\ndata: {"event":"done","data":{"session_id":"s1"}}\n\n'
            ).encode("utf-8")
            return _FakeResp(sse)
        if path == "/api/agent/approvals/run-123":
            return _FakeResp(b'{"answer":"done","stop_reason":"final_answer","total_steps":1,"model":"m","steps":[]}')
        return _FakeResp(b"{}")

    monkeypatch.setattr(pa.urllib.request, "urlopen", _fake_urlopen)
    monkeypatch.setenv("PA_URL", "http://100.119.5.0:8000")
    monkeypatch.setenv("PA_TOKEN", "tok")

    assert pa.main(["health"]) == 0
    assert '"status": "ok"' in capsys.readouterr().out

    assert pa.main(["ask", "hi", "--session", "s1"]) == 0
    assert "Hello world!" in capsys.readouterr().out

    assert pa.main(["approve", "run-123", "--no-stream"]) == 0
    assert calls[-1] == ("POST", "/api/agent/approvals/run-123", {"approved": True})
