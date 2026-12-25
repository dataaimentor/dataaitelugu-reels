"""Flow Monitor: watches every stage of every run and raises what failed, was skipped or made junk.

Runs at the end of each Produce run (collect job) on that run's event log, and
keeps one GitHub issue per problem, updated in place and closed once the
problem has not been seen for `close_after_clean_runs` runs. This is what stops
silent failures such as the vision check being skipped on every reel for a
week, or zero illustrations drawn because the image model rejected a parameter.

Checks (no model calls):
  failed      an agent run ended in an error
  skipped     a lesson never reached a stage it should have (script, hook, art,
              render, qa), with no earlier failure to explain it
  qa_skipped  a QA check did not run (e.g. vision_review: no vision model answered)
  qa_rejects  one QA check rejected at least `reject_share` of the run's reels
  junk        a stage "succeeded" with an empty result: no illustrations drawn
              when some were planned, no design plate, no research facts for any
              lesson, a hook chosen without the A/B record
  provider    a model provider failed at least `provider_fail_share` of its calls
              (names the models that answered 404/410, i.e. retired)
  none        the run approved no reel at all
Weekly: a short Markdown digest (state/flow/digest-<week>.md) with tokens per
approved reel, approval rate, top problems and suggested config changes, for you
to apply by pull request. Nothing is changed automatically.
"""

from __future__ import annotations

import glob
import json
import re
import subprocess
from collections import Counter, defaultdict
from datetime import timedelta

from . import store
from .events import read_events

DEFAULTS = {"reject_share": 0.5, "provider_fail_share": 0.8, "provider_min_calls": 5,
            "close_after_clean_runs": 3, "label": "flow-monitor", "history_days": 35}
STAGES = ["scriptwriter", "hook_specialist", "art_director", "video_producer", "video_qa"]
BLOCKING = {"failed", "skipped", "qa_skipped", "none"}


def cfg() -> dict:
    return {**DEFAULTS, **store.config().get("flow_monitor", {})}


def flow_dir():
    return store.STATE / "flow"


def _p(key: str, title: str, detail: str, severity: str = "high", **extra) -> dict:
    return {"key": key, "title": title, "detail": detail, "severity": severity, **extra}


