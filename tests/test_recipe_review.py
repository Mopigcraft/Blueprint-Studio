"""Faults that the review of all recipes found (2026-12-23), each as its smallest case."""

from __future__ import annotations

import pytest

from bp_studio.cells import CellSearch
from bp_studio.flow import check_flow, in_and_out
from bp_studio.models import Direction21, PlacedEntity, StudioConfig
from bp_studio.modules import uncrowded
from bp_studio.planner import settled, solve_production_dag

EAST, NORTH = Direction21.EAST, Direction21.NORTH


@pytest.mark.parametrize("recipe", ["nutrients-from-bioflux", "nutrients-from-yumako-mash"])
def test_chambers_that_make_what_they_burn_do_not_send_the_search_in_circles(recipe: str) -> None:
    search = CellSearch(StudioConfig(target_recipe=recipe, target_items_per_sec=5.0), lay_out=lambda *_: [])
    assert "nutrients" not in search._arriving("nutrients", frozenset())


def test_a_trickle_is_not_rounded_to_nothing() -> None:
    """At 0.01/s most stages came out as 0.0 machines: division by zero, or no belt out for the stone."""
    dag = solve_production_dag(StudioConfig(target_recipe="bulk-inserter", target_items_per_sec=0.01, supply={"planet_preset": "vulcanus_raw_planet"}))
    assert all(s.exact_machines > 0 and s.required_per_sec > 0 for s in dag.stages)
    assert all(r > 0 for r in (*dag.raw_inputs_per_sec.values(), *dag.byproducts_per_sec.values()))


def _foundry() -> list[PlacedEntity]:
    """A foundry that throws its stone on a belt going out."""
    return [
        PlacedEntity(name="foundry", x=0, y=2, width=5, height=5, direction=NORTH, role="primary", recipe="molten-iron-from-lava"),
        PlacedEntity(name="transport-belt", x=0, y=8, direction=EAST, role="in_belt"),
        PlacedEntity(name="inserter", x=0, y=7, direction=Direction21.SOUTH, role="inserter"),
        PlacedEntity(name="inserter", x=2, y=1, direction=Direction21.SOUTH, role="inserter"),
        *(PlacedEntity(name="transport-belt", x=x, y=0, direction=EAST, role="out_belt") for x in range(2, 6)),
        PlacedEntity(name="assembling-machine-3", x=10, y=2, width=3, height=3, role="primary", recipe="stone-furnace"),
        PlacedEntity(name="inserter", x=11, y=1, direction=NORTH, role="inserter"),
        PlacedEntity(name="transport-belt", x=11, y=0, direction=EAST, role="in_belt"),
    ]


def test_stone_may_leave_while_others_get_theirs_from_outside() -> None:
    """Every puzzle of a factory with lava and stone was thrown away: "has an output that leads nowhere"."""
    entries = {"calcite": [(0, 8)], "stone": [(11, 0)]}
    without = check_flow(_foundry(), entries)[1]
    assert not [p for p in check_flow(_foundry(), entries, leaves={"stone": [(5, 0)]})[1] if "nowhere" in p]
    assert [p for p in without if "nowhere" in p]


def test_brought_and_left_over_stone_on_one_belt_is_refused() -> None:
    assert in_and_out({"stone": 20.0, "calcite": 0.3}, {"stone": 5.5}, _foundry())
    assert not in_and_out({"calcite": 0.3}, {"stone": 5.5}, _foundry())
    assert not in_and_out({"nutrients": 1.0}, {"nutrients": 1.0}, _foundry())


