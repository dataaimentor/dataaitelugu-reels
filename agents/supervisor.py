"""Supervisor: collects a production run, keeps agent status for the dashboard,
and audits pipeline health end to end."""

from __future__ import annotations

import glob
from datetime import timedelta
from pathlib import Path

from . import curriculum as C
from . import budget, lead_magnet, memory, series, store
from .events import REGISTRY, agent, read_events

KEEP = 12


def _merge_agent_files(records: list[dict]) -> None:
    by = {}
    for r in records:
        by.setdefault(r["agent"], []).append(r)
    for aid, recs in by.items():
        path = store.STATE / "agents" / f"{aid}.json"
        cur = store.read_json(path, {"agent": aid, "runs": 0, "failures": 0, "recent": []})
        recs.sort(key=lambda r: r["started"])
        for r in recs:
            cur["runs"] += 1
            cur["failures"] += r["status"] == "failed"
            slim = {k: r.get(k) for k in ("subject", "status", "started", "finished", "seconds", "run_id", "error")}
            slim["log"] = r["log"][-6:]
            slim["decisions"] = r["decisions"]
            slim["models"] = sorted({f"{m['provider']}:{m['model']}" for m in r["model_calls"] if m["ok"]})
            slim["model_failures"] = sum(not m["ok"] for m in r["model_calls"])
            cur["recent"] = ([slim] + cur["recent"])[:KEEP]
        cur["last"] = cur["recent"][0]
        meta = next(a for a in REGISTRY if a["id"] == aid)
        cur.update(name=meta["name"], role=meta["role"], color=meta["color"], updated=store.stamp())
        store.write_json(path, cur)


def record_events(pattern: str = "") -> int:
    files = glob.glob(pattern) if pattern else [str(store.OUT / "events.jsonl")]
    records = [r for f in files for r in read_events(f)]
    if records:
        _merge_agent_files(records)
        tokens, requests = budget.tokens_in_events(records)
        if requests:
            budget.record_day(tokens, requests)  # feeds tomorrow's plan: see budget.reels_that_fit
    return len(records)


def collect(claimed: list[str], results_glob: str, events_glob: str, memory_glob: str = "dl/*/memory/pending.jsonl") -> dict:
    results = {}
    for f in glob.glob(results_glob):
        r = store.read_json(f)
        results[r["lesson_id"]] = r
    with agent("supervisor", "collect") as run:
        dh, hh = store.read_json(store.STATE / "design_history.json", []), store.read_json(store.STATE / "hook_history.json", [])
        made, failed = [], []
        for lid in claimed:
            r = results.get(lid)
            if r and r.get("approved"):
                # Register the per-reel keyword and land its PDF in docs/ so
                # commit_state.sh publishes it to GitHub Pages with the
                # buffer state, before the reel is ever published. The
                # keyword is already baked into the spoken CTA + caption, so
                # it is never renamed here on a parallel-batch collision
                # (allow_rename=False). PDF landing/generation is attempted
                # regardless of the registry outcome, and regenerated here
                # if the artifact copy is missing/corrupt; failures are loud
                # warnings, and the publisher re-verifies (with a generic
                # catalog fallback) before the caption promises anything.
                offer = r.get("lead_magnet") or {}
                if offer.get("keyword") and offer.get("specific") is not False:
                    lesson = {"title": r["title"], "id": lid, "domain": r.get("domain")}
                    try:
                        offer = lead_magnet.register_offer(
                            offer, lesson, store.STATE, allow_rename=False)
                    except Exception as exc:  # noqa: BLE001 - buffer the reel regardless
                        print(f"::warning::lead-magnet registry write for {lid} "
                              f"failed ({type(exc).__name__}: {exc})")
                    try:
                        dest = store.ROOT / "docs" / offer["pdf"]
                        if not lead_magnet.pdf_is_valid(dest):
                            for src in glob.glob(f"dl/*/results/{offer['pdf']}"):
                                dest.parent.mkdir(parents=True, exist_ok=True)
                                dest.write_bytes(Path(src).read_bytes())
                                break
                        _path, offer["pages"] = lead_magnet.ensure_reel_pdf(
                            store.ROOT, lesson, offer)
                    except Exception as exc:  # noqa: BLE001 - publisher is the final gate
                        print(f"::warning::per-reel PDF for {lid} ({offer.get('pdf')}) "
                              f"not landed in docs/ ({type(exc).__name__}: {exc}); "
                              "publisher will regenerate or fall back to catalog")
                store.write_json(store.STATE / "ready" / f"{lid}.json", {
                    k: r[k] for k in ("lesson_id", "title", "domain", "run_id", "artifact", "sha256",
                                      "series_label", "hook", "caption_preview")} | {"created": r["finished"], "meta": r.get("meta") or {},
                                      "series": r.get("series", "explainer"), "day": r.get("day"),
                                      "season": r.get("season"), "voice_engine": r.get("voice_engine"),
                                      "pillar": r.get("pillar", "concept_everyday"),
                                      **({"lead_magnet": offer} if offer.get("keyword") else {})})
                dh.append({**r["fingerprint"], "lesson_id": lid, "at": r["finished"],
                           **({"template": r["meta"]["template"]} if (r.get("meta") or {}).get("template") else {})})
                hh.append({"spoken": r["hook"]["spoken"], "pattern": r["hook"].get("pattern"),
                           "cover_style": r["hook"].get("cover_style"), "lesson_id": lid})
                C.release_claim(lid, failed=False)
                made.append(r["title"])
            else:
                # no result file: the job died before QA (model quota, runner) - not the lesson's fault
                C.release_claim(lid, failed=True, infra=r is None)
                series.release(lid)  # its Day N goes back to the pool for the next challenge reel
                failed.append(r["title"] if r else lid)
        store.write_json(store.STATE / "design_history.json", dh[-60:])
        store.write_json(store.STATE / "hook_history.json", hh[-80:])
        run.decide("approved", made)
        run.decide("rejected_or_failed", failed)
        run.log(f"{len(made)} reels approved into the buffer, {len(failed)} sent back to the backlog")
        new, gone = memory.merge_pending(memory_glob), memory.prune()
        run.decide("memory", {"new": new, "expired": gone, **memory.stats()})
        if new or gone:
            run.log(f"shared memory: {new} new records, {gone} expired")
    n = record_events(events_glob)
    store.write_json(store.STATE / "last_run.json", {
        "workflow": "produce", "run_id": store.run_id(), "finished": store.stamp(),
        "approved": made, "failed": failed, "events": n})
    audit()
    return {"approved": made, "failed": failed}


