"""Numbers on screen must come from the lesson plan, never from the model's imagination."""

from __future__ import annotations

import re

NUM = re.compile(r"[$₹€£]?\d[\d,.]*(?:\s?(?:%|x|k|m|b|ms|s|gb|tb|mb|hours?|days?|percent)(?![a-z]))?", re.I)


def claims(text: str) -> set[str]:
    """Numeric claims worth checking: anything with a unit, a currency or bigger than 10."""
    out = set()
    text = re.sub(r"(?i)\b(lesson|part|step|module|day|level|season|chapter|python|java|spark|version|v)\s?#?\d+(\.\d+)*|#\d+", " ", str(text or ""))
    for m in NUM.finditer(text):
        tok = m.group(0).lower().replace(",", "").replace(" ", "")
        digits = re.sub(r"[^\d.]", "", tok).strip(".")
        if not digits:
            continue
        has_unit = tok != digits
        try:
            big = float(digits) > 10
        except ValueError:
            big = True
        if has_unit or big:
            out.add(digits)
    return out


def allowed_from(lesson: dict, extra: str = "") -> set[str]:
    src = " ".join(str(lesson.get(k) or "") for k in ("title", "angle", "scenario", "code_hint", "research_text"))
    src += " " + " ".join(lesson.get("key_points") or []) + " " + extra
    return {re.sub(r"[^\d.]", "", m.group(0)).strip(".") for m in NUM.finditer(src)} - {""}


def invented(text: str, allowed: set[str]) -> set[str]:
    return {c for c in claims(text) if c not in allowed}
