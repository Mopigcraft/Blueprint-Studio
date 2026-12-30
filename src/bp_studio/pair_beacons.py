"""A helper with two or three things from outside and its consumer, side by side in one row over one row of beacons
(low density structure and utility science):

    -1         v              v v          the helper's rarest thing comes down into A, one of the consumer's too
     0 A > > > >              < < < v      helper's rarest thing | the consumer's other things (from the east, one per lane)
     1 > B > > >          > > > > = = >    helper's other two things, one per lane | the consumer's product ('=' under a tunnel)
     2    arms                    ^
     3  H H H H H H H H H C C C C C C      helpers to the west, consumers to the east
     6    arms
     7  C > > > > > > > > > > > >          the helpers' product, from them to the consumers
     8  B B B B B B B B B B B B B B        beacons, reaching the machines over the one belt

Two belts fit above the machines only without beacons there, so beacons stand below, and each machine gets three or four.
Nothing is left to chance: the same settings give the same piece every time.
"""

from __future__ import annotations

from bp_studio.balance import flows
from bp_studio.beacons import stage_output, machine_config, reaches, share
from bp_studio.catalog import BELTS, stack_in
from bp_studio.models import BeaconStrategy, Direction21, PlacedEntity, StudioConfig
from bp_studio.patterns import LONG, _fewer, _No, _Plan, _power
from bp_studio.pieces import Piece, Port
from bp_studio.planner import StagePlan, choose_inserter, inserter_speed
from bp_studio.strips import MAX_WIDTH, cropped

NORTH, EAST, SOUTH, WEST = (Direction21(d) for d in (0, 4, 8, 12))
A, B, ARM_TOP, TOP = 0, 1, 2, 3  # upper rows; rows below the machines depend on machine height
SPARE = 1.02  # the machines make this much more than needed
TRIES = 12  # the smallest rows that make enough, until one can be built