def audit() -> dict:
    cfg = store.config()
    dom = C.domain_for_month(assign=False)
    ready = sorted((store.read_json(p) for p in (store.STATE / "ready").glob("*.json")), key=lambda r: r["created"])
    q = C.queue(dom["slug"]) if C.load_course(dom["slug"]) else []
    all_lessons = C.lessons_of(dom["slug"])
    posted = [l for l in all_lessons if C.stage_of(l["id"]) == "posted"]
    parked = [l["title"] for l in all_lessons if C.stage_of(l["id"]) == "parked"]
    per_day = cfg["schedule"]["posts_per_day"]
    runway_days = round(len(ready) / per_day, 1)
    agents = {}
    for a in REGISTRY:
        f = store.read_json(store.STATE / "agents" / f"{a['id']}.json", {})
        last = f.get("last") or {}
        agents[a["id"]] = {"status": last.get("status", "never"), "at": last.get("finished")}
    recent_fail = [k for k, v in agents.items() if v["status"] == "failed"]
    problems = []
    if runway_days < 1:
        problems.append(f"only {len(ready)} approved reels ready ({runway_days} days)")
    if q and len(q) < cfg["buffer"]["min_backlog_lessons"] // 2:
        problems.append(f"backlog low: {len(q)} lessons")
    if recent_fail:
        problems.append("last run failed for: " + ", ".join(recent_fail))
    if parked:
        problems.append(f"{len(parked)} lessons parked after 3 failed attempts")
    level = "red" if runway_days < 0.5 or len(recent_fail) > 1 else ("amber" if problems else "green")
    health = {"checked": store.stamp(), "level": level, "problems": problems,
              "domain_of_month": dom["title"], "month": store.month_key(),
              "ready": len(ready), "runway_days": runway_days, "backlog": len(q),
              "course_progress": {"posted": len(posted), "planned_lessons": len(all_lessons)},
              "next_up": [r["title"] for r in ready[:4]], "parked": parked[:10], "agents": agents}
    store.write_json(store.STATE / "health.json", health)
    print(f"health {level}: " + ("; ".join(problems) or "all good"))
    return health
