"""Paths, config and small JSON helpers shared by every agent."""

from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "config"
STATE = ROOT / "state"
CURRICULUM = ROOT / "curriculum"
OUT = Path(os.environ.get("AGENT_OUT", ROOT / "out"))


def read_json(path: Path, default=None):
    path = Path(path)
    if not path.exists():
        if default is not None:
            return default
        raise FileNotFoundError(path)
    with path.open(encoding="utf-8") as fh:
        return json.load(fh)


def _jsonable(obj):
    """numpy bool_/float64/int64 from audio checks -> plain Python (QA report crash, 2026-12-25)."""
    if hasattr(obj, "item"):
        return obj.item()
    raise TypeError(f"Object of type {type(obj).__name__} is not JSON serializable")


def write_json(path: Path, data) -> None:
    """Atomic write so a cancelled job never leaves half a JSON file behind."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False, default=_jsonable)
        fh.write("\n")
    os.replace(tmp, path)


def config() -> dict:
    return read_json(CONFIG / "pipeline.json")


def now() -> datetime:
    return datetime.now(timezone.utc)


def stamp() -> str:
    return now().strftime("%Y-%m-%dT%H:%M:%SZ")


def month_key(when: datetime | None = None) -> str:
    return (when or now()).strftime("%Y-%m")


def slugify(text: str, limit: int = 48) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-")
    return (s[:limit].rstrip("-")) or "item"


def run_id() -> str:
    return os.environ.get("GITHUB_RUN_ID", "local")
