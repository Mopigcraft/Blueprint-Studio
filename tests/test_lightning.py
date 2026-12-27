import math

import pytest

from bp_studio import lightning
from bp_studio.catalog import pole_reach
from bp_studio.power_plants import PlantError, _networks, blueprint_of


@pytest.mark.parametrize("collector, mw", [(False, 12), (True, 40), (False, 200)])
def test_plant_gives_the_wanted_power_on_one_network(collector, mw):
    p = lightning.build(mw, collector)
    attractor = lightning.COLLECTOR if collector else lightning.ROD
    assert p.planned_mw >= mw and p.planet == "fulgora"
    assert p.counts == {"substation": p.copies, attractor: p.copies, "accumulator": 79 * p.copies}
    assert len(_networks([e for e in p.variant.entities if e.role == "pole"])) == 1


@pytest.mark.parametrize("collector", [False, True])
def test_every_thing_is_within_reach_of_an_attractor_and_a_substation(collector):
    p = lightning.build(20, collector)
    range_ = 25 if collector else 15
    centres = [(e.x + e.width / 2, e.y + e.height / 2) for e in p.variant.entities if e.name.startswith("lightning")]
    subs = [e for e in p.variant.entities if e.name == "substation"]
    assert pole_reach(subs[0])[1] >= lightning.SIDE
    for e in p.variant.entities:
        corners = [(x, y) for x in (e.x, e.x2) for y in (e.y, e.y2)]
        assert any(all(math.dist(c, a) <= range_ for c in corners) for a in centres), e
        assert any(abs(e.x + e.width / 2 - s.x - 1) < 9 + e.width / 2 and abs(e.y + e.height / 2 - s.y - 1) < 9 + e.height / 2 for s in subs), e


def test_small_wish_still_gets_four_tiles_and_a_string():
    p = lightning.build(1)
    assert p.copies == 4
    assert blueprint_of(p).startswith("0")


@pytest.mark.parametrize("mw", [0.5, 201, float("nan")])
def test_out_of_range(mw):
    with pytest.raises(PlantError):
        lightning.build(mw)
