"""Big factories are stacks of identical modules with inputs on the left and the product on the right."""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from bp_studio import __version__
from bp_studio.assemble import Assembler, CellLayout, Factory, factory_variant
from bp_studio.catalog import BELTS
from bp_studio.cell_store import CellStore
from bp_studio.exporter import panel_texts
from bp_studio.flow import check_flow
from bp_studio.layout import validate_factory_physical
from bp_studio.models import BeaconStrategy, BlueprintVariant, Direction21, PlacedEntity, StudioConfig
from bp_studio.modules import MAX_MODULE_MACHINES, arrange, choose_copies, clean, module_config, stack
from bp_studio.planner import solve_production_dag
from bp_studio.strips import strip_pieces

NONE = BeaconStrategy.NONE


def _module() -> tuple[StudioConfig, BlueprintVariant]:
    cfg = StudioConfig(target_recipe="battery", target_items_per_sec=0.4, beacon_strategy=NONE)
    cfg = cfg.model_copy(update={"supply": cfg.supply.model_copy(update={"planet_preset": "direct_only"})})
    dag = solve_production_dag(cfg, beacon_strategy_override=NONE)
    cell = CellLayout("battery", 1, strip_pieces(dag.stages[-1], cfg, NONE)[0], 0.4, dag.raw_inputs_per_sec, 0.4)
    found = Assembler([cell], cfg).solve(10.0, workers=4, seed=1, enough=1)
    assert found
    return cfg, factory_variant(found[0], [cell], [dag], cfg, "test")


def test_planner_has_no_hidden_machine_limit() -> None:
    cfg = StudioConfig(target_recipe="electronic-circuit", target_items_per_sec=240, beacon_strategy=NONE)
    for s in solve_production_dag(cfg, beacon_strategy_override=NONE).stages:
        assert s.machine_count >= s.exact_machines - 0.01


def test_small_factory_is_one_module_and_a_big_one_is_divided() -> None:
    small = StudioConfig(target_recipe="electronic-circuit", target_items_per_sec=1)
    assert choose_copies(small, (NONE,)) == 1
    big = StudioConfig(target_recipe="speed-module-3", target_items_per_sec=0.5)
    copies = choose_copies(big, (NONE,))
    stages = solve_production_dag(module_config(big, copies), beacon_strategy_override=NONE).stages
    assert copies > 1 and sum(s.machine_count for s in stages) <= MAX_MODULE_MACHINES


@pytest.mark.parametrize(("rate", "modules"), [(60, 1), (120, 2), (240, 4)])
def test_a_few_fast_machines_get_a_belt_each(rate: float, modules: int) -> None:
    """120 green circuits a second were one module of 12 machines: too much for a belt, so no block, and rows of 112 machines
    without modules took 3570 tiles. Two blocks take 798."""
    cfg = StudioConfig(target_recipe="electronic-circuit", target_items_per_sec=rate, belt_tier="turbo-transport-belt", inserter_tier="stack-inserter",
                       supply={"planet_preset": "exact", "external_items": ["iron-plate", "copper-plate"]})
    assert choose_copies(cfg, (NONE, BeaconStrategy.COMPACT)) == modules


def test_only_what_overflows_a_belt_inside_is_split_like_that() -> None:
    """Measured beside whole factories: these were smaller in one piece."""
    for recipe, takes in (("plastic-bar", ["coal", "petroleum-gas"]), ("firearm-magazine", ["iron-plate"]), ("inserter", ["iron-plate", "electronic-circuit"]), ("piercing-rounds-magazine", ["iron-plate", "copper-plate", "steel-plate"])):
        cfg = StudioConfig(target_recipe=recipe, target_items_per_sec=60, belt_tier="express-transport-belt", inserter_tier="bulk-inserter",
                           supply={"planet_preset": "exact", "external_items": takes})
        assert choose_copies(cfg, (NONE, BeaconStrategy.COMPACT)) == 1, recipe


def test_stack_works_as_a_whole() -> None:
    cfg, module = _module()
    v = stack(module, 3)
    assert v.copies == 3 and v.items_per_sec == round(module.items_per_sec * 3, 4)
    assert validate_factory_physical(v.entities)[0]
    signs = [e for e in v.entities if e.role == "signpost"]
    entries: dict[str, list[tuple[int, int]]] = {}
    for e in signs:
        if e.x == 0 and e.icon_name and e.icon_type == "item":
            entries.setdefault(e.icon_name, []).append((0, e.y + 1))
    assert check_flow(v.entities, entries, allow_side_entry=True) == (1.0, [])
    exits = [e for e in signs if e.icon_name == "battery"]
    assert len(exits) == 1 and exits[0].x == v.tile_width - 2  # one belt is enough for all three
    assert [(e.x, e.direction) for e in v.entities if e.role == "out_belt" and e.y == exits[0].y and e.x >= v.tile_width - 1] == [
        (v.tile_width - 1, Direction21.EAST)
    ]
    assert all(e.x == 0 for e in signs if e.icon_name != "battery")


def test_more_exits_only_when_one_belt_is_too_little() -> None:
    _, module = _module()
    for rate, copies, exits in ((0.4, 11, 1), (20.0, 3, 2), (20.0, 4, 2), (50.0, 2, 2)):
        v = stack(module.model_copy(update={"items_per_sec": rate}), copies)
        assert sum(e.role == "signpost" and e.icon_name == "battery" for e in v.entities) == exits, (rate, copies)
        assert validate_factory_physical(v.entities)[0]


