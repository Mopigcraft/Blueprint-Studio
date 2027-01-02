"""Heating tower plants: every size stands without collisions, is one network, and gives the planned megawatts in the game."""

from __future__ import annotations

import re

import pytest

from bp_studio.heat_power import COLD, SURPLUS, build, burn
from bp_studio.oracle import find_factorio_exe, oracle_available
from bp_studio.power_plants import PlantError, PlantRequest, blueprint_of
from test_power_plants import _check

TIMES = (36_000, 18_000, 24_000)  # ten minutes to heat up (the first 400 s with power from outside), then five measured


@pytest.mark.parametrize("mw", [40, 41, 80, 81, 120, 200, 320, 500])
def test_plant_of_any_size_stands_and_is_one_network(mw: float) -> None:
    p = build(mw, "solid-fuel")
    assert p.planned_mw >= mw
    _check(p)
    assert p.supplies()["solid-fuel"] == pytest.approx(p.counts["heating-tower"] * 16 / 12, abs=0.01)
    assert blueprint_of(p)


@pytest.mark.parametrize(("mw", "towers"), [(40, 1), (41, 2), (80, 2), (81, 3), (120, 3), (200, 5), (320, 8), (500, 13)])
def test_towers_come_one_by_one_so_the_power_grows_by_40_mw(mw: float, towers: int) -> None:
    p = build(mw, "solid-fuel")
    assert (p.counts["heating-tower"], p.planned_mw) == (towers, 40 * towers)
    assert p.counts["heat-exchanger"] * 10 == p.planned_mw
    assert p.counts["fast-inserter"] == 2 * towers


@pytest.mark.parametrize("mw", [40, 120, 200, 320])
def test_bought_fuel_is_added_only_while_a_tower_is_cold(mw: float) -> None:
    p = build(mw, "solid-fuel")
    towers = {(e.x, e.y) for e in p.variant.entities if e.name == "heating-tower"}
    arms = [e for e in p.variant.entities if e.name == "fast-inserter"]
    read = []
    for e in arms:
        assert e.condition and e.condition["below"] == COLD
        dx, dy = e.condition["tower"]
        at = (e.x + dx, e.y + dy)
        assert at in towers
        assert at[0] <= e.x < at[0] + 3 and (e.y == at[1] - 1 or e.y == at[1] + 3)  # its own tower
        read.append(at)
    assert sorted(read) == sorted(2 * list(towers))
    assert blueprint_of(p)


def test_what_cannot_be_fed_is_refused() -> None:
    with pytest.raises(PlantError):
        build(40, "spoilage", "turbo-transport-belt")  # 64/s
    with pytest.raises(PlantError):
        build(500, "coal")  # 28/s on a yellow belt
    assert build(500, "coal", "express-transport-belt")
    with pytest.raises(PlantError):
        build(10)


MIXES = [{"spoilage": 4}, {"spoilage": 14}, {"spoilage": 50}, {"yumako-seed": 7.2, "jellynut-seed": 7.2}, {n: 1.0 for n in SURPLUS}]


@pytest.mark.parametrize("mix", MIXES)
@pytest.mark.parametrize("mw", [0, 20, 100, 240])
def test_towers_for_a_surplus_stand_and_have_room_for_all_of_it(mix: dict[str, float], mw: float) -> None:
    p = burn(mix, bool(mw), mw)
    _check(p)
    fuel = sum(a * SURPLUS[n] for n, a in mix.items())
    assert p.planned_mw == pytest.approx(max(2.5 * fuel, mw), abs=0.01)
    arms = [e for e in p.variant.entities if e.name == "fast-inserter"]
    wired = [e for e in arms if e.condition]
    assert 16 * (len(arms) - len(wired)) / 2 >= fuel  # towers for the surplus alone burn it all
    assert 40 * len(wired) / 2 >= mw  # and those for bought fuel carry the plant alone
    assert {n: a for n, a in p.supplies().items() if n in mix} == pytest.approx(mix)
    assert len({q["x"] for q in p.ports if q["kind"] == "item"}) == 1  # the fuel comes from the left too
    assert blueprint_of(p)


