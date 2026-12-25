"""Scriptwriter: narration plus on-screen content for one lesson."""

from __future__ import annotations

import ast
import re

from engine import scenes as SC

from . import budget, copyright_guard, editor, facts, lead_magnet, llm, memory, prompts, research
from .curriculum import need

SYSTEM = ("You write scripts for short technical Reels. Voice: a friendly senior engineer talking to one person. "
          "Plain words, concrete examples, no hype, no filler, no emojis. Every claim must be technically correct.")

NEEDS = {"code_walkthrough": "code", "real_project": "code", "client_scenario": "scenario",
         "adhoc_incident": "scenario", "complex_problem": "scenario"}


def check(lesson: dict, pack: dict | None = None):
    def _check(d: dict) -> None:
        sc = d.get("scenes")
        for s in sc if isinstance(sc, list) else []:
            if isinstance(s, dict):
                s["type"] = str(s.get("type", "")).lower().strip()
                if isinstance(s.get("content"), dict) and s["type"] == "code":
                    s["content"].setdefault("highlight", [])
        # Headings only: strip any 'Lesson 21:' label from narration,
        # on-screen content and caption before anything is rendered/spoken.
        for s in sc if isinstance(sc, list) else []:
            if isinstance(s, dict):
                if isinstance(s.get("narration"), str):
                    s["narration"] = lead_magnet.strip_lesson_label(s["narration"])
                if isinstance(s.get("content"), dict):
                    s["content"] = lead_magnet.strip_lesson_labels(s["content"])
        if isinstance(d.get("caption"), str):
            d["caption"] = lead_magnet.strip_lesson_label(d["caption"])
        if isinstance(d.get("hashtags"), str):
            d["hashtags"] = [h for h in re.split(r"[\s,#]+", d["hashtags"]) if h]
        need(isinstance(sc, list) and 5 <= len(sc) <= 9, "5-9 scenes required")
        for i, s in enumerate(sc):
            need(s.get("type") != "hook", "do not write the hook scene; it is added separately")
            SC.check_scene(s, f"scenes[{i}]")
            cap = 41 if s["type"] == "recap" else 32  # recap also carries the spoken CTA
            need(len(s["narration"].split()) <= cap, f"scenes[{i}] narration over {cap - 2} words - split the scene")
        need(sc[-1]["type"] == "recap", "last scene must be recap")
        # Spoken CTA enforcement (prompt asks for it; this guarantees it):
        # recap narration ends "Comment KEYWORD for the free PDF, and follow
        # @dataaimentor." with this lesson's caption keyword. Appended/fixed
        # deterministically if the model omitted it or used a stale keyword.
        lead_magnet.ensure_spoken_cta(d, lesson)
        allowed = facts.allowed_from(lesson)
        for i, s in enumerate(sc):
            if s["type"] in ("code", "terminal"):
                continue
            bad = facts.invented(" ".join(SC.on_screen_text(s)), allowed)
            need(not bad, f"scenes[{i}] shows numbers that are not in the lesson plan ({', '.join(sorted(bad))}); "
                          "do not invent statistics - use a non-numeric scene or a qualitative contrast")
        words = sum(len(s["narration"].split()) for s in sc)
        need(80 <= words <= 154, f"total narration must be 85-140 words + spoken CTA, got {words}")
        req = NEEDS.get(lesson["kind"])
        if req:
            need(any(s["type"] == req for s in sc), f"a {lesson['kind']} lesson needs a {req} scene")
        for s in sc:
            if s["type"] == "code" and s["content"].get("filename", "").endswith(".py"):
                try:
                    ast.parse("\n".join(s["content"]["lines"]))
                except SyntaxError as exc:
                    raise ValueError(f"python in code scene does not parse: {exc}")
        need(isinstance(d.get("caption"), str) and 40 <= len(d["caption"]) <= 2200, "caption 80-1200 chars")
        tags = d.get("hashtags")
        need(isinstance(tags, list) and 3 <= len(tags) <= 15, "5-8 hashtags")
        d["hashtags"] = tags[:8]
        if not isinstance(d.get("sources", []), list):
            d["sources"] = [d["sources"]]
        copyright_guard.check_script(d, pack or {})
    return _check


