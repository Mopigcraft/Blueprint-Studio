import math

import pytest

from bp_studio import fuel_refinery as fr
from bp_studio.catalog import BELTS
from bp_studio.power_plants import PlantError

SIZES = [(0.5, "transport-belt"), (1.7, "transport-belt"), (10.2, "transport-belt"), (15.0, "transport-belt"),
         (25.5, "fast-transport-belt"), (45.0, "express-transport-belt")]


def test_one_refinery_keeps_these_plants_busy():
    assert fr._made_per_refinery() == pytest.approx({"heavy-oil": 0.25, "light-oil": 0.9, "petroleum-gas": 0.55})


@pytest.mark.parametrize("per_sec, belt", SIZES)
def test_every_oil_has_plants_enough(per_sec: float, belt: str):
    f = fr.build(per_sec, belt)
    n = f.counts["oil-refinery"]
    assert n == math.ceil(per_sec / 1.7 - 1e-9)
    assert f.made >= per_sec - 1e-9
    plants = [e for e in f.variant.entities if e.name == "chemical-plant"]
    for oil, each in fr._made_per_refinery().items():
        assert sum(e.recipe == fr.CRAFTS[oil] for e in plants) >= n * each - 1e-9
    assert f.counts["fast-inserter"] == len(plants)
    assert {(q["way"], q["name"]) for q in f.ports} == {("in", "water"), ("in", "crude-oil"), ("out", "solid-fuel")}


@pytest.mark.parametrize("per_sec, belt", SIZES)
def test_oils_never_meet_in_a_pipe(per_sec: float, belt: str):
    """Plain pipes of two different fluids never stand side by side."""
    pipes = {(e.x, e.y): e.fluid_name for e in fr.build(per_sec, belt).variant.entities if e.name == "pipe"}
    for (x, y), fluid in pipes.items():
        for near in ((x + 1, y), (x, y + 1)):
            assert pipes.get(near, fluid) == fluid, (x, y, near)


@pytest.mark.parametrize("per_sec, belt", SIZES)
def test_the_blueprint_string_is_made(per_sec: float, belt: str):
    assert fr.blueprint_of(fr.build(per_sec, belt)).startswith("0")


@pytest.mark.parametrize("per_sec, belt", [(0, "transport-belt"), (math.nan, "transport-belt"), (BELTS["transport-belt"].items_per_sec + 1, "transport-belt"),
                                           (1.0, "no-belt"), (BELTS["turbo-transport-belt"].items_per_sec + 1, "turbo-transport-belt")])
def test_wrong_wishes_are_refused(per_sec: float, belt: str):
    with pytest.raises(PlantError):
        fr.build(per_sec, belt)
