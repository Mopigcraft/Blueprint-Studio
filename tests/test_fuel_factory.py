"""The solid fuel factory in front of a steam plant (`fuel_factory.py`): the block itself, the page, and in the real game."""

from __future__ import annotations

import threading

from fastapi.testclient import TestClient
import pytest

from bp_studio import fuel_factory as ff
from bp_studio.catalog import BELTS
from bp_studio.fuel_test import measure_fuel
from bp_studio.mcp_tools import Studio
from bp_studio.oracle import oracle_available
from bp_studio.power_plants import PlantError, build_plant
from bp_studio.rivals import decode
from bp_studio.server import app

in_game = pytest.mark.skipif(not oracle_available(), reason="Factorio is not installed")


@pytest.mark.parametrize("belt", ["transport-belt", "fast-transport-belt", "express-transport-belt"])
@pytest.mark.parametrize("module, beacon", [("none", "none"), ("speed-module-3", "speed-module-3"), ("productivity-module-3", "speed-module"), ("efficiency-module-2", "none"),
                                            ("productivity-module-3", "none")])
def test_every_size_is_built_and_fed(belt: str, module: str, beacon: str) -> None:
    for mw in (1, 7, 40, 155, 325, 500, 1100, 2000):
        f = ff.for_plant(mw, belt, module=module, beacon=beacon)
        plant = build_plant("steam", mw, "solid-fuel", belt=belt)  # type: ignore[arg-type]
        assert f.copies == plant.copies
        assert f.copies * f.wanted >= plant.supplies()["solid-fuel"] - 1e-6
        assert f.made >= f.wanted - 1e-9
        assert f.wanted + f.own_mw / 12 <= BELTS[belt].items_per_sec + 1e-9
        things = f.variant.entities
        poles = [e for e in things if e.name == "medium-electric-pole"]
        assert all(any(e.x - 4 < p.x < e.x2 + 3 and e.y - 4 < p.y < e.y2 + 3 for p in poles) for e in things
                   if e.name in ("chemical-plant", "beacon", "steam-engine", "fast-inserter", "bulk-inserter"))


def test_its_own_boilers_carry_the_factory_and_its_oil() -> None:
    f = ff.for_plant(100, "transport-belt")
    oil = next(p["per_sec"] for p in f.ports if p["name"] == ff.OIL)
    assert f.own_mw >= f.uses_mw + oil * ff.OIL_MW
    assert f.first_start == {"solid-fuel": ff.START_FUEL * f.own_mw / 1.8}
    without = ff.for_plant(100, "transport-belt", own_power=False)
    assert without.own_mw == 0 and "boiler" not in without.counts and without.wanted == f.wanted


def test_a_hungry_factory_on_a_full_belt_carries_only_itself() -> None:
    """Productivity modules 3 on a yellow belt: the fuel for the power of the refineries did not fit, and nothing was built."""
    f = ff.for_plant(155, "transport-belt", module="productivity-module-3")
    assert not f.for_oil and f.own_mw >= f.uses_mw
    assert ff.for_plant(155, "transport-belt").for_oil


def test_the_stock_is_as_long_as_wanted_and_needs_no_power() -> None:
    f = ff.for_plant(40, "transport-belt", minutes=10, own_power=False)
    assert 10 <= f.stock_minutes < 14
    entities = decode(ff.blueprint_of(f))["blueprint"]["entities"]
    chests = [e for e in entities if e["name"] == ff.CHEST]
    assert sum(e["bar"] * ff.STACK for e in chests) == f.stock
    assert sum(e["name"] == ff.BURNER for e in entities) == 2 * len(chests)
    assert ff.CHEST not in ff.for_plant(40, "transport-belt", minutes=0).counts


def test_what_cannot_be_built_is_told_in_words() -> None:
    for wrong in ({"module": "quality-module"}, {"beacon": "productivity-module"}, {"minutes": 31}):
        with pytest.raises(PlantError):
            ff.for_plant(40, "transport-belt", **wrong)
    with pytest.raises(PlantError):
        ff.fuel_factory(16, "transport-belt")


def test_the_page_and_the_assistants_get_it_beside_the_plant() -> None:
    client = TestClient(app)
    ask = {"kind": "steam", "mw": 40, "fuel": "solid-fuel", "factory": {"module": "speed-module", "beacon": "none", "minutes": 5, "own_power": True}}
    got = client.post("/api/power/build", json=ask).json()
    assert got["kind"] == "steam" and got["factory"]["kind"] == "fuel"
    assert got["factory"]["blueprint"].startswith("0") and got["factory"]["blueprint"] != got["blueprint"]
    assert "factory" not in client.post("/api/power/build", json={k: v for k, v in ask.items() if k != "factory"}).json()
    assert client.post("/api/power/build", json={**ask, "fuel": "coal"}).status_code == 400
    assert client.post("/api/power/build", json={**ask, "factory": {"minutes": 99}}).status_code == 400
    told = Studio.design_power_plant(None, {"kind": "steam", "megawatts": 40, "fuel": "solid-fuel", "fuel_factory": {"minutes": 5}}, threading.Event())  # type: ignore[arg-type]
    assert told["fuel_factory"]["stock"] > 0 and told["fuel_factory"]["blueprint"].startswith("0")


