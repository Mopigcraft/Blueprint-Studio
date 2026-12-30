"""Rows of plants that take a fluid, packed like people build batteries with beacons (Nilaus' master class: 45/s on 60 x 23).

    B B B B B B B B B B B B B B B    beacons
    > > > > > U P P U > > > > > >    T: the belt with both items, one on each lane (under a substation it goes underground)
    i . i . i . P P i . i . i . i    I: the arms that feed the plants
    C C C C C C C C C C C C C C C    plants side by side, no gap between them
    C C C C C C C C C C C C C C C
    C C C C C C C C C C C C C C C
  u o u = = u o o u = = u o o u =    R: the fluid and the arms that take the product out, in one row
    > > > > > > > > > > > > > > >    U: the product
    B B B B B B B B B B B B B B B    beacons, shared with the half below, which is the same upside down

The trick of the R row: a plant takes its fluid at either corner of its side, so two neighbours use the corners that touch.
One short pipe feeds both, and pipes-to-ground jump over the two arms that lie between one pair and the next. With a beacon
row above and below every row of plants, each plant has six beacons, where a row with the fluid on its other side has three.
"""

from __future__ import annotations

from bp_studio.balance import flows
from bp_studio.beacons import stage_output, machine_config, reaches, share
from bp_studio.catalog import BELTS, POLES, get_fluidbox_ports, stack_in
from bp_studio.models import BeaconStrategy, Direction21, PlacedEntity, StudioConfig
from bp_studio.patterns import _fewer
from bp_studio.pieces import Piece, Port
from bp_studio.planner import StagePlan, choose_inserter
from bp_studio.strips import cropped

NORTH, EAST, SOUTH, WEST = (Direction21(d) for d in (0, 4, 8, 12))
HALVES = (2, 1, 3)  # rows of plants, one above another; two share the beacon row between them
MOST = 24  # plants in one row
SUB = POLES["substation"]
ROUNDING = 0.998  # a goal measured on full lanes (45.05/s for 45) is met by full lanes


class _No(Exception):
    pass


def fluid_row_pieces(stages: list[StagePlan], cfg: StudioConfig) -> list[Piece]:
    """The smallest stacks of plant rows that make what is needed, or none when the recipe or the settings do not fit."""
    if len(stages) != 1 or cfg.beacon_strategy == BeaconStrategy.NONE:
        return []
    s = stages[0]
    if not s.beacon_module or len(s.fluid_inputs_each) != 1 or not 1 <= len(s.item_inputs_each) <= 2 or len(s.recipe.results) != 1:
        return []
    if s.recipe.results[0][2] != "item" or s.machine.width != 3 or s.machine.height != 3:
        return []
    if cfg.pole_type not in ("auto_substation", "substation"):
        return []
    # Both corners of the fluid side must take fluid (the corners at x + 0 and x + 2)
    if sorted(x for x, _y, _d in get_fluidbox_ports(s.machine.name, 0, 0, SOUTH.value, "input")) != [0, 2]:
        return []
    found: list[Piece] = []
    for halves in HALVES:
        for ends in ("east", "both", "none"):
            for n in range(1, MOST + 1):
                machines, beacons = _frame(s, cfg, halves, n, ends)
                if share([*machines, *beacons], stages, cfg) < ROUNDING:
                    continue
                try:
                    found.append(_build(s, cfg, halves, n, ends))
                    break  # more plants in a row only make it longer
                except _No:
                    continue
    found = [p for p in found if not any(f.users_too_many for f in flows(p.entities, cfg))]
    return sorted(found, key=lambda p: (p.width * p.height, len(p.entities)))[:2]


def _rows(halves: int) -> list[tuple[str, int]]:
    """From the top: ('B', y) for a beacon row, ('S', y) or ('N', y) for a row of plants and where its T row is."""
    out, y = [], 0
    for h in range(halves + 1):
        out.append(("B", y))
        y += 3
        if h < halves:
            out.append(("S" if h % 2 == 0 else "N", y))  # S: T on top, the fluid below; N: the other way round
            y += 7
    return out


def _frame(s: StagePlan, cfg: StudioConfig, halves: int, n: int, ends: str) -> tuple[list[PlacedEntity], list[PlacedEntity]]:
    """Plants and beacons only: enough to know what the stack makes."""
    machines, beacons = [], []
    left = -2 if ends == "both" else 1
    right = 3 * n + (4 if ends in ("east", "both") else 1)
    for kind, y in _rows(halves):
        if kind == "B":
            for bx in range(left, right - 2, 3):
                beacons.append(PlacedEntity(name="beacon", x=bx, y=y, width=3, height=3, quality=cfg.quality, modules={s.beacon_module: 2}, role="beacon"))
            continue
        py = y + 2  # below T and I, or below U and R
        facing = SOUTH if kind == "S" else NORTH
        for k in range(n):
            machines.append(PlacedEntity(name=s.machine.name, x=1 + 3 * k, y=py, width=3, height=3, direction=facing, quality=cfg.quality, recipe=s.recipe.name,
                                         modules={s.machine_module: s.machine.module_slots} if s.machine_module else {}, role="primary"))
    return machines, beacons


