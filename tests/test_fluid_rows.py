"""Rows of plants that take a fluid, as people build batteries (fluid_rows.py)."""

from bp_studio.fluid_rows import fluid_row_pieces
from bp_studio.models import StudioConfig
from bp_studio.planner import solve_production_dag


def _battery(**more) -> tuple:
    cfg = StudioConfig(target_recipe="battery", target_items_per_sec=45.05, module_preset="max_prod_speed_beacons", beacon_strategy="auto",
                       belt_tier="express-transport-belt", inserter_tier="fast-inserter", research="space", **more)
    return fluid_row_pieces(solve_production_dag(cfg).stages, cfg), cfg


def test_batteries_with_beacons_fit_smaller_than_the_person():
    """Nilaus builds 45/s on 1380 tiles; two rows of plants with the acid between paired corners take 52 x 23 (1196 in Factorio: 44.87/s)."""
    pieces, _cfg = _battery()
    assert pieces
    best = pieces[0]
    assert best.width * best.height < 1380
    plants = [e for e in best.entities if e.role == "primary"]
    pipes = {(e.x, e.y) for e in best.entities if e.name == "pipe"}
    # Every plant has a pipe under one of the corners of its fluid side
    for m in plants:
        side = m.y + 3 if m.direction.value == 8 else m.y - 1
        assert (m.x, side) in pipes or (m.x + 2, side) in pipes


def test_no_rows_without_substations():
    """The arms beside the fluid are out of reach of poles in the arm row; without substations the shape is not offered."""
    pieces, _cfg = _battery(pole_type="medium-electric-pole")
    assert pieces == []
