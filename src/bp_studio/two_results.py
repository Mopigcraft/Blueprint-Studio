"""A recipe with two products (uranium processing): rows of machines around one corridor, as `patterns.py` builds them,
and a splitter with a filter at the end of the shared output belt, so that each product leaves by a belt of its own.

    AAA AAA AAA
    i o i o i o
    >>>>>>>>>>>   ore
    >>>>>>>>>>>S> first product (the rare one)
    i o i o i o S> the other one
    AAA AAA AAA

As in the game, one exit that is full stops everything: what cannot leave waits in front of the splitter.
"""

from __future__ import annotations

from dataclasses import replace
import math

from bp_studio.catalog import BELTS, loop_items, stack_in
from bp_studio.models import Direction21, PlacedEntity, StudioConfig
from bp_studio.patterns import _ranked
from bp_studio.pieces import Piece, Port
from bp_studio.planner import StagePlan, solve_production_dag
from bp_studio.sandwich import stack
from bp_studio.strips import MAX_WIDTH, cropped

EAST, WEST = Direction21(4), Direction21(12)


def fits(stages: list[StagePlan]) -> bool:
    """One recipe with two items as products, nothing that spoils. Not one that feeds itself (`loops.py`)."""
    s = stages[0]
    return len(stages) == 1 and not s.waste and not loop_items(s.recipe) and len(s.recipe.results) == 2 and all(k == "item" for _, _, k in s.recipe.results)


def two_result_pieces(stages: list[StagePlan], cfg: StudioConfig, tight: bool = False) -> list[Piece]:
    """The corridor patterns of the stage, each with its splitter; smallest first."""
    stage = stages[0]
    belt = BELTS[cfg.belt_tier].items_per_sec
    most = max((r * stage.exact_machines / stack_in(cfg, i) for i, r in stage.item_inputs_each), default=0.0)
    n = max(math.ceil(most / belt - 0.001), math.ceil(stage.machine_count / (2 * (MAX_WIDTH // stage.machine.width))))
    if n > 1:
        # One corridor cannot hold them or bring all the ore: whole corridors with a share each, one above another
        sub = cfg.model_copy(update={"target_items_per_sec": cfg.target_items_per_sec / n})
        pieces = two_result_pieces(solve_production_dag(sub).stages, sub, tight)
        return [stack(p, n, p.height) for p in pieces[:2]]
    # For the rows it is a recipe with one product: the arms already carry both (`item_out_per_sec_each`)
    one = replace(stage, recipe=replace(stage.recipe, results=stage.recipe.results[:1]))
    out = [_split(piece, stage, cfg) for piece, _, _ in _ranked([one], cfg, tight, strip=True)]
    return sorted((p for p in out if p is not None), key=lambda p: (p.width * p.height, len(p.entities)))


def _split(piece: Piece, stage: StagePlan, cfg: StudioConfig) -> Piece | None:
    """The piece with a splitter behind every exit (rows with their own outer belts have two). The first product keeps
    the row of the belt, the other one takes the row beside it."""
    first, other = stage.recipe.results[0][0], stage.recipe.results[1][0]
    belt = BELTS[cfg.belt_tier]
    added: list[PlacedEntity] = []
    ends: list[Port] = []
    for exit_ in piece.outputs:
        x, y = exit_.tile
        way = 1 if exit_.direction == EAST.value else -1
        if x != (piece.width - 1 if way == 1 else 0):
            return None  # something stands further out than the end of the belt
        beside = y + 1 if y + 1 < piece.height else y - 1
        facing = EAST if way == 1 else WEST
        # "left" of a splitter is north when it goes east and south when it goes west
        side = "left" if (beside > y) == (way == 1) else "right"
        added.append(PlacedEntity(
            name=belt.splitter_name, x=x + way, y=min(y, beside), width=1, height=2, direction=facing, role="out_belt",
            splitter={"output_priority": side, "filter": first},
        ))
        added += [PlacedEntity(name=belt.belt_name, x=x + 2 * way, y=row, direction=facing, role="out_belt") for row in (y, beside)]
        ends += [Port(item, "item", (x + 2 * way, row), facing.value, False) for item, row in ((first, y), (other, beside))]
    if len({(e.x, row) for e in added for row in range(e.y, e.y2)}) != sum(e.height for e in added):
        return None  # two exits too close to each other
    return cropped([*piece.entities, *added], piece.inputs, ends)
