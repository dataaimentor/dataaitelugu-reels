"""Engagement Analyst: turns Instagram results into what the pipeline makes next.

Daily, before Produce:
  1. fetch     per-reel metrics for @dataaimentor (Windsor AI REST API, or the
               Instagram Graph API as fallback); each day's pull is saved to
               state/insights/metrics/<date>.json so history outlives Windsor's
               30-day free window
  2. join      match every reel to what the pipeline knows about it
               (state/posted: lesson, hook pattern, cover style, script format,
               critique arm) by the caption's first line (= the cover title)
  3. score     per reel: 3-second retention, watch time and engagement per reach;
               per hook pattern, cover style, format and module: averages shrunk
               toward the channel mean until a group has `shrink_k` reels
  4. feed      state/insights/{hook,format,topic}_scores.json, the hook A/B
               experiment (state/insights/experiments.json) and short
               audience_insight / hook_result records in shared memory

Hook A/B testing (choose_hook): Instagram can't show two openings of one reel,
so the test runs across reels as a multi-armed bandit. Each hook pattern and
cover style is an arm. For every reel, `explore_share` of the time the Hook
Specialist must use the least-tried arm among its candidates; otherwise each
candidate gets a Thompson-sampled bonus from its arm's 3-second retention.
The arm is recorded with the reel, so its results flow back here and the arm
that keeps viewers past 3 seconds wins more slots. No model tokens are used.
"""

from __future__ import annotations

import html
import json
import os
import random
import re
import urllib.error
import urllib.parse
import urllib.request
import zlib
from datetime import datetime, timedelta, timezone

from . import memory, store

DEFAULTS = {
    "source_order": ["windsor", "graph", "snapshot"],
    "windsor_account": "17841476956181310",
    "min_age_hours": 48,
    "confirm_hours": 26,
    "keep_days": 120,
    "shrink_k": 5,
    "explore_share": 0.3,
    "bandit_weight": 4.0,
    "prior_views": 50,
    "weights": {"retention": 0.5, "watch": 0.2, "engagement": 0.3},
    "engagement_weights": {"saves": 3, "shares": 3, "reposts": 3, "comments": 2, "likes": 1},
}
# No media_reposts: with an Instagram Login connection the Insights Media API
# rejects the whole request ("does not support the metrics: reposts"); reposts
# need a Facebook Login connection. normalise() keeps reposts=None when absent.
WINDSOR_FIELDS = ["media_id", "timestamp", "media_type", "media_caption", "media_reach", "media_views",
                  "media_like_count", "media_comments_count", "media_saved", "media_shares",
                  "media_reel_avg_watch_time", "media_reel_skip_rate"]
GRAPH = "https://graph.instagram.com/v23.0"


def cfg() -> dict:
    c = {**DEFAULTS, **store.config().get("engagement", {})}
    c["weights"] = {**DEFAULTS["weights"], **c.get("weights", {})}
    c["engagement_weights"] = {**DEFAULTS["engagement_weights"], **c.get("engagement_weights", {})}
    return c


def insights_dir():
    return store.STATE / "insights"


# --- 1. fetch ----------------------------------------------------------------

def _num(v):
    try:
        return None if v in (None, "") else float(v)
    except (TypeError, ValueError):
        return None


def first_line(caption: str | None) -> str:
    text = html.unescape(caption or "").strip()
    return text.splitlines()[0].strip() if text else ""


def normalise(row: dict) -> dict:
    """One reel's metrics in a source-independent shape."""
    g = row.get
    skip = _num(g("media_reel_skip_rate", g("reels_skip_rate")))
    if skip is not None and skip > 1:
        skip /= 100  # some sources send a percentage
    return {"id": str(g("media_id", g("id", ""))), "ts": g("timestamp", ""),
            "type": str(g("media_type", "")).upper().replace("REEL", "REELS").replace("REELSS", "REELS"),
            "first_line": first_line(g("media_caption", g("caption"))),
            "reach": _num(g("media_reach", g("reach"))), "views": _num(g("media_views", g("views"))),
            "likes": _num(g("media_like_count", g("like_count"))),
            "comments": _num(g("media_comments_count", g("comments_count"))),
            "saves": _num(g("media_saved", g("saved"))), "shares": _num(g("media_shares", g("shares"))),
            "reposts": _num(g("media_reposts", g("reposts"))),
            "avg_watch_ms": _num(g("media_reel_avg_watch_time", g("ig_reels_avg_watch_time"))),
            "skip_rate": skip}


