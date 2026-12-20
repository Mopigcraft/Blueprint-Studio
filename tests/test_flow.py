"""Every ingredient must physically reach every machine."""

from __future__ import annotations

import pytest

from bp_studio.flow import check_flow
from bp_studio.models import BeaconStrategy, Direction21, PlacedEntity, StudioConfig
from bp_studio.rows_engine import _build_variant_from_params


def _cable_line(gap: bool) -> list[PlacedEntity]:
    belts = [
        PlacedEntity(name="transport-belt", x=x, y=0, direction=Direction21.EAST, role="in_belt")
        for x in range(4)
        if not (gap and x == 1)
    ]
    # Inserters point towards the pickup side
    inserter = PlacedEntity(name="fast-inserter", x=3, y=1, direction=Direction21.NORTH, role="inserter")
    machine = PlacedEntity(name="assembling-machine-3", x=2, y=2, width=3, height=3, recipe="copper-cable", role="primary")
    return [*belts, inserter, machine]


def test_flow_check_finds_a_gap_in_the_belt() -> None:
    entry = {"copper-plate": [(0, 0)]}
    assert check_flow(_cable_line(gap=False), entry) == (1.0, [])
    share, problems = check_flow(_cable_line(gap=True), entry)
    assert share == 0.0
    assert problems == ["1x copper-cable never receives copper-plate"]


# Two solids + one fluid: the second solid used to have no belt at all.
@pytest.mark.parametrize("recipe", ["battery", "explosives", "processing-unit", "concrete", "chemical-science-pack"])
def test_python_engine_feeds_every_ingredient(recipe: str) -> None:
    cfg = StudioConfig(target_recipe=recipe, target_items_per_sec=1.0)
    v, _ = _build_variant_from_params(
        cfg, BeaconStrategy.COMPACT, "compact_strip", False, 4, 0, 0, "p", "t", recipe, run_audit=False
    )
    assert v is not None
    assert v.flow_problems == []
    assert v.items_per_sec >= 0.97


def test_all_parallel_rows_deliver_their_product() -> None:
    # Only the last row of a stage used to be connected, so half of the engines filled up and stopped.
    cfg = StudioConfig(target_recipe="chemical-science-pack", target_items_per_sec=2.0)
    v, _ = _build_variant_from_params(
        cfg, BeaconStrategy.COMPACT, "compact_strip", False, 4, 0, 0, "p", "t", "rows", run_audit=False
    )
    assert v is not None
    assert next(s for s in v.stages if s.recipe_name == "engine-unit").parallel_rows >= 2
    assert v.flow_problems == []


def test_broken_layout_is_not_rated_as_working() -> None:
    # Four solids need a fourth belt, which the row layout does not have yet.
    cfg = StudioConfig(target_recipe="shotgun", target_items_per_sec=1.0)
    v, _ = _build_variant_from_params(
        cfg, BeaconStrategy.COMPACT, "compact_strip", False, 4, 0, 0, "p", "t", "shotgun"
    )
    assert v is not None and v.flow_problems
    assert v.items_per_sec == 0.0
    assert any(f.rule == "Item Flow" for f in v.audit.findings)


