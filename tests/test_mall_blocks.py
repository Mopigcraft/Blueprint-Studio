"""The mall in blocks (4.14.5): 23 tiles high, every block working on its own, the bus as people lay it out."""

from __future__ import annotations

import math
import random

import pytest

from bp_studio.catalog import MACHINES, POLES
from bp_studio.mall import PRESETS, MallProduct, MallRequest, build, run_minutes, uses, verify
from bp_studio.mall_blocks import BELT_Y, NoLayout, lay_out
from bp_studio.mall_stations import STATIONS
from bp_studio.oracle import oracle_available
from mall_trace import starving

EVERYTHING = [n for k in ("belts", "inserters", "power", "fluids", "production", "chests", "trains", "circuits", "military", "robots", "modules")
              for n in PRESETS[k]]


def _req(names: list[str], **kw) -> MallRequest:
    kw.setdefault("search_sec", 0.5)  # a short search: the tests check the layout, not how narrow 15 s can make it
    return MallRequest(products=[MallProduct(recipe=n) for n in dict.fromkeys(names)], **kw)


def test_the_search_makes_the_mall_narrower() -> None:
    from bp_studio.mall_blocks import lay_out
    names = PRESETS["early"]
    first = lay_out(_req(names, search_sec=0))
    found = lay_out(_req(names, search_sec=3))
    assert found["width"] < first["width"], (found["width"], first["width"])
    assert len(found["machines"]) == len(first["machines"])


def _tiles(e) -> list[tuple[int, int]]:
    if e.name in MACHINES:
        x0, y0 = int(e.x - 1.5), int(e.y - 1.5)
        return [(x0 + i, y0 + j) for i in range(3) for j in range(3)]
    if "splitter" in e.name:
        return [(int(math.floor(e.x)), int(math.floor(e.y - 0.5))), (int(math.floor(e.x)), int(math.floor(e.y + 0.5)))]
    return [(int(math.floor(e.x)), int(math.floor(e.y)))]


@pytest.mark.parametrize("names", [PRESETS["early"], EVERYTHING])
def test_blocks_are_low_and_nothing_overlaps(names: list[str]) -> None:
    lay = lay_out(_req(names))
    seen: dict[tuple[int, int], str] = {}
    for e in lay["entities"]:
        for t in _tiles(e):
            assert t not in seen, (e.name, t, seen[t])
            seen[t] = e.name
    assert lay["height"] <= 23 + len(lay["fluids"])  # 4.14.10: the lubricant comes in from a pipe-to-ground under the bus
    assert all(0 <= x < lay["width"] and 0 <= y < lay["height"] for x, y in seen)


def test_every_block_stays_inside_its_own_columns() -> None:
    lay = lay_out(_req(EVERYTHING))
    for e in lay["entities"]:
        piece = lay["pieces"][e.col]
        assert all(piece["from"] <= x < piece["from"] + piece["width"] for x, _y in _tiles(e)), (e.name, e.x, e.col)


def test_the_bus_is_laid_out_as_people_do() -> None:
    """Iron on the inner belt of the top bus and of the bottom bus; gears on both inner belts."""
    lay = lay_out(_req(EVERYTHING))
    rows = {b["row"]: b["lanes"] for b in lay["bus"]}
    top = min(rows)
    assert "iron-plate" in rows[BELT_Y["T2"] - top] and "iron-plate" in rows[BELT_Y["B0"] - top]
    assert "iron-gear-wheel" in rows[BELT_Y["I8"] - top] and "iron-gear-wheel" in rows[BELT_Y["I14"] - top]


def test_one_power_network_and_every_machine_powered() -> None:
    lay = lay_out(_req(EVERYTHING))
    pole = "medium-electric-pole"
    poles = [(e.x, e.y) for e in lay["entities"] if e.name == pole]
    reach, supply = POLES[pole].wire_reach, (POLES[pole].supply_area_size - 1) / 2
    group, left = [poles[0]], set(poles[1:])
    k = 0
    while k < len(group):
        near = {q for q in left if math.dist(q, group[k]) <= reach}
        left -= near
        group += near
        k += 1
    assert not left
    for e in lay["entities"]:
        if e.name in MACHINES or "inserter" in e.name:
            assert any(any(abs(tx + 0.5 - px) <= supply + 0.5 and abs(ty + 0.5 - py) <= supply + 0.5 for tx, ty in _tiles(e)) for px, py in poles), e.name


