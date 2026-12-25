"""Character bible loader: fixed cast, same look in every reel/series.

config/characters.json is the source of truth (skin, hair, outfit colours,
accessories, personality). The renderer draws each character deterministically
from its id; scenes.py validates speaker ids against this cast so a script can
never invent a new-looking character.
"""

from __future__ import annotations

import json
from pathlib import Path

_PATH = Path(__file__).resolve().parent.parent / "config" / "characters.json"
_cache: dict | None = None


def bible() -> dict:
    global _cache
    if _cache is None:
        _cache = json.loads(_PATH.read_text(encoding="utf-8"))
    return _cache


def _svg_inner(asset: str) -> str:
    """Inner groups of the cast v2 SVG (400x640, layered rig groups), with the
    eyes group tagged for blinking and the static brows/smile hidden (the
    renderer overlays emotion brows + mouth in the same coordinates)."""
    import re
    text = (Path(__file__).resolve().parent.parent / asset).read_text(encoding="utf-8")
    inner = re.search(r'<g id="[^"]+">(.*)</g></svg>', text, re.S).group(1)
    inner = inner.replace('<g id="eyes">', '<g id="eyes" class="eye">', 1)
    inner = re.sub(r'<path d="M146 132 Q168 120 188 130[^/]*/>', '', inner)  # static brows
    inner = re.sub(r'<path d="M1(?:78 202|84 210) Q200 220[^/]*/>', '', inner)  # static smile
    inner = re.sub(r'<path d="M186 214[^/]*/>', '', inner)  # static lip line
    return inner


def _raster(c: dict) -> str | None:
    """Cast v3 painterly cutout as a data URI (story scenes render this; SVG is fallback)."""
    import base64
    rel = c.get("raster")
    if not rel:
        return None
    from engine.assets_b64 import ASSETS
    if rel in ASSETS:
        return "data:image/webp;base64," + ASSETS[rel]
    path = Path(__file__).resolve().parent.parent / rel
    if not path.exists():
        return None
    return "data:image/png;base64," + base64.b64encode(path.read_bytes()).decode()


def _poses(c: dict) -> list:
    """Pose library (6 poses: listen, standing, point/hold, shocked, serious, excited/photo)."""
    import base64
    from engine.assets_b64 import ASSETS
    root = Path(__file__).resolve().parent.parent / "assets" / "characters" / "v3" / "poses"
    out = []
    for i in range(6):
        rel = f"assets/characters/v3/poses/{c['id']}-{i}.png"
        f = root / f"{c['id']}-{i}.png"
        out.append("data:image/webp;base64," + ASSETS[rel] if rel in ASSETS else
                   "data:image/png;base64," + base64.b64encode(f.read_bytes()).decode() if f.exists() else None)
    return out


def cast() -> dict[str, dict]:
    return {c["id"]: {**c, "svg": _svg_inner(c["asset"]), "raster": _raster(c), "poses": _poses(c)}
            for c in bible()["characters"]}


IDS = tuple(cast())
