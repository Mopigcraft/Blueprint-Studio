"""Splitters with a filter and priorities: the same meaning in the check, the blueprint and the simulator."""

import pytest

from bp_studio.flow import check_flow
from bp_studio.models import Direction21, PlacedEntity

BELT, SPLIT = "transport-belt", "splitter"


def _row(direction: Direction21, side: str) -> tuple[list[PlacedEntity], dict]:
    """One belt into a splitter with a filter for coal; behind each half stands a furnace-like user of its own."""
    e = [PlacedEntity(name=BELT, x=0, y=0, direction=Direction21.EAST, role="in_belt"),
         PlacedEntity(name=SPLIT, x=1, y=0, width=1, height=2, direction=direction, role="in_belt", splitter={"output_priority": side, "filter": "coal"}),
         PlacedEntity(name=BELT, x=2, y=0, direction=Direction21.EAST, role="in_belt"),
         PlacedEntity(name=BELT, x=2, y=1, direction=Direction21.EAST, role="in_belt")]
    return e, {"coal": [(0, 0)], "stone": [(0, 0)]}


@pytest.mark.parametrize("side,coal_y", [("left", 0), ("right", 1)])
def test_a_filtered_item_leaves_on_its_side_only(side, coal_y):
    entities, entries = _row(Direction21.EAST, side)
    mixed: set = set()
    entities += [
        PlacedEntity(name="electric-furnace", x=4, y=coal_y * 6 - 4, width=3, height=3, recipe="stone-brick", role="primary"),
    ]
    check_flow(entities, entries, True, mixed=mixed)
    shares = {}
    for y in (0, 1):  # an arm takes from the belt behind each half and feeds a furnace that needs stone
        up = y == 0
        test = [*entities[:4],
                PlacedEntity(name="inserter", x=2, y=-1 if up else 2, direction=Direction21.SOUTH if up else Direction21.NORTH, role="inserter"),
                PlacedEntity(name="electric-furnace", x=1, y=-4 if up else 3, width=3, height=3, recipe="stone-brick", role="primary")]
        shares[y] = check_flow(test, entries, True)[0]
    assert shares[coal_y] == 0.0 and shares[1 - coal_y] == 1.0


def test_the_blueprint_keeps_priority_and_filter():
    from bp_studio.exporter import to_draftsman_blueprint
    from bp_studio.models import BlueprintVariant, StudioConfig

    entities, _ = _row(Direction21.EAST, "left")
    v = BlueprintVariant(variant_id="t", path_name="t", path_tagline="", strategy_tag="auto|bare|med|s4", entities=entities, tile_width=3, tile_height=2,
                         occupied_tiles=5, items_per_sec=1.0, power_mw=0.0, beacons_avg=0.0, max_belt_load_pct=0.0, stages=[], raw_inputs_per_sec={}, byproducts_per_sec={})
    d = to_draftsman_blueprint(v, StudioConfig(target_recipe="stone-brick", target_items_per_sec=1.0)).to_dict()["blueprint"]
    s = next(e for e in d["entities"] if e["name"] == SPLIT)
    assert s["direction"] == 4 and s["output_priority"] == "left" and s["filter"]["name"] == "coal"