def test_the_book_has_a_page_for_every_block_and_the_strip_stays_as_a_choice() -> None:
    blocks = build(_req(PRESETS["early"]))
    assert blocks["layout"] == "blocks" and len(blocks["segments"]) == blocks["columns"] >= 2
    strip = build(_req(PRESETS["early"], layout="strip"))
    assert strip["layout"] == "strip"


def test_parts_without_a_lane_come_from_a_chest_next_to_their_user() -> None:
    """Four inner lanes hold gears (twice), pipes and cable; belts, sticks and the like then come from a helper or a chest."""
    lay = lay_out(_req(EVERYTHING))
    assert not lay["notes"]
    assert any(m["helper"] for m in lay["machines"])


def test_a_slow_machine_with_a_helper_sets_the_time() -> None:
    """The flamethrower turret: 50 of them take 250 engines from one helper, about 55 minutes of work alone; the estimate
    said 38 minutes for the whole mall and the game needed 74 (2026-12-19)."""
    big = build(_req(EVERYTHING))
    turret = next(m for m in big["machines"] if m["recipe"] == "flamethrower-turret")
    assert any(m["helper"] and m["recipe"] == "engine-unit" for m in big["machines"]), "the engines come from a helper"
    # measured 2026-12-27: the last chest full after 92.0 minutes (73.7 while robots brought the tiers for free)
    assert turret and abs(big["fill_minutes"] / 92.0 - 1) <= 0.2


@pytest.mark.skipif(not oracle_available(), reason="Factorio is not installed")
def test_a_block_mall_works_in_the_game_and_the_estimate_holds() -> None:
    """The game says when every chest was full; the page's estimate must be near it (measured 19.0 min for 18.4 estimated
    on the early list; before 4.14.5 the estimate was 13 min)."""
    req = _req(PRESETS["early"] + PRESETS["belts"])
    built = build(req)
    res = verify(built, req.fill_minutes)
    assert res["ok"], [m for m in res["machines"] if not m["ok"]]
    assert res["timed"] and res["all_full_min"] is not None, [m for m in res["machines"] if m["full_min"] is None and not m["head"]]
    assert 0.6 * built["fill_minutes"] <= res["all_full_min"] <= 1.35 * built["fill_minutes"], (res["all_full_min"], built["fill_minutes"])


@pytest.mark.skipif(not oracle_available(), reason="Factorio is not installed")
def test_the_game_finds_logistic_chests_and_does_not_end_at_once() -> None:
    """4.14.5: with passive provider chests the game found no chest to watch, took that for "all full" and ended in the
    first second: 0 of 77 products made."""
    req = _req(PRESETS["early"], chest="passive-provider-chest", machine="assembling-machine-3")
    res = verify(build(req), req.fill_minutes)
    assert res["ok"] and res["all_full_min"] is not None, (res.get("game_min"), res.get("full_count"))
    assert res["game_min"] >= res["all_full_min"] > 1


def test_a_mall_built_in_the_background_shows_narrower_layouts_and_stops() -> None:
    """4.14.7: the page shows the search like the production line: the first layout at once, narrower ones meanwhile,
    and "Stop searching" keeps the narrowest found so far."""
    import time

    from fastapi.testclient import TestClient

    from bp_studio.server import app

    client = TestClient(app)
    body = {"products": [{"recipe": n, "slots": 1} for n in PRESETS["early"]], "search_sec": 20}
    job = client.post("/api/mall/start", json=body).json()["id"]
    seen, have, s = [], -1, {}
    t0 = time.monotonic()
    while time.monotonic() - t0 < 30:
        s = client.get(f"/api/mall/job/{job}?have={have}").json()
        if s["result"]:
            have = s["pictures"]
            seen.append(s["result"]["width"])
        if len(seen) >= 2 or s["state"] != "running":
            break
        time.sleep(0.3)
    assert seen and seen == sorted(seen, reverse=True), seen
    assert client.post(f"/api/mall/job/{job}/stop").json()["ok"]
    while s["state"] == "running" and time.monotonic() - t0 < 30:
        time.sleep(0.2)
        s = client.get(f"/api/mall/job/{job}?have={have}").json()
    assert s["state"] == "done" and time.monotonic() - t0 < 15, (s["state"], time.monotonic() - t0)
    final = s["result"] or {"width": seen[-1]}
    assert final["width"] <= seen[0]
    assert client.get("/api/mall/job/nope").status_code == 404


