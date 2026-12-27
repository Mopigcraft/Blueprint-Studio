"""Mines, laboratories and the starter kit: everything stands, has power, needs no Logistics, and makes in the game what was planned."""

from __future__ import annotations

import math

import pytest

from bp_studio import tech_filter
from bp_studio.catalog import pole_reach
from bp_studio.oracle import oracle_available
from bp_studio.power_plants import _networks
from bp_studio.start_base import DRILL, KW, LAB, PACKS, RED, SIDES, BaseError, BaseRequest, Block, blueprint_of, book_of, first_base, kit, labs, mine


def _check(b: Block) -> None:
    v = b.variant
    taken: set[tuple[int, int]] = set()
    for e in v.entities:
        tiles = {(x, y) for x in range(e.x, e.x2) for y in range(e.y, e.y2)}
        assert not tiles & taken and all(0 <= x < v.tile_width and 0 <= y < v.tile_height for x, y in tiles), e
        taken |= tiles
    poles = [e for e in v.entities if e.role == "pole"]
    assert len(_networks(poles)) == 1
    lit: set[tuple[int, int]] = set()
    for q in poles:
        m = (pole_reach(q)[0] - q.width) // 2
        lit |= {(x, y) for x in range(q.x - m, q.x2 + m) for y in range(q.y - m, q.y2 + m)}
    for e in v.entities:
        if e.name in KW:
            assert any((x, y) in lit for x in range(e.x, e.x2) for y in range(e.y, e.y2)), f"{b.name}: {e.name} at {e.x},{e.y} has no power"
    belts = {(e.x, e.y) for e in v.entities if e.name.endswith("transport-belt")}
    known = tech_filter.at_stage("start")
    assert known is not None
    assert all(known.has(n) for n in b.counts if not n.endswith("transport-belt")), "needs more than the start of the game"
    for p in b.ports:
        assert p["kind"] == "fluid" or (p["x"], p["y"]) in belts
        x, y = p["x"] + p["dx"], p["y"] + p["dy"]
        while 0 <= x < v.tile_width and 0 <= y < v.tile_height:
            assert (x, y) not in taken, f"{b.name}: the way to {p['name']} is blocked"
            x, y = x + p["dx"], y + p["dy"]


@pytest.mark.parametrize("belt", ["transport-belt", "fast-transport-belt", "express-transport-belt"])
@pytest.mark.parametrize("width", [5, 11, 14, 32, 200])
def test_mines_of_any_size(belt: str, width: int) -> None:
    for rate in (0.5, 1, 1.5, 5, 7.5, 15, 22.3, 60):
        b = mine("iron-ore", rate, belt, width)
        _check(b)
        assert b.counts[DRILL] == math.ceil(rate / 0.5)
        assert sum(p["per_sec"] for p in b.ports) == pytest.approx(b.makes["iron-ore"]) and b.makes["iron-ore"] >= rate


@pytest.mark.parametrize("side", SIDES)
def test_a_turned_mine_keeps_its_exit_on_that_side(side: str) -> None:
    b = mine("coal", 5, patch_width=14, exit_side=side)  # type: ignore[arg-type]
    _check(b)
    ways = {(1, 0): "east", (0, 1): "south", (-1, 0): "west", (0, -1): "north"}
    assert {ways[p["dx"], p["dy"]] for p in b.ports} == {side}


@pytest.mark.parametrize("kinds", [1, 2, 3, 4])
@pytest.mark.parametrize("side", SIDES)
def test_laboratories(kinds: int, side: str) -> None:
    for rate in (0.05, 0.1, 0.5, 1.03, 3):
        b = labs(rate, list(PACKS[:kinds]), 30, side)  # type: ignore[arg-type]
        _check(b)
        assert b.counts[LAB] == math.ceil(rate * 30 - 1e-6)
        assert {p["name"] for p in b.ports} == set(PACKS[:kinds])


@pytest.mark.parametrize("tenths", range(1, 16))
def test_a_first_base_of_every_size(tenths: int) -> None:
    b = first_base(tenths / 10)
    _check(b)
    assert b.makes[RED] == pytest.approx(tenths / 10)
    assert {p["name"] for p in b.ports} == {"iron-ore", "copper-ore", "coal"}


@pytest.mark.parametrize("rate", [0.1, 0.3, 0.5, 1.0, 1.5])
def test_the_pieces_of_a_kit_fit_together(rate: float) -> None:
    blocks = kit(rate)
    for b in blocks:
        _check(b)
    by = {b.key: b for b in blocks}
    for key, item in (("iron", "iron-ore"), ("copper", "copper-ore"), ("coal", "coal")):
        assert by[key].makes[item] >= by["base"].variant.raw_inputs_per_sec[item] - 1e-9
    assert by["fuel"].makes["coal"] >= by["power"].notes["plant"].supplies()["coal"]
    assert by["power"].notes["planned_mw"] >= sum(b.power_mw for b in blocks)
    from bp_studio.rivals import decode

    assert len(decode(book_of(blocks, "kit"))["blueprint_book"]["blueprints"]) == 6


def test_wrong_orders_are_refused_in_plain_words() -> None:
    with pytest.raises(BaseError, match="from 0.1 to 1.5"):
        BaseRequest(kind="kit", per_sec=2).build()
    with pytest.raises(BaseError, match="unknown or later science pack"):
        labs(1, ["space-science-pack"])
    with pytest.raises(BaseError, match="unknown ore"):
        mine("uranium-ore", 1)  # type: ignore[arg-type]
    assert blueprint_of(first_base(0.1)).startswith("0")


@pytest.mark.skipif(not oracle_available(), reason="Factorio is not installed")
def test_in_the_game() -> None:
    from bp_studio.base_test import measure_bases

    groups = [[mine("iron-ore", 15, patch_width=60)], [mine("coal", 5, patch_width=14, exit_side="south")], [mine("copper-ore", 7.5, patch_width=11)],
              [mine("stone", 20, patch_width=30, exit_side="west")], [mine("iron-ore", 30, "fast-transport-belt", 60, "north")],
              [labs(0.5, list(PACKS))], [labs(0.3, list(PACKS[:3]), 20, "north")], [labs(0.5, list(PACKS[:2]))], [labs(1, [RED])],
              [first_base(0.1)], [first_base(0.4)], [first_base(1.5)], kit(0.3), kit(0.5), kit(1.5, patch_width=20)]
    report = measure_bases(groups)  # type: ignore[arg-type]
    assert report["ok"], report["error"]
    for r in report["results"]:
        print(r["name"], r["rates"])
        assert r["passed"], r


@pytest.mark.parametrize("wish", [{"kind": "crushers", "asteroid": "oxide", "per_sec": 22.5}, {"kind": "oilfuel", "per_sec": 45, "belt": "express-transport-belt"}, {"kind": "oilfuel", "per_sec": 0.5}])
def test_crushers_and_solid_fuel_from_oil_come_as_one_piece(wish: dict) -> None:
    (b,) = BaseRequest(**wish).build()
    assert b.key == wish["kind"] and list(b.makes.values()) == [wish["per_sec"]]
    assert "plant" not in b.summary() and blueprint_of(b).startswith("0")


def test_solid_fuel_from_oil_has_to_fit_on_its_belt() -> None:
    with pytest.raises(ValueError):
        BaseRequest(kind="oilfuel", per_sec=20).build()