def test_modules_share_their_inputs() -> None:
    cfg, module = _module()
    v = arrange(module, 3, cfg, 8.0, 4)
    assert v is not None and v.copies == 3
    assert validate_factory_physical(v.entities)[0]
    signs = [e.icon_name for e in v.entities if e.role == "signpost"]
    assert sorted(signs) == sorted({*module.raw_inputs_per_sec, "battery"})  # one entry of each, one exit
    assert v.items_per_sec == pytest.approx(3 * module.items_per_sec)


def test_cleaning_takes_away_a_beacon_that_reaches_nothing() -> None:
    cfg, module = _module()
    far = PlacedEntity(name="beacon", x=module.tile_width + 20, y=0, width=3, height=3, direction=Direction21.NORTH, role="beacon")
    tidy, gone = clean(module.model_copy(update={"entities": [*module.entities, far]}), cfg)
    assert gone >= 1 and far not in tidy.entities


def test_version_is_the_same_everywhere() -> None:
    project = (Path(__file__).parents[1] / "pyproject.toml").read_text(encoding="utf-8")
    assert f'version = "{__version__}"' in project


def test_cell_store_returns_what_was_saved(tmp_path: Path) -> None:
    cfg, module = _module()
    store = CellStore(tmp_path)
    assert store.load(cfg, NONE) is None
    store.save(cfg, NONE, [module], 0.41)
    known = store.load(cfg.model_copy(update={"cpu_workers": 3}), NONE)
    assert known is not None and known[0][0].entities == module.entities and known[1] == 0.41
    assert store.load(cfg.model_copy(update={"belt_tier": "transport-belt"}), NONE) is None


def test_built_in_bonus_counts_for_recipes_without_productivity_modules() -> None:
    # Measured in Factorio: three electromagnetic plants make 0.3 speed-module-2 per second, not 0.2
    cfg = StudioConfig(target_recipe="speed-module-2", target_items_per_sec=0.3, beacon_strategy=NONE)
    cfg.machines.electronics = "electromagnetic-plant"
    stage = solve_production_dag(cfg, beacon_strategy_override=NONE).stages[-1]
    assert stage.effective_productivity == 1.5 and not stage.recipe.allow_productivity


def test_byproducts_are_named_and_panels_tell_the_amounts() -> None:
    # Stone that nobody takes away stops the whole factory in the game
    cfg, module = _module()
    dag = solve_production_dag(cfg, beacon_strategy_override=NONE)
    cell = CellLayout("battery", 2, strip_pieces(dag.stages[-1], cfg, NONE)[0], 0.4, dag.raw_inputs_per_sec, 0.4, {"stone": 1.2})
    f = Factory(module.entities, module.tile_width, module.tile_height, 1.0, [], {})
    v = factory_variant(f, [cell], [dag], cfg, "test")
    assert v.byproducts_per_sec == {"stone": 2.4}
    texts = panel_texts(module)
    named = {e.icon_name: texts[id(e)] for e in module.entities if id(e) in texts}
    assert set(named) == {*dag.raw_inputs_per_sec, "battery"}
    assert named["battery"].startswith(f"{module.items_per_sec:.2g}/s = ")
    belt = BELTS[cfg.belt_tier].items_per_sec
    iron = dag.raw_inputs_per_sec["iron-plate"]
    assert named["iron-plate"].endswith(f"= {max(1, math.ceil(iron / belt * 100 - 0.05))}%")
    assert "%" not in named["sulfuric-acid"]


def test_the_loosest_puzzle_is_measured_too() -> None:
    """Tightened puzzles can lose speed in Factorio (green circuits 79/s instead of 92/s): the one before them goes along."""
    from bp_studio.module_search import to_measure

    found = list("abcdef")  # smallest first; "f" is the puzzle from before pulling together
    assert to_measure(found) == ["a", "b", "c", "f"]  # type: ignore[arg-type]
    assert to_measure(list("abc")) == ["a", "b", "c"]  # type: ignore[arg-type]


def test_small_shortfall_asks_for_a_few_more_machines() -> None:
    """Idea 99: 27.6/s of 28.5/s gets about 6% more machines, not a quarter (which added a whole module)."""
    from bp_studio.joining import more_for

    assert 1.03 <= more_for(27.6, 28.5) < 1.1
    assert more_for(10.0, 30.0) == 3.0
    assert more_for(20.0, 28.5) >= 1.25


def test_a_crowded_lane_gets_stack_inserters() -> None:
    """Both machines of a block may drop on one lane: with bulk inserters a yellow one held 7.5 circuits a second of 13.3 (game: 18.7 now)."""
    from bp_studio import simulator
    from bp_studio.catalog import research_of
    from bp_studio.vlsi_bridge import run_rust_vlsi

    cfg = StudioConfig(
        target_recipe="electronic-circuit", target_items_per_sec=13.34, supply={"planet_preset": "exact", "external_items": ["iron-plate", "copper-plate"]},
        belt_tier="transport-belt", inserter_tier="stack-inserter", cpu_workers=2,
    )
    v = run_rust_vlsi(cfg, BeaconStrategy.COMPACT, "optimize_space", 1500, 2)[0][0]
    spec = simulator.spec_of(v, cfg, research_of(cfg), 3600, 3600)
    assert simulator.rate_of(spec, simulator.run([spec])[0]) >= 13.34
