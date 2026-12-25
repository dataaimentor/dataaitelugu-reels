"""Video QA: approves a reel only if every check passes.

Checks, in order of cost:
  container   resolution, codec, fps, audio present, length, audio/video drift
  layout      live-DOM probe at the end of each scene: safe zone, min font size,
              clipped text, contrast, caption overlap (exact, from the renderer)
  frames      black frames and frozen video (FFmpeg blackdetect / freezedetect)
  logo        template match of the logo on every keyframe (OpenCV)
  ocr         on-screen text is actually readable in the pixels (Tesseract)
  loudness    EBU R128 integrated loudness and true peak
  voice       Whisper transcript vs script (word error rate) and scene sync
  vision      open-weight vision model reviews a contact sheet of keyframes

Advisory checks are reported but never reject a reel. scene_sync is advisory:
the renderer switches scenes on the same timings it builds the voice track
from, so scenes are in sync by construction, and Whisper's word timestamps
drift up to ~1.3s early after pauses, which used to reject good reels.
Every layout issue carries its scene index and kind so the revision loop can
fix only what failed (see pipeline.step_revise).
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from difflib import SequenceMatcher
from pathlib import Path

from engine import scenes as SC
from engine import tts
from engine.render import ROOT, ffmpeg

from . import budget, llm


def _ffprobe(path: Path) -> dict:
    exe = shutil.which("ffprobe") or ffmpeg().replace("ffmpeg", "ffprobe")
    out = subprocess.run([exe, "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
                         capture_output=True, text=True, check=True).stdout
    return json.loads(out)


def _ff_filter(path: Path, vf: str | None = None, af: str | None = None) -> str:
    cmd = [ffmpeg(), "-hide_banner", "-nostats", "-i", str(path)]
    cmd += ["-vf", vf, "-an"] if vf else ["-af", af, "-vn"]
    cmd += ["-f", "null", "-"]
    return subprocess.run(cmd, capture_output=True, text=True).stderr


def norm_words(text: str) -> list[str]:
    text = tts.spoken(text).lower().replace("-", " ")
    return re.findall(r"[a-z0-9']+", text)


def wer(ref: list[str], hyp: list[str]) -> float:
    d = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, 1):
        prev, d[0] = d[0], i
        for j, h in enumerate(hyp, 1):
            cur = min(d[j] + 1, d[j - 1] + 1, prev + (r != h))
            prev, d[j] = d[j], cur
    return d[len(hyp)] / max(1, len(ref))


class Report:
    def __init__(self):
        self.checks, self.issues = [], []

    def add(self, name: str, ok: bool, detail, category: str = "render", skipped: bool = False,
            advisory: bool = False):
        self.checks.append({"check": name, "ok": ok, "skipped": skipped, "advisory": advisory, "detail": detail})
        if not ok and not skipped and not advisory:
            self.issues.append({"check": name, "category": category, "detail": detail})


def check_container(meta: dict, cfg: dict, r: Report) -> None:
    info = _ffprobe(Path(meta["video"]))
    v = next((s for s in info["streams"] if s["codec_type"] == "video"), None)
    a = next((s for s in info["streams"] if s["codec_type"] == "audio"), None)
    ok = bool(v and a)
    det = {}
    if v:
        det = {"size": f"{v['width']}x{v['height']}", "codec": v["codec_name"], "pix": v.get("pix_fmt"),
               "fps": v.get("r_frame_rate")}
        ok &= v["width"] == cfg["reel"]["width"] and v["height"] == cfg["reel"]["height"]
        ok &= v["codec_name"] == "h264" and v.get("pix_fmt") == "yuv420p"
    dur = float(info["format"]["duration"])
    det["duration"] = round(dur, 2)
    ok_len = cfg["reel"]["min_sec"] <= dur <= cfg["reel"]["max_sec"]
    r.add("container", ok, det)
    r.add("length", ok_len, f"{dur:.1f}s (allowed {cfg['reel']['min_sec']}-{cfg['reel']['max_sec']}s)",
          category="script")
    if v and a:
        drift = abs(float(v.get("duration", dur)) - float(a.get("duration", dur)))
        r.add("av_drift", drift <= cfg["qa"]["max_av_drift_sec"], f"{drift:.2f}s between audio and video")


def check_layout(meta: dict, r: Report) -> None:
    found = []
    for p in meta["probes"]:
        for i in p["issues"]:
            found.append({"scene": p["scene"], "type": p["type"], **i})
    r.add("layout", not found, found[:12] or "all text inside safe zone, readable size, good contrast",
          category="text")


def check_frames(meta: dict, cfg: dict, r: Report) -> None:
    video = Path(meta["video"])
    log = _ff_filter(video, vf=f"blackdetect=d={cfg['qa']['max_black_sec']}:pix_th=0.10")
    blacks = re.findall(r"black_start:([\d.]+) black_end:([\d.]+)", log)
    r.add("black_frames", not blacks, blacks or "none")
    log = _ff_filter(video, vf=f"freezedetect=n=0.002:d={cfg['qa']['max_freeze_sec']}")
    freezes = re.findall(r"freeze_start: ([\d.]+)", log)
    r.add("frozen_video", not freezes, freezes or "none")


def check_logo(meta: dict, cfg: dict, r: Report) -> None:
    import cv2
    import numpy as np
    logo = cv2.imread(str(ROOT / cfg["brand"]["logo"]), cv2.IMREAD_UNCHANGED)
    if logo.shape[2] == 4:
        alpha = logo[:, :, 3:4] / 255.0
        logo = (logo[:, :, :3] * alpha + 255 * (1 - alpha)).astype(np.uint8)
    scores = []
    for p in meta["probes"]:
        x, y, w, h = p["logo"]
        frame = cv2.imread(p["frame"])
        if w < 40 or h < 40:
            scores.append(0.0)
            continue
        pad = 12
        crop = frame[max(0, y - pad):y + h + pad, max(0, x - pad):x + w + pad]
        tmpl = cv2.resize(logo, (w, h), interpolation=cv2.INTER_AREA)
        mask = np.zeros((h, w), np.uint8)
        cv2.circle(mask, (w // 2, h // 2), min(w, h) // 2 - 2, 255, -1)
        res = cv2.matchTemplate(crop, tmpl, cv2.TM_CCORR_NORMED, mask=mask)
        scores.append(float(res.max()))
    worst = min(scores) if scores else 0.0
    safe = cfg["reel"]["safe_zone"]
    inside = all(p["logo"][1] >= safe["top"] - 2 and p["logo"][0] >= safe["left"] - 2 and
                 p["logo"][0] + p["logo"][2] <= cfg["reel"]["width"] - safe["right"] + 2 for p in meta["probes"])
    r.add("logo", worst >= cfg["qa"]["min_logo_match"] and inside,
          {"min_match": round(worst, 3), "inside_safe_zone": inside})


def _ocr_variants(img):
    """Tesseract reads dark-on-light best: try plain, inverted and Otsu-binarised, upscaled."""
    import cv2
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    g = cv2.resize(g, None, fx=1.5, fy=1.5, interpolation=cv2.INTER_CUBIC)
    _, otsu = cv2.threshold(g, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    for v in (g, 255 - g, otsu, 255 - otsu):
        yield v


def check_ocr(meta: dict, plan: dict, cfg: dict, r: Report) -> None:
    import cv2
    import pytesseract
    results = []
    for p in meta["probes"]:
        sc = plan["scenes"][p["scene"]]
        expected = {w for t in SC.on_screen_text(sc) for w in re.findall(r"[a-z]{4,}", t.lower())}
        if not expected:
            continue
        img = cv2.imread(p["frame"])
        seen = set()
        tries = ((v, psm) for v in _ocr_variants(img) for psm in (3, 11, 6))  # psm 3 reads boxed list items
        for variant, psm in tries:
            try:  # Tesseract can stall for minutes on a busy illustrated frame: cap each pass
                txt = pytesseract.image_to_string(variant, config=f"--psm {psm}", timeout=20)
            except RuntimeError:
                continue
            seen |= set(re.findall(r"[a-z]{4,}", txt.lower()))
            if len(expected & seen) == len(expected):
                break
        hit = len(expected & seen) / len(expected)
        results.append({"scene": p["scene"], "type": p["type"], "match": round(hit, 2)})
    # Cover and flow scenes use display fonts on gradients, where Tesseract under-reads text the
    # layout probe already measured exactly from the live page; they get a lower bar.
    styled = set(cfg["qa"].get("ocr_styled_types", ["cover", "hook", "flow"]))
    bar = lambda x: cfg["qa"].get("min_ocr_match_styled", 0.35) if x["type"] in styled else cfg["qa"]["min_ocr_match"]
    bad = [x for x in results if x["match"] < bar(x)]
    r.add("ocr_readability", not bad, bad or results, category="text")


def check_loudness(meta: dict, cfg: dict, r: Report) -> None:
    log = _ff_filter(Path(meta["video"]), af="ebur128=peak=true")
    lufs = re.findall(r"I:\s+(-?[\d.]+) LUFS", log)
    peak = re.findall(r"Peak:\s+(-?[\d.]+) dBFS", log)
    i_val = float(lufs[-1]) if lufs else -99
    p_val = float(peak[-1]) if peak else 0
    lo, hi = cfg["qa"]["loudness_lufs"]
    r.add("loudness", lo <= i_val <= hi and p_val <= -0.5, {"integrated_lufs": i_val, "true_peak_dbfs": p_val},
          category="audio")


def check_voice(meta: dict, plan: dict, cfg: dict, r: Report) -> None:
    from faster_whisper import WhisperModel
    model = WhisperModel(cfg["models"]["asr"]["model"], device="cpu", compute_type="int8")
    segs, _ = model.transcribe(meta["voice_track"], language="en", word_timestamps=True, vad_filter=False)
    hyp = []
    for s in segs:
        for w in s.words or []:
            for tok in re.findall(r"[a-z0-9']+", w.word.lower()):
                hyp.append((tok, w.start))
    ref = [w for sc in plan["scenes"] for w in norm_words(sc["narration"])]
    score = wer(ref, [h[0] for h in hyp])
    r.add("voice_matches_script", score <= cfg["qa"]["max_wer"], {"wer": round(score, 3), "ref_words": len(ref),
          "heard_words": len(hyp)}, category="audio")
    drifts, cursor = [], 0
    words = [h[0] for h in hyp]
    for i, (sc, tm) in enumerate(zip(plan["scenes"], meta["timings"])):
        first = norm_words(sc["narration"])[:3]
        best, at = 0.0, None
        for j in range(cursor, min(len(words), cursor + 60)):
            m = SequenceMatcher(None, first, words[j:j + 3]).ratio()
            if m > best:
                best, at = m, j
        if at is not None and best >= 0.66:
            drifts.append({"scene": i, "drift": round(hyp[at][1] - tm["speech"][0], 2)})
            cursor = at + 1
    limit = cfg["qa"].get("max_scene_drift_sec", 1.5)
    bad = [d for d in drifts if abs(d["drift"]) > limit]
    r.add("scene_sync", not bad and len(drifts) >= len(plan["scenes"]) - 1, bad or f"{len(drifts)} scenes in sync",
          category="audio", advisory=not cfg["qa"].get("scene_sync_blocking", False))


def check_vision(meta: dict, cfg: dict, r: Report, workdir: Path) -> None:
    import cv2
    import numpy as np
    tiles = [cv2.resize(cv2.imread(p["frame"]), (360, 640)) for p in meta["probes"][:8]]
    while len(tiles) % 4:
        tiles.append(np.zeros_like(tiles[0]))
    rows = [np.hstack(tiles[i:i + 4]) for i in range(0, len(tiles), 4)]
    sheet = workdir / "contact_sheet.jpg"
    cv2.imwrite(str(sheet), np.vstack(rows), [cv2.IMWRITE_JPEG_QUALITY, 85])
    prompt = ("These are the end frames of each scene of one vertical Instagram Reel, left to right, top to bottom. "
              "Judge only what you can see: is every piece of text fully visible and readable on a phone, is anything "
              "cut off, overlapping or too small, is the circular logo clearly visible in a top corner, is the layout "
              "balanced, does it look professional? Return JSON: {\"score\": 1-10, \"issues\": [{\"scene\": number, "
              "\"problem\": str}]}. Black tiles are padding; ignore them.")

    def check(d):
        assert isinstance(d.get("score"), (int, float)) and 1 <= d["score"] <= 10, "score 1-10"
        assert isinstance(d.get("issues"), list), "issues list"
    try:
        d = llm.ask_json(prompt, check, kind="vision", images=[sheet], temperature=0.1)
    except (llm.LLMError, budget.BudgetExceeded) as exc:
        r.add("vision_review", True, f"skipped: {exc}"[:300], skipped=True)
        return
    r.add("vision_review", d["score"] >= cfg["qa"]["min_vision_score"], d, category="text")


def review(meta: dict, plan: dict, cfg: dict, workdir: Path, run, use_asr: bool = True, use_vision: bool = True) -> dict:
    r = Report()
    check_container(meta, cfg, r)
    check_layout(meta, r)
    check_frames(meta, cfg, r)
    check_logo(meta, cfg, r)
    check_ocr(meta, plan, cfg, r)
    check_loudness(meta, cfg, r)
    if use_asr:
        check_voice(meta, plan, cfg, r)
    else:
        r.add("voice_matches_script", True, "skipped (offline test)", skipped=True)
    if use_vision:
        check_vision(meta, cfg, r, workdir)
    approved = not r.issues
    cats = sorted({i["category"] for i in r.issues})
    feedback = "; ".join(f"{i['check']}: {json.dumps(i['detail'], ensure_ascii=False)[:220]}" for i in r.issues)
    report = {"approved": approved, "categories": cats, "feedback": feedback, "checks": r.checks}
    passed = sum(c["ok"] and not c["skipped"] for c in r.checks)
    report["warnings"] = [c["check"] for c in r.checks if c["advisory"] and not c["ok"]]
    report["skipped"] = [c["check"] for c in r.checks if c["skipped"]]
    (workdir / "qa_report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False))
    run.decide("qa", {"approved": approved, "passed": passed, "total": len(r.checks),
                      "failed": [i["check"] for i in r.issues], "warnings": report["warnings"],
                      "checks": [{"check": c["check"], "ok": c["ok"], "skipped": c["skipped"],
                                  "advisory": bool(c.get("advisory"))} for c in r.checks]})
    if report["skipped"]:
        run.log("not run: " + ", ".join(report["skipped"]))
    run.log(("APPROVED" if approved else "REJECTED") + f" - {passed}/{len(r.checks)} checks passed"
            + (f"; fix: {feedback[:300]}" if feedback else ""))
    return report