def _captured(req: MallRequest) -> tuple[dict, dict]:
    """The layout and the lanes and machines it was built from."""
    import bp_studio.mall_blocks as mb

    cap: dict = {}
    orig = mb._finish

    def spy(req, plan, n_heads, lanes, units, notes, src, slower):
        cap.update(lanes=lanes, units=units, src=src)
        return orig(req, plan, n_heads, lanes, units, notes, src, slower)

    mb._finish = spy
    try:
        return lay_out(req), cap
    finally:
        mb._finish = orig


def test_the_next_tier_takes_from_the_chest_of_the_one_before() -> None:
    """4.14.7: yellow belt -> fast belt, inserter -> fast inserter: the family stands together and no helper makes again
    what the list makes anyway."""
    _lay, cap = _captured(_req(PRESETS["early"] + PRESETS["belts"] + PRESETS["inserters"], search_sec=0))
    units = cap["units"]
    by = {u.key: u for u in units}
    for upper, lower in (("fast-transport-belt", "transport-belt"), ("fast-inserter", "inserter")):
        u = next(v for v in units if v.recipe == upper and v.kind == "product")
        assert u.west is not None and by[u.west].recipe == lower and by[u.west].kind == "product", upper


def test_parts_many_helpers_made_ride_an_outer_lane() -> None:
    """4.14.7: iron sticks and steel chests were made by 5 and 4 helpers; one head puts each on an outer lane instead,
    as the human mall carries engines and pipes on its outer belt (83 products: 99 machines instead of 108)."""
    lay, cap = _captured(_req(EVERYTHING, search_sec=0))
    helpers = [u.recipe for u in cap["units"] if u.kind == "helper"]
    assert "iron-stick" not in helpers and "steel-chest" not in helpers, helpers
    made_outer = [cap["lanes"].belts[b][k] for b in ("T2", "B0") for k in (0, 1) if cap["lanes"].made[b][k]]
    assert sorted(made_outer) == ["iron-stick", "steel-chest"], made_outer
    assert len(lay["machines"]) <= 110  # 86 products since the express belts (4.14.8): 102, and 7 gear machines in the lubricant block


def test_the_names_of_the_game_find_a_pipe_in_polish() -> None:
    from bp_studio.locale_names import names

    pl = names("pl")
    if not pl:
        pytest.skip("Factorio is not installed")
    assert pl["pipe"] == "Rura" and pl["iron-gear-wheel"].lower().startswith("żelazne")
    assert names("../../x") == {}  # only a language code reads a folder


EXPRESS = ["express-transport-belt", "express-underground-belt", "express-splitter"]
MACHINE = MallRequest.model_fields["machine"].default


def test_express_belts_take_lubricant_from_a_pipe_at_the_south_edge() -> None:
    """4.14.8: machines that take lubricant stand in row B of the last block, turned south, on one pipe along the row
    under them. 4.14.10: the pipe goes down the shortest way to a pipe-to-ground just under the south edge."""
    from bp_studio.catalog import get_fluidbox_ports
    from bp_studio.mall import SOUTH

    lay = lay_out(_req(PRESETS["belts"], search_sec=0))
    last = len(lay["pieces"]) - 1
    wet = [m for m in lay["machines"] if m["recipe"] in EXPRESS]
    assert len(wet) == 3 and all(m["row"] == 1 and m["col"] == last for m in wet)
    ents = lay["entities"]
    tiles = [(int(e.x), int(e.y)) for e in ents if e.name not in (MACHINE,)]
    assert len(tiles) == len(set(tiles)), "two things on one tile"
    pipes = {(int(e.x), int(e.y)) for e in ents if e.name in ("pipe", "pipe-to-ground")}
    for m in wet:
        machine = next(e for e in ents if e.extra.get("recipe") == m["recipe"])
        assert machine.direction == SOUTH
        (px, py, _d), = get_fluidbox_ports(MACHINE, m["x"], m["y"], SOUTH, "input")
        assert (px, py) in pipes and next(e for e in ents if (int(e.x), int(e.y)) == (px, py)).name == "pipe"
    fl, = lay["fluids"]
    assert fl["edge"] == "south" and fl["y"] == lay["height"] - 1 and (fl["x"], fl["y"]) in pipes
    assert sum(y == fl["y"] for _x, y in tiles) == 1, "only the way in stands under the bus"
    down = sorted(y for x, y in pipes if x == fl["x"] and y > min(m["y"] for m in wet) + 3)
    assert down[-1] - down[0] <= 10 or len(down) >= 4, "a pipe-to-ground reaches 10 tiles"


