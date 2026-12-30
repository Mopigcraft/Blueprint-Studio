"""A cell that makes its intermediates at the head of its own corridor, as people build logistic science.

    raw ─┐ I g I │ S S S S S ─┐          up:   feeders, then consumers
         ┘ i L i │ L o L o L o│          inserters (L = long arm over the near belt)
    R >>>>>>     │ A >>>>>>>>>v          raw belt of the up feeders | exit belt of the up consumers
      M >>>>>>>>>>>>>>>>>>>>  v          the shared belt: up feeders fill one lane, down feeders the other
    R2 >>>>>     │ C >>>>>>>>>>> out     raw belt of the down feeders | exit belt of the down consumers
         i L     │ L o L o L o
         G g B   │ S S S S S S           g: inserter that hands over sideways, from a helper (gears) to its neighbour

Every consumer reaches the shared belt M with a long arm and drops its product on the near belt. The feeders pick their
raw items from the near belt and drop their product on M with a long arm, so each side's product lands on its own lane.
Helpers (an ingredient of a feeder that is made inside, such as gears) stand right next to the feeder they hand to.
The free-form engine and the patterns of `patterns.py` cannot build this: they hold at most two recipes in one cell.
"""

from __future__ import annotations

from dataclasses import replace
from itertools import permutations, product
import math

from bp_studio.catalog import BELTS, inserter_speed, stack_in
from bp_studio.models import PlacedEntity, StudioConfig
from bp_studio.patterns import EAST, LONG, NORTH, SOUTH, WEST, _No, _Plan, _power
from bp_studio.pieces import Piece, Port
from bp_studio.planner import StagePlan, choose_inserter
from bp_studio.strips import MAX_WIDTH, cropped


HELPER_SPARE = 1.05  # what a helper must make beyond the need of the feeders next to it
LONG_EASY = 0.85  # how busy a long arm that feeds a machine working all the time may be planned (it starved at 88%)


def feeder_pieces(stages: list[StagePlan], cfg: StudioConfig) -> list[Piece]:
    """Every way that fits, smallest first; none when the recipes do not have this shape."""
    try:
        roles = _roles(stages)
    except _No:
        return []
    found = []
    # A feeder that is busy all the time may need more arms than fit in front of it: one more machine, each less busy
    # A helper that works all the time is not enough in the game: one more of it, too
    grow = [f.item_name for f in roles[0]] + list(roles[1])
    for extra in product((0, 1), repeat=len(grow)):
        more = [replace(s, machine_count=s.machine_count + extra[grow.index(s.item_name)]) if s.item_name in grow else s for s in stages]
        roles = _roles(more)
        for flip in (False, True):
            for split in _splits(more[-1].machine_count):
                # People feed a feeder that works all the time from one helper that works all the time: the game decides
                for build in (_build, _build_two, lambda *a: _build_two(*a, spare=1.0)):
                    try:
                        found.append(build(more, roles, cfg, flip, split))
                    except _No:
                        continue
    found.sort(key=lambda p: (p.width * p.height, len(p.entities)))
    seen, best = set(), []
    for p in found:
        if (p.width, p.height) not in seen:
            seen.add((p.width, p.height))
            best.append(p)
    return best[:3]


def feeder_shape(stages: list[StagePlan]) -> bool:
    """Whether the recipes have the shape of this cell, before anything is built."""
    try:
        _roles(stages)
    except _No:
        return False
    return True


def _roles(stages: list[StagePlan]) -> tuple[list[StagePlan], dict[str, StagePlan]]:
    """The two feeders (one per lane of M) and the helpers by item. Anything else does not fit."""
    if len(stages) < 3:
        raise _No
    if any(len(s.recipe.results) != 1 or s.recipe.results[0][2] != "item" or s.fluid_inputs_each or s.beacon_module for s in stages):
        raise _No
    last, made = stages[-1], {s.item_name: s for s in stages[:-1]}
    wants = [i for i, _ in last.item_inputs_each]
    if len(wants) != 2 or any(i not in made for i in wants) or last.machine_count < 2:
        raise _No  # the shared belt has two lanes, one for each feeder's product
    feeders = [made[i] for i in wants]
    helpers = {i: s for i, s in made.items() if i not in wants}
    for h in helpers.values():
        if any(i in made for i, _ in h.item_inputs_each):
            raise _No  # three levels deep
        if not any(h.item_name in {i for i, _ in f.item_inputs_each} for f in feeders):
            raise _No
    return feeders, helpers


