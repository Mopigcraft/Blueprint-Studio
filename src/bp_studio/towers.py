"""Six recipes in one piece, row under row, as tight as people build utility science (gears and pipes, engines, electric
engines, robot frames, utility packs):

     0  X < < < < < < < < < < < < < < < < < < < < < < <   steel | pipes (helper A)                 flows west
     1  Y < < < < < < < < < < < < < < < < < < < < < < <   iron | gears (helper B)                  flows west
     2    arms
     3  P P P P P P P P P P P P A A A B B B               producers (engines), helpers at the head of X and Y
     6  o o o o o o o o o o o o                           the fluid (lubricant)
     7    L o   L o   L o   L o                           long arms hand over, short pipes into the machines
     8  Q Q Q Q Q Q Q Q Q Q Q Q                           electric engines, one under every engine
    11    arms
    12  Z > > > > > > > > > > > > > > > > > > > > > > >   circuits | electric engines              flows east
    13  V > > > > > > > > > > > > > > > > > > > > > > >   battery | steel
    14    arms
    15  R R R R R R R R R R R R R R R R R R R R R R R R   robot frames
    18    hand over
    19  T T T T T T T T T T T T T T T T T T T T T T T T   utility packs, one under every frame
    22    arms
    23  W > > > > > > > > > > > > > > > > > > > > > > >   low density structures | processing units
    24  > > > > > > > > > > > > > > > > > > > > > > > >   the packs, out to the east

Every lane carries one thing. The first electric engine stands at the west edge, so every frame is downstream of it.
"""

from __future__ import annotations

from bp_studio.catalog import BELTS, get_fluidbox_ports
from bp_studio.models import Direction21, PlacedEntity, StudioConfig
from bp_studio.patterns import LONG, _fewer, _No, _Plan, _power
from bp_studio.pieces import Piece, Port
from bp_studio.planner import StagePlan, choose_inserter
from bp_studio.strips import cropped

NORTH, EAST, SOUTH, WEST = (Direction21(d) for d in (0, 4, 8, 12))


def tower_pieces(stages: list[StagePlan], cfg: StudioConfig) -> list[Piece]:
    if len(stages) != 6 or not cfg.allow_long_inserters:
        return []
    a, b, p, q, r, t = stages
    if any(s.machine.width != 3 or s.machine.height != 3 or len(s.recipe.results) != 1 or s.beacon_module for s in stages):
        return []
    items = lambda s: {i for i, _ in s.item_inputs_each}  # noqa: E731
    raw = items(a)
    if len(raw) != 1 or items(b) != raw or a.fluid_inputs_each or b.fluid_inputs_each or p.fluid_inputs_each or r.fluid_inputs_each or t.fluid_inputs_each:
        return []
    p_out = items(p) - {a.item_name, b.item_name}
    q_out = items(q) - {p.item_name}
    r_out = items(r) - {q.item_name}
    t_out = items(t) - {r.item_name}
    if {a.item_name, b.item_name} - items(p) or len(p_out) != 1 or len(q_out) != 1 or len(q.fluid_inputs_each) != 1 or p.item_name not in items(q):
        return []
    if q.item_name not in items(r) or len(r_out) != 3 or not q_out <= r_out or r.item_name not in items(t) or len(t_out) != 2:
        return []
    for s, n in ((a, 1), (b, 1)):
        if _fewer(s, n).item_out_per_sec_each < s.required_per_sec:
            return []
    try:
        return [_build(a, b, p, q, r, t, sorted(raw)[0], sorted(p_out)[0], sorted(q_out)[0], sorted(r_out - q_out), sorted(t_out), cfg)]
    except _No:
        return []


