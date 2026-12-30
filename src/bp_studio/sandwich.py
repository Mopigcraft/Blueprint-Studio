"""One row of machines between two full rows of beacons, as people build with beacons (circuits, science):

    B B B B B B B B B B B B      beacons: every machine is reached by about three from each side
    T T T T T T T T T T T T      what the machines take, one thing on each lane
    i   o   i   i   i   i        arms
    H > C   H > C   C   C        machines; a helper (H) hands its product to the machine next to it, or puts it on T
    r   i   o   o   o   o        arms
    R R R   U U U U U U U U      R: the helpers' raw item (when they stand at the head) | U: the product, out to the east
    B B B B B B B B B B B B

The plan counts three beacons per machine; here most machines get six or more, so the row needs far fewer machines.
How many it needs is worked out from the beacons that really reach each machine (`beacons.share`).
"""

from __future__ import annotations

import math

from dataclasses import replace

from bp_studio.balance import flows
from bp_studio.beacons import stage_output, machine_config, reaches, share
from bp_studio.catalog import BELTS, get_recipe, stack_in
from bp_studio.models import BeaconStrategy, Direction21, PlacedEntity, StudioConfig
from bp_studio.patterns import _fewer, _No, _Plan, _power
from bp_studio.pieces import Piece, Port, tiles_of
from bp_studio.planner import StagePlan, choose_inserter
from bp_studio.scoring import OBJECTIVE_WEIGHTS
from bp_studio.strips import MAX_WIDTH, cropped

NORTH, EAST, SOUTH, WEST = (Direction21(d) for d in (0, 4, 8, 12))
T, ARM_T, TOP, ARM_U, U = 3, 4, 5, 8, 9  # rows; beacons above (0..2) and below (10..12)
MOST = 40  # machines in one row
BELT_TILES = OBJECTIVE_WEIGHTS["optimize_space"]["extra_belt_tiles"]


def sandwich_pieces(stages: list[StagePlan], cfg: StudioConfig, joined: bool = False) -> list[Piece]:
    """The smallest rows that make what is needed, for one recipe or two (a helper and its consumer); none without beacons.

    `joined`: the things that share the top belt come in from the sides of an extra first tile, each onto its own lane, as
    feed lines of a puzzle can bring them; otherwise they are put on the lanes at the belt's first tile.
    """
    if cfg.beacon_strategy == BeaconStrategy.NONE or not stages or not all(s.beacon_module for s in stages) or len(stages) > 2:
        return []
    if any(s.machine.width != 3 or s.machine.height != 3 or s.fluid_inputs_each or len(s.recipe.results) != 1 for s in stages):
        return []
    last = stages[-1]
    first = stages[0] if len(stages) == 2 else None
    if first is not None and (first.item_name not in {i for i, _ in last.item_inputs_each} or len(first.item_inputs_each) != 1):
        return []
    kinds = ["single"] if first is None else [*ALTERNATE, "head"]
    found: list[Piece] = []
    for kind in kinds:
        # The rows that make enough with the beacons that reach them, fewest machines first; the first that can be built
        tries = []
        for n_h in (range(first.machine_count + 1, 0, -1) if first else [0]):
            for n_c in range(last.machine_count, 0, -1):
                order = _order(kind, n_h, n_c)
                if order is None or len(order.replace("|", "")) > MOST:
                    continue
                machines, beacons, width = _row(order, kind, stages, cfg)
                if width > MAX_WIDTH:
                    continue
                if share([*machines, *beacons], stages, cfg) < 1.0:
                    break  # fewer consumers do not make it either
                tries.append((n_h + n_c, width, n_h, n_c))
        for _, _, n_h, n_c in sorted(tries)[:12]:
            try:
                piece = _build(kind, stages, cfg, n_h, n_c, joined)
            except _No:
                continue
            if any(f.users_too_many for f in flows(piece.entities, cfg)):
                continue  # consumers that could take far more than the helpers make: fewer of them would do
            found.append(piece)
            break
    return sorted(found, key=lambda p: (p.width * p.height, len(p.entities)))


ALTERNATE = ("pairs", "zigzag", "triples", "twins")  # helpers hand their product straight to the consumers beside them


def _order(kind: str, n_h: int, n_c: int) -> str | None:
    """The machines from west to east: H for the helper, C for the consumer, | between groups that hand nothing to each other.

    People build pairs (a cable maker beside each circuit maker), a zigzag where every helper feeds both neighbours, or
    groups of three with one helper for two consumers, or two helpers for one.
    """
    if kind == "single":
        return "C" * n_c
    if kind == "head":
        return "H" * n_h + "C" * n_c
    if kind == "pairs":
        return "|".join(["HC"] * n_c) if n_h == n_c else None
    if kind == "triples":
        return "|".join(["CHC"] * n_h) if n_c == 2 * n_h else None
    if kind == "twins":
        return "|".join(["HCH"] * n_c) if n_h == 2 * n_c else None
    if n_h == n_c + 1:
        return "HC" * n_c + "H"
    if n_c == n_h + 1:
        return "CH" * n_h + "C"
    return "HC" * n_c if n_h == n_c else None


