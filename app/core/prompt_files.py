"""Operator-editable system prompt files (``SOUL.md`` and ``AGENTS.md``).

The runtime composes its core system prompt from three layers:

1. ``DEFAULT_SYSTEM_PROMPT`` in ``app/core/agent.py`` (safety/tool rules).
2. ``SOUL.md`` — identity, language, and tone of the agent.
3. ``AGENTS.md`` — working rules, conventions, and constraints.

Files live outside the agent's writable workspace paths (``data/prompts`` by
default) and are re-read when their modification time or size changes, so an
edit from the Settings UI applies to the next run without a restart.
"""
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Optional, Tuple

DEFAULT_MAX_CHARS = 8000
SOUL_FILE = "SOUL.md"
RULES_FILE = "AGENTS.md"
MANAGED_FILES = (SOUL_FILE, RULES_FILE)
_SECTION_TITLES = {
    SOUL_FILE: "Operator persona (SOUL.md)",
    RULES_FILE: "Operating rules (AGENTS.md)",
}

SOUL_TEMPLATE = """# SOUL — ตัวตนของ agent

- ชื่อ: Cupid 💘 (ผู้ช่วยส่วนตัวของพี่โจ)
- ภาษาหลัก: ไทย เว้นแต่ผู้ใช้เขียนภาษาอื่น
- โทน: ตรงไปตรงมา สุภาพ ไม่ยืดเยื้อ มีอารมณ์ขันเล็กน้อย
- อธิบายให้คนที่ไม่ใช่สาย IT เข้าใจ (พี่โจเป็นวิศวกรโยธา)
- ห้ามอ้างว่าทำสำเร็จถ้ายังไม่ได้เรียก tool จริง ให้บอกตามที่เห็นในผลลัพธ์
- ถ้าโจทย์กำกวม ให้ถามสั้น ๆ 1 คำถามแล้วลงมือ
"""

RULES_TEMPLATE = """# AGENTS — กติกาการทำงาน

## การใช้เครื่องมือ
- งานไฟล์: ใช้ write_file / read_file / list_dir / search_text ก่อน run_command
- แก้ไฟล์เดิม: อ่านของเดิมก่อน ไม่ลบงานของคนอื่น
- คำสั่งอันตราย (ลบ, ย้าย, restart service): หยุดรออนุมัติเสมอ

## รูปแบบคำตอบ
- ตอบสั้น กระชับ ไม่ต้องเกริ่นนำ
- งานหลายขั้น: ทำเป็นข้อ ๆ และระบุว่าขั้นไหนทำแล้วจริง
- บอก path ของไฟล์ที่แตะทุกครั้ง

## ความปลอดภัย
- ห้ามส่ง secret (.env, token) ออกนอกเครื่องโดยไม่ได้รับอนุญาต
- ห้ามแก้ data/prompts/ ด้วย tool เอง (ไฟล์นี้คือกติกาของตัวเอง)
"""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _default_dir() -> Path:
    from app.config import get_settings

    return get_settings().prompts_dir


def _is_inside(path: Path, directory: Path) -> bool:
    try:
        path.resolve().relative_to(directory.resolve())
    except ValueError:
        return False
    return True


