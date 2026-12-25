"""Topic Scout: the never-ending loop.

Keeps at least min_backlog_lessons planned for this month's domain. It asks the
Lesson Planner to expand the next topic, the Curriculum Architect to design or
extend the course, and to add a new domain when every domain is finished.
"""

from __future__ import annotations

from . import curriculum as C
from . import curriculum_architect, lesson_planner, store
from .events import agent


def ensure_backlog(min_lessons: int | None = None, max_expansions: int = 6) -> dict:
    cfg = store.config()
    min_lessons = min_lessons or cfg["buffer"]["min_backlog_lessons"]
    with agent("topic_scout", store.month_key()) as run:
        dom = C.domain_for_month()
        run.decide("domain_of_month", dom["title"])
        if not C.load_course(dom["slug"]):
            run.log(f"no course yet for {dom['title']} - calling Curriculum Architect")
            with agent("curriculum_architect", dom["title"]) as arch:
                curriculum_architect.design_course(dom, arch)
        expansions = 0
        while len(C.queue(dom["slug"])) < min_lessons and expansions < max_expansions:
            topic = C.next_unexpanded_topic(dom["slug"])
            if topic is None:
                run.log("course fully planned - asking Curriculum Architect for the next season")
                with agent("curriculum_architect", f"extend {dom['title']}") as arch:
                    curriculum_architect.extend_course(dom["slug"], arch)
                    if _all_domains_deep():
                        curriculum_architect.propose_domain(arch)
                continue
            with agent("lesson_planner", topic["title"]) as lp:
                lesson_planner.expand(dom["slug"], topic, lp)
            expansions += 1
        q = C.queue(dom["slug"])
        run.decide("backlog", len(q))
        run.decide("next_lessons", [l["title"] for l in q[:5]])
        run.log(f"{dom['title']}: {len(q)} lessons waiting (target {min_lessons})")
        return {"domain": dom, "queue": q}


def _all_domains_deep() -> bool:
    """True when every domain's course has been extended at least once."""
    for d in C.domains():
        c = C.load_course(d["slug"])
        if not c or c.get("extensions", 0) < 1:
            return False
    return True