BELT_COLOURS = ["transport-belt", "fast-transport-belt", "express-transport-belt", "turbo-transport-belt"]


@pytest.mark.parametrize("belt", BELT_COLOURS)
@pytest.mark.parametrize("module, beacon", [("none", "none"), ("speed-module-3", "speed-module-3"), ("productivity-module-3", "speed-module-3")])
def test_full_belts_are_one_factory_of_shared_rows(belt: str, module: str, beacon: str) -> None:
    """One column of light oil, one row of beacons between neighbours, all powered by one network.

    With beacons the pipe between the belts was once missing: two of three stayed empty in the game (44.8 of 135/s)."""
    rate = BELTS[belt].items_per_sec
    one = ff.full_belts(belt, 1, module, beacon)
    for belts in range(1, ff.MOST_BELTS + 1):
        f = ff.full_belts(belt, belts, module, beacon)
        assert f.wanted == rate * belts and f.made == pytest.approx(f.wanted)
        assert [p["per_sec"] for p in f.ports if p["way"] == "out"] == [rate] * belts
        things = f.variant.entities  # building them already fails if two stand on one tile
        tiles = [(x, y) for e in things for x in range(e.x, e.x2) for y in range(e.y, e.y2)]
        assert len(tiles) == len(set(tiles))

        pipes = {(e.x, e.y): e for e in things if e.name in ("pipe", "pipe-to-ground")}
        port = next(p for p in f.ports if p["way"] == "in")
        assert port["x"] == 0  # at the west edge
        seen, row = {(port["x"], port["y"])}, [(port["x"], port["y"])]
        while row:
            x, y = row.pop()
            near = [(x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)]
            if pipes[x, y].name == "pipe-to-ground":  # and the other end of the tunnel
                near += [(x + d, y) for d in range(-11, 12) if (x + d, y) in pipes and pipes[x + d, y].name == "pipe-to-ground"]
            for n in near:
                if n in pipes and n not in seen:
                    seen.add(n)
                    row.append(n)
        assert seen == set(pipes)  # all plants keep their oil
        # Pipes one above another stand only in that one column: nowhere else do two rows of pipes touch
        assert {x for x, y in pipes if (x, y + 1) in pipes} == {0}
        column = sorted(y for x, y in pipes if x == 0)
        assert column == list(range(column[0], column[-1] + 1))

        poles = [e for e in things if e.name == "medium-electric-pole"]
        assert all(any(e.x - 4 < p.x < e.x2 + 3 and e.y - 4 < p.y < e.y2 + 3 for p in poles) for e in things
                   if e.name in ("chemical-plant", "beacon", "fast-inserter", "bulk-inserter"))
        joined, left = [poles[0]], poles[1:]
        for p in joined:
            near_poles = [q for q in left if (p.x - q.x) ** 2 + (p.y - q.y) ** 2 <= 81]
            joined += near_poles
            left = [q for q in left if q not in near_poles]
        assert not left

        if beacon != "none" and belts > 1:
            assert f.counts["beacon"] < belts * one.counts["beacon"]
            assert f.variant.tile_height == one.variant.tile_height + 14 * (belts - 1)
            assert f.uses_mw < belts * one.uses_mw


def test_full_belts_on_the_page_and_for_the_assistants() -> None:
    client = TestClient(app)
    got = client.post("/api/power/build", json={"kind": "fuel", "belt": "turbo-transport-belt", "belts": 2, "module": "none", "beacon": "none"}).json()
    assert got["kind"] == "fuel" and got["wanted"] == 120 and got["supplies"] == [{"name": "light-oil", "per_sec": 1200.0}]
    assert client.post("/api/power/build", json={"kind": "fuel", "belts": 99}).status_code == 400
    told = Studio.design_power_plant(Studio, {"kind": "fuel", "belt": "fast-transport-belt", "full_belts": 2}, threading.Event())  # type: ignore[arg-type]
    assert told["wanted"] == 60 and told["blueprint"].startswith("0")


@in_game
@pytest.mark.parametrize("belt, belts, module, beacon", [("express-transport-belt", 3, "speed-module-3", "speed-module-3"), ("transport-belt", 4, "none", "none"),
                                                        ("turbo-transport-belt", 1, "speed-module-3", "speed-module-3")])
def test_full_belts_in_factorio(belt: str, belts: int, module: str, beacon: str) -> None:
    r = measure_fuel(ff.full_belts(belt, belts, module, beacon))
    assert r["ok"], r["error"]
    assert r["passed"], r["failed"]
    assert r["real"] >= 0.99 * r["planned"]  # fast plants with one arm each left gaps in the lane: 58.28 of 60


@in_game
@pytest.mark.parametrize("mw, own_power, module, beacon", [(100, True, "none", "none"), (100, False, "productivity-module-3", "speed-module-3"), (5, True, "none", "none")])
def test_the_factory_and_its_stock_in_factorio(mw: float, own_power: bool, module: str, beacon: str) -> None:
    """With power of its own the oil is cut off, without it the power: the stock has to last as planned."""
    r = measure_fuel(ff.for_plant(mw, "transport-belt", module=module, beacon=beacon, minutes=5, own_power=own_power))
    assert r["ok"], r["error"]
    assert r["passed"], r["failed"]
