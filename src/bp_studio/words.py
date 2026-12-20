"""The languages of the program (1.0.0) and the words the server writes itself: the texts of books and malls that go
into the game with a blueprint. English and Polish stand in the code next to their use; the other languages come from
`words/<code>.json` ({"book": {...}, "mall": {...}}), made by `tools/translate.py`. A word a language lacks is English."""

from __future__ import annotations

from functools import lru_cache
import json
from pathlib import Path
from typing import Any

LANGS = ("en", "pl", "de", "fr", "es-ES", "pt-BR", "ja", "zh-CN")
DECIMAL_COMMA = {"pl", "de", "fr", "es-ES", "pt-BR"}
FOLDER = Path(__file__).with_name("words")


def norm(lang: str | None) -> str:
    """A language we have; anything else is English."""
    return lang if lang in LANGS else "en"


@lru_cache(maxsize=None)
def _file(lang: str) -> dict[str, Any]:
    path = FOLDER / f"{lang}.json"
    try:
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    except (OSError, ValueError):
        return {}


def section(name: str, base: dict[str, dict[str, str]]) -> dict[str, dict[str, str]]:
    """`base` ("en", "pl") with every other language over English."""
    out = dict(base)
    for lang in LANGS:
        if lang not in out:
            out[lang] = {**base["en"], **(_file(lang).get(name) or {})}
    return out


def number(x: float, lang: str, digits: int = 2) -> str:
    s = f"{x:.{digits}f}".rstrip("0").rstrip(".")
    return s.replace(".", ",") if lang in DECIMAL_COMMA else s
