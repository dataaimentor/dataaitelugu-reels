"""Publisher: takes the oldest approved reel to a GitHub Release.

The existing Zapier zap triggers on a new Release and posts reel.mp4 with the
release notes as the caption, so nothing changes on the Zapier side.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

from . import lead_magnet, memory, store
from .events import agent


def _gh(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["gh", *args], capture_output=True, text=True, check=check)


def strand(item: dict, why: str) -> None:
    """An approved reel that could not be published: record it (the Flow Monitor raises it) and
    return the lesson to the backlog so it is produced again instead of silently disappearing."""
    store.write_json(store.STATE / "stranded" / f"{item['lesson_id']}.json",
                     {**item, "stranded": store.stamp(), "why": why})
    (store.STATE / "ready" / f"{item['lesson_id']}.json").unlink()


def ensure_asset(tag: str, reel: Path, run, attempts: int = 3) -> None:
    """Verify the release carries reel.mp4; re-upload if not. Raises (slot fails, reel stays ready) if it never does."""
    import time
    for i in range(attempts):
        got = _gh("release", "view", tag, "--json", "assets", "--jq", ".assets[] | [.name, .size] | @tsv", check=False)
        sizes = dict(line.split("\t") for line in got.stdout.splitlines() if "\t" in line)
        if int(sizes.get(reel.name, 0) or 0) == reel.stat().st_size:
            run.decide("release_asset", {"tag": tag, "verified": True, "attempt": i + 1})
            return
        run.log(f"release {tag} has no complete {reel.name} (attempt {i + 1}); uploading it again")
        _gh("release", "upload", tag, str(reel), "--clobber", check=False)
        time.sleep(3 * (i + 1))
    raise RuntimeError(f"release {tag} still has no {reel.name} after {attempts} uploads; reel stays in the buffer")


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


def publish(dry_run: bool = False) -> dict | None:
    ready = sorted((store.read_json(p) for p in (store.STATE / "ready").glob("*.json")), key=lambda r: r["created"])
    with agent("publisher", "next slot") as run:
        if not ready:
            run.log("nothing approved in the buffer - skipping this slot")
            run.decide("published", None)
            raise RuntimeError("Buffer empty: no approved reel to publish")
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
            run.decide("release", {"tag": tag, "title": item["title"], "series": item.get("series_label")})
            if dry_run:
                # Validate the caption CTA rewrite + PDF/registry resolution
                # exactly as the real publish would, writing nothing.
                caption = ensure_caption_cta(dest, item, validate_only=True)
                run.log(f"dry run: would release {tag}; caption first line: "
                        f"{caption.splitlines()[0]}")
                return item
            ensure_caption_cta(dest, item)
            exists = _gh("release", "view", tag, check=False).returncode == 0
            if not exists:
                _gh("release", "create", tag, str(reel), "--title", lead_magnet.strip_lesson_label(
                        f"{item.get('series_label', '')}: {item['title']}")[:120],
                    "--notes-file", str(dest / "caption.txt"))
            ensure_asset(tag, reel, run)  # Zapier needs reel.mp4 on the release; never mark posted without it
            archive = store.ROOT / "archive"
            archive.mkdir(exist_ok=True)
            shutil.copy(reel, archive / f"{tag}.mp4")
            if (dest / "cover.jpg").exists():
                shutil.copy(dest / "cover.jpg", archive / f"{tag}-cover.jpg")
            store.write_json(store.STATE / "posted" / f"{item['lesson_id']}.json",
                             {**item, "tag": tag, "posted": store.stamp(), "publish_run": store.run_id(),
                              "archive": f"archive/{tag}.mp4"})
            (store.STATE / "ready" / f"{item['lesson_id']}.json").unlink()
            hook = (item.get("hook") or {}).get("spoken", "")
            memory.remember("taught", f"Posted '{item['title']}'" + (f" with hook: {hook}" if hook else ""),
                            agent="publisher", subject=item["title"], pending=False,
                            lesson_id=item["lesson_id"], posted=store.stamp())
            run.output(f"archive/{tag}.mp4")
            run.log(f"released {tag} - Zapier posts it to Instagram; saved archive/{tag}.mp4")
            return item
        raise RuntimeError("No publishable reel: every buffered artifact failed its checks")
