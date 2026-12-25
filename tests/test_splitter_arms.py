"""An arm that takes from a splitter. Measured in Factorio 2.1: it gets only what has crossed to the outputs of its side."""
import pytest

from bp_studio import simulator

needs_simulator = pytest.mark.skipif(not simulator.SIM_BIN.is_file(), reason="the simulator is not built")


def taken(priority, feed):
    """Plates a second that a fast inserter beside a turbo splitter takes into a chest. `priority` of the output and the
    side the plates come in on: "mine" is the side of the arm."""
    def belt(x, y, kind="belt", h=1, **more):
        return {"x": x, "y": y, "w": 1, "h": h, "dir": 1, "speed": 32, "kind": kind, "enter": False, "span": 0, "name": "b", **more}

    sides = {"mine": [2], "other": [3], "both": [2, 3]}[feed]
    splitter = belt(4, 2, "splitter", 2, **({"prio_out": 0 if priority == "mine" else 1} if priority else {}))
    spec = {
        "belts": [belt(x, y) for x in (0, 1, 2, 3, 5, 6, 7, 8, 9, 10, 11, 12) for y in (2, 3)] + [splitter],
        "arms": [{"x": 4, "y": 1, "dir": 2, "reach": 1, "turn": 0.04, "stretch": 0.1, "hand": 3, "stack": 1, "full": False}],
        "chests": [{"x": 4, "y": 0, "slots": 48, "holds": [], "wants": [], "offers": [], "away": True, "keep": []}],
        "feeds": [{"x": 0, "y": y, "item": "iron-plate", "lane": lane} for y in sides for lane in (1, 2)],
        "exits": [{"x": 12, "y": y, "way": [1, 0], "main": True} for y in (2, 3)],
        "machines": [], "nets": [], "stacks": {"iron-plate": 100}, "product": "iron-plate", "kind": "item", "plan": 1,
        "warmup": 1200, "measure": 3600, "trace": True,
    }
    return simulator.run([spec])[0]["moved"][0]


@needs_simulator
@pytest.mark.parametrize("feed", ["mine", "other"])
def test_nothing_for_the_arm_when_everything_leaves_by_the_other_side(feed):
    assert taken("other", feed) == 0  # in the game too, though the plates pass on the arm's own side on the way in


@needs_simulator
@pytest.mark.parametrize(("priority", "feed"), [(None, "mine"), (None, "other"), ("mine", "other"), ("other", "both")])
def test_the_arm_takes_from_its_outputs(priority, feed):
    assert taken(priority, feed) == pytest.approx(8.2, rel=0.25)  # the game's figure; the simulator is below it