def _build(
    a: StagePlan, b: StagePlan, p: StagePlan, q: StagePlan, r: StagePlan, t: StagePlan,
    iron: str, steel: str, circuit: str, r_more: list[str], t_more: list[str], cfg: StudioConfig,
) -> Piece:
    belt = BELTS[cfg.belt_tier].belt_name
    n_p = max(p.machine_count, q.machine_count)  # one electric engine under every engine
    n_r = max(r.machine_count, t.machine_count)  # one utility pack under every frame
    width = 3 * n_r
    if 3 * n_p + 6 > width:
        raise _No
    plan = _Plan()
    hp, hq, hr, ht = _fewer(p, n_p), _fewer(q, n_p), _fewer(r, n_r), _fewer(t, n_r)
    # One maker over every user: each must make at full speed what its user needs for the goal
    if p.item_out_per_sec_each < q.required_per_sec / n_p * next(x for i, x in q.item_inputs_each if i == p.item_name) / q.item_out_per_sec_each:
        raise _No
    if r.item_out_per_sec_each < t.required_per_sec / n_r * next(x for i, x in t.item_inputs_each if i == r.item_name) / t.item_out_per_sec_each:
        raise _No

    def add(name: str, x: int, y: int, d: Direction21) -> None:
        plan.entities.append(PlacedEntity(name=name, x=x, y=y, direction=d, quality=cfg.quality, role="inserter"))

    def machine(s: StagePlan, x: int, y: int, d: Direction21 = NORTH) -> None:
        plan.entities.append(PlacedEntity(name=s.machine.name, x=x, y=y, width=3, height=3, direction=d, quality=cfg.quality, recipe=s.recipe.name, role="primary"))

    def short(rate: float) -> str:
        name, count, cap = choose_inserter(rate, cfg, 1)
        if count > 1 or cap < rate * 0.95:
            raise _No
        return name

    def lay(y: int, x0: int, x1: int, d: Direction21, role: str = "in_belt") -> None:
        for x in range(x0, x1 + 1):
            plan.entities.append(PlacedEntity(name=belt, x=x, y=y, direction=d, role=role))

    # Rows 0-5: helpers at the east end, the heads of X and Y; producers to the west of them
    lay(0, 0, width - 1, WEST)
    lay(1, 0, width - 1, WEST)
    ax, bx = 3 * n_p, 3 * n_p + 3
    machine(a, ax, 3)
    add(short(sum(v for _, v in a.item_inputs_each)), ax, 2, NORTH)  # iron from Y
    add(LONG, ax + 1, 2, SOUTH)  # its product onto X
    machine(b, bx, 3)
    add(short(sum(v for _, v in b.item_inputs_each)), bx, 2, NORTH)
    add(short(_fewer(b, 1).item_out_per_sec_each), bx + 1, 2, SOUTH)  # its product onto Y
    for k in range(n_p):
        x = 3 * k
        machine(p, x, 3)
        add(short(next(v for i, v in hp.item_inputs_each if i == b.item_name)), x, 2, NORTH)  # B's product from Y
        add(LONG, x + 1, 2, NORTH)  # the outside thing and A's product from X
    # X flows west: A drops from the south onto the north lane, the right one; steel on the left. Y the same with B.
    plan.inputs.append(Port(steel, "item", (width - 1, 0), WEST.value, False, 1))
    plan.inputs.append(Port(iron, "item", (width - 1, 1), WEST.value, False, 1))
    # Rows 6-10: the fluid, the hand-over by long arms, electric engines with their fluid input on top
    fluid = q.fluid_inputs_each[0][0]
    for x in range(0, 3 * n_p):
        plan.entities.append(PlacedEntity(name="pipe", x=x, y=6, role="pipe", fluid_name=fluid))
    plan.inputs.append(Port(fluid, "fluid", (0, 6), EAST.value, False))
    for k in range(n_p):
        x = 3 * k
        machine(q, x, 8, NORTH)
        port = get_fluidbox_ports(q.machine.name, x, 8, NORTH.value, "input")
        if not port or port[0][:2] != (x + 1, 7):
            raise _No
        plan.entities.append(PlacedEntity(name="pipe", x=x + 1, y=7, role="pipe", fluid_name=fluid))
        add(LONG, x, 7, NORTH)  # the engine above, two tiles up
        # Row 11: its product onto Z at its west tile, circuits from Z
        add(short(hq.item_out_per_sec_each), x, 11, NORTH)
        add(short(next(v for i, v in hq.item_inputs_each if i == circuit)), x + 2, 11, SOUTH)
    # Rows 12-13: Z (circuits | electric engines) and V (the frames' two other things)
    lay(12, 0, width - 1, EAST)
    lay(13, 0, width - 1, EAST)
    plan.inputs.append(Port(circuit, "item", (0, 12), EAST.value, False, 1))  # electric engines land on the right lane
    for item in r_more:
        plan.inputs.append(Port(item, "item", (0, 13), EAST.value, False))
    # Rows 14-21: frames, hand-over, utility packs
    for k in range(n_r):
        x = 3 * k
        machine(r, x, 15)
        add(short(sum(v for i, v in hr.item_inputs_each if i in r_more)), x, 14, NORTH)  # from V
        add(LONG, x + 1, 14, NORTH)  # circuits and electric engines from Z, east of the first drop
        add(short(hr.item_out_per_sec_each), x + 1, 18, NORTH)  # frame down into the pack maker
        machine(t, x, 19)
        add(short(sum(v for i, v in ht.item_inputs_each if i in t_more)), x, 22, SOUTH)
        add(LONG, x + 1, 22, NORTH)  # the pack, two tiles down
    lay(23, 0, width - 1, EAST)
    lay(24, 1, width - 1, EAST, "out_belt")
    for item in t_more:
        plan.inputs.append(Port(item, "item", (0, 23), EAST.value, False))
    plan.outputs.append(Port(t.item_name, "item", (width - 1, 24), EAST.value, False))
    _power(plan, cfg)
    return cropped(plan.entities, plan.inputs, plan.outputs)