def _get_json(url: str, timeout: int = 60) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "dataaimentor-agents"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as exc:
        # Include the response body: Windsor/Graph explain a 400 there (bad field,
        # unconnected account, invalid key), and without it the daily log only
        # says "HTTP Error 400". Redact any credential echoed back.
        body = exc.read().decode("utf-8", "replace")[:400]
        for secret in (os.environ.get("WINDSOR_API_KEY"), os.environ.get("IG_ACCESS_TOKEN")):
            if secret:
                body = body.replace(secret, "<redacted>")
        raise RuntimeError(f"HTTP {exc.code}: {body}") from exc


def fetch_windsor(days: int = 30) -> list[dict]:
    key = os.environ.get("WINDSOR_API_KEY")
    if not key:
        return []
    q = {"api_key": key, "date_preset": f"last_{days}dT", "fields": ",".join(WINDSOR_FIELDS)}
    acct = str(cfg().get("windsor_account") or "").removeprefix("instagram__")
    if acct:
        # Bare account ID: the "<connector>__<id>" form is only for Windsor's
        # /all endpoint. On /instagram it matches no connected account and
        # Windsor answers 400, which silently left us on stale snapshots.
        q["select_accounts"] = acct
    data = _get_json("https://connectors.windsor.ai/instagram?" + urllib.parse.urlencode(q))
    return [normalise(r) for r in data.get("data", []) if r.get("media_id")]


def fetch_graph(limit: int = 50) -> list[dict]:
    tok, uid = os.environ.get("IG_ACCESS_TOKEN"), os.environ.get("IG_USER_ID")
    if not (tok and uid):
        return []
    media = _get_json(f"{GRAPH}/{uid}/media?" + urllib.parse.urlencode(
        {"fields": "id,caption,timestamp,media_type,media_product_type,like_count,comments_count",
         "limit": limit, "access_token": tok})).get("data", [])
    rows = []
    for m in media:
        row = dict(m)
        if m.get("media_product_type") == "REELS" or m.get("media_type") == "VIDEO":
            row["media_type"] = "REELS"
            metrics = "reach,views,saved,shares,ig_reels_avg_watch_time,reels_skip_rate"  # no reposts: unsupported via Instagram Login
            try:
                ins = _get_json(f"{GRAPH}/{m['id']}/insights?" + urllib.parse.urlencode(
                    {"metric": metrics, "access_token": tok})).get("data", [])
                row.update({i["name"]: (i.get("values") or [{}])[0].get("value") for i in ins})
            except Exception as exc:  # noqa: BLE001 - one reel's insights failing must not stop the rest
                print(f"[engagement] insights for {m['id']} failed: {str(exc)[:120]}")
        rows.append(normalise(row))
    return rows


def save_snapshot(rows: list[dict], source: str) -> None:
    d = insights_dir() / "metrics"
    store.write_json(d / f"{store.now():%Y-%m-%d}.json", {"pulled": store.stamp(), "source": source, "rows": rows})
    oldest = (store.now() - timedelta(days=int(cfg()["keep_days"]))).strftime("%Y-%m-%d")
    for p in d.glob("*.json"):
        if p.stem < oldest:
            p.unlink()


def load_metrics() -> dict[str, dict]:
    """Latest metrics per media id across every saved snapshot."""
    out: dict[str, dict] = {}
    for p in sorted((insights_dir() / "metrics").glob("*.json")):
        snap = store.read_json(p, {})
        for r in snap.get("rows", []):
            out[r["id"]] = {**out.get(r["id"], {}), **{k: v for k, v in r.items() if v is not None}}
    return out


def fetch(run=None) -> str:
    log = run.log if run else print
    for source in cfg()["source_order"]:
        if source == "snapshot":
            log("no live source answered; scoring from saved snapshots")
            return "snapshot"
        try:
            rows = fetch_windsor() if source == "windsor" else fetch_graph()
        except Exception as exc:  # noqa: BLE001 - fall through to the next source
            log(f"{source} failed: {type(exc).__name__}: {str(exc)[:160]}")
            continue
        if rows:
            save_snapshot(rows, source)
            log(f"{source}: {len(rows)} posts")
            return source
        log(f"{source}: not configured or returned nothing")
    return "snapshot"


# --- 2. join -----------------------------------------------------------------

