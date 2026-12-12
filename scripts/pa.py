#!/usr/bin/env python3
"""Remote CLI (`pa`) to control personal-agent from any SSOT terminal node.

Uses Python standard library only (no third-party dependencies required).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

DEFAULT_URL = "http://100.119.5.0:8000"
_ENV_LINE_RE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)=(.+?)\s*$")
_VAR_DEFAULT_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*):-([^}]*)\}")


def _resolve_ssot_dir() -> Path:
    env_ssot = os.environ.get("SSOT", "").strip()
    if env_ssot:
        return Path(env_ssot).expanduser()
    return Path.home() / "ssot"


def _read_dice_lab_ip_from_ssot() -> Optional[str]:
    node_file = _resolve_ssot_dir() / "bootstrap" / "nodes" / "dice-lab.node.env"
    if not node_file.is_file():
        return None
    for line in node_file.read_text(encoding="utf-8", errors="replace").splitlines():
        m = _ENV_LINE_RE.match(line.strip())
        if not m or m.group(1) != "NODE_DICE_LAB_IP":
            continue
        raw = m.group(2).strip().strip("\"'")
        d = _VAR_DEFAULT_RE.search(raw)
        return (d.group(2) if d else raw).strip() or None
    return None


def resolve_base_url(cli_url: Optional[str] = None) -> str:
    """Resolve target personal-agent base URL from flag, PA_URL, or SSOT."""
    if cli_url:
        return cli_url.rstrip("/")
    env_url = os.environ.get("PA_URL", "").strip()
    if env_url:
        return env_url.rstrip("/")
    ip = _read_dice_lab_ip_from_ssot()
    if ip:
        port = os.environ.get("PA_PORT", "8000").strip() or "8000"
        return f"http://{ip}:{port}"
    return DEFAULT_URL


def resolve_token(cli_token: Optional[str] = None) -> str:
    """Resolve Bearer token from flag, env, ~/.config/pa/token, or local .env."""
    if cli_token:
        return cli_token.strip()
    for var in ("PA_TOKEN", "PAR_API_TOKEN"):
        val = os.environ.get(var, "").strip()
        if val:
            return val
    token_file = Path.home() / ".config" / "pa" / "token"
    if token_file.is_file():
        val = token_file.read_text(encoding="utf-8", errors="replace").strip()
        if val:
            return val
    local_env = Path.cwd() / ".env"
    if local_env.is_file():
        for line in local_env.read_text(encoding="utf-8", errors="replace").splitlines():
            m = _ENV_LINE_RE.match(line.strip())
            if m and m.group(1) == "PAR_API_TOKEN":
                return m.group(2).strip().strip("\"'")
    return ""


class PAClientError(RuntimeError):
    """Raised when an HTTP/network call to personal-agent fails."""


class PAClient:
    """Minimal stdlib HTTP + SSE client for personal-agent."""

    def __init__(self, base_url: str, token: str = "") -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token

    def _headers(self, extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
        headers = {"Accept": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        if extra:
            headers.update(extra)
        return headers

    def request(
        self,
        method: str,
        path: str,
        body: Optional[Dict[str, Any]] = None,
        timeout: float = 60.0,
    ) -> Any:
        url = f"{self.base_url}{path}"
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = self._headers({"Content-Type": "application/json"} if body is not None else None)
        req = urllib.request.Request(url, data=data, headers=headers, method=method.upper())
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                return json.loads(raw) if raw.strip() else {}
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace").strip()
            raise PAClientError(f"HTTP {exc.code} {method} {path}: {detail}") from exc
        except urllib.error.URLError as exc:
            raise PAClientError(f"Connection failed ({self.base_url}): {exc.reason}") from exc

    def stream_sse(
        self,
        method: str,
        path: str,
        body: Optional[Dict[str, Any]] = None,
        timeout: float = 300.0,
    ) -> Iterator[Tuple[str, Dict[str, Any]]]:
        url = f"{self.base_url}{path}"
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = self._headers(
            {
                "Accept": "text/event-stream",
                **({"Content-Type": "application/json"} if body is not None else {}),
            }
        )
        req = urllib.request.Request(url, data=data, headers=headers, method=method.upper())
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                event_name = "message"
                data_lines: List[str] = []
                for raw_line in resp:
                    line = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
                    if not line:
                        if data_lines:
                            payload_str = "\n".join(data_lines)
                            try:
                                payload = json.loads(payload_str)
                            except json.JSONDecodeError:
                                payload = {"raw": payload_str}
                            yield event_name, payload
                        event_name = "message"
                        data_lines = []
                        continue
                    if line.startswith("event:"):
                        event_name = line[6:].strip()
                    elif line.startswith("data:"):
                        data_lines.append(line[5:].strip())
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace").strip()
            raise PAClientError(f"HTTP {exc.code} {method} {path}: {detail}") from exc
        except urllib.error.URLError as exc:
            raise PAClientError(f"Connection failed ({self.base_url}): {exc.reason}") from exc


def _print_json(data: Any) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def _render_sse_stream(events: Iterator[Tuple[str, Dict[str, Any]]]) -> Optional[str]:
    """Print SSE events cleanly and return session_id if seen."""
    session_id: Optional[str] = None
    in_text = False
    for event_name, payload in events:
        data = payload.get("data", payload) if isinstance(payload, dict) else {}
        if event_name == "token":
            delta = data.get("delta", "")
            if delta:
                print(delta, end="", flush=True)
                in_text = True
        elif event_name == "tool_call":
            if in_text:
                print()
                in_text = False
            name = data.get("name", "?")
            args = json.dumps(data.get("arguments", {}), ensure_ascii=False)
            print(f"[tool] {name}({args})", flush=True)
        elif event_name == "tool_result":
            name = data.get("name", "?")
            out = str(data.get("output", "")).splitlines()
            preview = out[0][:120] if out else ""
            print(f"[result] {name}: {preview}", flush=True)
        elif event_name == "awaiting_approval":
            if in_text:
                print()
                in_text = False
            run_id = data.get("run_id", "?")
            calls = data.get("pending_tool_calls", [])
            names = ", ".join(c.get("name", "?") for c in calls)
            print(f"\n[approval required] run_id={run_id} tools=[{names}]")
            print(f"Run: pa approve {run_id}   (or: pa reject {run_id})")
        elif event_name == "done":
            if in_text:
                print()
                in_text = False
            session_id = data.get("session_id") or session_id
            answer = data.get("answer")
            if answer and not payload.get("streamed"):
                # Tokens already streamed in most runs; print only if nothing printed yet.
                pass
        elif event_name == "error":
            if in_text:
                print()
                in_text = False
            print(f"[error] {data.get('detail', data)}", file=sys.stderr)
    if in_text:
        print()
    return session_id


def _cmd_health(client: PAClient, args: argparse.Namespace) -> int:
    _print_json(client.request("GET", "/api/health"))
    return 0


def _cmd_status(client: PAClient, args: argparse.Namespace) -> int:
    health = client.request("GET", "/api/health")
    approvals = client.request("GET", "/api/agent/approvals").get("approvals", [])
    runs = client.request("GET", "/api/agent/runs").get("runs", [])
    try:
        wa = client.request("GET", "/api/channels/baileys/status")
        wa_state = wa.get("status") or ("connected" if wa.get("connected") else "disconnected")
    except PAClientError as exc:
        wa_state = f"unavailable ({exc})"

    print(f"URL:       {client.base_url}")
    print(f"Service:   {health.get('status')} ({health.get('service')} v{health.get('version')})")
    print(f"WhatsApp:  {wa_state}")
    print(f"Active:    {len(runs)} run(s)")
    print(f"Approvals: {len(approvals)} pending")
    for item in approvals:
        print(f"  - run_id={item.get('run_id')} session={item.get('session_id')}")
    return 0


def _cmd_list(client: PAClient, args: argparse.Namespace) -> int:
    endpoint = {
        "tools": "/api/agent/tools",
        "models": "/api/agent/models",
        "commands": "/api/commands",
    }[args.command]
    _print_json(client.request("GET", endpoint))
    return 0


def _cmd_ask(client: PAClient, args: argparse.Namespace) -> int:
    prompt = " ".join(args.prompt).strip()
    if not prompt:
        print("Error: prompt cannot be empty.", file=sys.stderr)
        return 2
    payload: Dict[str, Any] = {"prompt": prompt, "max_steps": args.max_steps}
    if args.session:
        payload["session_id"] = args.session
    if args.model:
        payload["model"] = args.model

    if args.no_stream:
        res = client.request("POST", "/api/agent/run", payload, timeout=180.0)
        if args.json:
            _print_json(res)
        else:
            print(res.get("answer", ""))
            if res.get("stop_reason") == "awaiting_approval":
                print(f"\n[approval required] run_id={res.get('run_id')}")
                print(f"Run: pa approve {res.get('run_id')}")
        return 0

    _render_sse_stream(client.stream_sse("POST", "/api/agent/run/stream", payload))
    return 0


def _cmd_chat(client: PAClient, args: argparse.Namespace) -> int:
    session_id = args.session or f"cli-{os.getpid()}"
    print(f"Connected to {client.base_url} (session={session_id}). Type /exit to quit.")
    while True:
        try:
            line = input("\npa> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if not line:
            continue
        if line in ("/exit", "/quit"):
            return 0
        if line == "/session":
            print(f"session_id={session_id}")
            continue
        if line == "/approvals":
            _cmd_approvals(client, args)
            continue
        if line.startswith("/approve "):
            rid = line.split(None, 1)[1].strip()
            _render_sse_stream(
                client.stream_sse("POST", f"/api/agent/approvals/{rid}/stream", {"approved": True})
            )
            continue
        if line.startswith("/reject "):
            rid = line.split(None, 1)[1].strip()
            _print_json(client.request("POST", f"/api/agent/approvals/{rid}", {"approved": False}))
            continue

        payload: Dict[str, Any] = {"prompt": line, "session_id": session_id, "max_steps": args.max_steps}
        if args.model:
            payload["model"] = args.model
        returned_sid = _render_sse_stream(
            client.stream_sse("POST", "/api/agent/run/stream", payload)
        )
        if returned_sid:
            session_id = returned_sid


def _cmd_approvals(client: PAClient, args: argparse.Namespace) -> int:
    data = client.request("GET", "/api/agent/approvals")
    approvals = data.get("approvals", [])
    if not approvals:
        print("No pending approvals.")
        return 0
    _print_json(approvals)
    return 0


def _cmd_resolve_approval(client: PAClient, args: argparse.Namespace, approved: bool) -> int:
    body: Dict[str, Any] = {"approved": approved}
    if getattr(args, "reason", None):
        body["reason"] = args.reason
    if approved and not getattr(args, "no_stream", False):
        _render_sse_stream(
            client.stream_sse("POST", f"/api/agent/approvals/{args.run_id}/stream", body)
        )
        return 0
    res = client.request("POST", f"/api/agent/approvals/{args.run_id}", body, timeout=180.0)
    _print_json(res)
    return 0


def _cmd_sessions(client: PAClient, args: argparse.Namespace) -> int:
    if args.command == "sessions":
        _print_json(client.request("GET", "/api/agent/sessions"))
    elif args.command == "session":
        _print_json(client.request("GET", f"/api/agent/sessions/{urllib.parse.quote(args.session_id)}"))
    elif args.command == "session-rm":
        _print_json(client.request("DELETE", f"/api/agent/sessions/{urllib.parse.quote(args.session_id)}"))
    return 0


def _cmd_traces(client: PAClient, args: argparse.Namespace) -> int:
    if args.command == "traces":
        _print_json(client.request("GET", f"/api/agent/traces?limit={args.limit}"))
    else:
        _print_json(client.request("GET", f"/api/agent/traces/{urllib.parse.quote(args.trace_id)}"))
    return 0


def _cmd_memory(client: PAClient, args: argparse.Namespace) -> int:
    if args.command == "memory":
        q = urllib.parse.quote(args.query or "")
        suffix = f"?q={q}" if q else ""
        _print_json(client.request("GET", f"/api/memory{suffix}"))
    else:
        content = " ".join(args.text).strip()
        _print_json(
            client.request(
                "POST",
                "/api/memory",
                {"content": content, "memory_type": args.type},
            )
        )
    return 0


def _cmd_wa(client: PAClient, args: argparse.Namespace) -> int:
    if args.wa_cmd == "status":
        _print_json(client.request("GET", "/api/channels/baileys/status"))
    elif args.wa_cmd == "reset":
        _print_json(client.request("POST", "/api/channels/baileys/reset", {}))
    elif args.wa_cmd == "send":
        text = " ".join(args.text).strip()
        _print_json(client.request("POST", "/api/channels/baileys/send", {"to": args.to, "text": text}))
    return 0


def _cmd_service(args: argparse.Namespace) -> int:
    if args.svc_cmd == "status":
        remote_cmd = "systemctl --no-pager --full status personal-agent whatsapp-gateway | head -n 40"
    elif args.svc_cmd == "restart":
        remote_cmd = "sudo systemctl restart personal-agent whatsapp-gateway && systemctl is-active personal-agent whatsapp-gateway"
    else:
        remote_cmd = f"journalctl -u personal-agent -u whatsapp-gateway -n {args.lines} --no-pager"
    proc = subprocess.run(
        ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", args.host, remote_cmd],
        check=False,
    )
    return proc.returncode


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="pa", description="Remote CLI for personal-agent.")
    parser.add_argument("--url", help="Target personal-agent URL (default: PA_URL or SSOT dice-lab IP)")
    parser.add_argument("--token", help="Bearer API token (default: PA_TOKEN / PAR_API_TOKEN)")

    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("health", help="Check /api/health")
    sub.add_parser("status", help="Show service, WhatsApp, active runs, and pending approvals")
    sub.add_parser("tools", help="List registered tools")
    sub.add_parser("models", help="List available models")
    sub.add_parser("commands", help="List slash commands")

    p_ask = sub.add_parser("ask", help="Send a prompt to personal-agent")
    p_ask.add_argument("prompt", nargs="+", help="Prompt text")
    p_ask.add_argument("--session", help="Session ID")
    p_ask.add_argument("--model", help="Model override")
    p_ask.add_argument("--max-steps", type=int, default=8)
    p_ask.add_argument("--no-stream", action="store_true")
    p_ask.add_argument("--json", action="store_true")

    p_chat = sub.add_parser("chat", help="Interactive terminal chat REPL")
    p_chat.add_argument("--session", help="Session ID")
    p_chat.add_argument("--model", help="Model override")
    p_chat.add_argument("--max-steps", type=int, default=8)

    sub.add_parser("approvals", help="List pending approvals")
    p_app = sub.add_parser("approve", help="Approve a paused run")
    p_app.add_argument("run_id")
    p_app.add_argument("--reason")
    p_app.add_argument("--no-stream", action="store_true")

    p_rej = sub.add_parser("reject", help="Reject a paused run")
    p_rej.add_argument("run_id")
    p_rej.add_argument("--reason")

    sub.add_parser("sessions", help="List sessions")
    p_sess = sub.add_parser("session", help="Inspect a session")
    p_sess.add_argument("session_id")
    p_srm = sub.add_parser("session-rm", help="Delete a session")
    p_srm.add_argument("session_id")

    p_trs = sub.add_parser("traces", help="List recent traces")
    p_trs.add_argument("--limit", type=int, default=20)
    p_tr = sub.add_parser("trace", help="Inspect a trace")
    p_tr.add_argument("trace_id")

    p_mem = sub.add_parser("memory", help="Search or list long-term memory")
    p_mem.add_argument("query", nargs="?", default="")
    p_rem = sub.add_parser("remember", help="Save a fact to long-term memory")
    p_rem.add_argument("text", nargs="+")
    p_rem.add_argument("--type", default="fact", choices=["fact", "preference", "project", "episode"])

    p_wa = sub.add_parser("wa", help="WhatsApp (Baileys) gateway controls")
    wa_sub = p_wa.add_subparsers(dest="wa_cmd", required=True)
    wa_sub.add_parser("status", help="Get WhatsApp status")
    wa_sub.add_parser("reset", help="Reset Baileys auth state")
    p_wasend = wa_sub.add_parser("send", help="Send a WhatsApp message")
    p_wasend.add_argument("to")
    p_wasend.add_argument("text", nargs="+")

    p_svc = sub.add_parser("service", help="Control dice-lab systemd services over SSH")
    p_svc.add_argument("--host", default="dice-lab")
    svc_sub = p_svc.add_subparsers(dest="svc_cmd", required=True)
    svc_sub.add_parser("status", help="Show systemd status")
    svc_sub.add_parser("restart", help="Restart personal-agent and whatsapp-gateway")
    p_logs = svc_sub.add_parser("logs", help="Tail journalctl logs")
    p_logs.add_argument("-n", "--lines", type=int, default=50)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "service":
        return _cmd_service(args)

    client = PAClient(
        base_url=resolve_base_url(args.url),
        token=resolve_token(args.token),
    )

    try:
        if args.command == "health":
            return _cmd_health(client, args)
        if args.command == "status":
            return _cmd_status(client, args)
        if args.command in ("tools", "models", "commands"):
            return _cmd_list(client, args)
        if args.command == "ask":
            return _cmd_ask(client, args)
        if args.command == "chat":
            return _cmd_chat(client, args)
        if args.command == "approvals":
            return _cmd_approvals(client, args)
        if args.command == "approve":
            return _cmd_resolve_approval(client, args, approved=True)
        if args.command == "reject":
            return _cmd_resolve_approval(client, args, approved=False)
        if args.command in ("sessions", "session", "session-rm"):
            return _cmd_sessions(client, args)
        if args.command in ("traces", "trace"):
            return _cmd_traces(client, args)
        if args.command in ("memory", "remember"):
            return _cmd_memory(client, args)
        if args.command == "wa":
            return _cmd_wa(client, args)
    except PAClientError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
