"""Simple live smoke script for Personal Agent Runtime (API + UI endpoints)."""
import os
from pathlib import Path
import sys
import httpx


def _load_env_defaults() -> None:
    env_file = Path(__file__).resolve().parent.parent / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        os.environ.setdefault(key.strip(), val.strip().strip('"').strip("'"))


def main() -> int:
    _load_env_defaults()
    host = os.getenv("APP_HOST", "127.0.0.1")
    port = os.getenv("APP_PORT", "8000")
    base_url = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else f"http://{host}:{port}"

    token = os.getenv("PAR_API_TOKEN") or ""
    headers = {"Authorization": f"Bearer {token}"} if token else {}

    checks = [
        ("GET", "/ui/", 200),
        ("GET", "/api/health", 200),
        ("GET", "/api/agent/tools", 200),
        ("GET", "/api/agent/models", 200),
        ("GET", "/api/memory", 200),
        ("GET", "/api/skills", 200),
        ("GET", "/api/tools/plugins", 200),
        ("GET", "/api/mcp/servers", 200),
        ("GET", "/api/agent/mesh", 200),
        ("GET", "/api/channels/status", 200),
    ]

    print(f"Target: {base_url}")
    with httpx.Client(base_url=base_url, headers=headers, timeout=10.0) as client:
        for method, path, expected in checks:
            resp = client.request(method, path)
            ok = resp.status_code == expected
            status_tag = "PASS" if ok else "FAIL"
            print(f"[{status_tag}] {method} {path} -> {resp.status_code}")
            if not ok:
                print(resp.text[:300])
                return 1

        # Quick roundtrip on Long-term Memory (POST -> GET?q= -> DELETE)
        create_resp = client.post(
            "/api/memory",
            json={"content": "Smoke test memory entry", "memory_type": "fact", "tags": ["smoke"]},
        )
        assert create_resp.status_code == 200, create_resp.text
        mem_id = create_resp.json()["memory"]["id"]
        search_resp = client.get("/api/memory", params={"q": "Smoke test"})
        assert search_resp.status_code == 200 and search_resp.json()["count"] >= 1
        del_resp = client.delete(f"/api/memory/{mem_id}")
        assert del_resp.status_code == 200
        print("[PASS] Memory CRUD + FTS5 roundtrip")

    print("All live smoke checks passed!")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
