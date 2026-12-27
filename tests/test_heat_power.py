"""Heating tower plants: every size stands without collisions, is one network, and gives the planned megawatts in the game."""

from __future__ import annotations

import pytest

from bp_studio.heat_power import build
from bp_studio.oracle import oracle_available
from bp_studio.power_plants import PlantError, blueprint_of
from test_power_plants import _check

TIMES = (36_000, 18_000, 24_000)  # ten minutes to heat up (the first 400 s with power from outside), then five measured


@pytest.mark.parametrize("mw", [40, 41, 80, 81, 120, 200, 320, 500])
def test_plant_of_any_size_stands_and_is_one_network(mw: float) -> None:
    p = build(mw, "solid-fuel")
    assert p.planned_mw >= mw
    _check(p)
    assert p.supplies()["solid-fuel"] == pytest.approx(p.counts["heating-tower"] * 16 / 12, abs=0.01)
    assert blueprint_of(p)


def test_what_cannot_be_fed_is_refused() -> None:
    with pytest.raises(PlantError):
        build(40, "spoilage", "turbo-transport-belt")  # 64/s
    with pytest.raises(PlantError):
        build(500, "coal")  # 28/s on a yellow belt
    assert build(500, "coal", "express-transport-belt")
    with pytest.raises(PlantError):
        build(10)


@pytest.mark.game
@pytest.mark.skipif(not oracle_available(), reason="needs Factorio")
def test_heating_plants_give_the_planned_power_in_factorio() -> None:
    from bp_studio.power_test import measure_plants

    report = measure_plants([build(40, "coal"), build(200, "solid-fuel")], times=TIMES)
    assert report["ok"], report["error"]
    for r in report["results"]:
        assert r["passed"], r
