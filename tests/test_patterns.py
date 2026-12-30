"""Rows of machines around a shared corridor: everything connected, powered and in its place."""

import pytest

from bp_studio.assemble import Assembler, CellLayout, factory_variant
from bp_studio.cell_store import works_with_one_lane
from bp_studio.layout import validate_factory_physical
from bp_studio.models import BeaconStrategy, ModulePreset, StudioConfig
from bp_studio.beacons import share, thinned
from bp_studio.patterns import _ends, pattern_pieces, turned_pieces
from bp_studio.planner import solve_production_dag

CASES = [
    ("advanced-circuit", 1.0, ["electronic-circuit", "copper-cable", "plastic-bar"], BeaconStrategy.NONE),
    ("advanced-circuit", 2.0, ["electronic-circuit", "copper-cable", "plastic-bar"], BeaconStrategy.COMPACT),
    ("electronic-circuit", 4.0, ["copper-plate", "iron-plate"], BeaconStrategy.NONE),
    ("plastic-bar", 8.0, ["coal", "petroleum-gas"], BeaconStrategy.NONE),
]


@pytest.mark.parametrize(("recipe", "rate", "brought", "beacons"), CASES)
def test_patterns_work(recipe: str, rate: float, brought: list[str], beacons: BeaconStrategy) -> None:
    cfg = StudioConfig(target_recipe=recipe, target_items_per_sec=rate, module_preset=ModulePreset.MIDGAME_TIER2)
    cfg.machines.electronics = "assembling-machine-3"
    cfg = cfg.model_copy(update={"supply": cfg.supply.model_copy(update={"external_items": brought})})
    dag = solve_production_dag(cfg, beacon_strategy_override=beacons)
    pieces = pattern_pieces(dag.stages, cfg)
    assert pieces
    piece = pieces[0]
    assert sum(e.role == "primary" for e in piece.entities) <= sum(s.machine_count for s in dag.stages)
    assert share(piece.entities, dag.stages, cfg) >= 0.99
    assert validate_factory_physical(piece.entities)[0]
    cell = CellLayout(dag.stages[-1].item_name, 1, piece, rate, dag.raw_inputs_per_sec, rate, dag.byproducts_per_sec)
    found = Assembler([cell], cfg).solve(1.0, 2, enough=1)
    assert found and works_with_one_lane(factory_variant(found[0], [cell], [dag], cfg, "t"), cfg)


def test_machines_stand_in_straight_rows_with_the_same_inserters() -> None:
    recipe, rate, brought, beacons = CASES[0]
    cfg = StudioConfig(target_recipe=recipe, target_items_per_sec=rate, module_preset=ModulePreset.MIDGAME_TIER2)
    cfg.machines.electronics = "assembling-machine-3"
    cfg = cfg.model_copy(update={"supply": cfg.supply.model_copy(update={"external_items": brought})})
    piece = pattern_pieces(solve_production_dag(cfg, beacon_strategy_override=beacons).stages, cfg)[0]
    machines = [e for e in piece.entities if e.role == "primary"]
    assert len({m.y for m in machines}) == 2

    def arms(m) -> list[tuple[int, str]]:  # type: ignore[no-untyped-def]
        return sorted((e.x - m.x, e.name) for e in piece.entities if e.role == "inserter" and m.x <= e.x < m.x2 and e.y in (m.y - 1, m.y2))

    for y in {m.y for m in machines}:
        assert len({tuple(arms(m)) for m in machines if m.y == y}) == 1


def science() -> tuple[StudioConfig, list]:  # type: ignore[type-arg]
    cfg = StudioConfig(target_recipe="chemical-science-pack", target_items_per_sec=2.0, module_preset=ModulePreset.MIDGAME_TIER2)
    cfg = cfg.model_copy(update={"supply": cfg.supply.model_copy(update={"external_items": ["engine-unit", "advanced-circuit", "sulfur"]})})
    return cfg, solve_production_dag(cfg, beacon_strategy_override=BeaconStrategy.COMPACT).stages


