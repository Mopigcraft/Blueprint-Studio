"""Things the blocks of the mall cannot make, each as a station of its own (`mall_stations`)."""

from __future__ import annotations

import pytest

from bp_studio import mall_stations
from bp_studio.catalog import MACHINES, POLES, RECIPES, get_fluidbox_ports
from bp_studio.mall import MallProduct, MallRequest, build, fluid_of, problems, verify, _tiles
from bp_studio.oracle import oracle_available
from bp_studio.rivals import decode

# One thing for every fluid a station takes
# lubricant, water, electrolyte, fluoroketone, ammonia, molten iron, crude oil
ONE_OF_EACH_FLUID = ["turbo-transport-belt", "concrete", "teslagun", "railgun", "ice-platform", "big-mining-drill",
                     "flamethrower-ammo"]
ORDINARY = ["transport-belt", "inserter", "iron-chest"]


def _req(names: list[str], **kw) -> MallRequest:
    kw.setdefault("search_sec", 0.0)
    return MallRequest(products=[MallProduct(recipe=n) for n in names], **kw)


@pytest.mark.parametrize("pole", ["medium-electric-pole", "small-electric-pole"])
@pytest.mark.parametrize("name", list(mall_stations.STATIONS))
def test_a_station_stands_is_powered_asks_for_all_and_has_its_port_open(name: str, pole: str) -> None:
    req = _req([name], pole=pole)
    assert not problems(req)
    s = mall_stations.build_station(req.products[0], req)
    seen: set[tuple[int, int]] = set()
    for e in s["entities"]:
        for t in _tiles(e):
            assert t not in seen, (e.name, t)
            assert 0 <= t[0] < s["width"] and 0 <= t[1] < s["height"], (e.name, t)
            seen.add(t)
    reach = (POLES[pole].supply_area_size - 1) / 2
    poles = [(int(e.x), int(e.y)) for e in s["entities"] if e.name == pole]
    for e in s["entities"]:
        if e.name in MACHINES or "inserter" in e.name:
            assert any(abs(x - px) <= reach and abs(y - py) <= reach for x, y in _tiles(e) for px, py in poles), (e.name, e.x, e.y)
    asked = {f["name"] for e in s["entities"] if e.name == "requester-chest"
             for f in e.extra["request_filters"]["sections"][0]["filters"]}
    assert asked == {n for n, _a, kind in RECIPES[name].ingredients if kind == "item"}
    (machine,) = [e for e in s["entities"] if e.name in MACHINES]
    assert machine.extra["recipe"] == name
    (chest,) = [e for e in s["entities"] if e.name == req.chest]
    assert chest.extra["bar"] == req.products[0].slots
    if not fluid_of(name):
        assert s["port"] is None
        return
    # the pipe stands on an inlet of the machine, at the bottom of the station: nothing is in the way of the player's pipe
    x, y = s["port"]
    size = MACHINES[machine.name].width
    inlets = [(px, py) for px, py, _d in get_fluidbox_ports(machine.name, 2, 0, machine.direction or 0, "input")]
    assert (x, y) in inlets and y == size == s["height"] - 1
    assert any(e.name == "pipe" and (int(e.x), int(e.y)) == (x, y) for e in s["entities"])
    (panel,) = [e for e in s["entities"] if e.name == "display-panel"]
    assert panel.extra["icon"]["name"] == fluid_of(name)


def test_the_blocks_stay_as_they_are_and_the_stations_stand_after_them() -> None:
    plain = build(_req(ORDINARY))
    both = build(_req(ORDINARY + ONE_OF_EACH_FLUID))
    assert both["width"] > plain["width"]
    left = [e for e in both["entities"] if e["x"] < plain["width"]]
    assert left == plain["entities"]
    assert both["segments"][: len(plain["segments"])] == plain["segments"]
    pages = decode(both["book"])["blueprint_book"]["blueprints"]
    here = [n for n in ONE_OF_EACH_FLUID if not mall_stations.planet_of(n)]
    assert len(pages) == 1 + len(plain["segments"]) + len(here) + 1  # both things of Vulcanus share a page
    assert [s["station"] for s in both["segments"][len(plain["segments"]):]] == here + ["turbo-transport-belt", "big-mining-drill"]
    assert {(f["name"], f["for"]) for f in both["fluids"]} == {(fluid_of(n), n) for n in ONE_OF_EACH_FLUID}


def _networks(poles: list[tuple[float, float]]) -> int:
    from bp_studio.mall_blocks import _groups_of
    return len(_groups_of(poles, POLES["medium-electric-pole"].wire_reach))