def _groups(order: str) -> list[int]:
    """The group of every machine."""
    out, g = [], 0
    for ch in order:
        if ch == "|":
            g += 1
        else:
            out.append(g)
    return out


def _gaps(order: str, kind: str) -> list[int]:
    """Where each machine starts: a column between a helper and the consumer it hands to."""
    xs, x = [], 0
    names = order.replace("|", "")
    groups = _groups(order)
    for k, m in enumerate(names):
        if k and kind in ALTERNATE and {m, names[k - 1]} == {"H", "C"} and groups[k] == groups[k - 1]:
            x += 1
        if k and kind == "head" and m == "C" and names[k - 1] == "H":
            x += 1
        xs.append(x)
        x += 3
    return xs


def _row(order: str, kind: str, stages: list[StagePlan], cfg: StudioConfig) -> tuple[list[PlacedEntity], list[PlacedEntity], int]:
    """Machines and beacons only: enough to know what the row makes."""
    last = stages[-1]
    first = stages[0] if len(stages) == 2 else None
    xs = _gaps(order, kind)
    machines = []
    for m, x in zip(order.replace("|", ""), xs):
        s = first if m == "H" else last
        assert s is not None
        machines.append(PlacedEntity(name=s.machine.name, x=x, y=TOP, width=3, height=3, quality=cfg.quality, recipe=s.recipe.name,
                                     modules={s.machine_module: s.machine.module_slots} if s.machine_module else {}, role="primary"))
    width = xs[-1] + 3
    beacons = []
    module = last.beacon_module
    for y in (0, U + 1):
        for bx in range(0, width - 2, 3):
            beacons.append(PlacedEntity(name="beacon", x=bx, y=y, width=3, height=3, quality=cfg.quality, modules={module: 2}, role="beacon"))
    return machines, beacons, width


