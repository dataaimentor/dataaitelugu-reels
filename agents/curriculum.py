"""Curriculum data model.

state/curriculum.json            month -> domain assignments
curriculum/<domain>/course.json  modules -> topics (Curriculum Architect)
curriculum/<domain>/topics/*.json topic -> subtopics -> lessons (Lesson Planner)
state/claims|ready|posted/<lesson_id>.json  one small file per lesson per stage,
so parallel workflows never edit the same file.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import store

KINDS = ["concept", "code_walkthrough", "real_project", "client_scenario", "complex_problem", "adhoc_incident"]
CLAIM_TTL = timedelta(hours=6)


def need(cond, msg: str) -> None:
    if not cond:
        raise ValueError(msg)


def state_file() -> Path:
    return store.STATE / "curriculum.json"


def domains() -> list[dict]:
    seed = store.read_json(store.CONFIG / "domains.json")["domains"]
    extra = store.read_json(state_file(), {"added_domains": []}).get("added_domains", [])
    return seed + extra


def domain_by_slug(slug: str) -> dict:
    for d in domains():
        if d["slug"] == slug:
            return d
    raise KeyError(slug)


def course_path(slug: str) -> Path:
    return store.CURRICULUM / slug / "course.json"


def topic_path(slug: str, topic_id: str) -> Path:
    return store.CURRICULUM / slug / "topics" / f"{topic_id}.json"


def load_course(slug: str) -> dict | None:
    p = course_path(slug)
    return store.read_json(p) if p.exists() else None


def ordered_topics(course: dict) -> list[dict]:
    out = []
    for m in course["modules"]:
        for t in m["topics"]:
            out.append({**t, "module_id": m["id"], "module_title": m["title"]})
    return out


def domain_for_month(key: str | None = None, assign: bool = True) -> dict:
    """The month's domain; the first call in a new month picks the next one in rotation."""
    key = key or store.month_key()
    st = store.read_json(state_file(), {"months": {}, "added_domains": []})
    if key in st["months"]:
        return domain_by_slug(st["months"][key])
    ds = domains()
    prev = sorted(st["months"].items())
    if prev:
        last = prev[-1][1]
        idx = next((i for i, d in enumerate(ds) if d["slug"] == last), -1)
        choice = ds[(idx + 1) % len(ds)]
    else:
        choice = ds[0]
    if assign:
        st["months"][key] = choice["slug"]
        store.write_json(state_file(), st)
    return choice


def add_domain(domain: dict) -> None:
    st = store.read_json(state_file(), {"months": {}, "added_domains": []})
    if all(d["slug"] != domain["slug"] for d in domains()):
        st.setdefault("added_domains", []).append(domain)
        store.write_json(state_file(), st)


def _stage(stage: str, lesson_id: str) -> Path:
    return store.STATE / stage / f"{lesson_id}.json"


INFRA_PARK = 8  # runs that crashed before QA (quota, runner) before a lesson is parked


def stage_of(lesson_id: str) -> str:
    if _stage("posted", lesson_id).exists():
        return "posted"
    if _stage("ready", lesson_id).exists():
        return "ready"
    claim = _stage("claims", lesson_id)
    if claim.exists():
        c = store.read_json(claim)
        at = datetime.strptime(c["at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        if store.now() - at < CLAIM_TTL:
            return "in_production"
        if c.get("failures", 0) >= 3 or c.get("infra_failures", 0) >= INFRA_PARK:
            return "parked"
    return "planned"


def lessons_of(slug: str) -> list[dict]:
    """Every planned lesson of a domain in teaching order."""
    course = load_course(slug)
    if not course:
        return []
    out = []
    for t in ordered_topics(course):
        p = topic_path(slug, t["id"])
        if not p.exists():
            continue
        tp = store.read_json(p)
        for s in tp["subtopics"]:
            for l in s["lessons"]:
                out.append({**l, "domain": slug, "topic_id": t["id"], "topic_title": t["title"],
                            "module_id": t["module_id"], "module_title": t["module_title"],
                            "subtopic_id": s["id"], "subtopic_title": s["title"]})
    return out


def queue(slug: str) -> list[dict]:
    return [l for l in lessons_of(slug) if stage_of(l["id"]) == "planned"]


def next_unexpanded_topic(slug: str) -> dict | None:
    course = load_course(slug)
    if not course:
        return None
    for t in ordered_topics(course):
        if not topic_path(slug, t["id"]).exists():
            return t
    return None


def position(lesson: dict) -> dict:
    """Lesson number within the domain, for the on-screen series label."""
    all_l = lessons_of(lesson["domain"])
    idx = next((i for i, l in enumerate(all_l) if l["id"] == lesson["id"]), 0)
    prev_l = all_l[idx - 1] if idx else None
    next_l = all_l[idx + 1] if idx + 1 < len(all_l) else None
    return {"number": idx + 1, "prev": prev_l and prev_l["title"], "next": next_l and next_l["title"]}


def claim(lesson_id: str) -> None:
    p = _stage("claims", lesson_id)
    old = store.read_json(p, {"failures": 0})
    store.write_json(p, {"lesson_id": lesson_id, "run_id": store.run_id(), "at": store.stamp(),
                         "failures": old.get("failures", 0), "infra_failures": old.get("infra_failures", 0)})


def release_claim(lesson_id: str, failed: bool, infra: bool = False) -> None:
    """Return a lesson to the backlog. A reel QA rejected counts toward parking after 3;
    a run that never produced a reel (model quota out, runner error) is not the lesson's
    fault and only parks it after INFRA_PARK such runs."""
    p = _stage("claims", lesson_id)
    if not p.exists():
        return
    c = store.read_json(p)
    if failed and infra:
        c["infra_failures"] = c.get("infra_failures", 0) + 1
        c["at"] = "2000-01-01T00:00:00Z"
        store.write_json(p, c)
    elif failed:
        c["failures"] = c.get("failures", 0) + 1
        c["at"] = "2000-01-01T00:00:00Z"  # expire now so it can be retried
        store.write_json(p, c)
    else:
        p.unlink()


def unpark() -> int:
    """Reset the failure counts of parked lessons so they go back into the queue."""
    n = 0
    for p in sorted((store.STATE / "claims").glob("*.json")):
        c = store.read_json(p)
        if stage_of(c.get("lesson_id", p.stem)) == "parked":
            c["failures"], c["infra_failures"] = 0, 0
            store.write_json(p, c)
            n += 1
    return n
