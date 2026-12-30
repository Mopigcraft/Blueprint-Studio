"""One row over one row of beacons: low density structure next to the utility science it goes into."""

import pytest

from bp_studio.balance import flows
from bp_studio.beacons import share
from bp_studio.cells import _fed, has_ports
from bp_studio.cell_store import works_with_one_lane
from bp_studio.layout import validate_factory_physical
from bp_studio.models import ModulePreset, StudioConfig
from bp_studio.pair_beacons import beacon_pair_pieces
from bp_studio.planner import solve_production_dag

# The most tiles each may take; found by hand: 12-15 tiles wide at 0.5/s, one LDS and utility more for every step
CASES = [
    (ModulePreset.MAX_PROD_SPEED_BEACONS, 0.5, 144),
    (ModulePreset.MAX_PROD_SPEED_BEACONS, 1.0, 180),
    (ModulePreset.MAX_PROD_SPEED_BEACONS, 2.0, 288),
    (ModulePreset.MIDGAME_TIER2, 1.0, 288),
]


def utility(preset: ModulePreset, rate: float) -> StudioConfig:
    cfg = StudioConfig(target_recipe="utility-science-pack", target_items_per_sec=rate, module_preset=preset)
    return cfg.model_copy(update={"supply": cfg.supply.model_copy(update={"external_items": ["processing-unit", "flying-robot-frame"]})})


@pytest.mark.parametrize(("preset", "rate", "tiles"), CASES)
def test_the_pair_is_small_and_complete(preset: ModulePreset, rate: float, tiles: int) -> None:
    cfg = utility(preset, rate)
    dag = solve_production_dag(cfg)
    [piece] = beacon_pair_pieces(dag.stages, cfg)
    assert piece.width * piece.height <= tiles
    assert share(piece.entities, dag.stages, cfg) >= 1.0 and not any(f.users_too_many for f in flows(piece.entities, cfg))
    assert validate_factory_physical(piece.entities)[0]
    fed = _fed(piece, dag, cfg)
    assert fed and not fed.flow_problems and fed.items_per_sec >= rate
    assert works_with_one_lane(fed, cfg) and has_ports(fed, cfg, dag)


def test_the_same_settings_give_the_same_piece() -> None:
    cfg = utility(ModulePreset.MAX_PROD_SPEED_BEACONS, 1.0)
    stages = solve_production_dag(cfg).stages
    one, two = beacon_pair_pieces(stages, cfg)[0], beacon_pair_pieces(stages, cfg)[0]
    assert sorted((e.name, e.x, e.y, e.direction.value) for e in one.entities if e.role != "pole") == sorted(
        (e.name, e.x, e.y, e.direction.value) for e in two.entities if e.role != "pole"
    )


def test_one_input_helper_and_space_age_machines() -> None:
    """1-input helper with 2 other consumer inputs (red circuits) fits both 3x3 assemblers and 4x4 EM plants."""
    for machines, belt, rate, limit in (
        ({"assembling": "assembling-machine-3", "electronics": "assembling-machine-3", "metallurgy": "assembling-machine-3"}, "express-transport-belt", 5.0, 260),
        ({"electronics": "electromagnetic-plant", "metallurgy": "foundry"}, "turbo-transport-belt", 10.0, 300),
    ):
        cfg = StudioConfig.model_validate({
            "target_recipe": "advanced-circuit", "target_items_per_sec": rate,
            "supply": {"planet_preset": "exact", "external_items": ["copper-plate", "electronic-circuit", "plastic-bar"]},
            "machines": machines, "module_preset": "max_prod_speed_beacons", "beacon_strategy": "auto",
            "belt_tier": belt, "inserter_tier": "bulk-inserter",
        })
        dag = solve_production_dag(cfg)
        [piece] = beacon_pair_pieces(dag.stages, cfg, joined=False)
        assert piece.width * piece.height <= limit
        assert share(piece.entities, dag.stages, cfg) >= 1.0 and not any(f.users_too_many for f in flows(piece.entities, cfg))
        assert validate_factory_physical(piece.entities)[0]
        # Also works in joined mode for cell puzzles
        [joined_piece] = beacon_pair_pieces(dag.stages, cfg, joined=True)
        fed = _fed(joined_piece, dag, cfg)
        assert fed and not fed.flow_problems and works_with_one_lane(fed, cfg) and has_ports(fed, cfg, dag)


def test_beacon_chain_four_stage_chemical_science() -> None:
    """4-stage beaconed chain (gears + pipes -> engines -> chemical science) fits one row over one beacon row."""
    from bp_studio import judge
    from bp_studio.module_search import whole_patterns
    from bp_studio.pair_beacons import beacon_chain_pieces

    cfg = StudioConfig.model_validate({
        "target_recipe": "chemical-science-pack", "target_items_per_sec": 1.0,
        "supply": {"planet_preset": "exact", "external_items": ["advanced-circuit", "iron-plate", "steel-plate", "sulfur"]},
        "machines": {"assembling": "assembling-machine-3", "metallurgy": "assembling-machine-3"},
        "module_preset": "max_prod_speed_beacons", "beacon_strategy": "auto",
        "belt_tier": "express-transport-belt", "inserter_tier": "bulk-inserter",
    })
    dag = solve_production_dag(cfg)
    [piece] = beacon_chain_pieces(dag.stages, cfg)
    assert piece.width * piece.height <= 250
    assert share(piece.entities, dag.stages, cfg) >= 1.0 and not any(f.users_too_many for f in flows(piece.entities, cfg))
    assert validate_factory_physical(piece.entities)[0]
    wp = whole_patterns(cfg)
    assert wp and wp[0].area <= 250
    if judge.available():
        with judge.simulator_only(True):
            rep = judge.checker(lambda *a, **k: {})([wp[0]], cfg, measure_ticks=10800, warmup=7200)
        assert rep["results"] and rep["results"][0]["real_items_per_sec"] >= 0.98


def test_other_shapes_of_recipes_get_nothing() -> None:
    cfg = StudioConfig(target_recipe="electronic-circuit", target_items_per_sec=4.0, module_preset=ModulePreset.MAX_PROD_SPEED_BEACONS)
    assert not beacon_pair_pieces(solve_production_dag(cfg).stages, cfg)
