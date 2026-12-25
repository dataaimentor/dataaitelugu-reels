"""Scene contract shared by the Scriptwriter, Hook Specialist and the renderer.

Limits keep every text inside its box at a readable size; the template also
shrinks text to fit and the QA agent re-checks the rendered frames.
"""

from __future__ import annotations

import re

S, L = "str", "list"
RULES = {
    "hook": {"headline": (S, 42), "sub": (S, 60, True)},
    "cover": {"style": (S, 10), "title": (S, 46), "kicker": (S, 48, True), "sticker": (S, 28, True),
              "stamp": (S, 8, True), "big": (S, 6, True), "a": (S, 14, True), "b": (S, 14, True)},
    "title": {"kicker": (S, 40), "headline": (S, 60), "sub": (S, 80, True)},
    "points": {"headline": (S, 48), "items": (L, 64, 2, 4)},
    "code": {"headline": (S, 48), "filename": (S, 28), "lines": (L, 36, 3, 10), "note": (S, 70, True)},
    "flow": {"headline": (S, 48), "nodes": (L, 22, 3, 5), "note": (S, 70, True)},
    "compare": {"headline": (S, 48), "left_label": (S, 22), "right_label": (S, 22), "rows": ("rows", 30, 2, 4)},
    "scenario": {"label": (S, 24), "headline": (S, 56), "problem": (S, 90), "cause": (S, 90), "fix": (S, 90)},
    "stat": {"value": (S, 8), "label": (S, 40), "sub": (S, 80, True)},
    "quiz": {"question": (S, 70), "options": (L, 36, 3, 3), "answer": ("int", 2)},
    "replace": {"badge": (S, 8, True), "old": (S, 16), "new": (S, 16), "headline": (S, 48), "sub": (S, 80, True)},
    "terminal": {"headline": (S, 48), "command": (S, 60), "output": (L, 40, 1, 4), "note": (S, 70, True)},
    "recap": {"headline": (S, 40), "items": (L, 56, 2, 3), "cta": (S, 36)},
    # Storytime scene (our own cast/settings, drawn as SVG by the renderer):
    # setting/speaker steer the picture and are never drawn as text.
    "story": {"setting": (S, 12), "speaker": (S, 12, True), "headline": (S, 48),
              "bubble": (S, 42), "prop": (S, 24, True), "gesture": (S, 12, True), "image": (S, 80, True),
              "left": (S, 12, True), "partner": (S, 12, True)},
}

STORY_SETTINGS = ("kirana", "home", "chai", "bus", "classroom", "office")
try:  # cast ids come from the character bible (config/characters.json)
    from .characters import IDS as STORY_SPEAKERS
except Exception:  # pragma: no cover - scenes imported outside the package
    STORY_SPEAKERS = ("raju", "amma", "kirana_uncle", "priya", "teacher")

GUIDE = """Scene types and their content fields (character limits in brackets):
- points: headline[48], items: 2-4 strings[64]
- code: headline[48], filename[28], lines: 3-10 code lines[36 each, real runnable code], highlight: [line numbers], note[70]?
- flow: headline[48], nodes: 3-5 short steps[22], note[70]?
- compare: headline[48], left_label[18], right_label[18], rows: 2-4 pairs [[left[30], right[30]]]
- scenario: label[24] e.g. "Client scenario" or "Production incident", headline[56], problem[90], cause[90], fix[90]
- stat: value[8] e.g. "10x", label[40], sub[80]?
- quiz: question[70], options: 3 strings[36], answer: index 0-2
- replace: badge[8]? e.g. "#03", old[12] the thing to stop using, new[14] what replaces it, headline[48], sub[80]?
  (renders: old tile gets a red X, arrow draws, new tile pops; the "X -> Y" swap device)
- terminal: headline[48], command[60] typed live on screen, output: 1-4 lines[40] that appear after it, note[70]?
- recap: headline[40], items: 2-3 takeaways[56], cta[36]
- story: setting (kirana|home|chai|bus|classroom|office), speaker? cast id from config/characters.json (raju|amma|kirana_uncle|priya),
  headline[48] English concept label, bubble[42] ONE short English dialogue line, prop[24]? English object label,
  gesture? (point|wave|hold|think|bend|walk|react) how the speaker acts this beat
  (renders our own cast acting in that setting; the Telugu voiceover tells the story, the screen only labels it)
Inline emphasis in any text field: ==word== highlighter, *word* italic accent, ~~word~~ strike-through.
Use at most one emphasis per text field; emphasis marks do not count toward the limit.
Fields marked ? are optional."""


