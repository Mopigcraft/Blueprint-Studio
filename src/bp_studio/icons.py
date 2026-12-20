"""Official Factorio 2.1 + Space Age icon resolver (strictly read-only from local game data).

Resolves any vanilla/Space Age item, fluid, recipe, entity, module, or quality icon via
`factorio-draftsman` prototype metadata, crops Factorio's 120x64 mipmap strip to crisp 64x64 RGBA PNG
(with multi-layer `icons` compositing for Space Age foundry/chemical recipes), and caches in memory.
"""

from __future__ import annotations

from functools import lru_cache
import io
import os
from pathlib import Path
import re
from typing import Any

from draftsman.data import entities as d_entities
from draftsman.data import fluids as d_fluids
from draftsman.data import items as d_items
from draftsman.data import modules as d_modules
from draftsman.data import qualities as d_qualities
from draftsman.data import recipes as d_recipes
from PIL import Image

_SAFE_NAME_RE = re.compile(r"^[a-z0-9\-_]{1,80}$")
_MOD_PREFIX_RE = re.compile(r"^__([a-z0-9\-_]+)__/(.+)$")


def _detect_factorio_data_dir() -> Path | None:
    """Locate local Factorio `data/` directory (read-only) via env var, Steam VDF, or standard paths."""
    candidates: list[Path] = []
    env_p = os.environ.get("FACTORIO_DATA_DIR")
    if env_p:
        candidates.append(Path(env_p))

    vdf = Path(r"C:\Program Files (x86)\Steam\steamapps\libraryfolders.vdf")
    if vdf.is_file():
        try:
            text = vdf.read_text(encoding="utf-8", errors="ignore")
            for m in re.finditer(r'"path"\s+"([^"]+)"', text):
                lib = Path(m.group(1).replace("\\\\", "\\"))
                candidates.append(lib / "steamapps" / "common" / "Factorio" / "data")
        except Exception:
            pass

    for raw in (
        r"C:\Program Files (x86)\Steam\steamapps\common\Factorio\data",
        r"C:\Program Files\Steam\steamapps\common\Factorio\data",
        r"C:\Program Files\Factorio\data",
        r"D:\SteamLibrary\steamapps\common\Factorio\data",
        r"E:\SteamLibrary\steamapps\common\Factorio\data",
    ):
        candidates.append(Path(raw))

    for c in candidates:
        if (c / "base" / "graphics" / "icons").is_dir():
            return c
    return None


FACTORIO_DATA_DIR: Path | None = _detect_factorio_data_dir()


def _resolve_mod_path(mod_path: str) -> Path | None:
    if FACTORIO_DATA_DIR is None or not mod_path:
        return None
    m = _MOD_PREFIX_RE.match(mod_path.strip())
    if not m:
        return None
    mod_name, rel = m.group(1), m.group(2)
    # Prevent path traversal outside Factorio's data/ tree
    target = (FACTORIO_DATA_DIR / mod_name / rel).resolve()
    try:
        target.relative_to(FACTORIO_DATA_DIR.resolve())
    except ValueError:
        return None
    return target if target.is_file() else None


def _crop_mipmap_64(path: Path) -> Image.Image:
    """Factorio icon sheets are 4-level horizontal mipmap strips (e.g. 120x64); extract leftmost square."""
    with Image.open(path) as im:
        rgba = im.convert("RGBA")
        w, h = rgba.size
        if w > h:
            rgba = rgba.crop((0, 0, h, h))
        if rgba.size != (64, 64):
            rgba = rgba.resize((64, 64), Image.Resampling.LANCZOS)
        return rgba


def _extract_icon_spec(proto: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not proto:
        return []
    if isinstance(proto.get("icons"), list) and proto["icons"]:
        return [layer for layer in proto["icons"] if isinstance(layer, dict) and layer.get("icon")]
    if isinstance(proto.get("icon"), str) and proto["icon"]:
        return [{"icon": proto["icon"]}]
    return []


def _lookup_layers(name: str) -> list[dict[str, Any]]:
    # 1. Direct prototype lookup across items, fluids, entities, modules, recipes, qualities
    for table in (d_items.raw, d_fluids.raw, d_entities.raw, d_modules.raw, d_recipes.raw, d_qualities.raw):
        proto = table.get(name)
        layers = _extract_icon_spec(proto)
        if layers:
            return layers

    # 2. If it's a recipe without explicit icon, fall back to its primary product's icon
    rec = d_recipes.raw.get(name)
    if rec:
        results = rec.get("results") or []
        if results and isinstance(results[0], dict):
            res_name = results[0].get("name")
            if res_name and res_name != name:
                for table in (d_items.raw, d_fluids.raw, d_entities.raw):
                    layers = _extract_icon_spec(table.get(res_name))
                    if layers:
                        return layers

    # 3. Direct filename probe in base / space-age / quality
    if FACTORIO_DATA_DIR is not None:
        for mod in ("base", "space-age", "quality", "elevated-rails", "core"):
            for sub in (f"graphics/icons/{name}.png", f"graphics/icons/fluid/{name}.png"):
                p = FACTORIO_DATA_DIR / mod / sub
                if p.is_file():
                    return [{"icon": f"__{mod}__/{sub}"}]
    return []


@lru_cache(maxsize=1024)
def get_icon_png(name: str) -> bytes | None:
    """Return crisp 64x64 RGBA PNG bytes for a Factorio 2.1 item/fluid/entity/recipe, or None."""
    if not _SAFE_NAME_RE.match(name) or FACTORIO_DATA_DIR is None:
        return None
    layers = _lookup_layers(name)
    if not layers:
        return None

    canvas = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    drawn = 0
    for idx, layer in enumerate(layers):
        p = _resolve_mod_path(str(layer.get("icon", "")))
        if p is None:
            continue
        tile = _crop_mipmap_64(p)
        # Apply Factorio layer scale & shift if present on overlay layers
        scale = float(layer.get("scale", 1.0 if idx == 0 else 0.5))
        if scale > 1.2:
            # Draftsman/Factorio sometimes stores scale relative to icon_size=64 (e.g. 0.5 or 1.0)
            scale = 1.0
        if idx > 0 and scale != 1.0:
            sz = max(12, min(64, int(round(64 * scale * 2.0 if scale <= 0.4 else 64 * scale))))
            tile = tile.resize((sz, sz), Image.Resampling.LANCZOS)
        shift = layer.get("shift") or (0, 0)
        sx = int(round(float(shift[0]) * 1.4)) if isinstance(shift, (list, tuple)) and len(shift) >= 2 else 0
        sy = int(round(float(shift[1]) * 1.4)) if isinstance(shift, (list, tuple)) and len(shift) >= 2 else 0
        ox = (64 - tile.width) // 2 + sx
        oy = (64 - tile.height) // 2 + sy
        canvas.alpha_composite(tile, (max(-32, min(64, ox)), max(-32, min(64, oy))))
        drawn += 1

    if drawn == 0:
        return None
    buf = io.BytesIO()
    canvas.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def icons_available() -> bool:
    return FACTORIO_DATA_DIR is not None
