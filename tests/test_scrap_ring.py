"""The scrap factory on one loop (`scrap_ring.py`): what has to be true of the layout, and every fault met in the game."""

from __future__ import annotations

import base64
from functools import lru_cache
import json
import math
from pathlib import Path
import zlib

import pytest

from bp_studio import scrap_block, scrap_order, scrap_pipes, scrap_ring, scrap_ring_test, storms
from bp_studio.exporter import export_blueprint_string
from bp_studio.models import BlueprintVariant, Direction21, PlacedEntity

DATA = Path(__file__).with_name("data")
ORDERS = {"holmium-plate 30": ("holmium-plate", 30, "holmium"), "superconductor 45": ("superconductor", 45, "superconductor"), "superconductor 10": ("superconductor", 10, "superconductor"),
          "science 30": ("electromagnetic-science-pack", 30, "science"), "science 60": ("electromagnetic-science-pack", 60, "science")}
SUPPLY = {"medium-electric-pole": 7, "substation": 18, "small-electric-pole": 5, "big-electric-pole": 4}
POWERED = ("recycler", "bulk-inserter", "inserter", "fast-inserter", "long-handed-inserter", "chemical-plant", "assembling-machine-2",
           "assembling-machine-3", "electromagnetic-plant", "foundry", "roboport", "arithmetic-combinator", "beacon")


@lru_cache(maxsize=None)
def made(name: str) -> tuple[scrap_order.Order, dict[str, float], float, scrap_ring.Factory]:
    product, per_min, line = ORDERS[name]
    order = scrap_order.Order(product, per_min)
    needs = scrap_order.needs_of(order)
    scrap, _ = scrap_order.scrap_needed(needs)
    data = json.loads((DATA / f"scrap_line_{line}.json").read_text(encoding="utf-8"))
    variant = BlueprintVariant(**data.get("variant", data))
    return order, needs, scrap, scrap_ring.build(scrap, needs, storms.with_rods(variant), order.config())


def at(factory: scrap_ring.Factory) -> dict[tuple[int, int], PlacedEntity]:
    out: dict[tuple[int, int], PlacedEntity] = {}
    for e in factory.variant.entities:
        for x in range(e.x, e.x2):
            for y in range(e.y, e.y2):
                assert (x, y) not in out, f"{e.name} at {x}, {y} stands on {out[x, y].name}"
                out[x, y] = e
    return out


@pytest.mark.parametrize("name", ORDERS)
def test_nothing_stands_on_anything_and_all_that_takes_power_has_it(name: str) -> None:
    factory = made(name)[3]
    at(factory)
    poles = [e for e in factory.variant.entities if e.name in SUPPLY]

    def fed(e: PlacedEntity) -> bool:
        for p in poles:
            x0, y0 = p.x + p.width / 2 - SUPPLY[p.name] / 2, p.y + p.height / 2 - SUPPLY[p.name] / 2
            if e.x < x0 + SUPPLY[p.name] and e.x2 > x0 and e.y < y0 + SUPPLY[p.name] and e.y2 > y0:
                return True
        return False

    dark = [(e.name, e.x, e.y) for e in factory.variant.entities if e.name in POWERED and not fed(e)]
    assert not dark, "without power (in the game the roboports stood and no robot flew)"


@pytest.mark.parametrize("name", ORDERS)
def test_the_loop_closes_on_itself_and_nothing_loads_it_from_the_side(name: str) -> None:
    factory = made(name)[3]
    tiles = at(factory)
    here, seen = factory.loop, []
    while here not in seen:
        e = tiles[here]
        assert "transport-belt" in e.name, f"the loop runs into {e.name} at {here}"
        seen.append(here)
        dx, dy = e.direction.dx_dy()
        here = (here[0] + dx, here[1] + dy)
    assert here == factory.loop and len(seen) > 40
    loop = set(seen)
    for (x, y), e in tiles.items():  # no other belt points into it
        if "belt" in e.name and (x, y) not in loop and e.io_type != "input":  # the scrap dives under the loop
            dx, dy = e.direction.dx_dy()
            assert (x + dx, y + dy) not in loop, f"a belt at {x}, {y} side loads the loop"


