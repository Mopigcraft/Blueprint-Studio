"""Strips: puzzle pieces with one row of identical machines, for recipes that need many of the same machine.

The row engine builds the row. A fourth solid ingredient shares the outer belt with the third one, each on its own lane.
"""

from __future__ import annotations

from dataclasses import replace
import math

from bp_studio.catalog import BELTS
from bp_studio.layout import synthesize_stage_row
from bp_studio.models import BeaconStrategy, Direction21, PlacedEntity, StudioConfig
from bp_studio.pieces import Piece, Port
from bp_studio.planner import StagePlan

MAX_WIDTH = 60
EAST = Direction21.EAST.value


def strip_pieces(stage: StagePlan, cfg: StudioConfig, beacons: BeaconStrategy) -> list[Piece]:
    """Every way to build `stage` as a single row, smallest first."""
    if len(stage.recipe.results) != 1 or stage.machine_count * stage.machine.width > MAX_WIDTH:
        return []
    if stage.item_out_per_sec_each > 0 and stage.required_per_sec > stage.out_belt_cap / 2 * 1.01:
        return []  # one row drops onto one lane of the output belt only
    row = replace(stage, parallel_rows=1, machines_per_row=stage.machine_count, dual_lane_output=False)
    modes = ("none",) if beacons == BeaconStrategy.NONE else ("single_row", "sandwich")
    pieces: list[Piece] = []
    for mode in modes:
        for substation in (False, True):
            for gap in (0, 1):
                s = synthesize_stage_row(row, cfg, beacon_mode=mode, use_substation=substation, machine_gap=gap, use_cpsat=False)  # type: ignore[arg-type]
                if s is None or s.actual_per_sec < stage.required_per_sec * 0.97:
                    continue
                entities = list(s.entities)
                outputs = [Port(p.item_name, p.kind, (s.width - 1, p.y), EAST, False) for p in s.out_ports]
                inputs: list[Port] = []
                shared: dict[int, list[str]] = {}
                for p in s.in_ports:
                    if p.kind == "fluid":
                        inputs.append(Port(p.item_name, "fluid", (0, p.y), EAST, False))
                    else:
                        shared.setdefault(p.y, []).append(p.item_name)
                if any(len(items) > 2 for items in shared.values()):
                    continue
                for y, items in shared.items():
                    if len(items) == 1:
                        inputs.append(Port(items[0], "item", (0, y), EAST, False))
                        continue
                    # A belt joined from both sides and not from behind keeps one item per lane
                    for dy, way, item in ((-1, Direction21.SOUTH, items[0]), (0, Direction21.EAST, ""), (1, Direction21.NORTH, items[1])):
                        entities.append(
                            PlacedEntity(name=BELTS[cfg.belt_tier].belt_name, x=-1, y=y + dy, direction=way, role="in_belt")
                        )
                        if item:
                            inputs.append(Port(item, "item", (-1, y + dy), way.value, False))
                pieces.append(cropped(entities, inputs, outputs))
    return sorted(pieces, key=lambda p: p.width * p.height)


def cropped(entities: list[PlacedEntity], inputs: list[Port], outputs: list[Port]) -> Piece:
    x0, y0 = min(e.x for e in entities), min(e.y for e in entities)

    def moved(q: Port) -> Port:
        return replace(q, tile=(q.tile[0] - x0, q.tile[1] - y0))

    return Piece(
        entities=[e.model_copy(update={"x": e.x - x0, "y": e.y - y0}) for e in entities],
        width=max(e.x2 for e in entities) - x0,
        height=max(e.y2 for e in entities) - y0,
        inputs=[moved(q) for q in inputs],
        outputs=[moved(q) for q in outputs],
    )


def longest_strip(stage: StagePlan) -> int:
    return math.floor(MAX_WIDTH / stage.machine.width)
