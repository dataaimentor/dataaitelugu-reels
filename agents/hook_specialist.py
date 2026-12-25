"""Hook Specialist: writes several openings for the first three seconds,
critiques them, and picks one that does not echo recent hooks."""

from __future__ import annotations

import re

from engine import scenes as SC
from engine import tinglish as TG

from . import content_strategist, engagement, facts, lead_magnet, llm, memory, prompts, series
from .curriculum import need

MAX_SPOKEN = 16

# Hook types from the dataaitelugu playbook (patterns that repeat in creator
# outliers). Patterns that claim a result ("personal result", "curated filter",
# "a friend's result", "one exact result", "quit something") are left out on
# purpose: the agents have no real results of their own to claim.
PATTERNS = ["paid_to_free", "stop_doing", "hidden_feature", "feels_forbidden", "fear_of_failing",
            "free_beats_paid", "proof_contrast", "missing_setup", "question", "myth",
            "disbelief", "big_number_but", "experts_dont_know", "stakes_first", "pain_fix",
            "cut_the_noise", "deadline_panic", "trust_line"]
SYSTEM = ("You are a short-form video strategist for Telugu tech education. Hooks are spoken in Tinglish (Telugu "
          "sentence, English terms), written twice: Roman letters ('spoken') and Telugu script ('say'). The cover is "
          "in English. Hooks must be specific, honest and earn attention in under 3 seconds. No clickbait.")


