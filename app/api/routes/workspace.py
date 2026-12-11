"""Workspace file API — lets the Web UI composer attach a file as context."""
from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, Query

from app.config import get_settings
from app.security import Role, require_auth

router = APIRouter()

# One attached file is capped so a huge log cannot blow up the prompt.
MAX_ATTACH_BYTES = 64_000


@router.get("/agent/workspace/file", dependencies=[Depends(require_auth(Role.READER))])
def read_workspace_file(path: str = Query(..., min_length=1)) -> Dict[str, Any]:
    """Return the text of one file inside WORKSPACE_ROOT (traversal-safe)."""
    root = get_settings().workspace_root.resolve()
    candidate = (root / path).resolve()
    try:
        candidate.relative_to(root)
    except ValueError:
        raise HTTPException(
            status_code=400, detail="path must stay inside the workspace"
        )
    if not candidate.is_file():
        raise HTTPException(status_code=404, detail="not a file: %s" % path)

    raw = candidate.read_bytes()
    truncated = len(raw) > MAX_ATTACH_BYTES
    return {
        "path": candidate.relative_to(root).as_posix(),
        "size": len(raw),
        "truncated": truncated,
        "content": raw[:MAX_ATTACH_BYTES].decode("utf-8", errors="replace"),
    }
