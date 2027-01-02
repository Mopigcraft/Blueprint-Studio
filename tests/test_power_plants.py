"""Power plants: every size stands without collisions, is one network, and gives the planned megawatts in the game."""

from __future__ import annotations

import pytest

from bp_studio.catalog import BELTS, pole_reach
from bp_studio.oracle import oracle_available
from bp_studio.power_plants import (
    BOILER_WATER,
    KINDS,
    LIMITS,
    PLANET_SUN,
    SOLAR_MOST,
    PlantError,
    PowerPlant,
    _networks,
    blueprint_of,
    build_plant,
    fusion_mw,
    nuclear_mw,
    solar_mw,
    solar_tiles,
    steady_mw,
    steam_block_mw,
)

SIZES = {
    "steam": [1, 1.8, 3, 7, 20, 54, 55, 111, 500, 2000],
    "solar": [1, 5, 24, 150],
    "nuclear": [10, 40, 41, 160, 300, 480, 800, 1120, 1121, 5000, 20_000],
    "fusion": [25, 88, 89, 200, 380, 450, 700, 1000, 1150, 1200, 5000, 20_000],
}
ELECTRIC = {"steam-engine", "solar-panel", "accumulator", "steam-turbine", "fusion-generator", "fusion-reactor", "cryogenic-plant", "inserter", "long-handed-inserter", "roboport", "pump"}


def _check(p: PowerPlant) -> None:
    v = p.variant
    taken: set[tuple[int, int]] = set()
    for e in v.entities:
        tiles = {(x, y) for x in range(e.x, e.x2) for y in range(e.y, e.y2)}
        assert not tiles & taken, e
        assert all(0 <= x < v.tile_width and 0 <= y < v.tile_height for x, y in tiles)
        taken |= tiles
    poles = [e for e in v.entities if e.role == "pole"]
    assert len(_networks(poles)) == 1
    lit: set[tuple[int, int]] = set()
    for q in poles:
        side = pole_reach(q)[0]
        m = (side - q.width) // 2
        lit |= {(x, y) for x in range(q.x - m, q.x2 + m) for y in range(q.y - m, q.y2 + m)}
    for e in v.entities:
        if e.name in ELECTRIC:
            assert any((x, y) in lit for x in range(e.x, e.x2) for y in range(e.y, e.y2)), f"{e.name} at {e.x},{e.y} has no power"
    for port in p.ports:
        x, y = port["x"] + port["dx"], port["y"] + port["dy"]
        while 0 <= x < v.tile_width and 0 <= y < v.tile_height:
            assert (x, y) not in taken, f"the way to {port['name']} is blocked at {x},{y}"
            x, y = x + port["dx"], y + port["dy"]


@pytest.mark.parametrize(("kind", "mw"), [(k, m) for k, sizes in SIZES.items() for m in sizes])
def test_plant_of_any_size_stands_and_is_one_network(kind: str, mw: float) -> None:
    p = build_plant(kind, mw)  # type: ignore[arg-type]
    assert p.planned_mw >= mw
    _check(p)


@pytest.mark.parametrize("belt", ["transport-belt", "fast-transport-belt", "express-transport-belt"])
@pytest.mark.parametrize("fuel", ["coal", "solid-fuel"])
def test_a_faster_belt_makes_longer_steam_blocks(fuel: str, belt: str) -> None:
    full = steam_block_mw(fuel, belt)
    one = build_plant("steam", full, fuel, belt=belt)  # type: ignore[arg-type]
    _check(one)
    assert one.copies == 1
    assert one.supplies()[fuel] <= 0.9 * BELTS[belt].items_per_sec + 1e-6
    assert [p["per_sec"] for p in one.ports if p["name"] == "water"] == [6.0 * one.counts["boiler"]]  # all of it at one end
    if full + 1 <= LIMITS["steam"][1]:
        assert build_plant("steam", full + 1, fuel, belt=belt).copies == 2  # type: ignore[arg-type]


@pytest.mark.parametrize("mw", [1, 1.8, 2, 10, 19, 55, 111, 499])
def test_every_boiler_has_two_engines(mw: float) -> None:
    p = build_plant("steam", mw)
    assert p.counts["steam-engine"] == 2 * p.counts["boiler"]