def _key(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", html.unescape(str(text)).lower()).strip()


def fmt_of(row: dict) -> str:
    """Format of a post the pipeline did not make, from its caption."""
    line = row.get("first_line", "")
    if row.get("type") == "CAROUSEL_ALBUM":
        return "carousel"
    if line.startswith("💬") or "comment '" in line.lower():
        return "comment_keyword_pdf"
    if line.endswith("⚡"):
        return "master_explainer"
    if re.search(r"\(20\d\d\)$", line):
        return "roadmap_guide"
    return "other"


def _parse_ts(s: str):
    for f in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%SZ"):
        try:
            d = datetime.strptime(s, f)
            return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
        except (TypeError, ValueError):
            continue
    return None


def join() -> list[dict]:
    posted = [store.read_json(p) for p in (store.STATE / "posted").glob("*.json")]
    by_title = {_key((p.get("hook") or {}).get("cover_title", "")): p for p in posted if (p.get("hook") or {}).get("cover_title")}
    reels = []
    for r in load_metrics().values():
        if r.get("type") not in ("REELS", "VIDEO"):
            continue
        p = by_title.get(_key(r.get("first_line", "")))
        if p is None:  # Zapier posts a few minutes after the release
            ts = _parse_ts(r.get("ts", ""))
            for cand in posted:
                pt = _parse_ts(cand.get("posted", ""))
                if ts and pt and timedelta(0) <= ts - pt <= timedelta(hours=3):
                    p = cand
                    break
        hook, meta = (p or {}).get("hook") or {}, (p or {}).get("meta") or {}
        reels.append({**r, "pipeline": p is not None, "lesson_id": (p or {}).get("lesson_id"),
                      "title": (p or {}).get("title") or r.get("first_line"),
                      "format": "agent_lesson" if p else fmt_of(r),
                      "script_format": meta.get("format"), "critique": meta.get("critique"),
                      "template": meta.get("template"),
                      "module": (p or {}).get("lesson_id", "").split("--")[1].split("-t")[0] if p else None,
                      "hook_pattern": hook.get("pattern"), "cover_style": hook.get("cover_style"),
                      "ab": hook.get("ab")})
    return reels


# --- 3. score ----------------------------------------------------------------

def reel_score(r: dict) -> dict:
    c = cfg()
    reach = max(1.0, r.get("reach") or r.get("views") or 1)
    ew = c["engagement_weights"]
    eng = sum(ew[k] * (r.get(k) or 0) for k in ew) / reach
    retention = None if r.get("skip_rate") is None else 1 - r["skip_rate"]
    watch = None if r.get("avg_watch_ms") is None else r["avg_watch_ms"] / 1000
    w = c["weights"]
    parts = [(w["engagement"], min(1.0, eng * 10))]
    if retention is not None:
        parts.append((w["retention"], min(1.0, retention / 0.4)))  # 40% past 3s counts as excellent
    if watch is not None:
        parts.append((w["watch"], min(1.0, watch / 10)))
    total = sum(p[0] for p in parts)
    return {"engagement": round(eng, 4), "retention": None if retention is None else round(retention, 4),
            "watch_s": None if watch is None else round(watch, 2),
            "score": round(sum(a * b for a, b in parts) / total, 4)}


def _old_enough(r: dict) -> bool:
    ts = _parse_ts(r.get("ts", ""))
    return ts is None or store.now() - ts >= timedelta(hours=int(cfg()["min_age_hours"]))


def group(reels: list[dict], dim: str, metric: str = "score") -> dict:
    vals = [r[metric] for r in reels if r.get(metric) is not None]
    mean = sum(vals) / len(vals) if vals else 0
    k = cfg()["shrink_k"]
    out: dict[str, dict] = {}
    for r in reels:
        g, v = r.get(dim), r.get(metric)
        if g is None or v is None:
            continue
        e = out.setdefault(str(g), {"n": 0, "sum": 0.0, "views": 0.0})
        e["n"] += 1
        e["sum"] += v
        e["views"] += r.get("views") or 0
    for g, e in out.items():
        e["mean"] = round(e["sum"] / e["n"], 4)
        e["shrunk"] = round((e["sum"] + k * mean) / (e["n"] + k), 4)
        del e["sum"]
    return {"channel_mean": round(mean, 4), "groups": dict(sorted(out.items(), key=lambda x: -x[1]["shrunk"]))}


def analyse(run=None) -> dict:
    reels = [r | reel_score(r) for r in join()]
    scored = [r for r in reels if _old_enough(r)]
    agent = [r for r in scored if r["pipeline"]]
    hooks = {"pattern": group(agent, "hook_pattern", "retention"), "cover_style": group(agent, "cover_style", "retention"),
             "pattern_score": group(agent, "hook_pattern"), "reels": len(agent)}
    formats = {"by_format": group(scored, "format"), "retention_by_format": group(scored, "format", "retention"),
               "by_script_format": group(agent, "script_format"), "by_critique": group(agent, "critique"),
               "by_template": group(agent, "template")}
    topics = {"by_module": group(agent, "module"), "note": "Ranked once each module has 5+ reels; shrunk toward the channel mean until then."}
    d = insights_dir()
    stamp = store.stamp()
    store.write_json(d / "hook_scores.json", {"updated": stamp, **hooks})
    store.write_json(d / "format_scores.json", {"updated": stamp, **formats})
    store.write_json(d / "topic_scores.json", {"updated": stamp, **topics})
    store.write_json(d / "reels.json", {"updated": stamp, "reels": sorted(
        [{k: r.get(k) for k in ("id", "ts", "title", "format", "pipeline", "lesson_id", "hook_pattern", "cover_style",
                                "critique", "views", "reach", "saves", "shares", "retention", "watch_s", "engagement", "score")}
         for r in reels], key=lambda r: r.get("ts") or "", reverse=True)})
    update_experiments(agent)
    insights = write_insights(scored, agent, formats, hooks)
    if run:
        run.decide("scored", {"reels": len(scored), "pipeline_reels": len(agent), "too_new": len(reels) - len(scored)})
        run.decide("top_formats", list(formats["by_format"]["groups"])[:3])
        run.decide("insights", insights)
    return {"reels": len(reels), "scored": len(scored), "pipeline": len(agent), "insights": insights}


def write_insights(scored: list[dict], agent: list[dict], formats: dict, hooks: dict) -> list[str]:
    """Short, factual audience lessons for shared memory (deterministic, no model call)."""
    out = []
    ret = formats["retention_by_format"]
    g = {k: v for k, v in ret["groups"].items() if v["n"] >= 2 and k != "other"}
    if len(g) >= 2 and ret["channel_mean"]:
        best, worst = next(iter(g.items())), list(g.items())[-1]
        out.append(f"{best[0].replace('_', ' ')} reels keep {best[1]['mean']:.0%} of viewers past 3 seconds "
                   f"({best[1]['n']} reels) vs {worst[1]['mean']:.0%} for {worst[0].replace('_', ' ')}; "
                   f"channel average {ret['channel_mean']:.0%}.")
    sc = {k: v for k, v in formats["by_format"]["groups"].items() if v["n"] >= 2 and k != "other"}
    if sc:
        b = next(iter(sc.items()))
        out.append(f"Best format by saves, shares and watch time: {b[0].replace('_', ' ')} (score {b[1]['shrunk']:.2f}, {b[1]['n']} reels).")
    top = sorted([r for r in scored if r.get("retention") is not None and r.get("first_line")],
                 key=lambda r: -r["retention"])[:2]
    for r in top:
        out.append(f"Strong opening: '{r['first_line']}' kept {r['retention']:.0%} past 3s, {r.get('watch_s') or 0:.1f}s average watch.")
    pg = hooks["pattern"]["groups"]
    if pg:
        b = next(iter(pg.items()))
        out.append(f"Hook pattern {b[0]} leads the hook test: {b[1]['mean']:.0%} past 3s over {b[1]['n']} reels "
                   f"(pipeline average {hooks['pattern']['channel_mean']:.0%}).")
    for text in out:
        memory.remember("audience_insight", text, agent="engagement_analyst", pending=False)
    for r in agent:
        if r.get("retention") is not None:
            memory.remember("hook_result", f"Hook [{r.get('hook_pattern')}/{r.get('cover_style')}] '{r['first_line']}' "
                            f"kept {r['retention']:.0%} past 3s, {r['views'] or 0:.0f} views, {r.get('saves') or 0:.0f} saves.",
                            agent="engagement_analyst", subject=r.get("title", ""), pending=False)
    return out


# --- 4. hook A/B experiment ---------------------------------------------------

def _exp_path():
    return insights_dir() / "experiments.json"


def update_experiments(agent: list[dict]) -> dict:
    """Pool retention per arm (hook pattern, cover style) as Beta counts."""
    m = cfg()["prior_views"]
    exp = {"updated": store.stamp(), "metric": "3-second retention",
           "how": "Thompson sampling across reels; explore_share of reels use the least-tried arm", "arms": {}}
    for dim in ("pattern", "cover_style"):
        arms: dict[str, dict] = {}
        for r in agent:
            arm = r.get("hook_pattern" if dim == "pattern" else "cover_style")
            if not arm or r.get("retention") is None:
                continue
            views = min(float(r.get("views") or m), 500)
            a = arms.setdefault(arm, {"reels": 0, "kept": 0.0, "skipped": 0.0})
            a["reels"] += 1
            a["kept"] += r["retention"] * views
            a["skipped"] += (1 - r["retention"]) * views
        for a in arms.values():
            a["retention"] = round(a["kept"] / max(1, a["kept"] + a["skipped"]), 4)
            a["kept"], a["skipped"] = round(a["kept"], 1), round(a["skipped"], 1)
        leader = max(arms.items(), key=lambda x: x[1]["retention"])[0] if arms else None
        exp["arms"][dim] = {"arms": arms, "leader": leader}
    store.write_json(_exp_path(), exp)
    return exp


def choose_hook(ranked: list[tuple[float, float, dict]], seed: str) -> tuple[tuple[float, float, dict], dict]:
    """Pick one hook from (adjusted_score, similarity, hook) candidates using the A/B experiment."""
    c = cfg()
    exp = store.read_json(_exp_path(), {}).get("arms", {})
    rng = random.Random(zlib.crc32(seed.encode()))
    pat, cov = exp.get("pattern", {}).get("arms", {}), exp.get("cover_style", {}).get("arms", {})

    def trials(h):
        return pat.get(h["pattern"], {}).get("reels", 0) + cov.get(h["cover"]["style"], {}).get("reels", 0)

    def theta(arms, name):
        a = arms.get(name, {})
        # prior: about 12% kept past 3s (channel history), worth about 2 reels of evidence;
        # views are halved because viewers of one reel are not independent trials
        return rng.betavariate(1 + 12 + a.get("kept", 0) / 2, 1 + 88 + a.get("skipped", 0) / 2)

    if rng.random() < c["explore_share"]:
        least = min(trials(h) for _, _, h in ranked)
        pool = [x for x in ranked if trials(x[2]) == least]
        pick = max(pool, key=lambda x: x[0])
        return pick, {"experiment": "hook_pattern+cover_style", "mode": "explore", "arm": pick[2]["pattern"],
                      "cover_arm": pick[2]["cover"]["style"], "trials": least}
    scored = []
    for adj, sim, h in ranked:
        t = (theta(pat, h["pattern"]) + theta(cov, h["cover"]["style"])) / 2
        scored.append((adj + c["bandit_weight"] * t * 10 / 2, t, (adj, sim, h)))
    scored.sort(key=lambda x: -x[0])
    _, t, pick = scored[0]
    return pick, {"experiment": "hook_pattern+cover_style", "mode": "exploit", "arm": pick[2]["pattern"],
                  "cover_arm": pick[2]["cover"]["style"], "theta": round(t, 4)}


def confirm_posts(run=None) -> dict:
    """Read back Instagram: mark each released reel confirmed once its post shows up in the metrics.

    Zapier gives no delivery receipt, so the daily Windsor / Graph pull is the confirmation:
    a reel counts as live when a post with its cover title (the caption's first line) appears,
    or one appears within 3 hours after its release. Returns confirmed / waiting / missing lists."""
    metrics = list(load_metrics().values())
    by_title = {_key(m.get("first_line", "")): m for m in metrics if m.get("first_line")}
    hours = int(cfg().get("confirm_hours", 26))
    out = {"confirmed": [], "waiting": [], "missing": []}
    for p in sorted((store.STATE / "posted").glob("*.json")):
        item = store.read_json(p)
        if item.get("ig_media_id"):
            continue
        m = by_title.get(_key((item.get("hook") or {}).get("cover_title", "")))
        pt = _parse_ts(item.get("posted", ""))
        if m is None and pt:
            m = next((x for x in metrics if (t := _parse_ts(x.get("ts", ""))) and timedelta(0) <= t - pt <= timedelta(hours=3)), None)
        if m:
            item.update(ig_media_id=m["id"], ig_posted=m.get("ts"), ig_confirmed=store.stamp())
            store.write_json(p, item)
            out["confirmed"].append(item["lesson_id"])
        elif pt and store.now() - pt > timedelta(hours=hours):
            out["missing"].append(item["lesson_id"])
        else:
            out["waiting"].append(item["lesson_id"])
    store.write_json(insights_dir() / "post_confirmation.json", {"checked": store.stamp(), **out})
    if run:
        run.decide("instagram_confirmation", out)
    return out


def run_daily() -> dict:
    from .events import agent
    with agent("engagement_analyst", "daily scores") as run:
        src = fetch(run)
        run.decide("source", src)
        conf = confirm_posts(run) if src != "snapshot" else {"confirmed": [], "waiting": [], "missing": []}
        res = analyse(run)
        res["confirmation"] = conf
        run.log(f"scored {res['scored']} reels ({res['pipeline']} from the pipeline) from {src}; "
                f"{len(res['insights'])} insights saved to shared memory")
        return res
