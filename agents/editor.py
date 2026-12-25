"""Editor: one bounded critique round on the Scriptwriter's draft (draft -> critique -> revision).

Not a new agent in the loop: it runs inside the Scriptwriter step, on a different,
smaller model chain (config models.critic), and sees only the draft and a fixed
rubric, never the full prompt history. It runs on half the lessons (A/B by lesson
id) so the Engagement Analyst can compare saves, shares and watch time between
the arms (format_scores.json -> by_critique), and switches itself off when the
lesson or the day is short of tokens: reels still ship without it.
"""

from __future__ import annotations

import json
import zlib

from engine import scenes as SC

from . import budget, llm, store
from .curriculum import need

DEFAULTS = {"enabled": True, "ab_share": 0.5, "min_tokens_left": 20000, "day_budget_share": 0.8, "max_points": 5}
RUBRIC = """Rubric (judge only these):
1. One idea per reel: every scene serves the lesson title; nothing off-topic.
2. The hook pays off within the first two scenes (about 5 seconds): the viewer learns why it matters at once.
3. Every claim is backed by the lesson's key points (or the research pack, if given); flag anything that looks wrong.
4. On-screen text is short labels, never the narration repeated; headlines under about 6 words.
5. Concrete over abstract: a real example, code or incident beats generic advice ("monitor regressions", "decoupled components").
6. The recap repeats the 2-3 real takeaways, and the narration flows as one spoken explanation."""
SYSTEM = ("You are a strict senior editor for short technical videos. You give at most 5 numbered, specific, "
          "actionable fixes. You never rewrite the script yourself.")


def cfg() -> dict:
    return {**DEFAULTS, **store.config().get("critique", {})}


def arm(lesson_id: str) -> str:
    """'on' or 'off' for this lesson; stable across reruns so the A/B split is fair."""
    c = cfg()
    if not c["enabled"]:
        return "off"
    return "on" if zlib.crc32(lesson_id.encode()) % 1000 < c["ab_share"] * 1000 else "off"


def affordable(lesson_id: str) -> tuple[bool, str]:
    c = cfg()
    if budget.left_for_lesson(lesson_id) < c["min_tokens_left"]:
        return False, "lesson token budget low"
    if budget.used_today() > budget.cfg()["daily_tokens"] * c["day_budget_share"]:
        return False, "daily token budget low"
    return True, ""


def _compact(script: dict) -> str:
    rows = [{"type": s["type"], "narration": s["narration"], "screen": SC.on_screen_text(s)} for s in script["scenes"]]
    return json.dumps(rows, ensure_ascii=False)


def check(d: dict) -> None:
    d["verdict"] = str(d.get("verdict", "")).lower().strip()
    need(d["verdict"] in ("ship", "revise"), 'verdict must be "ship" or "revise"')
    pts = d.get("points") or []
    need(isinstance(pts, list), "points must be a list of strings")
    d["points"] = [str(p).strip() for p in pts if str(p).strip()][:cfg()["max_points"]]
    need(d["verdict"] == "ship" or d["points"], "a revise verdict needs at least one point")
    d["factual_error"] = bool(d.get("factual_error"))


def critique(lesson: dict, script: dict, research: str = "") -> dict:
    prompt = (f"Lesson: {lesson['title']} ({lesson['kind']})\nKey points: {'; '.join(lesson['key_points'])}\n"
              + (f"Research pack: {research}\n" if research else "")
              + f"\nDraft scenes (type, narration, on-screen text):\n{_compact(script)}\n\n{RUBRIC}\n\n"
              'Return {"verdict": "ship" | "revise", "points": ["1. ...", ...], "factual_error": true | false}. '
              'Use "ship" with no points if the draft already meets the rubric.')
    return llm.ask_json(prompt, check, system=SYSTEM, temperature=0.2, kind="critic")