MARK = re.compile(r"==|~~|\*")


def plain(text: str) -> str:
    return MARK.sub("", text)


def check_scene(sc: dict, where: str) -> None:
    t = sc.get("type")
    if t not in RULES:
        raise ValueError(f"{where}: unknown scene type {t!r}")
    if not isinstance(sc.get("narration"), str) or len(sc["narration"].split()) < 4:
        raise ValueError(f"{where}: narration missing")
    if len(sc["narration"].split()) > 60:
        raise ValueError(f"{where}: narration over 60 words")
    c = sc.get("content")
    if not isinstance(c, dict):
        raise ValueError(f"{where}: content object missing")
    for field, rule in RULES[t].items():
        kind, limit = rule[0], rule[1]
        optional = len(rule) == 3 and rule[2] is True
        v = c.get(field)
        if v in (None, "") and optional:
            continue
        if kind == S:
            if not isinstance(v, str) or not v.strip():
                raise ValueError(f"{where}.{field}: text required")
            if len(plain(v)) > limit:
                raise ValueError(f"{where}.{field}: {len(v)} chars, max {limit}")
        elif kind == "int":
            if not isinstance(v, int) or not 0 <= v <= limit:
                raise ValueError(f"{where}.{field}: integer 0-{limit} required")
        else:
            lo, hi = rule[2], rule[3]
            if not isinstance(v, list) or not lo <= len(v) <= hi:
                raise ValueError(f"{where}.{field}: {lo}-{hi} items required")
            cells = [x for row in v for x in row] if kind == "rows" else v
            if kind == "rows" and any(not isinstance(r, list) or len(r) != 2 for r in v):
                raise ValueError(f"{where}.{field}: rows must be [left, right] pairs")
            for x in cells:
                if not isinstance(x, str) or (len(plain(x)) > limit) or (kind != L and not x.strip()):
                    raise ValueError(f"{where}.{field}: item over {limit} chars or empty: {str(x)[:30]!r}")
    if t == "cover":
        st = c["style"]
        if st not in ("question", "negative", "warning", "number", "versus"):
            raise ValueError(f"{where}.style must be question|negative|warning|number|versus")
        if st == "number" and not c.get("big"):
            raise ValueError(f"{where}: number cover needs big (max 6 chars, e.g. '3x' or '90%')")
        if st == "versus" and not (c.get("a") and c.get("b")):
            raise ValueError(f"{where}: versus cover needs a and b")
        if st == "question" and "?" not in c["title"]:
            raise ValueError(f"{where}: question cover title must be a question")
    if t == "story":
        if c["setting"] not in STORY_SETTINGS:
            raise ValueError(f"{where}.setting must be one of {'|'.join(STORY_SETTINGS)}")
        if c.get("speaker") and c["speaker"] not in STORY_SPEAKERS:
            raise ValueError(f"{where}.speaker must be one of {'|'.join(STORY_SPEAKERS)}")
        for f in ("left", "partner"):
            if c.get(f) and c[f] not in STORY_SPEAKERS:
                raise ValueError(f"{where}.{f} must be one of {'|'.join(STORY_SPEAKERS)}")
        if c.get("gesture") and c["gesture"] not in ("point", "wave", "hold", "think", "bend", "walk", "react"):
            raise ValueError(f"{where}.gesture must be point|wave|hold|think|bend|walk|react")
    if t == "code":
        hl = c.get("highlight", [])
        if not isinstance(hl, list) or any(not isinstance(i, int) or not 1 <= i <= len(c["lines"]) for i in hl):
            raise ValueError(f"{where}.highlight: line numbers within the snippet")


# Content fields that steer the renderer but are never drawn as text.
HIDDEN = {"style", "answer", "highlight", "setting", "speaker", "gesture", "image", "left", "partner"}


def on_screen_text(sc: dict) -> list[str]:
    c = sc["content"]
    out = []
    for k, v in c.items():
        if k in HIDDEN:
            continue
        if isinstance(v, str):
            out.append(v)
        elif isinstance(v, list):
            for x in v:
                out += x if isinstance(x, list) else [x]
    return [plain(x) for x in out if isinstance(x, str) and x.strip()]