def test_lubricant_needs_the_blocks_and_an_assembler_that_takes_fluids() -> None:
    from bp_studio.mall import problems

    assert problems(_req(EXPRESS)) == {}
    assert set(problems(_req(EXPRESS, layout="strip")).values()) == {"fluid"}
    assert set(problems(_req(EXPRESS, machine="assembling-machine-1")).values()) == {"machine"}
    assert set(problems(_req(["turbo-transport-belt"])).values()) <= {"fluid", "machine", "unknown"}  # molten iron: not yet


@pytest.mark.skipif(not oracle_available(), reason="Factorio is not installed")
def test_express_belts_are_made_in_the_game() -> None:
    """The lubricant reaches the machines through the pipe from the edge: every express belt chest gets full."""
    from bp_studio.mall import build, verify

    b = build(_req(PRESETS["belts"], search_sec=0))
    v = verify(b, 10.0)
    assert v["ok"]
    made = {m["recipe"]: m for m in v["machines"] if not m["head"] and not m["helper"]}
    for r in EXPRESS:
        assert made[r]["full_min"] is not None, (r, made[r])


def test_the_mall_says_whether_it_meets_its_time_target_and_why_not() -> None:
    """4.14.8: the target time sits next to the slots (60 min by default); a mall that cannot meet it says what holds it."""
    ok = build(_req(PRESETS["early"], search_sec=0))
    assert ok["target_minutes"] == 60 and ok["target_reached"] and ok["fill_minutes"] <= 60
    tight = build(_req(PRESETS["early"], search_sec=0, target_minutes=5))
    assert not tight["target_reached"] and tight["limit"]["kind"] in ("plates", "machine", "parts")


def test_free_slots_of_the_lubricant_block_make_gears_on_the_spot() -> None:
    """The express belts eat thousands of gears and the last block gets them last: its free slots get gear machines that
    put gears on the gear lane right there, without making the block wider (86 products: 89.8 -> 82.2 min in the game)."""
    lay, cap = _captured(_req(PRESETS["belts"], search_sec=0))
    last = len(lay["pieces"]) - 1
    local = [m for m in lay["machines"] if m["col"] == last and m["head"]]
    assert local and all(m["recipe"] == "iron-gear-wheel" for m in local)


def test_more_plates_on_belts_than_lanes_grow_the_bus() -> None:
    """4.14.9: with every common ingredient chosen to come on a belt, six bus belts held about 8 items; the rest went to
    requester chests without a word, and the test in Factorio passed because the game fills those chests. Now the bus
    grows by outer belts (T3, B3...), and the lubricant block stands each machine alone when the inner belts lack parts."""
    names = list(dict.fromkeys(n for k in "belts,inserters,power,fluids,production,chests,trains,circuits,military,robots,modules".split(",") for n in PRESETS[k]))
    base = _req(names, search_sec=0)
    items = [i for i, _n in uses(base).most_common()]
    for n in (14, 20):
        req = base.model_copy(update={"sources": {i: "belt" for i in items[:n]}})
        lay = lay_out(req)
        on_bus = {i for b in lay["bus"] for i in b["lanes"] if i}
        assert not lay["notes"] and set(items[:n]) <= on_bus, (n, lay["notes"])
        assert lay["height"] > 23  # one more belt north and south


def test_a_short_time_target_brings_the_plates_faster_on_a_taller_bus() -> None:
    """4.14.10: when the plates set the time and the target is short, the plates are planned faster: more lanes for each,
    the bus grows by outer belts, and the estimate gets shorter (in the game 83 products: 60.9 -> 48.2 minutes)."""
    from bp_studio.mall import build

    names = [n for n in EVERYTHING if not n.startswith("express")]
    req = _req(names, belt="fast-transport-belt", inserter="fast-inserter", machine="assembling-machine-3", search_sec=0,
               sources={"coal": "belt", "battery": "belt", "refined-concrete": "belt"})  # more plates on the bus, as a player chose
    slow = build(req.model_copy(update={"target_minutes": 60.0}))
    fast = build(req.model_copy(update={"target_minutes": 10.0}))
    assert slow["pace"] is None
    assert fast["pace"] and fast["pace"]["planned"] < fast["pace"]["asked"]
    assert fast["height"] > slow["height"] and fast["fill_minutes"] < slow["fill_minutes"] - 5
    assert not fast["moved_to_chest"]


ORDINARY = ["transport-belt", "underground-belt", "splitter", "inserter", "long-handed-inserter", "fast-inserter",
            "assembling-machine-1", "assembling-machine-2", "small-electric-pole", "medium-electric-pole", "pipe", "pipe-to-ground"]


