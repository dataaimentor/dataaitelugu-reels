"""Deterministic stand-in for the model chain so the whole pipeline runs offline in tests."""

from __future__ import annotations

import itertools

_n = itertools.count()


def course(season: str = ""):
    mods = []
    for m in range(10):
        mods.append({"title": f"Module {m + 1}: Pipelines level {m + 1}{season}", "level": "foundation" if m < 3 else "advanced",
                     "topics": [{"title": f"{season or 'Batch'} ingestion pattern {m + 1}.{t + 1}", "goal": "Build and run it."}
                                for t in range(7)]})
    return {"title": "Data Engineering", "summary": "From files to platforms.", "modules": mods}


def topic():
    kinds = ["concept", "code_walkthrough", "adhoc_incident", "client_scenario", "real_project", "complex_problem"]
    subs = []
    k = 0
    for s in range(3):
        lessons = []
        for _ in range(3):
            kind = kinds[k % len(kinds)]
            k += 1
            lessons.append({"title": f"Idempotent loads lesson {k}", "kind": kind, "angle": "Reruns must not duplicate data.",
                            "key_points": ["Use a merge key", "Track a watermark", "Make writes atomic"],
                            "code_hint": "python upsert with a merge key" if kind in ("code_walkthrough", "real_project") else None,
                            "scenario": "Nightly job double-loaded orders after a retry" if kind in ("client_scenario", "adhoc_incident", "complex_problem") else None})
        subs.append({"title": f"Subtopic {s + 1}", "lessons": lessons})
    return {"subtopics": subs}


def script():
    return {"format": "Incident file", "device": "numbered swap", "scenes": [
        {"type": "replace", "narration": "First swap: reloads ki plain INSERT vaadakandi. Business key meeda MERGE vaadandi.",
         "say": "ఫస్ట్ స్వాప్: రీలోడ్స్ కి ప్లెయిన్ ఇన్సర్ట్ వాడకండి. బిజినెస్ కీ మీద మెర్జ్ వాడండి.", "emotion": "serious",
         "content": {"badge": "#01", "old": "INSERT", "new": "MERGE", "headline": "Reloads need ==MERGE==", "sub": "~~Append~~ upsert on a business key"}},
        {"type": "points", "narration": "Idempotent ante entha sarlu run chesina result okkate untundi.",
         "say": "ఐడెంపొటెంట్ అంటే ఎన్ని సార్లు రన్ చేసినా రిజల్ట్ ఒక్కటే ఉంటుంది.", "emotion": "calm",
         "content": {"headline": "Same input, same result", "items": ["Retries are normal", "Duplicates are silent", "Design for reruns"]}},
        {"type": "code", "narration": "Pattern idi: key meeda merge chestham, second run lo rows update avutayi.",
         "say": "ప్యాటర్న్ ఇది: కీ మీద మెర్జ్ చేస్తాం, సెకండ్ రన్ లో రోస్ అప్డేట్ అవుతాయి.", "emotion": "curious",
         "content": {"headline": "Upsert on a key", "filename": "load_orders.py", "lines": [
             "def load(rows, table):", "    for r in rows:", "        table.upsert(", "            key=r['order_id'],", "            values=r,", "        )"],
             "highlight": [3, 4], "note": "Key = business identity, not row number"}},
        {"type": "scenario", "narration": "Real incident: nightly job retry ayindi, dashboard lo revenue double ayindi.",
         "say": "రియల్ ఇన్సిడెంట్: నైట్లీ జాబ్ రీట్రై అయింది, డ్యాష్‌బోర్డ్ లో రెవెన్యూ డబుల్ అయింది.", "emotion": "surprised",
         "sticker": "Ayyo!", "sfx": "faah",
         "content": {"label": "Production incident", "headline": "Revenue doubled overnight", "problem": "Dashboard showed double revenue after a retry",
                     "cause": "Plain INSERT ran twice", "fix": "MERGE on order_id with a load watermark"}},
        {"type": "recap", "narration": "So gurtupettukondi: retries normal, key meeda merge cheyyandi.",
         "say": "సో గుర్తుపెట్టుకోండి: రీట్రైస్ నార్మల్, కీ మీద మెర్జ్ చేయండి.", "emotion": "excited",
         "content": {"headline": "Remember", "items": ["Expect retries", "Merge on a business key", "Track a watermark"], "cta": "Follow @dataaitelugu"}}],
        "caption": "Mee pipeline retry avutundi. Question okkate: mee data survive avutunda?\n\nIdempotent loads tho reruns safe: business key meeda merge, inka watermark track cheyyandi.\n\nMeeru eppudaina production lo double load chusara?\n\nIdempotent loads",
        "hashtags": ["dataengineering", "etl", "idempotency", "TeluguTech", "python"]}