def _splits(n: int) -> list[tuple[int, int]]:
    """Consumers above and below the corridor."""
    half = n // 2
    # The rows of feeders can differ in length, so the consumers may need to be shared unevenly to end together
    return list(dict.fromkeys((n - k, k) for k in (half, n - half, half - 1, n - half + 1, half - 2, n - half + 2) if 0 < k < n))


def _rate(s: StagePlan, per_machine: float) -> float:
    """What one machine really has to move: the plan has a little to spare."""
    return per_machine * min(1.0, 1.03 * s.exact_machines / s.machine_count)


def _row(feeder: StagePlan, helpers: dict[str, StagePlan], share: dict[str, int], spare: float = HELPER_SPARE) -> list[tuple[StagePlan, list[int], float]]:
    """Machines of one side from left to right, each with the neighbours it hands to (-1 left, 1 right) and its load.

    Every feeder needs every helper item next to it; a helper between two feeders shares its output between them.
    """
    needs = [i for i, _ in feeder.item_inputs_each if i in helpers]
    pool = [feeder] * feeder.machine_count + [helpers[i] for i in needs for _ in range(share.get(i, 0))]
    if len(pool) > 7:
        raise _No
    for order in dict.fromkeys(permutations(range(len(pool)))):
        line = [pool[k] for k in order]
        ok = True
        given: dict[int, float] = {}
        for k, s in enumerate(line):
            if s is not feeder:
                continue
            for item in needs:
                # What the feeder uses, with a little to spare: a helper that has to work all the time made 90% in Factorio
                demand = next(r for i, r in s.item_inputs_each if i == item) * min(1.0, s.exact_machines / s.machine_count) * spare
                near = [j for j in (k - 1, k + 1) if 0 <= j < len(line) and line[j].item_name == item]
                # A helper may work harder than planned for its own stage: its whole speed is there to share
                left = sum(max(0.0, line[j].item_out_per_sec_each - given.get(j, 0.0)) for j in near)
                if left < demand * 0.98:
                    ok = False
                    break
                for j in near:  # take from the first neighbour first
                    take = min(demand, line[j].item_out_per_sec_each - given.get(j, 0.0))
                    given[j] = given.get(j, 0.0) + max(0.0, take)
                    demand -= max(0.0, take)
            if not ok:
                break
        if ok and all(given.get(k, 0.0) > 0 for k, s in enumerate(line) if s is not feeder):
            out = []
            for k, s in enumerate(line):
                if s is feeder:
                    out.append((s, [], min(1.0, 1.03 * s.exact_machines / s.machine_count)))
                else:
                    # What this helper actually has to craft for its adjacent feeders (not the average across both sides)
                    load = min(1.0, given[k] * 1.03 / max(1e-9, s.item_out_per_sec_each))
                    out.append((s, [d for d in (-1, 1) if 0 <= k + d < len(line) and line[k + d] is feeder], load))
            return out
    raise _No


