"""Power plants: every size stands without collisions, is one network, and gives the planned megawatts in the game."""

from __future__ import annotations

import pytest

from bp_studio.catalog import pole_reach
from bp_studio.oracle import oracle_available
from bp_studio.power_plants import (
    BOILER_WATER,
    KINDS,
    LIMITS,
    SOLAR_TILE,
    PlantError,
    PowerPlant,
    _networks,
    blueprint_of,
    build_plant,
    fusion_mw,
    nuclear_mw,
)

SIZES = {
    "steam": [1, 1.8, 3, 7, 20, 54, 55, 111, 500],
    "solar": [1, 5, 24, 150],
    "nuclear": [10, 40, 41, 160, 300, 480, 800, 1120, 1121, 5000],
    "fusion": [25, 88, 89, 200, 380, 450, 700, 1000, 1150, 1200, 5000],
}
ELECTRIC = {"steam-engine", "solar-panel", "accumulator", "steam-turbine", "fusion-generator", "fusion-reactor", "cryogenic-plant", "inserter", "long-handed-inserter", "roboport"}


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


def test_solar_with_roboports() -> None:
    p = build_plant("solar", 20, roboports=True)
    _check(p)
    ports = [e for e in p.variant.entities if e.name == "roboport"]
    assert len(ports) >= 4
    near = [min(max(abs(a.x - b.x), abs(a.y - b.y)) for b in ports if b is not a) for a in ports]
    assert max(near) <= 50


def test_ratios() -> None:
    steam = build_plant("steam", 36)
    assert (steam.counts["boiler"], steam.counts["steam-engine"]) == (20, 40)
    assert steam.supplies() == {"coal": 9.0, "water": 20 * BOILER_WATER}
    assert build_plant("steam", 36, fuel="solid-fuel").supplies()["solid-fuel"] == 3.0
    assert (len(SOLAR_TILE[False]["solar-panel"]), len(SOLAR_TILE[False]["accumulator"])) == (25, 21)
    assert [nuclear_mw(n) for n in (1, 2, 3, 4)] == [160, 480, 800, 1120]
    assert (fusion_mw(1, 1), fusion_mw(2, 1), fusion_mw(2, 2)) == (100, 400, 1200)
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
    with pytest.raises(PlantError):
        build_plant("steam", 10, fuel="wood")  # type: ignore[arg-type]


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
@pytest.mark.parametrize(("kind", "sizes"), [("steam", (20, 100)), ("solar", (5,)), ("nuclear", (40, 480)), ("fusion", (80, 350, 1000))])
def test_plant_gives_the_planned_power_in_factorio(kind: str, sizes: tuple[float, ...]) -> None:
    from bp_studio.power_test import measure_plants

    report = measure_plants([build_plant(kind, mw) for mw in sizes])  # type: ignore[arg-type]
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
    assert client.post("/api/power/build", json={"kind": "nuclear", "mw": 9999}).status_code == 400
    import threading

    told = Studio.design_power_plant(None, {"kind": "nuclear", "megawatts": 160, "max_entities": 100}, threading.Event())  # type: ignore[arg-type]
    assert told["blueprint"] == got["blueprint"]
    assert sum(c["entities_count"] for c in told["chunks"]) == told["entities_total"] == len(got["view"]["entities"])
