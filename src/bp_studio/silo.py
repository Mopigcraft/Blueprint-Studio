"""Rocket silos in a row, fed from belts that run under them, beacons between and above them:

    B B B   B B B B B B B B B   B B B      beacons (only with beacon modules): a row above the silos ...
      p   . . . . . . . . . . . . p        ... with a row for poles under it
    B B B p S S S S S S S S S p B B B      ... and a column between two silos, a column for poles on each side
            S S S S S S S S S              rocket silo, 9 x 9
            . i . i L . p . .              arms: from belt A (short) and from belt C (long, over belt A)
    > > > > > > > > > > > > > > > > >      A: processing units on one lane, low density structures on the other
    > > > > > > > > > > > > > > > > >      C: rocket fuel

Nothing comes out: the rocket parts stay in the silo, so there is no exit belt. More silos than one belt can feed are
stacked in rows one above another, each with its own entries.
"""

from __future__ import annotations

import math

from bp_studio.beacons import machine_config, reaches, _output
from bp_studio.catalog import BELTS, SILO, inserter_speed
from bp_studio.layout import gap_pole
from bp_studio.models import BeaconStrategy, Direction21, PlacedEntity, StudioConfig
from bp_studio.patterns import _No, _Plan, _power
from bp_studio.pieces import Piece, Port
from bp_studio.planner import StagePlan, choose_inserter
from bp_studio.strips import cropped

NORTH, EAST, SOUTH, WEST = (Direction21(d) for d in (0, 4, 8, 12))
SIDE = 9  # of a silo
ARM_ROW, A_ROW, C_ROW = 9, 10, 11
MOST_SILOS = 48  # more than this is not one piece of a factory
BEACONS = ("none", "top", "sides", "both")


def is_silo(stages: list[StagePlan]) -> bool:
    return any(s.machine.name == SILO for s in stages)


def silo_pieces(stages: list[StagePlan], cfg: StudioConfig, joined: bool = False) -> list[Piece]:
    """Rows of silos that take everything from outside, smallest first; none when the recipe is not the silo's alone.

    `joined`: the two things of belt A come in from its sides, one onto each lane, as feed lines of a puzzle bring them.
    """
    if len(stages) != 1 or not is_silo(stages):
        return []
    s = stages[0]
    if len(s.item_inputs_each) != 3:
        return []
    with_beacons = bool(s.beacon_module) and s.beacon_strategy_effective != BeaconStrategy.NONE
    found: list[Piece] = []
    for kind in BEACONS if with_beacons else ("none",):
        piece = _smallest(s, cfg, kind, joined)
        if piece is not None:
            found.append(piece)
    return sorted(found, key=lambda p: (p.width * p.height, len(p.entities)))


def _smallest(s: StagePlan, cfg: StudioConfig, kind: str, joined: bool) -> Piece | None:
    """The fewest silos with these beacons that make what is needed, in as few rows as the belts allow."""
    need = s.required_per_sec * cfg.headroom
    for n in range(1, MOST_SILOS + 1):
        for rows in range(1, n + 1):
            if n % rows:
                continue
            per_row = n // rows
            machines, beacons = _silos(s, cfg, per_row, kind)
            config = machine_config(cfg)
            each = [_output(s.item_name, s.recipe.name, config, sum(reaches(b, m) for b in beacons)) for m in machines]
            if sum(each) * rows < need * 0.999:
                break  # more rows of the same silos make less than one long row would: try one silo more
            try:
                one = _build(s, cfg, machines, beacons, sum(each), kind, joined, spine=rows > 1)
            except _No:
                continue
            return _stacked(one, rows)
    return None