def analyse(events: list[dict], claimed: list[str], results: dict[str, dict]) -> dict:
    c = cfg()
    problems: list[dict] = []
    by_lesson: dict[str, dict[str, list[dict]]] = defaultdict(lambda: defaultdict(list))
    for e in events:
        by_lesson[e.get("subject", "")][e["agent"]].append(e)

    # failed agent runs
    fails = [e for e in events if e.get("status") == "failed"]
    for agent, grp in _group(fails, "agent").items():
        errs = Counter(re.sub(r"\d+", "N", (g.get("error") or "")[:120]) for g in grp)
        problems.append(_p(f"failed:{agent}", f"{agent} failed {len(grp)}x",
                           "; ".join(f"{n}x {err}" for err, n in errs.most_common(3))))

    # stages a lesson never reached (subjects are lesson titles)
    for lid in claimed:
        r = results.get(lid) or {}
        title = r.get("title") or lid
        ran = by_lesson.get(title, {})
        if not ran:
            continue  # job died before any agent ran: reported as failed/none below
        missing, failed_before = [], False
        for st in STAGES:
            recs = ran.get(st, [])
            if any(x.get("status") == "failed" for x in recs):
                failed_before = True
            if not recs and not failed_before:
                missing.append(st)
        if missing:
            problems.append(_p(f"skipped:{missing[0]}", f"{missing[0]} never ran for some lessons",
                               f"'{title}' skipped {', '.join(missing)} without an earlier failure", lesson=lid))

    # QA: skipped checks and checks rejecting most reels
    qa = [e for e in events if e["agent"] == "video_qa" and e.get("status") == "ok"]
    last_qa = {}
    for e in qa:
        last_qa[e.get("subject")] = e  # final QA decision per lesson
    skipped, rejected, total = Counter(), Counter(), len(last_qa)
    for e in last_qa.values():
        for ch in (e.get("decisions", {}).get("qa") or {}).get("checks", []):
            if ch.get("skipped"):
                skipped[ch["check"]] += 1
            elif not ch.get("ok") and not ch.get("advisory"):
                rejected[ch["check"]] += 1
    for check, n in skipped.items():
        problems.append(_p(f"qa_skipped:{check}", f"QA check {check} was skipped",
                           f"skipped on {n} of {total} reels: the reel was approved without it",
                           "high" if check == "vision_review" else "medium"))
    for check, n in rejected.items():
        if total and n / total >= c["reject_share"]:
            problems.append(_p(f"qa_rejects:{check}", f"QA check {check} rejects most reels",
                               f"rejected {n} of {total} reels in this run; check for a false alarm before more revisions burn tokens",
                               "medium"))

    # junk: stages that "worked" but produced nothing useful
    arts = [e for e in events if e["agent"] == "art_director" and e.get("status") == "ok"]
    planned = sum((e.get("decisions", {}).get("illustrations") or {}).get("planned", 0) for e in arts)
    made = sum((e.get("decisions", {}).get("illustrations") or {}).get("made", 0) for e in arts)
    if planned and made == 0:
        problems.append(_p("junk:no_illustrations", "No illustrations were drawn",
                           f"0 of {planned} planned images across {len(arts)} reels; check the image chain (Cloudflare FLUX/SDXL)"))
    if arts and store.config().get("design", {}).get("enabled") and \
            not any("design_plate" in e.get("decisions", {}) for e in arts):
        problems.append(_p("junk:no_design_plate", "No designed cover plates", "every cover fell back to the CSS design "
                           "(Inkscape missing or failing on the runner)", "medium"))
    res = [e for e in events if e["agent"] == "research_agent" and e.get("status") == "ok"]
    if res and not any(e.get("decisions", {}).get("facts") for e in res) and \
            not all(e.get("decisions", {}).get("skipped") for e in res):
        problems.append(_p("junk:no_research", "Research found no usable facts",
                           f"0 facts for {len(res)} lessons; sources unreachable or all rejected", "low"))
    hooks = [e for e in events if e["agent"] == "hook_specialist" and e.get("status") == "ok"]
    if hooks and not any("ab_test" in e.get("decisions", {}) for e in hooks):
        problems.append(_p("junk:no_ab_record", "Hooks chosen without the A/B record",
                           "the hook experiment can't learn from this run", "low"))

    # providers failing almost every call; retired models
    calls = [m for e in events for m in e.get("model_calls", [])]
    for prov, grp in _group(calls, "provider").items():
        bad = [m for m in grp if not m.get("ok")]
        if len(grp) >= c["provider_min_calls"] and len(bad) / len(grp) >= c["provider_fail_share"]:
            gone = sorted({m["model"] for m in bad if re.search(r"HTTP (404|410)", m.get("error", ""))})
            problems.append(_p(f"provider:{prov}", f"Model provider {prov} fails most calls",
                               f"{len(bad)} of {len(grp)} calls failed" + (f"; retired models: {', '.join(gone)}" if gone else ""),
                               "medium", retired=gone))

    approved = [lid for lid in claimed if (results.get(lid) or {}).get("approved")]
    if claimed and not approved:
        problems.append(_p("none:approved", "Run approved no reel", f"0 of {len(claimed)} lessons approved"))
    tokens = sum(int(m.get("tokens", 0)) for m in calls)
    stats = {"claimed": len(claimed), "approved": len(approved), "tokens": tokens,
             "tokens_per_approved": round(tokens / len(approved)) if approved else None,
             "agents": dict(Counter(e["agent"] for e in events)), "failed_runs": len(fails),
             "qa_reels": total, "model_calls": len(calls), "model_failures": sum(not m.get("ok") for m in calls)}
    return {"run_id": store.run_id(), "checked": store.stamp(), "stats": stats,
            "problems": sorted(problems, key=lambda p: ({"high": 0, "medium": 1, "low": 2}[p["severity"]], p["key"]))}


def _group(rows: list[dict], key: str) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        out[r.get(key, "?")].append(r)
    return out


