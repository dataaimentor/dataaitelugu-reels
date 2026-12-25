"""Curriculum Architect: designs a domain's full course, extends it when the
end is near, and proposes new domains when every domain has been taught."""

from __future__ import annotations

from . import curriculum as C
from . import llm, store
from .curriculum import need

SYSTEM = ("You are a principal engineer and curriculum designer. You design deep, practical, "
          "industry-grade courses that take learners from fundamentals to senior-level production work.")


def _check_course(min_modules: int, min_topics: int):
    def check(d: dict) -> None:
        mods = d.get("modules")
        for m in mods if isinstance(mods, list) else []:
            if not isinstance(m, dict):
                continue
            lv = str(m.get("level", "")).lower()
            m["level"] = next((x for x in ("foundation", "intermediate", "advanced", "expert") if x[:5] in lv), "intermediate")
            m["topics"] = [t if isinstance(t, dict) else {"title": str(t)} for t in (m.get("topics") or [])]
            for t in m["topics"]:
                t["title"] = str(t.get("title", "")).strip()[:80]
                t["goal"] = str(t.get("goal") or ("Apply " + t["title"] + " in a real project")).strip()
        need(isinstance(mods, list) and len(mods) >= min_modules, f"need at least {min_modules} modules")
        n = 0
        for m in mods:
            need(m.get("title") and m.get("level") in ("foundation", "intermediate", "advanced", "expert"),
                 "each module needs title and level foundation|intermediate|advanced|expert")
            need(isinstance(m.get("topics"), list) and len(m["topics"]) >= 3, f"module {m.get('title')} needs 3+ topics")
            for t in m["topics"]:
                need(t.get("title") and t.get("goal"), "each topic needs title and goal")

                n += 1
        need(n >= min_topics, f"need at least {min_topics} topics, got {n}")
    return check


def _ids(slug: str, modules: list[dict], start_m: int) -> list[dict]:
    out = []
    for i, m in enumerate(modules, start_m):
        mid = f"m{i:02d}"
        out.append({"id": mid, "title": m["title"].strip(), "level": m["level"],
                    "topics": [{"id": f"{mid}-t{j:02d}-{store.slugify(t['title'], 32)}", "title": t["title"].strip(),
                                "goal": t["goal"].strip()} for j, t in enumerate(m["topics"], 1)]})
    return out


def design_course(domain: dict, run) -> dict:
    prompt = f"""Design the complete course for the domain "{domain['title']}" for {domain['audience']}.
It is taught as daily 45-75 second Instagram Reels, two per day, so it must be very granular and run for
about a year. Order it strictly from first principles to expert production work.

Cover: core concepts, tools and their internals, hands-on code, real projects, client-level scenarios,
architecture trade-offs, cost and performance, debugging and ad-hoc production incidents, testing,
security, and interview-level depth. Avoid vendor marketing; teach transferable engineering.

Return JSON: {{"title": str, "summary": str, "modules": [{{"title": str, "level": "foundation|intermediate|advanced|expert",
"topics": [{{"title": str, "goal": "one sentence: what the learner can do after this topic"}}]}}]}}
Use 10-14 modules with 6-10 topics each."""
    data = llm.ask_json(prompt, _check_course(8, 60), system=SYSTEM, temperature=0.5)
    course = {"domain": domain["slug"], "title": data.get("title") or domain["title"], "audience": domain["audience"],
              "summary": data.get("summary", ""), "created": store.stamp(), "extensions": 0,
              "modules": _ids(domain["slug"], data["modules"], 1)}
    store.write_json(C.course_path(domain["slug"]), course)
    run.log(f"designed {domain['title']}: {len(course['modules'])} modules, {len(C.ordered_topics(course))} topics")
    run.output(C.course_path(domain["slug"]))
    return course


def extend_course(slug: str, run) -> dict:
    course = C.load_course(slug)
    covered = [t["title"] for t in C.ordered_topics(course)]
    prompt = f"""The course "{course['title']}" for {course['audience']} has been fully taught. Topics covered:
{chr(10).join('- ' + t for t in covered[-120:])}

Design the next season: 4-6 NEW advanced or expert modules that go deeper (production case studies,
scale, failure modes, new tools and patterns, system design, leadership-level trade-offs). No repeats.
Return JSON: {{"modules": [{{"title": str, "level": "advanced|expert", "topics": [{{"title": str, "goal": str}}]}}]}}
6-10 topics per module."""
    data = llm.ask_json(prompt, _check_course(4, 24), system=SYSTEM, temperature=0.6)
    seen = {t.lower() for t in covered}
    fresh = [m for m in data["modules"] if sum(t["title"].lower() not in seen for t in m["topics"]) >= 3]
    need(fresh, "extension repeated existing topics")
    course["modules"] += _ids(slug, fresh, len(course["modules"]) + 1)
    course["extensions"] = course.get("extensions", 0) + 1
    store.write_json(C.course_path(slug), course)
    run.log(f"extended {course['title']} with {len(fresh)} modules (season {course['extensions'] + 1})")
    return course


def propose_domain(run) -> dict:
    existing = [d["title"] for d in C.domains()]
    prompt = f"""Our Data and AI education channel has taught these domains: {', '.join(existing)}.
Propose ONE new domain that working data and AI engineers want next. Return JSON:
{{"slug": "kebab-case", "title": str, "audience": str}}"""

    def check(d):
        need(d.get("slug") and d.get("title") and d.get("audience"), "slug, title, audience required")
        need(d["title"] not in existing, "domain already exists")
    d = llm.ask_json(prompt, check, system=SYSTEM, temperature=0.8)
    d["slug"] = store.slugify(d["slug"])
    C.add_domain(d)
    run.log(f"added new domain {d['title']}")
    return d
