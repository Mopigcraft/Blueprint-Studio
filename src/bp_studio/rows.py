"""Rows of machines of any size, described by what lies along their two long sides.

    beacons        3 tiles   reach the machines over the arms and one belt, not over two
    pipes          1 tile    only with a fluid that comes from under the belts
    far belt       1 tile    long arms
    near belt      1 tile    normal arms
    arms           1 tile    also the pipes into the machines, and the poles
    MACHINES       n side by side, any size; or two rows of them with arms between that hand over
    arms, near belt, far belt, pipes, beacons     the same again

One side is a `Face`. Up to four such rows stand one above another, every second one upside down, so that equal faces meet
and can share a belt, a pipe or a row of beacons. With two recipes the upper face belongs to the producers and the lower
one to the consumers. The design and what does not fit it: docs/generator-rzedow.md.

When something spoils (docs/psucie.md), there is one more belt going out, for spoilage (and seeds): every machine has an
arm that takes only that from it, and every belt that brings something perishable ends in an arm that takes spoilage off
it, into a short belt that joins the waste belt.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from functools import lru_cache
from itertools import product
import math

from bp_studio.balance import flows
from bp_studio.beacons import REACH, stage_output, machine_config, reaches, share, thinned
from bp_studio.catalog import BELTS, FUEL_ITEM, PIPE_TUNNEL_REACH, RECIPES, get_fluidbox_ports, inserter_speed, port_fluids, research_of, spoil_ticks, stack_in
from bp_studio.flow import check_flow, check_fluids
from bp_studio.models import BeaconStrategy, Direction21, PlacedEntity, StudioConfig
from bp_studio.patterns import LONG, _hand_over, _No, _Plan, _power
from bp_studio.pieces import Piece, Port, Tile
from bp_studio.planner import WASTE, StagePlan, choose_inserter
from bp_studio.strips import MAX_WIDTH, cropped

NORTH, EAST, SOUTH, WEST = (Direction21(d) for d in (0, 4, 8, 12))
ROWS = (1, 2, 3, 4)  # rows of machines one above another
GAPS = (0, 1, 2)  # tiles between two machines, room for poles
MOST = 4  # pieces that are handed out
SAME = 2  # of them with the same number of rows: a tall and a flat one are both of use
SAME_FAILS = 5  # designs of one kind (rows, gap, pipes) that did not work out before the others get their turn
TRIES = 60  # layouts that are built with all their arms and poles before the search gives up
FULL = 0.98  # how full a belt that comes from outside may be planned
OUT_FULL = 0.95  # of the one lane that arms on one side fill
LONG_EASY = 0.85  # long arms that work all the time starve above this (measured in feeders.py)
EASY = 0.9  # normal arms, of what they carry between a belt and a chest
MIXED_EASY = 0.7  # arms that take two things from one belt; measured: 69 to 85% (railgun, big poles, fusion generator)
# Bacteria come one craft in ten: a row that is just fast enough measures a few percent under its plan as often as over it
# (iron bacteria, 0.477/s of 0.5 over ten minutes)
LUCK = 1.12
MORE = 12  # machines beyond what the speed needs, when the arms do not fit in front of fewer

# Things that do not stack in the hand of an arm (cars and wagons keep data of their own, weapons and armor do not stack):
# one at a time, whatever the research. Three rows making cars gave 3.75/s instead of 5 (2026-12-23).
SINGLE = frozenset({
    "car", "tank", "locomotive", "cargo-wagon", "fluid-wagon", "artillery-wagon", "spidertron", "railgun", "heavy-armor", "light-armor", "modular-armor",
    "power-armor", "power-armor-mk2", "mech-armor", "artillery-shell", "cargo-landing-pad", "fusion-reactor", "space-platform-starter-pack",
})  # fmt: skip

Goods = tuple[str, ...]  # what lies on a belt: one thing, or two with a lane each; empty: no belt
APART = "*"  # on an ingredient that also leaves the factory: it comes in apart from what goes out
FUEL_IN, WASTE_IN = FUEL_ITEM + APART, WASTE + APART  # fuel of chambers that make nutrients; spoilage that is worked on


@dataclass(frozen=True)
class Tap:
    """How the machines of a row take their fluid: which way they face and the column of the pipe, for even and odd machines."""

    turn: int
    even: int
    odd: int

    def turned(self, width: int) -> Tap:
        """The same in a row upside down: the machines are turned by half, their columns count from the other end."""
        return Tap(self.turn, width - 1 - self.even, width - 1 - self.odd)


@dataclass(frozen=True)
class Face:
    """One long side of a row, from the machines outwards."""

    near: Goods = ()
    far: Goods = ()
    beacon: bool = False
    fluid: str = ""  # "row": a plain pipe instead of arms; "beside": tunnels between the arms; "under": tunnels below the belts

    @property
    def bands(self) -> list[str]:
        """What lies there, from outside to the machines."""
        out = ["beacon"] if self.beacon else []
        if self.fluid == "under":
            out += ["pipes", "ends"]
        out += ["far"] if self.far else []
        out += ["near"] if self.near else []
        if self.fluid == "row":
            out.append("pipes")
        elif self.near or self.fluid == "beside":
            out.append("arms")
        return out


@dataclass(frozen=True)
class _Design:
    """One way to build it, before anything is placed."""

    faces: tuple[Face, Face]
    meet: tuple[str, str]  # how two equal faces meet: "apart", "one" shared belt, "swap": two belts, each near for one row
    rows: int
    gap: int
    beacon_mode: int  # 0: fit inside span, 1: cover span, 2: shifted +1, 3: overhanging by 1
    counts: tuple[int, ...]  # machines in one row, by recipe
    taps: tuple[Tap | None, ...]
    spread: bool = False  # two recipes: the shorter row is spread over the longer one


@dataclass
class _Row:
    """Where everything of one row lies: y by band, for its upper and its lower side."""

    flipped: bool
    top: dict[str, int] = field(default_factory=dict)
    bottom: dict[str, int] = field(default_factory=dict)
    machines: list[int] = field(default_factory=list)  # top of each row of machines, by recipe
    hand: int = 0


def _peaks(plan: _Plan, rows: list[_Row], sizer: _Sizer) -> list[list[float]]:
    """What the fastest machine of every row makes, by recipe, with the beacons that are really there. Rows without beacons
    make less, so the others have to make more: their arms must be sized for that (flamethrowers came out at 90%)."""
    beacons = [e for e in plan.entities if e.role == "beacon"]
    speeds: list[list[list[float]]] = []
    for row in rows:
        speeds.append([
            [stage_output(s, sizer.config, sum(reaches(b, m) for b in beacons)) for m in plan.entities if m.role == "primary" and m.y == row.machines[k]]
            for k, s in enumerate(sizer.stages)
        ])  # fmt: skip
    busy = [min(1.0, s.required_per_sec * 1.02 / sum(sum(row[k]) for row in speeds)) for k, s in enumerate(sizer.stages)]
    if not _pours(sizer.stages[-1]) and any(sum(row[-1]) * busy[-1] > sizer.belt / 2 for row in speeds):
        raise _No  # more than one lane from one side
    return [[max(row[k]) * busy[k] for k in range(len(busy))] for row in speeds]


def row_pieces(stages: list[StagePlan], cfg: StudioConfig, joined: bool = False, most: int = MOST) -> list[Piece]:
    """The smallest rows for one recipe, or two with the first handing over to the second; none when they do not fit.

    `joined`: two things that share a belt come in from both sides of an extra first tile, as feed lines of a puzzle bring
    them; otherwise both are put on their lanes at the first tile."""
    if not _suits(stages):
        return []
    stages = [_apart(s) for s in stages]
    found: list[Piece] = []
    sizes: set[tuple[int, int]] = set()
    tries = 0
    heights: dict[int, int] = {}
    failed: dict[tuple, int] = {}
    for _, d in sorted(_designs(stages, cfg, joined), key=lambda t: t[0]):
        if tries >= TRIES or len(found) >= most:
            break
        kind = (d.rows, d.gap, d.faces[0].fluid, d.faces[1].fluid, d.faces[0].beacon, d.faces[1].beacon)
        if heights.get(d.rows, 0) >= SAME or failed.get(kind, 0) >= SAME_FAILS:
            continue
        tries += 1
        failed[kind] = failed.get(kind, 0) + 1  # taken back when it works
        try:
            piece = _build(d, stages, cfg, joined)
        except _No:
            if not any(f.beacon for f in d.faces):
                continue
            try:
                piece = _build(d, stages, cfg, joined, thin=False)
            except _No:
                continue
        size = (min(piece.width, piece.height), max(piece.width, piece.height))
        if size not in sizes and _works(piece, stages, cfg):
            sizes.add(size)
            failed[kind] -= 1
            heights[d.rows] = heights.get(d.rows, 0) + 1
            found.append(piece)
    return sorted(found, key=lambda p: (p.width * p.height, len(p.entities)))


def _apart(s: StagePlan) -> StagePlan:
    """What comes in and also goes out gets a name of its own on the way in, so that the belt is not taken for one that leaves:
    nutrients burnt by the chambers that make them, and spoilage as an ingredient (spoilage also leaves by the waste belt)."""
    both = {s.item_name, *s.waste}
    if not both & {i for i, _ in s.item_inputs_each}:
        return s
    return replace(s, item_inputs_each=[(i + APART if i in both else i, r) for i, r in s.item_inputs_each])


def _perishes(item: str) -> bool:
    return spoil_ticks(item.rstrip(APART)) > 0


def _pours(s: StagePlan) -> bool:
    """The product is a fluid: it leaves by a pipe, and only the waste leaves by a belt."""
    return s.recipe.results[0][2] == "fluid"


def _sheds(s: StagePlan) -> float:
    """Spoilage that comes out of every craft besides the product (bacteria), for one of the product."""
    return sum(a for n, a, _ in s.recipe.results[1:] if n == WASTE) / s.recipe.results[0][1]


def _spoiled(item: str) -> list[str]:
    """What the product turns into in its slot, when that is not spoilage: bacteria turn into ore, and the arm has to take
    that too, or the machine stands for good after a standstill."""
    from draftsman.data import items

    into = items.raw.get(item, {}).get("spoil_result")
    return [into] if into and into != WASTE else []


def _outs(stages: list[StagePlan]) -> tuple[Goods, ...]:
    """The belts that go out: the product and, when something spoils, the waste."""
    product_ = () if _pours(stages[-1]) else ((stages[-1].item_name,),)
    return (*product_, (WASTE,)) if stages[-1].waste else product_


def _suits(stages: list[StagePlan]) -> bool:
    if not 1 <= len(stages) <= 2:
        return False
    if any(s.waste for s in stages) and len(stages) > 1:
        return False
    if any(len([r for r in s.recipe.results if r[0] != WASTE]) != 1 + len(s.waste[1:]) or len(s.fluid_inputs_each) > 1 for s in stages):
        return False
    # A fluid product: only for one recipe with something that spoils and no fluid going in, so that one side has its pipe
    if any(_pours(s) and (len(stages) > 1 or s.fluid_inputs_each or not s.waste) for s in stages):
        return False
    if len(stages) == 1:
        return True
    first, last = stages
    return first.item_name in {i for i, _ in last.item_inputs_each} and last.item_name not in {i for i, _ in first.item_inputs_each}


def _works(p: Piece, stages: list[StagePlan], cfg: StudioConfig) -> bool:
    """Every machine is fed, also when only one lane of the belts from outside is filled, and no pipe mixes fluids."""
    entries: dict[str, list[Tile]] = {}
    for q in p.inputs:
        if q.kind == "item":
            entries.setdefault(q.item, []).append(q.tile)
    if check_fluids(p.entities) or not _wet(p) or share(p.entities, stages, cfg) < 1.0:
        return False
    if len(stages) > 1 and any(f.users_too_many for f in flows(p.entities, cfg)):
        return False
    return all(check_flow(p.entities, entries, True, lanes)[0] == 1.0 for lanes in ((0, 1), (0,), (1,)))


def _wet(p: Piece) -> bool:
    """Every machine that takes a fluid is joined to a pipe that comes in from outside."""
    pipes = {(e.x, e.y): e for e in p.entities if e.role == "pipe"}
    todo = [q.tile for q in p.inputs if q.kind == "fluid"]
    reached = set(todo)
    while todo:
        x, y = todo.pop()
        e = pipes[x, y]
        opens = [e.direction] if e.name == "pipe-to-ground" else [NORTH, EAST, SOUTH, WEST]
        ends = []
        for way in opens:
            dx, dy = way.dx_dy()
            n = pipes.get((x + dx, y + dy))
            if n and (n.name == "pipe" or n.direction.value == (way.value + 8) % 16):
                ends.append((n.x, n.y))
        if e.name == "pipe-to-ground":
            dx, dy = e.direction.dx_dy()
            for k in range(1, PIPE_TUNNEL_REACH + 1):
                n = pipes.get((x - dx * k, y - dy * k))
                if n and n.name == "pipe-to-ground" and n.direction.value % 8 == e.direction.value % 8:
                    if n.direction != e.direction:
                        ends.append((n.x, n.y))
                    break
        fresh = set(ends) - reached
        reached |= fresh
        todo += fresh
    reached |= {q.tile for q in p.outputs if q.kind == "fluid"}
    todo = [q.tile for q in p.outputs if q.kind == "fluid"]
    while todo:
        x, y = todo.pop()
        e = pipes[x, y]
        opens = [e.direction] if e.name == "pipe-to-ground" else [NORTH, EAST, SOUTH, WEST]
        ends = [(x + dx, y + dy) for dx, dy in (way.dx_dy() for way in opens) if (n := pipes.get((x + dx, y + dy))) and (n.name == "pipe" or n.direction.dx_dy() == (-dx, -dy))]
        if e.name == "pipe-to-ground":
            dx, dy = e.direction.dx_dy()
            far = next((n for k in range(1, PIPE_TUNNEL_REACH + 1) if (n := pipes.get((x - dx * k, y - dy * k))) and n.name == "pipe-to-ground" and n.direction.value % 8 == e.direction.value % 8), None)
            ends += [(far.x, far.y)] if far and far.direction != e.direction else []
        fresh = set(ends) - reached
        reached |= fresh
        todo += fresh
    for m in p.entities:
        if m.role != "primary":
            continue
        for side in ("input", "output"):
            carried = port_fluids(m.recipe, side)
            if not carried:
                continue
            ports = [p for k, p in enumerate(get_fluidbox_ports(m.name, m.x, m.y, m.direction.value, side)) if k in carried]
            if not any((x, y) in reached and (pipes[x, y].name == "pipe" or pipes[x, y].direction.value == (d + 8) % 16) for x, y, d in ports):
                return False
    return True


# --- which designs there are -----------------------------------------------------------------------------------------


def _belts(goods: list[str], out: str, sides: tuple[int, ...], waste: bool = False) -> Iterator[tuple[Goods, Goods, Goods, Goods]]:
    """Every way to put `goods` and the product on near and far belts of the allowed sides: (near 0, far 0, near 1, far 1)."""
    slots = [2 * s + k for s in sides for k in (0, 1)]
    going = [*([out] if out else []), *([WASTE] if waste else [])]
    for places in product(slots, repeat=len(goods) + len(going)):
        lying: list[list[str]] = [[], [], [], []]
        for g, k in zip([*goods, *going], places):
            lying[k].append(g)
        if any(len(b) > 2 or (len(b) == 2 and set(going) & set(b)) for b in lying):
            continue
        if any(WASTE_IN in b and any(map(_perishes, b)) for b in lying):
            continue  # the arm that takes spoilage off the end of the belt would take the ingredient too
        if any(lying[2 * s + 1] and not lying[2 * s] for s in (0, 1)):
            continue  # a far belt with nothing before it could stand nearer
        yield tuple(tuple(b) for b in lying)  # type: ignore[misc]


@lru_cache(maxsize=256)
def _taps(machine: str, width: int, up: bool, recipe: str, side: str = "input") -> tuple[Tap, ...]:
    """The ways to turn a machine so that it takes its fluid on that side. One pipe is enough: with one fluid in the recipe
    all inlets take it (measured in Factorio, see flow.check_fluids), unless the recipe names one."""
    out = []
    carried = port_fluids(recipe, side)
    for turn in (0, 8, 4, 12):
        at = sorted(x for k, (x, y, _) in enumerate(get_fluidbox_ports(machine, 0, 0, turn, side)) if k in carried and y == (-1 if up else width) and 0 <= x < width)
        if at:
            out += [Tap(turn, x, x) for x in at]
            if len(at) > 1:
                out.append(Tap(turn, at[-1], at[0]))  # two neighbours use the corners that touch
    return tuple({(t.even, t.odd): t for t in reversed(out)}.values())


def _faces(belts: tuple[Goods, Goods, Goods, Goods], wet: tuple[int, ...], beacons: tuple[bool, bool]) -> Iterator[tuple[Face, Face]]:
    """Belts with every choice of beacons and pipes. `wet`: the sides that need a fluid, or for one recipe either of them."""
    options: list[list[Face]] = []
    for side in (0, 1):
        near, far = belts[2 * side], belts[2 * side + 1]
        ways = [Face(near, far)]
        ways += [Face(near, far, fluid=f) for f in (("beside", "under") if near else ("row",))]
        options.append([replace(w, beacon=b) for w in ways for b in (False, True) if not b or (beacons[side] and not far and w.fluid != "under")])
    for a, b in product(*options):
        if tuple(s for s, f in enumerate((a, b)) if f.fluid) == wet:
            yield a, b


def _meets(f: Face) -> tuple[str, ...]:
    if f.beacon or f.fluid in ("row", "under") or not f.near:
        return ("one",)
    return ("one", "swap", "apart") if f.far else ("one", "apart")


def _designs(stages: list[StagePlan], cfg: StudioConfig, joined: bool) -> list[tuple[tuple[int, int], _Design]]:
    """Every design whose belts and arms carry enough, with its size: (area, machines)."""
    two = len(stages) == 2
    last, first = stages[-1], stages[0]
    direct = first.item_name if two else ""
    solids = [[i for i, _ in s.item_inputs_each if i != direct or s is first] for s in stages]
    allowed = [bool(s.beacon_module) and s.beacon_strategy_effective != BeaconStrategy.NONE for s in stages]
    must = cfg.beacon_strategy in (BeaconStrategy.COMPACT, BeaconStrategy.SANDWICH)  # the user wants them
    if two:
        upper = [b[:2] for b in _belts(solids[0], "", (0,))]
        lower = [b[2:] for b in _belts(solids[1], last.item_name, (1,))]
        lying = [(*u, *w) for u in upper for w in lower]
        wets = [tuple(k for k, s in enumerate(stages) if s.fluid_inputs_each)]
    else:
        lying = list(_belts(solids[0], "" if _pours(last) else last.item_name, (0, 1), bool(last.waste)))
        wets = [(0,), (1,)] if last.fluid_inputs_each or _pours(last) else [()]
    sizer = _Sizer(stages, cfg)
    out: list[tuple[tuple[int, int, int], _Design]] = []
    seen_designs: set[tuple] = set()
    for belts in lying:
        for wet in wets:
            for faces in _faces(belts, wet, (allowed[0], allowed[-1])):
                if must and any(allowed) and not any(f.beacon for f in faces):
                    continue
                taps_of: list[list[Tap | None]] = []
                for k, s in enumerate(stages):
                    sides = [k] if two else [side for side in (0, 1) if faces[side].fluid]
                    piped = bool(s.fluid_inputs_each) or _pours(s)
                    if piped and sides:
                        taps = list(_taps(s.machine.name, s.machine.width, sides[0] == 0, s.recipe.name, "output" if _pours(s) else "input"))
                        # A plain pipe row without beacons uses all columns alike: one tap per facing is enough
                        if faces[sides[0]].fluid == "row" and not faces[sides[0]].beacon:
                            taps = list({t.turn: t for t in taps}.values())
                        taps_of.append(taps)
                    else:
                        taps_of.append([None])
                for rows in ROWS:
                    if rows % 2 and not two and last.item_name in (*belts[0], *belts[1]):
                        continue  # the same upside down
                    # Outer faces come first, so the lower face meets itself from two rows on, the upper one from three on
                    ways = product(_meets(faces[0]) if rows > 2 else ("apart",), _meets(faces[1]) if rows > 1 else ("apart",))
                    for meet in ways:
                        if not sizer.belts_carry(faces, meet, rows):
                            continue
                        modes = (0, 1, 2, 3) if any(f.beacon for f in faces) else (0,)
                        for taps, gap, mode in product(product(*taps_of), GAPS, modes):
                            d = _Design(faces, meet, rows, gap, mode, (), taps)
                            counts = sizer.counts(d)
                            if counts is None:
                                continue
                            if gap and max(counts) == 1:
                                continue  # no two machines side by side
                            d = replace(d, counts=counts)
                            blayout = tuple(
                                _beacon_layout(_span(s, n, gap), mode) if f.beacon else (0, 0)
                                for s, n, f in zip((stages[0], stages[-1]), (counts[0], counts[-1]), faces)
                            )
                            key = (faces, meet, rows, gap, counts, taps, blayout)
                            if key in seen_designs:
                                continue
                            seen_designs.add(key)
                            size = _size(d, stages, joined)
                            out.append((size, d))
                            if two and _span(first, counts[0], gap) != _span(last, counts[1], gap):
                                out.append((size, replace(d, spread=True)))
    return out


def _belt_lines(d: _Design) -> int:
    """How many belt rows the design has: equal areas prefer fewer belts."""
    total = 0
    for i in range(d.rows + 1):
        side = i % 2
        f = d.faces[side]
        count = int(bool(f.near)) + int(bool(f.far))
        if not count:
            continue
        if 0 < i < d.rows:
            how = d.meet[side]
            total += 2 if how == "swap" else 2 * count - (1 if how == "one" and not f.beacon and f.fluid != "under" else 0)
        else:
            total += count
    return total


def _size(d: _Design, stages: list[StagePlan], joined: bool) -> tuple[int, int, int]:
    lo, hi = 0, max(_span(s, n, d.gap) for s, n in zip(stages, d.counts))
    for s, n, f in zip((stages[0], stages[-1]), (d.counts[0], d.counts[-1]), d.faces):
        if f.beacon:
            many, left = _beacon_layout(_span(s, n, d.gap), d.beacon_mode)
            lo = min(lo, left)
            hi = max(hi, left + 3 * many)
    width = hi - lo
    if joined and any(len(b) == 2 for f in d.faces for b in (f.near, f.far)):
        width += 1
    height = _height(d.faces, d.meet, d.rows, tuple(s.machine.height for s in stages))
    return width * height, _belt_lines(d), d.rows * sum(d.counts)


@lru_cache(maxsize=65536)
def _height(faces: tuple[Face, Face], meet: tuple[str, str], rows: int, machines: tuple[int, ...]) -> int:
    """The same height as `_bands` finds, without placing anything."""
    total = rows * (sum(machines) + len(machines) - 1)
    for i in range(rows + 1):
        f = faces[i % 2]
        tall = [3 if b == "beacon" else 1 for b in f.bands]
        if 0 < i < rows and tall:
            how = meet[i % 2]
            total += 4 if how == "swap" else 2 * sum(tall) - (tall[0] if how == "one" else 0)
        else:
            total += sum(tall)
    return total


def _span(s: StagePlan, n: int, gap: int) -> int:
    return n * s.machine.width + (n - 1) * gap


def _beacon_layout(span: int, mode: int) -> tuple[int, int]:
    """(count, left offset from first machine) for a row of beacons.

    Modes 0 and 1 fit inside or cover `span`; mode 2 shifts by 1 tile so 3x3 beacons do not line up with 3x3 machines;
    mode 3 adds one beacon overhanging by 1 tile on the left so edge machines are reached by more beacons without gaps."""
    if mode == 0:
        many = max(1, span // 3)
        return many, max(0, (span - 3 * many) // 2)
    if mode == 1:
        many = max(1, math.ceil(span / 3))
        return many, max(0, (span - 3 * many) // 2)
    if mode == 2:
        return max(1, span // 3), 1
    return span // 3 + 1, -1


class _Sizer:
    """How many machines a design needs, from the beacons that reach them and from what arms and belts carry."""

    def __init__(self, stages: list[StagePlan], cfg: StudioConfig) -> None:
        self.stages, self.cfg = stages, cfg
        self.config = machine_config(cfg)
        self.belt = BELTS[cfg.belt_tier].items_per_sec
        self.hand = research_of(cfg).stack + 1  # what plain and long arms hold
        self._speed: dict[tuple, list[float]] = {}
        self._least: dict[tuple, int | None] = {}
        self._arms: dict[tuple, tuple[str, int]] = {}
        self._fits: dict[tuple, bool] = {}
        self._per: list[dict[str, float]] = [self._per_item(k) for k in range(len(stages))]

    def speeds(self, k: int, n: int, gap: int, beacon_rows: int, mode: int) -> list[float]:
        """What every machine of a row makes at full speed."""
        key = (k, n, gap if beacon_rows else 0, beacon_rows, mode if beacon_rows else 0)
        if key not in self._speed:
            s = self.stages[k]
            w = s.machine.width
            span = _span(s, n, gap)
            many, left = _beacon_layout(span, mode)
            reached = [
                beacon_rows * sum(left + 3 * b - REACH < x + w and left + 3 * b + 3 + REACH > x for b in range(many)) if beacon_rows else 0
                for x in (j * (w + gap) for j in range(n))
            ]
            self._speed[key] = [stage_output(s, self.config, r) for r in reached]
        return self._speed[key]

    def least(self, k: int, rows: int, gap: int, beacon_rows: int, mode: int) -> int | None:
        """The fewest machines in a row that are fast enough."""
        key = (k, rows, gap, beacon_rows, mode if beacon_rows else 0)
        if key not in self._least:
            s = self.stages[k]
            need = s.required_per_sec * self.cfg.headroom / rows * (LUCK if _sheds(s) else 1.0)
            most = (MAX_WIDTH + gap) // (s.machine.width + gap)
            self._least[key] = next((n for n in range(1, most + 1) if sum(self.speeds(k, n, gap, beacon_rows, mode)) >= need * 0.9999), None)
        return self._least[key]

    def arms(self, goods: Goods, rate: float, long: bool, width: int) -> tuple[str, int]:
        """Which inserter, and how many of them, one machine needs for what lies on a belt; more than fit when it cannot be done."""
        key = (goods, round(rate, 4), long, width)
        if key not in self._arms:
            product_ = goods in _outs(self.stages)
            ease = MIXED_EASY if len(goods) > 1 else LONG_EASY if long else 1.0 if product_ else EASY
            single = any(g in SINGLE for g in goods)
            if long or single:
                name = LONG if long else "inserter" if self.cfg.inserter_tier == "inserter" else "fast-inserter"
                need = rate * (self.hand if single else 1) / ease
                self._arms[key] = name, max(1, math.ceil(need / inserter_speed(name, self.cfg) - 0.02))
            else:
                name, count, cap = choose_inserter(rate / ease, self.cfg, width)
                self._arms[key] = name, count if cap >= rate / ease * 0.95 else 99
        return self._arms[key]

    def beacon_rows(self, d: _Design, k: int) -> int:
        return int(d.faces[0].beacon) + int(d.faces[1].beacon) if len(self.stages) == 1 else int(d.faces[k].beacon)

    def counts(self, d: _Design) -> tuple[int, ...] | None:
        two = len(self.stages) == 2
        if not self.cfg.allow_long_inserters and any(f.far for f in d.faces):
            return None
        out = []
        for k, s in enumerate(self.stages):
            least = self.least(k, d.rows, d.gap, self.beacon_rows(d, k), d.beacon_mode)
            if least is None:
                return None
            most = min((MAX_WIDTH + d.gap) // (s.machine.width + d.gap), least + MORE)
            n = next((n for n in range(least, most + 1) if self._arms_fit(d, k, n, (k,) if two else (0, 1))), None)
            if n is None:
                return None
            out.append(n)
        return tuple(out)

    def peak(self, d: _Design, k: int, n: int) -> float:
        """What the fastest machine of a row makes when the row makes just what is needed."""
        speeds = self.speeds(k, n, d.gap, self.beacon_rows(d, k), d.beacon_mode)
        return max(speeds) * min(1.0, self.stages[k].required_per_sec * 1.02 / d.rows / sum(speeds))

    def _per_item(self, k: int) -> dict[str, float]:
        """How much of everything goes in for one of the product, and 1 for the product."""
        s = self.stages[k]
        made = s.output_per_sec_each if _pours(s) or _sheds(s) else s.item_out_per_sec_each
        return {**{i: r / made for i, r in s.item_inputs_each}, s.item_name: 1.0, WASTE: _sheds(s)}

    def arm_rates(self, d: _Design, k: int, side: int, peak: float) -> tuple[float, float]:
        """What the arms of one machine that makes `peak` move on the near and on the far belt of that side."""
        per, f = self._per[k], d.faces[side]
        return sum(per[i] for i in f.near) * peak, sum(per[i] for i in f.far) * peak

    def _arms_fit(self, d: _Design, k: int, n: int, sides: tuple[int, ...]) -> bool:
        beacon_rows = self.beacon_rows(d, k)
        for side in sides:
            f = d.faces[side]
            if not f.near:
                continue
            tap = d.taps[k] if f.fluid else None
            swap = d.meet[side] == "swap" and d.rows > (1 if side else 2)
            # Many designs share this face: what decides here, without the rest
            key = (k, n, d.rows, f.near, f.far, swap, beacon_rows, d.beacon_mode if beacon_rows else 0, d.gap if beacon_rows or tap else 0, f.fluid, tap)
            if key not in self._fits:
                width = self.stages[k].machine.width
                near, far = self.arm_rates(d, k, side, self.peak(d, k, n))
                pipes = [_most_taken(tap, f.fluid, n, width, d.gap)]
                if tap and d.rows > 1:
                    pipes.append(_most_taken(tap.turned(width), f.fluid, n, width, d.gap))
                room = width - max(pipes)
                lying = [(f.near, near), (f.far, far)]
                ways = (lying, lying[::-1]) if swap else (lying,)
                self._fits[key] = all(sum(self.arms(goods, rate, bool(b), width)[1] for b, (goods, rate) in enumerate(way) if goods) <= room for way in ways)
            if not self._fits[key]:
                return False
        return True

    def belts_carry(self, faces: tuple[Face, Face], meet: tuple[str, str], rows: int) -> bool:
        made = {s.item_name for s in self.stages}
        for side, f in enumerate(faces):
            k = side if len(self.stages) == 2 else 0
            per = self._per[k]
            row = self.stages[k].required_per_sec / rows
            meets = rows > (1 if side else 2)
            for goods, middle in ((f.near, not f.far), (f.far, True)):
                shared = 2 if meets and not f.beacon and f.fluid != "under" and (meet[side] == "swap" or (meet[side] == "one" and middle)) else 1
                for i in goods:
                    if i == self.stages[-1].item_name or (i == WASTE and per[i]):
                        if row * per[i] > self.belt / 2 * OUT_FULL * (stack_in(self.cfg, i) if i in self.cfg.stacked else 1):
                            return False  # arms on one side fill one lane, the ones from the other side the other
                    elif row * per[i] * shared > self.belt * (1 if i in made else stack_in(self.cfg, i)) * FULL / len(goods):
                        return False
        return True


# --- pipes among the arms ---------------------------------------------------------------------------------------------


def _pipe_columns(tap: Tap | None, how: str, n: int, width: int, gap: int) -> dict[int, tuple[str, int]]:
    """The row of the arms: x -> (pipe or pipe-to-ground, where its open side looks)."""
    if tap is None or how not in ("beside", "under"):
        return {}
    at = [k * (width + gap) + (tap.odd if k % 2 else tap.even) for k in range(n)]
    if how == "under":
        return {x: ("pipe-to-ground", -1) for x in at}  # -1: towards the machine
    out: dict[int, tuple[str, int]] = {x: ("pipe", 0) for x in at}

    def join(a: int, b: int) -> None:
        """Connect two pipes over the tiles between them."""
        if b - a <= 3:
            out.update({x: ("pipe", 0) for x in range(a + 1, b)})
        elif b - a - 2 > PIPE_TUNNEL_REACH:
            raise _No
        else:
            out[a + 1], out[b - 1] = ("pipe-to-ground", WEST.value), ("pipe-to-ground", EAST.value)

    for a, b in zip(at, at[1:]):
        join(a, b)
    if at[0] > 2:
        out[0], out[at[0] - 1] = ("pipe-to-ground", WEST.value), ("pipe-to-ground", EAST.value)
    else:
        out.update({x: ("pipe", 0) for x in range(at[0])})
    return out


@lru_cache(maxsize=4096)
def _most_taken(tap: Tap | None, how: str, n: int, width: int, gap: int) -> int:
    """The most tiles that pipes take in front of one machine; the whole width when the pipes cannot be laid."""
    try:
        cols = _pipe_columns(tap, how, n, width, gap)
    except _No:
        return width
    return max(sum(k * (width + gap) <= x < k * (width + gap) + width for x in cols) for k in range(n))


# --- building ---------------------------------------------------------------------------------------------------------


def _bands(d: _Design, stages: list[StagePlan]) -> tuple[int, list[_Row], dict[str, list[int]]]:
    """Give every band its rows of tiles, from the top: (height, rows, the shared bands by name)."""
    rows = [_Row(flipped=r % 2 == 1) for r in range(d.rows)]
    lying: dict[str, list[int]] = {"beacon": [], "pipes": []}
    y = 0
    heights = [s.machine.height for s in stages]

    def put(name: str, *into: dict[str, int]) -> None:
        nonlocal y
        for place in into:
            place[name] = y
        if name in lying:
            lying[name].append(y)
        y += 3 if name == "beacon" else 1

    for i in range(d.rows + 1):
        side = i % 2
        f = d.faces[side]
        inwards = f.bands
        above = rows[i - 1].bottom if i else None
        below = rows[i].top if i < d.rows else None
        if above is not None and below is not None:
            how = d.meet[side] if inwards else "apart"
            if how == "swap":
                put("arms", above)
                for name in ("near", "far"):  # as the row above sees them; the row below reaches the near one with long arms
                    put(name, above, below)
                put("arms", below)
            else:
                shared = inwards[:1] if how == "one" else []
                for name in reversed(inwards[len(shared) :]):
                    put(name, above)
                for name in shared:
                    put(name, above, below)
                for name in inwards[len(shared) :]:
                    put(name, below)
        elif below is not None:
            for name in inwards:
                put(name, below)
        elif above is not None:
            for name in reversed(inwards):
                put(name, above)
        if i < d.rows:
            order = list(range(len(stages)))
            tops = [0] * len(stages)
            for j, k in enumerate(reversed(order) if rows[i].flipped else order):
                if j:
                    rows[i].hand = y
                    y += 1
                tops[k] = y
                y += heights[k]
            rows[i].machines = tops
    return y, rows, lying


def _columns(d: _Design, stages: list[StagePlan]) -> list[list[int]]:
    """Where the machines of every recipe stand."""
    spans = [_span(s, n, d.gap) for s, n in zip(stages, d.counts)]
    full = max(spans)
    out = []
    for s, n, span in zip(stages, d.counts, spans):
        w = s.machine.width
        if d.spread and span < full and len(stages) == 2:
            pitch = full / n
            out.append([round(k * pitch + (pitch - w) / 2) for k in range(n)])
        else:
            left = (full - span) // 2 if len(stages) == 2 else 0
            out.append([left + k * (w + d.gap) for k in range(n)])
    return out


def _build(d: _Design, stages: list[StagePlan], cfg: StudioConfig, joined: bool, thin: bool = True) -> Piece:
    sizer = _Sizer(stages, cfg)
    two = len(stages) == 2
    _, rows, _ = _bands(d, stages)
    xs = _columns(d, stages)
    if two and any(s.fluid_inputs_each for s in stages) and d.spread:
        raise _No  # the pipes are laid for even gaps
    plan = _Plan()
    # Machines
    for row in rows:
        for k, s in enumerate(stages):
            tap = d.taps[k]
            turn = Direction21((tap.turn + (8 if row.flipped else 0)) % 16) if tap else NORTH
            m = s.machine
            plan.entities += [
                PlacedEntity(
                    name=m.name, x=x, y=row.machines[k], width=m.width, height=m.height, direction=turn, quality=cfg.quality, recipe=s.recipe.name,
                    modules={s.machine_module: m.module_slots} if s.machine_module and m.module_slots else {}, role="primary",
                )
                for x in xs[k]
            ]  # fmt: skip
    # Beacons; the ones that are not needed go before the arms are chosen
    seen: set[int] = set()
    for row in rows:
        for side in (0, 1):
            y = _side(row, side).get("beacon")
            if y is None or y in seen:
                continue
            seen.add(y)
            k = side if two else 0
            span = xs[k][-1] + stages[k].machine.width - xs[k][0]
            many, off = _beacon_layout(span, d.beacon_mode)
            left = xs[k][0] + off
            plan.entities += [
                PlacedEntity(name="beacon", x=left + 3 * b, y=y, width=3, height=3, quality=cfg.quality, modules={stages[k].beacon_module: 2}, role="beacon")
                for b in range(many)
            ]
    if seen and thin:
        plan.entities = thinned(plan.entities, stages, cfg)
    peaks = _peaks(plan, rows, sizer)
    belts: dict[int, tuple[Goods, list[int]]] = {}  # y -> what lies on it, and the columns arms work on
    for row, peak in zip(rows, peaks):
        for side, f in enumerate(d.faces):
            k = side if two else 0
            _arms(plan, d, sizer, row, side, f, k, xs[k], belts, peak[k])
            _pipes(plan, d, stages[k], row, side, f, d.taps[k], xs[k])
        if two:
            _hand(plan, sizer, row, xs, cfg, peak)
    right = max(e.x2 for e in plan.entities) - 1
    _lay(plan, belts, stages, right, cfg, joined)
    if thin:
        _close_up(plan)
    _join_pipes(plan, stages, joined)
    _power(plan, cfg)
    plan.inputs = [replace(q, item=q.item.rstrip(APART)) for q in plan.inputs]
    return cropped(plan.entities, plan.inputs, plan.outputs)


def _close_up(plan: _Plan) -> None:
    """Take out rows of tiles that nothing is left on: a row of beacons between two rows of machines that was not needed."""
    full = {y for e in plan.entities for y in range(e.y, e.y2)}
    empty = [y for y in range(min(full), max(full)) if y not in full]
    if not empty:
        return

    def up(y: int) -> int:
        return y - sum(h < y for h in empty)

    plan.entities = [e.model_copy(update={"y": up(e.y)}) for e in plan.entities]
    plan.inputs = [replace(q, tile=(q.tile[0], up(q.tile[1]))) for q in plan.inputs]
    plan.outputs = [replace(q, tile=(q.tile[0], up(q.tile[1]))) for q in plan.outputs]


def _side(row: _Row, side: int) -> dict[str, int]:
    """Face 0 is above in a row the right way up, below in one that is upside down."""
    return row.top if (side == 0) != row.flipped else row.bottom


def _arms(
    plan: _Plan, d: _Design, sizer: _Sizer, row: _Row, side: int, f: Face, k: int, xs: list[int], belts: dict[int, tuple[Goods, list[int]]],
    peak: float,
) -> None:
    """The same arms before every machine: those that bring things in from the left, those that take the product out from the right."""
    at = _side(row, side)
    if "arms" not in at or not f.near:
        return
    s, cfg = sizer.stages[k], sizer.cfg
    y, w = at["arms"], s.machine.width
    out_item = sizer.stages[-1].item_name
    going = _outs(sizer.stages)
    outwards = NORTH if (side == 0) != row.flipped else SOUTH
    inwards = SOUTH if outwards == NORTH else NORTH
    rates = dict(zip(("near", "far"), sizer.arm_rates(d, k, side, peak)))
    tap = d.taps[k]
    pipes = _pipe_columns(tap.turned(w) if tap and row.flipped else tap, f.fluid, len(xs), w, d.gap)
    todo: list[tuple[str, int, bool, int]] = []  # inserter, belt y, takes the product out, how many
    for name, goods in (("near", f.near), ("far", f.far)):
        if not goods:
            continue
        by = at[name]
        arm, count = sizer.arms(goods, rates[name], abs(by - y) > 1, w)
        belts.setdefault(by, (goods, []))
        takes = [] if not s.waste or goods not in going else list(s.waste) if goods == (WASTE,) else [out_item, *_spoiled(out_item)]
        todo.append((arm, by, goods in going, count, takes))
    for x in xs:
        free = [c for c in range(x, x + w) if c - xs[0] not in pipes]
        if sum(t[3] for t in todo) > len(free):
            raise _No
        for arm, by, out, count, takes in todo:
            for _ in range(count):
                c = free.pop() if out else free.pop(0)
                plan.entities.append(PlacedEntity(name=arm, x=c, y=y, direction=inwards if out else outwards, quality=cfg.quality, role="inserter", filters=takes))
                belts[by][1].append(c)


def _pipes(plan: _Plan, d: _Design, s: StagePlan, row: _Row, side: int, f: Face, tap: Tap | None, xs: list[int]) -> None:
    """The fluid of one row, up to the pipe it shares with others."""
    if not f.fluid or tap is None:
        return
    at = _side(row, side)
    fluid = s.item_name if _pours(s) else s.fluid_inputs_each[0][0]
    outwards = NORTH if (side == 0) != row.flipped else SOUTH
    inwards = SOUTH if outwards == NORTH else NORTH
    w = s.machine.width
    t = tap.turned(w) if row.flipped else tap
    taken = {(e.x, e.y) for e in plan.entities if e.role == "pipe"}

    def pipe(name: str, x: int, y: int, way: Direction21 = NORTH) -> None:
        if (x, y) not in taken:
            taken.add((x, y))
            plan.entities.append(PlacedEntity(name=name, x=x, y=y, direction=way, role="pipe", fluid_name=fluid))

    if f.fluid == "row":
        # With beacons behind a pipe row, underground pipes leave gaps for power poles so machines need no gaps between them
        if f.beacon:
            try:
                for c, (name, way) in _pipe_columns(t, "beside", len(xs), w, d.gap).items():
                    pipe(name, xs[0] + c, at["pipes"], Direction21(way))
                return
            except _No:
                pass
        cols = [x + (t.odd if j % 2 else t.even) for j, x in enumerate(xs)]
        for x in range(min(cols), max(cols) + 1):
            pipe("pipe", x, at["pipes"])
        return
    for c, (name, way) in _pipe_columns(t, f.fluid, len(xs), w, d.gap).items():
        x = xs[0] + c
        pipe(name, x, at["arms"], inwards if way == -1 else Direction21(way))
        if f.fluid == "under":
            pipe("pipe-to-ground", x, at["ends"], outwards)
    if f.fluid == "under":
        cols = [xs[0] + c for c in _pipe_columns(t, f.fluid, len(xs), w, d.gap)]
        for x in range(min(cols), max(cols) + 1):
            pipe("pipe", x, at["pipes"])


def _join_pipes(plan: _Plan, stages: list[StagePlan], joined: bool) -> None:
    """One entry for every row of pipes: its west end, led to the edge of a piece that has to work on its own."""
    poured = {s.item_name for s in stages if _pours(s)}
    fluids = {s.fluid_inputs_each[0][0] for s in stages if s.fluid_inputs_each} | poured
    if not fluids:
        return
    # Rows that share a pipe may start at other columns: close the holes between plain pipes of one row
    taken = {(x, y) for e in plan.entities for x in range(e.x, e.x2) for y in range(e.y, e.y2)}
    left = min(e.x for e in plan.entities)
    for fluid in sorted(fluids):
        mine = [e for e in plan.entities if e.role == "pipe" and e.fluid_name == fluid]
        plain = sorted((e.y, e.x) for e in mine if e.name == "pipe")
        for (y, a), (y2, b) in zip(plain, plain[1:]):
            if y != y2 or any(e.y == y and a < e.x < b for e in mine):
                continue  # the next row, or a tunnel between them
            for x in range(a + 1, b):
                if (x, y) in taken:
                    raise _No
                taken.add((x, y))
                plan.entities.append(PlacedEntity(name="pipe", x=x, y=y, role="pipe", fluid_name=fluid))
        right = max(e.x2 for e in plan.entities) - 1
        for y in sorted({e.y for e in mine}):
            line = sorted((e for e in mine if e.y == y), key=lambda e: e.x)
            head = line[-1] if fluid in poured else line[0]  # what is poured leaves to the east, like all that goes out
            if head.name == "pipe-to-ground" and head.direction not in (EAST, WEST):
                continue  # one end of a tunnel under the belts
            x = head.x
            step = 1 if fluid in poured else -1
            while not joined and (x < right if fluid in poured else x > left):
                x += step
                if (x, y) in taken:
                    raise _No
                taken.add((x, y))
                plan.entities.append(PlacedEntity(name="pipe", x=x, y=y, role="pipe", fluid_name=fluid))
            tunnel = x == head.x and head.name == "pipe-to-ground"
            if fluid in poured:
                plan.outputs.append(Port(fluid, "fluid", (x, y), EAST.value, tunnel))
            else:
                plan.inputs.append(Port(fluid, "fluid", (x, y), (WEST if tunnel else EAST).value, tunnel))


def _hand(plan: _Plan, sizer: _Sizer, row: _Row, xs: list[list[int]], cfg: StudioConfig, peak: list[float]) -> None:
    """Arms from the producers straight to the consumers."""
    first, last = sizer.stages
    beacons = [e for e in plan.entities if e.role == "beacon"]
    makers = [m for m in plan.entities if m.role == "primary" and m.y == row.machines[0]]
    makes = min(stage_output(first, sizer.config, sum(reaches(b, m) for b in beacons)) for m in makers)
    needs = sizer._per[1][first.item_name] * peak[1]
    if makes * len(makers) < needs * len(xs[1]) * 0.97:
        raise _No
    needs = min(needs, makes * len(makers) / len(xs[1]) * 0.999)
    _hand_over(
        plan, row.hand, replace(first, item_out_per_sec_each=makes), xs[0],
        replace(last, item_inputs_each=[(first.item_name, needs)], exact_machines=1.0, machine_count=1), xs[1], SOUTH if row.flipped else NORTH, cfg,
    )  # fmt: skip


def _lay(plan: _Plan, belts: dict[int, tuple[Goods, list[int]]], stages: list[StagePlan], right: int, cfg: StudioConfig, joined: bool) -> None:
    """Straight belts, no longer than their arms need. Things come in from the west, the product and the waste leave to the east."""
    name = BELTS[cfg.belt_tier].belt_name
    going = _outs(stages)
    start = min(x for _, xs in belts.values() for x in xs)
    start = min(start, 0)
    if not joined:
        start = min(start, min(e.x for e in plan.entities))
    waste = sorted(y for y, (goods, _) in belts.items() if goods == (WASTE,))
    # A belt that brings perishables ends under the last arm that takes from it, and the arm that takes spoilage picks from
    # that same tile. Any tile more fills up with fresh things nobody takes, and spoilage behind them stays under the last
    # machine's arm for good (bioflux, 8.2/s before a standstill and 6.5/s after). The nearest to the waste belt comes first
    rotting = sorted(
        (y for y, (goods, _) in belts.items() if goods not in going and any(map(_perishes, goods))),
        key=lambda y: (min(abs(y - w) for w in waste), y),
    ) if waste else []
    stubs = {y: right + 2 + k for k, y in enumerate(rotting)}
    if any(x == max(belts[y][1]) + 3 for y, x in stubs.items()):  # room for a second arm, see _clear_end
        stubs = {y: x + 1 for y, x in stubs.items()}
    right = max([right, *stubs.values()])
    back: dict[int, bool] = {}
    for y in sorted(belts):
        # Next to a belt that is joined from both sides there is no way in: the second one comes from the other end
        goods, beside = belts[y][0], belts.get(y - 1)
        if goods not in going:
            back[y] = not waste and joined and beside is not None and beside[0] not in going and not back.get(y - 1) and len(goods) + len(beside[0]) > 2
    for y in sorted(belts):
        goods, used = belts[y]
        if goods in going:
            for x in range(min(used), right + 1):
                plan.entities.append(PlacedEntity(name=name, x=x, y=y, direction=EAST, role="out_belt"))
            plan.outputs.append(Port(goods[0], "item", (right, y), EAST.value, False))
            continue
        lo, hi, way = (min(used), right, WEST) if back[y] else (start, max(used), EAST)
        if joined and len(goods) == 2:
            # A belt beside it that runs the other way must not end at the junction: it would pour its things in (laser turrets: 57%)
            for n in (y - 1, y + 1):
                if n in back and back[n] != back[y]:
                    end = min(belts[n][1]) if back[n] else max(belts[n][1])
                    lo, hi = (lo, max(hi, end + 1)) if back[y] else (min(lo, end - 1), hi)
        for x in range(lo, hi + 1):
            plan.entities.append(PlacedEntity(name=name, x=x, y=y, direction=way, role="in_belt"))
        entry = hi if back[y] else lo
        if len(goods) == 1 or not joined:
            plan.inputs += [Port(i, "item", (entry, y), way.value, False) for i in goods]
            continue
        x = entry + (1 if back[y] else -1)
        for dy, turn, item in ((-1, SOUTH, goods[0]), (0, way, ""), (1, NORTH, goods[1])):
            plan.entities.append(PlacedEntity(name=name, x=x, y=y + dy, direction=turn, role="in_belt"))
            if item:
                plan.inputs.append(Port(item, "item", (x, y + dy), turn.value, False))
    for y in rotting:
        _clear_end(plan, y, max(belts[y][1]), stubs[y], min(waste, key=lambda w: abs(y - w)), cfg)


def _clear_end(plan: _Plan, y: int, end: int, x: int, to: int, cfg: StudioConfig) -> None:
    """The arm at the end of a belt with perishables (its last tile is `end`) and the belt from it, along the same row to
    column `x` and then into the waste belt, under what is in the way."""
    belt = BELTS[cfg.belt_tier]
    arm = "inserter" if cfg.inserter_tier == "inserter" else "fast-inserter"
    step, way = (1, SOUTH) if to > y else (-1, NORTH)
    taken = {(e.x, ty) for e in plan.entities for ty in range(e.y, e.y2)}
    arms = [end + 1]
    if way == SOUTH and end + 2 < x and y + step != to and (x, y + step) in taken:
        # It goes underground at once, and a tunnel that runs south takes from a belt on its west side only the north lane.
        # Arms put things on the south lane, so a second arm puts them right on the tunnel (jellynut: half the rate was lost)
        if end + 3 == x:
            raise _No
        arms.append(x - 1)
    plan.entities += [PlacedEntity(name=arm, x=c, y=y, direction=WEST, quality=cfg.quality, role="inserter", filters=[WASTE]) for c in arms]
    plan.entities += [PlacedEntity(name=belt.belt_name, x=c, y=y, direction=EAST, role="out_belt") for c in range(end + 2, x) if c not in arms]
    at = y
    while at != to:
        if (x, at) in taken:
            raise _No
        over = 0
        while (x, at + step * (over + 1)) in taken and at + step * (over + 1) != to:
            over += 1
        if not over:
            plan.entities.append(PlacedEntity(name=belt.belt_name, x=x, y=at, direction=way, role="out_belt"))
            at += step
            continue
        out = at + step * (over + 1)
        if over > belt.max_underground_gap or out == to:
            raise _No
        for ty, io in ((at, "input"), (out, "output")):
            plan.entities.append(PlacedEntity(name=belt.underground_name, x=x, y=ty, direction=way, io_type=io, role="out_belt"))
        at = out + step
