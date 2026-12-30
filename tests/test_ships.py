"""The cargo ship of 1.6: its drawing is sound, and in the game it builds itself, stocks up and flies with nothing fed in."""
import base64
import json
import zlib

import pytest

from bp_studio.flight_test import Pasted, fly
from bp_studio.models import Direction21
from bp_studio.oracle import oracle_available
from bp_studio.ships import BAYS, LEAVES_WITH, LIMITS, PLAN, STARTER_TILES, blueprint_of, build_ship, joined

SHIP = build_ship()
ALL = [build_ship(n) for n in BAYS]
STEP = {Direction21.NORTH: (0, -1), Direction21.SOUTH: (0, 1), Direction21.EAST: (1, 0), Direction21.WEST: (-1, 0)}


def _at(ship=SHIP) -> dict:
    return {(x, y): e for e in ship.variant.entities for x in range(e.x, e.x2) for y in range(e.y, e.y2)}


@pytest.mark.parametrize("SHIP", ALL, ids=str(BAYS).strip("()").split(", "))
def test_nothing_overlaps_and_the_foundation_is_one_piece_without_holes(SHIP) -> None:
    taken = [(x, y) for e in SHIP.variant.entities for x in range(e.x, e.x2) for y in range(e.y, e.y2)]
    assert len(taken) == len(set(taken))
    floor = set(SHIP.tiles)
    assert joined(floor)
    for y in {y for _, y in floor}:
        xs = sorted(x for x, j in floor if j == y)
        gaps = {x for x in range(xs[0], xs[-1]) if x not in xs}
        # a gap in a row may only be open towards the bow (a collector's front) or the stern (behind the thruster): never a closed hole
        above, below = range(min(j for _, j in floor), y), range(y + 1, max(j for _, j in floor) + 1)
        assert all(all((x, j) not in floor for j in above) or all((x, j) not in floor for j in below) for x in gaps), (y, gaps)


@pytest.mark.parametrize("SHIP", ALL, ids=str(BAYS).strip("()").split(", "))
def test_space_is_left_before_the_collectors_and_behind_the_thruster(SHIP) -> None:
    floor = set(SHIP.tiles)
    for e in SHIP.variant.entities:
        if e.name == "thruster":
            assert not floor & {(x, y) for x in range(e.x, e.x2) for y in range(e.y2, e.y2 + 88)}
        if e.name == "asteroid-collector":
            way = STEP[e.direction]
            front = {(e.x + 1 + way[0] * d + way[1] * s, e.y + 1 + way[1] * d + way[0] * s) for d in range(1, 5) for s in (-1, 0, 1)}
            assert not floor & front, (e.x, e.y)
    covered = {(x, y) for e in SHIP.variant.entities for x in range(e.x, e.x2) for y in range(e.y, e.y2)} - floor
    assert all(_at(SHIP)[c].name == "asteroid-collector" for c in covered), covered


@pytest.mark.parametrize("SHIP", ALL, ids=str(BAYS).strip("()").split(", "))
def test_every_arm_has_something_to_take_from_and_to_put_into(SHIP) -> None:
    at = _at(SHIP)
    for arm in (e for e in SHIP.variant.entities if "inserter" in e.name):
        dx, dy = STEP[arm.direction]
        source, target = at.get((arm.x + dx, arm.y + dy)), at.get((arm.x - dx, arm.y - dy))
        assert source is not None, (arm.x, arm.y)
        assert target is not None or (arm.x - dx, arm.y - dy) not in set(SHIP.tiles), (arm.x, arm.y)  # over board
        if source.name == "space-platform-hub":
            assert arm.filters, f"the arm at {arm.x},{arm.y} would carry anything out of the hub"


@pytest.mark.parametrize("SHIP", ALL, ids=str(BAYS).strip("()").split(", "))
def test_every_gun_machine_and_thruster_side_is_served(SHIP) -> None:
    at = _at(SHIP)
    fed = {id(at.get((a.x - STEP[a.direction][0], a.y - STEP[a.direction][1]))) for a in SHIP.variant.entities if "inserter" in a.name}
    for e in SHIP.variant.entities:
        if e.name in ("gun-turret", "crusher", "electric-furnace", "assembling-machine-2"):
            assert id(e) in fed, (e.name, e.x, e.y)
        if e.name == "chemical-plant":
            assert id(e) in fed, (e.name, e.x, e.y)
    assert sum(1 for e in SHIP.variant.entities if e.name == "gun-turret") >= 15


def test_the_plan_and_the_limits_fit_together() -> None:
    assert PLAN["magazines"] == pytest.approx(1.25)
    assert all(LEAVES_WITH[item] < LIMITS[item] for item in LEAVES_WITH)
    assert SHIP.materials()["space-platform-foundation"] == len(SHIP.tiles) - STARTER_TILES


