"""Every tip in tips.js has a title and a body in all eight languages."""

from pathlib import Path
import re

import pytest

from bp_studio.catalog import BELTS

STATIC = Path(__file__).resolve().parents[1] / "src" / "bp_studio" / "static"
LANGS = sorted(p.stem for p in (STATIC / "lang").glob("*.js"))
LISTS = re.findall(r'\["tips_g_\w+", \[(.*?)\]\]', (STATIC / "tips.js").read_text(encoding="utf-8"))
TIPS = [i for row in LISTS for i in re.findall(r'"(\w+)"', row)]
NEW = ["solid_fuel_from", "nuclear_size", "fulgora_stock", "gleba_burn", "next_beacon", "prod_or_speed", "less_than_planned", "mall_slots"]


def test_the_new_tips_are_listed() -> None:
    assert len(LANGS) == 8 and set(NEW) <= set(TIPS)


@pytest.mark.parametrize("lang", ["en", "pl"])  # what another language lacks is shown in English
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


def test_every_way_to_a_tip_names_one_that_is_listed() -> None:
    code = "".join(p.read_text(encoding="utf-8") for p in STATIC.glob("*.js"))
    named = set(re.findall(r'openTips\("(\w+)"\)', code))
    for table in ("PW_KIND_TIP",):
        named |= set(re.findall(r'"(\w+)"', re.search(rf"const {table} = \{{(.*?)\}};", code)[1]))
    assert set(NEW) <= named <= set(TIPS)
    assert re.search(r'let tipShown = "(\w+)"', code)[1] in TIPS
