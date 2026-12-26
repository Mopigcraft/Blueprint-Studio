"""A chain of four recipes in two mirrored halves, as tight as people build chemical science:

    X > > > > > > > > > > > > > > > > > > > >   X: the outer belt: one thing from outside (steel) | what helper A makes (pipes)
    Y < < < < < < < < < < < < < < < < < < < <   Y: the raw item of the helpers (iron) | what helper B makes (gears)
      i L   i L   i L   i L   i L   i L   i i
    A A A P P P P P P P P P P P P P P P B B B   A, B: helpers at the two ends; P: producers (engine units)
          h   h     h     h     h   h           h: producers hand their product straight to the consumers
      C C C C C C C C C C C C C C C C C C       C: consumers (chemical science)
      i L   i L   i L ...                       arms: the consumers' two other things, and their product
    > > > > > > > > > > > > > > > > > > > > >   one belt with a thing on each lane (advanced circuits | sulfur)
    > > > > > > > > > > > > > > > > > > > > >   the product, out to the east
      ... the same, mirrored

Helper A stands at the head of X and helper B at the head of Y, so both of their products pass every producer; every
lane carries one thing only, so nothing left over can stop another thing.
"""

from __future__ import annotations

from bp_studio.catalog import BELTS
from bp_studio.models import Direction21, PlacedEntity, StudioConfig
from bp_studio.patterns import LONG, _fewer, _hand_over, _No, _Plan, _power
from bp_studio.pieces import Piece, Port
from bp_studio.planner import StagePlan, choose_inserter
from bp_studio.strips import cropped

NORTH, EAST, SOUTH, WEST = (Direction21(d) for d in (0, 4, 8, 12))


def chain_pieces(stages: list[StagePlan], cfg: StudioConfig) -> list[Piece]:
    """The piece for helpers A and B, producers and consumers, or none when the recipes do not have that shape."""
    if len(stages) != 4 or not cfg.allow_long_inserters:
        return []
    a, b, prod, cons = stages
    if any(s.fluid_inputs_each or len(s.recipe.results) != 1 or s.machine.width != 3 or s.machine.height != 3 or s.beacon_module for s in stages):
        return []
    raw = {i for i, _ in a.item_inputs_each}
    if len(a.item_inputs_each) != 1 or {i for i, _ in b.item_inputs_each} != raw:
        return []
    p_in = {i for i, _ in prod.item_inputs_each}
    outside = p_in - {a.item_name, b.item_name}
    c_in = {i: r for i, r in cons.item_inputs_each}
    if {a.item_name, b.item_name} - p_in or len(outside) != 1 or prod.item_name not in c_in or len(c_in) != 3:
        return []
    if a.machine_count > 2 or b.machine_count > 2 or prod.machine_count % 2 or cons.machine_count % 2:
        return []
    found = []
    for first, second in ((a, b), (b, a)):  # which helper stands at the head of X
        for start in (1, 2):
            try:
                found.append(_build(first, second, prod, cons, sorted(outside)[0], sorted(raw)[0], cfg, start))
            except _No:
                continue
    return sorted(found, key=lambda p: (p.width * p.height, len(p.entities)))


