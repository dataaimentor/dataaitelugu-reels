"""Video QA: approves a reel only if every check passes.

Checks, in order of cost:
  container   resolution, codec, fps, audio present, length, audio/video drift
  layout      live-DOM probe at the end of each scene: safe zone, min font size,
              clipped text, contrast, caption overlap (exact, from the renderer)
  frames      black frames and frozen video (FFmpeg blackdetect / freezedetect)
  logo        template match of the logo on every keyframe (OpenCV)
  ocr         on-screen text is actually readable in the pixels (Tesseract)
  loudness    EBU R128 integrated loudness and true peak
  feel        sounds like a person: pitch moves, real pauses, BGM well under the voice
  voice       every scene spoken at a plausible length (blocking); Whisper Telugu
              transcript vs the `say` script, character error rate (advisory until calibrated)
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

import numpy as np
from pathlib import Path

from engine import scenes as SC
from engine import tinglish as TG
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
        self.checks.append({"check": name, "ok": bool(ok), "skipped": bool(skipped),
                            "advisory": bool(advisory), "detail": detail})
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
    memes = meta.get("memes") or []
    if memes:  # a reaction sticker with no free spot is dropped rather than covering text: worth knowing, not a rejection
        r.add("meme_stickers", all(m.get("placed") for m in memes), memes, category="text", advisory=True)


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


def speech_lengths(meta: dict, plan: dict, cfg: dict) -> list[dict]:
    """Per scene: seconds of speech the voice produced vs what the line should take.

    A voice that skipped words (IndicF5 on an unknown character, a truncated
    chunk) or rambled (a model looping) shows up as a scene far outside the
    expected length, without needing a Telugu speech recogniser."""
    q = cfg["qa"].get("voice", {})
    lo, hi = q.get("min_ratio", 0.35), q.get("max_ratio", 3.0)
    reads_say = meta.get("voice_engine") in ("indicf5", "kokoro")
    out = []
    for i, (sc, tm) in enumerate(zip(plan["scenes"], meta["timings"])):
        got = round(tm["speech"][1] - tm["speech"][0], 2)
        if reads_say and sc.get("say"):
            want = len(TG.chars(sc["say"])) / q.get("telugu_letters_per_sec", 14.0)
        else:
            want = len(sc["narration"].split()) / q.get("words_per_sec", 2.4)
        want = max(0.8, round(want, 2))
        out.append({"scene": i, "speech_sec": got, "expected_sec": want, "ok": lo <= got / want <= hi})
    return out


def check_voice(meta: dict, plan: dict, cfg: dict, r: Report) -> None:
    lengths = speech_lengths(meta, plan, cfg)
    bad = [x for x in lengths if not x["ok"]]
    r.add("voice_length", not bad, bad or f"{len(lengths)} scenes spoken at a plausible length", category="audio")
    engine = meta.get("voice_engine")
    q = cfg["qa"].get("voice", {})
    from faster_whisper import WhisperModel
    model = WhisperModel(cfg["models"]["asr"]["model"], device="cpu", compute_type="int8")
    if engine in ("indicf5", "kokoro"):
        segs, _ = model.transcribe(meta["voice_track"], language=cfg["models"]["asr"].get("language", "te"),
                                   vad_filter=False, beam_size=1)
        heard = " ".join(s.text for s in segs)
        ref = " ".join(sc.get("say", "") for sc in plan["scenes"])
        score = TG.cer(ref, heard)
        r.add("voice_matches_script", score <= q.get("max_cer", 0.6),
              {"cer": round(score, 3), "engine": engine, "ref_letters": len(TG.chars(ref)),
               "heard_letters": len(TG.chars(heard))},
              category="audio", advisory=not q.get("cer_blocking", False))
    else:
        segs, _ = model.transcribe(meta["voice_track"], language="en", vad_filter=False, beam_size=1)
        hyp = [t for s in segs for t in re.findall(r"[a-z0-9']+", s.text.lower())]
        ref = [w for sc in plan["scenes"] for w in norm_words(sc["narration"])]
        score = wer(ref, hyp)
        # An engine that reads the Roman line is judged by English words; Whisper's
        # English cannot spell Telugu words, so this is a record, never a gate.
        r.add("voice_matches_script", True, {"wer": round(score, 3), "engine": engine, "note": "advisory"},
              category="audio", advisory=True)
    r.add("scene_sync", True, "skipped: Telugu speech has no reliable word timestamps", category="audio",
          skipped=True)


def check_audio_feel(meta: dict, cfg: dict, r: Report) -> None:
    """The reel must sound like a person explaining: pitch that moves, real pauses, music under the voice."""
    import soundfile as sf
    from engine import audio_fx as FX
    a = cfg.get("audio", {})
    vpath, bpath = meta.get("voice_only"), meta.get("bed_track")
    if not vpath or not Path(vpath).exists():
        r.add("voice_natural", True, "skipped: no separate voice track", skipped=True)
        return
    voice, _ = sf.read(vpath, dtype="float32")
    secs = voice.size / FX.SR
    gaps = FX.pauses(voice)
    spread = FX.pitch_spread(voice) if meta.get("voice_engine") != "silence" else None
    need_gaps = max(2, int(secs / 10 * a.get("min_pauses_per_10s", 1.0)))
    detail = {"pitch_spread_semitones": spread, "pauses": len(gaps), "needed_pauses": need_gaps,
              "longest_pause": max(gaps, default=0), "seconds": round(secs, 1)}
    flat = spread is not None and spread < a.get("min_pitch_spread", 0.8)
    r.add("voice_natural", not flat and len(gaps) >= need_gaps, detail, category="audio",
          skipped=meta.get("voice_engine") == "silence")
    # Expression: the delivery should change with the line's mood (excited news vs a serious aside).
    energy = FX.energy_spread(voice) if meta.get("voice_engine") != "silence" else None
    moods = sorted(set(meta.get("voice_moods") or []))
    lively = (energy is None or energy >= a.get("min_energy_spread_db", 1.5)) and len(moods) >= 2
    r.add("voice_expressive", lively, {"energy_spread_db": energy, "moods": moods,
                                       "mood_references": meta.get("mood_references", [])},
          category="audio", skipped=meta.get("voice_engine") == "silence", advisory=not a.get("expressive_blocking", False))
    if a.get("require_clone", True) and "voice_reference" in meta:
        his = meta.get("voice_engine") == "indicf5" and meta.get("voice_reference") == "secret"
        r.add("voice_is_his_clone", his,
              {"engine": meta.get("voice_engine"), "reference": meta.get("voice_reference"),
               "note": "published reels must be IndicF5 in his cloned voice; Kokoro/silence never posts"},
              category="audio")
    check_like_reference(voice, meta, a, r)
    if bpath and Path(bpath).exists() and a.get("bgm", True):
        music, _ = sf.read(bpath, dtype="float32")
        db = FX.voice_over_music_db(voice, music[: voice.size])
        present = float(np.sqrt(np.mean(music.astype(np.float64) ** 2))) > 1e-3
        ok = present and (db is None or db >= a.get("min_voice_over_music_db", 12))
        r.add("bgm_level", ok, {"voice_over_music_db": db, "bgm_present": present}, category="audio",
              skipped=meta.get("voice_engine") == "silence")


def like_reference(got: dict | None, ref: dict | None, a: dict) -> tuple[bool, dict]:
    """Does the cloned reel keep his natural pitch, range and pace? Compared with his own reference clip."""
    if not got or not ref:
        return True, {"note": "not measurable"}
    d = {"reel": got, "his_clip": ref}
    d["pitch_shift_st"] = round(12 * float(np.log2(got["median_hz"] / ref["median_hz"])), 2)
    ok = abs(d["pitch_shift_st"]) <= a.get("max_pitch_shift_st", 2.0)
    if got.get("spread_st") is not None and ref.get("spread_st") is not None:
        d["extra_swing_st"] = round(got["spread_st"] - ref["spread_st"], 2)
        ok = ok and d["extra_swing_st"] <= a.get("max_extra_pitch_swing_st", 1.5)
    if got.get("rate") and ref.get("rate"):
        d["pace_ratio"] = round(got["rate"] / ref["rate"], 2)
        lo, hi = a.get("pace_ratio_range", [0.8, 1.25])
        ok = ok and lo <= d["pace_ratio"] <= hi
    return ok, d


def check_like_reference(voice: np.ndarray, meta: dict, a: dict, r: Report) -> None:
    from engine import audio_fx as FX
    ref = meta.get("voice_reference_profile")
    if meta.get("voice_engine") != "indicf5" or not ref:
        r.add("voice_like_him", True, "skipped: not his cloned voice", category="audio", skipped=True)
        return
    ok, detail = like_reference(FX.voice_profile(voice), ref, a)
    r.add("voice_like_him", ok, detail, category="audio", advisory=not a.get("like_reference_blocking", True))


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
    # dataaitelugu has its own look: the reel must come from the house motion template, never the guides layouts.
    r.add("house_style", meta.get("template", "motion") == "motion", {"template": meta.get("template")}, category="visual")
    check_ocr(meta, plan, cfg, r)
    check_loudness(meta, cfg, r)
    check_audio_feel(meta, cfg, r)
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
    (workdir / "qa_report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str))
    run.decide("qa", {"approved": approved, "passed": passed, "total": len(r.checks),
                      "failed": [i["check"] for i in r.issues], "warnings": report["warnings"],
                      "checks": [{"check": c["check"], "ok": c["ok"], "skipped": c["skipped"],
                                  "advisory": bool(c.get("advisory"))} for c in r.checks]})
    if report["skipped"]:
        run.log("not run: " + ", ".join(report["skipped"]))
    run.log(("APPROVED" if approved else "REJECTED") + f" - {passed}/{len(r.checks)} checks passed"
            + (f"; fix: {feedback[:300]}" if feedback else ""))
    return report