def _build(s: StagePlan, cfg: StudioConfig, halves: int, n: int, ends: str) -> Piece:
    machines, beacons = _frame(s, cfg, halves, n, ends)
    config = machine_config(cfg)
    belt = BELTS[cfg.belt_tier]
    lane = belt.items_per_sec / 2
    plan = _fewer(s, len(machines))
    each = plan.item_out_per_sec_each
    fluid = s.fluid_inputs_each[0][0]
    items = [i for i, _ in s.item_inputs_each]
    product = s.item_name
    entities: list[PlacedEntity] = [*machines, *beacons]
    inputs: list[Port] = []
    outputs: list[Port] = []

    def fast(m: PlacedEntity) -> float:
        return stage_output(s, config, sum(reaches(b, m) for b in beacons)) / max(1e-9, plan.output_per_sec_each)

    # Substations sit across the T and I rows, between two plants; one every six plants keeps everything in reach
    users_x0 = min(e.x for e in entities if e.role in ("primary", "beacon"))
    users_x1 = max(e.x2 for e in entities if e.role in ("primary", "beacon"))
    spots = [3 * k + 3 for k in range(n - 1)]  # x of a substation between plant k and k + 1
    subs: list[int] = []
    edge = users_x0
    reach = SUB.supply_area_size // 2  # 9: from x - 8 to x + 9
    while edge < users_x1:
        fits = [x for x in spots if x - (reach - 1) <= edge and (not subs or x - subs[-1] <= SUB.wire_reach)]
        if not fits:
            raise _No
        subs.append(max(fits))
        edge = subs[-1] + reach + 1
    under = {x for sx in subs for x in (sx, sx + 1)}  # columns of the T and I rows the substations take

    through = 0.0
    for kind, y in _rows(halves):
        if kind == "B":
            continue
        south = kind == "S"
        ty, iy, ry, uy = (y, y + 1, y + 5, y + 6) if south else (y + 6, y + 5, y + 1, y)
        row = [m for m in machines if m.direction == (SOUTH if south else NORTH) and abs(m.y - (y + 2)) < 1]
        made = 0.0
        last_in = 0
        for k, m in enumerate(sorted(row, key=lambda m: m.x)):
            f = fast(m)
            made += each * f
            need = sum(r for _, r in plan.item_inputs_each) * f
            name, count, cap = choose_inserter(need, cfg, 2)
            if cap < need * 0.95:
                raise _No
            free = [x for x in (m.x, m.x + 1, m.x + 2) if x not in under]
            if len(free) < count:
                raise _No
            for x in free[:count]:
                entities.append(PlacedEntity(name=name, x=x, y=iy, direction=NORTH if south else SOUTH, quality=cfg.quality, role="inserter"))
                last_in = max(last_in, x)
            out_name, out_count, out_cap = choose_inserter(each * f, cfg, 1)
            if out_count != 1 or out_cap < each * f * 0.95:
                raise _No
            # R row of the pair: o u = = u o (the second u only where another pair follows)
            ox = m.x if k % 2 == 0 else m.x + 2
            entities.append(PlacedEntity(name=out_name, x=ox, y=ry, direction=SOUTH if not south else NORTH, quality=cfg.quality, role="inserter"))
            if k % 2 == 0:
                entities.append(PlacedEntity(name="pipe-to-ground", x=m.x + 1, y=ry, direction=EAST, role="pipe", fluid_name=fluid))
                entities.append(PlacedEntity(name="pipe", x=m.x + 2, y=ry, role="pipe", fluid_name=fluid))
            else:
                entities.append(PlacedEntity(name="pipe", x=m.x, y=ry, role="pipe", fluid_name=fluid))
                if k + 1 < len(row):
                    entities.append(PlacedEntity(name="pipe-to-ground", x=m.x + 1, y=ry, direction=WEST, role="pipe", fluid_name=fluid))
        through += min(made, lane)  # the arms drop on one lane of U: more than a lane stays in the plants
        if any(r * min(made, lane) / max(1e-9, each) > lane * stack_in(cfg, i) * 0.98 for i, r in plan.item_inputs_each):
            raise _No  # each item keeps to one lane of T
        # The fluid comes in at the west edge, under the first arm
        entities.append(PlacedEntity(name="pipe-to-ground", x=0, y=ry, direction=WEST, role="pipe", fluid_name=fluid))
        inputs.append(Port(fluid, "fluid", (0, ry), WEST.value, False))
        # T: from the west edge to the last arm, under every substation
        x = 0
        while x <= last_in:
            if x + 1 in under:
                entities.append(PlacedEntity(name=belt.underground_name, x=x, y=ty, direction=EAST, io_type="input", role="in_belt"))
                entities.append(PlacedEntity(name=belt.underground_name, x=x + 3, y=ty, direction=EAST, io_type="output", role="in_belt"))
                x += 4
                continue
            entities.append(PlacedEntity(name=belt.belt_name, x=x, y=ty, direction=EAST, role="in_belt"))
            x += 1
        for item in items:
            inputs.append(Port(item, "item", (0, ty), EAST.value, False))
        # U: from the first arm to the east edge
        x_end = max(e.x2 for e in entities) - 1
        for bx in range(1, x_end + 1):
            entities.append(PlacedEntity(name=belt.belt_name, x=bx, y=uy, direction=EAST, role="out_belt"))
        outputs.append(Port(product, "item", (x_end, uy), EAST.value, False))
    if through < s.required_per_sec * ROUNDING:
        raise _No
    for kind, y in _rows(halves):
        if kind != "B":
            ty = y if kind == "S" else y + 5
            for sx in subs:
                entities.append(PlacedEntity(name=SUB.name, x=sx, y=ty, width=2, height=2, role="pole"))
    taken: set[tuple[int, int]] = set()
    for e in entities:
        for tx in range(e.x, e.x2):
            for ty_ in range(e.y, e.y2):
                if (tx, ty_) in taken:
                    raise _No
                taken.add((tx, ty_))
    return cropped(entities, inputs, outputs)