@pytest.mark.parametrize("name", ORDERS)
def test_every_arm_has_something_to_take_from_and_somewhere_to_put(name: str) -> None:
    factory = made(name)[3]
    tiles = at(factory)
    holds = ("belt", "chest", "recycler", "plant", "assembling", "foundry", "furnace", "lab", "silo")
    for e in factory.variant.entities:
        if "inserter" not in e.name:
            continue
        reach = 2 if e.name == "long-handed-inserter" else 1
        dx, dy = e.direction.dx_dy()
        for x, y in ((e.x + dx * reach, e.y + dy * reach), (e.x - dx * reach, e.y - dy * reach)):
            other = tiles.get((x, y))
            assert other is not None and any(h in other.name for h in holds), f"arm at {e.x}, {e.y}: nothing at {x}, {y}"


@pytest.mark.parametrize("name", ORDERS)
def test_every_thing_has_a_chest_and_every_input_of_the_line_its_requester(name: str) -> None:
    _, needs, scrap, factory = made(name)
    assert set(factory.chests) == set(scrap_ring.KINDS)
    tiles = at(factory)
    wanted = {k: r for k, r in needs.items() if k in scrap_block.RECYCLE}
    if "water" in needs:
        wanted["ice"] = wanted.get("ice", 0) + needs["water"] / scrap_block.WATER_EACH
    assert set(factory.requesters) == set(wanted)
    for item, spots in factory.requesters.items():
        assert len(spots) * scrap_ring.STATION_RATE >= wanted[item]
        for spot in spots:
            assert tiles[spot].requests.keys() == {item}
    assert factory.robots >= 20 and factory.roboports * scrap_ring.ROBOTS_EACH >= factory.robots
    for t in [t for v in factory.chests.values() for t in v] + [t for v in factory.requesters.values() for t in v]:
        assert any(-25 <= t[0] - p.x <= 28 and -25 <= t[1] - p.y <= 28 for p in factory.variant.entities if p.name == "roboport"), f"no roboport covers {t}"
    assert factory.surplus_recyclers >= scrap_ring.surplus_needed(scrap, False) * 0.6


def test_a_small_order_gets_a_small_loop() -> None:
    small, large = made("superconductor 10")[3].variant, made("science 60")[3].variant
    assert small.tile_height <= 22 and small.tile_width <= 44  # it was 68 by 35 for 6 scrap a second; the line alone is 19 by 17
    assert small.tile_width * small.tile_height < large.tile_width * large.tile_height / 2


def test_the_loop_grows_for_every_amount_of_scrap() -> None:
    for scrap in (1.0, 2.0, 5.0, 9.0, 13.0, 21.0, 30.0, 41.0, 50.0, 60.0):
        wanted = {"battery": 0.5, "holmium-ore": 0.2, "ice": 0.1}
        for shape in scrap_ring.shapes(scrap, wanted, "turbo-transport-belt")[::5]:
            s, chests, _ = scrap_ring._block(shape, wanted, "turbo-transport-belt")  # raises when two things share a tile
            assert set(chests) == set(scrap_ring.KINDS)
            assert max(e.y2 for e in s.things) - min(e.y for e in s.things) == shape.height


def blueprint(name: str) -> dict:
    order, _, _, factory = made(name)
    text = export_blueprint_string(factory.variant, order.config())
    return json.loads(zlib.decompress(base64.b64decode(text[1:])))["blueprint"]


