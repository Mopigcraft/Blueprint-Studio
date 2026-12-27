"""Mall: a long, low strip under a bus of a few belts, the book, and a run in the real game."""

from __future__ import annotations

import math

import pytest

from bp_studio.catalog import RECIPES
from bp_studio.mall import PLATES, PRESETS, MallProduct, MallRequest, build, sources, suggest, table, verify
from bp_studio.oracle import oracle_available
from bp_studio.rivals import blueprints, decode


def _early(**kw) -> MallRequest:
    kw.setdefault("search_sec", 0.5)  # the layout is checked here, not how narrow a long search makes it
    return MallRequest(products=[MallProduct(recipe=r, slots=1) for r in PRESETS["early"]], **kw)


def _tiles(e: dict) -> list[tuple[int, int]]:
    if e["name"].startswith("assembling"):
        return [(math.floor(e["x"]) + dx, math.floor(e["y"]) + dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1)]
    if e["name"].endswith("splitter"):
        return [(math.floor(e["x"]), math.floor(e["y"] - 0.5)), (math.floor(e["x"]), math.floor(e["y"] + 0.5))]
    return [(math.floor(e["x"]), math.floor(e["y"]))]


def test_suggestion_follows_how_people_build_malls():
    hint = suggest(_early())
    assert hint["iron-plate"][0] == "belt"  # plates used everywhere come on the bus
    assert hint["iron-gear-wheel"][0] == "made"  # gears are made at the start of the mall
    assert hint["transport-belt"][0] == "made"  # simple parts from plates and gears too
    assert hint["electronic-circuit"][0] == "belt"  # circuits come from the player's factory
    assert hint["stone-brick"][0] == "chest"  # used by one product only
    # a product of the mall that another product needs: made in the mall, from its own chest (4.14.9: was a requester chest)
    assert hint["inserter"] == ("made", "own_product") and sources(_early())["inserter"] == "chest"


def test_the_players_choice_wins_and_brings_what_it_needs():
    src = sources(_early(sources={"electronic-circuit": "made"}))
    assert src["electronic-circuit"] == "made"
    assert src["copper-cable"] == "made" and src["copper-plate"] == "belt"


def test_a_low_strip_under_a_bus_of_few_belts():
    out = build(_early(layout="strip"))
    bus = out["bus"]
    # Every product once, nothing left out
    made = [m["recipe"] for m in out["machines"] if not m["head"] and not m["helper"]]
    assert sorted(made) == sorted(PRESETS["early"]) and not out["problems"]
    # Height: the bus, one free row, three rows of machines
    assert out["height"] == len(bus) + 1 + 3 * 3
    assert len(bus) <= 6
    # Belts with a raw lane come in from the west edge; lanes the mall fills itself come in empty
    assert len(out["entries"]) == sum(1 for b in bus if not all(b["made"])) and all(k.startswith("0,") for k in out["entries"])
    for b in bus:
        if not all(b["made"]):
            assert out["entries"][f"0,{b['row']}"] == [i if not m else "" for i, m in zip(b["lanes"], b["made"])]
    # Fewer rows: lower and longer
    two = build(_early(rows=2, layout="strip"))
    assert two["height"] == len(two["bus"]) + 1 + 3 * 2 and two["width"] > out["width"]


def test_no_two_pieces_on_one_tile_and_branches_go_first():
    out = build(_early(layout="strip"))
    tiles = [t for e in out["entities"] for t in _tiles(e)]
    assert len(tiles) == len(set(tiles))
    data = decode(out["whole"])
    whole = next(bp for _p, bp in blueprints(data))
    splitters = [e for e in whole["entities"] if e["name"] == "splitter"]
    assert splitters and all(e["output_priority"] == "right" for e in splitters)