def update_state(report: dict) -> dict:
    """Merge this run's problems into state/flow/problems.json; close the ones gone for N clean runs."""
    c = cfg()
    d = flow_dir()
    store.write_json(d / "report.json", report)
    with (d / "history.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"run_id": report["run_id"], "checked": report["checked"], "stats": report["stats"],
                             "problems": [p["key"] for p in report["problems"]]}) + "\n")
    _trim_history()
    state = store.read_json(d / "problems.json", {})
    seen = {p["key"] for p in report["problems"]}
    for p in report["problems"]:
        cur = state.get(p["key"], {"first_seen": report["checked"], "count": 0})
        cur.update(p, last_seen=report["checked"], count=cur["count"] + 1, clean_runs=0, status="open")
        state[p["key"]] = cur
    for key, cur in state.items():
        if key not in seen and cur.get("status") == "open":
            cur["clean_runs"] = cur.get("clean_runs", 0) + 1
            if cur["clean_runs"] >= c["close_after_clean_runs"]:
                cur["status"] = "resolved"
                cur["resolved"] = report["checked"]
    store.write_json(d / "problems.json", state)
    return state


def _trim_history() -> None:
    path = flow_dir() / "history.jsonl"
    oldest = (store.now() - timedelta(days=cfg()["history_days"])).strftime("%Y-%m-%d")
    rows = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    keep = [ln for ln in rows if json.loads(ln).get("checked", "") >= oldest]
    if len(keep) != len(rows):
        path.write_text("\n".join(keep) + "\n", encoding="utf-8")


def issue_title(p: dict) -> str:
    return f"[flow] {p['title']}"


def issue_body(p: dict) -> str:
    return (f"**{p['severity'].upper()}** · `{p['key']}`\n\n{p['detail']}\n\n"
            f"First seen {p['first_seen']}, last seen {p['last_seen']}, in {p['count']} run(s).\n\n"
            "_Kept up to date by the Flow Monitor (agents/flow_monitor.py); closed automatically after "
            f"{cfg()['close_after_clean_runs']} clean runs._")


def _gh(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["gh", *args], capture_output=True, text=True)


def sync_issues(state: dict, dry_run: bool = False) -> list[str]:
    """One issue per open problem, edited in place; close resolved ones. Returns actions taken."""
    label = cfg()["label"]
    actions = []
    if not dry_run:
        _gh("label", "create", label, "--color", "B60205", "--description", "Raised by the Flow Monitor")
    listed = _gh("issue", "list", "--label", label, "--state", "open", "--limit", "100", "--json", "number,title") \
        if not dry_run else None
    open_by_title = {i["title"]: i["number"] for i in json.loads(listed.stdout or "[]")} if listed and listed.returncode == 0 else {}
    for key, p in state.items():
        title = issue_title(p)
        num = open_by_title.get(title)
        if p.get("status") == "open":
            if num:
                actions.append(f"update #{num} {key}")
                if not dry_run:
                    _gh("issue", "edit", str(num), "--body", issue_body(p))
            elif p.get("severity") != "low" or p.get("count", 0) >= 3:  # low problems only once they persist
                actions.append(f"open {key}")
                if not dry_run:
                    _gh("issue", "create", "--title", title, "--label", label, "--body", issue_body(p))
        elif num:
            actions.append(f"close #{num} {key}")
            if not dry_run:
                _gh("issue", "close", str(num), "--comment", f"Not seen for {cfg()['close_after_clean_runs']} runs; closing.")
    return actions


def digest(days: int = 7) -> str:
    """Markdown summary of the last `days` days of runs, with suggested config changes."""
    path = flow_dir() / "history.jsonl"
    oldest = (store.now() - timedelta(days=days)).strftime("%Y-%m-%d")
    rows = [json.loads(ln) for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()] if path.exists() else []
    rows = [r for r in rows if r.get("checked", "") >= oldest]
    claimed = sum(r["stats"]["claimed"] for r in rows)
    approved = sum(r["stats"]["approved"] for r in rows)
    tokens = sum(r["stats"]["tokens"] for r in rows)
    top = Counter(k for r in rows for k in r["problems"]).most_common(6)
    state = store.read_json(flow_dir() / "problems.json", {})
    retired = sorted({m for p in state.values() if p.get("status") == "open" for m in p.get("retired", [])})
    lines = [f"# Flow digest, week of {store.now():%Y-%m-%d}", "",
             f"- Runs: {len(rows)}; lessons tried: {claimed}; approved: {approved}"
             + (f" ({approved / claimed:.0%})" if claimed else ""),
             f"- Tokens: {tokens:,}" + (f"; per approved reel: {tokens // approved:,}" if approved else ""), "",
             "## Most frequent problems"] + [f"- `{k}` in {n} run(s)" for k, n in top] + ["", "## Suggested changes"]
    sugg = []
    if retired:
        sugg.append(f"- Remove retired models from config/pipeline.json: {', '.join(retired)}")
    for k, n in top:
        if k.startswith("qa_rejects:") and n >= 3:
            sugg.append(f"- Review QA check `{k.split(':', 1)[1]}`: it rejected most reels in {n} runs")
        if k == "qa_skipped:vision_review":
            sugg.append("- Put a vision model that answers first in models.vision")
    lines += sugg or ["- None this week"]
    text = "\n".join(lines) + "\n"
    out = flow_dir() / f"digest-{store.now():%G-W%V}.md"
    out.write_text(text, encoding="utf-8")
    return text