def write(lesson: dict, pos: dict, course_title: str, run, feedback: str = "", pack: dict | None = None) -> dict:
    prompt = prompts.render(
        "scriptwriter", course_title=lead_magnet.strip_lesson_label(course_title), module=lesson["module_title"],
        topic=lead_magnet.strip_lesson_label(lesson["topic_title"]), subtopic=lesson["subtopic_title"],
        lesson_title=lead_magnet.strip_lesson_label(lesson["title"]),
        kind=lesson["kind"], angle=lesson.get("angle", ""), key_points="; ".join(lesson["key_points"]),
        code_hint=("Code to show: " + lesson["code_hint"]) if lesson.get("code_hint") else "",
        scenario=("Scenario: " + lesson["scenario"]) if lesson.get("scenario") else "",
        prev=lead_magnet.strip_lesson_label(pos.get("prev") or "") or "none - this opens the course",
        next=lead_magnet.strip_lesson_label(pos.get("next") or "") or "to be announced",
        scene_guide=SC.GUIDE,
        keyword=lead_magnet.reel_offer(lesson, lead_magnet.load_registry())["keyword"],
        spoken_cta=lead_magnet.spoken_cta(lesson),
        feedback=("REVISION NOTES from Video QA - fix these: " + feedback) if feedback else "")
    notes = memory.recall(f"{lesson['title']} {lesson['topic_title']} {lesson['kind']} script on-screen text",
                          ["qa_lesson", "audience_insight", "style_rule", "fact", "taught"])
    if notes:
        prompt += "\n\n" + memory.as_prompt(notes) + "\nUse these where they apply; never repeat a lesson already taught."
        run.decide("recalled", [n["id"] for n in notes])
    if pack and pack.get("facts"):
        prompt += "\n\n" + research.as_prompt(pack)
        run.decide("research_facts", len(pack["facts"]))
    data = llm.ask_json(prompt, check(lesson, pack), system=SYSTEM, temperature=0.65)
    if not feedback:  # QA revisions already carry concrete notes; the editor reviews first drafts only
        data = _edit(lesson, prompt, data, run, pack)
    data["hashtags"] = [re.sub(r"[^A-Za-z0-9_]", "", h) for h in data["hashtags"] if h]
    run.decide("format", {"format": data.get("format"), "device": data.get("device")})
    run.log(f"[{data.get('format', '?')} / {data.get('device', '?')}] {len(data['scenes'])} scenes, {sum(len(s['narration'].split()) for s in data['scenes'])} words: "
            + " > ".join(s["type"] for s in data["scenes"]))
    return data


def _edit(lesson: dict, prompt: str, draft: dict, run, pack: dict | None = None) -> dict:
    """One Editor round on half the lessons: critique the draft, revise once if asked."""
    lid = lesson.get("id", lesson["title"])
    arm = editor.arm(lid)
    meta = {"critique": arm}
    if arm == "on":
        ok, why = editor.affordable(lid)
        if not ok:
            meta.update(critique="skipped", critique_reason=why)
    if meta["critique"] == "on":
        try:
            note = editor.critique(lesson, draft, lesson.get("research_text", ""))
        except Exception as exc:  # noqa: BLE001 - a failed critique never costs the draft
            run.log(f"editor unavailable ({type(exc).__name__}); keeping the draft")
            meta.update(critique="skipped", critique_reason="editor failed")
            note = None
        if note and note["verdict"] == "revise":
            notes = " ".join(note["points"])
            try:
                draft = llm.ask_json(prompt + "\n\nEDITOR NOTES on your previous draft - apply every point: " + notes
                                     + "\nPrevious draft: " + editor._compact(draft),
                                     check(lesson, pack), system=SYSTEM, temperature=0.5)
                meta["critique_points"] = len(note["points"])
                run.log(f"editor: {len(note['points'])} fixes applied: {notes[:200]}")
            except Exception as exc:  # noqa: BLE001 - BudgetExceeded or a bad rewrite: ship the draft
                meta.update(critique_points=len(note["points"]), critique_reason=f"revision failed: {type(exc).__name__}")
                run.log("editor revision failed; keeping the first draft")
        elif note:
            meta["critique_points"] = 0
            run.log("editor: draft ships as written")
    run.decide("critique", meta)
    draft["meta"] = {**(draft.get("meta") or {}), **meta}
    return draft


def patch(lesson: dict, script: dict, notes: dict[int, list[str]], run) -> dict:
    """Rewrite only the scenes Video QA flagged, instead of the whole script.

    notes maps a script scene index to QA's findings for it. The model sees the
    flagged scenes alone (plus the scene guide), so a revision costs a fraction
    of a full rewrite; the merged script must still pass every script rule.
    """
    import json

    flagged = {i: script["scenes"][i] for i in sorted(notes) if 0 <= i < len(script["scenes"])}
    if not flagged:
        return script
    issues = "\n".join(f"- scene {i}: " + "; ".join(n)[:400] for i, n in notes.items() if i in flagged)
    prompt = (
        "Video QA rejected these scenes of a short technical reel because their on-screen text did not fit. "
        "Rewrite each one so it fits: keep the scene type, keep the meaning and the narration's facts, and make "
        "the on-screen text shorter (fewer or shorter items, shorter headline). Narration may stay as it is.\n\n"
        f"Lesson: {lesson['title']}\nQA findings:\n{issues}\n\n"
        f"Scenes (JSON, keyed by index):\n{json.dumps({str(i): s for i, s in flagged.items()}, ensure_ascii=False)}\n\n"
        f"{SC.GUIDE}\n\n"
        'Return {"scenes": {"<index>": <rewritten scene object>, ...}} with exactly the indices above.')
    full_check = check(lesson)

    def _check(d: dict) -> None:
        got = d.get("scenes")
        need(isinstance(got, dict) and set(got) == {str(i) for i in flagged},
             f"scenes must be an object with keys {sorted(str(i) for i in flagged)}")
        merged = {**script, "scenes": list(script["scenes"])}
        for k, sc in got.items():
            need(isinstance(sc, dict), f"scene {k} must be an object")
            sc.setdefault("type", flagged[int(k)]["type"])
            merged["scenes"][int(k)] = sc
        full_check(merged)
        d["_merged"] = merged

    data = llm.ask_json(prompt, _check, system=SYSTEM, temperature=0.4)
    run.decide("patched_scenes", sorted(flagged))
    run.log(f"rewrote only scene(s) {', '.join(str(i) for i in flagged)} after QA feedback")
    return data["_merged"]
