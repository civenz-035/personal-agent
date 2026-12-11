"""SKILL.md loader and progressive-disclosure registry (M12)."""
from pathlib import Path
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field
import yaml

from app.config import get_settings


class SkillMetadata(BaseModel):
    """Lightweight skill metadata injected into context for progressive disclosure."""

    name: str
    description: str
    triggers: List[str] = Field(default_factory=list)
    path: str


class SkillDocument(SkillMetadata):
    """Full skill definition including markdown instructions."""

    body: str


def _split_frontmatter(raw_text: str) -> tuple:
    """Split optional YAML frontmatter (--- ... ---) from markdown body."""
    lines = raw_text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, raw_text.strip()

    end_idx: Optional[int] = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break

    if end_idx is None:
        return {}, raw_text.strip()

    frontmatter_text = "\n".join(lines[1:end_idx])
    body_text = "\n".join(lines[end_idx + 1 :]).strip()
    parsed = yaml.safe_load(frontmatter_text) or {}
    if not isinstance(parsed, dict):
        parsed = {}
    return parsed, body_text


def _normalize_triggers(raw_triggers: Any) -> List[str]:
    if isinstance(raw_triggers, list):
        return [str(item).strip() for item in raw_triggers if str(item).strip()]
    if isinstance(raw_triggers, str):
        return [part.strip() for part in raw_triggers.split(",") if part.strip()]
    return []


def parse_skill_file(skill_path: Path) -> SkillDocument:
    """Parse a SKILL.md file into metadata + full instruction body."""
    raw_text = skill_path.read_text(encoding="utf-8")
    meta, body = _split_frontmatter(raw_text)

    default_name = (
        skill_path.parent.name
        if skill_path.name.lower() == "skill.md"
        else skill_path.stem
    )
    name = str(meta.get("name") or default_name).strip()
    description = str(meta.get("description") or "").strip()
    if not description:
        first_line = next((ln.strip("# ").strip() for ln in body.splitlines() if ln.strip()), "")
        description = first_line or f"Skill '{name}'"
    triggers = _normalize_triggers(meta.get("triggers"))

    return SkillDocument(
        name=name,
        description=description,
        triggers=triggers,
        path=str(skill_path),
        body=body,
    )


class SkillRegistry:
    """Discovers SKILL.md files and serves metadata first, full content on demand."""

    def __init__(self, skills_dir: Optional[Path] = None) -> None:
        self.skills_dir = (
            Path(skills_dir).resolve()
            if skills_dir is not None
            else get_settings().skills_dir
        )

    def discover(self) -> List[SkillDocument]:
        """Scan skills_dir for SKILL.md files and return sorted SkillDocuments."""
        if not self.skills_dir.exists() or not self.skills_dir.is_dir():
            return []

        docs: List[SkillDocument] = []
        seen_names: set = set()
        for candidate in sorted(self.skills_dir.rglob("SKILL.md")):
            try:
                doc = parse_skill_file(candidate)
            except Exception:
                continue
            key = doc.name.lower()
            if key in seen_names:
                continue
            seen_names.add(key)
            docs.append(doc)
        docs.sort(key=lambda d: d.name.lower())
        return docs

    def list_skills(self) -> List[SkillMetadata]:
        """Return lightweight metadata (name, description, triggers, path) only."""
        return [
            SkillMetadata(
                name=doc.name,
                description=doc.description,
                triggers=doc.triggers,
                path=doc.path,
            )
            for doc in self.discover()
        ]

    def get_skill(self, name: str) -> Optional[SkillDocument]:
        """Load the full SkillDocument by name (case-insensitive)."""
        target = (name or "").strip().lower()
        if not target:
            return None
        for doc in self.discover():
            if doc.name.lower() == target:
                return doc
        return None

    def match_skills(self, prompt: str) -> List[SkillMetadata]:
        """Return skills whose name or triggers match the user prompt."""
        lowered = (prompt or "").lower()
        if not lowered.strip():
            return []
        matched: List[SkillMetadata] = []
        for skill in self.list_skills():
            candidates = [skill.name.lower()] + [t.lower() for t in skill.triggers]
            if any(token and token in lowered for token in candidates):
                matched.append(skill)
        return matched

    def format_index_for_context(
        self, max_chars: int = 1200, prompt: Optional[str] = None
    ) -> str:
        """Render a compact skill index for the system prompt (no full bodies)."""
        skills = self.list_skills()
        if not skills or max_chars <= 0:
            return ""

        matched_names = {s.name.lower() for s in self.match_skills(prompt or "")}
        # Put trigger-matched skills first so they are never truncated out.
        ordered = sorted(
            skills, key=lambda s: (s.name.lower() not in matched_names, s.name.lower())
        )
        header = "Use `load_skill(name)` to load full instructions when a skill applies:"
        lines: List[str] = [header]
        total_chars = len(header)

        for skill in ordered:
            tag = " [matched]" if skill.name.lower() in matched_names else ""
            line = f"- {skill.name}{tag}: {skill.description}"
            if total_chars + len(line) + 1 > max_chars:
                break
            lines.append(line)
            total_chars += len(line) + 1

        return "\n".join(lines) if len(lines) > 1 else ""
