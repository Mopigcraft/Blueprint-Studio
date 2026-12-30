"""Belts that come in carrying stacks: how much a belt holds, in the plan, the simulator and the game."""

from __future__ import annotations

import pytest

from bp_studio import simulator
from bp_studio.catalog import research_of, stack_in, with_loose
from bp_studio.cells import CellSpec, _strip_layouts, cell_config
from bp_studio.models import BeaconStrategy, StudioConfig
from bp_studio.oracle import oracle_available, verify_variants_in_factorio
from bp_studio.planner import solve_production_dag


def _gears(**more) -> StudioConfig:
    return StudioConfig(
        target_recipe="iron-gear-wheel", target_items_per_sec=7.0, supply={"planet_preset": "exact", "external_items": ["iron-plate"]},
        belt_tier="transport-belt", inserter_tier="stack-inserter", module_preset="none", beacon_strategy="none", **more,
    )


def test_only_what_comes_in_lies_in_stacks() -> None:
    cfg = _gears(stacked_inputs=True)
    assert stack_in(cfg, "iron-plate") == 4 and stack_in(_gears(), "iron-plate") == 1
    assert stack_in(cfg.model_copy(update={"inserter_tier": "bulk-inserter"}), "iron-plate") == 1  # they lay single things
    assert stack_in(cfg.model_copy(update=with_loose(cfg, ["iron-plate"])), "iron-plate") == 1
    assert with_loose(_gears(), ["iron-plate"]) == {}


def test_a_cell_gets_single_things_from_other_cells() -> None:
    whole = StudioConfig(
        target_recipe="electronic-circuit", target_items_per_sec=10, supply={"planet_preset": "exact", "external_items": ["iron-plate", "copper-plate"]},
        inserter_tier="stack-inserter", stacked_inputs=True,
    )
    own = cell_config(whole, CellSpec("electronic-circuit", "electronic-circuit", frozenset({"copper-cable"}), 10.0, 1, BeaconStrategy.NONE))
    assert stack_in(own, "iron-plate") == 4 and stack_in(own, "copper-cable") == 1


def test_the_plan_asks_for_fewer_belts() -> None:
    def belts(stacked: bool) -> int:
        cfg = _gears(stacked_inputs=stacked).model_copy(update={"target_items_per_sec": 60.0})
        return solve_production_dag(cfg).belt_loads[0].belts_needed

    assert belts(False) == 4 * belts(True) == 8


def _fast_row(cfg: StudioConfig):
    v = _strip_layouts(cfg, BeaconStrategy.NONE)[0]
    modules = [e.model_copy(update={"modules": {"speed-module-3": 4}}) if e.recipe else e for e in v.entities]
    return v.model_copy(update={"entities": modules})


def test_stacks_feed_faster_machines_in_the_simulator() -> None:
    made = []
    for stacked in (False, True):
        cfg = _gears(stacked_inputs=stacked)
        spec = simulator.spec_of(_fast_row(cfg), cfg, research_of(cfg), 3600, 3600)
        made.append(simulator.rate_of(spec, simulator.run([spec])[0]))
    assert made[0] < 7.6 and made[1] > 9.5  # one yellow belt of plates: 15 a second lying singly


@pytest.mark.skipif(not oracle_available(), reason="Factorio is not installed")
def test_stacks_feed_faster_machines_in_the_game() -> None:
    cfg = _gears(stacked_inputs=True)
    got = verify_variants_in_factorio([_fast_row(cfg)], cfg, measure_ticks=3600)
    assert got["results"][0]["real_items_per_sec"] > 9.5
