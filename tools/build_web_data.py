"""Make the files of the game that the page in the browser needs (1.1), from the installed Factorio.

    python tools/build_web_data.py [out_dir]     # default web/data

Writes icons/<name>.png (64x64, as the desktop app draws them; big--<name>.png: the machine from above, 64 pixels a tile) and names/<lang>.json (names in the 8 languages of the
page). The browser cannot read the player's game, so these come with the page. The icons and names are Wube Software's;
Blueprint Studio is an unofficial fan project.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
LANGS = ["en", "pl", "de", "fr", "es-ES", "pt-BR", "ja", "zh-CN"]
PLANETS = ["nauvis", "vulcanus", "gleba", "fulgora", "aquilo"]


def all_names() -> list[str]:
    from draftsman.data import entities, fluids, items, recipes

    out: set[str] = set()
    for table in (items.raw, fluids.raw, recipes.raw, entities.raw):
        out.update(table.keys())
    out.update(PLANETS)  # the planet lists show their pictures; they are no items or entities
    return sorted(out)


def build(out: Path) -> None:
    from bp_studio.icons import get_icon_png, icons_available
    from bp_studio.locale_names import names
    from bp_studio.sprites import BIG_PICTURES, get_big_png

    if not icons_available():
        sys.exit("Factorio is not found: set FACTORIO_EXE or install the game")
    (out / "icons").mkdir(parents=True, exist_ok=True)
    (out / "names").mkdir(parents=True, exist_ok=True)
    made = 0
    for name in all_names():
        png = get_icon_png(name)
        if png:
            (out / "icons" / f"{name}.png").write_bytes(png)
            made += 1
    for name, turned in BIG_PICTURES.items():  # the large pictures of machines, one for each way where they differ
        for way in ("--0", "--4", "--8", "--12") if turned else ("",):
            png = get_big_png(f"big--{name}{way}")
            if png:
                (out / "icons" / f"big--{name}{way}.png").write_bytes(png)
                made += 1
    for lang in LANGS:
        table = names(lang)
        (out / "names" / f"{lang}.json").write_text(json.dumps(table, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"{made} icons, names in {len(LANGS)} languages -> {out}")


if __name__ == "__main__":
    build(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "web" / "data")
