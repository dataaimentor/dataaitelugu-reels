"""Art Director: writes the visual brief (the prompt for the reel's structure)
and turns it into a concrete design spec the renderer follows.

Variety is enforced in code, not left to the model: each reel in a batch gets
its own lane, and any dimension that repeats recent reels is changed.
"""

from __future__ import annotations

from engine import design as D

from . import lead_magnet, llm, prompts, series, store
from .curriculum import need

SYSTEM = ("You are an art director for a technical education channel on Instagram Reels. You design clean, "
          "legible, modern motion graphics. Every reel must look distinct while staying on-brand and readable on a phone.")


def repair(d: dict) -> None:
    for key, opts in D.ENUMS.items():
        v = str(d.get(key, "")).strip().lower().replace(" ", "-")
        d[key] = v if v in opts else (v.replace("-", "_") if v.replace("-", "_") in opts else opts[0])
    for key, lo, hi, dflt in (("base_hue", 0, 359, 200), ("accent_offset", 60, 240, 150)):
        try:
            d[key] = min(hi, max(lo, float(d.get(key))))
        except (TypeError, ValueError):
            d[key] = dflt
    if not str(d.get("concept", "")).strip():
        d["concept"] = "clear technical explainer"


def plan_scenes(d: dict, scenes: list[dict], max_images: int) -> list[dict]:
    """Normalise per-scene art/mascot choices; code decides the hard limits."""
    raw = d.get("scenes") if isinstance(d.get("scenes"), list) else []
    out, images, bigs = [], 0, 0
    for i, sc in enumerate(scenes):
        e = raw[i] if i < len(raw) and isinstance(raw[i], dict) else {}
        art = str(e.get("art") or "").strip() or None
        masc = str(e.get("mascot", "")).lower().strip()
        if sc["type"] in ("code", "terminal"):
            art, masc = None, "none"
        if sc["type"] == "cover":
            masc = "big"
            art = art or f"an inviting establishing view of {d.get('world', 'a modern data engineering workspace')}"
        if art and images >= max_images:
            art = None
        images += bool(art)
        if masc == "big":
            bigs += 1
            if bigs > 2:
                masc = "corner"
        out.append({"art": art, "mascot": masc if masc in ("big", "corner", "none") else "corner"})
    return out


def check(d: dict) -> None:
    repair(d)
    for key, opts in D.ENUMS.items():
        need(d.get(key) in opts, f"{key} must be one of {opts}")
    need(isinstance(d.get("base_hue"), (int, float)) and 0 <= d["base_hue"] < 360, "base_hue 0-359")
    need(isinstance(d.get("accent_offset"), (int, float)) and 60 <= d["accent_offset"] <= 240, "accent_offset 60-240")
    need(isinstance(d.get("brief"), str) and 25 <= len(d["brief"].split()) <= 220, "brief: 70-130 words")
    need(isinstance(d.get("concept"), str) and d["concept"].strip(), "concept required")


def direct(lesson: dict, script_scenes: list[dict], lane: dict, recent: list[dict], seed: str, run,
           feedback: str = "", min_contrast: float = 4.5, fmt: str = "", device: str = "",
           max_images: int = 6) -> dict:
    recent_txt = "\n".join(f"- {r.get('layout')}, {r.get('font_pair')}, {r.get('transition')}, {r.get('background')}, "
                           f"{r.get('caption_style')}, {r.get('hue_family')}" for r in recent[-6:]) or "- none"
    prompt = prompts.render(
        "art_director", lesson_title=lead_magnet.strip_lesson_label(lesson["title"]), kind=lesson["kind"],
        topic=lead_magnet.strip_lesson_label(lesson["topic_title"]),
        format=fmt or "free", device=device or "free", scene_list=", ".join(s["type"] for s in script_scenes),
        layout=lane["layout"], font_pair=lane["font_pair"], mood=lane["mood"], base_hue=lane["base_hue"],
        backgrounds=D.BACKGROUNDS, transitions=D.TRANSITIONS, captions=D.CAPTIONS, motions=D.MOTIONS,
        corners=D.CORNERS, recent=recent_txt, series_note=series.note(lesson),
        feedback=("QA feedback on the last render - fix it: " + feedback) if feedback else "")

    def checked(d):
        d.setdefault("layout", lane["layout"])
        d.setdefault("font_pair", lane["font_pair"])
        d.setdefault("mood", lane["mood"])
        check(d)
    d = llm.ask_json(prompt, checked, system=SYSTEM, temperature=0.85)
    design = {k: d[k] for k in ("layout", "font_pair", "mood", "background", "transition", "caption_style",
                                "motion", "logo_corner")}
    design.update(layout=lane["layout"], font_pair=lane["font_pair"],
                  mood=D.LAYOUT_MOODS.get(lane["layout"], lane["mood"]),
                  base_hue=float(d["base_hue"]), accent_offset=float(d["accent_offset"]))
    if design["layout"] in D.LAYOUT_FONTS:
        design["font_pair"] = D.LAYOUT_FONTS[design["layout"]]
    if "contrast" in feedback or "caption" in feedback:
        design["caption_style"] = "block" if design["caption_style"] != "block" else "lower"
    design, changes = D.enforce_variety(design, recent, seed)
    hues = (store.config().get("brand") or {}).get("palette_hues") or []
    if hues:  # the channel's own colours (logo navy and violet); everything else still varies
        design, more = D.apply_brand_hues(design, recent, hues, seed)
        changes += more
    design["palette"] = D.build_palette(design["base_hue"], design["mood"], design["accent_offset"], min_contrast)
    worst = min(design["palette"]["checks"].values())
    need(worst >= min_contrast, f"palette contrast {worst} below {min_contrast}")
    fp = D.fingerprint(design)
    d["world"] = str(d.get("world") or "a modern data engineering workspace").strip()
    scene_plan = plan_scenes(d, script_scenes, max_images)
    run.decide("world", d["world"])
    run.decide("scene_plan", scene_plan)
    run.decide("concept", d["concept"])
    run.decide("brief", d["brief"])
    run.decide("design", {**fp, "motion": design["motion"], "mood": design["mood"], "palette": {
        k: design["palette"][k] for k in ("bg", "ink", "accent")}, "variety_changes": changes})
    run.log(f"{d['concept']} | {fp['layout']} / {fp['font_pair']} / {fp['transition']} / {fp['background']} "
            f"/ {design['mood']} {fp['hue_family']}" + (f" | adjusted: {'; '.join(changes)}" if changes else ""))
    return {"design": design, "fingerprint": fp, "fingerprint_id": D.fingerprint_id(fp),
            "concept": d["concept"], "brief": d["brief"], "world": d["world"], "scene_plan": scene_plan}