def _build(kind: str, stages: list[StagePlan], cfg: StudioConfig, n_h: int, n_c: int, joined: bool = False) -> Piece:
    last = stages[-1]
    first = stages[0] if len(stages) == 2 else None
    order = _order(kind, n_h, n_c)
    if order is None:
        raise _No
    machines, beacons, width = _row(order, kind, stages, cfg)
    entities = [*machines, *beacons]
    if share(entities, stages, cfg) < 1.0:
        raise _No
    # The arms are sized for what each machine really makes with the beacons that reach it
    config = machine_config(cfg)

    def fast(m: PlacedEntity) -> float:
        """How much faster than planned this machine works with the beacons that really reach it."""
        s = first if first is not None and m.recipe == first.recipe.name else last
        assert s is not None
        plan_each = (h_plan if s is first else c_plan).item_out_per_sec_each
        return stage_output(s, config, sum(reaches(b, m) for b in beacons)) / max(1e-9, plan_each)

    c_plan = _fewer(last, n_c)
    h_plan = _fewer(first, n_h) if first else None
    belt = BELTS[cfg.belt_tier]
    plan = _Plan(entities=list(entities))
    direct = first.item_name if first else ""
    outside = [i for i, _ in last.item_inputs_each if i != direct]  # what the consumers take from T besides the helpers' product
    t_items: list[str] = []
    u_raw: list[str] = []
    if kind != "head":
        t_items = list(dict.fromkeys([*outside, *([first.item_inputs_each[0][0]] if first else [])]))
    else:
        t_items = [*outside]  # and the helpers' product on the other lane
        u_raw = [first.item_inputs_each[0][0]] if first else []
        if len(outside) != 1:
            raise _No
    if len(t_items) > 2 or not t_items:
        raise _No
    # Every thing keeps to one lane of T, unless it is alone there
    lane_cap = belt.items_per_sec / 2
    need_t: dict[str, float] = {}
    for m, s in ((m, h_plan if m.recipe == (first.recipe.name if first else None) else c_plan) for m in machines):
        assert s is not None
        for i, r in s.item_inputs_each:
            if i in t_items:
                need_t[i] = need_t.get(i, 0.0) + r
    alone = len(t_items) == 1 and kind != "head"
    if any(r > (belt.items_per_sec if alone else lane_cap) * (stack_in(cfg, i) if i in outside else 1) * 0.98 for i, r in need_t.items()):
        raise _No
    if kind == "head" and first is not None and h_plan is not None and n_h * h_plan.item_out_per_sec_each > lane_cap * 0.98:
        raise _No  # the helpers' product has one lane of T
    picks_u: list[int] = []
    drops_u: list[int] = []
    drops_t: list[int] = []
    picks_t: list[int] = []
    for m in machines:
        is_h = first is not None and m.recipe == first.recipe.name
        s = h_plan if is_h else c_plan
        assert s is not None
        s = replace(s, item_inputs_each=[(i, r * fast(m)) for i, r in s.item_inputs_each], item_out_per_sec_each=s.item_out_per_sec_each * fast(m))
        top, bottom = [], []  # (rate, picks or drops, onto which belt)
        if kind == "head" and is_h:
            bottom.append(sum(r for _, r in s.item_inputs_each))  # its raw item from U
            top.append(-s.item_out_per_sec_each)  # its product onto T
        elif is_h:
            top.append(sum(r for _, r in s.item_inputs_each))  # its raw item from T; it hands its product on sideways
        else:
            top.append(sum(r for i, r in s.item_inputs_each if i != direct or kind == "head"))
            bottom.append(-s.item_out_per_sec_each)
        for row, rates in ((ARM_T, top), (ARM_U, bottom)):
            at = m.x if row == ARM_T or kind != "head" else m.x
            arms = []
            for rate in rates:
                name, count, cap = choose_inserter(abs(rate), cfg, 3)
                if cap < abs(rate) * 0.95:
                    raise _No
                arms += [(name, rate < 0)] * count
            if len(arms) > 3:
                raise _No
            # Drops on U go to the east end of the machine, off the raw part of U
            if row == ARM_U and arms and arms[0][1]:
                at = m.x + 3 - len(arms)
            for name, out in arms:
                pickup = SOUTH if (row == ARM_T) == out else NORTH  # the side it takes from
                plan.entities.append(PlacedEntity(name=name, x=at, y=row, direction=pickup, quality=cfg.quality, role="inserter"))
                (drops_t if row == ARM_T and out else picks_t if row == ARM_T else picks_u if not out else drops_u).append(at)
                at += 1
    # Hand-overs between a helper and the consumers next to it in its group
    if kind in ALTERNATE and first is not None and h_plan is not None:
        by_x = sorted(machines, key=lambda m: m.x)
        group = _groups(order)

        def near(k: int, recipe: str) -> list[int]:
            return [j for j in (k - 1, k + 1) if 0 <= j < len(by_x) and group[j] == group[k] and by_x[j].recipe == recipe]

        got = [0.0] * len(by_x)
        for k, m in enumerate(by_x):
            if m.recipe != first.recipe.name:
                continue
            takers = near(k, last.recipe.name)
            for j in takers:
                n = by_x[j]
                rate = h_plan.item_out_per_sec_each * fast(m) / len(takers)
                got[j] += rate
                name, count, cap = choose_inserter(rate, cfg, 3)
                if cap < rate * 0.95 or count > 3:
                    raise _No
                gx = m.x - 1 if n.x < m.x else m.x + 3
                for i in range(count):
                    plan.entities.append(PlacedEntity(name=name, x=gx, y=TOP + i, direction=EAST if n.x < m.x else WEST, quality=cfg.quality, role="inserter"))
        # Each consumer must get enough of the helpers' product from its neighbours
        # What the row makes: every consumer as fast as its beacons let it, or as its helpers feed it
        want = next(r for i, r in c_plan.item_inputs_each if i == direct)
        made = sum(min(c_plan.item_out_per_sec_each * fast(m), c_plan.item_out_per_sec_each * got[k] / want) for k, m in enumerate(by_x) if m.recipe == last.recipe.name)
        if made < last.required_per_sec * 1.03:
            raise _No
    # Belts
    for x in range(0, max(picks_t) + 1):  # to the last arm: a belt that runs on to the far edge looks like a way out
        plan.entities.append(PlacedEntity(name=belt.belt_name, x=x, y=T, direction=EAST, role="in_belt"))
    if joined and (kind == "head" or len(t_items) == 2):
        # A belt joined from both sides and not from behind keeps one thing on each lane; the south side is the right lane
        sides = {2: t_items[0]} if kind == "head" else {1: t_items[0], 2: t_items[1]}
        plan.entities.append(PlacedEntity(name=belt.belt_name, x=-1, y=T, direction=EAST, role="in_belt"))
        for lane, item in sides.items():
            y, way = (T - 1, SOUTH) if lane == 1 else (T + 1, NORTH)
            plan.entities.append(PlacedEntity(name=belt.belt_name, x=-1, y=y, direction=way, role="in_belt"))
            plan.inputs.append(Port(item, "item", (-1, y), way.value, False))
    else:
        for item in t_items:
            # Beside the helpers' product, which their arms below T drop on the far (left) lane
            plan.inputs.append(Port(item, "item", (0, T), EAST.value, False, 2 if kind == "head" else 0))
    begin = min(drops_u)
    if u_raw:
        end = max(picks_u)
        if begin < end + 2:
            raise _No
        for x in range(0, end + 1):
            plan.entities.append(PlacedEntity(name=belt.belt_name, x=x, y=U, direction=EAST, role="in_belt"))
        plan.inputs.append(Port(u_raw[0], "item", (0, U), EAST.value, False))
    out = {(x, U): EAST for x in range(begin, width)}
    if last.required_per_sec > belt.items_per_sec / 2 * OUT_LANE * thick_out(last.item_name, cfg):
        out |= _other_lane(drops_u, {t for e in plan.entities for t in tiles_of(e)}, begin)
    for (x, y), way in out.items():
        plan.entities.append(PlacedEntity(name=belt.belt_name, x=x, y=y, direction=way, role="out_belt"))
    plan.outputs.append(Port(last.item_name, "item", (width - 1, U), EAST.value, False))
    _power(plan, cfg)
    return cropped(plan.entities, plan.inputs, plan.outputs)


