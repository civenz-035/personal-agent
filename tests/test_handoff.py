"""Tests for the session-summary ritual: /session-summary command + handoff script."""
from pathlib import Path

import scripts.handoff as handoff

ROOT = Path(__file__).resolve().parent.parent
COMMAND = ROOT / ".opencode" / "commands" / "session-summary.md"


def test_session_summary_command_exists():
    assert COMMAND.is_file(), "missing .opencode/commands/session-summary.md"
    text = COMMAND.read_text(encoding="utf-8")
    assert text.startswith("---\n")
    assert "description:" in text.split("---")[1]
    assert "scripts/handoff.py --write --tests" in text
    assert "scripts/handoff.py --check" in text


def test_facts_block_has_markers():
    doc = "# Session handoff\n\n" + handoff.START + "\nold\n" + handoff.END + "\n"
    assert handoff.stored_block(doc).startswith(handoff.START)


def test_write_block_replaces_only_the_marked_region(tmp_path: Path, monkeypatch):
    doc = tmp_path / "session_joint.md"
    doc.write_text(
        "# Doc\n\n"
        + handoff.START
        + "\n> stale\n"
        + handoff.END
        + "\n\nkeep me\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(handoff, "DOC", doc)
    handoff.write_block(handoff.START + "\n> fresh\n" + handoff.END)

    text = doc.read_text(encoding="utf-8")
    assert "> fresh" in text
    assert "> stale" not in text
    assert "keep me" in text


def test_git_facts_ignores_the_handoff_doc_itself(monkeypatch):
    statuses = [" M app/main.py", " M session_joint.md"]
    monkeypatch.setattr(handoff, "run", lambda *args: "\n".join(statuses))
    facts = handoff.git_facts()
    assert facts["dirty"] == 1