def _build(stages: list[StagePlan], roles: tuple[list[StagePlan], dict[str, StagePlan]], cfg: StudioConfig, flip: bool, split: tuple[int, int]) -> Piece:
    last = stages[-1]
    feeders, helpers = roles
    if flip:
        feeders = feeders[::-1]
    # Helpers of an item that both feeders need are shared out; the rest go to the one feeder that needs it
    users = {i: [k for k, f in enumerate(feeders) if i in {n for n, _ in f.item_inputs_each}] for i in helpers}
    shares: list[list[dict[str, int]]] = [[{}], [{}]]
    for item, ks in users.items():
        total = helpers[item].machine_count
        options = [(total, 0), (0, total)] if len(ks) == 1 else [(a, total - a) for a in range(1, total)]
        options = [o for o in options if all((o[k] > 0) == (k in ks) for k in (0, 1))]
        if not options:
            raise _No
        shares = [[{**a, item: o[0]} for a in shares[0] for o in options], [{**b, item: o[1]} for b in shares[1] for o in options]]
    # Pair the options again: the same split on both sides
    pairs = [(shares[0][k], shares[1][k]) for k in range(len(shares[0]))]
    rows = None
    for up_share, down_share in pairs:
        try:
            rows = (_row(feeders[0], helpers, up_share), _row(feeders[1], helpers, down_share))
            break
        except _No:
            continue
    if rows is None:
        raise _No

    belt = BELTS[cfg.belt_tier].belt_name
    plan = _Plan()
    long_speed = inserter_speed(LONG, cfg)
    raws = []
    for side in (0, 1):
        line = rows[side]
        raws.append(sorted({i for s, _, _ in line for i, _ in s.item_inputs_each if i not in helpers}))
        if len(raws[side]) > 2:
            raise _No
    # A raw belt with two items is fed from both of its sides at its head; only one side can have that
    if len(raws[0]) == 2 and len(raws[1]) == 2:
        raise _No
    double = 1 if len(raws[1]) == 2 else 0 if len(raws[0]) == 2 else None
    # The item both raw belts carry comes in once and is split inside (logistic science: iron for both sides)
    shared = None
    if double is not None and len(raws[1 - double]) == 1 and raws[1 - double][0] in raws[double] and cfg.belt_tier in SPLITTERS:
        shared = raws[1 - double][0]

    up_y = (-4, -1, 0)  # machine top, inserter row, near belt
    down_y = (4, 3, 2)
    M = 1
    starts: list[int] = []
    ends: list[int] = []
    for side in (0, 1):
        top, ins, near = up_y if side == 0 else down_y
        away = NORTH if side == 0 else SOUTH  # from the inserters towards the machines
        toward = SOUTH if side == 0 else NORTH  # towards the corridor
        # A free column at the head for the belt that comes in from above or below; the side fed by the T needs none (`_raw_belt`)
        x = 1 if shared or side != double else 0
        x0 = x
        line = rows[side]
        for k, (s, gives, load) in enumerate(line):
            m = s.machine
            if k and (gives and -1 in gives or line[k - 1][1] and 1 in line[k - 1][1]):
                x += 1  # a column for the inserters that hand over sideways
            plan.entities.append(PlacedEntity(name=m.name, x=x, y=top, width=m.width, height=m.height, direction=NORTH, quality=cfg.quality, recipe=s.recipe.name, role="primary"))
            at = x
            # Raw items from the near belt (sized for what this machine really makes, not the stage average)
            raw_rate = sum(r * load for i, r in s.item_inputs_each if i not in helpers)
            if raw_rate > 0:
                name, count, cap = choose_inserter(raw_rate, cfg, m.width)
                if cap < raw_rate * 0.95:
                    raise _No
                for _ in range(count):
                    plan.entities.append(PlacedEntity(name=name, x=at, y=ins, direction=toward, quality=cfg.quality, role="inserter"))
                    plan.used.setdefault(near, []).append(at)
                    at += 1
            if s in feeders:
                count = max(1, math.ceil(_rate(s, s.item_out_per_sec_each) / long_speed - 0.02))
                for _ in range(count):
                    plan.entities.append(PlacedEntity(name=LONG, x=at, y=ins, direction=away, quality=cfg.quality, role="inserter"))
                    plan.used.setdefault(M, []).append(at)
                    at += 1
            if at > x + m.width:
                raise _No
            for d in gives:
                rate = s.item_out_per_sec_each * load / len(gives)
                name, count, cap = choose_inserter(rate, cfg, m.height)
                if cap < rate * 0.95:
                    raise _No
                gx = x - 1 if d < 0 else x + m.width
                for j in range(count):
                    plan.entities.append(PlacedEntity(name=name, x=gx, y=top + j, direction=EAST if d < 0 else WEST, quality=cfg.quality, role="inserter"))
            x += m.width
        # The raw belt: from the head to the last feeder that picks from it
        picks = plan.used.get(near, [])
        if not picks:
            raise _No
        if shared:
            for bx in range(0, max(picks) + 1):
                plan.entities.append(PlacedEntity(name=belt, x=bx, y=near, direction=EAST, role="in_belt"))
        elif raws[side]:
            _raw_belt(plan, near, raws[side], x0, max(picks), belt, side, side == double)
        # Consumers right after, unless the raw belt would run into their exit belt
        starts.append(x if max(picks) < x - 1 else x + 1)
    if shared:
        _split_feed(plan, shared, [i for i in raws[double] if i != shared][0], double, belt, SPLITTERS[cfg.belt_tier])
    n_up, n_down = split
    width = last.machine.width
    exits = []
    for side, n in ((0, n_up), (1, n_down)):
        top, ins, near = up_y if side == 0 else down_y
        away = NORTH if side == 0 else SOUTH
        toward = SOUTH if side == 0 else NORTH
        x = starts[side]
        take = sum(_rate(last, r) for _, r in last.item_inputs_each)
        give = _rate(last, last.item_out_per_sec_each)
        n_in = max(1, math.ceil(take / long_speed - 0.02))
        o_name, n_out, cap = choose_inserter(give, cfg, width)
        if n_in + n_out > width or cap < give * 0.95:
            raise _No
        for _ in range(n):
            plan.entities.append(PlacedEntity(name=last.machine.name, x=x, y=top, width=width, height=last.machine.height, direction=NORTH, quality=cfg.quality, recipe=last.recipe.name, role="primary"))
            at = x
            for _ in range(n_in):
                plan.entities.append(PlacedEntity(name=LONG, x=at, y=ins, direction=toward, quality=cfg.quality, role="inserter"))
                plan.used.setdefault(M, []).append(at)
                at += 1
            for _ in range(n_out):
                plan.entities.append(PlacedEntity(name=o_name, x=at, y=ins, direction=away, quality=cfg.quality, role="inserter"))
                at += 1
            x += width
        exits.append((starts[side], x - 1))
        ends.append(x - 1)
    if max(ends) - min(e.x for e in plan.entities) > MAX_WIDTH:
        raise _No
    # The shared belt: from the first feeder's arm to the last consumer's arm, never into the merge column
    used_m = plan.used[M]
    right = max(ends) + 1
    if max(used_m) >= right - 1:
        raise _No
    for x in range(min(used_m), max(used_m) + 1):
        plan.entities.append(PlacedEntity(name=belt, x=x, y=M, direction=EAST, role="in_belt"))
    # Exit belts: the upper one turns down at the end and joins the lower one from the side
    (a0, _), (c0, _) = exits
    for x in range(a0, right):
        plan.entities.append(PlacedEntity(name=belt, x=x, y=0, direction=EAST, role="out_belt"))
    plan.entities += [PlacedEntity(name=belt, x=right, y=y, direction=SOUTH, role="out_belt") for y in (0, 1)]
    for x in range(c0, right + 1):
        plan.entities.append(PlacedEntity(name=belt, x=x, y=2, direction=EAST, role="out_belt"))
    plan.outputs.append(Port(last.item_name, "item", (right, 2), EAST.value, False))
    _power(plan, cfg)
    return cropped(plan.entities, plan.inputs, plan.outputs)