def test_the_blueprint_holds_the_counter_the_limits_the_requests_and_the_modules() -> None:
    data = blueprint("science 60")
    by = {e["entity_number"]: e for e in data["entities"]}
    combinator = next(e for e in data["entities"] if e["name"] == "arithmetic-combinator")
    wired = [by[b if a == combinator["entity_number"] else a] for a, _, b, _ in data["wires"]
             if combinator["entity_number"] in (a, b) and by[a]["name"] != by[b]["name"]]
    reads = [e for e in wired if (e.get("control_behavior") or {}).get("circuit_contents_read_mode") == 2]
    switched = [e for e in wired if (e.get("control_behavior") or {}).get("circuit_enabled")]
    assert len(reads) == 1 and len(switched) == 1, "the loop is read once and one belt stops the scrap"
    assert all(e["bar"] in (1, 4) for e in data["entities"] if e["name"] == "passive-provider-chest")
    assert all(e["request_filters"]["sections"][0]["filters"] for e in data["entities"] if e["name"] == "requester-chest")
    assert any(e.get("items") for e in data["entities"] if e["name"] == "beacon"), "the modules of the line"


@pytest.mark.parametrize("name", ORDERS)
def test_what_the_line_does_not_take_is_kept_in_small_amounts(name: str) -> None:
    """In the game 400 red circuits lay in chests and no plastic came out of them for half an hour: 28 of 45 a minute."""
    factory = made(name)[3]
    tiles = at(factory)
    for e in factory.variant.entities:
        if e.name != "bulk-inserter" or not e.filters:
            continue
        dx, dy = e.direction.dx_dy()
        into = tiles.get((e.x - dx, e.y - dy))
        if into is None or into.name != "passive-provider-chest":
            continue
        if e.filters[0] in factory.requesters:
            assert e.condition is None
        else:
            wx, wy = e.condition["wire"][0]
            assert tiles[e.x + wx, e.y + wy] == into and e.condition["below"] <= 100


def test_no_tunnel_of_the_factory_takes_the_end_of_another() -> None:
    """A short tunnel dug inside a longer one of the same belt would be taken for its end: nothing came to the line (EM 60)."""
    tiles = at(made("science 60")[3])
    step = {Direction21.NORTH: (0, -1), Direction21.EAST: (1, 0), Direction21.SOUTH: (0, 1), Direction21.WEST: (-1, 0)}
    entrances = {(e.x, e.y): e for e in tiles.values() if e.io_type == "input"}.values()
    assert entrances
    for e in entrances:
        dx, dy = step[e.direction]
        ahead = (tiles.get((e.x + k * dx, e.y + k * dy)) for k in range(1, 12))
        met = next((o for o in ahead if o is not None and o.name == e.name and o.direction == e.direction), None)
        assert met is not None and met.io_type == "output", (e.name, e.x, e.y)


def test_two_belts_that_have_to_cross_are_both_laid() -> None:
    nets = [scrap_pipes.Net("a", False, (0, 2), (1, 0), (12, 8)), scrap_pipes.Net("b", False, (0, 8), (1, 0), (12, 2))]
    wall = {(12, 2), (12, 8)}  # the ends of the line
    found = scrap_pipes.connect(nets, wall, set(), (0, 0, 11, 10), "transport-belt")
    assert found is not None
    paths, crossings = found
    assert set(paths) == {"a", "b"} and crossings >= 1
    stood = [t for path in paths.values() for _, t, _ in path]
    assert len(stood) == len(set(stood))


def test_a_pipe_does_not_come_back_over_itself() -> None:
    """The line of EM science 30 as a search of the page found it: its page "line alone" could not be made."""
    order = scrap_order.Order("electromagnetic-science-pack", 30)
    needs = scrap_order.needs_of(order)
    scrap, _ = scrap_order.scrap_needed(needs)
    line = BlueprintVariant.model_validate_json((DATA / "scrap_line_science_30.json").read_text(encoding="utf-8"))
    at(scrap_ring.line_alone(scrap, needs, storms.with_rods(line), order.config(), 60))