def test_made_items_come_up_before_the_machines_that_need_them():
    out = build(_early())
    first_head: dict[str, int] = {}
    for m in out["machines"]:
        if m["head"]:
            first_head[m["item"]] = min(first_head.get(m["item"], 10**9), m["col"])
    assert {"iron-gear-wheel", "pipe"} <= set(first_head)
    for m in out["machines"]:
        if m["head"]:
            continue
        for n, _a, _k in RECIPES[m["recipe"]].ingredients:
            if n in first_head:
                assert m["col"] >= first_head[n], (m["recipe"], n)


def test_a_helper_or_product_hands_over_through_the_chest_east_of_it():
    out = build(_early(layout="strip"))
    at = {(m["col"], m["row"]): m for m in out["machines"]}
    # The fast inserter takes inserters from the machine right west of it, the assembler 2 takes assembler 1s
    for product, part in (("fast-inserter", "inserter"), ("assembling-machine-2", "assembling-machine-1")):
        m = next(x for x in out["machines"] if x["recipe"] == product and not x["helper"])
        west = at.get((m["col"] - 1, m["row"]))
        assert west is not None and west["recipe"] == part, (product, west)


def test_iron_takes_more_lanes_when_chests_hold_more():
    busy = build(MallRequest(products=[MallProduct(recipe=r, slots=3) for r in PRESETS["early"]], search_sec=0.5))
    lanes = [i for b in busy["bus"] for i, m in zip(b["lanes"], b["made"]) if not m]
    assert lanes.count("iron-plate") >= 2


def test_book_holds_the_whole_mall_and_its_pieces():
    out = build(_early(lang="en"))
    data = decode(out["book"])
    parts = list(blueprints(data))
    assert len(parts) == 1 + len(out["segments"])
    whole = parts[0][1]
    assert whole["label"].startswith("Mall")
    # Output chests have their slots closed, requester chests ask for something
    chests = [e for e in whole["entities"] if e["name"] == "iron-chest"]
    assert chests and all(e["bar"] == 1 for e in chests)
    asks = [e for e in whole["entities"] if e["name"] == "requester-chest"]
    assert asks and all(e["request_filters"]["sections"][0]["filters"] for e in asks)
    # Every blueprint says what goes on which lane of which belt
    assert all("Belt 1:" in bp["description"] for _p, bp in parts)
    # The pieces together hold every machine of the whole
    n = sum(1 for e in whole["entities"] if e["name"].startswith("assembling"))
    assert sum(1 for _p, bp in parts[1:] for e in bp["entities"] if e["name"].startswith("assembling")) == n


def test_every_machine_and_inserter_has_power_and_poles_are_joined():
    from bp_studio.catalog import POLES

    out = build(_early(pole="small-electric-pole"))
    ents = out["entities"]
    reach = (POLES["small-electric-pole"].supply_area_size - 1) / 2 + 0.5
    poles = [(e["x"], e["y"]) for e in ents if e["name"] == "small-electric-pole"]
    for e in ents:
        size = 1.5 if e["name"].startswith("assembling") else 0.5
        if e["name"].startswith("assembling") or "inserter" in e["name"]:
            assert any(abs(e["x"] - px) < reach + size and abs(e["y"] - py) < reach + size for px, py in poles), e
    data = decode(out["book"])
    whole = next(bp for _p, bp in blueprints(data))
    wired = {w[0] for w in whole["wires"]} | {w[2] for w in whole["wires"]}
    numbers = {e["entity_number"] for e in whole["entities"] if e["name"] == "small-electric-pole"}
    assert numbers <= wired


def test_ingredients_go_from_plates_to_what_is_made_of_them():
    names = [r["item"] for r in table(_early())]
    at = {n: k for k, n in enumerate(names)}
    assert names[:2] == ["iron-plate", "copper-plate"]
    assert at["steel-plate"] < at["iron-gear-wheel"] < at["electronic-circuit"]
    for n in names:  # nothing stands above what it is made of
        for m, _a, _k in RECIPES[n].ingredients if n in RECIPES and n not in PLATES else ():
            assert at.get(m, -1) < at[n], (m, n)


