"""Workflow steps. Each function is one step of a GitHub Actions job, so the
Actions UI (and the dashboard) shows exactly which agent is working.

plan      Supervisor + Topic Scout: fill backlog, claim lessons, assign design lanes
script    Scriptwriter
hook      Hook Specialist
art       Art Director
render    Video Producer
qa        Video QA
revise    QA feedback loop, routed by what failed (bounded, and within the lesson's token budget):
          text that did not fit  -> rewrite only those scenes (not the whole script)
          contrast / OCR / logo  -> new design from the Art Director, same illustrations
          audio                  -> next voice
          length                 -> full script rewrite (the only case that needs one)
          anything else          -> re-render only, no model calls
finalize  package the approved reel + a small result file for the collect job
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import zlib
from pathlib import Path

from engine import design as D

from . import art_director, budget, content_strategist, copyright_guard, design_agent, hook_specialist, lead_magnet, memory, research, scriptwriter, series, store, topic_scout, video_producer, video_qa
from . import curriculum as C
from .events import agent


def work(lesson_id: str) -> Path:
    p = store.OUT / "lessons" / lesson_id
    p.mkdir(parents=True, exist_ok=True)
    return p


def _load(lesson_id: str, name: str):
    return store.read_json(work(lesson_id) / f"{name}.json")


def _save(lesson_id: str, name: str, data) -> None:
    store.write_json(work(lesson_id) / f"{name}.json", data)


def history(name: str) -> list:
    return store.read_json(store.STATE / f"{name}.json", [])


def ready_count() -> int:
    return len(list((store.STATE / "ready").glob("*.json")))


def gh_output(**kv) -> None:
    path = os.environ.get("GITHUB_OUTPUT")
    lines = [f"{k}={v if isinstance(v, str) else json.dumps(v)}" for k, v in kv.items()]
    if path:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
    print("\n".join(lines))


def plan(count: int | None = None) -> list[str]:
    cfg = store.config()
    with agent("supervisor", "pre-flight") as sup:
        have = ready_count()
        want = count if count is not None else max(0, cfg["buffer"]["target_ready_reels"] - have)
        want = min(want, cfg["buffer"]["max_reels_per_produce_run"])
        fit, left = budget.reels_that_fit(want)
        sup.decide("token_budget", {"used_today": budget.used_today(), "left_today": left,
                                    "per_lesson": budget.cfg()["max_tokens_per_lesson"], "reels_that_fit": fit})
        if fit < want:
            sup.log(f"token budget: {left} tokens left today, enough for {fit} of {want} reels")
            want = fit
        keys = [k for k in ("FREELLMAPI_API_KEY", "GROQ_API_KEY", "NVIDIA_API_KEY", "CLOUDFLARE_API_TOKEN", "MISTRAL_API_KEY",
                            "SAMBANOVA_API_KEY", "GEMINI_API_KEY", "ZAI_API_KEY", "OPENROUTER_API_KEY",
                            "GITHUB_MODELS_TOKEN", "GITHUB_TOKEN", "HF_TOKEN") if os.environ.get(k)]
        sup.decide("buffer", {"ready": have, "target": cfg["buffer"]["target_ready_reels"], "to_make": want})
        sup.decide("model_credentials", keys)
        if not keys and os.environ.get("AGENT_LLM") != "fake":
            raise RuntimeError("No model credentials: set GROQ_API_KEY and grant models: read")
        sup.log(f"buffer {have} ready, target {cfg['buffer']['target_ready_reels']} - making {want}")
    if want == 0:
        gh_output(matrix={"lesson": []}, count=0)
        return []
    scout = topic_scout.ensure_backlog(max(cfg["buffer"]["min_backlog_lessons"], want))
    dom, curq = scout["domain"], [dict(l) for l in scout["queue"]]
    q = pick_lessons(want, curq)
    q = series.assign(q)  # curriculum lessons: Day N/100 challenge or Tinglish explainer, by rotation
    course = C.load_course(dom["slug"])
    lanes = D.allocate_lanes(len(q), history("design_history"), seed=store.run_id() + store.stamp())
    ids = []
    with agent("supervisor", "hand-off") as sup:
        for lesson, lane in zip(q, lanes):
            C.claim(lesson["id"])
            pillar_lesson = lesson.get("domain") == "pillars"
            _save(lesson["id"], "lesson", {
                "lesson": lesson, "pos": content_strategist.position(lesson) if pillar_lesson else C.position(lesson),
                "course_title": content_strategist.LABELS[lesson["pillar"]] if pillar_lesson else course["title"],
                "lane": lane, "seed": f"{lesson['id']}:{store.run_id()}"})
            ids.append(lesson["id"])
        content_strategist.record(q)
        sup.decide("claimed", [f"{l.get('pillar')} / {series.label(l)}: {l['title']}" for l in q])
        sup.log(f"claimed {len(ids)} lessons from {dom['title']}")
    for lid in ids:
        step_research(lid)
    budget.scope(None)
    gh_output(matrix={"lesson": ids}, count=len(ids))
    return ids


def pick_lessons(want: int, curriculum_queue: list[dict]) -> list[dict]:
    """Content Strategist: one pillar per slot (config pillars weights), the curriculum queue as fallback."""
    q, taken = [], set()
    with agent("content_strategist", "pillar mix") as cs:
        plan_ = content_strategist.choose(want)
        cs.decide("pillar_plan", plan_)
        for p in plan_:
            lesson = content_strategist.take(p, cs, taken) if p != "concept_everyday" else None
            if lesson is None:
                lesson = next((l for l in curriculum_queue if l["id"] not in taken), None)
                if lesson is None:
                    continue
                if p != "concept_everyday":
                    cs.log(f"{p}: nothing ready, using the next curriculum lesson instead")
                lesson["pillar"] = "concept_everyday"
            q.append(lesson)
            taken.add(lesson["id"])
        cs.decide("pillars", [f"{l['pillar']}: {l['title']}" for l in q])
    return q


def step_research(lesson_id: str) -> dict:
    """Research Agent then Copyright Guard; never fails the plan (research is optional)."""
    budget.scope(lesson_id)
    L = _load(lesson_id, "lesson")
    pack: dict = {}
    try:
        with agent("research_agent", L["lesson"]["title"]) as run:
            pack = research.research(L["lesson"], run)
        if pack.get("facts"):
            with agent("copyright_guard", L["lesson"]["title"]) as guard:
                n = len(pack["facts"])
                pack = copyright_guard.approve_pack(pack, L["lesson"]["title"])
                guard.decide("approved", {"facts": len(pack["facts"]), "of": n,
                                          "sources": [f"{s['publisher']} ({s['use']})" for s in pack["sources"]]})
                guard.log(f"approved {len(pack['facts'])} of {n} facts from {len(pack['sources'])} sources")
    except Exception:  # noqa: BLE001 - logged by the agent context; the lesson goes on without research
        pack = {}
    L["research"] = pack
    L["lesson"]["research_text"] = research.as_text(pack)
    _save(lesson_id, "lesson", L)
    return pack


def step_script(lesson_id: str, feedback: str = "") -> dict:
    budget.scope(lesson_id)
    L = _load(lesson_id, "lesson")
    with agent("scriptwriter", L["lesson"]["title"]) as run:
        data = scriptwriter.write(L["lesson"], L["pos"], L["course_title"], run, feedback, L.get("research"))
    _save(lesson_id, "script", data)
    return data


def step_hook(lesson_id: str) -> dict:
    budget.scope(lesson_id)
    L, script = _load(lesson_id, "lesson"), _load(lesson_id, "script")
    with agent("hook_specialist", L["lesson"]["title"]) as run:
        hook = hook_specialist.write(L["lesson"], script, history("hook_history"), run)
    _save(lesson_id, "hook", hook)
    return hook


def step_art(lesson_id: str, feedback: str = "", keep_images: bool = False) -> dict:
    budget.scope(lesson_id)
    L, script, hook = _load(lesson_id, "lesson"), _load(lesson_id, "script"), _load(lesson_id, "hook")
    cfg = store.config()
    old = (_load(lesson_id, "art") or {}).get("scene_files") if keep_images else None
    with agent("art_director", L["lesson"]["title"]) as run:
        art = art_director.direct(L["lesson"], [hook] + script["scenes"], L["lane"], history("design_history"),
                                  L["seed"], run, feedback, cfg["qa"]["min_contrast"],
                                  script.get("format", ""), script.get("device", ""),
                                  cfg.get("art", {}).get("max_images_per_reel", 6))
        if old and len(old) == len(art["scene_plan"]):
            # redesign only: keep the illustrations already drawn instead of spending image quota again
            art["scene_files"] = [f if (f and sp["art"] and Path(f).exists()) else None
                                  for f, sp in zip(old, art["scene_plan"])]
            run.log("kept the existing illustrations; only the design changed")
        else:
            art["scene_files"] = illustrate(lesson_id, art, cfg, run)
        plate = design_agent.cover_plate(L["lesson"], L["pos"]["number"], art, work(lesson_id), design_agent.load_recent(), run)
        if plate:  # the designed plate (with the cover illustration composited in) becomes the cover background
            art["scene_files"] = [plate["file"]] + list(art["scene_files"][1:])
            art["template"] = plate["template"]
    _save(lesson_id, "art", art)
    return art


def illustrate(lesson_id: str, art: dict, cfg: dict, run) -> list:
    """Draw each planned illustration with the free image chain; a miss leaves that scene on the design background."""
    from engine import imagegen
    files, made, used = [], 0, set()
    if not cfg.get("art", {}).get("enabled", True):
        return [None] * len(art["scene_plan"])
    for i, sp in enumerate(art["scene_plan"]):
        if not sp["art"]:
            files.append(None)
            continue
        out = work(lesson_id) / "art" / f"scene_{i:02d}.jpg"
        got = imagegen.generate(f"{sp['art']}. Setting: {art['world']}", out,
                                seed=zlib.crc32(f"{lesson_id}:{i}".encode()) % 100000, log=run.log)
        files.append(str(out) if got else None)
        if got:
            made += 1
            used.add(f"{got['provider']}:{got['model']}")
    run.decide("illustrations", {"made": made, "planned": sum(bool(x["art"]) for x in art["scene_plan"]),
                                 "models": sorted(used)})
    run.log(f"illustrations: {made} drawn" + (f" with {', '.join(sorted(used))}" if used else " (no free image provider answered; design backgrounds used)"))
    return files


def step_render(lesson_id: str, use_tts: bool = True, voice: str | None = None) -> dict:
    L = _load(lesson_id, "lesson")
    cfg = store.config()
    voices = cfg["models"]["tts"]["voices"]
    voice = voice or voices[0]
    plan_ = video_producer.assemble(L["lesson"], L["pos"], L["course_title"], _load(lesson_id, "hook"),
                                    _load(lesson_id, "script"), _load(lesson_id, "art"), voice)
    _save(lesson_id, "plan", plan_)
    with agent("video_producer", L["lesson"]["title"]) as run:
        meta = video_producer.produce(plan_, work(lesson_id) / "render", cfg, run, use_tts)
    _save(lesson_id, "render_meta", meta)
    return meta


def step_qa(lesson_id: str, use_asr: bool = True, use_vision: bool = True) -> dict:
    budget.scope(lesson_id)
    L = _load(lesson_id, "lesson")
    with agent("video_qa", L["lesson"]["title"]) as run:
        plan_ = _load(lesson_id, "plan")
        rep = video_qa.review(_load(lesson_id, "render_meta"), plan_, store.config(),
                              work(lesson_id), run, use_asr, use_vision)
        learned = remember_qa(rep, plan_, L["lesson"]["title"])
        if learned:
            run.decide("remembered", learned)
    _save(lesson_id, "qa", rep)
    return rep


def remember_qa(rep: dict, plan_: dict, title: str) -> list[str]:
    """Turn a rejection into short, general lessons the creative agents recall next time."""
    if rep.get("approved"):
        return []
    types = [s.get("type", "?") for s in plan_.get("scenes", [])]
    notes = []
    for c in rep.get("checks", []):
        if c["ok"] or c["skipped"] or c.get("advisory"):
            continue
        if c["check"] == "layout" and isinstance(c.get("detail"), list):
            for item in c["detail"][:4]:
                sc = item.get("scene", -1)
                st = types[sc] if 0 <= sc < len(types) else "some"
                txt = str(item.get("text", ""))[:50]
                notes.append(f"Video QA rejected {item.get('kind', 'layout')} on a {st} scene"
                             + (f" (text: '{txt}', {len(str(item.get('text', '')))} chars)" if txt else "")
                             + "; keep that scene type's on-screen text shorter.")
        else:
            notes.append(f"Video QA rejected a reel on {c['check']}: {json.dumps(c.get('detail'), ensure_ascii=False)[:160]}")
    for n in dict.fromkeys(notes):
        try:
            memory.remember("qa_lesson", n, agent="video_qa", subject=title)
        except Exception:  # noqa: BLE001 - memory never stops QA
            pass
    return list(dict.fromkeys(notes))


# Layout findings that mean the words do not fit their box: only shorter text fixes them.
FIT_KINDS = {"content_overflow", "text_clipped", "outside_safe_zone", "caption_overlaps_content", "font_too_small"}
REDESIGN_CHECKS = {"ocr_readability", "logo", "vision_review"}
REVOICE_CHECKS = {"loudness", "voice_matches_script", "scene_sync", "voice_length", "voice_natural", "bgm_level"}


def route(rep: dict, hook_first: bool = True) -> dict:
    """Turn a QA report into the cheapest set of fixes."""
    failed = {c["check"]: c["detail"] for c in rep["checks"]
              if not c["ok"] and not c["skipped"] and not c.get("advisory")}
    notes: dict[int, list[str]] = {}
    redesign, cover = bool(failed.keys() & REDESIGN_CHECKS), False
    for item in failed.get("layout", []) if isinstance(failed.get("layout"), list) else []:
        kind, scene = item.get("kind"), item.get("scene", -1)
        if kind in FIT_KINDS:
            idx = scene - 1 if hook_first else scene  # plan scene 0 is the hook / cover
            if idx >= 0:
                notes.setdefault(idx, []).append(f"{kind}: {item.get('text', '')}".strip(": "))
            elif hook_first and scene == 0:
                cover = True   # the cover's words do not fit: drop its optional lines (kicker, then sticker)
        elif kind == "low_contrast":
            redesign = True
    return {"rewrite": "length" in failed, "patch": notes, "redesign": redesign, "cover": cover,
            "revoice": bool(failed.keys() & REVOICE_CHECKS), "failed": sorted(failed)}


def step_revise(lesson_id: str, use_tts: bool = True, use_asr: bool = True, use_vision: bool = True) -> dict:
    cfg = store.config()
    budget.scope(lesson_id)
    rep = _load(lesson_id, "qa")
    voices = cfg["models"]["tts"]["voices"]
    plan_ = _load(lesson_id, "plan")
    voice = plan_["voice"]
    hook_first = bool(plan_["scenes"]) and plan_["scenes"][0]["type"] in ("cover", "hook")
    for attempt in range(cfg["qa"]["max_revisions"]):
        if rep["approved"]:
            break
        fix = route(rep, hook_first)
        with agent("supervisor", f"revision {attempt + 1}") as sup:
            sup.decide("revision", {"attempt": attempt + 1, "failed": fix["failed"],
                                    "plan": {k: (sorted(v) if k == "patch" else v) for k, v in fix.items() if k != "failed"},
                                    "tokens_left": budget.left_for_lesson(lesson_id)})
            sup.log(f"QA rejected ({', '.join(fix['failed'])}); "
                    + ("full rewrite" if fix["rewrite"] else f"patch scenes {sorted(fix['patch'])}" if fix["patch"] else "no text change")
                    + ("; compact cover" if fix["cover"] else "")
                    + ("; redesign" if fix["redesign"] else "") + ("; new voice" if fix["revoice"] else ""))
        try:
            if fix["rewrite"]:
                step_script(lesson_id, rep["feedback"] + " Shorten on-screen text where it overflowed.")
            elif fix["patch"]:
                L, script = _load(lesson_id, "lesson"), _load(lesson_id, "script")
                with agent("scriptwriter", L["lesson"]["title"]) as run:
                    _save(lesson_id, "script", scriptwriter.patch(L["lesson"], script, fix["patch"], run))
            if fix["cover"]:
                hook = _load(lesson_id, "hook")
                # first try: drop the kicker; second (max_revisions is small): drop the sticker and the plate too
                hook["compact"] = 1 if not hook.get("compact") else 3
                _save(lesson_id, "hook", hook)
            if fix["redesign"]:
                step_art(lesson_id, rep["feedback"], keep_images=True)
        except Exception as exc:  # noqa: BLE001 - a failed fix (incl. BudgetExceeded) ends the loop, not the job
            with agent("supervisor", f"revision {attempt + 1} stopped") as sup:
                sup.log(f"stopping revisions: {type(exc).__name__}: {str(exc)[:240]}")
            break
        if fix["revoice"]:
            voice = voices[(voices.index(voice) + 1) % len(voices)] if voice in voices else voices[0]
        step_render(lesson_id, use_tts, voice)
        rep = step_qa(lesson_id, use_asr, use_vision)
    return rep


def finalize(lesson_id: str) -> dict:
    L, rep = _load(lesson_id, "lesson"), _load(lesson_id, "qa")
    pkg = store.OUT / "package" / lesson_id
    result = {"lesson_id": lesson_id, "title": L["lesson"]["title"], "domain": L["lesson"]["domain"],
              "approved": rep["approved"], "run_id": store.run_id(), "finished": store.stamp(),
              "series": L["lesson"].get("series", "explainer"), "day": L["lesson"].get("day"),
              "season": L["lesson"].get("season"), "pillar": L["lesson"].get("pillar", "concept_everyday")}
    if rep["approved"]:
        pkg.mkdir(parents=True, exist_ok=True)
        script, art, hook = _load(lesson_id, "script"), _load(lesson_id, "art"), _load(lesson_id, "hook")
        render_dir = work(lesson_id) / "render"
        shutil.copy(render_dir / "reel.mp4", pkg / "reel.mp4")
        shutil.copy(render_dir / "cover.jpg", pkg / "cover.jpg")
        first = hook.get("meta", {}).get("cover_title", "")
        creds = copyright_guard.credits(script, L.get("research") or {})
        caption = (first + "\n\n" if first else "") + script["caption"].strip() + "\n\n" + \
            " ".join("#" + h for h in script["hashtags"])
        # One comment ask: this lesson's specific keyword + per-reel PDF
        # (docs/reel-<keyword>.pdf). agents/dm_responder.py
        # DMs that PDF to anyone who comments the keyword, with the generic
        # catalog as fallback. The PDF rides the result artifact to collect,
        # which copies it into docs/ for the state commit (Pages then serves it).
        offer = lead_magnet.reel_offer(L["lesson"], lead_magnet.load_registry(store.STATE))
        if offer.get("specific"):
            try:
                pdf_path, offer["pages"] = lead_magnet.ensure_reel_pdf(
                    store.ROOT, L["lesson"], offer, script)
                shutil.copy(pdf_path, pkg / offer["pdf"])
                results_dir = store.OUT / "results"
                results_dir.mkdir(parents=True, exist_ok=True)
                shutil.copy(pdf_path, results_dir / offer["pdf"])
            except Exception as exc:  # noqa: BLE001 - spoken CTA already says this keyword
                # Keep caption == spoken keyword here; collect regenerates
                # the PDF into docs/ and the publisher verifies it (generic
                # catalog fallback) before the caption is published. Loud,
                # never silent.
                print(f"::warning::per-reel PDF for {lesson_id} ({offer.get('pdf')}) "
                      f"failed at produce ({type(exc).__name__}: {exc}); "
                      "collect/publisher must regenerate it before publish")
        caption = lead_magnet.with_caption_cta(caption, L["lesson"], offer)
        caption = copyright_guard.caption_with_credits(caption, creds)
        store.write_json(pkg / "credits.json", creds)
        (pkg / "caption.txt").write_text(caption, encoding="utf-8")
        shutil.copy(work(lesson_id) / "qa_report.json", pkg / "qa_report.json")
        shutil.copy(work(lesson_id) / "plan.json", pkg / "plan.json")
        result.update(sha256=hashlib.sha256((pkg / "reel.mp4").read_bytes()).hexdigest(),
                      artifact=f"reel-{lesson_id}", fingerprint=art["fingerprint"],
                      hook={"spoken": hook["narration"], **hook.get("meta", {})},
                      caption_preview=caption[:160], lead_magnet=offer,
                      series_label=_load(lesson_id, "plan")["series_label"],
                      voice_engine=(_load(lesson_id, "render_meta") or {}).get("voice_engine"),
                      meta={"format": script.get("format"), "device": script.get("device"),
                            "sources": len(creds), "template": art.get("template"), **(script.get("meta") or {})})
    store.write_json(store.OUT / "results" / f"{lesson_id}.json", result)
    return result
