"""The player's blueprint with a rocket silo: it takes the parts of a rocket and nothing comes out."""

import pytest

from bp_studio import own, own_machines, simulator
from bp_studio.catalog import QualityTier, silo_rate

from test_own_machines import E, N, S, arm, at, belt, bp, pole

needs_simulator = pytest.mark.skipif(not simulator.SIM_BIN.is_file(), reason="the simulator is not built")


def silo():
    """One silo, no recipe written: two belts below it, one with an ingredient on each lane, one with the third."""
    es = [belt(x, 10, E) for x in range(9)] + [belt(x, 11, E) for x in range(9)]
    es += [at("rocket-silo", 0, 0, 9, 9), arm(1, 9, S, "bulk-inserter"), arm(4, 9, S, "bulk-inserter"),
           arm(7, 9, S, "long-handed-inserter")]
    return bp(*es, pole(2, 9), pole(6, 9))


def test_a_silo_is_read_as_a_machine_that_only_takes():
    o = own.read(silo())
    assert o.rival.recipes == {"rocket-part": 1}
    assert sorted(o.rival.inputs) == ["low-density-structure", "processing-unit", "rocket-fuel"]
    assert o.exits == []
    assert own.most_possible(o)["rocket-part"] == (1, pytest.approx(silo_rate(1 / 3, QualityTier.NORMAL)))
    assert own_machines.silo_recipes([{"name": "rocket-silo"}, {"name": "inserter"}]) == {0: "rocket-part"}


@needs_simulator
def test_parts_that_stay_inside_count():
    a = own.ask(own.read(silo()))
    assert a.rate > 0
    assert a.rate <= a.most * 1.02
