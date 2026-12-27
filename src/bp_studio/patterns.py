"""Cells built the way people build them: rows of machines facing a shared belt corridor.

    AAA AAA AAA      producers, when they can hand over directly
     v   v   v
    BBB BBB BBB
    i o i o i o      inserters, always in the same order
    >>>>>>>>>>>      ingredients, one per lane
    >>>>>>>>>>>      product
    i o i o i o      the far belt is reached by long-handed inserters
    BBB BBB BBB

The free-form engine finds tight layouts for a few machines, but it does not see that one belt can serve both sides.
These layouts compete with the others in `cells.CellSearch` and have to pass the same checks and tests in Factorio.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from itertools import product
import math

from ortools.sat.python import cp_model

from bp_studio.beacons import share, thinned
from bp_studio.catalog import BELTS, POLES, get_fluidbox_ports, inserter_speed
from bp_studio.layout import _place_beacons, gap_pole
from bp_studio.models import Direction21, PlacedEntity, StudioConfig
from bp_studio.pieces import Piece, Port, Tile, tiles_of
from bp_studio.planner import StagePlan, choose_inserter
from bp_studio.poles import pole_way
from bp_studio.strips import MAX_WIDTH, cropped

NORTH, EAST, SOUTH, WEST = (Direction21(d) for d in (0, 4, 8, 12))
POLE = POLES["medium-electric-pole"]
LONG = "long-handed-inserter"


@dataclass
class _Need:
    """Inserters every machine of a row has on one side."""

    items: list[str]
    name: str
    count: int
    belt: int  # 0 = the belt next to the inserters, 1 = the one behind it
    out: bool = False


@dataclass
class _Plan:
    """Everything placed so far. `y` grows downwards, the corridor starts at 0."""

    entities: list[PlacedEntity] = field(default_factory=list)
    inputs: list[Port] = field(default_factory=list)
    outputs: list[Port] = field(default_factory=list)
    used: dict[int, list[int]] = field(default_factory=dict)  # belt row -> columns an inserter works on


class _No(Exception):
    """This pattern does not fit this recipe."""


def pattern_pieces(stages: list[StagePlan], cfg: StudioConfig, tight: bool = False) -> list[Piece]:
    """Every pattern that fits a cell with one recipe, or two with the first one handing over to the second; smallest first.

    `tight`: also with the exact number of machines (a whole factory in one piece). Cells of a puzzle keep the planner's
    count: smaller cells there made the search split logistic science worse (594 tiles instead of 572)."""
    from bp_studio import two_results  # it builds on this module

    if two_results.fits(stages):
        return two_results.two_result_pieces(stages, cfg, tight)
    return [piece for piece, _, _ in _ranked(stages, cfg, tight)]


def turned_pieces(stages: list[StagePlan], cfg: StudioConfig) -> list[Piece]:
    """The best patterns with belts that run the other way: which end is nearer to the source shows only in the puzzle."""
    ranked = _ranked(stages, cfg)[:3]
    seen = {_ends(piece) for piece, _, _ in ranked}
    found = []
    for _, used, options in ranked:
        for ways in range(1, 8):
            try:
                piece = _build(used, stages, cfg, *options, ways)
            except _No:
                continue
            if _ends(piece) not in seen:
                seen.add(_ends(piece))
                found.append(piece)
    return found


def _ends(p: Piece) -> tuple:
    """Which side every belt and pipe is on, the same for all four turns of a piece."""
    spots = [(q.item, 2 * q.tile[0] - p.width + 1, 2 * q.tile[1] - p.height + 1) for q in (*p.inputs, *p.outputs)]
    turns = []
    for _ in range(4):
        turns.append(tuple(sorted(spots)))
        spots = [(item, -y, x) for item, x, y in spots]
    return min(turns)


def _fewer(s: StagePlan, machines: int) -> StagePlan:
    """The same stage on fewer machines, each of them busier. Whether the beacons allow it is checked on the finished piece."""
    more = s.required_per_sec / (machines * s.output_per_sec_each)
    return replace(
        s, machine_count=machines, exact_machines=machines / 1.03, output_per_sec_each=s.output_per_sec_each * more,
        item_out_per_sec_each=s.item_out_per_sec_each * more, item_inputs_each=[(i, r * more) for i, r in s.item_inputs_each],
        fluid_inputs_each=[(i, r * more) for i, r in s.fluid_inputs_each],
    )


def _ranked(stages: list[StagePlan], cfg: StudioConfig, tight: bool = False, strip: bool = False) -> list[tuple[Piece, list[StagePlan], tuple]]:
    """Pieces with the stages and options they were built from."""
    if (len(stages) > 2 and not helper_shape(stages)) or any(
        len(s.recipe.results) != 1 or s.recipe.results[0][2] != "item" or len(s.fluid_inputs_each) > 1 for s in stages
    ):
        return []
    if len(stages) >= 2 and stages[-2].item_name not in {i for i, _ in stages[-1].item_inputs_each}:
        return []
    plans = [stages]
    # The planner rounds up with a small reserve; people build the exact count (8 circuit makers for 12/s, not 9)
    exact = [_fewer(s, s.machine_count - 1) if s.machine_count > 1 and s.exact_machines <= s.machine_count - 1 + 1e-6 else s for s in stages]
    if exact != stages:
        plans.append(exact)
    # The planner may keep a few more (32 cable makers where 28.5 do): the exact count, and one more for even rows
    for extra in ((0, 1) if tight else ()):
        fit = [_fewer(s, max(1, min(s.machine_count, math.ceil(s.exact_machines - 1e-6) + extra))) for s in stages]
        if fit not in plans:
            plans.append(fit)
    if any(s.beacon_module and s.beacons_per_machine_est > 0 for s in stages):
        # A full row of beacons gives more than was planned, so fewer machines may do
        ways = [[s, *(_fewer(s, s.machine_count - k) for k in (1, 2) if s.machine_count - k >= 1)] for s in stages]
        plans = [list(p) for p in product(*ways)]
    built: list[tuple[Piece, list[StagePlan], tuple]] = []
    for plan in plans:
        for options in product((2, 1), (False, True), (False, True), (0, 1, 2, 3), (0, 1, 2), (2, 1), (False, True) if len(plans) > 1 else (False,)):
            try:
                built.append((_build(plan, stages, cfg, *options, strip=strip), plan, options))
            except _No:
                continue
    seen: set[tuple[int, int, int]] = set()
    best = []
    for p, plan, options in sorted(built, key=lambda b: (sum(row.bit_count() for row in b[0].rows) + b[0].width * b[0].height, len(b[0].entities))):
        key = (p.width, p.height, len(p.entities))
        if key not in seen:
            seen.add(key)
            best.append((p, plan, options))
    return best


def _build(
    stages: list[StagePlan], planned: list[StagePlan], cfg: StudioConfig, sides: int, outer_exit: bool, swap: bool, gap: int, shift: int, cut: int, thin: bool,
    ways: int = 0, strip: bool = False,
) -> Piece:
    """`planned`: what the cell has to make. `thin`: leave out beacons that are not needed for it. `ways`: one bit for every belt that runs the other way."""
    last = stages[-1]
    first = stages[-2] if len(stages) >= 2 else None
    helpers = stages[:-2]
    if helpers and (ways & 4 or outer_exit):
        raise _No  # helper belts are laid one way only
    if first is None and ((sides == 1 and not strip) or shift):
        raise _No  # one row of machines is a strip, unless the caller has no strips of its own
    if min(s.machine_count for s in stages[len(helpers):]) < sides:
        raise _No
    direct = first.item_name if first else ""
    solids = [(i, r) for i, r in last.item_inputs_each if i != direct]
    if outer_exit and (first or last.fluid_inputs_each):
        raise _No
    # What lies in the corridor: up to two belts, with up to two ingredients each
    belts: list[list[tuple[str, float]]] = [part for part in (solids[:cut], solids[cut : cut + 2], solids[cut + 2 :]) if part]
    exit_belt = None
    if not outer_exit:
        exit_belt = len(belts)
        belts.append([])
    if len(belts) > 2 or (len(belts) < 2 and swap):
        raise _No
    if swap:
        belts.reverse()
        exit_belt = None if exit_belt is None else 1 - exit_belt
    plan = _Plan()
    for side in range(sides):
        count = (last.machine_count + sides - 1 - side) // sides
        needs = []
        for k, items in enumerate(belts):
            near = k if side == 0 else len(belts) - 1 - k
            if k == exit_belt:
                needs.append(_need(last, cfg, [last.item_name], last.item_out_per_sec_each, near, out=True))
            else:
                needs.append(_need(last, cfg, [i for i, _ in items], sum(r for _, r in items), near))
        _half(
            plan, side == 0, len(belts), needs, last, count, first, (first.machine_count + sides - 1 - side) // sides if first else 0, cfg, outer_exit,
            gap, shift, bool(ways & 4), helpers,
        )
    left = min(e.x for e in plan.entities)
    right = max(e.x2 for e in plan.entities) - 1
    belt = BELTS[cfg.belt_tier]
    # Two belts with two ingredients each are fed from opposite ends, so that their junctions do not meet
    back = [(len(belts) == 2 and exit_belt is None and y == 1) != bool(ways >> y & 1) for y in range(len(belts))]
    open_left = [back[y] == (y == exit_belt) for y in range(len(belts))]  # this belt enters or leaves on the left
    for y, items in enumerate(belts):
        beside = len(belts) == 2 and open_left[0] == open_left[1]
        _lay_belt(
            plan, y, [i for i, _ in items], y == exit_belt, right, belt.belt_name, last.item_name, back=back[y], left=left, away=1 if beside else 0,
        )
    if thin:
        fewer = thinned(plan.entities, planned, cfg)
        if len(fewer) == len(plan.entities):
            raise _No  # the same as without
        plan.entities = fewer
    if any(s.beacons_per_machine_est > 0 for s in planned) and share(plan.entities, planned, cfg) < 1.0:
        raise _No
    _power(plan, cfg)
    return cropped(plan.entities, plan.inputs, plan.outputs)


def _need(s: StagePlan, cfg: StudioConfig, items: list[str], rate: float, belt: int, out: bool = False) -> _Need:
    rate *= min(1.0, 1.03 * s.exact_machines / s.machine_count)
    if belt == 0:
        name, count, capacity = choose_inserter(rate, cfg, s.machine.width)
        if capacity < rate * 0.95:
            raise _No
        return _Need(items, name, count, 0, out)
    if not cfg.allow_long_inserters:
        raise _No  # the far belt needs long arms
    count = math.ceil(rate / inserter_speed(LONG, cfg) - 0.02)
    return _Need(items, LONG, max(1, count), 1, out)


def _half(
    plan: _Plan, up: bool, belts: int, needs: list[_Need], last: StagePlan, count: int, first: StagePlan | None, before: int,
    cfg: StudioConfig, outer_exit: bool, gap: int, shift: int, outer_back: bool, helpers: list[StagePlan] | None = None,
) -> None:
    """One side of the corridor, from the inserters outwards. `helpers`: makers of the producers' ingredients, at the head of their belts."""
    way = -1 if up else 1
    edge = -1 if up else belts  # the row that comes next, going outwards

    def rows(height: int) -> int:
        """Take `height` rows and return the top one."""
        nonlocal edge
        top = edge - height + 1 if up else edge
        edge += way * height
        return top

    away = NORTH if up else SOUTH  # outwards
    inwards = SOUTH if up else NORTH

    def serve(row: int, xs: list[int], s: StagePlan, these: list[_Need], machine_outside: bool) -> None:
        """The same inserters in front of every machine. `direction` points to where an inserter picks up."""
        if sum(n.count for n in these) > s.machine.width:
            raise _No
        to_machine, to_belt = (away, inwards) if machine_outside else (inwards, away)
        for x in xs:
            at = x
            for n in these:
                for _ in range(n.count):
                    plan.entities.append(PlacedEntity(name=n.name, x=at, y=row, direction=to_machine if n.out else to_belt, quality=cfg.quality, role="inserter"))
                    beyond = (1 + n.belt) * (-1 if to_belt == NORTH else 1)
                    plan.used.setdefault(row + beyond, []).append(at)
                    at += 1

    def machines(s: StagePlan, xs: list[int]) -> tuple[list[int], int]:
        m = s.machine
        if max(xs) + m.width - min(xs) > MAX_WIDTH:
            raise _No
        top = rows(m.height)
        turn, pipes = _pipes_outside(s, up)
        modules = {s.machine_module: m.module_slots} if s.machine_module and m.module_slots else {}
        for x in xs:
            plan.entities.append(
                PlacedEntity(
                    name=m.name, x=x, y=top, width=m.width, height=m.height, direction=turn, quality=cfg.quality,
                    recipe=s.recipe.name, modules=modules, role="primary",
                )
            )
        if pipes:
            fluid = s.fluid_inputs_each[0][0]
            row = rows(1)
            joints = [px for x in xs for px, py, _ in get_fluidbox_ports(m.name, x, top, turn.value, "input") if py == row]
            for x in range(min(joints), max(joints) + 1):
                plan.entities.append(PlacedEntity(name="pipe", x=x, y=row, role="pipe", fluid_name=fluid))
            plan.inputs.append(Port(fluid, "fluid", (min(joints), row), EAST.value, False))
        return xs, top

    belt = BELTS[cfg.belt_tier].belt_name
    row = rows(1)
    width = last.machine.width
    pitch = 0.0
    if first and gap == 2:  # one consumer every so many tiles of producers: what it needs over what one producer makes
        need = next((r for i, r in last.item_inputs_each if i == first.item_name), 0.0) * last.exact_machines / last.machine_count
        pitch = first.machine.width * need / max(1e-9, first.item_out_per_sec_each)
    elif first and gap == 3:  # the producers' row shared out evenly
        pitch = first.machine.width * before / max(1, count)
    xs = _spots(count, width, gap, pitch)
    serve(row, xs, last, needs, True)
    if first and last.fluid_inputs_each:
        raise _No
    machines(last, xs)
    outer, outer_xs = last, xs
    if first:
        hand = rows(1)
        wide = first.machine.width
        total, below = before * wide, max(xs) + width
        x0 = (0, (below - total) // 2, below - total)[shift]
        if shift and x0 == 0:
            raise _No
        outer_xs, band = machines(first, [x0 + k * wide for k in range(before)])
        outer = first
        _hand_over(plan, hand, first, outer_xs, last, xs, away, cfg)
        if helpers:
            _helpers(plan, rows, serve, first, before, helpers, outer_xs, band, away, cfg)
            return
        # Up to two ingredients on the belt next to the producers; a third one behind it, reached by long arms as people do
        # (engines for chemical science need steel, gears and pipes). The far belt gets the least, long arms are slow.
        solids = sorted(first.item_inputs_each, key=lambda s: -s[1])
        if solids:
            if len(solids) > 4 or first.fluid_inputs_each:
                raise _No
            feeds = [solids[:2], solids[2:]] if len(solids) > 2 else [solids]
            row = rows(1)
            serve(row, outer_xs, first, [_need(first, cfg, [i for i, _ in f], sum(r for _, r in f), k) for k, f in enumerate(feeds)], False)
            for k, f in enumerate(feeds):
                y = rows(1)
                # Two belts with two ingredients each come in from opposite ends, so that their junctions do not meet
                both = len(feeds) == 2 and len(feeds[1]) == 2
                _lay_belt(
                    plan, y, [i for i, _ in f], False, max(outer_xs) + wide - 1, belt, "", back=outer_back != (both and k == 1), tight=min(outer_xs),
                    away=1 if len(feeds) == 2 and k == 0 and not both else 0,
                )
    elif outer_exit:
        row = rows(1)
        serve(row, xs, last, [_need(last, cfg, [last.item_name], last.item_out_per_sec_each, 0, out=True)], False)
        y = rows(1)
        _lay_belt(plan, y, [], True, max(xs) + width - 1, belt, last.item_name, back=outer_back)
    if outer.beacon_module and outer.beacons_per_machine_est > 0:
        span = max(outer_xs) + outer.machine.width - min(outer_xs)
        wide = 3 * math.ceil(span / 3)
        left = min(outer_xs) - (wide - span) // 2
        row = _place_beacons(rows(3), wide, 3, 0, outer.beacon_module, cfg.quality)
        plan.entities += [e.model_copy(update={"x": e.x + left}) for e in row]


def helper_shape(stages: list[StagePlan]) -> bool:
    """Engines for chemical science: one or two helpers make ingredients of the producers from one raw item,
    the producers need one more item from outside, and they hand their product to the last stage."""
    if not 3 <= len(stages) <= 4:
        return False
    *helpers, first, last = stages
    if not 1 <= len(helpers) <= 2:
        return False
    made = {h.item_name for h in helpers}
    raws = {i for h in helpers for i, _ in h.item_inputs_each}
    wants = {i for i, _ in first.item_inputs_each}
    return (
        len(raws) == 1 and not raws & wants and made <= wants and len(wants - made) == 1
        and all(len(h.item_inputs_each) == 1 and not h.fluid_inputs_each and not h.beacon_module for h in helpers)
        and not first.fluid_inputs_each and first.item_name in {i for i, _ in last.item_inputs_each}
    )


HELPER_SPARE = 1.05  # what helpers must make beyond the need of the producers on their side


def _helpers(
    plan: _Plan, rows: Callable[[int], int], serve: Callable, first: StagePlan, before: int, helpers: list[StagePlan], outer_xs: list[int], top: int,
    away: Direction21, cfg: StudioConfig,
) -> None:
    """Helpers stand in the producers' row, to the left; two belts behind the inserters, one item per lane:

        near belt: the item from outside on the lane next to the machines, the busier helper's product on the other
        far belt:  the raw item of the helpers on the inner lane, the other helper's product on the outer one

    An inserter always drops on the far lane, so a helper's product never meets anything else. The items from outside
    come in from the side, behind an empty belt tile, so that they keep to one lane.
    """
    made = {h.item_name: h for h in helpers}
    share = first.exact_machines / first.machine_count
    need = {i: r * before * share for i, r in first.item_inputs_each}
    outside = next(i for i in need if i not in made)
    raw = helpers[0].item_inputs_each[0][0]
    order = sorted(helpers, key=lambda h: -need[h.item_name])  # the busier one on the near belt: normal arms are faster
    near_item, far_item = order[0].item_name, order[1].item_name if len(order) > 1 else ""
    m = first.machine
    # The producers' arms: near belt for the item from outside and the near helper's product, far belt for the other
    needs = [_need(first, cfg, [outside, near_item], (need[outside] + need[near_item]) / before / share, 0)]
    if far_item:
        needs.append(_need(first, cfg, [far_item], need[far_item] / before / share, 1))
    row = rows(1)
    serve(row, outer_xs, first, needs, False)
    long_speed = inserter_speed(LONG, cfg)
    x = min(outer_xs)
    for h in order:
        out_each = h.item_out_per_sec_each
        count = math.ceil(need[h.item_name] * HELPER_SPARE / out_each - 1e-9)
        made_each = need[h.item_name] / count
        raw_each = made_each * h.item_inputs_each[0][1] / out_each
        arms_in = _Need([raw], LONG, max(1, math.ceil(raw_each / long_speed - 0.02)), 1)
        if h.item_name == near_item:
            name, n, capacity = choose_inserter(made_each, cfg, h.machine.width)
            if capacity < made_each * 0.95:
                raise _No
            arms_out = _Need([h.item_name], name, n, 0, out=True)
        else:
            arms_out = _Need([h.item_name], LONG, max(1, math.ceil(made_each / long_speed - 0.02)), 1, out=True)
        for _ in range(count):
            x -= h.machine.width
            if h.machine.height != m.height:
                raise _No
            plan.entities.append(
                PlacedEntity(name=h.machine.name, x=x, y=top, width=h.machine.width, height=h.machine.height, quality=cfg.quality, recipe=h.recipe.name, role="primary")
            )
            serve(row, [x], h, [arms_in, arms_out], False)
    belt = BELTS[cfg.belt_tier].belt_name
    y_near, y_far = rows(1), rows(1)
    # Both items from outside enter at the left edge, run right and turn onto their belt from the side:
    #   row of arms: S S S ^          S: the item from outside, turning onto the near belt
    #   near belt:   R ^ . > > >      R: the raw item, turning onto the far belt; '.' an empty start
    #   far belt:    . > > > > >
    left = x - 4
    for y, x0 in ((y_near, left + 2), (y_far, left)):
        used = plan.used.get(y)
        if not used:
            raise _No
        for bx in range(x0, max(used) + 1):
            plan.entities.append(PlacedEntity(name=belt, x=bx, y=y, direction=EAST, role="in_belt"))
    for y, length, item in ((row, 3, outside), (y_near, 1, raw)):
        for bx in range(left, left + length):
            plan.entities.append(PlacedEntity(name=belt, x=bx, y=y, direction=EAST, role="in_belt"))
        plan.entities.append(PlacedEntity(name=belt, x=left + length, y=y, direction=away, role="in_belt"))
        plan.inputs.append(Port(item, "item", (left, y), EAST.value, False))


def _spots(count: int, width: int, gap: int, pitch: float) -> list[int]:
    """Where the consumers stand. `gap` 0 or 1: the same gap between all of them. `gap` 2 and 3: one consumer every `pitch` tiles of
    the producers' row, as people put 2 circuit makers under 3 cable makers (gaps of 1 and 2 by turns): each takes from the
    producers right above it."""
    if gap < 2:
        return [k * (width + gap) for k in range(count)]
    if pitch <= width + 1e-9 or pitch >= width + 3:
        raise _No  # the uniform gaps do it, or a machine would fit in the holes
    return [round(k * pitch + (pitch - width) / 2) for k in range(count)]


def _pipes_outside(s: StagePlan, up: bool) -> tuple[Direction21, bool]:
    """How to turn a machine so that its fluid comes from the side away from the corridor."""
    if not s.fluid_inputs_each:
        return NORTH, False
    m = s.machine
    for turn in (NORTH, SOUTH, EAST, WEST):
        ports = get_fluidbox_ports(m.name, 0, 0, turn.value, "input")
        if all(y == (-1 if up else m.height) for _, y, _ in ports):
            return turn, True
    raise _No


def _hand_over(
    plan: _Plan, row: int, first: StagePlan, above: list[int], last: StagePlan, below: list[int], away: Direction21, cfg: StudioConfig,
) -> None:
    """Inserters straight from the producers to the consumers: the fewest that bring every consumer enough."""
    need = next(r for i, r in last.item_inputs_each if i == first.item_name) * last.exact_machines / last.machine_count
    make = first.item_out_per_sec_each
    name, _, capacity = choose_inserter(min(need, make), cfg, 1)
    m = cp_model.CpModel()
    into: dict[int, list[cp_model.IntVar]] = {x: [] for x in below}
    out: dict[int, list[cp_model.IntVar]] = {x: [] for x in above}
    used: dict[int, cp_model.IntVar] = {}
    for a in above:
        for b in below:
            for x in range(max(a, b), min(a + first.machine.width, b + last.machine.width)):
                used[x] = m.new_bool_var("")
                flow = m.new_int_var(0, round(capacity * 1000), "")
                m.add(flow <= round(capacity * 1000) * used[x])
                into[b].append(flow)
                out[a].append(flow)
    for flows in into.values():
        m.add(sum(flows) >= math.ceil(need * 1000))
    for flows in out.values():
        m.add(sum(flows) <= math.floor(make * 1000) + 1)
    m.minimize(sum(used.values()))
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = 0.5
    solver.parameters.num_workers = 1
    if not used or not _solved(solver, m):
        raise _No
    for x, var in used.items():
        if solver.value(var):
            plan.entities.append(PlacedEntity(name=name, x=x, y=row, direction=away, quality=cfg.quality, role="inserter"))


def _solved(solver: cp_model.CpSolver, m: cp_model.CpModel) -> bool:
    """On a busy or slow computer the time can end before the first answer: then once more, with eight times as long.
    Without that a layout that can be built would be left out."""
    status = solver.solve(m)
    if status == cp_model.UNKNOWN:
        solver.parameters.max_time_in_seconds *= 8
        status = solver.solve(m)
    return status in (cp_model.OPTIMAL, cp_model.FEASIBLE)


def _lay_belt(
    plan: _Plan, y: int, items: list[str], leaves: bool, right: int, name: str, made: str, back: bool = False, tight: int = 0, left: int = 0,
    away: int = 0,
) -> None:
    """A straight belt, no longer than its inserters need. `back`: it runs to the left. `away`: how far a junction stays off, so that a belt next to it can get in."""
    used = plan.used.get(y)
    if not used:
        raise _No
    role = "out_belt" if leaves else "in_belt"
    if leaves:
        lo, hi, way = (left, max(used), WEST) if back else (min(used), right, EAST)
        plan.outputs.append(Port(made, "item", (lo if back else hi, y), way.value, False))
    elif back:
        lo, hi = min(used), max(right, max(used))
        way = WEST
    else:
        lo, hi = min(0, tight), max(used)
        way = EAST
    if len(items) == 2:
        lo, hi = (lo, hi + away) if back else (lo - away, hi)
    for x in range(lo, hi + 1):
        plan.entities.append(PlacedEntity(name=name, x=x, y=y, direction=way, role=role))
    if leaves:
        return
    start = hi if back else lo
    if len(items) == 1:
        plan.inputs.append(Port(items[0], "item", (start, y), way.value, False))
        return
    # A belt joined from both sides and not from behind keeps one ingredient per lane
    x = start + (1 if back else -1)
    for dy, turn, item in ((-1, SOUTH, items[0]), (0, way, ""), (1, NORTH, items[1])):
        plan.entities.append(PlacedEntity(name=name, x=x, y=y + dy, direction=turn, role=role))
        if item:
            plan.inputs.append(Port(item, "item", (x, y + dy), turn.value, False))


def _power(plan: _Plan, cfg: StudioConfig | None = None, beyond: int = 0) -> None:
    """The fewest poles in the gaps that are left anyway. `beyond`: so many rows above and below may be used as well."""
    pole = gap_pole(cfg.pole_type) if cfg else POLE
    if pole is None:
        raise _No  # substations only: they do not fit into the gaps of these rows
    taken = {t for e in plan.entities for t in tiles_of(e)}
    if len(taken) != sum(e.width * e.height for e in plan.entities):
        raise _No  # two things on one tile
    users = [e for e in plan.entities if e.role in ("primary", "inserter", "beacon")]
    x0, x1 = min(e.x for e in plan.entities), max(e.x2 for e in plan.entities)
    y0, y1 = min(e.y for e in plan.entities) - beyond, max(e.y2 for e in plan.entities) + beyond
    reach = (pole.supply_area_size - 1) // 2
    spots: list[Tile] = [(x, y) for x in range(x0, x1) for y in range(y0, y1) if (x, y) not in taken]
    m = cp_model.CpModel()
    use = {t: m.new_bool_var("") for t in spots}
    for e in users:
        near = [v for (x, y), v in use.items() if e.x - reach <= x < e.x2 + reach and e.y - reach <= y < e.y2 + reach]
        if not near:
            raise _No
        m.add_bool_or(near)
    m.minimize(sum(use.values()))
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = 1.0
    solver.parameters.num_workers = 2
    if not _solved(solver, m):
        raise _No
    poles = [t for t, v in use.items() if solver.value(v)]
    # The grid must be one: join what is out of reach with more poles
    while True:
        group = [poles[0]]
        for a in group:
            group += [b for b in poles if b not in group and math.dist(a, b) <= pole.wire_reach]
        if len(group) == len(poles):
            break
        others = [p for p in poles if p not in group]
        # The whole way at once. Pole by pole it could go astray, and then a good layout was lost, now and then
        way = pole_way((t for t in spots if t not in poles), group, lambda t: any(math.dist(t, b) <= pole.wire_reach for b in others), pole.wire_reach)
        if not way:
            raise _No
        poles += way
    plan.entities += [PlacedEntity(name=pole.name, x=x, y=y, role="pole") for x, y in poles]
