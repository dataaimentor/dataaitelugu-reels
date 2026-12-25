"""Lesson Planner: one topic -> subtopics -> reel-sized lessons (sub-subtopics).

Each lesson has a kind so the course mixes concepts with code, real projects,
client scenarios, hard problems and production incidents.
"""

from __future__ import annotations

from . import curriculum as C
from . import llm, store
from .curriculum import KINDS, need

SYSTEM = ("You are a senior data and AI engineer who mentors juniors. You break topics into small lessons, "
          "each teachable in under a minute, always grounded in real production work.")


def _text(v) -> str:
    if isinstance(v, list):
        v = "; ".join(str(x) for x in v)
    return str(v or "").strip()


def repair(d: dict) -> None:
    """Fix the small slips models make instead of throwing the whole plan away."""
    if isinstance(d, list):
        raise ValueError("return an object with a subtopics list, not a bare list")
    subs = d.get("subtopics") or d.get("sub_topics") or []
    fixed = []
    for s in subs if isinstance(subs, list) else []:
        if isinstance(s, str) or not isinstance(s, dict):
            continue
        lessons = []
        for l in s.get("lessons") or []:
            if isinstance(l, str):
                l = {"title": l}
            if not isinstance(l, dict) or not _text(l.get("title")):
                continue
            kind = _text(l.get("kind")).lower().replace(" ", "_").replace("-", "_")
            l["kind"] = kind if kind in KINDS else "concept"
            kp = l.get("key_points") or []
            kp = [_text(x) for x in (kp if isinstance(kp, list) else [kp]) if _text(x)]
            for extra in (_text(l.get("angle")), _text(l["title"]), "Where " + _text(l["title"]) + " breaks in production"):
                if len(kp) >= 2:
                    break
                if extra and extra not in kp:
                    kp.append(extra)
            l["key_points"] = kp[:5]
            l["title"] = _text(l["title"])[:90]
            if l["kind"] in ("client_scenario", "adhoc_incident", "complex_problem") and not _text(l.get("scenario")):
                l["scenario"] = _text(l.get("angle")) or "; ".join(l["key_points"])
            if l["kind"] in ("code_walkthrough", "real_project") and not _text(l.get("code_hint")):
                l["code_hint"] = "minimal example showing: " + l["key_points"][0]
            lessons.append(l)
        if lessons and _text(s.get("title")):
            fixed.append({"title": _text(s["title"]), "lessons": lessons[:5]})
    d["subtopics"] = fixed[:7]


def check(d: dict) -> None:
    repair(d)
    subs = d.get("subtopics")
    need(isinstance(subs, list) and 3 <= len(subs) <= 7, "3-7 subtopics required")
    kinds = set()
    for s in subs:
        need(s.get("title") and isinstance(s.get("lessons"), list) and 1 <= len(s["lessons"]) <= 5,
             "each subtopic needs a title and 2-5 lessons")
        for l in s["lessons"]:
            need(l.get("title") and len(l["title"]) <= 90, "lesson title required, max 90 chars")
            need(l.get("kind") in KINDS, f"lesson kind must be one of {KINDS}")
            need(isinstance(l.get("key_points"), list) and 2 <= len(l["key_points"]) <= 5, "2-5 key_points")
            if l["kind"] in ("client_scenario", "adhoc_incident", "complex_problem"):
                need(l.get("scenario"), f"{l['kind']} lesson needs a concrete scenario")
            if l["kind"] in ("code_walkthrough", "real_project"):
                need(l.get("code_hint"), f"{l['kind']} lesson needs code_hint")
            kinds.add(l["kind"])
    need(len(kinds) >= 3, "use at least 4 different lesson kinds across the topic")
    need(sum(len(s["lessons"]) for s in subs) >= 6, "plan at least 6 lessons for the topic")


def expand(domain_slug: str, topic: dict, run) -> dict:
    course = C.load_course(domain_slug)
    prompt = f"""Course: {course['title']} (for {course['audience']}).
Module: {topic['module_title']}
Topic: {topic['title']} - goal: {topic['goal']}

Break this topic into subtopics, and each subtopic into lessons (sub-subtopics). One lesson = one Reel
of 45-75 seconds, so each lesson teaches exactly one idea well.

Mix lesson kinds: {', '.join(KINDS)}.
- code_walkthrough / real_project: give code_hint (language + what the snippet shows, max 10 short lines).
- client_scenario: a realistic client requirement or constraint and how a senior engineer handles it.
- complex_problem: a hard design or performance problem with the reasoning to solve it.
- adhoc_incident: a production issue (symptom -> root cause -> fix -> prevention).
Every lesson needs 2-5 key_points that are specific and correct.

Return JSON: {{"subtopics": [{{"title": str, "lessons": [{{"title": str, "kind": str, "angle": "why this matters, one line",
"key_points": [str], "code_hint": str|null, "scenario": str|null}}]}}]}}"""
    data = llm.ask_json(prompt, check, system=SYSTEM, temperature=0.55)
    subs = []
    n = 0
    for i, s in enumerate(data["subtopics"], 1):
        lessons = []
        for l in s["lessons"]:
            n += 1
            lessons.append({"id": f"{domain_slug}--{topic['id']}--{n:02d}", "title": l["title"].strip(),
                            "kind": l["kind"], "angle": l.get("angle", ""), "key_points": l["key_points"],
                            "code_hint": l.get("code_hint"), "scenario": l.get("scenario")})
        subs.append({"id": f"s{i:02d}", "title": s["title"].strip(), "lessons": lessons})
    doc = {"topic_id": topic["id"], "title": topic["title"], "module_id": topic["module_id"],
           "created": store.stamp(), "subtopics": subs}
    store.write_json(C.topic_path(domain_slug, topic["id"]), doc)
    run.log(f"{topic['title']}: {len(subs)} subtopics, {n} lessons")
    run.output(C.topic_path(domain_slug, topic["id"]))
    return doc
