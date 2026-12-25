"""DM responder: sends the free PDF to people who comment a reel's keyword.

For each of @dataaitelugu's recent posts it reads the comments, and when one
contains that reel's keyword (state/lead_magnets.json, matched through
state/posted) it sends one private reply with the PDF link (Meta's Private
Replies: POST /<ig-user-id>/messages with recipient.comment_id).

Rules: only the account's own posts; one reply per comment, remembered in
state/dm/handled.json; only comments under 7 days old (Meta's window); never
mentions or tags anyone; dry run lists what it would send and sends nothing.
Needs instagram_business_manage_comments (Instagram Login) or
instagram_manage_comments (Facebook Login) on the token.
"""

from __future__ import annotations

import json
import re
from datetime import timedelta

from . import lead_magnet, meta_publish, store
from .events import agent

KEEP_DAYS = 30


def cfg() -> dict:
    return {"lookback_posts": 12, "max_replies_per_run": 40,
            "message": "Meeru adigina {title} PDF ikkada undi: {url}", **(store.config().get("dm") or {})}


def _handled_path():
    return store.STATE / "dm" / "handled.json"


def load_handled() -> dict:
    return store.read_json(_handled_path(), {})


def save_handled(h: dict) -> None:
    cutoff = (store.now() - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    store.write_json(_handled_path(), {k: v for k, v in h.items() if v.get("at", "") >= cutoff})


def offers_by_media() -> dict[str, dict]:
    """Instagram media id -> the offer (keyword, title, pdf) of the reel posted there."""
    reg = lead_magnet.load_registry(store.STATE)
    out = {}
    for p in (store.STATE / "posted").glob("*.json"):
        item = store.read_json(p, {})
        mid = item.get("ig_media_id") or (item.get("instagram") or {}).get("instagram_media_id")
        offer = reg.get(item.get("lesson_id", "")) or item.get("lead_magnet")
        if mid and offer and offer.get("keyword"):
            out[str(mid)] = offer
    return out


def keyword_in(text: str, keyword: str) -> bool:
    return bool(re.search(rf"(?<![A-Za-z0-9]){re.escape(keyword)}(?![A-Za-z0-9])", str(text or ""), re.I))


def _parse(ts: str):
    from .engagement import _parse_ts
    return _parse_ts(ts)


def message_for(offer: dict) -> str:
    text = cfg()["message"].format(title=lead_magnet.strip_lesson_label(offer.get("title", "free")),
                                   url=lead_magnet.pdf_url(offer), keyword=offer["keyword"])
    # Never tag or mention another account: the only handle allowed is our own.
    return re.sub(r"@(?!dataaitelugu\b)[A-Za-z0-9_.]+", "", text)


def run(dry_run: bool = False, ig: meta_publish.MetaPublisher | None = None) -> dict:
    ig = ig or meta_publish.MetaPublisher()
    c = cfg()
    sent, skipped, failed = [], 0, []
    with agent("publisher", "comment keyword DMs") as rec:
        if not ig.configured():
            rec.log("META_ACCESS_TOKEN / META_IG_USER_ID not set; no DMs")
            return {"sent": [], "skipped": 0, "failed": []}
        offers = offers_by_media()
        handled = load_handled()
        media = ig._request("GET", f"{ig.ig_user_id}/media",
                            params={"fields": "id,caption,timestamp", "limit": c["lookback_posts"]}).get("data", [])
        week_ago = store.now() - timedelta(days=7)
        for m in media:
            offer = offers.get(str(m.get("id")))
            if not offer:
                kw = lead_magnet._CTA_RE.search((m.get("caption") or "").splitlines()[0] if m.get("caption") else "")
                if not kw:
                    continue
                offer = {"keyword": kw.group(1).upper(), "title": "free", "pdf": f"reel-{kw.group(1).lower()}.pdf",
                         "specific": True}
            comments = ig._request("GET", f"{m['id']}/comments",
                                   params={"fields": "id,text,timestamp,from", "limit": 50}).get("data", [])
            for cm in comments:
                cid = str(cm.get("id"))
                if cid in handled or not keyword_in(cm.get("text"), offer["keyword"]):
                    skipped += cid not in handled
                    continue
                if str((cm.get("from") or {}).get("id", "")) == ig.ig_user_id:
                    continue  # our own comment
                ts = _parse(cm.get("timestamp", ""))
                if ts and ts < week_ago:
                    continue  # outside Meta's 7-day private-reply window
                if len(sent) >= c["max_replies_per_run"]:
                    break
                if dry_run:
                    sent.append({"comment": cid, "keyword": offer["keyword"], "dry_run": True})
                    continue
                try:
                    ig._request("POST", f"{ig.ig_user_id}/messages", data={
                        "recipient": json.dumps({"comment_id": cid}),
                        "message": json.dumps({"text": message_for(offer)}, ensure_ascii=False)})
                    handled[cid] = {"at": store.stamp(), "keyword": offer["keyword"], "status": "sent"}
                    sent.append({"comment": cid, "keyword": offer["keyword"]})
                except meta_publish.MetaPublishError as exc:
                    handled[cid] = {"at": store.stamp(), "keyword": offer["keyword"], "status": "failed",
                                    "error": str(exc)[:200]}
                    failed.append({"comment": cid, "error": str(exc)[:200]})
        if not dry_run:
            save_handled(handled)
        rec.decide("dms", {"sent": len(sent), "failed": len(failed), "dry_run": dry_run})
        rec.log(f"{'would send' if dry_run else 'sent'} {len(sent)} PDF DMs, {len(failed)} failed")
    return {"sent": sent, "skipped": skipped, "failed": failed}