def beacon_pair_pieces(stages: list[StagePlan], cfg: StudioConfig, joined: bool = True) -> list[Piece]:
    if len(stages) != 2 or not cfg.allow_long_inserters or cfg.beacon_strategy == BeaconStrategy.NONE:
        return []
    first, last = stages
    if any(not s.beacon_module or s.fluid_inputs_each or len(s.recipe.results) != 1 or s.recipe.results[0][2] != "item" for s in stages):
        return []
    mw, mh = first.machine.width, first.machine.height
    if last.machine.width != mw or last.machine.height != mh or mw < 3 or mh < 3:
        return []
    others = [i for i, _ in last.item_inputs_each if i != first.item_name]
    n_in = len(first.item_inputs_each)
    if first.item_name not in {i for i, _ in last.item_inputs_each} or len(others) not in (1, 2):
        return []
    # 1-input helper with 1 other consumer input belongs to sandwich.py (beacons on both sides)
    if n_in not in (2, 3) and not (n_in == 1 and len(others) == 2):
        return []
    left_belt = -1 if (joined and n_in >= 2) else 0
    sizes = []
    for n_h in range(1, first.machine_count + 3):
        for n_c in range(1, last.machine_count + 3):
            machines = _machines(first, last, n_h, n_c, cfg)
            wide = mw * (n_h + n_c)
            if wide + 4 > MAX_WIDTH:
                continue
            # The beacons may start to the west of the machines, where there is nothing else in their rows
            for start in range(0, -5, -1):
                for count in range((wide - start) // 3, 0, -1):
                    beacons = _beacons(start, count, mh, last, cfg)
                    if share([*machines, *beacons], stages, cfg) < SPARE:
                        break  # fewer beacons do not make it either
                    sizes.append((wide - min(left_belt, start), count, n_h, n_c, start))
    for _, count, n_h, n_c, start in sorted(sizes)[:TRIES]:
        for pole_gap in (False, True):
            try:
                piece = _build(stages, cfg, n_h, n_c, start, count, joined, pole_gap=pole_gap)
            except _No:
                continue
            if not any(f.users_too_many for f in flows(piece.entities, cfg)):
                return [piece]
    return []


def _machines(first: StagePlan, last: StagePlan, n_h: int, n_c: int, cfg: StudioConfig, split_at: int = -1) -> list[PlacedEntity]:
    mw, mh = first.machine.width, first.machine.height
    out, x = [], 0
    for k, s in enumerate([first] * n_h + [last] * n_c):
        if k == split_at:
            x += 1
        out.append(
            PlacedEntity(name=s.machine.name, x=x, y=TOP, width=mw, height=mh, quality=cfg.quality, recipe=s.recipe.name,
                         modules={s.machine_module: s.machine.module_slots} if s.machine_module else {}, role="primary")
        )
        x += mw
    return out


def _beacons(start: int, count: int, mh: int, last: StagePlan, cfg: StudioConfig) -> list[PlacedEntity]:
    under = TOP + mh + 2
    return [
        PlacedEntity(name="beacon", x=start + 3 * k, y=under, width=3, height=3, quality=cfg.quality, modules={last.beacon_module: 2}, role="beacon")
        for k in range(count)
    ]


def _build(stages: list[StagePlan], cfg: StudioConfig, n_h: int, n_c: int, start: int, count: int, joined: bool = True, pole_gap: bool = False) -> Piece:
    first, last = stages
    mw, mh = first.machine.width, first.machine.height
    arm_low, c_row = TOP + mh, TOP + mh + 1
    belt = BELTS[cfg.belt_tier]
    lane = belt.items_per_sec / 2 * 0.98
    split_at = n_h + n_c // 2 if pole_gap and n_c >= 2 else -1
    if pole_gap and split_at < 0:
        raise _No
    machines, beacons = _machines(first, last, n_h, n_c, cfg, split_at), _beacons(start, count, mh, last, cfg)
    if pole_gap and share([*machines, *beacons], stages, cfg) < SPARE:
        raise _No
    plan = _Plan(entities=[*machines, *beacons])
    config = machine_config(cfg)
    # What a machine takes and gives at the speed its beacons let it
    plans = {s.recipe.name: _fewer(s, n) for s, n in ((first, n_h), (last, n_c))}
    of = {s.recipe.name: s for s in stages}
    fast = [
        stage_output(of[m.recipe], config, sum(reaches(b, m) for b in beacons)) / max(1e-9, plans[m.recipe].output_per_sec_each)
        for m in machines
    ]
    # An oversized helper (e.g. 1 electromagnetic plant making 3x what is needed) back-pressures on belt C, so size its arms for actual demand
    h_cap = sum(plans[first.recipe.name].item_out_per_sec_each * fast[k] for k, m in enumerate(machines) if m.recipe == first.recipe.name)
    h_scale = min(1.0, first.required_per_sec * 1.08 / max(1e-9, h_cap))
    for k, m in enumerate(machines):
        if m.recipe == first.recipe.name:
            fast[k] *= h_scale
    raw = [i for i, _ in sorted(first.item_inputs_each, key=lambda t: -t[1])]
    far = raw[2:]  # the rarest of three comes by long arm
    near = raw[:2]
    others = [i for i, _ in last.item_inputs_each if i != first.item_name]
    # A belt carrying one item has both lanes; two items share one lane each
    for s, n, items, cap in (
        (first, n_h, near, 2 * lane if len(near) == 1 else lane),
        (first, n_h, far, 2 * lane),
        (last, n_c, others, 2 * lane if len(others) == 1 else lane),
    ):
        for i, r in plans[s.recipe.name].item_inputs_each:
            if i in items and r * n > cap * stack_in(cfg, i):
                raise _No
    if last.required_per_sec > lane * 0.92 * (stack_in(cfg, last.item_name) if last.item_name in cfg.stacked else 1) or first.required_per_sec > lane * 0.92:
        raise _No

    used: dict[int, list[int]] = {A: [], B: [], c_row: []}  # belt row -> columns the arms work on
    east: list[int] = []  # columns of A the consumers take from
    out_cols: list[int] = []  # columns of B they put their product on

    def arms(x: int, y: int, rate: float, take: bool, row: int, long: bool = False) -> int:
        """Arms from column `x` of arm row `y` to or from the belt in `row`; how many columns they take."""
        if long:
            name, n = LONG, max(1, int(-(-(rate / inserter_speed(LONG, cfg) - 0.02) // 1)))
        else:
            name, n, cap = choose_inserter(rate, cfg, mw)
            if cap < rate * 0.95:
                raise _No
        pickup = NORTH if (row < y) == take else SOUTH
        for k in range(n):
            plan.entities.append(PlacedEntity(name=name, x=x + k, y=y, direction=pickup, quality=cfg.quality, role="inserter"))
        return n

    for k, m in enumerate(machines):
        makes = first if m.recipe == first.recipe.name else last
        s = plans[m.recipe]
        take = {i: r * fast[k] for i, r in s.item_inputs_each}
        give = s.item_out_per_sec_each * fast[k]
        x = m.x
        if makes is first:
            if far:
                arms(x, ARM_TOP, take[far[0]], True, A, long=True)
                used[A].append(x)
                x += 1
            n = arms(x, ARM_TOP, sum(take[i] for i in near), True, B)
            used[B] += range(x, x + n)
            if x + n > m.x + mw:
                raise _No
            n = arms(m.x, arm_low, give, False, c_row)
            if n > mw:
                raise _No
            used[c_row] += range(m.x, m.x + n)
        else:
            idx = k - n_h
            # Alternate arm order on consecutive consumers so untouched stretches of belt B can dive underground for poles
            out_first = idx > 0 and (idx % 2 == 1) and not (idx == n_c - 1 and n_c % 2 == 0)
            if out_first:
                n_out = arms(x, ARM_TOP, give, False, B)
                out_cols += range(x, x + n_out)
                n_in = arms(x + n_out, ARM_TOP, sum(take[i] for i in others), True, A, long=True)
                east += range(x + n_out, x + n_out + n_in)
                if n_out + n_in > mw:
                    raise _No
            else:
                n_in = arms(x, ARM_TOP, sum(take[i] for i in others), True, A, long=True)
                east += range(x, x + n_in)
                # The product goes out east of the long arms, so that the two belts of B never meet
                at = x + n_in
                n_out = arms(at, ARM_TOP, give, False, B)
                out_cols += range(at, at + n_out)
                if at + n_out > m.x + mw:
                    raise _No
            took = arms(m.x, arm_low, take[first.item_name], True, c_row)
            if took > mw:
                raise _No
            used[c_row] += range(m.x, m.x + took)

    if max(used[B]) + 1 >= min(out_cols):
        raise _No
    wide = machines[-1].x2

    def lay(y: int, x0: int, x1: int, way: Direction21, role: str = "in_belt") -> None:
        for x in range(x0, x1 + 1):
            plan.entities.append(PlacedEntity(name=belt.belt_name, x=x, y=y, direction=way, role=role))

    def lay_with_pockets(y: int, x0: int, x1: int, busy: set[int], role: str) -> None:
        """Lay belt B going east, turning untouched stretches of 4+ tiles into tunnels so power poles fit inside the belt row."""
        span = belt.max_underground_gap + 1
        x = x0
        while x <= x1:
            if x not in busy:
                end = x
                while end + 1 <= x1 and end + 1 not in busy:
                    end += 1
                if end - x + 1 >= 4 and cfg.allow_logistics:
                    # tunnel from x to min(end, x + span), leaving tiles in between free for poles
                    jump = min(end, x + span)
                    plan.entities.append(PlacedEntity(name=belt.underground_name, x=x, y=y, direction=EAST, io_type="input", role=role))
                    plan.entities.append(PlacedEntity(name=belt.underground_name, x=jump, y=y, direction=EAST, io_type="output", role=role))
                    x = jump + 1
                    continue
            plan.entities.append(PlacedEntity(name=belt.belt_name, x=x, y=y, direction=EAST, role=role))
            x += 1

    def joined_at(x: int, y: int, way: Direction21, items: list[str]) -> None:
        """A belt fed from both sides keeps one thing on each lane."""
        lay(y, x, x, way)
        for item, dy, turn in zip(items, (-1, 1), (SOUTH, NORTH)):
            lay(y + dy, x, x, turn)
            plan.inputs.append(Port(item, "item", (x, y + dy), turn.value, False))

    if far:
        lay(A, 0, max(used[A]), EAST)
        plan.inputs.append(Port(far[0], "item", (0, A), EAST.value, False))
    lay(B, 0, max(used[B]), EAST)
    if len(near) == 2 and joined:
        joined_at(-1, B, EAST, near)
    else:
        for item in near:
            plan.inputs.append(Port(item, "item", (0, B), EAST.value, False))
    lay(c_row, 0, max(used[c_row]), EAST)
    # The consumers' things from the east, the product out east
    if len(others) == 2 and joined:
        lay(A, min(east), wide - 1, WEST)
        joined_at(wide, A, WEST, others)
        lay_with_pockets(B, min(out_cols), wide - 2, set(out_cols), "out_belt")
        for x, io in ((wide - 1, "input"), (wide + 1, "output")):
            plan.entities.append(PlacedEntity(name=belt.underground_name, x=x, y=B, direction=EAST, io_type=io, role="out_belt"))
        if max(out_cols) >= wide - 1:
            raise _No  # no arm drops onto the tunnel
        end = wide + 1
    else:
        lay(A, min(east), wide - 1, WEST)
        for item in others:
            plan.inputs.append(Port(item, "item", (wide - 1, A), WEST.value, False))
        lay_with_pockets(B, min(out_cols), wide - 1, set(out_cols) | {wide - 1}, "out_belt")
        end = wide - 1
    plan.outputs.append(Port(last.item_name, "item", (end, B), EAST.value, False))
    _power(plan, cfg)
    return cropped(plan.entities, plan.inputs, plan.outputs)


def beacon_chain_pieces(stages: list[StagePlan], cfg: StudioConfig) -> list[Piece]:
    """3- or 4-stage beaconed chain in one row over one row of beacons (e.g. gears & pipes -> engines -> chemical science):

        A: [steel (lane 2) | pipe (lane 1)] -->         <-- [adv-circuit | sulfur]
        B: [iron (lane 2)  | gear (lane 1)] -->         --> [chemical-science-pack]
           arms
           [HelperA][HelperB][Prod ...][Cons ...]
           arms
        C:                   [engine-unit] ------------>
           [Beacon][Beacon][Beacon]...

    Every lane carries one item only, so bare factories need no junctions and every machine sits over one beacon row.
    """
    if not 3 <= len(stages) <= 4 or not cfg.allow_long_inserters or cfg.beacon_strategy == BeaconStrategy.NONE:
        return []
    *helpers, prod, cons = stages
    if any(not s.beacon_module or s.fluid_inputs_each or len(s.recipe.results) != 1 or s.recipe.results[0][2] != "item" for s in stages):
        return []
    mw, mh = prod.machine.width, prod.machine.height
    if any(s.machine.width != mw or s.machine.height != mh for s in stages) or mw < 3 or mh < 3:
        return []
    raws = {i for h in helpers for i, _ in h.item_inputs_each}
    made = {h.item_name for h in helpers}
    p_in = {i for i, _ in prod.item_inputs_each}
    outside = p_in - made
    others = [i for i, _ in cons.item_inputs_each if i != prod.item_name]
    if (
        len(raws) != 1 or raws & p_in or not made <= p_in or len(outside) != 1
        or any(len(h.item_inputs_each) != 1 for h in helpers)
        or prod.item_name not in {i for i, _ in cons.item_inputs_each} or len(others) not in (1, 2)
    ):
        return []
    raw_item, out_item = next(iter(raws)), next(iter(outside))
    # Put the busier helper on B (short arm output) and the lighter one on A (long arm output)
    need_p = {i: r for i, r in prod.item_inputs_each}
    ordered = sorted(helpers, key=lambda h: -need_p[h.item_name])
    h_b = ordered[0]
    h_a = ordered[1] if len(ordered) == 2 else None
    belt = BELTS[cfg.belt_tier]
    lane = belt.items_per_sec / 2 * 0.98
    raw_total = sum(h.item_inputs_each[0][1] * h.exact_machines for h in helpers)
    out_total = need_p[out_item] * prod.exact_machines
    if raw_total > lane or out_total > (lane if h_a else 2 * lane):
        return []
    if any(h.required_per_sec > lane * 0.92 for h in helpers) or prod.required_per_sec > lane * 0.92 or cons.required_per_sec > lane * 0.92:
        return []
    for i, r in cons.item_inputs_each:
        if i in others and r * cons.exact_machines > (lane if len(others) == 2 else 2 * lane) * stack_in(cfg, i):
            return []

    seq_stages = [*([] if h_a is None else [h_a]), h_b, prod, cons]
    counts_ranges = [range(1, min(s.machine_count + 2, 16)) for s in seq_stages]
    # Search fewest machines first
    sizes = []
    from itertools import product as _product
    for ns in _product(*counts_ranges):
        wide = mw * sum(ns)
        if wide > MAX_WIDTH:
            continue
        row_s = [s for s, n in zip(seq_stages, ns) for _ in range(n)]
        machines = [
            PlacedEntity(name=s.machine.name, x=mw * k, y=TOP, width=mw, height=mh, quality=cfg.quality, recipe=s.recipe.name,
                         modules={s.machine_module: s.machine.module_slots} if s.machine_module else {}, role="primary")
            for k, s in enumerate(row_s)
        ]
        for start in range(0, -4, -1):
            for count in range((wide - start) // 3, 0, -1):
                beacons = _beacons(start, count, mh, cons, cfg)
                if share([*machines, *beacons], stages, cfg) < SPARE:
                    break
                sizes.append((wide - min(0, start), count, ns, start))
    for _, count, ns, start in sorted(sizes)[:TRIES]:
        for pole_gap in (False, True):
            try:
                piece = _build_chain(seq_stages, ns, stages, h_a, h_b, prod, cons, raw_item, out_item, others, cfg, start, count, pole_gap)
            except _No:
                continue
            if not any(f.users_too_many for f in flows(piece.entities, cfg)):
                return [piece]
    return []


def _build_chain(
    seq_stages: list[StagePlan], ns: tuple[int, ...], stages: list[StagePlan],
    h_a: StagePlan | None, h_b: StagePlan, prod: StagePlan, cons: StagePlan,
    raw_item: str, out_item: str, others: list[str], cfg: StudioConfig, start: int, count: int, pole_gap: bool,
) -> Piece:
    mw, mh = prod.machine.width, prod.machine.height
    arm_low, c_row = TOP + mh, TOP + mh + 1
    belt = BELTS[cfg.belt_tier]
    row_s = [s for s, n in zip(seq_stages, ns) for _ in range(n)]
    n_cons = ns[-1]
    n_pre = len(row_s) - n_cons
    split_at = n_pre + n_cons // 2 if pole_gap and n_cons >= 2 else -1
    if pole_gap and split_at < 0:
        raise _No
    machines, x = [], 0
    for k, s in enumerate(row_s):
        if k == split_at:
            x += 1
        machines.append(
            PlacedEntity(name=s.machine.name, x=x, y=TOP, width=mw, height=mh, quality=cfg.quality, recipe=s.recipe.name,
                         modules={s.machine_module: s.machine.module_slots} if s.machine_module else {}, role="primary")
        )
        x += mw
    beacons = _beacons(start, count, mh, cons, cfg)
    if pole_gap and share([*machines, *beacons], stages, cfg) < SPARE:
        raise _No
    plan = _Plan(entities=[*machines, *beacons])
    config = machine_config(cfg)
    plans = {s.recipe.name: _fewer(s, n) for s, n in zip(seq_stages, ns)}
    of = {s.recipe.name: s for s in stages}
    fast = [
        stage_output(of[m.recipe], config, sum(reaches(b, m) for b in beacons)) / max(1e-9, plans[m.recipe].output_per_sec_each)
        for m in machines
    ]
    # Cap oversized helpers and producers to actual demand (with 8% spare) so arms stay minimal
    for st in [*([] if h_a is None else [h_a]), h_b, prod]:
        cap_s = sum(plans[st.recipe.name].item_out_per_sec_each * fast[k] for k, m in enumerate(machines) if m.recipe == st.recipe.name)
        sc = min(1.0, st.required_per_sec * 1.08 / max(1e-9, cap_s))
        for k, m in enumerate(machines):
            if m.recipe == st.recipe.name:
                fast[k] *= sc

    used_a_left: list[int] = []
    used_b_left: list[int] = []
    used_c: list[int] = []
    east: list[int] = []
    out_cols: list[int] = []

    def arms(ax: int, ay: int, rate: float, take: bool, row: int, long: bool = False) -> int:
        if long:
            name, n = LONG, max(1, int(-(-(rate / inserter_speed(LONG, cfg) - 0.02) // 1)))
        else:
            name, n, cap = choose_inserter(rate, cfg, mw)
            if cap < rate * 0.95:
                raise _No
        pickup = NORTH if (row < ay) == take else SOUTH
        for j in range(n):
            plan.entities.append(PlacedEntity(name=name, x=ax + j, y=ay, direction=pickup, quality=cfg.quality, role="inserter"))
        return n

    for k, m in enumerate(machines):
        s = plans[m.recipe]
        take = {i: r * fast[k] for i, r in s.item_inputs_each}
        give = s.item_out_per_sec_each * fast[k]
        ax = m.x
        if h_a is not None and m.recipe == h_a.recipe.name:
            n_in = arms(ax, ARM_TOP, take[raw_item], True, B)
            used_b_left += range(ax, ax + n_in)
            n_out = arms(ax + n_in, ARM_TOP, give, False, A, long=True)
            used_a_left += range(ax + n_in, ax + n_in + n_out)
            if n_in + n_out > mw:
                raise _No
        elif m.recipe == h_b.recipe.name:
            n_in = arms(ax, ARM_TOP, take[raw_item], True, B)
            n_out = arms(ax + n_in, ARM_TOP, give, False, B)
            used_b_left += range(ax, ax + n_in + n_out)
            if n_in + n_out > mw:
                raise _No
        elif m.recipe == prod.recipe.name:
            # Long arm(s) first (west) so A has a clean gap before the first consumer's long arm
            a_rate = take[out_item] + (take[h_a.item_name] if h_a is not None else 0.0)
            n_a = arms(ax, ARM_TOP, a_rate, True, A, long=True)
            used_a_left += range(ax, ax + n_a)
            n_b = arms(ax + n_a, ARM_TOP, take[h_b.item_name], True, B)
            used_b_left += range(ax + n_a, ax + n_a + n_b)
            if n_a + n_b > mw:
                raise _No
            n_c_out = arms(m.x, arm_low, give, False, c_row)
            if n_c_out > mw:
                raise _No
            used_c += range(m.x, m.x + n_c_out)
        else:
            idx = k - n_pre
            out_first = idx > 0 and (idx % 2 == 1) and not (idx == n_cons - 1 and n_cons % 2 == 0)
            if out_first:
                n_out = arms(ax, ARM_TOP, give, False, B)
                out_cols += range(ax, ax + n_out)
                n_in = arms(ax + n_out, ARM_TOP, sum(take[i] for i in others), True, A, long=True)
                east += range(ax + n_out, ax + n_out + n_in)
                if n_out + n_in > mw:
                    raise _No
            else:
                n_in = arms(ax, ARM_TOP, sum(take[i] for i in others), True, A, long=True)
                east += range(ax, ax + n_in)
                at = ax + n_in
                n_out = arms(at, ARM_TOP, give, False, B)
                out_cols += range(at, at + n_out)
                if at + n_out > m.x + mw:
                    raise _No
            took = arms(m.x, arm_low, take[prod.item_name], True, c_row)
            if took > mw:
                raise _No
            used_c += range(m.x, m.x + took)

    if max(used_a_left) + 1 >= min(east) or max(used_b_left) + 1 >= min(out_cols):
        raise _No
    wide = machines[-1].x2

    def lay(y: int, x0: int, x1: int, way: Direction21, role: str = "in_belt") -> None:
        for bx in range(x0, x1 + 1):
            plan.entities.append(PlacedEntity(name=belt.belt_name, x=bx, y=y, direction=way, role=role))

    def lay_with_pockets(y: int, x0: int, x1: int, busy: set[int], role: str) -> None:
        span = belt.max_underground_gap + 1
        bx = x0
        while bx <= x1:
            if bx not in busy:
                end = bx
                while end + 1 <= x1 and end + 1 not in busy:
                    end += 1
                if end - bx + 1 >= 4 and cfg.allow_logistics:
                    jump = min(end, bx + span)
                    plan.entities.append(PlacedEntity(name=belt.underground_name, x=bx, y=y, direction=EAST, io_type="input", role=role))
                    plan.entities.append(PlacedEntity(name=belt.underground_name, x=jump, y=y, direction=EAST, io_type="output", role=role))
                    bx = jump + 1
                    continue
            plan.entities.append(PlacedEntity(name=belt.belt_name, x=bx, y=y, direction=EAST, role=role))
            bx += 1

    lay(A, 0, max(used_a_left), EAST)
    plan.inputs.append(Port(out_item, "item", (0, A), EAST.value, False, 2 if h_a is not None else 0))
    lay(B, 0, max(used_b_left), EAST)
    plan.inputs.append(Port(raw_item, "item", (0, B), EAST.value, False, 2))
    lay(c_row, min(used_c), max(used_c), EAST)
    lay(A, min(east), wide - 1, WEST)
    for item in others:
        plan.inputs.append(Port(item, "item", (wide - 1, A), WEST.value, False))
    lay_with_pockets(B, min(out_cols), wide - 1, set(out_cols) | {wide - 1}, "out_belt")
    plan.outputs.append(Port(cons.item_name, "item", (wide - 1, B), EAST.value, False))
    _power(plan, cfg)
    return cropped(plan.entities, plan.inputs, plan.outputs)