def test_a_full_row_of_beacons_saves_a_machine() -> None:
    cfg, stages = science()
    piece = pattern_pieces(stages, cfg)[0]
    assert stages[0].machine_count == 9
    assert sum(e.role == "primary" for e in piece.entities) == 8
    assert share(piece.entities, stages, cfg) >= 1.0


def test_beacons_that_are_not_needed_are_left_out() -> None:
    cfg, stages = science()
    full = next(p for p in pattern_pieces(stages, cfg) if sum(e.role == "beacon" for e in p.entities) == 9)
    fewer = thinned(full.entities, stages, cfg)
    assert len(fewer) < len(full.entities)
    assert share(fewer, stages, cfg) >= 1.0


def test_turned_belts_keep_the_cell_but_change_its_ends() -> None:
    cfg, stages = science()
    ends = {_ends(p) for p in pattern_pieces(stages, cfg)[:3]}
    turned = turned_pieces(stages, cfg)
    assert turned and all(_ends(p) not in ends for p in turned)
    assert all(validate_factory_physical(p.entities)[0] for p in turned)


@pytest.mark.parametrize(
    ("recipe", "rate", "brought", "producer", "most"),
    [
        # Chemical science as people build it: engines hand straight to the science, steel, gears and pipes come on two belts
        ("chemical-science-pack", 0.75, ["advanced-circuit", "iron-gear-wheel", "pipe", "steel-plate", "sulfur"], "engine-unit", 500),
        # Robot frames need four things: two belts with two each, coming in from opposite ends
        ("utility-science-pack", 0.82, ["electric-engine-unit", "battery", "processing-unit", "low-density-structure", "electronic-circuit", "steel-plate"],
         "flying-robot-frame", 420),
    ],
)
def test_producers_with_more_ingredients_get_a_second_belt_reached_by_long_arms(recipe: str, rate: float, brought: list[str], producer: str, most: int) -> None:
    cfg = StudioConfig(target_recipe=recipe, target_items_per_sec=rate, module_preset=ModulePreset.NONE, beacon_strategy=BeaconStrategy.NONE)
    cfg.machines.assembling = "assembling-machine-2"
    cfg = cfg.model_copy(update={"supply": cfg.supply.model_copy(update={"planet_preset": "exact", "external_items": brought})})
    dag = solve_production_dag(cfg, beacon_strategy_override=BeaconStrategy.NONE)
    assert [s.item_name for s in dag.stages] == [producer, recipe]
    pieces = pattern_pieces(dag.stages, cfg)
    assert pieces
    piece = pieces[0]
    assert piece.width * piece.height <= most  # the people's whole factories: 525 and 702 tiles
    assert sum(e.name == "long-handed-inserter" for e in piece.entities) >= dag.stages[0].machine_count  # every producer reaches its far belt
    assert validate_factory_physical(piece.entities)[0]
    cell = CellLayout(dag.stages[-1].item_name, 1, piece, rate, dag.raw_inputs_per_sec, rate, dag.byproducts_per_sec)
    found = Assembler([cell], cfg).solve(1.0, 2, enough=1)
    assert found and works_with_one_lane(factory_variant(found[0], [cell], [dag], cfg, "t"), cfg)


def _cfg(recipe: str, rate: float, belt: str, external: list[str]):  # type: ignore[no-untyped-def]
    from bp_studio.models import StudioConfig

    return StudioConfig(
        target_recipe=recipe, target_items_per_sec=rate, supply={"planet_preset": "exact", "external_items": external},
        machines={"electronics": "assembling-machine-2", "assembling": "assembling-machine-2", "metallurgy": "foundry", "chemistry": "chemical-plant"},
        module_preset="none", beacon_strategy="none", belt_tier=belt, inserter_tier="fast-inserter",
    )


