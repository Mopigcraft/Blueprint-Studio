"""Byproducts that another cell uses: what is left over has to leave the factory, and nothing may share its lane."""

from __future__ import annotations

from bp_studio.assemble import Assembler, CellLayout, leftovers
from bp_studio.flow import check_flow
from bp_studio.models import Direction21, PlacedEntity, StudioConfig
from bp_studio.pieces import Piece, Port

EAST = Direction21.EAST


def _cell(item: str, needs: dict[str, float], extra: dict[str, float]) -> CellLayout:
    """A block with its entries on the left and its exits on the right."""
    ins, outs = list(needs), [item, *extra]
    high = 2 * max(len(ins), len(outs), 1)
    belts = [PlacedEntity(name="transport-belt", x=x, y=2 * k, direction=EAST, role="in_belt") for x, names in ((0, ins), (4, outs)) for k in range(len(names))]
    return CellLayout(
        item, 1, Piece(belts, 5, high, [Port(n, "item", (0, 2 * k), 4, True) for k, n in enumerate(ins)], [Port(n, "item", (4, 2 * k), 4, True) for k, n in enumerate(outs)]),
        1.0, needs, 1.0, extra)


def _nets(stone: float, used: float) -> tuple[Assembler, dict[str, tuple[bool, bool]]]:
    cells = [_cell("iron-plate", {"calcite": 1.0}, {"stone": stone}), _cell("stone-brick", {"stone": used}, {}), _cell("wall", {"stone-brick": 1.0, "iron-plate": 1.0}, {})]
    a = Assembler(cells, StudioConfig(target_recipe="stone-wall", target_items_per_sec=1.0, belt_tier="transport-belt"))
    return a, {n.name: (bool(n.sources), bool(n.sinks)) for n in a.nets if n.name.startswith("stone") and "brick" not in n.name}


def test_stone_that_nobody_takes_gets_an_exit() -> None:
    # The fusion reactor stood still: 3.3 stone/s from lava, 0.28 used, and the rest had no way out
    a, nets = _nets(3.0, 0.3)
    assert nets == {"stone#in": (True, True), "stone#use": (True, True), "stone#out": (True, False)}
    exit_net = next(n for n in a.nets if n.name == "stone#out")
    assert abs(a._flow(exit_net, False) - 2.7) < 1e-9


def test_a_byproduct_that_is_not_enough_does_not_starve_its_users() -> None:
    a, _ = _nets(1.0, 0.9)  # a splitter would give them half
    assert {(bool(n.sources), bool(n.sinks)) for n in a.nets if n.name == "stone"} == {(True, False), (False, True)}
    assert leftovers(a.cells, a.cfg) == {"stone": (1.0, False)}


def test_things_that_share_a_lane_are_found() -> None:
    def belt(x: int, y: int, d: Direction21) -> PlacedEntity:
        return PlacedEntity(name="transport-belt", x=x, y=y, direction=d, role="in_belt")

    line = [belt(x, 1, EAST) for x in range(4)]
    side = [belt(2, 0, Direction21.SOUTH)]
    mixed: set[frozenset[str]] = set()
    check_flow([*line, *side], {"holmium-ore": [(0, 1)], "stone": [(2, 0)]}, mixed=mixed)
    assert mixed == {frozenset({"holmium-ore", "stone"})}
    mixed.clear()
    check_flow([*line[2:], *side, belt(2, 2, Direction21.NORTH)], {"holmium-ore": [(2, 2)], "stone": [(2, 0)]}, mixed=mixed)
    assert not mixed  # each fills the lane on its side


def test_a_fluid_that_is_left_over_gets_a_pipe_of_its_own() -> None:
    # Cryogenic science stood still: ice comes with ammonia, and nobody took all of it
    pipe = PlacedEntity(name="pipe", x=0, y=0, role="pipe", fluid_name="ammonia")
    ice = CellLayout("ice", 1, Piece([pipe], 5, 2, [], [Port("ice", "item", (4, 1), 4, True), Port("ammonia", "fluid", (0, 0), 12, True)]), 1.0, {}, 1.0, {"ammonia": 10.0})
    user = CellLayout("lithium", 1, Piece([pipe], 5, 2, [Port("ammonia", "fluid", (0, 0), 4, True), Port("ice", "item", (0, 1), 4, True)], [Port("lithium", "item", (4, 1), 4, True)]), 1.0, {"ammonia": 3.0, "ice": 1.0}, 1.0)
    a = Assembler([ice, user], StudioConfig(target_recipe="lithium", target_items_per_sec=1.0))
    assert {(bool(n.sources), bool(n.sinks)) for n in a.nets if n.name == "ammonia"} == {(True, False), (False, True)}
