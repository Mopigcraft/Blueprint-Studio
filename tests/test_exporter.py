"""Exported blueprints must carry their copper wires, because Factorio does not join poles of a pasted blueprint."""

from __future__ import annotations

from draftsman.utils import string_to_JSON

from bp_studio.exporter import export_blueprint_string, pole_wires
from bp_studio.models import BlueprintVariant, PlacedEntity, StudioConfig


def _pole(x: int, y: int = 0) -> PlacedEntity:
    return PlacedEntity(name="medium-electric-pole", x=x, y=y, role="pole")


def test_poles_in_reach_form_one_grid_without_spare_wires() -> None:
    assert len(pole_wires([_pole(0), _pole(5), _pole(10), _pole(5, 5)])) == 3
    assert pole_wires([_pole(0), _pole(30)]) == []


def test_wires_are_in_the_blueprint_string() -> None:
    v = BlueprintVariant(
        variant_id="t", path_name="t", path_tagline="", strategy_tag="", entities=[_pole(0), _pole(6)], tile_width=7, tile_height=1,
        occupied_tiles=2, items_per_sec=1.0, power_mw=0.0, beacons_avg=0.0, max_belt_load_pct=0.0,
    )
    assert len(string_to_JSON(export_blueprint_string(v, StudioConfig()))["blueprint"]["wires"]) == 1