def _silos(s: StagePlan, cfg: StudioConfig, count: int, kind: str) -> tuple[list[PlacedEntity], list[PlacedEntity]]:
    sides = kind in ("sides", "both")
    step = SIDE + 5 if sides else SIDE  # a pole column, the beacons, a pole column
    # A top row alone needs a free column beside the silos: the arm row is too far from it for a wire
    start = 1 if kind == "top" else 0
    machines = [PlacedEntity(name=SILO, x=start + k * step, y=0, width=SIDE, height=SIDE, quality=cfg.quality, recipe=s.recipe.name,
                             modules={s.machine_module: s.machine.module_slots} if s.machine_module else {}, role="primary")
                for k in range(count)]
    spots: list[tuple[int, int]] = []
    if sides:
        spots += [(x, y) for k in range(count + 1) for x in (k * step - 4,) for y in (0, 3, 6)]
    if kind in ("top", "both"):
        right = machines[-1].x + SIDE
        # with side columns the top row runs over them as well
        first, last = (-4, right + 1) if sides else (start, right - 3)
        spots += [(x, -4) for x in range(first, last + 1, 3)]
    beacons = [PlacedEntity(name="beacon", x=x, y=y, width=3, height=3, quality=cfg.quality, modules={s.beacon_module: 2}, role="beacon")
               for x, y in spots]
    return machines, beacons


def _build(s: StagePlan, cfg: StudioConfig, machines: list[PlacedEntity], beacons: list[PlacedEntity], made: float, kind: str,
           joined: bool, spine: bool = False) -> Piece:
    """One row of silos with its belts; raises `_No` when the belts or the arms cannot carry it.

    `spine`: a column of poles at the west edge, so that rows stacked one above another share one grid.
    """
    belt = BELTS[cfg.belt_tier]
    # What all silos of the row take of one thing in a second (all three recipes' amounts are one)
    crafts = made / s.effective_productivity
    lane = belt.items_per_sec / 2
    if crafts > lane * 0.98:
        raise _No  # one lane of belt A for each of its two things
    items = [i for i, _ in s.item_inputs_each]
    far, near = items[-1], items[:2]
    each = crafts / len(machines)
    plan = _Plan(entities=[*machines, *beacons])
    for m in machines:
        x = m.x
        for item in (*near, far):
            long = item == far
            if long and not cfg.allow_long_inserters:
                raise _No
            if long:
                name = "long-handed-inserter"
                speed = inserter_speed(name, cfg)
                count = max(1, math.ceil(each * 1.05 / speed))
            else:
                name, count, cap = choose_inserter(each * 1.05, cfg, 3)
                if cap < each:
                    raise _No
            if count > 4:
                raise _No
            for _ in range(count):
                if x >= m.x + SIDE:
                    raise _No
                plan.entities.append(PlacedEntity(name=name, x=x, y=ARM_ROW, direction=SOUTH, quality=cfg.quality, role="inserter"))
                x += 1
    last_near = max(e.x for e in plan.entities if e.role == "inserter" and e.name != "long-handed-inserter")
    last_far = max(e.x for e in plan.entities if e.role == "inserter" and e.name == "long-handed-inserter")
    left = min(e.x for e in plan.entities)  # beacons can stand further west than the silos: the belts start at that edge
    if spine:
        pole = gap_pole(cfg.pole_type)
        if pole is None:
            raise _No
        left -= 1
        top = min(e.y for e in plan.entities)
        plan.entities += [PlacedEntity(name=pole.name, x=left, y=y, role="pole") for y in (*range(top + 1, ARM_ROW, 4), ARM_ROW)]
    for y, end in ((A_ROW, last_near), (C_ROW, last_far)):
        for x in range(left, end + 1):
            plan.entities.append(PlacedEntity(name=belt.belt_name, x=x, y=y, direction=EAST, role="in_belt"))
    if joined:
        # A belt joined from both sides and not from behind keeps one thing on each lane
        plan.entities.append(PlacedEntity(name=belt.belt_name, x=left - 1, y=A_ROW, direction=EAST, role="in_belt"))
        for y, way, item in ((ARM_ROW, SOUTH, near[0]), (C_ROW, NORTH, near[1])):
            plan.entities.append(PlacedEntity(name=belt.belt_name, x=left - 1, y=y, direction=way, role="in_belt"))
            plan.inputs.append(Port(item, "item", (left - 1, y), way.value, False))
    else:
        plan.inputs += [Port(item, "item", (left, A_ROW), EAST.value, False) for item in near]
    plan.inputs.append(Port(far, "item", (left, C_ROW), EAST.value, False))
    _power(plan, cfg)
    return cropped(plan.entities, plan.inputs, [])


def _stacked(one: Piece, rows: int) -> Piece:
    if rows == 1:
        return one
    from bp_studio.sandwich import stack

    return stack(one, rows, one.height)