def _lists_to_follow() -> list[list[str]]:
    rng = random.Random(2026)
    every = sorted({n for names in PRESETS.values() for n in names})
    return [["small-lamp", "power-switch"], ORDINARY, *PRESETS.values(), *(rng.sample(every, rng.randint(6, 15)) for _ in range(40))]


def test_no_machine_of_a_mall_waits_for_an_empty_lane() -> None:
    """A part made in the mall got two lanes but one machine: the second lane stayed empty and whoever took from it stood
    still (the lamp never got cable: 4 of the 13 ready lists)."""
    bad = {}
    for names in _lists_to_follow():
        built = build(_req(names, search_sec=0))
        if idle := [i for i in starving(built) if i[0] not in STATIONS]:  # robots feed the stations, no belt
            bad[tuple(names)] = idle
    assert not bad, (len(bad), list(bad.items())[:3])


def test_a_station_with_a_fluid_beside_a_block_gets_one_pole_on_a_tile() -> None:
    build(_req(["foundation", "pipe-to-ground", "power-switch", "selector-combinator", "burner-inserter", "electric-mining-drill", "railgun"], search_sec=0))


def test_parts_that_are_short_are_shared_evenly() -> None:
    """The first machine on the belt took them all in the count, and "Defence" said 30 minutes for 23 in the game."""
    from bp_studio.mall import _even_share

    assert _even_share(1.2, [0.9, 0.6, 0.1]) == pytest.approx(0.55)
    assert _even_share(5.0, [0.9, 0.6]) == float("inf")
    built = build(_req(PRESETS["military"], machine="assembling-machine-2", search_sec=0))
    assert 20.6 <= built["fill_minutes"] <= 26.4, built["fill_minutes"]  # 22.9 in the game


def test_the_lubricant_pipe_of_one_express_product_does_not_stand_on_itself() -> None:
    """With nothing under the lubricant pipe (express belts alone), both ends of its way south went on one tile."""
    for name in ("express-transport-belt", "express-splitter"):
        lay = lay_out(_req([name], search_sec=0))
        tiles = [t for e in lay["entities"] for t in _tiles(e)]
        assert len(tiles) == len(set(tiles)), name


def test_a_list_nothing_can_be_made_of_says_why() -> None:
    """The page showed "min() iterable argument is empty"."""
    with pytest.raises(ValueError, match="Express Transport Belt.*needs another machine"):
        build(_req(["express-transport-belt"], machine="assembling-machine-1"))
    with pytest.raises(ValueError, match="nie ma żadnego produktu"):
        build(_req([], lang="pl"))


@pytest.mark.skipif(not oracle_available(), reason="Factorio is not installed")
def test_an_ordinary_list_fills_every_chest_in_the_game() -> None:
    """12 everyday products: the two assembler chests stayed empty, no gears on the lane they took from."""
    req = _req(ORDINARY)
    res = verify(build(req), req.fill_minutes)
    assert res["ok"] and res["all_full_min"] is not None, [m for m in res["machines"] if m["full_min"] is None and not m["head"]]


def test_a_game_that_does_not_end_is_answered_in_words(monkeypatch) -> None:
    """After 900 s the page showed a bare "500 Internal Server Error"."""
    import subprocess

    from bp_studio import rival_measure

    def never(*_a, **_kw):
        raise subprocess.TimeoutExpired("factorio", 900)

    monkeypatch.setattr(rival_measure, "measure", never)
    out = build(_req(PRESETS["circuits"], search_sec=0))
    assert verify(out) == {"ok": False, "error": "timeout", "machines": []}


def test_the_result_says_what_robots_bring_and_why() -> None:
    """Steel used by two products, and a part marked "made here" that its maker's chest cannot hand over, came by robots
    without a word (verify-mall P1)."""
    names = ["steel-furnace", "assembling-machine-1", "assembling-machine-2"]
    out = build(_req(names, search_sec=0, sources={"assembling-machine-1": "made"}))
    got = {r["item"]: r for r in out["by_robots"]}
    assert set(got) == set(out["chest_items"])
    assert got["steel-plate"]["why"] == "few" and got["steel-plate"]["used"] == 2
    assert got["steel-plate"]["for"] and set(got["steel-plate"]["for"]) <= set(names)