@pytest.mark.parametrize(("second", "rounds"), [(11.85, 1), (13.0, 2)])
def test_more_machines_are_not_tried_again_when_they_did_not_help(monkeypatch: pytest.MonkeyPatch, second: float, rounds: int) -> None:
    """Boilers at 15/s: a full stone belt held them back, and every round of more machines took minutes for the same 11.85/s."""
    from bp_studio.models import BlueprintVariant
    from bp_studio.search_state import ContinuousSimJob, SimRequest
    from bp_studio.sessions import StudioSessionManager

    def made(rate: float) -> BlueprintVariant:
        return BlueprintVariant(
            variant_id="a", path_name="", path_tagline="", strategy_tag="", entities=[], tile_width=1, tile_height=1, occupied_tiles=1,
            items_per_sec=15.0, power_mw=0.0, beacons_avg=0.0, max_belt_load_pct=0.0, redundant_poles_pruned=0, stages=[],
            raw_inputs_per_sec={}, byproducts_per_sec={}, belt_loads=[], real_items_per_sec=rate,
        )

    cfg = StudioConfig(target_recipe="boiler", target_items_per_sec=15.0)
    sim = ContinuousSimJob("t", SimRequest(config=cfg))
    sim.variants = [made(11.85)]
    runs: list[ContinuousSimJob] = []

    def search(child: ContinuousSimJob) -> None:
        runs.append(child)
        child.variants = [made(second)]

    manager = StudioSessionManager()
    monkeypatch.setattr(manager, "_run_continuous_sim", search)
    monkeypatch.setattr("bp_studio.judge.alone", lambda: False)
    monkeypatch.setattr("bp_studio.joining.uncrowded", lambda _: 1)
    manager._more_machines(sim, cfg)
    assert len(runs) == rounds
    assert all(r.least_copies == 1 and r.req.config.headroom > cfg.headroom for r in runs)

    monkeypatch.setattr("bp_studio.joining.uncrowded", lambda _: 2)
    sim.variants, second = [made(11.85)], 15.5
    runs.clear()
    manager._more_machines(sim, cfg)
    assert [r.least_copies for r in runs] == [2] and runs[0].req.config.headroom == cfg.headroom
    assert sim.variants[0].variant_id == "a 2 modules"


def test_a_round_that_added_no_machine_does_not_end_the_tries(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ammonia from its solution, 26.8/s of 30: 1.2 times three machines were still three, and the search gave up."""
    from bp_studio.models import BlueprintVariant
    from bp_studio.search_state import ContinuousSimJob, SimRequest
    from bp_studio.sessions import StudioSessionManager

    def made(rate: float) -> BlueprintVariant:
        return BlueprintVariant(
            variant_id="a", path_name="", path_tagline="", strategy_tag="", entities=[], tile_width=1, tile_height=1, occupied_tiles=1,
            items_per_sec=30.0, power_mw=0.0, beacons_avg=0.0, max_belt_load_pct=0.0, redundant_poles_pruned=0, stages=[],
            raw_inputs_per_sec={}, byproducts_per_sec={}, belt_loads=[], real_items_per_sec=rate,
        )

    cfg = StudioConfig(target_recipe="ammoniacal-solution-separation", target_items_per_sec=30.0, module_preset="midgame_tier2")
    sim = ContinuousSimJob("t", SimRequest(config=cfg))
    sim.variants = [made(26.79)]
    counts: list[int] = []

    def search(child: ContinuousSimJob) -> None:
        counts.append(sum(s.machine_count for s in solve_production_dag(child.req.config).stages))
        child.variants = [made(26.79 if counts[-1] == 3 else 35.0)]

    manager = StudioSessionManager()
    monkeypatch.setattr(manager, "_run_continuous_sim", search)
    monkeypatch.setattr("bp_studio.judge.alone", lambda: False)
    manager._more_machines(sim, cfg)
    assert counts == [3, 4] and sim.variants[0].real_items_per_sec == 35.0


def test_a_belt_filled_by_many_machines_is_planned_only_three_quarters_full() -> None:
    def modules(recipe: str, rate: float) -> int:
        return uncrowded(StudioConfig(target_recipe=recipe, target_items_per_sec=rate, module_preset="midgame_tier2"))

    assert modules("boiler", 15.0) == 2  # 60 pipes a second
    assert modules("steam-turbine", 1.0) == 2  # 50 gears and 50 pipes
    assert modules("boiler", 5.0) == 1


@pytest.mark.parametrize(("recipe", "outside"), [("coal-synthesis", {"carbon", "heavy-oil"}), ("sulfuric-acid", {"water", "heavy-oil"})])
def test_what_is_made_from_the_product_comes_from_outside(recipe: str, outside: set[str]) -> None:
    """Coal was made from carbon, and that carbon from coal that nobody brought: no factory was ever found."""
    cfg = settled(StudioConfig(target_recipe=recipe, target_items_per_sec=2.0, supply={"planet_preset": "vulcanus_raw_planet"}))
    dag = solve_production_dag(cfg)
    product = dag.stages[-1].item_name
    assert outside <= dag.raw_inputs_per_sec.keys()
    assert not [s.recipe.name for s in dag.stages if any(i[0] == product for i in s.recipe.ingredients)]
    search = CellSearch(cfg, lay_out=lambda *_: [])
    for item in search.inner_items:  # every part of it keeps to that too
        cell = search._best_cell(item, frozenset(search.inner_items))
        assert cell is not None and product not in cell.dag.raw_inputs_per_sec, item
