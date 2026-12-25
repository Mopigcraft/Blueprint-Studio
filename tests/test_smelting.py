"""Rows of furnaces: their shape, where the fuel runs, and that copies of one row fit under each other."""

import importlib.util
from pathlib import Path

import pytest

from bp_studio import judge
from bp_studio.auditor import audit_variant
from bp_studio.flow import check_flow
from bp_studio.models import Direction21, MachinePreferences, StudioConfig
from bp_studio.oracle import oracle_available
from bp_studio.pieces import tiles_of
from bp_studio.smelting import FUEL_X, FURNACES, RECIPES, full_row, preview, rows_for, split_into_rows, stacked


def early(recipe: str = "iron-plate", **more: object) -> StudioConfig:
    return StudioConfig(**{"target_recipe": recipe, "belt_tier": "transport-belt", "inserter_tier": "inserter", "pole_type": "small-electric-pole",
                           "module_preset": "none", "beacon_strategy": "none", **more})


@pytest.mark.parametrize("furnace, count, coal", [("stone-furnace", 24, 0.54), ("steel-furnace", 12, 0.27)])
def test_a_yellow_row_has_the_furnaces_of_one_lane_of_ore(furnace, count, coal):
    row = full_row("iron-plate", furnace, early())
    assert (row.furnaces, row.per_sec, row.ore_per_sec) == (count, 7.5, 7.5)
    assert row.fuel_per_sec == pytest.approx(coal)


@pytest.mark.parametrize("pole", ["small-electric-pole", "medium-electric-pole", "substation"])
@pytest.mark.parametrize("rows", [1, 5])
def test_the_fuel_runs_straight_from_the_top_edge_to_the_bottom_edge(pole, rows):
    cfg = early(pole_type=pole)
    v = stacked(full_row("iron-plate", "stone-furnace", cfg), rows, cfg)
    at = {t: e for e in v.entities for t in tiles_of(e)}
    assert len(at) == sum(e.width * e.height for e in v.entities)  # nothing on top of each other
    assert v.tile_height == rows * 8
    assert all(at[FUEL_X, y].direction == Direction21.SOUTH for y in range(v.tile_height))
    assert at[FUEL_X, 0].name == at[FUEL_X, v.tile_height - 1].name == "transport-belt"  # a plain belt at both ends: they join
    assert judge.powered(v)


def test_ore_and_fuel_keep_to_their_own_lanes():
    cfg = early()
    v = stacked(full_row("iron-plate", "stone-furnace", cfg), 1, cfg)
    mixed: set[frozenset[str]] = set()
    share, problems = check_flow(v.entities, {"iron-ore": [(0, 4)], "coal": [(FUEL_X, 0)]}, mixed=mixed)
    assert (share, problems, mixed) == (1.0, [], set())


def test_rows_are_always_full():
    assert split_into_rows(10, 7.5) == (2, 7.5)
    assert split_into_rows(15, 7.5) == (2, 7.5)
    assert split_into_rows(0.1, 7.5) == (1, 7.5)


def test_the_copies_of_a_layout_are_the_same_row():
    cfg = early(target_items_per_sec=30, machines=MachinePreferences(furnace="steel-furnace"))
    v = rows_for(cfg)
    one = stacked(full_row("iron-plate", "steel-furnace", cfg), 1, cfg)
    place = lambda e, k=0: (e.name, e.x, e.y + 8 * k, e.direction, e.recipe, e.io_type)  # noqa: E731
    assert v.copies == 4 and {place(e) for e in v.entities} == {place(e, k) for e in one.entities for k in range(4)}


def test_more_rows_than_one_belt_of_fuel_can_feed_are_refused():
    cfg = early(target_items_per_sec=210, machines=MachinePreferences(furnace="stone-furnace"))
    with pytest.raises(ValueError, match="One belt of fuel feeds 27 rows"):
        rows_for(cfg)


def test_only_a_product_of_a_furnace_gets_the_choice():
    stone = MachinePreferences(furnace="stone-furnace")
    assert preview("electronic-circuit", stone) == {"furnaces": []}
    assert preview("steel-plate", stone)["preview_external_inputs"] == ["coal", "iron-plate"]
    assert "preview_external_inputs" not in preview("steel-plate", MachinePreferences())
    assert rows_for(early(module_preset="max_prod_speed_beacons")) is None  # electric with modules: the search makes it


def test_electric_rows_are_no_answer_when_the_plates_for_steel_are_made_inside():
    assert rows_for(early("steel-plate")) is not None
    assert rows_for(early("steel-plate", supply={"planet_preset": "nauvis_raw_ores"})) is None


def test_no_tips_about_modules_for_furnaces_that_burn_coal():
    cfg = early(machines=MachinePreferences(furnace="stone-furnace"), module_preset="max_prod_speed_beacons")
    codes = {f.say.code for f in audit_variant(rows_for(cfg), cfg).findings if f.say}
    assert not codes & {"no_modules", "slots_empty", "beacon_tip"}


@pytest.mark.skipif(not judge.available(), reason="the simulator is not built")
@pytest.mark.parametrize("belt, arm", [("transport-belt", "inserter"), ("fast-transport-belt", "bulk-inserter"), ("turbo-transport-belt", "stack-inserter")])
def test_every_recipe_in_every_furnace_makes_its_plan_in_the_simulator(belt, arm):
    slow = []
    for recipe in RECIPES:
        cfg = early(recipe, belt_tier=belt, inserter_tier=arm)
        rows = [stacked(full_row(recipe, f, cfg), 1, cfg) for f in FURNACES]
        assert all(map(judge.powered, rows))
        slow += [(recipe, f, v.items_per_sec, r) for f, v, r in zip(FURNACES, rows, judge.rates(rows, cfg, 7_200, 20_000, threads=3)) if r is None or r < v.items_per_sec * 0.97]
    assert not slow


@pytest.mark.skipif(not judge.available(), reason="the simulator is not built")
def test_every_row_makes_its_plan_in_the_simulator():
    cfg = early()
    row = full_row("iron-plate", "stone-furnace", cfg)
    for v, made in zip(vs := [stacked(row, n, cfg) for n in (1, 5)], judge.rates(vs, cfg, 7_200, 20_000, threads=2)):
        assert made is not None and made >= v.items_per_sec * 0.97


@pytest.mark.skipif(not oracle_available(), reason="Factorio is not installed")
def test_five_pasted_copies_work_in_the_game_and_come_back_after_a_cut():
    spec = importlib.util.spec_from_file_location("smelting_check", Path(__file__).parents[1] / "tools" / "smelting_check.py")
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    one = tool.check("iron-plate", "stone-furnace", early(), [5])["results"][0]
    assert (one["failed"], one["grids"], one["wrong"] or {}) == (0, 1, {})
    phases = {p["phase"]: p for p in one["phases"]}
    assert phases["no fuel"]["working"] == phases["no ore"]["working"] == 0
    for name in ("cold start", "fuel is back", "ore is back"):
        assert min(phases[name]["rows"]) >= 7.5 * 0.97
