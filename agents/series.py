"""The channel's two series and the Day N/100 counter.

  challenge  Day N/100: one skill a day on the road to an interview, numbered.
  explainer  One concept in Tinglish with an everyday analogy.

plan() assigns each claimed lesson a series by rotation (config series.rotation)
and, for the challenge, a day number. Day numbers are baked into the reel (the
cover badge and the spoken hook), so a number whose reel failed QA goes back
into a pool and the next challenge reel reuses it; the publisher posts
challenge reels in day order, so the feed reads Day 1, 2, 3.

state/series.json:
  {"next_day": 8, "season": 1, "free_days": [5], "days": {lesson_id: 7},
   "rotation": 3, "last_published": "challenge"}
"""

from __future__ import annotations

from . import store

DEFAULT = {
    "rotation": ["challenge", "explainer"],
    "challenge": {"days": 100, "title": "100 Days of Data & AI", "min_sec": 60, "max_sec": 90},
    "explainer": {"title": "Tinglish Explainer", "min_sec": 40, "max_sec": 75},
}
SERIES = ("challenge", "explainer")


def cfg() -> dict:
    got = store.config().get("series") or {}
    return {**DEFAULT, **got}


def _path():
    return store.STATE / "series.json"


def load() -> dict:
    s = store.read_json(_path(), {})
    s.setdefault("next_day", 1)
    s.setdefault("season", 1)
    s.setdefault("free_days", [])
    s.setdefault("days", {})
    s.setdefault("rotation", 0)
    return s


def save(s: dict) -> None:
    store.write_json(_path(), s)


def _take_day(s: dict) -> tuple[int, int]:
    total = int(cfg()["challenge"].get("days", 100))
    if s["free_days"]:
        s["free_days"].sort(key=lambda d: (d[0], d[1]) if isinstance(d, list) else (s["season"], d))
        d = s["free_days"].pop(0)
        return (d[0], d[1]) if isinstance(d, list) else (s["season"], d)
    day = s["next_day"]
    if day > total:  # the 100 days are done: a new season starts at Day 1
        s["season"] += 1
        day = 1
    s["next_day"] = day + 1
    return s["season"], day


def assign(lessons: list[dict]) -> list[dict]:
    """Give each lesson a series (and a day for the challenge). Returns the same dicts, updated."""
    s = load()
    rot = [r for r in cfg().get("rotation") or DEFAULT["rotation"] if r in SERIES] or ["explainer"]
    for lesson in lessons:
        if lesson.get("series") in SERIES and (lesson["series"] != "challenge" or lesson.get("day")):
            continue
        kind = rot[s["rotation"] % len(rot)]
        s["rotation"] += 1
        lesson["series"] = kind
        if kind == "challenge":
            season, day = _take_day(s)
            lesson["day"], lesson["season"] = day, season
            s["days"][lesson["id"]] = [season, day]
        else:
            lesson.pop("day", None)
    save(s)
    return lessons


def release(lesson_id: str) -> None:
    """The lesson's reel did not make it: its day number goes back to the pool."""
    s = load()
    got = s["days"].pop(lesson_id, None)
    if got:
        s["free_days"].append(got if isinstance(got, list) else [s["season"], got])
        save(s)


def label(lesson: dict) -> str:
    if lesson.get("series") == "challenge" and lesson.get("day"):
        total = int(cfg()["challenge"].get("days", 100))
        season = int(lesson.get("season") or 1)
        return (f"S{season} " if season > 1 else "") + f"Day {lesson['day']}/{total}"
    return "Explainer"


def bounds(lesson: dict) -> tuple[int, int]:
    """Target reel length in seconds for this lesson's series."""
    c = cfg().get(lesson.get("series") or "explainer") or DEFAULT["explainer"]
    return int(c.get("min_sec", 60)), int(c.get("max_sec", 90))


def note(lesson: dict) -> str:
    """One paragraph the writers get about the series this reel belongs to."""
    lo, hi = bounds(lesson)
    if lesson.get("series") == "challenge" and lesson.get("day"):
        total = int(cfg()["challenge"].get("days", 100))
        return (f"Series A, {label(lesson)} of the '{cfg()['challenge'].get('title', '100 Days')}' challenge. "
                f"{lo}-{hi} seconds. Open on one concrete result for today, then a quick progress beat "
                f"('Day {lesson['day']} of {total}', the level cleared today), then one skill with a tiny example, "
                "then the comment keyword. Say the day number in the hook.")
    return (f"Series B, Tinglish explainer. {lo}-{hi} seconds. One concept, one everyday Telugu-life analogy, "
            "the English term on screen, then the comment keyword as a soft ask. No day number.")


def publish_order(items: list[dict]) -> list[dict]:
    """Ready reels in the order the publisher should try them.

    Alternates series slot by slot (the opposite of the last published one goes
    first); challenge reels always go in day order so the feed counts up."""
    s = load()
    last = s.get("last_published")

    def key_ch(r):
        return (int(r.get("season") or 1), int(r.get("day") or 10**6), r.get("created", ""))

    ch = sorted([r for r in items if r.get("series") == "challenge"], key=key_ch)
    ex = sorted([r for r in items if r.get("series") != "challenge"], key=lambda r: r.get("created", ""))
    first, second = (ex, ch) if last == "challenge" else (ch, ex)
    return first + second


def mark_published(item: dict) -> None:
    s = load()
    s["last_published"] = item.get("series") or "explainer"
    s["days"].pop(item.get("lesson_id", ""), None)
    save(s)