COVERS = [{"style": "question", "title": "Will your pipeline survive a *retry*?", "sticker": "Most teams get this wrong"},
          {"style": "negative", "stamp": "Stop", "title": "Stop using ~~INSERT~~ for reloads", "sticker": "Do this instead"},
          {"style": "warning", "title": "This retry ==doubles== your revenue", "sticker": "Check yours today"},
          {"style": "number", "big": "2x", "title": "Revenue after one *silent* retry", "sticker": "True incident"},
          {"style": "versus", "a": "INSERT", "b": "MERGE", "title": "Which one is *safe* to rerun?"},
          {"style": "question", "title": "Is your nightly load ==idempotent==?"}]


def hook():
    pats = ["fear_of_failing", "stop_doing", "question", "myth", "missing_setup", "hidden_feature"]
    return {"hooks": [{"spoken": "Ee roju raatri mee pipeline rendu sarlu run avutundi. Mee data ready ga undha?",
                       "say": "ఈ రోజు రాత్రి మీ పైప్‌లైన్ రెండు సార్లు రన్ అవుతుంది. మీ డేటా రెడీ గా ఉందా?",
                       "pattern": p, "score": 9 - i * 0.2, "why": "specific fear", "cover": COVERS[i]}
                      for i, p in enumerate(pats)]}


def art(lane_hint=None):
    i = next(_n)
    return {"concept": "Retries as echoes", "brief": " ".join(["Clean high-contrast layout with the key idea landing first in every scene and motion that reveals one item at a time."] * 3),
            "background": ["grid", "mesh", "dots"][i % 3], "transition": ["slide", "wipe", "zoom"][i % 3],
            "caption_style": ["reveal", "karaoke", "block"][i % 3], "motion": "medium", "logo_corner": "top-left",
            "base_hue": (40 + 97 * i) % 360, "accent_offset": 150, "world": "a calm night-time data centre",
            "scenes": [{"art": "rows of glowing servers with a large window over a city", "mascot": "big"},
                       {"art": "a conveyor belt of identical parcels being sorted", "mascot": "corner"},
                       {"art": None, "mascot": "none"}, {"art": "a quiet control room", "mascot": "corner"},
                       {"art": None, "mascot": "none"}, {"art": "a sunrise over the data centre", "mascot": "big"}]}


def vision():
    return {"score": 8, "issues": []}


def critique():
    return {"verdict": "revise", "points": ["1. Make the recap name the merge key explicitly."], "factual_error": False}


def fake(agent_id: str, prompt: str, kind: str) -> dict:
    if kind == "vision":
        return vision()
    if kind == "critic":
        return critique()
    if agent_id == "curriculum_architect":
        return course(" Season 2" if "next season" in prompt else "")
    if agent_id == "lesson_planner":
        return topic()
    if agent_id == "scriptwriter":
        return script()
    if agent_id == "hook_specialist":
        return hook()
    if agent_id == "art_director":
        return art()
    if agent_id == "research_agent":
        return {"facts": [{"text": "Apache Kafka keeps records in an append-only log split into partitions.", "source": "S1"}]}
    raise AssertionError(f"unexpected model call from {agent_id}")