@pytest.mark.parametrize("mw", [41, 480, 1121, 5000, 20_000])
def test_nuclear_is_one_block_with_as_few_reactors_as_two_rows_allow(mw: float) -> None:
    p = build_plant("nuclear", mw)
    assert p.copies == 1
    columns = p.counts["nuclear-reactor"] // 2
    pipes = [e for e in p.variant.entities if e.name == "pipe"]
    assert max(e.x for e in pipes) - min(e.x for e in pipes) < 315  # further apart the game stops the flow
    assert nuclear_mw(columns) >= mw > (nuclear_mw(columns - 1) if columns > 1 else 0)


@pytest.mark.parametrize("mw", [89, 450, 1200, 5000, 20_000])
def test_fusion_reactors_touch_as_often_as_the_plan_counts(mw: float) -> None:
    p = build_plant("fusion", mw)
    assert p.copies == 1
    reactors = [e for e in p.variant.entities if e.name == "fusion-reactor"]
    ways = {(0, -3), (0, 3), (-3, 0), (3, 0)}
    doors = [{(2 * e.x + 6 + 2 * dx + (3 * s if dx == 0 else 0), 2 * e.y + 6 + 2 * dy + (3 * s if dy == 0 else 0)) for dx, dy in ways for s in (-1, 1)} for e in reactors]
    touching = sum(bool(a & b) for i, a in enumerate(doors) for b in doors[:i])
    assert fusion_mw(len(reactors)) == 100 * (len(reactors) + 2 * touching)
    fed = {(e.x, e.y + (1 if e.direction == 0 else -1)) for e in p.variant.entities if e.name == "inserter"}
    assert all(any(r.x <= x < r.x2 and r.y <= y < r.y2 for x, y in fed) for r in reactors)


@pytest.mark.parametrize("mw", [25, 89, 450, 700, 1200, 2000, 5000, 10_000, 20_000])
def test_no_hot_pipe_at_the_cold_side_of_a_fusion_reactor(mw: float) -> None:
    p = build_plant("fusion", mw)
    pipes = {(e.x, e.y): e.fluid_name for e in p.variant.entities if e.role == "pipe"}
    for r in (e for e in p.variant.entities if e.name == "fusion-reactor"):
        for x in (r.x - 1, r.x2):
            for y in (r.y + 1, r.y + 4):
                assert pipes.get((x, y)) != "fluoroketone-hot", f"{mw} MW: hot pipe at the cold opening {x},{y}"


@pytest.mark.parametrize(("kind", "mw", "reactors", "gives", "steps"), [
    ("nuclear", 10, 1, 40, (None, 160)), ("nuclear", 500, 6, 800, (480, 1120)), ("nuclear", 20_000, 126, 20_000, (19_680, None)),
    ("fusion", 25, 1, 86.88, (None, 375.36)), ("fusion", 500, 3, 863.84, (375.36, 1352.32)), ("heating", 100, 3, 120, (80, 160)),
])
def test_whole_reactors_get_everything_they_can_feed(kind: str, mw: float, reactors: int, gives: float, steps: tuple[float | None, float | None]) -> None:
    """500 MW used to get 6 reactors, enough for 800, with turbines for 500 only."""
    p = build_plant(kind, mw, "solid-fuel")  # type: ignore[arg-type]
    assert (p.counts["heating-tower" if kind == "heating" else f"{kind}-reactor"], p.planned_mw) == (reactors, gives)
    assert p.summary()["steps"] == steps
    if kind != "fusion":
        assert p.counts["heat-exchanger"] * 10 == gives
    if steps[0]:
        assert build_plant(kind, steps[0], "solid-fuel").planned_mw == steps[0]  # type: ignore[arg-type]


