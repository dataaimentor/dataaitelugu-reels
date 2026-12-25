"""Trend Scout: which Instagram accounts are growing fast, and which of their posts beat their usual.

Reads public professional accounts through the Graph API's business_discovery
field with @dataaitelugu's own token (read only): follower count and recent
posts with like and comment counts. Each run saves a snapshot, so follower
growth per day is measured across runs.

What leaves this module is only a signal: a post's first line (mentions and
hashtags stripped, cut to 160 characters), how far it beat that account's
median engagement and how fast the account grows. The Content Strategist turns
signals into ORIGINAL lesson ideas; no caption, audio, footage or exact wording
is reused, and no account is ever named or tagged in a reel.

Watch list: config/trend_accounts.json (usernames you choose to learn from).
"""

from __future__ import annotations

import re
import statistics
from datetime import timedelta

from . import meta_publish, store

FIELDS = ("followers_count,media_count,media.limit({n}){{caption,like_count,comments_count,timestamp,"
          "media_type,media_product_type}}")


def watch_list() -> list[str]:
    data = store.read_json(store.CONFIG / "trend_accounts.json", {"accounts": []})
    return [str(a).lstrip("@").strip() for a in data.get("accounts", []) if str(a).strip()]


def clean_line(caption: str | None, limit: int = 160) -> str:
    first = next((ln.strip() for ln in str(caption or "").splitlines() if ln.strip()), "")
    first = re.sub(r"[@#][\w.]+", "", first)
    return re.sub(r"\s+", " ", first).strip()[:limit]


def pull(ig: meta_publish.MetaPublisher | None = None, posts: int = 25) -> list[dict]:
    """One row per watched account: followers and recent posts. Accounts that fail are skipped."""
    ig = ig or meta_publish.MetaPublisher()
    if not ig.configured():
        return []
    if not ig.can_upload_file:  # business_discovery lives on the Facebook Graph host only
        print("[trend_scout] business_discovery needs a unified_login or facebook_login token; skipped")
        return []
    rows = []
    for name in watch_list():
        try:
            got = ig._request("GET", ig.ig_user_id, params={
                "fields": f"business_discovery.username({name}){{{FIELDS.format(n=posts)}}}"})
        except meta_publish.MetaPublishError as exc:
            print(f"[trend_scout] {name}: {str(exc)[:120]}")
            continue
        bd = got.get("business_discovery") or {}
        media = (bd.get("media") or {}).get("data") or []
        rows.append({"account": name, "followers": bd.get("followers_count"), "media": [
            {"line": clean_line(m.get("caption")), "likes": m.get("like_count") or 0,
             "comments": m.get("comments_count") or 0, "ts": m.get("timestamp", ""),
             "reel": m.get("media_product_type") == "REELS" or m.get("media_type") == "VIDEO"} for m in media]})
    if rows:
        store.write_json(store.STATE / "trends" / f"{store.now():%Y-%m-%d}.json",
                         {"pulled": store.stamp(), "accounts": [{"account": r["account"], "followers": r["followers"]}
                                                                for r in rows]})
    return rows


def growth() -> dict[str, float]:
    """Followers gained per day for each watched account, from the oldest and newest saved snapshot (last 30 days)."""
    snaps = sorted((store.STATE / "trends").glob("*.json"))[-30:]
    if len(snaps) < 2:
        return {}
    first, last = store.read_json(snaps[0]), store.read_json(snaps[-1])
    days = max(1, len(snaps) - 1)
    a = {r["account"]: r.get("followers") or 0 for r in first.get("accounts", [])}
    return {r["account"]: round(((r.get("followers") or 0) - a[r["account"]]) / days, 1)
            for r in last.get("accounts", []) if r["account"] in a}


def signals(rows: list[dict], top: int = 6, min_ratio: float = 2.0, days: int = 21) -> list[dict]:
    """Posts that beat their own account's median engagement by min_ratio, newest window only."""
    from .engagement import _parse_ts
    since = store.now() - timedelta(days=days)
    grow = growth()
    out = []
    for r in rows:
        eng = [m["likes"] + 2 * m["comments"] for m in r["media"]]
        if len(eng) < 4:
            continue
        med = statistics.median(eng) or 1
        for m, e in zip(r["media"], eng):
            ts = _parse_ts(m["ts"])
            if not m["line"] or (ts and ts < since) or e / med < min_ratio:
                continue
            out.append({"line": m["line"], "beat_median_by": round(e / med, 1), "reel": m["reel"],
                        "account_growth_per_day": grow.get(r["account"])})
    out.sort(key=lambda s: (-(s["account_growth_per_day"] or 0), -s["beat_median_by"]))
    return out[:top]
