"""Daily top-post Stories for @dataaitelugu (3/day, separate from reel pipeline).

Slots IST 13:30 / 18:30 / 21:30 (UTC 08:00 / 13:00 / 16:00). Each slot picks
the next best recent post (insights, falling back to likes/comments), no repeat
within 7 days or same day; if every post was used recently, the least-recently
used eligible post is reused. With no posts yet, the latest generated package
cover is used; with neither, the run skips gracefully (exit 0).

Native reshare/link stickers are not available via Graph API, so we render a
1080x1920 story JPEG (hook + tap-profile/follow CTA) and publish it with
media_type=STORIES. The JPEG is committed under state/story_top_post/ first
(workflow render step -> commit -> publish step) so Meta can fetch the raw URL.

Secrets (names only, same as publish.yml): META_ACCESS_TOKEN, META_IG_USER_ID.
Vars: META_LOGIN_FLOW, META_API_VERSION, PUBLIC_MEDIA_BASE_URL, AUTO_PUBLISH.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATE_FILE = ROOT / "state" / "story_top_post.json"
STORY_DIR = ROOT / "state" / "story_top_post"
IST = timezone(timedelta(hours=5, minutes=30))
SLOTS = {"13:30": "1330", "18:30": "1830", "21:30": "2130"}
UTC_HOUR_TO_SLOT = {8: "1330", 13: "1830", 16: "2130"}
HOSTS = {"instagram_login": "https://graph.instagram.com",
         "facebook_login": "https://graph.facebook.com",
         "unified_login": "https://graph.facebook.com"}


def slot_for_now(now_utc: datetime) -> str:
    return UTC_HOUR_TO_SLOT.get(now_utc.hour, "1330")


def score(media: dict, insights: dict | None = None) -> float:
    ins = insights or {}
    return (float(ins.get("views", 0)) + 3 * float(ins.get("reach", 0)) * 0.1
            + 25 * float(ins.get("saved", 0)) + 40 * float(ins.get("shares", 0))
            + 10 * float(ins.get("total_interactions", 0))
            + 5 * float(media.get("like_count") or 0)
            + 20 * float(media.get("comments_count") or 0))


def select(media_list: list[dict], history: list[dict], today: str, slot: str = "1330") -> dict | None:
    """Next top post: exclude used today / last 7d; else least-recently used."""
    if not media_list:
        return None
    cutoff = (datetime.fromisoformat(today) - timedelta(days=7)).date().isoformat()
    last_used: dict[str, str] = {}
    for h in history:
        if h.get("media_id"):
            last_used[h["media_id"]] = max(last_used.get(h["media_id"], ""), h.get("date", ""))
    ranked = sorted(media_list, key=lambda m: m.get("_score", 0), reverse=True)
    fresh = [m for m in ranked if last_used.get(m["id"], "") < cutoff
             or m["id"] not in last_used]
    fresh = [m for m in fresh if last_used.get(m["id"]) != today]
    if fresh:
        return fresh[0]
    if slot != "1330":
        return None  # slots 2-3: distinct eligible only, else skip gracefully
    # First slot guarantees >=1/day: reuse oldest-used eligible (not today if possible).
    not_today = [m for m in ranked if last_used.get(m["id"]) != today]
    pool = not_today or ranked
    return min(pool, key=lambda m: (last_used.get(m["id"], ""), -m.get("_score", 0)))


def hook_from_caption(caption: str) -> str:
    line = next((ln.strip() for ln in (caption or "").splitlines() if ln.strip()), "")
    line = re.sub(r"#\S+", "", line).strip(" .!|")
    return (line[:90] or "Data & AI, simple Telugu lo!")


def load_state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text())
    except Exception:
        return {"history": [], "guards": {}}


def save_state(state: dict) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, indent=2, ensure_ascii=False))


class Graph:
    def __init__(self, transport=None):
        self.ig = os.environ.get("META_IG_USER_ID", "").strip()
        self.token = os.environ.get("META_ACCESS_TOKEN", "").strip().removeprefix("Bearer ").strip()
        self.host = HOSTS.get(os.environ.get("META_LOGIN_FLOW", "unified_login"), HOSTS["unified_login"])
        self.version = os.environ.get("META_API_VERSION", "v27.0")
        self.transport = transport or self._http

    def _http(self, method, url, data=None):
        body = urllib.parse.urlencode(data).encode() if data else None
        req = urllib.request.Request(url, data=body, method=method)
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.status, json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            try:
                return e.code, json.loads(e.read() or b"{}")
            except Exception:
                return e.code, {}

    def call(self, method, path, params=None):
        params = dict(params or {}, access_token=self.token)
        url = f"{self.host}/{self.version}/{path}"
        if method == "GET":
            url += "?" + urllib.parse.urlencode(params)
            return self.transport(method, url, None)
        return self.transport(method, url, params)

    def recent_media(self, limit=50):
        fields = "id,caption,media_type,media_url,thumbnail_url,permalink,timestamp,like_count,comments_count"
        status, body = self.call("GET", f"{self.ig}/media", {"fields": fields, "limit": limit})
        if status != 200:
            raise RuntimeError(f"media fetch HTTP {status}: {str(body)[:300]}")
        return body.get("data", [])

    def insights(self, media_id):
        out = {}
        status, body = self.call("GET", f"{media_id}/insights",
                                 {"metric": "views,reach,saved,shares,total_interactions"})
        if status == 200:
            for item in body.get("data", []):
                vals = item.get("values") or [{}]
                out[item["name"]] = vals[0].get("value", 0)
        return out

    def publish_story(self, image_url):
        status, body = self.call("POST", f"{self.ig}/media",
                                 {"media_type": "STORIES", "image_url": image_url})
        if status != 200 or not body.get("id"):
            raise RuntimeError(f"story container HTTP {status}: {str(body)[:300]}")
        cid = body["id"]
        for _ in range(24):
            s, b = self.call("GET", cid, {"fields": "status_code"})
            if b.get("status_code") == "FINISHED":
                break
            if b.get("status_code") in ("ERROR", "EXPIRED"):
                raise RuntimeError(f"story container {b.get('status_code')}")
            time.sleep(5)
        status, body = self.call("POST", f"{self.ig}/media_publish", {"creation_id": cid})
        if status != 200 or not body.get("id"):
            raise RuntimeError(f"story publish HTTP {status}: {str(body)[:300]}")
        return body["id"]


def latest_package_cover() -> Path | None:
    pats = ["state/ready/**/*.jpg", "state/ready/**/*.png", "archive/**/*.jpg",
            "archive/**/*.png", "out/package/**/*.jpg", "out/package/**/*.png",
            "assets/logo.png"]
    found = []
    for p in pats:
        found += [f for f in ROOT.glob(p) if f.is_file()]
    return max(found, key=lambda f: f.stat().st_mtime) if found else None


def _font(size, bold=True):
    from PIL import ImageFont
    cands = ["/usr/share/fonts/truetype/noto/NotoSansTelugu-Bold.ttf",
             "/usr/share/fonts/truetype/noto/NotoSansTelugu-Regular.ttf",
             str(ROOT / "fonts" / ("Poppins-Bold.ttf" if bold else "Poppins-Regular.ttf")),
             "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"]
    for c in cands:
        if Path(c).exists():
            try:
                return ImageFont.truetype(c, size)
            except Exception:
                pass
    return ImageFont.load_default()


def render_story(cover_bytes: bytes | None, hook: str, out: Path) -> Path:
    from PIL import Image, ImageDraw
    W, H = 1080, 1920
    img = Image.new("RGB", (W, H), (18, 16, 48))
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, W, 18], fill=(255, 122, 26))
    if cover_bytes:
        try:
            cover = Image.open(io.BytesIO(cover_bytes)).convert("RGB")
            cover.thumbnail((920, 920))
            x, y = (W - cover.width) // 2, 430
            d.rounded_rectangle([x - 14, y - 14, x + cover.width + 14, y + cover.height + 14],
                                36, fill=(255, 255, 255))
            img.paste(cover, (x, y))
        except Exception:
            pass
    def center(text, y, size, color=(255, 255, 255), bold=True):
        f = _font(size, bold)
        words, lines, cur = text.split(), [], ""
        for w in words:
            if d.textlength(cur + " " + w, font=f) > 940 and cur:
                lines.append(cur); cur = w
            else:
                cur = (cur + " " + w).strip()
        if cur:
            lines.append(cur)
        for ln in lines[:3]:
            d.text(((W - d.textlength(ln, font=f)) / 2, y), ln, font=f, fill=color)
            y += size + 14
        return y
    center("@dataaitelugu", 90, 54, (255, 184, 77))
    center("Ee roju top post!", 180, 76)
    center("ఈరోజు టాప్ పోస్ట్!", 285, 56, (190, 220, 255))
    center(hook, 1420, 52, (255, 255, 255), bold=False)
    d.rounded_rectangle([140, 1640, W - 140, 1780], 70, fill=(255, 122, 26))
    center("Profile tap cheyyandi  •  Follow", 1678, 50)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out, "JPEG", quality=90)
    return out


def download(url: str) -> bytes | None:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "dataaitelugu-story"})
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.read()
    except Exception:
        return None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--slot", default=None, choices=["1330", "1830", "2130"])
    ap.add_argument("--phase", default="all", choices=["render", "publish", "all"])
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    now_ist = datetime.now(IST)
    today = now_ist.date().isoformat()
    slot = args.slot or slot_for_now(datetime.now(timezone.utc))
    guard = f"{today}:story:{slot}"
    state = load_state()
    story_path = STORY_DIR / f"{today}-{slot}.jpg"
    meta_path = STORY_DIR / f"{today}-{slot}.json"

    if args.phase in ("render", "all"):
        if guard in state["guards"] and not args.dry_run:
            print(json.dumps({"status": "already_published", "guard": guard})); return 0
        graph = Graph()
        media, hook, cover = [], "Data & AI, simple Telugu lo!", None
        chosen = None
        if graph.ig and graph.token:
            try:
                media = graph.recent_media()
            except Exception as e:
                print(f"::warning::media fetch failed, fallback cover: {e}")
        for m in media:
            m["_score"] = score(m, graph.insights(m["id"]) if graph.token else {})
        chosen = select(media, state["history"], today, slot)
        if chosen:
            hook = hook_from_caption(chosen.get("caption", ""))
            cover = download(chosen.get("thumbnail_url") or chosen.get("media_url") or "")
        if not chosen and slot != "1330":
            print(json.dumps({"status": "skipped_no_distinct_post", "guard": guard})); return 0
        if cover is None:
            pkg = latest_package_cover()
            if pkg:
                cover = pkg.read_bytes()
                if not chosen:
                    hook = "Kotha reel vachindi! Chudandi!"
        if cover is None and not chosen:
            print(json.dumps({"status": "skipped_no_content", "guard": guard})); return 0
        render_story(cover, hook, story_path)
        meta_path.write_text(json.dumps(
            {"guard": guard, "date": today, "slot": slot, "hook": hook,
             "media_id": (chosen or {}).get("id"), "permalink": (chosen or {}).get("permalink"),
             "score": (chosen or {}).get("_score")}, indent=2, ensure_ascii=False))
        print(json.dumps({"status": "rendered", "guard": guard, "file": str(story_path)}))
        if args.phase == "render":
            return 0
    # publish phase
    if guard in state["guards"]:
        print(json.dumps({"status": "already_published", "guard": guard})); return 0
    if not story_path.exists() or not meta_path.exists():
        print(json.dumps({"status": "skipped_no_render", "guard": guard})); return 0
    if args.dry_run or os.environ.get("AUTO_PUBLISH", "").lower() != "true":
        print(json.dumps({"status": "dry_run", "guard": guard})); return 0
    base = os.environ.get("PUBLIC_MEDIA_BASE_URL", "").rstrip("/") or \
        "https://raw.githubusercontent.com/dataaimentor/dataaitelugu-reels/main"
    url = f"{base}/state/story_top_post/{today}-{slot}.jpg"
    meta = json.loads(meta_path.read_text())
    story_id = Graph().publish_story(url)
    state["guards"][guard] = {"story_id": story_id, "media_id": meta.get("media_id"),
                              "permalink": meta.get("permalink"), "at": now_ist.isoformat()}
    state["history"].append({"date": today, "slot": slot, "media_id": meta.get("media_id"),
                             "story_id": story_id})
    state["history"] = state["history"][-200:]
    save_state(state)
    print(json.dumps({"status": "published", "guard": guard, "story_id": story_id}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
