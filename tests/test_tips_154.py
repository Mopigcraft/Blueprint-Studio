"""Every tip in tips.js has a title and a body in all eight languages."""

from pathlib import Path
import re

import pytest

from bp_studio.catalog import BELTS

STATIC = Path(__file__).resolve().parents[1] / "src" / "bp_studio" / "static"
LANGS = sorted(p.stem for p in (STATIC / "lang").glob("*.js"))
LISTS = re.findall(r'\["tips_g_\w+", \[(.*?)\]\]', (STATIC / "tips.js").read_text(encoding="utf-8"))
TIPS = [i for row in LISTS for i in re.findall(r'"(\w+)"', row)]
NEW = ["scrap_jam", "priority_stock", "fuel_choice", "one_lane"]


def test_the_new_tips_are_listed() -> None:
    assert len(LANGS) == 8 and set(NEW) <= set(TIPS)


@pytest.mark.parametrize("lang", LANGS)
def test_every_tip_has_a_title_and_a_body(lang: str) -> None:
    words = (STATIC / "lang" / f"{lang}.js").read_text(encoding="utf-8")
    for tip in TIPS:
        # the tip about solar fields is put together from the words of the power plants
        for key in ("pw_tip", "pw_tip_all", "pw_worth_fulgora") if tip == "solar_where" else (f"tip_{tip}_t", f"tip_{tip}_b"):
            assert re.search(rf'^\s*{key}: ".+",', words, re.M), f"{lang} lacks {key}"


@pytest.mark.parametrize("lang", ["en", "pl"])
def test_the_fuel_tip_counts_a_full_belt(lang: str) -> None:
    words = (STATIC / "lang" / f"{lang}.js").read_text(encoding="utf-8")
    body = re.search(r"^\s*tip_fuel_choice_b: .*$", words, re.M)[0]
    for megajoules in (4, 12, 100):  # coal, solid fuel, rocket fuel
        assert " / ".join(f"{b.items_per_sec * megajoules:g}" for b in BELTS.values()) + " MW" in body