def test_only_the_first_row_for_the_surplus_takes_what_recycling_makes_for_the_line() -> None:
    """With every arm taking everything, the green circuits of processing units 30 a minute were recycled again before
    they were back at their chests: 23 made. The first row takes all, so a full chest still cannot stop the loop."""
    wanted = {"electronic-circuit": 5.0, "advanced-circuit": 0.5, "ice": 0.3}
    shape = scrap_ring.Shape(20, 2, 20, 2, (7, 10, 6), True)
    s, _, _ = scrap_ring._block(shape, wanted, "turbo-transport-belt")
    rows: dict[int, list[PlacedEntity]] = {}
    for e in s.things:
        dx, dy = e.direction.dx_dy()
        into = s.at.get((e.x - dx, e.y - dy))
        if e.name == "bulk-inserter" and into is not None and into.name == "recycler" and e.y > 20:  # below the chests
            rows.setdefault(e.y, []).append(e)
    first, *later = [rows[y] for y in sorted(rows)]
    assert len(later) == 2 and all(not e.filters for e in first)
    for e in (e for row in later for e in row):
        assert e.filter_but and set(e.filters) == {"electronic-circuit", "advanced-circuit"}
    filtered = next(e for e in blueprint("science 60")["entities"] if e.get("filter_mode") == "blacklist")
    assert filtered["use_filters"] and filtered["filters"]


def test_the_loop_does_not_have_to_live_on_one_lane_of_a_basic_belt() -> None:
    """The recyclers of one row all drop onto the same lane: at 6.4 scrap a second on a basic belt that lane was full,
    the other one empty, and superconductor made 43 a minute of 45."""
    assert scrap_ring._belt_for(4.8) == "transport-belt"
    assert scrap_ring._belt_for(6.4) == "fast-transport-belt"
    wanted = {"copper-plate": 0.2, "plastic-bar": 0.2}
    assert any(c.scrap_rows == 1 for c in scrap_ring.shapes(4.8, wanted, "transport-belt"))
    # the player has nothing faster: then the recyclers stand on both sides
    assert {c.scrap_rows for c in scrap_ring.shapes(6.4, wanted, "transport-belt")} == {2}
    # the same on every belt: one lane of a turbo belt does not take what processing units need
    assert {c.scrap_rows for c in scrap_ring.shapes(48.2, wanted, "turbo-transport-belt")} == {2}


def test_a_one_row_loop_recycles_what_nobody_took_twice_as_fast() -> None:
    """Holmium plates 30 a minute: one row of scrap recyclers, 9 a second. The lane filled with what went round, the
    last recycler held 50 holmium ore, 26 to 29 plates a minute."""
    wanted = {"holmium-ore": 0.081, "stone": 0.04}

    for scrap in (7.2, 9.0):
        for shape in scrap_ring.shapes(scrap, wanted, "fast-transport-belt"):
            spare = 2.0 if shape.scrap_rows == 1 else 1.25
            assert sum(shape.surplus_rows) == scrap_ring.surplus_needed(scrap, shape.maker, spare), shape


def test_the_game_test_puts_the_modules_in() -> None:
    """Without them the line that alone made 128% of its plan made nothing."""
    assert "item-request-proxy" in scrap_ring_test._CONTROL


def test_robots_grow_with_the_amount_and_the_way() -> None:
    near, far = {"battery": [(0, 0)]}, {"battery": [(30, 0)]}
    there = {"battery": [(40, 0)]}
    assert scrap_ring.robots({"battery": 1.0}, near, there) > scrap_ring.robots({"battery": 1.0}, far, there)
    assert scrap_ring.robots({"battery": 4.0}, near, there) >= 3 * scrap_ring.robots({"battery": 1.0}, near, there)


@pytest.mark.parametrize("name", ["superconductor 45", "holmium-plate 30"], ids=["superconductor", "holmium"])
def test_the_factory_holds_its_plan_in_the_game(name: str) -> None:
    """Small orders from the blueprint string: two hours to fill and the third measured. A loop with one full lane made
    less than the order for ever; a healthy one needs about two hours until its last belts are full."""
    order, _, scrap, factory = made(name)
    phases = [scrap_ring_test.Phase("fill", 120), scrap_ring_test.Phase("measured", 60)]
    result = scrap_ring_test.measure(factory, order.config(), scrap, phases, timeout_sec=600)
    if result.get("error") == "Factorio.exe not found on this machine.":
        pytest.skip("no game")
    assert result["ok"] and not result["failed"], result
    measured = result["phases"][1]
    assert measured["product_per_minute"] >= math.floor(order.per_min) and not measured["problems"], measured