@pytest.mark.parametrize("kind", ["nuclear", "heating"])
@pytest.mark.parametrize("mw", [40, 80, 160, 240, 480, 500])
def test_the_left_half_is_like_the_right(kind: str, mw: float) -> None:
    """The last level of turbines used to fill from the left and left a hole on one side."""
    things = build_plant(kind, mw, "solid-fuel").variant.entities  # type: ignore[arg-type]
    towers = [e for e in things if e.name == "heating-tower"]
    top = min((e.y for e in towers), default=0)
    uneven = len({sum(e.y == y for e in towers) for y in {e.y for e in towers}}) > 1  # 7 towers above and 6 below: each row has a middle of its own
    halves = [[e for e in things if e.y < top], [e for e in things if e.y > top + 3]] if uneven else [things]
    for half in halves:
        middles = []
        for name in ("steam-turbine", "heat-exchanger"):
            rows: dict[int, set[int]] = {}
            for e in half:
                if e.name == name:
                    rows.setdefault(e.y, set()).add(2 * e.x + e.width)
            ends = {min(r) + max(r) for r in rows.values()}
            assert len(ends) == 1
            assert all({min(r) + max(r) - x for x in r} == r for r in rows.values())
            middles.append(ends.pop() / 4)
        assert abs(middles[0] - middles[1]) <= 1  # tiles; three wide turbines cannot always meet the middle


def test_solar_with_roboports() -> None:
    p = build_plant("solar", 20, roboports=True)
    _check(p)
    ports = [e for e in p.variant.entities if e.name == "roboport"]
    assert len(ports) >= 4
    near = [min(max(abs(a.x - b.x), abs(a.y - b.y)) for b in ports if b is not a) for a in ports]
    assert max(near) <= 50


def test_the_light_of_the_planets_is_that_of_the_game() -> None:
    raw = pytest.importorskip("draftsman.data.planets").raw
    for name, (light, day) in PLANET_SUN.items():
        said = raw[name].get("surface_properties") or {}
        assert (said.get("solar-power", 100) / 100, said.get("day-night-cycle", 25_200) / 60) == (light, day), name


@pytest.mark.parametrize("planet", PLANET_SUN)
def test_solar_blocks_join_their_copies(planet: str) -> None:
    from draftsman.blueprintable import Blueprint

    one, four = (build_plant("solar", 1, planet=planet, block=n) for n in (1, 4))  # type: ignore[arg-type]
    _check(four)
    assert (one.variant.tile_width, four.variant.tile_width, four.counts["roboport"]) == (50, 100, 4)
    assert four.planned_mw == pytest.approx(4 * solar_mw(planet, "block"), abs=0.01)  # type: ignore[arg-type]
    subs = [(e.x, e.y) for e in one.variant.entities if e.name == "substation"]
    assert any((x + 50 - a) ** 2 + (y - b) ** 2 <= 18**2 for x, y in subs for a, b in subs), "no wire to the next copy"
    bp = Blueprint.from_string(blueprint_of(four))
    assert bp.absolute_snapping and (bp.snapping_grid_size.x, bp.snapping_grid_size.y) == (100, 100)
    for r in (False, True):
        _check(build_plant("solar", SOLAR_MOST[planet], roboports=r, planet=planet))  # type: ignore[arg-type]
    if planet == "fulgora":  # every tile within reach of a rod: storms destroy what is not
        rods = [(e.x, e.y) for e in one.variant.entities if e.name == "lightning-rod"]
        assert all(any((x - a) ** 2 + (y - b) ** 2 <= 15**2 for a, b in rods) for x in range(50) for y in range(50))
    assert solar_tiles()[planet]["block"]["roboport"]


def test_ratios() -> None:
    steam = build_plant("steam", 36)
    assert (steam.counts["boiler"], steam.counts["steam-engine"]) == (20, 40)
    assert steam.supplies() == {"coal": 9.0, "water": 20 * BOILER_WATER}
    assert build_plant("steam", 36, fuel="solid-fuel").supplies()["solid-fuel"] == 3.0
    assert steady_mw(25, 21) == pytest.approx(1.05, abs=0.01)  # the ratio every player knows
    assert [nuclear_mw(n) for n in (1, 2, 3, 4)] == [160, 480, 800, 1120]
    assert [fusion_mw(n) for n in (1, 2, 3, 4)] == [100, 400, 900, 1400]  # the table of the wiki
    four = build_plant("nuclear", 480)
    assert (four.counts["nuclear-reactor"], four.counts["heat-exchanger"]) == (4, 48)