def _raw_belt(plan: _Plan, y: int, items: list[str], head: int, tail: int, belt: str, side: int, double: bool) -> None:
    """The raw belt of one side, coming in at the left.

    One item: the belt turns in from outside the piece (from above or below), past the free column at its head.
    Two items: a T at the very left, one item from above and one from below, each onto its own lane.
    """
    if not double:
        x = head - 1
        for bx in range(x, tail + 1):
            plan.entities.append(PlacedEntity(name=belt, x=bx, y=y, direction=EAST, role="in_belt"))
        # Coming from outside: down from the top edge for the upper side, up from the bottom for the lower one
        plan.inputs.append(Port(items[0], "item", (x, y), (SOUTH if side == 0 else NORTH).value, False))
        return
    x = 0
    for bx in range(x, tail + 1):
        plan.entities.append(PlacedEntity(name=belt, x=bx, y=y, direction=EAST, role="in_belt"))
    # Entries above and below the head of the belt, each sideloads onto its own lane
    for dy, turn, item in ((-1, SOUTH, items[0]), (1, NORTH, items[1])):
        plan.entities.append(PlacedEntity(name=belt, x=x - 1, y=y + dy, direction=turn, role="in_belt"))
        plan.inputs.append(Port(item, "item", (x - 1, y + dy), turn.value, False))
    plan.entities.append(PlacedEntity(name=belt, x=x - 1, y=y, direction=EAST, role="in_belt"))