def test_a_surplus_that_does_not_burn_or_fit_is_refused() -> None:
    for mix in ({}, {"bioflux": 2}, {"nutrients": 2}, {"spoilage": 1}, {"spoilage": 55}, {"jellynut": 10}, {"spoilage": -1}):
        with pytest.raises(PlantError):
            burn(mix)
    with pytest.raises(ValueError):
        PlantRequest(kind="heating", surplus={}).build()  # nothing chosen is not a plant for coal


def test_what_burns_is_what_the_game_says() -> None:
    """Bioflux has six megajoules too, but as food: a tower does not take it."""
    exe = find_factorio_exe()
    if exe is None:
        pytest.skip("needs the files of Factorio")
    text = (exe.parents[2] / "data" / "space-age" / "prototypes" / "item.lua").read_text(encoding="utf-8")
    for name, mj in SURPLUS.items():
        part = text[text.index(f'name = "{name}"'):]
        part = part[:part.find('\n    name = "', 10)]
        value = re.search(r'fuel_value = "([\d.]+)(k|M)J"', part)
        assert value and float(value[1]) / (1000 if value[2] == "k" else 1) == mj, name
        assert '"chemical"' in part, name


@pytest.mark.game
@pytest.mark.skipif(not oracle_available(), reason="needs Factorio")
def test_a_surplus_burns_whole_and_fuel_fills_the_gap_in_factorio() -> None:
    """Eight things mixed on one belt; then fuel on top of too little, and fuel alone when no surplus comes."""
    from bp_studio.power_test import measure_plants

    rest = {"spoilage": 20, "yumako-seed": 1, "jellynut-seed": 1, "yumako": 1, "jellynut": 1, "yumako-mash": 2, "jelly": 2, "pentapod-egg": 1}
    dry = burn({"spoilage": 10, "yumako-seed": 2}, True, 100)
    for q in dry.ports:
        if "mix" in q:
            q["mix"] = dict.fromkeys(q["mix"], 0.0)
    report = measure_plants([burn(rest), burn({"spoilage": 10, "yumako-seed": 2}, True, 100), dry])
    assert report["ok"], report["error"]
    for r in report["results"]:
        assert r["passed"], r
    some, all_of_it = (r["items"]["bought"] for r in report["results"][1:])
    assert some < 0.85 * all_of_it  # the surplus saves fuel


@pytest.mark.game
@pytest.mark.skipif(not oracle_available(), reason="needs Factorio")
def test_heating_plants_give_the_planned_power_in_factorio() -> None:
    from bp_studio.power_test import measure_plants

    report = measure_plants([build(40, "coal"), build(200, "solid-fuel")], times=TIMES)
    assert report["ok"], report["error"]
    for r in report["results"]:
        assert r["passed"], r


@pytest.mark.game
@pytest.mark.skipif(not oracle_available(), reason="needs Factorio")
def test_odd_and_even_towers_give_full_power_and_save_fuel_at_low_load_in_factorio() -> None:
    """3, 4 and 5 towers under full load; then 4 towers at a fifth of the load, next to the same ones that take fuel all the time."""
    from bp_studio.power_test import measure_plants

    report = measure_plants([build(120), build(160), build(200)], times=TIMES)
    assert report["ok"], report["error"]
    for r in report["results"]:
        assert r["passed"] and r["share"] >= 0.98, r
    new, old = build(160), build(160)
    for e in old.variant.entities:
        e.condition = None
    new.planned_mw = old.planned_mw = 32.0
    report = measure_plants([old, new], times=(72_000, 36_000, 24_000))
    assert report["ok"], report["error"]
    for r in report["results"]:
        assert r["passed"], r
    all_the_time, when_cold = (r["items"]["bought"] for r in report["results"])
    assert when_cold < 0.5 * all_the_time, (all_the_time, when_cold)
