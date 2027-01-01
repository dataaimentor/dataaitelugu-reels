"""Publish Sai Pavan's Confirmed-folder carousels/recaps to @dataaitelugu.

Separate from the reel pipeline (agents/publisher.py, publish.yml,
vars.AUTO_PUBLISH). This module is driven only by
.github/workflows/confirmed-publish.yml, gated by vars.CONFIRMED_AUTO_PUBLISH.

Source of truth: Google Drive "Data AI Telugu / Confirmed" (read-only here).
Each week folder holds carousel ZIPs, a Sunday recap PNG and
PUBLISH_DETAILS.txt with one dated section per item and the exact caption.

Secrets / variables (names only; values live in GitHub settings):
  META_ACCESS_TOKEN          existing secret, @dataaitelugu publish token
  META_IG_USER_ID            existing secret, numeric Instagram account id
  META_LOGIN_FLOW            optional, default unified_login (as meta_publish)
  META_API_VERSION           optional, default v27.0
  GOOGLE_SERVICE_ACCOUNT_JSON  secret: full service-account key JSON whose
                             email has Viewer access to the Confirmed folder
  DRIVE_CONFIRMED_FOLDER_ID  repo variable: the Confirmed folder id
  PUBLIC_MEDIA_BASE_URL      optional override for the public asset base;
                             default https://raw.githubusercontent.com/<repo>/main

Instagram's Graph API takes image_url (public https) for image/carousel
containers, so on a real publish run today's slides are committed to
confirmed-assets/<date>/ in this public repo first and served via raw URLs.
Only that day's slides, at publish time; future weeks and captions are never
committed. Dry runs and prep runs commit nothing and publish nothing.

Dedupe, in order: state/confirmed_publish_state.json, then a recent-media
caption check on Instagram before publishing, and the same check again if
media_publish errors after possibly succeeding (publish-then-error recovery).
The same item is never published twice.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

IST = timezone(timedelta(hours=5, minutes=30), "IST")
STATE_PATH = Path("state/confirmed_publish_state.json")
ASSETS_DIR = Path("confirmed-assets")
RECAP_TAGS = ("dataaimentor", "dataainews")
MAX_CAROUSEL_SLIDES = 20
MAX_CAPTION_CHARS = 2200
MAX_IMAGE_BYTES = 100 * 1024 * 1024


class ConfirmedError(RuntimeError):
    """Exact, user-actionable failure reason; the run exits non-zero."""


# --------------------------------------------------------------------------
# PUBLISH_DETAILS.txt parsing
# --------------------------------------------------------------------------

@dataclass
class PublishItem:
    publish_date: date
    title: str                 # e.g. "EP02" or "WEEKLY RECAP"
    file_name: str             # carousel-....zip or sunday-recap-....png
    post_type: str             # "Carousel" / "Single image, tag/mention post"
    caption: str
    week_folder: str = ""
    week_folder_id: str = ""
    file_id: str = ""

    @property
    def is_recap(self) -> bool:
        return "RECAP" in self.title.upper() or self.file_name.lower().endswith(".png")

    @property
    def state_key(self) -> str:
        return f"{self.publish_date.isoformat()}:{self.file_name}"


_SECTION_RE = re.compile(r"^===\s*(.+?)\s*===\s*$", re.M)
_DATE_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")


def _pick_file(file_field: str, post_type: str) -> str:
    """'carousel-epic02-sanjaya.zip (slides in order) / ....pdf' -> the ZIP."""
    names = re.findall(r"[\w.\-]+\.(?:zip|png|jpg|jpeg|webp|pdf)", file_field, re.I)
    if not names:
        raise ConfirmedError(f"PUBLISH_DETAILS File: line has no usable file name: {file_field!r}")
    lowered = [n.lower() for n in names]
    if "carousel" in post_type.lower():
        for name, low in zip(names, lowered):
            if low.endswith(".zip"):
                return name
        raise ConfirmedError(f"Carousel section has no ZIP in File: line: {file_field!r}")
    for name, low in zip(names, lowered):
        if low.endswith((".png", ".jpg", ".jpeg", ".webp")):
            return name
    return names[0]


def parse_publish_details(text: str, week_folder: str = "", week_folder_id: str = "") -> list[PublishItem]:
    """Parse every dated section; preamble/RULES and POSTING NOTE are excluded."""
    items: list[PublishItem] = []
    parts = _SECTION_RE.split(text)
    # parts = [preamble, header, body, header, body, ...]
    for header, body in zip(parts[1::2], parts[2::2]):
        m = _DATE_RE.search(header)
        if not m:
            continue
        publish_date = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        title = _DATE_RE.split(header)[0].strip(" -")
        file_m = re.search(r"^File:\s*(.+)$", body, re.M)
        type_m = re.search(r"^Post type:\s*(.+)$", body, re.M)
        cap_m = re.search(r"^Caption:\s*\n(.*?)(?=^POSTING NOTE|\Z)", body, re.M | re.S)
        if not file_m or not cap_m:
            raise ConfirmedError(
                f"PUBLISH_DETAILS section {header!r} is missing File: or Caption:; fix it in Drive.")
        post_type = type_m.group(1).strip() if type_m else ""
        caption = cap_m.group(1).strip("\n").rstrip()
        if not caption:
            raise ConfirmedError(f"PUBLISH_DETAILS section {header!r} has an empty caption.")
        if len(caption) > MAX_CAPTION_CHARS:
            raise ConfirmedError(
                f"Caption for {header!r} is {len(caption)} chars; Instagram allows {MAX_CAPTION_CHARS}.")
        items.append(PublishItem(
            publish_date=publish_date, title=title,
            file_name=_pick_file(file_m.group(1).strip(), post_type),
            post_type=post_type, caption=caption,
            week_folder=week_folder, week_folder_id=week_folder_id))
    return items


def select_item(items: list[PublishItem], target: date) -> PublishItem | None:
    hits = [i for i in items if i.publish_date == target]
    if len(hits) > 1:
        raise ConfirmedError(
            f"{len(hits)} Confirmed items are dated {target.isoformat()} "
            f"({', '.join(i.file_name for i in hits)}); fix PUBLISH_DETAILS.txt in Drive.")
    return hits[0] if hits else None


# --------------------------------------------------------------------------
# Image validation (stdlib header parsing; no Pillow needed)
# --------------------------------------------------------------------------

def image_size(data: bytes) -> tuple[int, int, str]:
    if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) >= 24:
        w, h = struct.unpack(">II", data[16:24])
        return w, h, "png"
    if data[:3] == b"\xff\xd8\xff":
        i = 2
        while i + 9 < len(data):
            if data[i] != 0xFF:
                i += 1
                continue
            marker = data[i + 1]
            if marker in (0xC0, 0xC1, 0xC2):
                h, w = struct.unpack(">HH", data[i + 5:i + 9])
                return w, h, "jpg"
            if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
                i += 2
                continue
            seg = struct.unpack(">H", data[i + 2:i + 4])[0]
            i += 2 + seg
        raise ConfirmedError("JPEG slide has no readable dimensions.")
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP" and len(data) >= 30:
        kind = data[12:16]
        if kind == b"VP8X":
            w = int.from_bytes(data[24:27], "little") + 1
            h = int.from_bytes(data[27:30], "little") + 1
            return w, h, "webp"
        if kind == b"VP8L":
            b0, b1, b2, b3 = data[21], data[22], data[23], data[24]
            return ((b1 & 0x3F) << 8 | b0) + 1, ((b3 & 0x0F) << 10 | b2 << 2 | (b1 & 0xC0) >> 6) + 1, "webp"
        if kind == b"VP8 ":
            w = struct.unpack("<H", data[26:28])[0] & 0x3FFF
            h = struct.unpack("<H", data[28:30])[0] & 0x3FFF
            return w, h, "webp"
    raise ConfirmedError("Slide is not a PNG/JPEG/WebP image Instagram accepts.")


@dataclass
class Slide:
    name: str
    data: bytes
    width: int
    height: int
    ext: str


def _slide_sort_key(name: str) -> tuple:
    nums = [int(n) for n in re.findall(r"\d+", Path(name).stem)]
    return (nums or [0], name.lower())


def extract_slides(zip_bytes: bytes, source_name: str) -> list[Slide]:
    try:
        zf = zipfile.ZipFile(io.BytesIO(zip_bytes))
    except zipfile.BadZipFile as exc:
        raise ConfirmedError(f"{source_name} is not a readable ZIP: {exc}") from exc
    names = [n for n in zf.namelist()
             if not n.endswith("/") and Path(n).suffix.lower() in (".png", ".jpg", ".jpeg", ".webp")
             and "__MACOSX" not in n and not Path(n).name.startswith(".")]
    names.sort(key=_slide_sort_key)
    if not (2 <= len(names) <= MAX_CAROUSEL_SLIDES):
        raise ConfirmedError(
            f"{source_name} has {len(names)} slide images; a carousel needs 2-{MAX_CAROUSEL_SLIDES}.")
    slides: list[Slide] = []
    for name in names:
        data = zf.read(name)
        if len(data) > MAX_IMAGE_BYTES:
            raise ConfirmedError(f"Slide {name} is over Instagram's 100 MB limit.")
        w, h, ext = image_size(data)
        slides.append(Slide(name=Path(name).name, data=data, width=w, height=h, ext=ext))
    sizes = {(s.width, s.height) for s in slides}
    if len(sizes) != 1:
        raise ConfirmedError(f"Slides in {source_name} have mixed dimensions {sorted(sizes)}; "
                             "Instagram carousels need one size/aspect.")
    return slides


def validate_single_image(data: bytes, source_name: str) -> Slide:
    if len(data) > MAX_IMAGE_BYTES:
        raise ConfirmedError(f"{source_name} is over Instagram's 100 MB limit.")
    w, h, ext = image_size(data)
    return Slide(name=source_name, data=data, width=w, height=h, ext=ext)


# --------------------------------------------------------------------------
# Google Drive (service account, read-only)
# --------------------------------------------------------------------------

DRIVE_API = "https://www.googleapis.com/drive/v3"
FOLDER_MIME = "application/vnd.google-apps.folder"


class DriveClient:
    """Minimal Drive v3 reader. session/creds are injectable for tests."""

    def __init__(self, session: Any, folder_id: str) -> None:
        self.session = session
        self.folder_id = folder_id

    @classmethod
    def from_env(cls) -> "DriveClient":
        raw = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip()
        folder_id = os.environ.get("DRIVE_CONFIRMED_FOLDER_ID", "").strip()
        missing = [n for n, v in (("GOOGLE_SERVICE_ACCOUNT_JSON secret", raw),
                                  ("DRIVE_CONFIRMED_FOLDER_ID variable", folder_id)) if not v]
        if missing:
            raise ConfirmedError(
                "Google Drive is not set up for this workflow yet. Missing: "
                + ", ".join(missing)
                + ". See docs/CONFIRMED_PUBLISHING.md (service account + share the "
                  "Confirmed folder as Viewer + add the secret/variable in GitHub settings).")
        try:
            info = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ConfirmedError("GOOGLE_SERVICE_ACCOUNT_JSON is not valid JSON; paste the full "
                                 "service-account key file contents as the secret value.") from exc
        try:
            import requests
            from google.auth.transport.requests import Request as GoogleRequest
            from google.oauth2 import service_account
        except ImportError as exc:  # workflow pip-installs these
            raise ConfirmedError(f"Missing Python dependency for Drive access: {exc}") from exc
        creds = service_account.Credentials.from_service_account_info(
            info, scopes=["https://www.googleapis.com/auth/drive.readonly"])
        creds.refresh(GoogleRequest())
        session = requests.Session()
        session.headers.update({"Authorization": f"Bearer {creds.token}"})
        return cls(session, folder_id)

    def _get(self, url: str, **kw: Any) -> Any:
        resp = self.session.get(url, timeout=60, **kw)
        if resp.status_code >= 400:
            hint = ""
            if resp.status_code in (403, 404):
                hint = (" Check the Confirmed folder is shared as Viewer to the service-account "
                        "email and DRIVE_CONFIRMED_FOLDER_ID is the Confirmed folder id.")
            raise ConfirmedError(f"Drive API HTTP {resp.status_code} for {url.split('?')[0]}: "
                                 f"{resp.text[:300]}{hint}")
        return resp

    def list_children(self, folder_id: str) -> list[dict]:
        out: list[dict] = []
        token = None
        while True:
            params = {"q": f"'{folder_id}' in parents and trashed=false",
                      "fields": "nextPageToken,files(id,name,mimeType,size)",
                      "pageSize": "100", "orderBy": "name"}
            if token:
                params["pageToken"] = token
            body = self._get(f"{DRIVE_API}/files", params=params).json()
            out.extend(body.get("files") or [])
            token = body.get("nextPageToken")
            if not token:
                return out

    def download(self, file_id: str) -> bytes:
        return self._get(f"{DRIVE_API}/files/{file_id}", params={"alt": "media"}).content

    def find_item(self, target: date) -> PublishItem | None:
        """Scan week folders' PUBLISH_DETAILS.txt; match by section date, not folder name."""
        weeks = [f for f in self.list_children(self.folder_id) if f.get("mimeType") == FOLDER_MIME]
        if not weeks:
            raise ConfirmedError("No week folders found inside the Confirmed folder; check "
                                 "DRIVE_CONFIRMED_FOLDER_ID points at Confirmed, not its parent.")
        all_items: list[PublishItem] = []
        for week in weeks:
            children = self.list_children(week["id"])
            details = next((c for c in children if c["name"] == "PUBLISH_DETAILS.txt"), None)
            if details is None:
                print(f"::warning::Week folder {week['name']!r} has no PUBLISH_DETAILS.txt; skipped.")
                continue
            text = self.download(details["id"]).decode("utf-8", errors="replace")
            items = parse_publish_details(text, week_folder=week["name"], week_folder_id=week["id"])
            for item in items:
                match = next((c for c in children if c["name"] == item.file_name), None)
                item.file_id = match["id"] if match else ""
            all_items.extend(items)
        item = select_item(all_items, target)
        if item is not None and not item.file_id:
            raise ConfirmedError(
                f"{item.file_name} is listed in {item.week_folder}/PUBLISH_DETAILS.txt for "
                f"{target.isoformat()} but the file is not in that Drive folder.")
        return item