SPLITTERS = {"transport-belt": "splitter", "fast-transport-belt": "fast-splitter", "express-transport-belt": "express-splitter", "turbo-transport-belt": "turbo-splitter"}


def _split_feed(plan: _Plan, shared: str, other: str, double: int, belt: str, splitter: str) -> None:
    """One entry for the item both raw belts carry, split at the head; the other item of the double belt joins from the side.

    Double belt below (y=2):            Double belt above (y=0):
        ►S►►► raw belt above (y=0)          ┌►►► other item from above (0,-1)
         S▼   onto the near lane below      S►►► double belt (y=0)
         ►►►► double belt (y=2)             S▲   onto its near lane
          ▲   other item from below (0,3)   ►►►► raw belt below (y=2)
    """
    top = 0 if double == 1 else 1  # upper tile of the splitter
    plan.entities.append(PlacedEntity(name=splitter, x=-1, y=top, width=1, height=2, direction=EAST, role="in_belt"))
    plan.inputs.append(Port(shared, "item", (-1, top), EAST.value, False))
    # The splitter's output that does not run into a raw belt turns onto the double belt from the side
    if double == 1:
        plan.entities.append(PlacedEntity(name=belt, x=0, y=1, direction=SOUTH, role="in_belt"))
        plan.entities.append(PlacedEntity(name=belt, x=0, y=3, direction=NORTH, role="in_belt"))
        plan.inputs.append(Port(other, "item", (0, 3), NORTH.value, False))
    else:
        plan.entities.append(PlacedEntity(name=belt, x=0, y=1, direction=NORTH, role="in_belt"))
        plan.entities.append(PlacedEntity(name=belt, x=0, y=-1, direction=SOUTH, role="in_belt"))
        plan.inputs.append(Port(other, "item", (0, -1), SOUTH.value, False))