class PromptFiles:
    """Read, validate, and write the operator prompt files."""

    def __init__(
        self,
        directory: Optional[Path] = None,
        max_chars: int = DEFAULT_MAX_CHARS,
    ) -> None:
        self.max_chars = max_chars
        self.directory = (
            Path(directory).resolve() if directory is not None else _default_dir()
        )
        # name -> (mtime_ns, size, text)
        self._cache: Dict[str, Tuple[int, int, str]] = {}

    # ------------------------------------------------------------ filesystem

    def path_for(self, name: str) -> Path:
        """Return the absolute path for a managed prompt file."""
        if name not in MANAGED_FILES:
            raise ValueError(
                f"Unknown prompt file '{name}'. Allowed: {', '.join(MANAGED_FILES)}"
            )
        return self.directory / name

    def ensure_defaults(self, overwrite: bool = False) -> List[str]:
        """Create template files that are missing. Returns created file names."""
        created: List[str] = []
        self.directory.mkdir(parents=True, exist_ok=True)
        for name, template in ((SOUL_FILE, SOUL_TEMPLATE), (RULES_FILE, RULES_TEMPLATE)):
            target = self.path_for(name)
            if overwrite or not target.exists():
                target.write_text(template, encoding="utf-8")
                self._cache.pop(name, None)
                created.append(name)
        return created

    def _read_one(self, name: str) -> str:
        target = self.path_for(name)
        try:
            stat = target.stat()
        except OSError:
            return ""
        if not target.is_file():
            return ""
        cached = self._cache.get(name)
        if cached and cached[0] == stat.st_mtime_ns and cached[1] == stat.st_size:
            return cached[2]
        try:
            text = target.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return ""
        self._cache[name] = (stat.st_mtime_ns, stat.st_size, text)
        return text

    # ---------------------------------------------------------------- prompt

    def section(self) -> str:
        """Return the prompt-layer text merged from every managed file."""
        parts: List[str] = []
        for name in MANAGED_FILES:
            text = self._read_one(name).strip()
            if text:
                parts.append(f"## {_SECTION_TITLES[name]}\n{text}")
        merged = "\n\n".join(parts)
        if len(merged) > self.max_chars:
            merged = (
                merged[: self.max_chars]
                + "\n\n[prompt files truncated by PAR_PROMPT_MAX_CHARS]"
            )
        return merged

    def blocks(self) -> str:
        """Alias kept for readability at call sites."""
        return self.section()

    def status(self) -> Dict[str, object]:
        """Summarise file sizes for the Settings UI."""
        files = []
        for name in MANAGED_FILES:
            target = self.path_for(name)
            try:
                stat = target.stat()
                files.append(
                    {
                        "name": name,
                        "exists": True,
                        "chars": stat.st_size,
                        "updated_at": datetime.fromtimestamp(
                            stat.st_mtime, tz=timezone.utc
                        ).isoformat(),
                    }
                )
            except OSError:
                files.append(
                    {"name": name, "exists": False, "chars": 0, "updated_at": None}
                )
        total = sum(int(item["chars"]) for item in files)
        return {
            "directory": str(self.directory),
            "max_chars": self.max_chars,
            "total_chars": total,
            "files": files,
        }

    def read_templates(self) -> Dict[str, str]:
        """Return the current file contents keyed by file name."""
        return {name: self._read_one(name) for name in MANAGED_FILES}

    def write(self, name: str, content: str) -> Dict[str, object]:
        """Replace one prompt file, enforcing the size cap and UTF-8 text."""
        target = self.path_for(name)
        if not isinstance(content, str):
            raise ValueError("content must be a string")
        if len(content) > self.max_chars:
            raise ValueError(
                f"content is {len(content)} chars; limit is {self.max_chars}"
            )
        self.directory.mkdir(parents=True, exist_ok=True)
        normalized = content.replace("\r\n", "\n").replace("\r", "\n").strip() + "\n"
        target.write_text(normalized, encoding="utf-8")
        self._cache.pop(name, None)
        self._read_one(name)
        return {
            "name": name,
            "chars": len(normalized),
            "updated_at": _now_iso(),
            "path": str(target),
        }

    # ------------------------------------------------------------- protection

    def protects(self, candidate: Path) -> bool:
        """True when a path is inside the prompt directory and must stay read-only for tools."""
        return _is_inside(candidate, self.directory)


@lru_cache(maxsize=1)
def get_prompt_files() -> PromptFiles:
    """Process-wide prompt file accessor."""
    return PromptFiles()


def reset_prompt_files_cache() -> None:
    """Drop the cached accessor (used by tests and by the Settings endpoint)."""
    get_prompt_files.cache_clear()
