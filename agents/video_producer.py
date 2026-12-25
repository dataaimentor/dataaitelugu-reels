"""Video Producer: assembles the plan (hook + script + design) and renders it."""

from __future__ import annotations

from pathlib import Path

from engine import render as R

from . import lead_magnet


def assemble(lesson: dict, pos: dict, course_title: str, hook: dict, script: dict, art: dict, voice: str) -> dict:
    # Headings only: no "Lesson 21:" label in spoken narration or overlay.
    scenes = lead_magnet.strip_lesson_labels([hook] + [s for s in script["scenes"]])
    hook = scenes[0]
    for s in scenes:
        s.setdefault("content", {})
    if hook["type"] == "cover":
        compact = int(hook.get("compact") or 0)  # set by a revision when the cover's words did not fit
        content = dict(hook["content"])
        if compact < 1:
            content["kicker"] = lead_magnet.strip_lesson_label(lesson["topic_title"])[:48]
        else:
            content.pop("kicker", None)
        if compact >= 2:
            content.pop("sticker", None)
        hook["content"] = content
    plan = {
        "lesson_id": lesson["id"],
        "title": lead_magnet.strip_lesson_label(lesson["title"]),
        "series_label": lead_magnet.strip_lesson_label(course_title),
        "design": art["design"], "voice": voice,
        "series": lesson.get("series", "explainer"), "day": lesson.get("day"),
        "scenes": [{"type": s["type"], "narration": s["narration"], "say": s.get("say", ""), "content": s["content"],
                    "art": (art.get("scene_files") or [None] * len(scenes))[i] if i < len(art.get("scene_files") or []) else None,
                    "mascot": (art.get("scene_plan") or [{}] * len(scenes))[i].get("mascot", "none")
                    if i < len(art.get("scene_plan") or []) else "none",
                    **{k: s[k] for k in ("sticker", "sfx", "emotion") if s.get(k)}}
                   for i, s in enumerate(scenes)],
        "pillar": lesson.get("pillar", "concept_everyday"),
    }
    if hook["type"] == "cover" and int(hook.get("compact") or 0) >= 3 and plan["scenes"]:
        plan["scenes"][0]["art"] = None   # last resort: the plain cover, without the designed plate
    return plan


def produce(plan: dict, out_dir: Path, cfg: dict, run, use_tts: bool = True) -> dict:
    meta = R.render(plan, out_dir, cfg, use_tts=use_tts)
    run.decide("render", {"duration_sec": meta["duration"], "frames": meta["frames"], "voice": plan["voice"],
                          "voice_engine": meta.get("voice_engine"), "voice_tried": meta.get("voice_tried"),
                          "text_scale": meta["fit_k"]})
    run.log(f"rendered {meta['duration']}s, {meta['frames']} frames, voice {meta.get('voice_engine')} ({plan['voice']}), "
            f"text scale {min(meta['fit_k']):.2f}-{max(meta['fit_k']):.2f}")
    run.output(meta["video"])
    return meta