def _words(s: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", s.lower())) - {"the", "a", "an", "you", "your", "is", "to", "this", "in", "of", "and"}


def similarity(a: str, b: str) -> float:
    wa, wb = _words(a), _words(b)
    return len(wa & wb) / max(1, len(wa | wb))


COVER_KEYS = ("style", "title", "sticker", "stamp", "big", "a", "b")


def _cover(h: dict) -> dict:
    c = h.get("cover") or {}
    return {k: c[k] for k in COVER_KEYS if c.get(k) not in (None, "")}


def repair(d: dict, allowed: set | None = None) -> None:
    good = []
    for h in d.get("hooks") or []:
        if not isinstance(h, dict) or not isinstance(h.get("cover"), dict) or not h.get("spoken"):
            continue
        h["spoken"] = lead_magnet.strip_lesson_label(h["spoken"])
        c = h["cover"]
        for k in list(c):
            if isinstance(c[k], str):
                c[k] = lead_magnet.strip_lesson_label(c[k])
        c["style"] = str(c.get("style", "")).lower().strip()
        if c["style"] == "number" and not c.get("big"):
            c["style"] = "question" if "?" in str(c.get("title", "")) else "warning"
        if c["style"] == "versus" and not (c.get("a") and c.get("b")):
            c["style"] = "question" if "?" in str(c.get("title", "")) else "warning"
        if c["style"] == "question" and "?" not in str(c.get("title", "")):
            c["style"] = "warning"
        if len(str(c.get("sticker") or "")) > 28:
            c.pop("sticker")
        if allowed is not None:  # no invented statistics on the thumbnail
            if c.get("sticker") and facts.invented(c["sticker"], allowed):
                c.pop("sticker")
            if c.get("big") and facts.invented(c["big"] + "x" if c["big"].isdigit() else c["big"], allowed):
                c["style"], c["big"] = ("question" if "?" in str(c.get("title", "")) else "warning"), None
            if facts.invented(str(c.get("title", "")) + " " + str(h.get("spoken", "")), allowed):
                continue
        if len(str(c.get("stamp") or "")) > 8:
            c["stamp"] = "Stop"
        pat = str(h.get("pattern", "")).lower().strip().replace(" ", "_").replace("-", "_")
        h["pattern"] = pat if pat in PATTERNS else "question"
        try:
            h["score"] = min(10, max(1, float(h.get("score", 5))))
        except (TypeError, ValueError):
            h["score"] = 5
        try:
            SC.check_scene({"type": "cover", "narration": h["spoken"], "content": _cover(h)}, "hook")
            TG.check_say(h.get("say"), "hook")
            TG.check_tinglish(h["spoken"], "hook")
        except ValueError:
            continue  # drop just this hook; keep the good ones
        if len(str(h["spoken"]).split()) <= MAX_SPOKEN:
            good.append(h)
    if len(good) >= 3:
        d["hooks"] = good


def check(d: dict, allowed: set | None = None) -> None:
    repair(d, allowed)
    hooks = d.get("hooks")
    need(isinstance(hooks, list) and len(hooks) >= 3, "write 12 hooks")
    for i, h in enumerate(hooks):
        need(h.get("pattern") in PATTERNS, f"hooks[{i}].pattern must be one of {PATTERNS}")
        need(isinstance(h.get("score"), (int, float)) and 1 <= h["score"] <= 10, f"hooks[{i}].score 1-10")
        SC.check_scene({"type": "cover", "narration": h.get("spoken", ""), "content": _cover(h)}, f"hooks[{i}]")
        TG.check_say(h.get("say"), f"hooks[{i}]")
        TG.check_tinglish(h["spoken"], f"hooks[{i}]")
        need(len(h["spoken"].split()) <= MAX_SPOKEN, f"hooks[{i}].spoken max {MAX_SPOKEN} words")


def write(lesson: dict, script: dict, recent: list[dict], run) -> dict:
    recent_txt = "\n".join(f"- [{h['pattern']}] {h['spoken']}" for h in recent[-12:]) or "- none yet"
    prompt = prompts.render(
        "hook", lesson_title=lead_magnet.strip_lesson_label(lesson["title"]), kind=lesson["kind"],
        topic=lead_magnet.strip_lesson_label(lesson["topic_title"]),
        summary=" | ".join(s["narration"] for s in script["scenes"])[:1400], patterns=", ".join(PATTERNS),
        recent=recent_txt, series_note=series.note(lesson), pillar_note=content_strategist.note(lesson), recent_covers=", ".join(h.get("cover_style", "?") for h in recent[-4:]) or "none")
    notes = memory.recall(f"hook opening first three seconds {lesson['topic_title']} {lesson['title']}",
                          ["audience_insight", "hook_result", "style_rule"])
    if notes:
        prompt += "\n\n" + memory.as_prompt(notes, "What the audience data says about hooks (shared memory)")
        run.decide("recalled", [n["id"] for n in notes])
    allowed = facts.allowed_from(lesson, " ".join(" ".join(SC.on_screen_text(s)) for s in script["scenes"] if s["type"] in ("code", "terminal")))
    data = llm.ask_json(prompt, lambda d: check(d, allowed), system=SYSTEM, temperature=0.9)
    last_patterns = [h["pattern"] for h in recent[-2:]]
    last_covers = [h.get("cover_style") for h in recent[-2:]]
    ranked = []
    for h in data["hooks"]:
        sim = max((similarity(h["spoken"], r["spoken"]) for r in recent[-30:]), default=0)
        penalty = (3 if sim > 0.45 else 0) + (1.5 if h["pattern"] in last_patterns else 0) + \
            (4 if h["cover"]["style"] in last_covers else 0)
        ranked.append((h["score"] - penalty, sim, h))
    ranked.sort(key=lambda x: -x[0])
    (best_score, sim, best), ab = engagement.choose_hook(ranked, f"{lesson.get('id', lesson['title'])}:{len(recent)}")
    run.decide("ab_test", ab)
    cover = _cover(best)
    run.decide("cover", cover)
    run.decide("hook", {"spoken": best["spoken"], "pattern": best["pattern"], "score": best["score"],
                        "adjusted": round(best_score, 2), "candidates": len(ranked)})
    run.log(f"picked [{best['pattern']}] {best['spoken']} | cover {cover['style']}: {cover['title']} "
            f"(score {best['score']}, similarity {sim:.2f})")
    spoken, say = with_day(lesson, best["spoken"], best["say"])
    if lesson.get("series") == "challenge" and lesson.get("day"):
        cover["sticker"] = series.label(lesson)  # the Day N/100 badge is the series' recurring device
    return {"type": "cover", "narration": spoken, "say": say, "content": cover,
            "meta": {"pattern": best["pattern"], "score": best["score"], "why": best.get("why", ""), "ab": ab,
                     "cover_style": cover["style"], "cover_title": SC.plain(cover["title"])}}


def with_day(lesson: dict, spoken: str, say: str) -> tuple[str, str]:
    """On a Day N/100 reel the hook says the day; prepend it when the model left it out."""
    day = lesson.get("day")
    if lesson.get("series") != "challenge" or not day:
        return spoken, say
    total = int(series.cfg()["challenge"].get("days", 100))
    if not re.search(rf"(?i)\bday\s*-?\s*{int(day)}\b", spoken):
        spoken = f"{total} days challenge lo Day {day}. {spoken}"
    if f"డే {TG.number_te(int(day))}" not in say:
        say = f"{TG.number_te(total)} డేస్ ఛాలెంజ్ లో డే {TG.number_te(int(day))}. {say}"
    return spoken, say
