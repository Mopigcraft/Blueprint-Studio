"""An order from Fulgora scrap (`scrap_order.py`): the scrap it takes, the book and what the player has to bring."""

from __future__ import annotations

import base64
import json
from pathlib import Path
from types import SimpleNamespace
import zlib

import pytest

from bp_studio import scrap_block, scrap_order as so
from bp_studio.models import BlueprintVariant

EM = "electromagnetic-science-pack"
LANGS = ("de", "es-ES", "fr", "ja", "pt-BR", "zh-CN")


def _decode(text: str) -> dict:
    return json.loads(zlib.decompress(base64.b64decode(text[1:])))


def _line(name: str) -> BlueprintVariant:
    """A line that a search found for the order."""
    return BlueprintVariant.model_validate_json((Path(__file__).parent / "data" / f"scrap_line_{name}.json").read_text(encoding="utf-8"))


def test_the_scrap_grows_with_the_order_and_says_what_is_short() -> None:
    small, big = so.plan(so.Order(EM, 30)), so.plan(so.Order(EM, 60))
    assert small.bottleneck == big.bottleneck == "battery"
    assert big.scrap_per_sec == pytest.approx(2 * small.scrap_per_sec, abs=0.2)
    assert small.outside == ["heavy-oil"]
    with pytest.raises(scrap_block.ScrapError, match="battery is short"):
        so.plan(so.Order("accumulator", 600))
    with pytest.raises(scrap_block.ScrapError, match="does not give"):
        so.plan(so.Order("uranium-fuel-cell", 30))


def test_a_belt_of_the_player_limits_the_scrap() -> None:
    order = so.Order(EM, 200, "transport-belt")
    with pytest.raises(so.TooMuch):
        so.plan(order)
    most = so.most_per_min(order)
    assert 0 < most < 200
    got = so.plan(so.Order(EM, most, "transport-belt"))
    assert got.scrap_per_sec <= 12 and got.loops == so.MOST_LOOPS and got.belt == order.config().belt_tier == "transport-belt"


def test_an_order_too_large_for_one_belt_of_scrap_gets_several_loops() -> None:
    result, line = so.plan(so.Order(EM, 120)), _line("science")
    assert result.loops == 2 and result.order.per_min == 60 and result.asked == so.Order(EM, 120)
    got = so.summary(result, line)
    assert got["loops"] == 2 and got["order"]["per_min"] == 120 and not got["apart"] and got["robots"] == 2 * so.make(result, line).one.robots
    whole = so.make(result, line).whole
    assert sorted((p["way"], p["kind"]) for p in whole.ports) == [("in", "fluid"), ("in", "item"), ("in", "item"), ("out", "item")]
    tiles = [(x, y) for e in whole.variant.entities for x in range(e.x, e.x2) for y in range(e.y, e.y2)]
    assert len(tiles) == len(set(tiles)) and min(x for x, _ in tiles) == 0
    assert all(p["x"] == 0 for p in whole.ports if p["way"] == "in")
    ends = {(e.x, e.y): e.name for e in whole.variant.entities}
    assert all(ends[p["x"], p["y"]] == ("pipe" if p["kind"] == "fluid" else "turbo-transport-belt") for p in whole.ports if p["way"] == "in")
    assert all(s["gives"] >= s["takes"] for s in got["supply"])
    page = _decode(so.book(result, line))["blueprint_book"]["blueprints"][0]["blueprint"]
    assert page["label"].startswith("1 Electromagnetic science pack 120") and "2 equal factories" in page["description"]


def test_settings_of_an_older_version_still_open() -> None:
    old = {"product": EM, "per_min": 30, "tier": 3, "unlocked": "legendary", "keep": "rare", "belt": None, "lang": "pl"}
    assert so.OrderRequest.model_validate(old).order() == so.Order(EM, 30)
    for wrong in ({"product": EM, "per_min": 0}, {"product": "sulfuric-acid", "per_min": 10}, {"product": EM, "per_min": 10, "belt": "rail"}):
        with pytest.raises(ValueError):
            so.OrderRequest.model_validate(wrong).order()


