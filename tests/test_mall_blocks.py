"""The mall in blocks (4.14.5): 23 tiles high, every block working on its own, the bus as people lay it out."""

from __future__ import annotations

import math

import pytest

from bp_studio.catalog import MACHINES, POLES
from bp_studio.mall import PRESETS, MallProduct, MallRequest, build, uses, verify
from bp_studio.mall_blocks import BELT_Y, NoLayout, lay_out
from bp_studio.oracle import oracle_available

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
    assert turret and big["fill_minutes"] >= 65  # measured: the last chest full after 73.7 minutes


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