def test_the_result_says_how_much_to_bring_each_second() -> None:
    out = build(_req(PRESETS["early"], search_sec=0))
    bring = {(b["item"], b["by"]): b["per_sec"] for b in out["bring"]}
    lanes = sum(1 for belt in out["bus"] for item, made in zip(belt["lanes"], belt["made"]) if item == "iron-plate" and not made)
    assert 0 < bring[("iron-plate", "belt")] <= lanes * 7.5  # never more than the lanes of yellow belts carry
    assert not any(item == "iron-gear-wheel" for item, _by in bring)  # made in the mall: nothing to bring
    wet = build(_req(["express-transport-belt"], search_sec=0))
    assert {b["item"]: b["per_sec"] for b in wet["bring"] if b["by"] == "pipe"} == {"lubricant": 30.0}  # 20 in 0.5 s at speed 0.75


def test_the_time_shown_is_near_what_the_game_measures() -> None:
    """The page said 17.6 minutes where the game took 7.5, and 17.5 where it took 38 (verify-mall P4). The measured
    times are of 2026-12-24, the last chest full."""
    for names, game in ((PRESETS["early"], 19.3), (PRESETS["circuits"], 4.4), (PRESETS["power"], 38.1)):
        out = build(_req(list(names), search_sec=0))
        assert abs(out["fill_minutes"] / game - 1) <= 0.3, (out["fill_minutes"], game)


def test_a_part_that_cannot_have_a_machine_for_every_lane_gives_up_a_lane_not_the_blocks() -> None:
    """A machine forced for every lane did not fit, and the list fell to the long strip without a word
    (verify-naprawa-2): 8 products, own sources, 120 minutes to fill a chest."""
    names = ["cryogenic-plant", "space-platform-starter-pack", "speed-module-2", "personal-laser-defense-equipment",
             "rail-ramp", "heat-exchanger", "small-lamp", "landing-pad-unloading-bay"]
    src = {"copper-cable": "made", "electric-engine-unit": "made", "iron-plate": "belt", "lithium-plate": "belt",
           "low-density-structure": "belt", "rail": "belt", "refined-concrete": "made", "speed-module": "made",
           "superconductor": "belt"}
    out = build(_req(names, sources=src, fill_minutes=120.0, search_sec=0))
    assert out["layout"] == "blocks" and not out.get("fell_back")
    assert starving(out) == []


def test_the_long_strip_taken_for_blocks_says_so_and_leaves_out_what_needs_lubricant(monkeypatch) -> None:
    """The fallback built express belts without lubricant and nobody was told."""
    from bp_studio import mall_blocks

    def never(*_a, **_kw):
        raise NoLayout("no column works")

    monkeypatch.setattr(mall_blocks, "lay_out", never)
    out = build(_req(["transport-belt", "express-transport-belt", "inserter"], search_sec=0, target_minutes=0))
    assert out["layout"] == "strip" and out["fell_back"] is True
    assert out["problems"] == {"express-transport-belt": "fluid"}
    assert not build(_req(["transport-belt"], layout="strip")).get("fell_back")


def _game(monkeypatch, built, of):
    """The test in the game without the game: `of(machine) -> (crafts made, what it waits for)`; returns the game ticks asked."""
    from bp_studio import rival_measure

    asked = {}

    def measure(items, warmup, measure_ticks, **kwargs):
        asked["ticks"] = warmup + measure_ticks
        seen = []
        for piece in built["segments"]:
            for m in piece["machines"]:
                made, short = of(m)
                seen.append({"x": m["x"] + 1, "y": m["y"] + 1, "made": made, "short": {s: 1 for s in short}})
        return {"ok": True, "results": [{"machines": seen}]}

    monkeypatch.setattr(rival_measure, "measure", measure)
    return asked


def test_the_verdict_follows_the_chests_and_the_game_time_said_is_the_one_used(monkeypatch):
    req = MallRequest(products=[MallProduct(recipe="space-platform-starter-pack"), MallProduct(recipe="transport-belt"), MallProduct(recipe="inserter")],
                      fill_minutes=40, search_sec=0)
    built = build(req)
    product = lambda m: not m["head"] and not m["helper"]  # noqa: E731
    # spare part machines that made nothing and a chest of one slot with its one pack: all is well
    asked = _game(monkeypatch, built, lambda m: (0, ["iron-plate"]) if not product(m) else
                  (1 if m["recipe"] == "space-platform-starter-pack" else 1000, []))
    res = verify(built, req.fill_minutes)
    assert res["ok"], [m for m in res["machines"] if not m["ok"]]
    assert asked["ticks"] == int(built["test_minutes"] * 3600)
    # a product that starves while its chest is not full still counts
    _game(monkeypatch, built, lambda m: (5, ["iron-plate"]) if m["recipe"] == "inserter" and product(m) else (1000, []))
    res = verify(built, req.fill_minutes)
    assert not res["ok"] and [m["recipe"] for m in res["machines"] if product(m) and not m["ok"]] == ["inserter"]