def test_every_planet_has_a_page_of_its_own_and_the_whole_leaves_it_out() -> None:
    names = ["fusion-reactor", *ORDINARY, "turbo-splitter", "concrete", "lightning-collector", "fusion-generator"]
    out = build(_req(names))
    whole, *pages = [p["blueprint"] for p in decode(out["book"])["blueprint_book"]["blueprints"]]
    assert [(s["station"], s.get("planet")) for s in out["segments"] if s.get("station")] == [
        ("concrete", None), ("fusion-reactor", "aquilo"), ("fusion-generator", "aquilo"), ("turbo-splitter", "vulcanus"), ("lightning-collector", "fulgora")]
    made = [{e["recipe"] for e in p["entities"] if e.get("recipe")} for p in pages]
    assert made[-3:] == [{"fusion-reactor", "fusion-generator"}, {"turbo-splitter"}, {"lightning-collector"}]
    assert not set().union(*made[-3:]) & {e.get("recipe") for e in whole["entities"]}
    assert max(e["position"]["x"] for e in whole["entities"]) < out["here_width"] < out["width"]
    assert len(whole["entities"]) + sum(len(p["entities"]) for p in pages[-3:]) == len(out["entities"])
    for bp in (whole, *pages[-3:]):  # each stands alone, on its own ground
        assert _networks([(e["position"]["x"], e["position"]["y"]) for e in bp["entities"] if "pole" in e["name"]]) == 1
    from bp_studio.mcp_tools import _blocks
    assert [(b["build_on"], b["products"]) for b in _blocks(out) if "build_on" in b] == [
        ("aquilo", ["fusion-reactor", "fusion-generator"]), ("vulcanus", ["turbo-splitter"]), ("fulgora", ["lightning-collector"])]


def test_things_of_other_planets_only_are_copied_as_drawn() -> None:
    out = build(_req(["turbo-splitter", "fusion-reactor"]))
    whole, *pages = decode(out["book"])["blueprint_book"]["blueprints"]
    assert len(pages) == 2 and len(whole["blueprint"]["entities"]) == len(out["entities"])


def test_a_mall_of_station_things_only_has_no_blocks_and_one_power_network() -> None:
    out = build(_req(ONE_OF_EACH_FLUID))
    assert out["ok"] and out["bus"] == [] and out["entries"] == {}
    assert out["fill_minutes"] > 0
    assert [r["why"] for r in out["by_robots"]] == ["station"] * len(out["by_robots"])
    assert set(out["chest_items"]) == {n for name in ONE_OF_EACH_FLUID for n, _a, k in RECIPES[name].ingredients if k == "item"}
    for vulcanus in (False, True):  # what stands on Vulcanus has its own
        poles = [(e["x"], e["y"]) for e in out["entities"] if e["name"] == "medium-electric-pole" and (e["x"] > out["here_width"]) == vulcanus]
        assert poles and _networks(poles) == 1


def test_every_thing_asked_for_has_a_station() -> None:
    assert len(mall_stations.STATIONS) == 17
    assert {fluid_of(n) for n in mall_stations.STATIONS} == {fluid_of(n) for n in ONE_OF_EACH_FLUID} | {""}


def test_stations_need_the_blocks_and_an_assembler_that_takes_fluids() -> None:
    assert problems(_req(["concrete"], layout="strip")) == {"concrete": "fluid"}
    assert problems(_req(["concrete", "turbo-splitter"], machine="assembling-machine-1")) == {"concrete": "machine"}


@pytest.mark.skipif(not oracle_available(), reason="Factorio is not installed")
def test_a_station_of_every_fluid_fills_its_chest_in_the_game() -> None:
    """The fluid comes from an infinity pipe under each port, so a port that does not join its machine leaves it empty."""
    req = _req(ONE_OF_EACH_FLUID)
    res = verify(build(req), req.fill_minutes)
    assert res["ok"] and res["failed"] == 0, res
    for m in res["machines"]:
        planned = mall_stations.minutes(next(p for p in req.products if p.recipe == m["recipe"]), req)
        assert m["full_min"] is not None and m["full_min"] <= planned * 1.5 + 0.5, (m, planned)


@pytest.mark.skipif(not oracle_available(), reason="Factorio is not installed")
def test_stations_that_share_a_pipe_fill_their_chests_from_one_inlet_in_the_game() -> None:
    """One infinity pipe for each fluid, at the single inlet: a station the joined pipes miss would stay empty."""
    req = _req(["concrete", "refined-concrete", "teslagun", "tesla-turret", "railgun", "railgun-turret", "ice-platform",
                "turbo-transport-belt", "turbo-splitter", "transport-belt", "inserter"])
    built = build(req)
    assert sum(f["edge"] == "joined" for f in built["fluids"]) == 4
    res = verify(built, req.fill_minutes)
    assert res["ok"] and res["failed"] == 0, res
    for m in res["machines"]:
        if not m["head"] and not m["helper"]:
            assert m["full_min"] is not None, m
