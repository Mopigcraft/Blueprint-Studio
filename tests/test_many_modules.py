"""A factory of very many modules must not break the puzzle solver."""

import time

from bp_studio.assemble import Assembler, CellLayout
from bp_studio.layout import validate_factory_physical
from bp_studio.models import Direction21, PlacedEntity, StudioConfig
from bp_studio.pieces import Piece, Port


def test_a_huge_field_is_no_problem() -> None:
    east = Direction21.EAST.value
    body = PlacedEntity(name="foundry", x=1, y=0, width=60, height=60, role="primary")
    belts = [PlacedEntity(name="fast-transport-belt", x=x, y=30, direction=Direction21.EAST, role="in_belt") for x in (0, 61)]
    piece = Piece([body, *belts], 62, 60, [Port("iron-plate", "item", (0, 30), east, False)], [Port("iron-gear-wheel", "item", (61, 30), east, False)])
    cell = CellLayout("iron-gear-wheel", 60, piece, 0.1, {"iron-plate": 0.2}, 0.1)
    puzzle = Assembler([cell], StudioConfig(target_recipe="iron-gear-wheel", target_items_per_sec=6))
    assert len(puzzle.owner) == 60 and puzzle.nets  # all sixty pieces are in the puzzle, and the belts between them are planned
    start = time.perf_counter()
    found = puzzle.solve(1.0, 2)  # used to crash
    assert time.perf_counter() - start < 30.0  # it gives up in time, it does not run on
    assert isinstance(found, list) and puzzle.attempts >= 1  # the solver did try
    for f in found:  # when it does find a factory, that one must be a real one
        assert f.flow_problems == [] and f.width >= 62 and validate_factory_physical(f.entities)[0]
        assert sum(e.role == "primary" for e in f.entities) == 60