def test_the_string_carries_the_wires_and_the_limits() -> None:
    text = blueprint_of(SHIP)
    bp = json.loads(zlib.decompress(base64.b64decode(text[1:])))["blueprint"]
    limited = [e for e in SHIP.variant.entities if e.condition]
    arms = [e for e in bp["entities"] if (e.get("control_behavior") or {}).get("circuit_enabled")]
    assert len(arms) == len(limited)
    number = {e["entity_number"]: e for e in bp["entities"]}
    hub = next(n for n, e in number.items() if e["name"] == "space-platform-hub")
    on_net, more = {hub}, True
    while more:
        more = False
        for a, _, b, _ in bp["wires"]:
            if (a in on_net) != (b in on_net):
                on_net |= {a, b}
                more = True
        assert all(abs(number[a]["position"][k] - number[b]["position"][k]) <= 9 for a, _, b, _ in bp["wires"] for k in "xy")
    assert {e["entity_number"] for e in arms} <= on_net  # every limited arm hears the hub, over relays where it is far
    assert len(bp["tiles"]) == len(SHIP.tiles) and len(bp["entities"]) == len(SHIP.variant.entities)
    records = bp["schedules"][0]["schedule"]["records"]
    assert [r["station"] for r in records] == ["nauvis", "fulgora"]
    assert {c["condition"]["first_signal"]["name"]: c["condition"]["constant"] for c in records[0]["wait_conditions"]} == LEAVES_WITH
    from draftsman.blueprintable import get_blueprintable_from_string

    again = json.loads(zlib.decompress(base64.b64decode(get_blueprintable_from_string(text).to_string()[1:])))["blueprint"]
    assert again["wires"] == bp["wires"]
    assert [e.get("control_behavior") for e in again["entities"]] == [e.get("control_behavior") for e in bp["entities"]]


@pytest.mark.skipif(not oracle_available(), reason="Factorio is not installed")
def test_the_ship_builds_itself_stocks_up_and_flies_to_fulgora_with_nothing_fed_in() -> None:
    """Two flights, about a minute of real time: the cold start of some 22 minutes, there, the stop, and back."""
    ship = Pasted(blueprint_of(SHIP), SHIP.materials(), LEAVES_WITH)
    res = fly([ship], trips=2, game_sec=4000, timeout_sec=600)
    assert res["ok"], res["error"]
    got = res["ships"][0]
    assert got["alive"] and not got["failed"] and got["built"], got["failed"]
    assert got["from_blueprint"] == 2  # the schedule came with the paste
    first, second = [leg for leg in got["legs"] if leg["kind"] == "flight"][:2]
    assert not got["lost"]
    for flight in (first, second):
        assert flight["dead"] == 0 and flight["seconds"] < 200
        assert flight["fuel"] / flight["seconds"] > 0.9 * PLAN["thruster-fuel"]
    # After a cold start the hub holds little ore, so a few furnaces wait during the first flight (0.97-1.24 magazines a second
    # in the game); the magazines it left with cover that. From the second flight on the ore is there.
    assert first["made"] / first["seconds"] > 0.7 * PLAN["magazines"]
    assert second["made"] / second["seconds"] > 0.95 * PLAN["magazines"]


def test_cargo_bays_hang_under_the_hub_and_each_gives_twenty_slots_of_room() -> None:
    assert SHIP.free_slots == 7  # 59 less ore 31, carbon 5, plates 7, magazines 8 and the spare foundation
    for ship, n in zip(ALL, BAYS):
        bays = [e for e in ship.variant.entities if e.name == "cargo-bay"]
        assert len(bays) == n == ship.summary()["cargo_bays"]
        assert ship.free_slots == SHIP.free_slots + 20 * n
        reached = {(x, y) for e in ship.variant.entities if e.name == "space-platform-hub" for x in range(e.x, e.x2) for y in range(e.y, e.y2)}
        for bay in bays:  # in the order of the rows: each touches the hub or a bay above it
            tiles = {(x, y) for x in range(bay.x, bay.x2) for y in range(bay.y, bay.y2)}
            assert any((x, y - 1) in reached for x, y in tiles), (bay.x, bay.y)
            reached |= tiles
        arms = [e for e in ship.variant.entities if "inserter" in e.name]
        assert not any((a.x + STEP[a.direction][0] * d, a.y + STEP[a.direction][1] * d) in reached - {
            (x, y) for x in range(9, 17) for y in range(12, 20)} for a in arms for d in (1, -1))  # no arm works on a bay


def test_a_route_near_the_sun_needs_fewer_panels() -> None:
    sunny, dark = build_ship(route=("nauvis", "vulcanus")), build_ship(route=("gleba", "fulgora"))
    assert sunny.counts["solar-panel"] < dark.counts["solar-panel"] == 21
    with pytest.raises(ValueError):
        build_ship(3)
    with pytest.raises(ValueError):
        build_ship(route=("nauvis", "aquilo"))


def test_a_route_without_a_straight_way_is_refused():
    """Vulcanus-Fulgora are two legs in one: the hub ran out of magazines in the game."""
    with pytest.raises(ValueError, match="no straight way"):
        build_ship(0, ("vulcanus", "fulgora"))
    for route in (("vulcanus", "gleba"), ("nauvis", "vulcanus", "gleba"), ("nauvis", "gleba", "fulgora")):
        assert build_ship(0, route).route == route
