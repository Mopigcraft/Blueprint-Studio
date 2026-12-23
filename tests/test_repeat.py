"""A piece that can be placed again and again has to fit to itself."""

import pytest

from bp_studio.catalog import RECIPES
from bp_studio.models import BlueprintVariant, Direction21, PlacedEntity, StudioConfig, SupplyChoices
from bp_studio.oracle import _detect_io_ports
from bp_studio.pieces import tiles_of
from bp_studio.planner import compute_stage_plan, solve_production_dag
from bp_studio.repeat import repeatable, side_by_side
from bp_studio.sessions import SimRequest, StudioSessionManager

E, N, S = Direction21.EAST, Direction21.NORTH, Direction21.SOUTH


def gears(rate: float = 2.0) -> BlueprintVariant:
    """One machine: plates come in on the left, gears leave on the right."""
    belt = "turbo-transport-belt"
    things = [
        *(PlacedEntity(name=belt, x=x, y=1, direction=E, role="in_belt") for x in range(4)),
        PlacedEntity(name="display-panel", x=0, y=0, role="signpost", icon_name="iron-plate"),
        PlacedEntity(name="fast-inserter", x=2, y=2, direction=N, role="inserter"),
        PlacedEntity(name="assembling-machine-3", x=1, y=3, width=3, height=3, recipe="iron-gear-wheel", role="primary"),
        PlacedEntity(name="medium-electric-pole", x=0, y=2, role="pole"),
        PlacedEntity(name="fast-inserter", x=2, y=6, direction=N, role="inserter"),
        *(PlacedEntity(name=belt, x=x, y=7, direction=E, role="out_belt") for x in range(2, 5)),
        PlacedEntity(name="display-panel", x=4, y=6, role="signpost", icon_name="iron-gear-wheel"),
    ]
    return BlueprintVariant(
        variant_id="gears", path_name="", path_tagline="", strategy_tag="a|cells|b", entities=things, tile_width=5, tile_height=8,
        occupied_tiles=30, items_per_sec=rate, power_mw=0.1, beacons_avg=0, max_belt_load_pct=10, raw_inputs_per_sec={"iron-plate": rate * 2},
    )


CFG = StudioConfig(target_recipe="iron-gear-wheel", target_items_per_sec=2.0, supply=SupplyChoices(planet_preset="direct_only"))


def test_piece_fits_to_itself() -> None:
    piece = repeatable(gears(), CFG)
    assert piece and piece.repeat
    row = side_by_side(piece, 4)
    tiles = [t for e in row.entities for t in tiles_of(e)]
    assert len(tiles) == len(set(tiles))
    into, out = _detect_io_ports(row, CFG)
    assert [p["name"] for p in into] == ["iron-plate"]
    assert [p["name"] for p in out] == ["iron-gear-wheel"]


def test_number_of_pieces_comes_from_the_fullest_belt() -> None:
    piece = repeatable(gears(8.0), CFG)  # plates: 16 of 60/s, gears: 8 of one lane with 30/s
    assert piece and piece.repeat
    assert piece.repeat.most == 3
    assert piece.repeat.shares == {"iron-plate": pytest.approx(16 / 60, abs=1e-3), "iron-gear-wheel": pytest.approx(8 / 30, abs=1e-3)}


def test_no_piece_when_one_is_already_too_much() -> None:
    assert repeatable(gears(40.0), CFG) is None


def test_speed_instead_of_productivity() -> None:
    cfg = StudioConfig(target_recipe="electronic-circuit", target_items_per_sec=20.0)
    fast = cfg.model_copy(update={"speed_recipes": ["copper-cable"]})
    plans = [{s.recipe.name: s for s in solve_production_dag(c).stages} for c in (cfg, fast)]
    assert plans[0]["copper-cable"].machine_module == "productivity-module-3"
    assert plans[1]["copper-cable"].machine_module == "speed-module-3"
    assert plans[1]["electronic-circuit"].machine_module == "productivity-module-3"
    assert plans[1]["copper-cable"].exact_machines < plans[0]["copper-cable"].exact_machines


def test_machines_that_cannot_be_fed_get_company() -> None:
    cfg = CFG.model_copy(update={"target_recipe": "fast-underground-belt", "target_items_per_sec": 15.0})  # 200 gears per second
    plan = compute_stage_plan(1, "fast-underground-belt", "fast-underground-belt", 15.0, cfg)
    assert plan.exact_machines < 1 < plan.machine_count


def test_unsupported_recipes_say_why() -> None:
    assert RECIPES["agricultural-science-pack"].problem == "spoils"
    assert RECIPES["casting-copper-cable"].main == "copper-cable"
    assert not RECIPES["electronic-circuit"].problem
    with pytest.raises(ValueError, match="not supported"):
        StudioSessionManager().start_simulation(SimRequest(config=CFG.model_copy(update={"target_recipe": "quantum-processor"})))
