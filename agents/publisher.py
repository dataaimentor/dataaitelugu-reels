"""Publisher: posts the next approved reel to Instagram through Meta's Graph API.

Same Graph API flow as dataaimentor-content-platform (agents/meta_publish.py):
media container -> processing -> media_publish -> permalink. The video goes up
either as a public URL (PUBLIC_MEDIA_BASE_URL, e.g. the raw URL of the copy
committed to archive/ once the repo is public) or, on the Facebook Graph host
(unified_login / facebook_login), as a resumable upload of the file itself.

Order: challenge reels in day order, alternating with explainers (series.py).
A container id is written to state/publishing/ the moment Meta creates it, so a
run that dies half way never posts the same reel twice: the next run checks
that container first.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import time
import urllib.request
from pathlib import Path

from . import lead_magnet, memory, meta_publish, series, store
from .events import agent


def _gh(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["gh", *args], capture_output=True, text=True, check=check)


def strand(item: dict, why: str) -> None:
    """An approved reel that could not be published: record it (the Flow Monitor raises it) and
    return the lesson to the backlog so it is produced again instead of silently disappearing."""
    store.write_json(store.STATE / "stranded" / f"{item['lesson_id']}.json",
                     {**item, "stranded": store.stamp(), "why": why})
    (store.STATE / "ready" / f"{item['lesson_id']}.json").unlink()


def ensure_caption_cta(dest: Path, item: dict, validate_only: bool = False) -> str:
    """Rewrite the downloaded caption.txt with the per-reel comment CTA.

    Captions are generated at produce time, so buffered reels may carry a
    generic keyword (ROADMAP/SPARK/...) or none at all; both are replaced by
    this lesson's specific keyword as the first caption line. The publisher
    is the final gate for caption == DM keyword == PDF: the specific PDF
    (docs/reel-<keyword>.pdf) is generated and verified BEFORE the caption
    promises it, and only then registered (commit_state.sh commits
    docs/reel-*.pdf + state after the publish step, so Pages serves it).
    If the PDF cannot be generated/verified, the caption falls back to the
    generic catalog offer whose PDF already exists - publishing still works
    and nothing silently promises a missing PDF. A registry write failure
    alone does not force the fallback: the verified PDF in docs/ is what
    the DM poller resolves by URL pattern. An offer baked at produce time
    (item["lead_magnet"], matching the spoken CTA) is never renamed here.

    validate_only (dry run): resolve the keyword, verify/build the PDF in
    memory and compute the caption, writing nothing - no caption, registry
    or docs/ changes.
    """
    lesson = {"title": lead_magnet.strip_lesson_label(item["title"]), "domain": item.get("domain"),
              "id": item["lesson_id"],
              "angle": (item.get("hook") or {}).get("spoken", "")}
    baked = bool((item.get("lead_magnet") or {}).get("keyword"))
    offer = item.get("lead_magnet") or lead_magnet.reel_offer(
        lesson, lead_magnet.load_registry(store.STATE))
    offer = {**offer, "lesson_id": item["lesson_id"]}
    # Resolve any collision rename up front (never for a baked keyword) so
    # the PDF filename, registry entry and caption all use the final keyword.
    offer = lead_magnet.preview_register(offer, lesson, store.STATE,
                                         allow_rename=not baked)
    if offer.get("specific"):
        try:
            if validate_only:
                existing = store.ROOT / "docs" / offer["pdf"]
                if lead_magnet.pdf_is_valid(existing):
                    offer["pages"] = lead_magnet.pdf_page_count(existing.read_bytes())
                else:  # prove generation works without writing docs/
                    data = lead_magnet.build_reel_pdf(lesson, offer)
                    offer["pages"] = lead_magnet.pdf_page_count(data)
            else:
                _path, offer["pages"] = lead_magnet.ensure_reel_pdf(store.ROOT, lesson, offer)
        except Exception as exc:  # noqa: BLE001 - fall back, never promise a missing PDF
            print(f"::warning::per-reel PDF for {item['lesson_id']} "
                  f"({offer.get('pdf')}) failed ({type(exc).__name__}: {exc}); "
                  "caption falls back to the generic catalog offer")
            offer = {**lead_magnet.generic_offer(lesson), "lesson_id": item["lesson_id"]}
        else:
            if not validate_only:
                try:
                    offer = lead_magnet.register_offer(offer, lesson, store.STATE,
                                                       allow_rename=not baked)
                except Exception as exc:  # noqa: BLE001 - PDF is verified; poller uses URL pattern
                    print(f"::warning::lead-magnet registry write for "
                          f"{item['lesson_id']} failed ({type(exc).__name__}: {exc}); "
                          "verified PDF in docs/ still serves the DM")
    caption = lead_magnet.with_caption_cta((dest / "caption.txt").read_text(), lesson, offer)
    if f"Comment {offer['keyword']} " not in caption.splitlines()[0]:
        raise RuntimeError(f"caption CTA validation failed for {item['lesson_id']}: "
                           f"{caption.splitlines()[0]!r}")
    if not validate_only:
        (dest / "caption.txt").write_text(caption)
    return caption


def media_base() -> str:
    return os.environ.get("PUBLIC_MEDIA_BASE_URL", "").strip().rstrip("/")


def push_archive(message: str) -> None:
    """Commit and push archive/ (and state) so the public media URL serves the reel."""
    if os.environ.get("PUBLISH_NO_GIT") == "1":
        return
    subprocess.run(["bash", str(store.ROOT / "scripts" / "commit_state.sh"), message], check=True, cwd=store.ROOT)


def wait_public(url: str, tries: int = 12, pause: float = 5.0) -> None:
    """The raw CDN can lag a push by a few seconds: wait until the URL answers 200."""
    last = None
    for _ in range(tries):
        try:
            req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "dataaitelugu-agents"})
            with urllib.request.urlopen(req, timeout=20) as resp:
                if resp.status == 200:
                    return
                last = resp.status
        except Exception as exc:  # noqa: BLE001
            last = exc
        time.sleep(pause)
    raise RuntimeError(f"public video URL never answered 200 ({last}): {url}")


def _inflight_path(lesson_id: str) -> Path:
    return store.STATE / "publishing" / f"{lesson_id}.json"


def _recover(item: dict, ig: meta_publish.MetaPublisher, run) -> dict | None:
    """A previous run made a container for this reel: finish it instead of posting again."""
    path = _inflight_path(item["lesson_id"])
    rec = store.read_json(path, {})
    cid = rec.get("creation_id")
    if not cid:
        return None
    try:
        st = ig.get_container_status(cid)
    except meta_publish.MetaPublishError as exc:
        run.log(f"could not read earlier container {cid} ({exc}); making a new one")
        path.unlink(missing_ok=True)
        return None
    code = str(st.get("status_code", "")).upper()
    if code == "PUBLISHED":
        run.log(f"container {cid} was already published by an earlier run; recording it, not posting again")
        return {"provider": "meta", "creation_id": cid, "instagram_media_id": rec.get("media_id"),
                "permalink": None, "published_at": None, "recovered": True}
    if code == "FINISHED":
        media_id = ig.publish_container(cid)
        details = ig.get_publication_details(media_id)
        return {"provider": "meta", "creation_id": cid, "instagram_media_id": media_id,
                "permalink": details.get("permalink"), "published_at": details.get("timestamp"), "recovered": True}
    path.unlink(missing_ok=True)  # expired, errored or still uploading: start clean
    return None


def check_instagram() -> dict:
    """Read-only check of the Meta secrets: which account the token reaches and how video will be sent."""
    ig = meta_publish.MetaPublisher()
    who = ig.validate_credentials()
    mode = "public URL" if media_base() else ("file upload" if ig.can_upload_file else "none (set PUBLIC_MEDIA_BASE_URL)")
    print(f"Instagram account: @{who.get('username')} (id {who.get('id')}), login flow {ig.login_flow}, "
          f"API {ig.api_version}, video sent by: {mode}")
    return {**who, "login_flow": ig.login_flow, "video_mode": mode}


def publish(dry_run: bool = False, ig: meta_publish.MetaPublisher | None = None) -> dict | None:
    ready = [store.read_json(p) for p in (store.STATE / "ready").glob("*.json")]
    ready = series.publish_order(ready)
    with agent("publisher", "next slot") as run:
        if not ready:
            run.log("nothing approved in the buffer - skipping this slot")
            run.decide("published", None)
            raise RuntimeError("Buffer empty: no approved reel to publish")
        ig = ig or meta_publish.MetaPublisher()
        if not ig.configured() and not dry_run:
            raise RuntimeError("META_ACCESS_TOKEN and META_IG_USER_ID are not set; nothing can be posted")
        for item in ready:
            dest = store.OUT / "publish" / item["lesson_id"]
            dest.mkdir(parents=True, exist_ok=True)
            got = _gh("run", "download", str(item["run_id"]), "-n", item["artifact"], "-D", str(dest), check=False)
            reel = dest / "reel.mp4"
            if got.returncode != 0 or not reel.exists():
                run.log(f"artifact for {item['title']} unavailable ({got.stderr.strip()[:120]}); returning it to backlog")
                strand(item, "artifact unavailable: " + got.stderr.strip()[:160])
                continue
            sha = hashlib.sha256(reel.read_bytes()).hexdigest()
            qa = json.loads((dest / "qa_report.json").read_text())
            if sha != item["sha256"] or not qa.get("approved"):
                run.log(f"integrity check failed for {item['title']}; skipping it")
                strand(item, "integrity check failed (checksum or QA report)")
                continue
            date = store.now().strftime("%Y-%m-%d")
            tag = f"reel-{date}-{store.slugify(item['title'], 40)}"
            run.decide("post", {"tag": tag, "title": item["title"], "series": item.get("series"),
                                "day": item.get("day"), "voice": item.get("voice_engine")})
            if dry_run:
                caption = ensure_caption_cta(dest, item, validate_only=True)
                if ig.configured():
                    who = ig.validate_credentials()
                    run.log(f"dry run: token reaches @{who.get('username')}")
                run.log(f"dry run: would post {tag}; caption first line: {caption.splitlines()[0]}")
                return item
            caption = ensure_caption_cta(dest, item)
            archive = store.ROOT / "archive"
            archive.mkdir(exist_ok=True)
            shutil.copy(reel, archive / f"{tag}.mp4")
            if (dest / "cover.jpg").exists():
                shutil.copy(dest / "cover.jpg", archive / f"{tag}-cover.jpg")
            result = _recover(item, ig, run)
            if result is None:
                def saved(cid: str) -> None:
                    store.write_json(_inflight_path(item["lesson_id"]), {"creation_id": cid, "tag": tag,
                                                                         "at": store.stamp()})
                base = media_base()
                if base:
                    push_archive(f"chore(agents): stage {tag} for Instagram")
                    url = f"{base}/archive/{tag}.mp4"
                    wait_public(url)
                    result = ig.publish_reel(caption, video_url=url, on_container_created=saved)
                else:
                    result = ig.publish_reel(caption, video_file=reel, on_container_created=saved)
            _inflight_path(item["lesson_id"]).unlink(missing_ok=True)
            store.write_json(store.STATE / "posted" / f"{item['lesson_id']}.json",
                             {**item, "tag": tag, "posted": store.stamp(), "publish_run": store.run_id(),
                              "archive": f"archive/{tag}.mp4", "instagram": result,
                              "ig_media_id": result.get("instagram_media_id"), "ig_posted": result.get("published_at")})
            (store.STATE / "ready" / f"{item['lesson_id']}.json").unlink()
            series.mark_published(item)
            hook = (item.get("hook") or {}).get("spoken", "")
            memory.remember("taught", f"Posted '{item['title']}'" + (f" with hook: {hook}" if hook else ""),
                            agent="publisher", subject=item["title"], pending=False,
                            lesson_id=item["lesson_id"], posted=store.stamp())
            run.output(result.get("permalink") or f"archive/{tag}.mp4")
            run.log(f"posted {tag} to Instagram: {result.get('permalink') or result.get('instagram_media_id')}")
            return item
        raise RuntimeError("No publishable reel: every buffered artifact failed its checks")
