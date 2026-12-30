"""Names of items, recipes and buildings in the player's language, read from the installed Factorio (`data/*/locale`).

Only read, never copied into the repository; without the game the page keeps its English names."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
import re

SECTIONS = ("item-name", "entity-name", "recipe-name", "fluid-name", "equipment-name")
MODS = ("base", "space-age", "quality", "elevated-rails", "recycler")
# Planets keep their own name; a research is kept as "tech:<name without the level>", as it is often named like its item
EXTRA = {"space-location-name": "", "technology-name": "tech:"}
_REF = re.compile(r"__(?:ITEM|ENTITY|FLUID|RECIPE)__([a-z0-9-]+)__")


def _data_dir() -> Path | None:
    from bp_studio.oracle import find_factorio_exe

    exe = find_factorio_exe()
    if exe is None:
        return None
    data = exe.parent.parent.parent / "data"  # bin/x64/factorio.exe -> data
    return data if data.is_dir() else None


def _read(path: Path, out: dict[str, str]) -> None:
    section = ""
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1]
        elif section in SECTIONS and "=" in line and not line.startswith(";"):
            key, value = line.split("=", 1)
            # the recipe name wins over the item only where it is its own (the item name is said more often)
            if section != "recipe-name" or key not in out:
                out.setdefault(key.strip(), value.strip())
        elif section in EXTRA and "=" in line and not line.startswith(";"):
            key, value = line.split("=", 1)
            out.setdefault(EXTRA[section] + key.strip(), value.strip())


@lru_cache(maxsize=8)
def names(lang: str) -> dict[str, str]:
    """Internal name -> name in `lang` ("pl", "en"); empty when the game or the language is not there."""
    data = _data_dir()
    if data is None or not re.fullmatch(r"[a-z]{2}(-[A-Z]{2})?", lang):
        return {}
    out: dict[str, str] = {}
    for mod in MODS:
        folder = data / mod / "locale" / lang
        if folder.is_dir():
            for f in sorted(folder.glob("*.cfg")):
                _read(f, out)
    # "__ITEM__iron-plate__" inside a name is the name of that item
    return {k: _REF.sub(lambda m: out.get(m.group(1), m.group(1)), v) for k, v in out.items()}
