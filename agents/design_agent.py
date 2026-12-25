"""Design Agent: a designed cover plate for every reel, on the open-source stack only.

Templates are SVG files in assets/templates/, designed by hand in Penpot or
Inkscape (never in the pipeline) and approved through a pull request. Per reel:

  1. pick    a template by design scores from the Engagement Analyst
             (format_scores.json -> by_template), avoiding the last few used;
             untried templates are explored first
  2. fill    the reel's palette colours and decorative text slots (topic
             keyword; number slot left blank - headings only, no lesson
             number), XML-escaped and cut to each slot's max_chars
  3. render  SVG -> 1080x1920 PNG with the Inkscape command line
  4. raster  GIMP in batch mode (Script-Fu) composites the FLUX illustration, if
             one was drawn for the cover, into the template's window and adds
             light grain; Pillow does the same when GIMP is not installed

The plate becomes the cover scene's background. The readable cover text stays
in the HTML renderer, so Video QA still measures every word exactly. No model
calls: the choice is data-driven and the slot text comes from the lesson.
When Inkscape is missing or a step fails, the cover keeps today's CSS design.
"""

from __future__ import annotations

import json
import random
import shutil
import subprocess
import zlib
from pathlib import Path
from xml.sax.saxutils import escape

from . import lead_magnet, store

TEMPLATES = store.ROOT / "assets" / "templates"
DEFAULTS = {"enabled": True, "avoid_recent": 2, "grain": 10, "timeout_sec": 90}


def cfg() -> dict:
    return {**DEFAULTS, **store.config().get("design", {})}


def catalogue() -> list[dict]:
    return store.read_json(TEMPLATES / "templates.json", {"templates": []})["templates"]


def pick(seed: str, recent: list[str]) -> dict:
    """Least-tried template first, then the best-scoring one not used in the last `avoid_recent` reels."""
    temps = catalogue()
    scores = store.read_json(store.STATE / "insights" / "format_scores.json", {}).get("by_template", {}).get("groups", {})
    rng = random.Random(zlib.crc32(seed.encode()))
    fresh = [t for t in temps if t["id"] not in recent[-cfg()["avoid_recent"]:]] or temps
    untried = [t for t in fresh if t["id"] not in scores]
    if untried:
        return rng.choice(untried)
    return max(fresh, key=lambda t: (scores[t["id"]]["shrunk"], rng.random()))


def fill(template: dict, palette: dict, slots: dict) -> str:
    svg = (TEMPLATES / template["file"]).read_text(encoding="utf-8")
    for k in ("bg", "surface", "ink", "muted", "accent"):
        svg = svg.replace("{{" + k + "}}", palette.get(k) or palette.get("ink", "#ffffff"))
    for name, spec in template.get("slots", {}).items():
        text = str(slots.get(name, ""))[: spec.get("max_chars", 30)]
        svg = svg.replace("{{" + name + "}}", escape(text))
    return svg


def render_svg(svg_path: Path, png_path: Path) -> bool:
    exe = shutil.which("inkscape")
    if not exe:
        return False
    r = subprocess.run([exe, str(svg_path), "--export-type=png", f"--export-filename={png_path}",
                        "--export-width=1080", "--export-height=1920"],
                       capture_output=True, text=True, timeout=cfg()["timeout_sec"])
    return r.returncode == 0 and png_path.exists() and png_path.stat().st_size > 5000


def _scheme_str(p: Path) -> str:
    return '"' + str(p).replace("\\", "\\\\").replace('"', '\\"') + '"'


def gimp_script(plate: Path, art: Path | None, window: list[int], out: Path, grain: int) -> str:
    """Script-Fu (GIMP 2.10 batch): optional illustration into the window, light grain, save."""
    x, y, w, h = window
    art_part = "" if art is None else f"""
      (let* ((layer (car (gimp-file-load-layer RUN-NONINTERACTIVE image {_scheme_str(art)}))))
        (gimp-image-insert-layer image layer 0 0)
        (gimp-layer-scale layer {w} {h} FALSE)
        (gimp-layer-set-offsets layer {x} {y}))"""
    return f"""(let* ((image (car (gimp-file-load RUN-NONINTERACTIVE {_scheme_str(plate)} {_scheme_str(plate)}))))
      {art_part}
      (let ((drawable (car (gimp-image-flatten image))))
        (if (> {grain} 0) (plug-in-hsv-noise RUN-NONINTERACTIVE image drawable 2 0 0 {grain}))
        (file-png-save-defaults RUN-NONINTERACTIVE image drawable {_scheme_str(out)} {_scheme_str(out)}))
      (gimp-image-delete image))"""


