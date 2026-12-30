"""Intermediates made at the head of the corridor (feeders.py): logistic science in one cell, as people build it."""

from bp_studio.cell_store import works_with_one_lane
import bp_studio.cells as cells
from bp_studio.cells import _strip_layouts
from bp_studio.feeders import feeder_pieces, feeder_shape
from bp_studio.models import StudioConfig
from bp_studio.planner import solve_production_dag


def _cfg() -> StudioConfig:
    return StudioConfig.model_validate({
        "target_recipe": "logistic-science-pack", "target_items_per_sec": 1.5,
        "supply": {"planet_preset": "exact", "external_items": ["electronic-circuit", "iron-plate"]},
        "machines": {"assembling": "assembling-machine-2"}, "module_preset": "none", "beacon_strategy": "none",
        "belt_tier": "transport-belt", "inserter_tier": "fast-inserter",
    })


def test_logistic_science_fits_in_one_cell() -> None:
    cfg = _cfg()
    stages = solve_production_dag(cfg).stages
    assert feeder_shape(stages)
    pieces = feeder_pieces(stages, cfg)
    assert pieces and min(pieces[0].width, pieces[0].height) <= 13  # one row of machines on each side of a three-belt corridor
    machines = [e for e in pieces[0].entities if e.recipe]
    assert {e.recipe for e in machines} == {"logistic-science-pack", "inserter", "transport-belt", "iron-gear-wheel"}
    assert sum(e.recipe == "logistic-science-pack" for e in machines) == 12


def test_the_cell_is_fed_and_every_machine_gets_what_it_needs(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setattr(cells, "FEEDERS", True)  # whatever BP_STUDIO_FEEDERS says on this computer
    cfg = _cfg()
    found = _strip_layouts(cfg, cfg.beacon_strategy)
    assert found
    v = found[0]
    assert not v.flow_problems and v.items_per_sec >= 1.5 * 0.99
    assert works_with_one_lane(v, cfg)


def test_other_shapes_are_left_to_the_other_engines() -> None:
    cfg = _cfg().model_copy(update={"target_recipe": "electronic-circuit", "target_items_per_sec": 5.0})
    assert not feeder_shape(solve_production_dag(cfg).stages)  # two recipes: patterns.py


def test_helper_arms_sized_for_actual_side_demand() -> None:
    """When two sides share a helper stage unevenly (gears for belt vs two inserters), each helper gets arms for its real load."""
    from bp_studio import judge
    from bp_studio.module_search import whole_patterns

    cfg = StudioConfig.model_validate({
        "target_recipe": "logistic-science-pack", "target_items_per_sec": 1.0,
        "supply": {"planet_preset": "exact", "external_items": ["electronic-circuit", "iron-plate"]},
        "machines": {"assembling": "assembling-machine-2", "electronics": "assembling-machine-2", "metallurgy": "assembling-machine-2"}, "module_preset": "none", "beacon_strategy": "none",
        "belt_tier": "transport-belt", "inserter_tier": "inserter",
    })
    pieces = whole_patterns(cfg)
    assert pieces and pieces[0].area <= 260
    if judge.available():
        with judge.simulator_only(True):
            rep = judge.checker(lambda *a, **k: {})([pieces[0]], cfg, measure_ticks=10800, warmup=7200)
        assert rep["results"] and rep["results"][0]["real_items_per_sec"] >= 0.98


def test_a_fluid_product_gets_a_cell() -> None:
    """100 sulfuric acid a second is more than a belt carries, but it leaves through a pipe."""
    from bp_studio.cells import CellSearch, CellSpec

    cfg = StudioConfig.model_validate({
        "target_recipe": "sulfuric-acid", "target_items_per_sec": 100.0,
        "supply": {"planet_preset": "exact", "external_items": ["iron-plate", "sulfur", "water"]},
        "module_preset": "none", "beacon_strategy": "none", "belt_tier": "fast-transport-belt", "inserter_tier": "fast-inserter",
    })
    search = CellSearch(cfg, lay_out=lambda c, b: [], measure=lambda v, c: 0.0)  # no engine, no game: only the plan
    stage = search.stages["sulfuric-acid"]
    plan = search._plan(CellSpec("sulfuric-acid", stage.recipe.name, frozenset(), 100.0, 1, cfg.beacon_strategy))
    assert plan is not None