def posting_problems() -> list[dict]:
    """Every QA-approved reel must end up live on Instagram. Flags each place one can fall through."""
    out = []
    retention = int(store.config()["buffer"].get("artifact_retention_days", 30))
    for p in sorted((store.STATE / "ready").glob("*.json")):
        r = store.read_json(p)
        age = store.now() - _ts(r.get("created"))
        if age > timedelta(days=retention - 3):
            out.append(_p(f"expiring:{r['lesson_id']}", f"Approved reel about to expire unposted: {r['title']}"[:90],
                          f"in the buffer for {age.days} days; its artifact is kept {retention} days. "
                          "Check that AUTO_PUBLISH is on and the publish slots run.", "high"))
    for p in sorted((store.STATE / "stranded").glob("*.json")):
        r = store.read_json(p)
        out.append(_p(f"stranded:{r['lesson_id']}", f"Approved reel could not be published: {r['title']}"[:90],
                      f"{r.get('why')} (at {r.get('stranded')}). The lesson went back to the backlog to be made again; "
                      f"delete state/stranded/{r['lesson_id']}.json once handled.", "high"))
    conf = store.read_json(store.STATE / "insights" / "post_confirmation.json", {})
    for lid in conf.get("missing", []):
        item = store.read_json(store.STATE / "posted" / f"{lid}.json", {})
        out.append(_p(f"unposted:{lid}", f"Posted reel not found on Instagram: {item.get('title', lid)}"[:90],
                      f"marked posted as {item.get('tag')} at {item.get('posted')} without a media id from Meta, and no "
                      "matching post appeared in the Instagram metrics within 26 hours. Check the publish run's log; "
                      "do not post it again until you know it is not live, or it may post twice.", "high"))
    return out


def _ts(s):
    from datetime import datetime, timezone
    try:
        return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return store.now()


def posting_audit(issues: bool = True) -> dict:
    """Full audit of the publish path; its own state file, so a problem closes as soon as it is gone."""
    probs = {p["key"]: p for p in posting_problems()}
    path = flow_dir() / "posting.json"
    state = store.read_json(path, {})
    now = store.stamp()
    for key, p in probs.items():
        cur = state.get(key, {"first_seen": now, "count": 0})
        cur.update(p, last_seen=now, count=cur["count"] + 1, status="open")
        state[key] = cur
    for key, cur in state.items():
        if key not in probs and cur.get("status") == "open":
            cur.update(status="resolved", resolved=now)
    store.write_json(path, state)
    acts = sync_issues(state, dry_run=not issues)
    print(f"posting audit: {len(probs)} problems; issues: {', '.join(acts) or 'no change'}")
    return {"problems": sorted(probs), "issues": acts}


def run(claimed: list[str], results_glob: str, events_glob: str, issues: bool = True) -> dict:
    from .events import agent
    results = {}
    for f in glob.glob(results_glob):
        r = store.read_json(f)
        results[r["lesson_id"]] = r
    events = [e for f in glob.glob(events_glob) for e in read_events(f)]
    with agent("flow_monitor", f"run {store.run_id()}") as mon:
        rep = analyse(events, claimed, results)
        state = update_state(rep)
        mon.decide("stats", rep["stats"])
        mon.decide("problems", [p["key"] for p in rep["problems"]])
        acts = sync_issues(state, dry_run=not issues)
        mon.decide("issues", acts)
        if store.now().weekday() == 6:  # Sunday: weekly digest
            digest()
        mon.log(f"{len(rep['problems'])} problems ({sum(p['severity'] == 'high' for p in rep['problems'])} high); "
                f"{rep['stats']['approved']}/{rep['stats']['claimed']} approved; issues: {', '.join(acts) or 'no change'}")
        return rep