# --------------------------------------------------------------------------
# Dedupe state
# --------------------------------------------------------------------------

def load_state(path: Path = STATE_PATH) -> dict:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ConfirmedError(f"{path} is not valid JSON ({exc}); refusing to publish without dedupe state.")
    return data if isinstance(data, dict) else {}


def save_state(state: dict, path: Path = STATE_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
                    encoding="utf-8")


def record_published(state: dict, item: PublishItem, permalink: str | None,
                     media_id: str | None, source: str) -> None:
    state[item.state_key] = {
        "date": item.publish_date.isoformat(), "file": item.file_name,
        "title": item.title, "week_folder": item.week_folder,
        "status": "published", "permalink": permalink, "media_id": media_id,
        "source": source,
        "recorded_at": datetime.now(IST).isoformat(timespec="seconds"),
    }


def _norm_caption(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip().lower()


def caption_matches(caption: str, media_caption: str) -> bool:
    a, b = _norm_caption(caption), _norm_caption(media_caption)
    if not a or not b:
        return False
    return a[:120] == b[:120] or a in b or b in a


# --------------------------------------------------------------------------
# Meta publishing (reuses agents.meta_publish auth/container/poll patterns)
# --------------------------------------------------------------------------

class MetaCarouselPublisher:
    """Carousel + single-image publishing on top of agents.meta_publish."""

    def __init__(self, publisher: Any = None) -> None:
        if publisher is None:
            from agents.meta_publish import MetaPublisher
            publisher = MetaPublisher()
        self.pub = publisher

    def recent_media(self, limit: int = 25) -> list[dict]:
        body = self.pub._request(
            "GET", f"{self.pub.ig_user_id}/media",
            params={"fields": "id,caption,permalink,timestamp", "limit": str(limit)})
        return body.get("data") or []

    def find_live(self, caption: str) -> dict | None:
        for media in self.recent_media():
            if caption_matches(caption, media.get("caption") or ""):
                return media
        return None

    def _finish(self, creation_id: str, caption: str) -> dict:
        """Wait, publish, and recover if media_publish errors after succeeding."""
        from agents.meta_publish import MetaPublishError
        self.pub.wait_for_container(creation_id)
        try:
            media_id = self.pub.publish_container(creation_id)
        except MetaPublishError as exc:
            live = self.find_live(caption)
            if live:
                print(f"media_publish errored ({exc}) but the post is live: {live.get('permalink')}")
                return {"media_id": str(live.get("id")), "permalink": live.get("permalink"),
                        "recovered": True}
            raise
        details = self.pub.get_publication_details(media_id)
        return {"media_id": media_id, "permalink": details.get("permalink"), "recovered": False}

    def publish_carousel(self, image_urls: list[str], caption: str) -> dict:
        child_ids = []
        for url in image_urls:
            cid = self.pub.create_container({"image_url": url, "is_carousel_item": "true"})
            self.pub.wait_for_container(cid)
            child_ids.append(cid)
        parent = self.pub.create_container({
            "media_type": "CAROUSEL", "children": ",".join(child_ids), "caption": caption})
        return self._finish(parent, caption)

    def publish_image(self, image_url: str, caption: str, tag_usernames: tuple = RECAP_TAGS) -> dict:
        """Single image with user_tags; falls back to caption mentions only if
        Meta rejects the tags at container creation (nothing published yet)."""
        from agents.meta_publish import MetaPublishError
        payload: dict[str, Any] = {"image_url": image_url, "caption": caption}
        if tag_usernames:
            payload["user_tags"] = json.dumps(
                [{"username": u, "x": 0.5, "y": 0.5} for u in tag_usernames])
        try:
            creation_id = self.pub.create_container(payload)
        except MetaPublishError as exc:
            if not tag_usernames or not re.search(r"user_?tag|tag", str(exc), re.I):
                raise
            print(f"::warning::Meta rejected user_tags ({exc}); retrying recap with "
                  "caption @mentions only.")
            creation_id = self.pub.create_container({"image_url": image_url, "caption": caption})
        return self._finish(creation_id, caption)


# --------------------------------------------------------------------------
# Public asset hosting: commit today's slides, serve via raw GitHub URLs
# --------------------------------------------------------------------------

class GitAssetHost:
    def __init__(self, assets_dir: Path = ASSETS_DIR, base_url: str | None = None,
                 run: Callable[..., Any] | None = None,
                 head_ok: Callable[[str], bool] | None = None,
                 sleep_fn: Callable[[float], None] | None = None) -> None:
        self.assets_dir = assets_dir
        repo = os.environ.get("GITHUB_REPOSITORY", "dataaimentor/dataaitelugu-reels")
        self.base_url = (base_url or os.environ.get("PUBLIC_MEDIA_BASE_URL")
                         or f"https://raw.githubusercontent.com/{repo}/main").rstrip("/")
        self.run = run or subprocess.run
        self.head_ok = head_ok or self._head_ok
        self.sleep = sleep_fn or time.sleep

    @staticmethod
    def _head_ok(url: str) -> bool:
        try:
            req = urllib.request.Request(url, method="HEAD")
            with urllib.request.urlopen(req, timeout=20) as resp:
                return resp.status == 200
        except (urllib.error.URLError, TimeoutError):
            return False

    def _git(self, *args: str, check: bool = True) -> Any:
        return self.run(["git", *args], check=check, capture_output=True, text=True)

    def host_slides(self, item: PublishItem, slides: list[Slide]) -> list[str]:
        folder = self.assets_dir / item.publish_date.isoformat()
        folder.mkdir(parents=True, exist_ok=True)
        urls = []
        for idx, slide in enumerate(slides, 1):
            name = f"slide-{idx:02d}.{slide.ext}"
            path = folder / name
            if not path.exists() or path.read_bytes() != slide.data:
                path.write_bytes(slide.data)
            urls.append(f"{self.base_url}/{folder.as_posix()}/{name}")
        self._git("config", "user.name", "dataaitelugu-bot")
        self._git("config", "user.email", "dataaitelugu-bot@users.noreply.github.com")
        self._git("add", "--", folder.as_posix())
        if self._git("diff", "--cached", "--quiet", check=False).returncode != 0:
            self._git("commit", "-q", "-m",
                      f"chore(confirmed): host {item.publish_date.isoformat()} {item.file_name} slides")
            pushed = False
            for attempt in range(1, 6):
                pull = self._git("pull", "-q", "--rebase", "origin", "main", check=False)
                push = self._git("push", "-q", "origin", "HEAD:main", check=False) \
                    if pull.returncode == 0 else pull
                if push.returncode == 0:
                    pushed = True
                    break
                self._git("rebase", "--abort", check=False)
                self.sleep(attempt * 7)
            if not pushed:
                raise ConfirmedError("Could not push today's slides to GitHub for public hosting; "
                                     "nothing was published. Retry will reuse the same slides.")
        for url in urls:  # raw CDN propagation lag is normal; wait, never publish a dead URL
            for attempt in range(30):
                if self.head_ok(url):
                    break
                self.sleep(5)
            else:
                raise ConfirmedError(f"Slide URL never became reachable: {url}; nothing published.")
        return urls


# --------------------------------------------------------------------------
# Runner
# --------------------------------------------------------------------------

@dataclass
class Result:
    status: str  # published | already_live | prepared | dry_run | no_item
    item: PublishItem | None = None
    permalink: str | None = None
    detail: str = ""
    slides: int = 0


def run(mode: str, target: date, dry_run: bool = False,
        drive: DriveClient | None = None, meta: MetaCarouselPublisher | None = None,
        host: GitAssetHost | None = None, state_path: Path = STATE_PATH) -> Result:
    """mode: prep (validate only) | publish | retry (publish only if not live)."""
    if mode not in ("prep", "publish", "retry"):
        raise ConfirmedError(f"Unknown mode {mode!r}; use prep, publish or retry.")
    drive = drive or DriveClient.from_env()
    item = drive.find_item(target)
    if item is None:
        msg = f"No Confirmed item is dated {target.isoformat()} (IST); nothing to post today."
        if mode == "prep":
            print(f"::warning::{msg}")
            return Result("no_item", detail=msg)
        raise ConfirmedError(msg + " Add the week folder + PUBLISH_DETAILS.txt to Confirmed, "
                                   "or check the date override.")
    print(f"Item: {item.title} {item.file_name} from {item.week_folder!r} "
          f"for {target.isoformat()} ({'recap' if item.is_recap else 'carousel'})")

    state = load_state(state_path)
    prior = state.get(item.state_key)
    if prior and prior.get("status") == "published":
        print(f"Already published per state file: {prior.get('permalink')}; not posting again.")
        return Result("already_live", item, prior.get("permalink"), "state file")

    raw = drive.download(item.file_id)
    slides = [validate_single_image(raw, item.file_name)] if item.is_recap \
        else extract_slides(raw, item.file_name)
    print(f"Validated {len(slides)} image(s), {slides[0].width}x{slides[0].height}, "
          f"caption {len(item.caption)} chars.")

    if mode == "prep":
        return Result("prepared", item, detail="prep only; nothing published", slides=len(slides))
    if dry_run:
        print("Dry run: Drive item, slides and caption validated; nothing hosted or published.")
        return Result("dry_run", item, detail="dry run", slides=len(slides))

    meta = meta or MetaCarouselPublisher()
    live = meta.find_live(item.caption)
    if live:
        record_published(state, item, live.get("permalink"), str(live.get("id")), "already-live-check")
        save_state(state, state_path)
        print(f"Already live on Instagram: {live.get('permalink')}; recorded, not posting again.")
        return Result("already_live", item, live.get("permalink"), "recent-media check", len(slides))

    host = host or GitAssetHost()
    urls = host.host_slides(item, slides)
    if item.is_recap:
        outcome = meta.publish_image(urls[0], item.caption)
    else:
        outcome = meta.publish_carousel(urls, item.caption)
    record_published(state, item, outcome.get("permalink"), outcome.get("media_id"),
                     "github-confirmed-publish" + ("-recovered" if outcome.get("recovered") else ""))
    save_state(state, state_path)
    print(f"Published: {outcome.get('permalink')}")
    return Result("published", item, outcome.get("permalink"), "", len(slides))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--mode", choices=["prep", "publish", "retry"], default="publish")
    ap.add_argument("--date", help="YYYY-MM-DD (IST); default today in Asia/Kolkata")
    ap.add_argument("--dry-run", action="store_true",
                    help="validate Drive item/slides/caption; host and publish nothing")
    args = ap.parse_args(argv)
    try:
        target = date.fromisoformat(args.date) if args.date else datetime.now(IST).date()
    except ValueError:
        print(f"::error::--date must be YYYY-MM-DD, got {args.date!r}")
        return 2
    try:
        result = run(args.mode, target, dry_run=args.dry_run)
    except ConfirmedError as exc:
        print(f"::error::Confirmed publish failed for {target.isoformat()}: {exc}")
        return 1
    except Exception as exc:  # Meta errors etc.: exact reason, non-zero, no silent success
        print(f"::error::Confirmed publish failed for {target.isoformat()}: "
              f"{type(exc).__name__}: {exc}")
        return 1
    print(f"Result: {result.status}"
          + (f" {result.permalink}" if result.permalink else "")
          + (f" ({result.detail})" if result.detail else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