def test_three_colours_of_belts_share_the_machines_that_make_gears() -> None:
    """All three take gears from inner belt 1. Half of the gear machines filled inner belt 2, which nobody took from, one more
    stood east of everybody: 8.7 minutes said, 31.3 in the game."""
    from bp_studio import mall_blocks

    req = MallRequest(products=[MallProduct(recipe=n) for n in ("transport-belt", "fast-transport-belt", "express-transport-belt")], search_sec=0)
    lay = mall_blocks.lay_out(req)
    takes = [(i, b, x) for m in lay["machines"] for i, b, x in m["takes"]]
    heads = [m for m in lay["machines"] if m["head"]]
    assert len(heads) >= 3
    for m in heads:
        assert any(i == m["item"] and b == m["puts"][0] and x > m["puts"][1] for i, b, x in takes)
    # a machine for gears on the other belt helps nobody: the estimate must see it
    said = run_minutes(req, lay)
    moved = [{**m, "puts": ["I14", m["puts"][1]]} if m is not heads[0] and m["puts"] else m for m in lay["machines"]]
    alone = {**lay, "machines": moved, "bus": [*lay["bus"], {"lanes": ["iron-gear-wheel", ""], "made": [True, False], "row": 14 - lay["cut"], "from": 0}]}
    assert run_minutes(req, alone) > 1.8 * said


MODULES_TIERS = [f"{a}-module{s}" for a in ("speed", "efficiency", "productivity") for s in ("", "-2", "-3")]
ASSEMBLERS = ["assembling-machine-1", "assembling-machine-2", "assembling-machine-3"]
TIER_LISTS = {
    "assemblers": ASSEMBLERS, "speed": MODULES_TIERS[:3], "modules": MODULES_TIERS, "assemblers-and-speed": ASSEMBLERS + MODULES_TIERS[:3],
    "belts": PRESETS["belts"], "inserters": PRESETS["inserters"], "production": PRESETS["production"],
    "all": EVERYTHING,
}


@pytest.mark.parametrize("name", TIER_LISTS)
def test_every_tier_takes_from_the_chest_of_the_one_before(name: str) -> None:
    """The mall's point: assembler 1 -> 2 -> 3 (modules, belts, inserters) stand side by side and each takes the one
    before from its chest, also when it needs other things from requester chests (assembler 3: speed modules). Robots
    carried those tiers before ("made here, but the chest of its machine cannot hand it over"). Yellow belt is a part
    many products need: it rides the bus, the fast belt takes it from there."""
    from bp_studio.mall import _family
    from bp_studio.catalog import RECIPES

    lay, cap = _captured(_req(TIER_LISTS[name], search_sec=0))
    units = cap["units"]
    by = {u.key: u for u in units}
    listed = {u.recipe for u in units if u.kind == "product"}
    seen = 0
    for u in (u for u in units if u.kind == "product"):
        for item, _a, kind in RECIPES[u.recipe].ingredients:
            if kind == "item" and item in listed and _family(item) == _family(u.recipe):
                seen += 1
                assert item in u.lanes or (u.west is not None and by[u.west].recipe == item), (u.recipe, item, sorted(u.asks))
    assert seen >= 2
    assert not lay["notes"]
    tiles = [t for e in lay["entities"] for t in _tiles(e)]
    assert len(tiles) == len(set(tiles))


@pytest.mark.parametrize("name", TIER_LISTS)
def test_tier_machines_are_powered_and_nothing_runs_dry(name: str) -> None:
    built = build(_req(TIER_LISTS[name], search_sec=0))
    assert built["layout"] == "blocks" and not built.get("fell_back")
    assert starving(built) == []
    supply = (POLES["medium-electric-pole"].supply_area_size - 1) / 2
    poles = [(e["x"], e["y"]) for e in built["entities"] if e["name"] == "medium-electric-pole"]
    for e in built["entities"]:
        if e["name"] in MACHINES or "inserter" in e["name"]:
            half = 1.5 if e["name"] in MACHINES else 0.5
            assert any(abs(e["x"] - px) < supply + half and abs(e["y"] - py) < supply + half for px, py in poles), (e["name"], e["x"], e["y"])


def test_robots_bring_no_tier_that_stands_in_the_list() -> None:
    """What robots still bring is said with its reason: the speed module for the assembler 3 maker (its one neighbour chest
    holds the assembler 2), never a tier of the same family."""
    out = build(_req(ASSEMBLERS + MODULES_TIERS[:3], search_sec=0))
    got = {r["item"]: r for r in out["by_robots"]}
    assert "assembling-machine-1" not in got and "assembling-machine-2" not in got and "speed-module-2" not in got
    assert got["speed-module"]["why"] == "maker" and got["speed-module"]["for"] == ["assembling-machine-3"]


