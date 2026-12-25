"""Prompt files in prompts/*.md, filled with string.Template ($name) so JSON braces stay literal."""

from __future__ import annotations

from string import Template

from . import store

DIR = store.ROOT / "prompts"


def render(name: str, **values) -> str:
    text = (DIR / f"{name}.md").read_text(encoding="utf-8")
    values.setdefault("style_bible", (DIR / "style_bible.md").read_text(encoding="utf-8"))
    return Template(text).safe_substitute({k: "" if v is None else v for k, v in values.items()})