def thick_out(item: str, cfg: StudioConfig) -> int:
    """How many pieces of the product lie on each other: more than one only on the way to another part of the factory."""
    return stack_in(cfg, item) if item in cfg.stacked else 1


def _other_lane(drops: list[int], taken: set[tuple[int, int]], begin: int) -> dict[tuple[int, int], Direction21]:
    """Every arm drops on the far lane of the bottom belt. Half way along, the belt steps up between the arms and comes back
    from the north onto its own next part: what it brought goes to the near lane, and the arms behind have the far one."""
    best: tuple[int, int] | None = None
    for a in range(begin + 1, max(drops)):
        if any((x, ARM_U) in taken for x in (a, a + 1, a + 2)):
            continue
        worst = max(sum(x < a for x in drops), sum(x > a for x in drops))
        if best is None or worst < best[0]:
            best = worst, a
    if best is None or best[0] > len(drops) * 0.62:
        raise _No
    a = best[1]
    return {(a, U): NORTH, (a, ARM_U): EAST, (a + 1, ARM_U): EAST, (a + 2, ARM_U): SOUTH}  # (a + 1, U) stays: with a belt behind it the next one is joined from the side


STACK = range(2, 7)  # rows one above another
OUT_LANE = 0.9  # of one lane: a few arms do not pack it full (22.5 circuits a second made 21.5 in the game)


def stacked_pieces(cfg: StudioConfig) -> list[Piece]:
    """Several rows one above another, each beacon row between two of them shared: for rates one top belt cannot carry.

    Every row makes its share of the goal and has its own entries and exit on the edges.
    """
    from bp_studio.planner import solve_production_dag

    out: list[tuple[Piece, int]] = []
    lane = BELTS[cfg.belt_tier].items_per_sec / 2
    for n in STACK:
        if cfg.target_items_per_sec / n > 2 * lane * OUT_LANE * thick_out(get_recipe(cfg.target_recipe).results[0][0], cfg):
            continue
        sub = cfg.model_copy(update={"target_items_per_sec": cfg.target_items_per_sec / n})
        try:
            pieces = sandwich_pieces(solve_production_dag(sub).stages, sub)
        except Exception:
            continue
        if not pieces:
            continue
        out.append((pieces[0], n))
    # Longer rows and fewer of them bring fewer belts: that counts as in the score
    whole = [(stack(p, n, U + 1, shared_beacons=True), n) for p, n in out]
    return [p for p, _ in sorted(whole, key=lambda w: w[0].width * w[0].height + BELT_TILES * w[1])]


def stack(one: Piece, n: int, step: int, shared_beacons: bool = False) -> Piece:
    """`n` copies of a piece, each `step` rows below the one before. `shared_beacons`: the copies share a beacon row."""
    entities: list[PlacedEntity] = []
    inputs: list[Port] = []
    outputs: list[Port] = []
    for k in range(n):
        dy = k * step
        for e in one.entities:
            if k and shared_beacons and e.role == "beacon" and e.y == 0:
                continue  # the row below the one before
            entities.append(e.model_copy(update={"y": e.y + dy}))
        inputs += [Port(q.item, q.kind, (q.tile[0], q.tile[1] + dy), q.direction, q.straight, q.lane) for q in one.inputs]
        outputs += [Port(q.item, q.kind, (q.tile[0], q.tile[1] + dy), q.direction, q.straight, q.lane) for q in one.outputs]
    return cropped(entities, inputs, outputs)


def on_sides(p: Piece) -> bool:
    """Every belt and pipe of the piece runs east or west where it starts or ends, so it is led to the left or right edge:
    copies of it can stand one above another."""
    return all(q.direction in (EAST.value, WEST.value) and q.kind == "item" for q in [*p.inputs, *p.outputs])