@pytest.mark.skipif(not oracle_available(), reason="Factorio is not installed")
def test_tiers_hand_over_through_chests_in_the_game() -> None:
    """Assembler 3 takes assembler 2 from the chest beside it and speed modules from a requester chest above it."""
    req = _req(ASSEMBLERS)
    res = verify(build(req), req.fill_minutes)
    assert res["ok"] and res["all_full_min"] is not None, [m for m in res["machines"] if not m["ok"]]


@pytest.mark.skipif(not oracle_available(), reason="Factorio is not installed")
def test_every_tier_of_belts_and_inserters_is_made_in_the_game() -> None:
    req = _req(PRESETS["belts"] + PRESETS["inserters"])
    res = verify(build(req), req.fill_minutes)
    assert res["ok"] and res["all_full_min"] is not None, [m for m in res["machines"] if not m["ok"]]


def test_half_of_a_chest_stays_when_the_next_tier_takes_from_it() -> None:
    """The inserter that carries assembler 2 to the assembler 3 maker counts the chest over a red wire and takes only what
    is over half of it, in the whole mall and in the pages of the book. Without it the lower tier was full last."""
    from bp_studio.rivals import decode

    out = build(_req(ASSEMBLERS, search_sec=0))
    whole = decode(out["whole"])["blueprint"]
    by = {e["entity_number"]: e for e in whole["entities"]}
    gates = [e for e in whole["entities"] if "control_behavior" in e]
    assert {e["control_behavior"]["circuit_condition"]["first_signal"]["name"] for e in gates} == {"assembling-machine-1", "assembling-machine-2"}
    holds = {m["recipe"]: m["holds"] for piece in out["segments"] for m in piece["machines"]}
    red = {w[0]: w[2] for w in whole["wires"] if w[1] == 1}
    for e in gates:
        c = e["control_behavior"]["circuit_condition"]
        assert c["comparator"] == ">" and c["constant"] == holds[c["first_signal"]["name"]] // 2 > 0
        chest = by[red[e["entity_number"]]]
        assert "chest" in chest["name"] and "wire_to" not in e
        assert max(abs(chest["position"]["x"] - e["position"]["x"]), abs(chest["position"]["y"] - e["position"]["y"])) <= 2
    pages = decode(out["book"])["blueprint_book"]["blueprints"][1:]
    assert sum("control_behavior" in e for p in pages for e in p["blueprint"]["entities"]) == len(gates)


@pytest.mark.skipif(not oracle_available(), reason="Factorio is not installed")
def test_the_lower_tier_keeps_half_in_the_game() -> None:
    """The chests of assembler 1 and 2 have their half after 2 and 5 minutes. Without the wire assembler 1 had not even its
    first one after 12 minutes: everything went into assembler 2. An inserter takes a handful at once, so the chest may dip a
    little under its half."""
    req = _req(ASSEMBLERS)
    res = verify(build(req), req.fill_minutes)
    got = {m["recipe"]: m for m in res["machines"] if not m["head"] and not m["helper"]}
    assert res["ok"] and res["all_full_min"] is not None, got
    assert got["assembling-machine-1"]["half_min"] < 4 and got["assembling-machine-2"]["half_min"] < 8, got
    assert got["assembling-machine-3"]["first_min"] > got["assembling-machine-1"]["half_min"], got


def test_both_belts_of_a_part_get_takers() -> None:
    """Looking at the width alone, the search put nearly everybody on inner belt 1; the machine that fills belt 2 stood,
    and the last chest was full after 24 minutes instead of 18 (production, 2027-01-01)."""
    from bp_studio.mall_blocks import UNEVEN, _uneven
    makers = {("iron-gear-wheel", "I8"): 2, ("iron-gear-wheel", "I14"): 1}
    fair = [{("iron-gear-wheel", "I8"): 1.0}, {("iron-gear-wheel", "I8"): 1.0, ("iron-gear-wheel", "I14"): 1.0}]
    assert _uneven(fair, makers) == pytest.approx(0.0)
    assert _uneven([{("iron-gear-wheel", "I8"): 3.0}], makers) == pytest.approx(UNEVEN * 0.5)
    assert _uneven([{("iron-gear-wheel", "I14"): 3.0}], makers) == pytest.approx(UNEVEN * 2.0)