def test_the_book_is_the_whole_factory_and_then_its_two_halves() -> None:
    result, line = so.plan(so.Order("superconductor", 45)), _line("superconductor")
    pages = [p["blueprint"] for p in _decode(so.book(result, line))["blueprint_book"]["blueprints"]]
    assert [p["label"] for p in pages] == ["1 Superconductor 45/min", "2 Scrap loop alone", "3 Line alone"]
    names = [{e["name"] for e in p["entities"]} for p in pages]
    assert all("roboport" in n and "lightning-rod" in n for n in names), "each page stands on its own"
    assert {"recycler", "requester-chest", "passive-provider-chest"} <= names[0]
    assert "requester-chest" not in names[1] and "recycler" not in names[2]
    got = so.summary(result, line)
    assert got["joined"] and got["whole"]["width"] * got["whole"]["height"] < 900
    text = pages[0]["description"]
    assert "Logistic system" in text and f"Put {got['robots']} logistic robots" in text
    assert f"about {got['power_mw']} MW, up to {got['power_peak_mw']} MW" in text and "Heavy oil" in text
    assert 0 < got["power_mw"] < got["power_peak_mw"] and got["warm_minutes"] == 30


def test_without_a_line_the_numbers_of_the_loop_come_at_once() -> None:
    got = so.summary(so.plan(so.Order(EM, 30)))
    assert got["whole"] is None and got["line"] is None and got["robots"] is None and got["ring"]["width"] < 40


def test_the_halves_are_still_given_when_they_cannot_be_joined(monkeypatch: pytest.MonkeyPatch) -> None:
    def no(*_: object, **__: object) -> None:
        raise scrap_block.ScrapError("no way")

    monkeypatch.setattr(so.scrap_ring, "layouts", no)
    result, line = so.plan(so.Order("superconductor", 45)), _line("superconductor")
    assert len(_decode(so.book(result, line))["blueprint_book"]["blueprints"]) == 2
    got = so.summary(result, line)
    assert not got["joined"] and got["join_problem"] == "no way" and got["whole"] is None


def test_a_line_that_cannot_stand_alone_does_not_lose_the_factory(monkeypatch: pytest.MonkeyPatch) -> None:
    def no(*_: object, **__: object) -> None:
        raise scrap_block.ScrapError("no room")

    monkeypatch.setattr(so.scrap_ring, "line_alone", no)
    result, line = so.plan(so.Order("superconductor", 45)), _line("superconductor")
    assert len(_decode(so.book(result, line))["blueprint_book"]["blueprints"]) == 2 and so.summary(result, line)["joined"]


def _fake(width: int, height: int, robots: int) -> SimpleNamespace:
    return SimpleNamespace(variant=SimpleNamespace(tile_width=width, tile_height=height), robots=robots, shape=None)


def test_a_little_more_ground_is_taken_for_many_robots_less() -> None:
    """EM science 60 had 280 robots on the smallest layout and 120 on one five per cent larger."""
    small, spread, far = _fake(100, 20, 280), _fake(105, 20, 120), _fake(130, 20, 20)
    assert so.scrap_ring.preferred([far, spread, small]) == [spread, small, far]
    dear, poor = _fake(114, 20, 250), _fake(105, 20, 275)  # 14% more ground for 11% fewer robots; 5% for 2%
    assert so.scrap_ring.preferred([dear, poor, small])[0] is small


def test_a_layout_that_misses_the_order_in_the_game_is_passed_over() -> None:
    result = so.plan(so.Order("superconductor", 45))
    first, same, second, third = _fake(10, 10, 20), _fake(10, 10, 20), _fake(11, 10, 20), _fake(12, 10, 20)
    ran = []

    def game(made: dict[int, float | None]):
        def check(factory: SimpleNamespace) -> float | None:
            ran.append(factory)
            return made[id(factory)]
        return check

    layouts = [first, same, second, third]
    assert so._holding(result, layouts, game({id(first): 43.0, id(second): 45.3})) == (second, 45.3)
    assert ran == [first, second]  # the same outline and loop is not run twice, and the third not at all
    none_holds = {id(first): 41.0, id(second): 44.0, id(third): 42.0}
    assert so._holding(result, layouts, game(none_holds)) == (second, 44.0)
    assert so._holding(result, layouts, game({id(first): None})) == (first, None)


def test_the_words_of_the_book_follow_the_language() -> None:
    result, line = so.plan(so.Order("superconductor", 45)), _line("superconductor")
    english, polish = (_decode(so.book(result, line, lang))["blueprint_book"]["blueprints"][0]["blueprint"] for lang in ("en", "pl"))
    assert polish["description"].startswith("Złom ") and polish["entities"] == english["entities"]
    for lang in LANGS:  # every language has every word, also with its places for numbers and names
        assert set(so.TEXT[lang]) == set(so.TEXT["en"])