@pytest.mark.parametrize(("pickup_side", "share"), [(Direction21.NORTH, 0.0), (Direction21.WEST, 1.0)])
def test_tunnel_fed_from_the_side_takes_only_one_lane(pickup_side: Direction21, share: float) -> None:
    """An inserter fills one lane. When that is the lane the tunnel shuts out, the next machine starves."""

    def belt(name: str, x: int, y: int, d: Direction21, io: str | None = None) -> PlacedEntity:
        return PlacedEntity(name=name, x=x, y=y, direction=d, role="in_belt", io_type=io)

    dx, dy = (0, -1) if pickup_side == Direction21.NORTH else (-1, 0)
    made = PlacedEntity(name="foundry", x=10 + dx * 4 - 2 * (dx == 0), y=2 + dy * 6 + 2 - 2 * (dy == 0), width=5, height=5, recipe="casting-copper", role="primary")
    made = made.model_copy(update={"x": 8 if dy else 4, "y": -5 if dy else 0})
    entities = [
        made,
        PlacedEntity(name="fast-inserter", x=10 if dy else 9, y=0 if dy else 1, direction=pickup_side, role="inserter"),
        belt("transport-belt", 10, 1, Direction21.SOUTH),
        belt("transport-belt", 10, 2, Direction21.SOUTH),
        belt("underground-belt", 10, 3, Direction21.WEST, "input"),  # entered from the side
        belt("underground-belt", 7, 3, Direction21.WEST, "output") if dy else belt("underground-belt", 6, 3, Direction21.WEST, "output"),
    ]
    end = 7 if dy else 6
    entities = [e for e in entities if not (dx and e is made)]
    if dx:
        entities.append(made.model_copy(update={"y": -2}))
    entities += [
        PlacedEntity(name="fast-inserter", x=end, y=4, direction=Direction21.NORTH, role="inserter"),
        PlacedEntity(name="assembling-machine-3", x=end - 1, y=5, width=3, height=3, recipe="copper-cable", role="primary"),
    ]
    assert check_flow(entities, {}, allow_side_entry=True)[0] == share


def test_even_supply_sees_users_that_their_producers_cannot_reach() -> None:
    from bp_studio.flow import _max_flow, even_supply
    from bp_studio.oracle import _detect_io_ports

    # Two producers of 2/s each, four users of 1/s: all of it fits only when each producer reaches its two users
    assert _max_flow({0: 2.0, 1: 2.0}, {2: 1.0, 3: 1.0, 4: 1.0, 5: 1.0}, {0: {2, 3}, 1: {4, 5}}, set(), 0.0) == 4.0
    assert _max_flow({0: 2.0, 1: 2.0}, {2: 1.0, 3: 1.0, 4: 1.0, 5: 1.0}, {0: {2}, 1: {3, 4, 5}}, set(), 0.0) == 3.0
    # Measured on 1772 stored cells (4.9): no cell short in Factorio was uneven, so this is a tool, not a filter
    cfg = StudioConfig(target_recipe="chemical-science-pack", target_items_per_sec=2.0)
    v, _ = _build_variant_from_params(cfg, BeaconStrategy.COMPACT, "compact_strip", False, 4, 0, 0, "p", "t", "rows", run_audit=False)
    assert v is not None
    into, out = _detect_io_ports(v, cfg)
    entries: dict[str, list[tuple[int, int]]] = {}
    for p in into:
        entries.setdefault(p["name"], []).append((p["x"], p["y"]))
    assert even_supply(v.entities, entries, [(p["x"], p["y"]) for p in out])[0] >= 0.97


def test_inserter_share_sees_a_machine_with_too_few_arms() -> None:
    """Sulfuric acid takes five sulfur and one iron a second: one fast inserter brings 2.5 of the six (2026-12-16)."""
    from bp_studio.flow import inserter_share

    plant = PlacedEntity(name="chemical-plant", x=0, y=2, width=3, height=3, recipe="sulfuric-acid", role="primary")
    arm = PlacedEntity(name="fast-inserter", x=1, y=1, direction=Direction21.NORTH, role="inserter")  # picks above, drops into the plant
    need, speed = {"sulfuric-acid": 6.0}, {"fast-inserter": 2.5}
    assert inserter_share([plant, arm], need, speed) == pytest.approx(2.5 / 6.0)
    more = [arm.model_copy(update={"x": 0}), arm.model_copy(update={"x": 2})]
    assert inserter_share([plant, arm, *more], need, speed) == 1.0
    out = PlacedEntity(name="fast-inserter", x=1, y=5, direction=Direction21.NORTH, role="inserter")  # takes out of the plant
    assert inserter_share([plant, arm, out], need, speed) == pytest.approx(2.5 / 6.0)