def _build_two(
    stages: list[StagePlan], roles: tuple[list[StagePlan], dict[str, StagePlan]], cfg: StudioConfig, flip: bool, split: tuple[int, int], spare: float = HELPER_SPARE,
) -> Piece:
    """The same cell around a corridor of two belts, as people build logistic science:

        S S S │ C C C C C C          up:   feeders and helpers, then consumers
        L r   │ r L r L r L          up arms: L long, r regular
        . P P P P P P P P P          P: the feeders' products, one lane each; consumers take from it
        R R R │ O O O O O O O O out  R: raw items of the feeders | O: what the consumers make
        r L   │ r L r L r L
        S S   │ C C C C C C

    Up feeders reach the raw belt with a long arm and drop on P with a short one; down feeders the other way round, so
    each side's product lands on its own lane of P. Consumers above take from P and drop on O with a long arm; below,
    they drop on O and reach P with a long arm. A row less than `_build`, which keeps a third belt for the raw items.
    """
    last = stages[-1]
    feeders, helpers = roles
    if flip:
        feeders = feeders[::-1]
    users = {i: [k for k, f in enumerate(feeders) if i in {n for n, _ in f.item_inputs_each}] for i in helpers}
    shares: list[list[dict[str, int]]] = [[{}], [{}]]
    for item, ks in users.items():
        total = helpers[item].machine_count
        options = [(total, 0), (0, total)] if len(ks) == 1 else [(a, total - a) for a in range(1, total)]
        options = [o for o in options if all((o[k] > 0) == (k in ks) for k in (0, 1))]
        if not options:
            raise _No
        shares = [[{**a, item: o[0]} for a in shares[0] for o in options], [{**b, item: o[1]} for b in shares[1] for o in options]]
    rows = None
    for up_share, down_share in zip(shares[0], shares[1]):
        try:
            rows = (_row(feeders[0], helpers, up_share, spare), _row(feeders[1], helpers, down_share, spare))
            break
        except _No:
            continue
    if rows is None:
        raise _No

    belt_spec = BELTS[cfg.belt_tier]
    belt = belt_spec.belt_name
    long_speed = inserter_speed(LONG, cfg)
    P, Q = 0, 1  # the feeders' products, and raw items then the consumers' products
    raws = sorted({i for side in rows for s, _, _ in side for i, _ in s.item_inputs_each if i not in helpers})
    if not 1 <= len(raws) <= 2:
        raise _No
    # Every raw item keeps to one lane of Q
    for item in raws:
        need = sum(r * load for side in rows for s, _, load in side for i, r in s.item_inputs_each if i == item)
        if need > belt_spec.items_per_sec / 2 * stack_in(cfg, item) * 0.98:
            raise _No
    plan = _Plan()
    tops = (-4, 3)
    arms = (-1, 2)
    picks: list[int] = []
    drops: list[int] = []
    starts: list[int] = []
    for side in (0, 1):
        top, ins = tops[side], arms[side]
        away, toward = (NORTH, SOUTH) if side == 0 else (SOUTH, NORTH)
        x = 0
        line = rows[side]
        for k, (s, gives, load) in enumerate(line):
            m = s.machine
            if k and (gives and -1 in gives or line[k - 1][1] and 1 in line[k - 1][1]):
                x += 1
            plan.entities.append(PlacedEntity(name=m.name, x=x, y=top, width=m.width, height=m.height, direction=NORTH, quality=cfg.quality, recipe=s.recipe.name, role="primary"))
            at = x
            # Raw items sized for what this machine really makes for its neighbours
            raw_rate = sum(r * load for i, r in s.item_inputs_each if i not in helpers)
            if raw_rate > 0:
                if side == 0:  # Q is the far belt; a long arm that picks two things from a belt needs room to spare
                    name, count = LONG, max(1, math.ceil(raw_rate / (long_speed * LONG_EASY)))
                else:
                    name, count, cap = choose_inserter(raw_rate, cfg, m.width)
                    if cap < raw_rate * 0.95:
                        raise _No
                for _ in range(count):
                    plan.entities.append(PlacedEntity(name=name, x=at, y=ins, direction=toward, quality=cfg.quality, role="inserter"))
                    picks.append(at)
                    at += 1
            if s in feeders:
                give = _rate(s, s.item_out_per_sec_each)
                if side == 0:  # P is the near belt
                    name, count, cap = choose_inserter(give, cfg, m.width)
                    if cap < give * 0.95:
                        raise _No
                else:
                    name, count = LONG, max(1, math.ceil(give / long_speed - 0.02))
                for _ in range(count):
                    plan.entities.append(PlacedEntity(name=name, x=at, y=ins, direction=away, quality=cfg.quality, role="inserter"))
                    drops.append(at)
                    at += 1
            if at > x + m.width:
                raise _No
            for d in gives:
                rate = s.item_out_per_sec_each * load / len(gives)
                name, count, cap = choose_inserter(rate, cfg, m.height)
                if cap < rate * 0.95:
                    raise _No
                gx = x - 1 if d < 0 else x + m.width
                for j in range(count):
                    plan.entities.append(PlacedEntity(name=name, x=gx, y=top + j, direction=EAST if d < 0 else WEST, quality=cfg.quality, role="inserter"))
            x += m.width
        starts.append(x)
    if not picks or not drops:
        raise _No
    raw_end = max(picks)
    # The consumers' part of Q starts after the raw part ends, with a free tile between them; each side right after its
    # own feeders, its first drops on Q moved to the right where they would land on the raw part
    begin = raw_end + 2
    n_up, n_down = split
    width = last.machine.width
    take = sum(_rate(last, r) for _, r in last.item_inputs_each)
    give = _rate(last, last.item_out_per_sec_each)
    long_in = max(1, math.ceil(take / long_speed - 0.02))
    long_out = max(1, math.ceil(give / long_speed - 0.02))
    in_name, n_in, cap_in = choose_inserter(take, cfg, width)
    out_name, n_out, cap_out = choose_inserter(give, cfg, width)
    if cap_in < take * 0.95 or cap_out < give * 0.95 or n_in + long_out > width or long_in + n_out > width:
        raise _No
    takes: list[int] = []
    outs: list[int] = []
    ends = []
    for side, n in ((0, n_up), (1, n_down)):
        top, ins = tops[side], arms[side]
        away, toward = (NORTH, SOUTH) if side == 0 else (SOUTH, NORTH)
        x = starts[side]
        for _ in range(n):
            # Above: a short arm takes from P, a long one drops on O; below: a short arm drops on O, a long one takes from P
            arms_here = [(in_name, n_in, toward, takes), (LONG, long_out, away, outs)] if side == 0 else [(LONG, long_in, toward, takes), (out_name, n_out, away, outs)]
            # The arms that drop on O go last, off the raw part of Q: the machine moves right only as far as that needs
            x = max(x, begin - width + arms_here[1][1])
            plan.entities.append(PlacedEntity(name=last.machine.name, x=x, y=top, width=width, height=last.machine.height, direction=NORTH, quality=cfg.quality, recipe=last.recipe.name, role="primary"))
            at = x
            for k, (name, count, way, used) in enumerate(arms_here):
                if k == 1:
                    at = max(at, min(x + width - count, begin))  # off the raw part, when the machine allows it
                for _ in range(count):
                    plan.entities.append(PlacedEntity(name=name, x=at, y=ins, direction=way, quality=cfg.quality, role="inserter"))
                    used.append(at)
                    at += 1
            x += width
        ends.append(x - 1)
    if max(ends) - min(e.x for e in plan.entities) > MAX_WIDTH:
        raise _No
    right = max(ends) + 1
    # P: from the first drop of a feeder to the last consumer that takes from it
    if min(drops) > min(takes):
        raise _No
    for x in range(min(drops), max(takes) + 1):
        plan.entities.append(PlacedEntity(name=belt, x=x, y=P, direction=EAST, role="in_belt"))
    # Q: raw items from the left edge to the last feeder that picks them, then the consumers' products to the exit
    if len(raws) == 1:
        for bx in range(-1, raw_end + 1):
            plan.entities.append(PlacedEntity(name=belt, x=bx, y=Q, direction=EAST, role="in_belt"))
        plan.inputs.append(Port(raws[0], "item", (-1, Q), EAST.value, False))
    else:
        _raw_belt(plan, Q, raws, 0, raw_end, belt, 0, True)
    if min(outs) < begin:
        raise _No
    for x in range(begin, right + 1):
        plan.entities.append(PlacedEntity(name=belt, x=x, y=Q, direction=EAST, role="out_belt"))
    plan.outputs.append(Port(last.item_name, "item", (right, Q), EAST.value, False))
    _power(plan, cfg)
    return cropped(plan.entities, plan.inputs, plan.outputs)
