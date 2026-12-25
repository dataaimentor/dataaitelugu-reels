"""python -m agents.cli <command> - one command per workflow step.

Imports are lazy so light jobs (publish, audit) need no media libraries.
"""

from __future__ import annotations

import argparse
import json
import os
import sys


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="agents")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan")
    p.add_argument("--count", type=int)
    for name in ("script", "hook", "art", "render", "qa", "revise", "finalize"):
        s = sub.add_parser(name)
        s.add_argument("--lesson", required=True)
        s.add_argument("--no-tts", action="store_true")
        s.add_argument("--no-asr", action="store_true")
        s.add_argument("--no-vision", action="store_true")
    c = sub.add_parser("collect")
    c.add_argument("--claimed", default=os.environ.get("CLAIMED", "[]"), help="JSON list of lesson ids")
    c.add_argument("--results", default="dl/*/results/*.json")
    c.add_argument("--events", default="dl/*/events.jsonl")
    pb = sub.add_parser("publish")
    pb.add_argument("--dry-run", action="store_true")
    sub.add_parser("audit")
    cu = sub.add_parser("curriculum")
    cu.add_argument("--min", type=int)
    sub.add_parser("record-events")
    fl = sub.add_parser("flow", help="Flow Monitor: check this run's stages, update flow issues")
    fl.add_argument("--claimed", default=os.environ.get("CLAIMED", "[]"))
    fl.add_argument("--results", default="dl/*/results/*.json")
    fl.add_argument("--events", default="dl/*/events.jsonl")
    fl.add_argument("--no-issues", action="store_true")
    fl.add_argument("--digest", action="store_true", help="only write the weekly digest")
    fl.add_argument("--posting", action="store_true", help="audit the publish path: every approved reel must reach Instagram")
    sub.add_parser("engage", help="Engagement Analyst: pull metrics, score reels, update the hook A/B test")
    dm = sub.add_parser("dm", help="DM responder: send the free PDF to people who commented a reel's keyword")
    dm.add_argument("--dry-run", action="store_true")
    sub.add_parser("check-instagram", help="read-only check of the Meta token and Instagram account")
    sub.add_parser("unpark", help="give every parked lesson a fresh start (after fixing what made them fail)")
    m = sub.add_parser("memory", help="shared memory: recall, remember, stats, prune, backfill")
    m.add_argument("action", choices=["recall", "remember", "stats", "prune", "backfill"])
    m.add_argument("text", nargs="?", default="")
    m.add_argument("--kind", default="style_rule")
    m.add_argument("--kinds", default="", help="comma-separated kinds for recall")
    a = ap.parse_args(argv)

    from . import llm
    if os.environ.get("AGENT_LLM") == "fake":  # offline tests and dry runs
        from tests.fakes import fake
        llm.set_fake(fake)

    if a.cmd in ("plan", "script", "hook", "art", "render", "qa", "revise", "finalize"):
        from . import pipeline
        if a.cmd == "plan":
            pipeline.plan(a.count)
        elif a.cmd in ("script", "hook", "art"):
            getattr(pipeline, f"step_{a.cmd}")(a.lesson)
        elif a.cmd == "render":
            pipeline.step_render(a.lesson, use_tts=not a.no_tts)
        elif a.cmd == "qa":
            rep = pipeline.step_qa(a.lesson, use_asr=not a.no_asr, use_vision=not a.no_vision)
            print(json.dumps({"approved": rep["approved"], "feedback": rep["feedback"]}, indent=2))
        elif a.cmd == "revise":
            rep = pipeline.step_revise(a.lesson, not a.no_tts, not a.no_asr, not a.no_vision)
            if not rep["approved"]:
                print("QA still rejects after revisions:", rep["feedback"], file=sys.stderr)
        elif a.cmd == "finalize":
            r = pipeline.finalize(a.lesson)
            pipeline.gh_output(approved=str(r["approved"]).lower())
        return 0

    from . import supervisor
    if a.cmd == "collect":
        supervisor.collect(json.loads(a.claimed), a.results, a.events)
    elif a.cmd == "publish":
        from . import publisher
        try:
            publisher.publish(a.dry_run)
        finally:
            supervisor.record_events()
            supervisor.audit()
    elif a.cmd == "audit":
        h = supervisor.audit()
        out = os.environ.get("GITHUB_OUTPUT")
        if out:
            with open(out, "a") as fh:
                fh.write(f"level={h['level']}\nready={h['ready']}\n")
    elif a.cmd == "curriculum":
        from . import topic_scout
        try:
            topic_scout.ensure_backlog(a.min)
        finally:
            supervisor.record_events()
            supervisor.audit()
    elif a.cmd == "dm":
        from . import dm_responder
        try:
            print(json.dumps(dm_responder.run(a.dry_run), indent=2))
        finally:
            supervisor.record_events()
    elif a.cmd == "check-instagram":
        from . import publisher
        publisher.check_instagram()
    elif a.cmd == "engage":
        from . import engagement
        try:
            engagement.run_daily()
        finally:
            supervisor.record_events()
    elif a.cmd == "flow":
        from . import flow_monitor
        if a.digest:
            print(flow_monitor.digest())
        elif a.posting:
            flow_monitor.posting_audit(issues=not a.no_issues)
        else:
            try:
                flow_monitor.run(json.loads(a.claimed), a.results, a.events, issues=not a.no_issues)
            finally:
                supervisor.record_events()
    elif a.cmd == "record-events":
        supervisor.record_events()
    elif a.cmd == "memory":
        from . import memory
        if a.action == "recall":
            for r in memory.recall(a.text, [k for k in a.kinds.split(",") if k] or None):
                print(f"[{r['kind']}] {r['text']}")
        elif a.action == "remember":
            print(json.dumps(memory.remember(a.kind, a.text, agent="human", pending=False), indent=2))
        elif a.action == "prune":
            print(f"removed {memory.prune()} expired records")
        elif a.action == "backfill":
            print(f"remembered {memory.backfill_taught()} posted reels")
        print(json.dumps(memory.stats()))
    elif a.cmd == "unpark":
        from . import curriculum
        print(f"unparked {curriculum.unpark()} lessons")
    return 0


if __name__ == "__main__":
    sys.exit(main())
