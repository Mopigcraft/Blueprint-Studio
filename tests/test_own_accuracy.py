"""Small layouts for what a player's blueprint was once counted wrong for. Each was first seen in someone's blueprint
and measured in the game (docs/badanie-cudze-blueprinty.md)."""

import pytest

from bp_studio import own, simulator
from bp_studio.rivals import encode

needs_simulator = pytest.mark.skipif(not simulator.SIM_BIN.is_file(), reason="the simulator is not built")
NORTH, EAST, SOUTH, WEST = range(4)
STEP = [(0, -1), (1, 0), (0, 1), (-1, 0)]


def belt(x, y, way, kind="belt", w=1, **more):
    return {"x": x, "y": y, "w": w, "h": 1, "dir": way, "kind": kind, "enter": True, "speed": 24, "span": 0,
            "name": "express-splitter" if kind == "splitter" else "express-transport-belt", **more}


def run(belts, feeds, exits, chests=(), arms=(), warmup=1200):
    return simulator.run([{"machines": [], "arms": list(arms), "belts": belts, "nets": [], "chests": list(chests),
                           "feeds": [{"x": x, "y": y, "item": item, "lane": lane} for x, y, item, lane in feeds],
                           "exits": exits, "product": "iron-plate", "kind": "item", "plan": 1.0, "warmup": warmup, "measure": 1200, "trace": True}])[0]


@needs_simulator
def test_two_half_lanes_joining_on_one_fill_it():
    """A splitter deals one belt two ways, and both halves run into the side of one belt. The lane they join on is full;
    the simulator used to reach 20 of 22.5 a second, and a factory fed that way came to a stop."""
    belts = [belt(-1, 5, NORTH, "splitter", 2), *(belt(0, y, NORTH) for y in (8, 7, 6, 4, 3, 2, 1)),
             *(belt(x, 4, WEST) for x in (-1, -2, -3, -4)), belt(0, -2, SOUTH), belt(0, -1, SOUTH),
             *(belt(x, 0, EAST) for x in range(8))]
    out = run(belts, [(0, 8, "iron-plate", 1), (0, 8, "copper-plate", 2)],
              [{"x": 7, "y": 0, "way": STEP[EAST]}, {"x": -4, "y": 4, "way": STEP[WEST]}])
    end = next(f for f in out["flow"] if f[:2] == [6, 0])
    assert end[2] + end[3] == pytest.approx(22.5, abs=0.5)


@needs_simulator
def test_an_exit_takes_only_what_the_game_takes():
    """The test in the game empties the end of a belt of the product and of waste; the rest stays and stands there."""
    belts = [belt(x, 0, EAST) for x in range(5)]
    out = run(belts, [(0, 0, "copper-plate", 1), (0, 0, "iron-plate", 2)],
              [{"x": 4, "y": 0, "way": STEP[EAST], "takes": ["iron-plate"]}])
    assert out["outs"] == pytest.approx({"iron-plate": 22.5}, abs=0.5)


@needs_simulator
def test_a_chest_full_of_what_stays_takes_nothing_more():
    """Robots carry one thing off and leave the other: that one fills the slots, and then nothing gets in."""
    arm = {"x": 4, "y": 1, "dir": NORTH, "reach": 1, "turn": 0.014, "stretch": 0.035, "hand": 1, "stack": 1, "full": False}
    out = run([belt(x, 0, EAST) for x in range(5)], [(0, 0, "iron-plate", 1), (0, 0, "copper-plate", 2)], [],
              chests=[{"x": 4, "y": 2, "slots": 1, "away": True, "keep": ["iron-plate"]}], arms=[arm], warmup=14400)
    assert out["moved"][0] == 0


def test_a_filter_naming_a_thing_of_a_mod_is_said_and_not_counted():
    """The game leaves out the whole splitter, arm or chest with such a filter, so every number would be wrong."""
    text = encode({"blueprint": {"item": "blueprint", "version": 2 << 48, "entities": [
        {"entity_number": 1, "name": "assembling-machine-2", "position": {"x": 1.5, "y": 1.5}, "recipe": "iron-gear-wheel"},
        {"entity_number": 2, "name": "splitter", "position": {"x": 0.5, "y": 4}, "output_priority": "right", "filter": "glass"},
    ]}})
    with pytest.raises(own.Refused) as no:
        own.read(text)
    assert no.value.code == "unknown_things" and "glass" in no.value.args_["names"]