def raster_gimp(plate: Path, art: Path | None, window: list[int], out: Path) -> bool:
    exe = shutil.which("gimp-console") or shutil.which("gimp")
    if not exe:
        return False
    script = gimp_script(plate, art, window, out, cfg()["grain"])
    r = subprocess.run([exe, "-i", "-d", "-f", "-b", script, "-b", "(gimp-quit 0)"],
                       capture_output=True, text=True, timeout=cfg()["timeout_sec"])
    return r.returncode == 0 and out.exists() and out.stat().st_size > 5000


def raster_pillow(plate: Path, art: Path | None, window: list[int], out: Path) -> bool:
    from PIL import Image, ImageOps
    import numpy as np
    im = Image.open(plate).convert("RGB")
    if art is not None and art.exists():
        x, y, w, h = window
        im.paste(ImageOps.fit(Image.open(art).convert("RGB"), (w, h)), (x, y))
    g = cfg()["grain"]
    if g:
        a = np.asarray(im).astype(np.int16)
        noise = np.random.default_rng(0).integers(-g, g + 1, a.shape[:2])[..., None]
        im = Image.fromarray(np.clip(a + noise, 0, 255).astype(np.uint8))
    im.save(out)
    return True


def keyword(lesson: dict) -> str:
    return lead_magnet.strip_lesson_label(str(lesson.get("topic_title") or lesson.get("title") or "")).upper()


def cover_plate(lesson: dict, number: int, art: dict, work: Path, recent: list[str], run) -> dict | None:
    """Make the cover plate. Returns {"template", "file", "raster"} or None (cover keeps the CSS design)."""
    if not cfg()["enabled"] or not catalogue():
        return None
    t = pick(f"{lesson.get('id', '')}:{store.run_id()}", recent)
    out_dir = work / "design"
    out_dir.mkdir(parents=True, exist_ok=True)
    svg = out_dir / f"{t['id']}.svg"
    svg.write_text(fill(t, art["design"]["palette"], {"number": "", "keyword": keyword(lesson)}),
                   encoding="utf-8")
    plate = out_dir / f"{t['id']}.png"
    try:
        if not render_svg(svg, plate):
            run.log("Inkscape not available or failed; cover keeps the CSS design")
            return None
        files = art.get("scene_files") or []
        illo = Path(files[0]) if files and files[0] and Path(files[0]).exists() else None
        final = out_dir / "cover_plate.png"
        how = "gimp"
        try:
            ok = raster_gimp(plate, illo, t["window"], final)
        except Exception:  # noqa: BLE001
            ok = False
        if not ok:
            how = "pillow"
            raster_pillow(plate, illo, t["window"], final)
    except Exception as exc:  # noqa: BLE001 - a design failure never stops the reel
        run.log(f"design plate failed ({type(exc).__name__}: {str(exc)[:120]}); cover keeps the CSS design")
        return None
    res = {"template": t["id"], "file": str(final), "raster": how, "illustration": bool(illo)}
    run.decide("design_plate", res)
    run.log(f"cover plate: template {t['id']} via Inkscape + {how}" + (" with the FLUX illustration" if illo else ""))
    return res


def load_recent() -> list[str]:
    return [h.get("template") for h in store.read_json(store.STATE / "design_history.json", []) if h.get("template")]


if __name__ == "__main__":  # quick manual preview: python -m agents.design_agent
    from engine import design as D
    pal = D.build_palette(210, "dark")
    for t in catalogue():
        p = Path("out/design-preview") / f"{t['id']}.svg"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(fill(t, pal, {"number": "", "keyword": "BATCH VS STREAMING"}), encoding="utf-8")
        print(p, render_svg(p, p.with_suffix(".png")))
    print(json.dumps([t["id"] for t in catalogue()]))
