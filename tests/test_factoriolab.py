"""A list from FactorioLab (static/factoriolab.js), read with node.

tests/data/factoriolab_real.csv was exported by the site (tungsten plates, Space Age 2.1, settings of the site as they
are); the sample beside it was written after its exporter (src/exporter/exporter.ts) and has the rarer columns."""

from __future__ import annotations

import base64
import json
import zlib
from pathlib import Path

from bp_studio.catalog import BELTS, RECIPES
from test_page import LANGS, _has, _node, _part, _read

SAMPLE_FOLDER = Path(__file__).parent / "data"
SAMPLE = (SAMPLE_FOLDER / "factoriolab_sample.csv").read_text(encoding="utf-8")


def _catalog() -> dict:
    return {"recipes": [{"name": r.name, "product": r.results[0][0], "fluid": r.results[0][2] == "fluid", "problem": r.problem,
                         "allow_productivity": r.allow_productivity, "results": [{"name": n} for n, _, _ in r.results]}
                        for r in RECIPES.values() if r.listed], "belts": [{"id": k} for k in BELTS]}


def _read_lists(*texts: str) -> list[dict]:
    code = _part("factoriolab.js", "factoriolab reading") + f"""
const cat = {json.dumps(_catalog())};
(async () => console.log(JSON.stringify(await Promise.all({json.dumps(texts)}.map(x => labRead(x, cat))))))();
"""
    return _node(code)


def test_a_pasted_address_is_told_apart_from_the_list() -> None:
    texts = ["https://factoriolab.github.io/2x1?o=iron-plate*60&v=11", "  http://factoriolab.github.io/list\n",
             '"https://factoriolab.github.io/?z=abc"', "http is not an address", "https://x.y/z\nItem,Items\nfoo,1"]
    assert [got.get("error") == "address" for got in _read_lists(*texts)] == [True, True, True, False, False]
    for lang in LANGS:
        _has(lang, "lab_err_address")


def test_the_sample_list() -> None:
    got = _read_lists(SAMPLE)[0]
    assert got["unit"] == "min" and got["mod"] == "spa"  # the site leaves odr out when it is per minute
    products = {p["recipe"]: p for p in got["products"]}
    assert list(products) == ["electronic-circuit", "iron-plate", "copper-cable"]
    circuit = products["electronic-circuit"]
    assert circuit["rate"] == 120 and circuit["machines"] == 1.6 and circuit["machine"] == "electromagnetic-plant"
    assert circuit["belt"] == "turbo-transport-belt"
    assert circuit["modules"] == {"machine": ["productivity-module-3"], "beacon": ["speed-module-3"]}
    assert products["iron-plate"]["modules"] == {"machine": ["speed-module-2"], "beacon": []}  # no beacons: their count is 0
    assert products["copper-cable"]["modules"] == {"machine": [], "beacon": []}
    # nothing is left out without a word
    assert {o["id"]: o["why"] for o in got["others"]} == {"iron-ore-mining": "mining", "my-mod-gizmo": "unknown",
                                                          "copper-plate": "outside", "stone": "outside"}


def test_a_file_exported_by_the_site() -> None:
    text = SAMPLE_FOLDER.joinpath("factoriolab_real.csv").read_text(encoding="utf-8")
    got = _read_lists(text)[0]
    assert got["unit"] == "min"
    plate, iron = got["products"]
    assert (plate["recipe"], plate["rate"], plate["machine"], plate["belt"]) == ("tungsten-plate", 1000, "foundry", "transport-belt")
    assert abs(plate["machines"] - 250 / 9) < 1e-9 and plate["modules"] == {"machine": [], "beacon": []}  # "4 ": four empty slots
    assert iron["recipe"] == "molten-iron-from-lava" and abs(iron["rate"] - 20_000 / 3) < 1e-6
    assert {o["id"]: o["why"] for o in got["others"]} == {"lava": "mining", "tungsten-ore": "mining", "advanced-oxide-asteroid-crushing": "space", "aquilo": "space"}
    # the set of data the site opens with is the plain game, not a mod
    assert _node(_part("factoriolab.js", "factoriolab reading") + f"console.log(JSON.stringify(LAB_PLAIN.includes({json.dumps(got['mod'])})))") is True


def test_units_and_spreadsheet_forms() -> None:
    head = "Item,Items,Surplus,Recipe,Machines,Machine\n"
    row = "iron-gear-wheel,=45/2,=3/2,iron-gear-wheel,=1 + 1/2,assembling-machine-2\n"
    packed = base64.b64encode(zlib.compress(b"o=iron-gear-wheel*1&odr=2")).decode().replace("+", "-").replace("/", ".").replace("=", "_")
    address = '"https://factoriolab.github.io/spa/list?{}"\n'
    got = _read_lists(
        address.format("o=iron-gear-wheel*24&odr=0&v=12") + head + row,
        address.format(f"z={packed}&v=12") + head + row,
        head + row,  # no address: the player is asked
        '"https://factoriolab.github.io/spa/list?z=rubbish!&v=12"\n' + head + row,
        "Item;Items;Recipe;Machines\niron-gear-wheel;22,5;iron-gear-wheel;1,5\n",
    )
    assert [g["unit"] for g in got] == ["s", "h", None, None, None]
    assert [g["products"][0]["rate"] for g in got] == [24, 24, 24, 24, 22.5]
    assert got[4]["products"][0]["machines"] == 1.5


def test_text_that_is_not_a_list() -> None:
    got = _read_lists("", "hello, world\n1,2\n", "x" * 600000, "Item,Items,Recipe\n",
                      "Item,Items,Recipe\niron-plate,=alert(1),iron-plate\n",
                      "Item,Items,Recipe\n" + "iron-plate,1,iron-plate\n" * 3000)
    assert [g.get("error") for g in got] == ["empty", "not", "big", "none", None, "big"]
    assert got[4]["products"] == [] and got[4]["others"][0]["why"] == "norate"  # a formula is not a number


def test_modules_become_a_set_of_the_page_or_nothing() -> None:
    code = _part("factoriolab.js", "factoriolab reading") + """
const m = (machine, beacon) => ({machine, beacon});
console.log(JSON.stringify([
  labPreset(m(["productivity-module-3"], ["speed-module-3"]), true), labPreset(m(["speed-module-2"], ["speed-module-2"]), false),
  labPreset(m([], []), true), labPreset(m(["productivity-module-3"], []), true),
  labPreset(m(["productivity-module-3", "speed-module-3"], ["speed-module-3"]), true), labPreset(null, true),
]));
"""
    assert _node(code) == ["max_prod_speed_beacons", "midgame_tier2", "none", None, None, None]


def test_the_page_has_it() -> None:
    assert '/static/factoriolab.js?v=__V__' in _read("index.html")
    from bp_studio.server import PAGE_FILES

    assert "factoriolab.js" in PAGE_FILES
    assert "innerHTML" not in _read("factoriolab.js") and "eval(" not in _read("factoriolab.js")
    used = {k for k in __import__("re").findall(r'"(lab_\w+)"', _read("index.html") + _read("factoriolab.js"))}
    for lang in ("en", "pl"):
        for key in used:
            assert f"  {key}:" in _read(f"lang/{lang}.js"), f"{lang} lacks {key}"