def test_ingredient_table_lists_choices():
    rows = table(_early())
    iron = next(r for r in rows if r["item"] == "iron-plate")
    assert iron["uses"] == 16 and iron["source"] == "belt" and not iron["can_make"]


@pytest.mark.skipif(not oracle_available(), reason="Factorio is not installed")
def test_early_mall_works_in_the_game():
    req = _early()
    res = verify(build(req), req.fill_minutes)
    assert res["ok"], [m for m in res["machines"] if not m["ok"]]
    # Each chest holds one slot: by the end nearly every one is full (blocks: 22 or 23 of 25, the strip 24)
    assert sum(m["full"] for m in res["machines"] if not m["head"] and not m["helper"]) >= 22


def test_mall_request_refuses_gear_the_page_does_not_offer():
    """A substation (2x2) overlapped chests; an unknown name gave a server error deep in the layout."""
    import pytest
    from pydantic import ValidationError

    from bp_studio.mall import MallRequest

    for bad in ({"pole": "substation"}, {"belt": "nothing"}, {"machine": "foundry"}, {"chest": "x"}):
        with pytest.raises(ValidationError):
            MallRequest(products=[{"recipe": "inserter"}], **bad)
    with pytest.raises(ValidationError):
        MallRequest(products=[{"recipe": "no-such-thing"}])
    assert MallRequest(products=[{"recipe": "inserter"}], pole="small-electric-pole").pole == "small-electric-pole"


def test_a_page_asking_while_the_clock_is_read_does_not_hang_the_search(monkeypatch):
    """In the browser there is one thread, and a look at the clock answers the page's waiting request (`web._clock`):
    `status` can then run inside whatever read the clock, so the clock must not be read while the lock is held."""
    import threading

    from bp_studio import mall, mall_blocks

    class OneThreadLock:
        def __init__(self) -> None:
            self._lock = threading.Lock()

        def __enter__(self) -> None:
            assert self._lock.acquire(blocking=False), "the lock was asked for again by its own holder: the page hangs here"

        def __exit__(self, *exc: object) -> None:
            self._lock.release()

    job = mall.MallJob(_early(search_sec=0.0), "x")
    job._lock = OneThreadLock()
    real, answering, answered = mall.time.monotonic, [], []

    def clock() -> float:
        if not answering:
            answering.append(1)
            try:
                answered.append(job.status())
            finally:
                answering.clear()
        return real()

    monkeypatch.setattr(mall.time, "monotonic", clock)
    job.run()
    job.show(mall_blocks.lay_out(job.req))
    job.status()
    assert job.state == "done", job.error
    assert answered


def test_a_strip_nothing_can_be_made_for_says_so() -> None:
    for names, why in ((["express-transport-belt"], "fluid"), ([], None)):
        req = MallRequest(products=[MallProduct(recipe=n) for n in names], layout="strip", machine="assembling-machine-1")
        out = build(req)
        assert out == {"ok": False, "error": "no_products", "problems": {n: why for n in names}}


def test_the_clock_is_read_between_the_layouts_tried_for_the_time_target(monkeypatch) -> None:
    """In the browser the page is answered only when the clock is read: with all products it waited about a minute."""
    from bp_studio import mall, mall_blocks

    seen: list[str] = []
    real = mall_blocks.lay_out
    monkeypatch.setattr(mall_blocks, "lay_out", lambda *a, **kw: seen.append("layout") or real(*a, **kw))
    monkeypatch.setattr(mall.time, "monotonic", lambda: seen.append("clock") or 0.0)
    mall._margin_for(_early(target_minutes=1.0))  # cannot be met: many layouts are tried
    assert seen.count("layout") > 3
    assert all(a == "clock" for a, b in zip(seen, seen[1:]) if b == "layout") and seen[0] == "clock", seen[:8]