def test_what_cannot_be_built_says_so() -> None:
    for kind in KINDS:
        low, high = LIMITS[kind]
        for mw in (low / 2, high * 2, float("nan"), float("inf")):
            with pytest.raises(PlantError):
                build_plant(kind, mw)
    with pytest.raises(PlantError):
        build_plant("wind", 10)  # type: ignore[arg-type]
    for more in ({"planet": "aquilo"}, {"block": 2}, {"planet": "fulgora"}):  # Fulgora: at most 40 MW
        with pytest.raises(PlantError):
            build_plant("solar", 50, **more)  # type: ignore[arg-type]
    with pytest.raises(PlantError):
        build_plant("steam", 10, fuel="spoilage")  # type: ignore[arg-type]
    with pytest.raises(PlantError):
        build_plant("steam", 10, belt="turbo-transport-belt")  # type: ignore[arg-type]


@pytest.mark.parametrize("kind", KINDS)
def test_blueprint_string_holds_everything(kind: str) -> None:
    from draftsman.blueprintable import Blueprint

    p = build_plant(kind, 100)  # type: ignore[arg-type]
    bp = Blueprint.from_string(blueprint_of(p))
    assert len(bp.entities) == len(p.variant.entities)
    assert "MW" in bp.label
    assert "planned" in bp.description


@pytest.mark.game
@pytest.mark.skipif(not oracle_available(), reason="needs Factorio")
@pytest.mark.parametrize(("kind", "sizes"), [("steam", (20, 100)), ("solar", (5,)), ("nuclear", (40, 480)), ("nuclear", (5000,)), ("fusion", (80, 350, 1000)), ("fusion", (5000,)),
                                               ("heating", (120, 240)), ("lightning", (48,))])
def test_plant_gives_the_planned_power_in_factorio(kind: str, sizes: tuple[float, ...]) -> None:
    from bp_studio.power_test import measure_plants

    report = measure_plants([build_plant(kind, mw) for mw in sizes])  # type: ignore[arg-type]
    assert report["ok"], report["error"]
    for r in report["results"]:
        assert r["passed"], r


@pytest.mark.game
@pytest.mark.skipif(not oracle_available(), reason="needs Factorio")
def test_every_strength_of_fuel_burns_in_factorio() -> None:
    """Weak fuel needs two burner inserters at each boiler; the best one lies on the belt for hours."""
    from bp_studio.power_test import measure_plants

    report = measure_plants([build_plant("steam", 54, "wood", belt="fast-transport-belt"), build_plant("steam", 27, "coal"), build_plant("steam", 100, "nuclear-fuel")])
    assert report["ok"], report["error"]
    for r in report["results"]:
        assert r["passed"], r


@pytest.mark.game
@pytest.mark.skipif(not oracle_available(), reason="needs Factorio")
@pytest.mark.parametrize("planet", PLANET_SUN)
def test_solar_blocks_work_on_every_planet_in_factorio(planet: str) -> None:
    """Under the light of the planet, on Fulgora in its storms: one electric and one robot network, nothing lost, all of the power."""
    from bp_studio.power_test import measure_plants

    report = measure_plants([build_plant("solar", 1, planet=planet, block=4), build_plant("solar", 5, planet=planet)])  # type: ignore[arg-type]
    assert report["ok"], report["error"]
    for r in report["results"]:
        assert r["passed"], r


@pytest.mark.game
@pytest.mark.skipif(not oracle_available(), reason="needs Factorio")
def test_the_longest_steam_blocks_give_their_power_in_factorio() -> None:
    from bp_studio.power_test import measure_plants

    report = measure_plants([build_plant("steam", 162, belt="express-transport-belt"), build_plant("steam", 360, "solid-fuel", belt="express-transport-belt")])
    assert report["ok"], report["error"]
    for r in report["results"]:
        assert r["passed"], r


@pytest.mark.game
@pytest.mark.skipif(not oracle_available(), reason="needs Factorio")
def test_the_measurement_sees_a_plant_that_is_too_small() -> None:
    from bp_studio.power_test import measure_plants

    p = build_plant("steam", 9)
    p.planned_mw *= 1.25
    r = measure_plants([p])["results"][0]
    assert not r["passed"]
    assert r["share"] == pytest.approx(0.8, abs=0.01)