def _build(a: StagePlan, b: StagePlan, prod: StagePlan, cons: StagePlan, steel: str, iron: str, cfg: StudioConfig, start: int, full: bool = True) -> Piece:
    belt = BELTS[cfg.belt_tier].belt_name
    n_p, n_c = prod.machine_count // 2, cons.machine_count // 2
    half_p, half_c = _fewer(prod, n_p), _fewer(cons, n_c)
    half_a, half_b = _fewer(a, 1), _fewer(b, 1)
    if half_a.item_out_per_sec_each < a.required_per_sec / 2 or half_b.item_out_per_sec_each < b.required_per_sec / 2:
        raise _No  # one helper of each in every half
    width = 3 * n_p + 6
    cs = [start + 3 * k for k in range(n_c)]
    ps = [3 + 3 * k for k in range(n_p)]
    if cs[-1] + 3 > width:
        raise _No
    others = [i for i, _ in cons.item_inputs_each if i != prod.item_name]
    plan = _Plan()
    c1, c2 = 11, 12  # the corridor: the consumers' two things, and their product
    for up in (True, False):
        x_row, y_row = (0, 1) if up else (23, 22)
        arm = 2 if up else 21
        mach = 3 if up else 18
        hand = 6 if up else 17
        cons_y = 7 if up else 14
        c_arm = 10 if up else 13
        out_side, in_side = (NORTH, SOUTH) if up else (SOUTH, NORTH)  # pickup sides: from outside, from inside

        def add(name: str, x: int, y: int, d: Direction21, role: str = "inserter") -> None:
            plan.entities.append(PlacedEntity(name=name, x=x, y=y, direction=d, quality=cfg.quality, role=role))

        def machine(st: StagePlan, x: int, y: int) -> None:
            modules = {st.machine_module: st.machine.module_slots} if st.machine_module and st.machine.module_slots else {}
            plan.entities.append(PlacedEntity(name=st.machine.name, x=x, y=y, width=3, height=3, quality=cfg.quality, recipe=st.recipe.name, modules=modules, role="primary"))

        def arm_for(rate: float, long: bool) -> str:
            if long:
                return LONG
            name, count, cap = choose_inserter(rate, cfg, 1)
            if count > 1 or cap < rate * 0.95:
                raise _No
            return name

        # Helper A at the west end: iron from Y, its product onto X by a long arm
        machine(a, 0, mach)
        add(arm_for(sum(r for _, r in half_a.item_inputs_each), False), 0, arm, out_side)
        add(LONG, 1, arm, in_side)
        # Producers: what helper B makes from Y, the outside thing and helper A's product from X by long arms
        for x in ps:
            machine(prod, x, mach)
            add(arm_for(next(r for i, r in half_p.item_inputs_each if i == b.item_name), False), x, arm, out_side)
            add(LONG, x + 1, arm, out_side)
        # Helper B at the east end: iron from Y, its product onto Y
        bx = width - 3
        machine(b, bx, mach)
        add(arm_for(sum(r for _, r in half_b.item_inputs_each), False), bx + 1, arm, out_side)
        add(arm_for(half_b.item_out_per_sec_each, False), bx + 2, arm, in_side)
        # Producers hand over to the consumers
        _hand_over(plan, hand, half_p, ps, half_c, cs, out_side, cfg)
        if full:
            # With no producer to spare, the consumers at the ends share one producer with a neighbour: every tile where
            # they meet it gets an arm, so that they get their part
            name = arm_for(half_p.item_out_per_sec_each, False)
            taken = {e.x for e in plan.entities if e.y == hand}
            for c in (cs[0], cs[-1]):
                for x in range(c, c + 3):
                    if x not in taken and any(p <= x < p + 3 for p in ps):
                        add(name, x, hand, out_side)
        for x in cs:
            machine(cons, x, cons_y)
            # The arm next to the corridor reaches one belt, a long arm the one behind it
            if up:  # takes from c1 next to it, puts the product on c2 behind it
                add(arm_for(sum(r for i, r in half_c.item_inputs_each if i in others), False), x, c_arm, in_side)
                add(LONG, x + 1, c_arm, out_side)
            else:  # takes from c1 behind c2, puts the product on c2 next to it
                add(LONG, x, c_arm, in_side)
                add(arm_for(half_c.item_out_per_sec_each, False), x + 1, c_arm, out_side)
        for x in range(width):
            plan.entities.append(PlacedEntity(name=belt, x=x, y=x_row, direction=EAST, role="in_belt"))
            plan.entities.append(PlacedEntity(name=belt, x=x, y=y_row, direction=WEST, role="in_belt"))
        # Every lane one thing: what is dropped from inside lands on the far lane (1 left, 2 right of the way it moves)
        x_free = 2 if up else 1  # helper A drops on X from inside: the outer lane is taken
        y_free = 1 if up else 2
        plan.inputs.append(Port(steel, "item", (0, x_row), EAST.value, False, x_free))
        plan.inputs.append(Port(iron, "item", (width - 1, y_row), WEST.value, False, y_free))
    for x in range(width):
        plan.entities.append(PlacedEntity(name=belt, x=x, y=c1, direction=EAST, role="in_belt"))
        plan.entities.append(PlacedEntity(name=belt, x=x, y=c2, direction=EAST, role="out_belt"))
    for item in others:
        plan.inputs.append(Port(item, "item", (0, c1), EAST.value, False))
    plan.outputs.append(Port(cons.item_name, "item", (width - 1, c2), EAST.value, False))
    _power(plan, cfg)
    return cropped(plan.entities, plan.inputs, plan.outputs)
