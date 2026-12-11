"""Refresh the mechanical facts block in session_joint.md.

The handoff document has one auto-generated block (between the HANDOFF:FACTS
markers) and human-written sections around it. This script keeps the block
honest so a fresh session never reads a stale commit hash or date.

Usage:
    python scripts/handoff.py            # print the facts block
    python scripts/handoff.py --write    # rewrite the block in session_joint.md
    python scripts/handoff.py --check    # exit 1 when the block is stale
    python scripts/handoff.py --tests    # include a pytest count (slower)
"""
import argparse
from datetime import datetime
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parent.parent
DOC = ROOT / "session_joint.md"
START = "<!-- HANDOFF:FACTS:START -->"
END = "<!-- HANDOFF:FACTS:END -->"

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def run(*args: str) -> str:
    result = subprocess.run(
        args, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace"
    )
    return (result.stdout or result.stderr or "").strip()


def git_facts() -> dict:
    head = run("git", "rev-parse", "--short", "HEAD") or "unknown"
    branch = run("git", "rev-parse", "--abbrev-ref", "HEAD") or "unknown"
    status = run("git", "status", "--porcelain")
    dirty_lines = [
        line
        for line in status.splitlines()
        if line.strip() and "session_joint.md" not in line
    ]
    last_subject = run("git", "log", "-1", "--pretty=%s")
    return {
        "head": head,
        "branch": branch,
        "dirty": len(dirty_lines),
        "last_subject": last_subject,
    }


def recent_commits(limit: int = 10) -> list:
    output = run("git", "log", f"-{limit}", "--pretty=%h")
    return [line.strip() for line in output.splitlines() if line.strip()]


def test_facts() -> str:
    with tempfile.TemporaryDirectory() as tmp:
        report = Path(tmp) / "report.xml"
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "-p",
                "no:warnings",
                f"--junitxml={report}",
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if report.exists():
            try:
                suite = ET.parse(report).getroot().find("testsuite")
                if suite is not None:
                    total = int(suite.get("tests", "0"))
                    failures = int(suite.get("failures", "0"))
                    errors = int(suite.get("errors", "0"))
                    skipped = int(suite.get("skipped", "0"))
                    status = "passed" if failures + errors == 0 else "FAILED"
                    extra = f", {skipped} skipped" if skipped else ""
                    return f"{total} {status}{extra}"
            except ET.ParseError:
                pass
    return "FAILED — ต้องแก้ก่อนปิด session" if result.returncode else "ไม่ทราบ"


def build_block(with_tests: bool) -> str:
    facts = git_facts()
    now = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M")
    lines = [
        START,
        f"> **อัปเดตล่าสุด:** {now} · commit `{facts['head']}` ({facts['branch']})",
        f"> **ไฟล์ค้างแก้:** {facts['dirty']} · **commit ล่าสุด:** {facts['last_subject']}",
    ]
    if with_tests:
        lines.append(f"> **tests:** {test_facts()}")
    else:
        lines.append("> **tests:** (รัน `python scripts/handoff.py --write --tests` เพื่ออัปเดต)")
    lines.append(END)
    return "\n".join(lines)


def read_doc() -> str:
    return DOC.read_text(encoding="utf-8") if DOC.exists() else ""


def stored_block(doc: str) -> str:
    match = re.search(re.escape(START) + r"[\s\S]*?" + re.escape(END), doc)
    return match.group(0) if match else ""


def write_block(block: str) -> None:
    doc = read_doc()
    current = stored_block(doc)
    if current:
        doc = doc.replace(current, block)
    else:
        doc = doc.replace(
            "# Session handoff", "# Session handoff", 1
        )
        doc = doc.replace("\n\n", f"\n\n{block}\n\n", 1)
    DOC.write_text(doc, encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Refresh session_joint.md facts")
    parser.add_argument("--write", action="store_true", help="rewrite the facts block")
    parser.add_argument("--check", action="store_true", help="fail when the block is stale")
    parser.add_argument("--tests", action="store_true", help="include pytest results")
    args = parser.parse_args()

    if args.write:
        block = build_block(args.tests)
        write_block(block)
        print(block)
        print(f"\nupdated {DOC}")
        return 0

    block = build_block(args.tests or args.check)
    if args.check:
        doc = read_doc()
        current = stored_block(doc)
        if not current:
            print("FAIL: session_joint.md has no HANDOFF:FACTS block")
            return 1
        known = recent_commits(10)
        commit = ""
        for item in known:
            if f"`{item}`" in current:
                commit = item
                break
        if not commit:
            print("FAIL: handoff block is stale (commit not in the last 10 commits)")
            print("Run: python scripts/handoff.py --write --tests")
            return 1
        if commit != known[0]:
            behind = known.index(commit)
            print(f"OK: block at {commit}, HEAD {known[0]} ({behind} commit behind)")
        else:
            print(f"OK: handoff block matches commit {commit}")
        return 0

    print(block)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
