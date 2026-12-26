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
from bp_studio.catalog import BELTS
from bp_studio.models import BeaconStrategy, Direction21, PlacedEntity, StudioConfig
from bp_studio.patterns import LONG, _fewer, _No, _Plan, _power
from bp_studio.pieces import Piece, Port
from bp_studio.planner import StagePlan, choose_inserter, inserter_speed
from bp_studio.strips import MAX_WIDTH, cropped

NORTH, EAST, SOUTH, WEST = (Direction21(d) for d in (0, 4, 8, 12))
A, B, ARM_TOP, TOP, ARM_LOW, C, UNDER = 0, 1, 2, 3, 6, 7, 8  # rows
SPARE = 1.02  # the machines make this much more than needed
TRIES = 12  # the smallest rows that make enough, until one can be built


def beacon_pair_pieces(stages: list[StagePlan], cfg: StudioConfig) -> list[Piece]:
    if len(stages) != 2 or not cfg.allow_long_inserters or cfg.beacon_strategy == BeaconStrategy.NONE:
        return []
    first, last = stages
    if any(not s.beacon_module or s.machine.width != 3 or s.machine.height != 3 or s.fluid_inputs_each
           or len(s.recipe.results) != 1 or s.recipe.results[0][2] != "item" for s in stages):
        return []
    others = [i for i, _ in last.item_inputs_each if i != first.item_name]
    if first.item_name not in {i for i, _ in last.item_inputs_each} or len(first.item_inputs_each) not in (2, 3) or len(others) not in (1, 2):
        return []
    sizes = []
    for n_h in range(1, first.machine_count + 3):
        for n_c in range(1, last.machine_count + 3):
            machines = _machines(first, last, n_h, n_c, cfg)
            wide = 3 * (n_h + n_c)
            if wide + 4 > MAX_WIDTH:
                continue
            # The beacons may start to the west of the machines, where there is nothing else in their rows
            for start in range(0, -5, -1):
                for count in range((wide - start) // 3, 0, -1):
                    beacons = _beacons(start, count, last, cfg)
                    if share([*machines, *beacons], stages, cfg) < SPARE:
                        break  # fewer beacons do not make it either
                    sizes.append((wide - min(-1, start), count, n_h, n_c, start))
    for _, count, n_h, n_c, start in sorted(sizes)[:TRIES]:
        try:
            piece = _build(stages, cfg, n_h, n_c, start, count)
        except _No:
            continue
        if not any(f.users_too_many for f in flows(piece.entities, cfg)):
            return [piece]
    return []


def _machines(first: StagePlan, last: StagePlan, n_h: int, n_c: int, cfg: StudioConfig) -> list[PlacedEntity]:
    return [
        PlacedEntity(name=s.machine.name, x=3 * k, y=TOP, width=3, height=3, quality=cfg.quality, recipe=s.recipe.name,
                     modules={s.machine_module: s.machine.module_slots} if s.machine_module else {}, role="primary")
        for k, s in enumerate([first] * n_h + [last] * n_c)
    ]


def _beacons(start: int, count: int, last: StagePlan, cfg: StudioConfig) -> list[PlacedEntity]:
    return [
        PlacedEntity(name="beacon", x=start + 3 * k, y=UNDER, width=3, height=3, quality=cfg.quality, modules={last.beacon_module: 2}, role="beacon")
        for k in range(count)
    ]


def _build(stages: list[StagePlan], cfg: StudioConfig, n_h: int, n_c: int, start: int, count: int) -> Piece:
    first, last = stages
    belt = BELTS[cfg.belt_tier]
    lane = belt.items_per_sec / 2 * 0.98
    machines, beacons = _machines(first, last, n_h, n_c, cfg), _beacons(start, count, last, cfg)
    plan = _Plan(entities=[*machines, *beacons])
    config = machine_config(cfg)
    # What a machine takes and gives at the speed its beacons let it
    plans = {s.recipe.name: _fewer(s, n) for s, n in ((first, n_h), (last, n_c))}
    of = {s.recipe.name: s for s in stages}
    fast = [
        stage_output(of[m.recipe], config, sum(reaches(b, m) for b in beacons)) / max(1e-9, plans[m.recipe].output_per_sec_each)
        for m in machines
    ]
    h, c = plans[first.recipe.name], plans[last.recipe.name]
    raw = [i for i, _ in sorted(first.item_inputs_each, key=lambda t: -t[1])]
    far = raw[2:]  # the rarest of three comes by long arm
    near = raw[:2]
    others = [i for i, _ in last.item_inputs_each if i != first.item_name]
    # Each thing keeps to one lane
    for s, n, items in ((first, n_h, raw), (last, n_c, others)):
        for i, r in plans[s.recipe.name].item_inputs_each:
            if i in items and r * n > lane:
                raise _No
    if last.required_per_sec > lane * 0.92 or first.required_per_sec > lane * 0.92:
        raise _No

    used: dict[int, list[int]] = {A: [], B: [], C: []}  # belt row -> columns the arms work on
    east: list[int] = []  # columns of A the consumers take from
    out_cols: list[int] = []  # columns of B they put their product on

    def arms(x: int, y: int, rate: float, take: bool, row: int, long: bool = False) -> int:
        """Arms from column `x` of arm row `y` to or from the belt in `row`; how many columns they take."""
        if long:
            name, n = LONG, max(1, int(-(-(rate / inserter_speed(LONG, cfg) - 0.02) // 1)))
        else:
            name, n, cap = choose_inserter(rate, cfg, 3)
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
            if x + n > m.x + 3:
                raise _No
            n = arms(m.x, ARM_LOW, give, False, C)
            used[C] += range(m.x, m.x + n)
        else:
            n = arms(x, ARM_TOP, sum(take[i] for i in others), True, A, long=True)
            east.append(x)
            # The product goes out east of the long arms, so that the two belts of B never meet
            at = x + n
            n = arms(at, ARM_TOP, give, False, B)
            out_cols += range(at, at + n)
            if at + n > m.x + 3:
                raise _No
            took = arms(m.x, ARM_LOW, take[first.item_name], True, C)
            used[C] += range(m.x, m.x + took)

    wide = 3 * len(machines)

    def lay(y: int, x0: int, x1: int, way: Direction21, role: str = "in_belt") -> None:
        for x in range(x0, x1 + 1):
            plan.entities.append(PlacedEntity(name=belt.belt_name, x=x, y=y, direction=way, role=role))

    def joined(x: int, y: int, way: Direction21, items: list[str]) -> None:
        """A belt fed from both sides keeps one thing on each lane."""
        lay(y, x, x, way)
        for item, dy, turn in zip(items, (-1, 1), (SOUTH, NORTH)):
            lay(y + dy, x, x, turn)
            plan.inputs.append(Port(item, "item", (x, y + dy), turn.value, False))

    if far:
        lay(A, 0, max(used[A]), EAST)
        plan.inputs.append(Port(far[0], "item", (0, A), EAST.value, False))
    lay(B, 0, max(used[B]), EAST)
    joined(-1, B, EAST, near)
    lay(C, 0, max(used[C]), EAST)
    # The consumers' things from the east, the product out east
    if len(others) == 2:
        lay(A, min(east), wide - 1, WEST)
        joined(wide, A, WEST, others)
        lay(B, min(out_cols), wide - 2, EAST, "out_belt")
        for x, io in ((wide - 1, "input"), (wide + 1, "output")):
            plan.entities.append(PlacedEntity(name=belt.underground_name, x=x, y=B, direction=EAST, io_type=io, role="out_belt"))
        if max(out_cols) >= wide - 1:
            raise _No  # no arm drops onto the tunnel
        end = wide + 1
    else:
        lay(A, min(east), wide - 1, WEST)
        plan.inputs.append(Port(others[0], "item", (wide - 1, A), WEST.value, False))
        lay(B, min(out_cols), wide - 1, EAST, "out_belt")
        end = wide - 1
    plan.outputs.append(Port(last.item_name, "item", (end, B), EAST.value, False))
    _power(plan, cfg)
    return cropped(plan.entities, plan.inputs, plan.outputs)