def test_twelve_green_circuits_in_one_cell_like_people() -> None:
    """Idea 83/93: 2 circuit makers under 3 cable makers (gaps of 1 and 2), 8 of them for 12/s, copper from both sides.
    Until 4.9.2 only 6/s fitted in one cell; in Factorio this cell makes 12.0/s."""
    from bp_studio.patterns import _spots, pattern_pieces
    from bp_studio.planner import solve_production_dag

    xs = _spots(4, 3, 3, 4.5)
    assert all(b - a >= 3 for a, b in zip(xs, xs[1:])) and {b - a for a, b in zip(xs, xs[1:])} == {4, 5}  # gaps of 1 and 2
    cfg = _cfg("electronic-circuit", 12.0, "transport-belt", ["copper-plate", "iron-plate"])
    pieces = pattern_pieces(solve_production_dag(cfg).stages, cfg)
    assert pieces and min(p.width * p.height for p in pieces) <= 400
    assert sum(q.item == "copper-plate" for q in pieces[0].inputs) == 2


def test_chemical_science_makes_gears_and_pipes_at_the_head() -> None:
    """Idea 100: gears and pipes stand next to the engines; every item keeps a lane of its own (0.75/s in Factorio)."""
    from bp_studio.patterns import helper_shape, pattern_pieces
    from bp_studio.planner import solve_production_dag

    cfg = _cfg("chemical-science-pack", 0.75, "fast-transport-belt", ["advanced-circuit", "iron-plate", "steel-plate", "sulfur"])
    stages = solve_production_dag(cfg).stages
    assert helper_shape(stages)
    pieces = pattern_pieces(stages, cfg)
    assert pieces
    recipes = {e.recipe for e in pieces[0].entities if e.role == "primary"}
    assert {"iron-gear-wheel", "pipe", "engine-unit", "chemical-science-pack"} <= recipes
    assert all(q.tile[0] == 0 for q in pieces[0].inputs if q.item in ("iron-plate", "steel-plate"))  # entries at the edge


def test_belt_count_ignores_fluids() -> None:
    """A fluid comes through a pipe: plastic 24/s takes 200/s of gas, more than a belt, and the cell is still fine
    (the first try of 4.10.0 dropped it and gave 8 small cells, 510 tiles instead of 276)."""
    from bp_studio.cells import _strip_layouts, enough_belts
    from bp_studio.planner import solve_production_dag

    cfg = _cfg("plastic-bar", 24.0, "fast-transport-belt", ["coal", "petroleum-gas"])
    vs = _strip_layouts(cfg, cfg.beacon_strategy)
    assert vs and all(enough_belts(v, cfg, solve_production_dag(cfg)) for v in vs)


def test_tower_rejects_rate_where_one_helper_is_too_slow() -> None:
    """`towers.py` previously checked `_fewer(s, 1).item_out_per_sec_each < s.required_per_sec`, which is always False."""
    from bp_studio.towers import tower_pieces

    cfg = _cfg(
        "utility-science-pack", 5.0, "express-transport-belt",
        ["iron-plate", "steel-plate", "electronic-circuit", "lubricant", "battery", "processing-unit", "low-density-structure"],
    )
    assert tower_pieces(solve_production_dag(cfg).stages, cfg) == []


def test_chain_checks_helper_capacity_and_sizes_arms_per_half() -> None:
    """`chains.py` has one helper per half, so each helper must cover half the rate and its arms are sized for half."""
    from bp_studio.chains import chain_pieces

    ok_cfg = _cfg("chemical-science-pack", 0.75, "fast-transport-belt", ["advanced-circuit", "iron-plate", "steel-plate", "sulfur"])
    assert chain_pieces(solve_production_dag(ok_cfg).stages, ok_cfg)
    too_fast = _cfg("chemical-science-pack", 2.0, "express-transport-belt", ["advanced-circuit", "iron-plate", "steel-plate", "sulfur"])
    assert chain_pieces(solve_production_dag(too_fast).stages, too_fast) == []