def test_page_and_assistant_get_the_same_plant() -> None:
    from fastapi.testclient import TestClient

    from bp_studio.mcp_tools import Studio
    from bp_studio.server import app

    client = TestClient(app, base_url="http://127.0.0.1")
    got = client.post("/api/power/build", json={"kind": "nuclear", "mw": 160}).json()
    assert got["planned_mw"] >= 160
    assert {e["port"] for e in got["view"]["entities"] if e.get("port")} == {"in", "out"}
    assert client.post("/api/power/build", json={"kind": "nuclear", "mw": 99_999}).status_code == 400
    import threading

    told = Studio.design_power_plant(None, {"kind": "nuclear", "megawatts": 160, "max_entities": 100}, threading.Event())  # type: ignore[arg-type]
    assert told["blueprint"] == got["blueprint"]
    assert sum(c["entities_count"] for c in told["chunks"]) == told["entities_total"] == len(got["view"]["entities"])


def test_the_tip_on_the_page_says_what_the_blocks_have() -> None:
    import re
    from pathlib import Path

    from bp_studio.power_plants import solar_mw, solar_tiles

    text = (Path(__file__).resolve().parents[1] / "src/bp_studio/static/power.js").read_text(encoding="utf-8")
    said = {p: [float(x) for x in v.split(",")] for p, v in re.findall(r"(\w+): \[([\d., ]+)\]", re.search(r"const PW_SUN = \{(.+?)\};", text)[1])}
    assert set(said) == set(solar_tiles())
    for planet, (panels, stores, mw) in said.items():
        block = solar_tiles()[planet]["block"]
        assert (panels, stores) == (len(block["solar-panel"]), len(block["accumulator"])) and mw == pytest.approx(solar_mw(planet, "block"), rel=0.02)


def test_a_steam_plant_burns_no_seeds_and_heating_towers_do() -> None:
    for fuel in ("yumako-seed", "jellynut-seed", "carbon"):
        with pytest.raises(PlantError, match="unknown fuel"):
            build_plant("steam", 36, fuel)  # type: ignore[arg-type]
    assert build_plant("heating", 40, "yumako-seed").supplies()["yumako-seed"] == 4.0


@pytest.mark.parametrize(("mw", "row"), [(363.6, 0), (1350, 0), (1000, 150)])
def test_a_long_row_has_one_whole_belt_and_pumps_after_every_100_boilers(mw: float, row: int) -> None:
    p = build_plant("steam", mw, "rocket-fuel", row=row)
    _check(p)
    rows: dict[int, list[int]] = {}
    for e in p.variant.entities:
        if e.name == "transport-belt":
            rows.setdefault(e.y, []).append(e.x)
    assert len(rows) == p.copies
    for xs in rows.values():  # one tile was missing at each gap once: the game left all boilers behind it cold
        assert sorted(xs) == list(range(max(xs) + 1))
    water = [q["per_sec"] for q in p.ports if q["name"] == "water"]
    assert sum(water) == pytest.approx(6 * p.counts["boiler"], abs=0.1)
    assert len(water) == 1 and all(q["x"] == 0 for q in p.ports)  # one pipe in for all the blocks
    for y in rows:  # at every gap the pumps of both rows carry what all boilers behind them drink, with room to spare
        things = [e for e in p.variant.entities if y - 14 <= e.y <= y + 14]
        for x in {e.x for e in things if e.name == "pump"}:
            behind = 6 * sum(e.name == "boiler" and e.x > x for e in things)
            assert behind <= 0.61 * 1200 * sum(e.name == "pump" and e.x == x for e in things)


@pytest.mark.game
@pytest.mark.skipif(not oracle_available(), reason="needs Factorio")
def test_blocks_past_one_stretch_of_pipe_drink_through_pumps_in_factorio() -> None:
    """600 MW is 12 blocks, one below another: the last two get their water only if the pumps under the tenth work."""
    from bp_studio.power_test import measure_plants

    plant = build_plant("steam", 600)
    assert plant.copies > 10 and plant.counts["pump"]
    report = measure_plants([plant], timeout_sec=3600)
    assert report["ok"], report["error"]
    assert report["results"][0]["passed"] and report["results"][0]["share"] >= 0.995, report["results"][0]
