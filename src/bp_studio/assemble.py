"""Puts finished cells together like a puzzle: raw inputs anywhere on the left wall, the product on the right wall.

Placing, wiring and polishing happen in Rust (`rust_vlsi/src/puzzle.rs`). This side prepares the pieces, then finishes
the factories that come back: icon panels, power poles and the flow check.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from contextlib import suppress
from dataclasses import dataclass, field, replace
from collections.abc import Callable
import json
import math
import os
from pathlib import Path
import time
from typing import Any

from bp_studio.beacons import reaches
from bp_studio.catalog import STAYS, BEACON_EFF, BELTS, FUEL_ITEM, MACHINES, PIPE_TUNNEL_REACH, POLES, QUALITY_MULT, PoleSpec, fuel_per_sec, get_fluidbox_ports, get_recipe, left_per_craft, scaled_module_effects, stack_in, stack_made, stacks_in
from bp_studio.flow import check_flow, check_fluids, one_lane_entries
from bp_studio.oracle import LANES
from bp_studio.layout import _count_beacons_per_machine, poles_for
from bp_studio.models import BlueprintVariant, Direction21, PlacedEntity, StageReport, StudioConfig, TileMode
from bp_studio.multi import is_multi, make_product_rates, planned_rates
from bp_studio.pieces import UNDERGROUND_SPAN, VEC, Piece, Port, Tile, _Network, is_belt, is_pipe, rotate, step, tiles_of
from bp_studio.planner import WASTE, DagSolution, _short, estimate_power_mw
from bp_studio.procs import run_stoppable
from bp_studio.vlsi_bridge import RUST_BIN


TOOLS = ("squeeze", "shorten", "swap", "rebuild", "nudge")  # as in tighten.rs
MIXED_FULL = 0.95  # how full a belt into a mixer may be planned
LANE_FULL = 0.9  # how full one lane may be planned that arms or a belt from the side fill
LANE_SAFE = 0.75  # how full a belt fed by machines may be planned


@dataclass
class CellLayout:
    """One kind of cell, finished: `rate` is what one copy must make, `needs` what it takes in, `capacity` its limit."""

    item: str
    copies: int
    piece: Piece
    rate: float
    needs: dict[str, float]
    capacity: float
    extra: dict[str, float] = field(default_factory=dict)  # byproducts of one copy: they have to be taken away
    uneven: set[int] = field(default_factory=set, kw_only=True)  # outputs that fill mostly one lane of their belt
    narrow: set[Tile] = field(default_factory=set, kw_only=True)  # entries that take things from one lane of their belt only
    others: list[Piece] = field(default_factory=list, kw_only=True)  # other layouts of this cell that work in Factorio


@dataclass
class Gain:
    """One improvement in the second stage; sizes are width, height and number of belts and pipes."""

    tool: str
    before: tuple[int, int, int]
    after: tuple[int, int, int]


@dataclass
class Factory:
    entities: list[PlacedEntity]
    width: int
    height: int
    flow_share: float
    flow_problems: list[str] = field(default_factory=list)
    state: dict[str, Any] = field(default_factory=dict)  # where the solver can go on from
    gaps: int = 0  # how many times entries of the same raw material are interrupted
    exit_gaps: int = 0  # how many times multi-product exits on the right edge are not next to each other

    @property
    def cost(self) -> tuple[int, int]:
        """Smaller first; with the same area the one built from fewer things. Every gap between equal entries counts as 1% more."""
        return round(self.area * (1 + 0.01 * self.gaps + 0.10 * self.exit_gaps)), len(self.entities)

    @property
    def area(self) -> int:
        return self.width * self.height


@dataclass
class _Net:
    name: str  # item, plus "#n" when one belt is not enough
    kind: str
    sources: list[tuple[int, int]]  # (piece, output index); empty = enters through the left wall
    sinks: list[tuple[int, int]]  # empty = leaves through the right wall
    flow: float | None = None  # explicit rate for display panel when a net carries a split share
    exit_group: int = 0  # > 0: leaves side by side with other exits in the same group on the right edge


def output_splitter(item: str, belt_tier: str, priority_internal: bool = True) -> Piece:
    """1-to-2 splitter for a product that is both sent out on the right edge and used inside.

    Port 0 (left side, north when facing East) feeds internal consumers; port 1 (right side) leaves to the right edge.
    With `priority_internal`, internal machines take what they need and the rest overflows to the exit; without it,
    both sides share 50/50 (which prevents an over-provisioned internal consumer from starving the exit).
    """
    belt = BELTS[belt_tier]
    rules = {"output_priority": "left"} if priority_internal else None
    sp = PlacedEntity(name=belt.splitter_name, x=0, y=0, width=1, height=2, direction=Direction21.EAST, role="in_belt", splitter=rules)
    return Piece(
        [sp], 1, 2,
        [Port(item, "item", (0, 0), Direction21.EAST.value, True)],
        [Port(item, "item", (0, 0), Direction21.EAST.value, False), Port(item, "item", (0, 1), Direction21.EAST.value, False)],
    )


def fluid_tee(fluid: str) -> Piece:
    """1x1 pipe joining an internal consumer and an external exit for a fluid product that is also used inside."""
    p = PlacedEntity(name="pipe", x=0, y=0, direction=Direction21.EAST, role="pipe", fluid_name=fluid)
    return Piece(
        [p], 1, 1,
        [Port(fluid, "fluid", (0, 0), Direction21.EAST.value, False)],
        [Port(fluid, "fluid", (0, 0), Direction21.EAST.value, False), Port(fluid, "fluid", (0, 0), Direction21.EAST.value, False)],
    )


def mixer(item: str, into: int, out: int, belt_tier: str) -> Piece:
    """Belts side by side, joined by splitters again and again, so that what comes in on `into` belts leaves evenly on `out`."""
    belt = BELTS[belt_tier]
    rows = max(into, out)
    columns = 1 if rows == 2 else rows  # a splitter passes items on by one belt, and they may have to get from one side to the other
    entities = []
    for x in range(columns):
        y = 0
        while y < rows:
            if y % 2 == x % 2 and y + 1 < rows:
                entities.append(PlacedEntity(name=belt.splitter_name, x=x, y=y, width=1, height=2, direction=Direction21.EAST, role="in_belt"))
                y += 2
            else:
                entities.append(PlacedEntity(name=belt.belt_name, x=x, y=y, direction=Direction21.EAST, role="in_belt"))
                y += 1

    def spread(n: int, x: int) -> list[Port]:
        return [Port(item, "item", (x, (2 * k + 1) * rows // (2 * n)), Direction21.EAST.value, True) for k in range(n)]

    return Piece(entities, columns, rows, spread(into, 0), spread(out, columns - 1))


def _paired(p: Piece) -> tuple[Piece, list[tuple[str, str]]]:
    """The same piece without its junctions: a belt with one ingredient on each lane arrives ready. Also, which pairs."""
    net = _Network(p.entities)
    before: dict[Tile, list[Tile]] = defaultdict(list)
    for t, nexts in net.next.items():
        for n in nexts:
            before[n].append(t)
    ports = {q.tile: q for q in p.inputs if q.kind == "item"}
    entities, inputs, pairs = list(p.entities), list(p.inputs), []
    for t, e in net.at.items():
        mine = [ports[b] for b in before[t] if b in ports]
        if not is_belt(e) or e.name in UNDERGROUND_SPAN or e.width * e.height > 1 or len(before[t]) != 2 or len(mine) != 2:
            continue
        way = e.direction.value
        if any((q.direction - way) % 8 != 4 or before[q.tile] or q.item == mine[0].item and q is not mine[0] for q in mine):
            continue
        a, b = sorted(q.item for q in mine)
        entities = [x for x in entities if (x.x, x.y) not in (mine[0].tile, mine[1].tile)]
        inputs = [q for q in inputs if q not in mine]
        inputs.append(Port(f"{a}|{b}", "item", t, way, True))
        pairs.append((a, b))
    if not pairs:
        return p, []
    x0, y0 = min(e.x for e in entities), min(e.y for e in entities)

    def moved(q: Port) -> Port:
        return replace(q, tile=(q.tile[0] - x0, q.tile[1] - y0))

    return Piece(
        [e.model_copy(update={"x": e.x - x0, "y": e.y - y0}) for e in entities], max(e.x2 for e in entities) - x0, max(e.y2 for e in entities) - y0,
        [moved(q) for q in inputs], [moved(q) for q in p.outputs],
    ), pairs


def share_lanes(cells: list[CellLayout], cfg: StudioConfig) -> list[CellLayout] | None:
    """Cells that take the same two ingredients on one belt get them on one belt from the start: one line instead of two.

    A small junction of its own puts both ingredients on it. None when no two cells have such a pair.
    """
    lane = BELTS[cfg.belt_tier].items_per_sec / 2
    inside = {i for c in cells for i in (c.item, *c.extra)}
    thick = thick_items(cells, cfg)
    high = {i: thick.get(i, 1) if i in inside else stack_in(cfg, i) for c in cells for i in c.needs}
    made = [_paired(c.piece) for c in cells]
    # A cell takes part with all its pairs or not at all, so a pair may lose users when another one has too few
    good = {p for _, pairs in made for p in pairs}
    while True:
        users: Counter[tuple[str, str]] = Counter()
        for c, (_, pairs) in zip(cells, made):
            if set(pairs) <= good:
                users.update({p: c.copies * pairs.count(p) for p in set(pairs)})
        left = {p for p in good if users[p] > 1}
        if left == good:
            break
        good = left
    if not good:
        return None
    flow: dict[tuple[str, str], list[float]] = defaultdict(lambda: [0.0, 0.0])

    def room(x: float, y: float) -> float:
        """What a belt with `x` on one lane and `y` on the other counts as: a lane that is nearly full takes a belt of its own."""
        return max(x + y, 2 * max(x, y) * LANE_SAFE / 0.95)

    out = []
    for c, (piece, pairs) in zip(cells, made):
        if not pairs or not set(pairs) <= good:
            out.append(c)
            continue
        needs = dict(c.needs)
        for a, b in set(pairs):
            n, parts = pairs.count((a, b)), []
            for k, item in enumerate((a, b)):
                rest = sum(q.item == item for q in piece.inputs)
                parts.append(c.needs[item] * n / (rest + sum(item in p for p in pairs)))
                flow[a, b][k] += parts[k] * c.copies
                needs[item] -= parts[k]
                if not rest:
                    needs[item] = 0.0
            needs[f"{a}|{b}"] = room(parts[0] / high[a], parts[1] / high[b])
        needs = {i: r for i, r in needs.items() if r > 0 or any(q.item == i for q in piece.inputs)}
        out.append(replace(c, piece=piece, needs=needs, others=[]))
    belt = BELTS[cfg.belt_tier].belt_name
    for pair in sorted(good):
        a, b = pair
        load = [flow[pair][0] / high[a], flow[pair][1] / high[b]]
        whole = sum(load)
        copies = max(1, math.ceil(max(load) / lane - 0.005), math.ceil(whole / (2 * lane) - 0.005))
        junction = Piece(
            [PlacedEntity(name=belt, x=0, y=y, direction=d, role="in_belt") for y, d in ((0, Direction21.SOUTH), (1, Direction21.EAST), (2, Direction21.NORTH))], 1, 3,
            [Port(a, "item", (0, 0), Direction21.SOUTH.value, False), Port(b, "item", (0, 2), Direction21.NORTH.value, False)],
            [Port(f"{a}|{b}", "item", (0, 1), Direction21.EAST.value, False)],
        )
        # as much as its users count, so that the two sides of the belt agree
        rate = sum(c.needs.get(f"{a}|{b}", 0.0) * c.copies for c in out) / copies
        out.insert(0, CellLayout(f"{a}|{b}", copies, junction, rate, {a: flow[pair][0] / copies, b: flow[pair][1] / copies}, rate))
    return out


def joint(item: str, belt_tier: str) -> Piece:
    """Two belts of one thing become one: each joins it from its own side and has a lane for itself."""
    belt = BELTS[belt_tier].belt_name
    e, s, n = Direction21.EAST, Direction21.SOUTH, Direction21.NORTH
    body = [PlacedEntity(name=belt, x=0, y=y, direction=d, role="in_belt") for y, d in ((0, s), (1, e), (2, n))]
    return Piece(body, 1, 3, [Port(item, "item", (0, 0), s.value, False), Port(item, "item", (0, 2), n.value, False)], [Port(item, "item", (0, 1), e.value, False)])


def _onto_belts(entities: list[PlacedEntity], item: str) -> list[int]:
    """Numbers of the arms that put `item` from the machines that make it onto a belt."""
    makers = {t for e in entities if e.recipe and any(n == item for n, _, _ in get_recipe(e.recipe).results) for t in tiles_of(e)}
    belts = {t for e in entities if is_belt(e) for t in tiles_of(e)}
    out = []
    for k, e in enumerate(entities):
        if e.role != "inserter" or e.filters:
            continue
        dx, dy = VEC[e.direction.value]
        reach = 2 if e.name == "long-handed-inserter" else 1
        if (e.x + dx * reach, e.y + dy * reach) in makers and (e.x - dx * reach, e.y - dy * reach) in belts:  # it points to where it takes
            out.append(k)
    return out


def in_stacks(entities: list[PlacedEntity], item: str) -> list[PlacedEntity]:
    """The same layout with stack inserters wherever `item` is put on a belt; long arms stay, nothing else reaches as far."""
    these = {k for k in _onto_belts(entities, item) if entities[k].name not in ("stack-inserter", "long-handed-inserter")}
    return [e.model_copy(update={"name": "stack-inserter"}) if k in these else e for k, e in enumerate(entities)] if these else entities


def lays_stacks(entities: list[PlacedEntity], item: str) -> bool:
    """Does all of `item` that leaves the machines for a belt lie in stacks?"""
    arms = _onto_belts(entities, item)
    return bool(arms) and all(entities[k].name == "stack-inserter" for k in arms)


def _one_sided(p: Piece, item: str) -> float:
    """How much of `item` leaves on the fuller lane of its belt, 0.5 to 1."""
    made: dict[tuple[int, int, int], dict[str, float]] = {}
    check_flow(p.entities, {}, True, made=made)
    worst = 0.5
    for q in p.outputs:
        if q.item == item and q.kind == "item":
            left, right = (made.get((*q.tile, lane), {}).get(item, 0.0) for lane in (0, 1))
            worst = max(worst, max(left, right) / (left + right) if left + right else 1.0)
    return worst


def thick_items(cells: list[CellLayout], cfg: StudioConfig) -> dict[str, float]:
    """What cells hand to each other in stacks, and how many times more of it than of single pieces a belt then carries.

    So full a belt is counted by its fuller lane: arms fill one, and a belt that joins another from the side goes on one lane
    whatever it brought. Two cells of cable on one belt, 97 a second each, gave 120 and the factory made 62% of its plan."""
    high = stack_made(cfg)
    if high == 1 or is_multi(cfg):
        return {}
    used = {i for c in cells for i in c.needs}
    extra = {i for c in cells for i in c.extra}
    belt = BELTS[cfg.belt_tier].items_per_sec
    out: dict[str, float] = {}
    for i in sorted({c.item for c in cells} & used - extra):
        makers = [c for c in cells if c.item == i]
        if sum(c.copies * c.rate for c in makers) <= belt * LANE_SAFE:
            continue  # single pieces fit on one belt: nothing depends on the stacks
        pieces = [p for c in makers for p in (c.piece, *c.others)]
        if all(lays_stacks(p.entities, i) for p in pieces):
            exits = sum(c.copies * sum(q.item == i for q in c.piece.outputs) for c in makers)
            out[i] = high / (2.0 * (max(_one_sided(p, i) for p in pieces) if exits == 1 else 1.0))
    return out


def balancer(item: str, belt_tier: str) -> Piece:
    """Whatever comes in, both lanes of the belt that leaves carry the same: each half joins it from another side."""
    belt = BELTS[belt_tier]
    e, s, n = Direction21.EAST, Direction21.SOUTH, Direction21.NORTH
    way = {(1, 0): e, (2, 0): s, (1, 1): s, (1, 2): e, (2, 2): n, (2, 1): e}
    split = PlacedEntity(name=belt.splitter_name, x=0, y=0, width=1, height=2, direction=e, role="in_belt")
    body = [split, *(PlacedEntity(name=belt.belt_name, x=x, y=y, direction=d, role="in_belt") for (x, y), d in way.items())]
    return Piece(body, 3, 3, [Port(item, "item", (0, 0), e.value, True)], [Port(item, "item", (2, 1), e.value, False)])


def narrow_inputs(p: Piece) -> set[Tile]:
    """Entries of a piece that take from one lane of their belt only."""
    entries: dict[str, list[Tile]] = defaultdict(list)
    for q in p.inputs:
        if q.kind == "item":
            entries[q.item].append(q.tile)
    return one_lane_entries(p.entities, entries)


def leftovers(cells: list[CellLayout], cfg: StudioConfig) -> dict[str, tuple[float, bool]]:
    """Byproducts that other cells use, as stone from lava: how much of each is left over, and does it feed its users?

    What the users do not take has to leave, or its belt fills up and the machines that make it stop. A splitter gives the
    users at most half of it, so when they need more, everything goes out and theirs comes in from outside. The same goes
    for fluids: a pipe with an exit would leave its users dry.
    """
    made = {c.item for c in cells}
    supply: dict[str, float] = defaultdict(float)
    demand: dict[str, float] = defaultdict(float)
    for c in cells:
        for item, rate in c.extra.items():
            supply[item] += rate * c.copies
        for item, rate in c.needs.items():
            demand[item] += rate * c.copies
    belt = BELTS[cfg.belt_tier].items_per_sec
    fluids = {q.item for c in cells for q in c.piece.outputs if q.kind == "fluid"}
    out = {}
    for item in supply.keys() & demand.keys() - made - {WASTE}:  # spoilage that leaves is not what comes in
        if item in fluids and supply[item] <= 1.02 * demand[item]:
            continue
        feeds = item not in fluids and supply[item] >= 2.2 * demand[item] and supply[item] <= belt * LANE_SAFE
        out[item] = (supply[item] - demand[item] if feeds else supply[item], feeds)
    return out


class Unbuildable(Exception):
    """These cells need more than the router can do (for example one port that carries over a full belt)."""


class NoPort(Unbuildable):
    """A cell that nothing can be brought to, or taken from."""


class Assembler:
    def __init__(
        self, cells: list[CellLayout], cfg: StudioConfig, copies: int = 1, mixers: bool = False, lanes: int = 1, full: float = MIXED_FULL, own_inputs: bool = False,
    ) -> None:
        """`copies`: how many of these factories will be stacked, so that the whole stack can be about square.

        `mixers`: belts that cannot be dealt to the cells one by one are joined by splitters. `lanes`: how much wider than
        usual the lanes between the cells may be at first. `full`: share of a belt that is planned for. All for big factories.
        `own_inputs`: what comes from outside comes to every cell on belts of its own, also when two take the same.
        """
        if any(wrong_pole(p.entities, cfg.pole_type) for c in cells for p in (c.piece, *c.others)):
            raise Unbuildable("a piece stands on other power poles than the chosen one")
        self.full = full
        self.may_mix = mixers
        self.own_inputs = own_inputs
        self.mixers: list[CellLayout] = []  # small pieces with splitters that stand between the cells
        self.cfg = cfg
        self.cells = cells
        self.owner = [c for c in cells for _ in range(c.copies)]
        self.turns = {}
        for c in cells:
            turns = [c.piece]
            for _ in range(3):
                turns.append(rotate(turns[-1]))
            for other in c.others:
                same = _same_ports(c.piece, other)
                for _ in range(4 if same else 0):
                    turns.append(same)
                    same = rotate(same)
            self.turns[id(c)] = turns
        self.nets = self._nets()
        kinds = [*cells, *self.mixers]
        self.attempts = 0
        self.tries: dict[str, int] = {}
        self.gains: list[Gain] = []
        belt = BELTS[cfg.belt_tier]
        # Belts with the same raw material come in next to each other
        raw: dict[str, list[int]] = defaultdict(list)
        for k, n in enumerate(self.nets):
            if not n.sources:
                raw[n.name.split("#")[0]].append(k)
        same = {k: g for g, ks in enumerate(raw.values(), 1) if len(ks) > 1 for k in ks}
        self.spec = {
            "shapes": [[self._shape(t) for t in self.turns[id(c)]] for c in kinds],
            "pieces": [k for k, c in enumerate(kinds) for _ in range(c.copies)],
            "nets": [
                {
                    "fluid": n.kind == "fluid", "sources": n.sources, "sinks": n.sinks, "group": same.get(k, 0),
                    **({"exit_group": n.exit_group} if n.exit_group else {}),
                }
                for k, n in enumerate(self.nets)
            ],
            "belt_span": belt.max_underground_gap + 1 if cfg.allow_logistics else 1,
            "pipe_span": PIPE_TUNNEL_REACH,
            "copies": copies,
            "lanes": lanes,
        }

    def _nets(self) -> list[_Net]:
        capacity = BELTS[self.cfg.belt_tier].items_per_sec
        product = self.cells[-1].item
        sinks: dict[str, list[tuple[float, tuple[int, int]]]] = defaultdict(list)
        sources: dict[str, list[tuple[float, tuple[int, int]]]] = defaultdict(list)
        kinds: dict[str, str] = {}
        inside = {i for c in self.owner for i in (c.item, *c.extra)}
        thick = thick_items(self.cells, self.cfg)
        for i, c in enumerate(list(self.owner)):
            p = self.turns[id(c)][0]
            for ports, rates, into in ((p.inputs, c.needs, sinks), (p.outputs, {i: r for i, r in {**c.extra, c.item: c.rate}.items() if i not in STAYS}, sources)):
                count = defaultdict(int)
                for q in ports:
                    count[q.item] += 1
                for k, q in enumerate(ports):
                    rate = rates.get(q.item, 0.0) / count[q.item]
                    if into is sinks and q.kind == "item" and q.item not in inside:
                        rate /= stack_in(self.cfg, q.item)
                    rate /= thick.get(q.item, 1)  # as much of a belt as it takes; the panels tell the amounts themselves
                    if into is sinks and q.tile in c.narrow:
                        rate = max(rate, min(2 * rate, capacity))  # it needs as much room as if it took from both lanes
                    into[q.item].append((rate, (i, k)))
                    kinds[q.item] = q.kind
                missing = set(rates) - set(count)
                if missing:
                    raise NoPort(f"{c.item}: no port for {sorted(missing)}")
        nets = []
        groups_of = [(item, kind, sources.get(item, []), sinks.get(item, [])) for item, kind in kinds.items()]
        if self.own_inputs:
            groups_of = [
                part for item, kind, outs, ins in groups_of
                for part in ([(item, kind, outs, ins)] if outs else [(item, kind, [], [s for s in ins if s[1][0] == i]) for i in sorted({p[0] for _, p in ins})])
            ]
        # Nutrients made by chambers that burn nutrients, and spoilage as an ingredient: what comes in comes from outside,
        # what is left goes out, on belts of their own
        for both in (*((product,) if product == FUEL_ITEM else ()), WASTE):
            if sinks.get(both) and sources.get(both):
                groups_of = [g for g in groups_of if g[0] != both] + [(both, "item", sources[both], []), (both, "item", [], sinks[both])]
        for item, (left, feeds) in leftovers(self.cells, self.cfg).items():
            outs, ins, kind = sources[item], sinks[item], kinds[item]
            groups_of = [g for g in groups_of if g[0] != item]
            if feeds:
                me = self._add(item, mixer(item, 1, 2, self.cfg.belt_tier), sum(r for r, _ in outs))
                self.mixers[-1].rate = 2 * left  # what the panel at its exit says: one of its two belts
                nets += [_Net(f"{item}#in", "item", [p for _, p in outs], [(me, 0)]), _Net(f"{item}#use", "item", [(me, 0)], [p for _, p in ins]),
                         _Net(f"{item}#out", "item", [(me, 1)], [])]
            else:
                groups_of += [(item, kind, outs, []), (item, kind, [], ins)]
        multi = is_multi(self.cfg)
        products = planned_rates(self.cfg) if multi else {product: self.cfg.target_items_per_sec}
        for item, kind, outs, ins in groups_of:
            if multi and item in products and ins and outs:
                # A product that is both sent out on the right edge and used inside by another product
                d_ext = products[item]
                d_int = sum(r for r, _ in ins)
                total_rate = d_ext + d_int
                if kind == "fluid":
                    me = self._add(item, fluid_tee(item), total_rate)
                    nets += [
                        _Net(f"{item}#in", "fluid", [p for _, p in outs], [(me, 0)], flow=total_rate),
                        _Net(f"{item}#use", "fluid", [(me, 0)], [p for _, p in ins], flow=d_int),
                        _Net(f"{item}#out", "fluid", [(me, 1)], [], flow=d_ext, exit_group=1),
                    ]
                    continue
                # Producer capacity vs downstream installed capacity decides priority vs 50/50 split
                prod_owners = {p[0] for _, p in outs}
                total_cap = sum(self.owner[i].capacity for i in prod_owners)
                max_int_cap = sum(r * (self.owner[p[0]].capacity / max(1e-9, self.owner[p[0]].rate)) for r, p in ins)
                use_priority = (total_cap >= d_ext * 1.02 + max_int_cap) or (total_cap / 2.0 < d_int * 0.99 and d_int >= d_ext)
                belts_in = max(1, math.ceil(total_rate / (capacity * LANE_SAFE) - 0.005))
                belts_int = max(1, math.ceil(d_int / capacity - 0.005))
                belts_ext = max(1, math.ceil(d_ext / capacity - 0.005))
                if belts_in == 1 and belts_int == 1 and belts_ext == 1:
                    me = self._add(item, output_splitter(item, self.cfg.belt_tier, priority_internal=use_priority), total_rate)
                    nets += [
                        _Net(f"{item}#in", "item", [p for _, p in outs], [(me, 0)], flow=total_rate),
                        _Net(f"{item}#use", "item", [(me, 0)], [p for _, p in ins], flow=d_int),
                        _Net(f"{item}#out", "item", [(me, 1)], [], flow=d_ext, exit_group=1),
                    ]
                else:
                    # Multi-belt split via mixer
                    brought = [([p], []) for _, p in outs]
                    taken = _share_out([], ins, belts_int, max(capacity, max(r for r, _ in ins)))
                    taken = [t for t in taken if t[1]]
                    me = self._add(item, mixer(item, len(brought), len(taken) + belts_ext, self.cfg.belt_tier), total_rate)
                    nets += [
                        *(_Net(f"{item}#in{k}", "item", o, [(me, k)], flow=total_rate / len(brought)) for k, (o, _) in enumerate(brought)),
                        *(_Net(f"{item}#use{k}", "item", [(me, k)], s, flow=d_int / len(taken)) for k, (_, s) in enumerate(taken)),
                        *(_Net(f"{item}#out{k}", "item", [(me, len(taken) + k)], [], flow=d_ext / belts_ext, exit_group=1) for k in range(belts_ext)),
                    ]
                continue
            if item == product and ins and outs:
                raise Unbuildable(f"{item} is both the product and an ingredient")
            rate = max(sum(r for r, _ in ins), 0.0) or sum(r for r, _ in outs)
            shared = None
            if kind == "item" and outs and rate > capacity * LANE_SAFE:
                # Machines fill the two lanes unevenly, so a nearly full belt would starve somebody
                with suppress(Unbuildable):
                    shared = _share_out(outs, ins, max(2, math.ceil(rate / capacity / LANE_SAFE - 0.02)), capacity * LANE_SAFE)
            belts = 1 if kind == "fluid" else max(1, math.ceil(rate / capacity - 0.005))
            if self.may_mix and not shared and belts > 1:
                with suppress(Unbuildable):
                    shared = _share_out(outs, ins, belts, capacity)
                if shared is None or (not outs and len(shared) > belts + 1):
                    nets += self._mixed(item, outs, ins, rate, capacity)
                    continue
            if not shared and item in thick and rate > capacity * LANE_SAFE:
                nets += self._from_both_sides(item, outs, ins, thick[item] / stack_made(self.cfg))
                continue
            shared = shared or _share_out(outs, ins, belts, capacity)
            belts = len(shared)
            eg = 1 if (multi and item in products and not ins) else 0
            for b, (o, s) in enumerate(shared):
                nets.append(_Net(f"{item}#{b}" if belts > 1 else item, kind, o, s, flow=(products[item] / belts if eg else None), exit_group=eg))
        return sorted(nets, key=lambda n: n.kind != "fluid")  # the engine tells at most 62 fluids apart

    def _add(self, item: str, p: Piece, rate: float) -> int:
        """Another piece next to the cells. Returns its number."""
        cell = CellLayout(item, 1, p, rate, {item: rate}, rate)
        turns = [p]
        for _ in range(3):
            turns.append(rotate(turns[-1]))
        self.turns[id(cell)] = turns
        self.owner.append(cell)
        self.mixers.append(cell)
        return len(self.owner) - 1

    def _from_both_sides(self, item: str, outs: list[tuple[float, tuple[int, int]]], ins: list[tuple[float, tuple[int, int]]], counted: float) -> list[_Net]:
        """One belt of stacks for all: half of the makers join it from the left and half from the right, so each half has a lane.

        `counted`: the rates here are those of a belt with one full lane; times this they are parts of a belt with two."""
        lane = BELTS[self.cfg.belt_tier].items_per_sec / 2 * LANE_FULL
        sides: list[list[tuple[float, tuple[int, int]]]] = [[], []]
        for r, p in sorted(outs, reverse=True):
            min(sides, key=lambda s: sum(x for x, _ in s)).append((r * counted, p))
        if not sides[1] or max(sum(r for r, _ in s) for s in sides) > lane:
            raise Unbuildable(f"{item} needs more than one belt, also in stacks, and cannot be dealt to several")
        me = self._add(item, joint(item, self.cfg.belt_tier), sum(r for r, _ in outs))
        return [*(_Net(f"{item}#{k}", "item", [p for _, p in s], [(me, k)]) for k, s in enumerate(sides)), _Net(f"{item}#2", "item", [(me, 0)], [p for _, p in ins])]

    def _mixed(self, item: str, outs: list[tuple[float, tuple[int, int]]], ins: list[tuple[float, tuple[int, int]]], rate: float, capacity: float) -> list[_Net]:
        """Producers and consumers on as few belts as possible, with a mixer between them."""
        full = capacity * self.full
        if not ins:
            raise Unbuildable(f"{item} leaves on more than one belt and cannot be dealt to several")
        # A belt that joins another one from the side fills one lane only, so every producer keeps its own
        brought = [([p], []) for _, p in outs] if outs else [([], [])] * math.ceil(rate / full)
        taken = _share_out([], ins, math.ceil(rate / full), max(full, max(r for r, _ in ins)))
        taken = [t for t in taken if t[1]]  # a belt without users would lead out of the factory
        # The fullest belts leave in the middle, where they can be fed from both sides
        loads = dict((p, r) for r, p in ins)
        taken.sort(key=lambda t: sum(loads[p] for p in t[1]))
        taken = taken[::2] + taken[1::2][::-1]
        me = self._add(item, mixer(item, len(brought), len(taken), self.cfg.belt_tier), rate)
        # Splitters keep the lanes apart, so a belt with one full lane would stay half empty all the way
        extra = []
        for k, (o, _) in enumerate(brought):
            if o and o[0][1] in self.owner[o[0][0]].uneven:
                b = self._add(item, balancer(item, self.cfg.belt_tier), rate / len(brought))
                extra.append(_Net(f"{item}#b{k}", "item", o, [(b, 0)]))
                brought[k] = ([(b, 0)], [])
        return [
            *extra,
            *(_Net(f"{item}#{k}", "item", o, [(me, k)]) for k, (o, _) in enumerate(brought)),
            *(_Net(f"{item}#{len(brought) + k}", "item", [(me, k)], s) for k, (_, s) in enumerate(taken)),
        ]

    def _shape(self, p: Piece) -> dict[str, Any]:
        """One turn of a piece as the solver sees it: its tiles, and what its belts and pipes forbid around it."""
        net = _Network(p.entities)
        underground = BELTS[self.cfg.belt_tier].underground_name
        closed: list[Tile] = []
        touch: set[tuple[int, int, int]] = set()
        spans: list[tuple[int, bool, int, int, int]] = []

        def tunnel(kind: int, a: Tile, b: Tile) -> None:
            horizontal = a[1] == b[1]
            lo, hi = sorted((a[0], b[0]) if horizontal else (a[1], b[1]))
            spans.append((kind, horizontal, a[1] if horizontal else a[0], lo, hi))

        # What is left over of a fluid leaves by a pipe of its own, next to the one that brings it in
        fluids = {(n.name, out): k for k, n in enumerate(self.nets) if n.kind == "fluid" for out in (True, False) if (n.sources if out else n.sinks)}
        label: dict[Tile, int] = {}
        for q, out in (*((q, False) for q in p.inputs), *((q, True) for q in p.outputs)):
            todo = [q.tile] if q.kind == "fluid" else []
            while todo:
                t = todo.pop()
                if t not in label:
                    label[t] = fluids[q.item, out]
                    todo += net.pipe_links(t)
        for t, e in net.at.items():
            if is_belt(e) and not net.next[t]:
                closed.append(step(t, e.direction.value))  # a belt that ends in the open would spill onto anything here
            if e.name in UNDERGROUND_SPAN and e.io_type == "input" and e.name == underground:
                for n in net.next[t]:
                    tunnel(0, t, n)
            if is_pipe(e):
                for d in VEC if e.name == "pipe" else (e.direction.value,):
                    touch.add((*step(t, d), label.get(t, -1)))
                if e.name == "pipe-to-ground":
                    for n in net.pipe_links(t):
                        if n != step(t, e.direction.value) and t < n:
                            tunnel(1, t, n)
        for e in p.entities:
            if e.recipe:
                for kind in ("input", "output"):
                    for x, y, _ in get_fluidbox_ports(e.name, e.x, e.y, e.direction.value, kind):
                        if (x, y) not in net.at:
                            touch.add((x, y, -1))

        def port(q: Port) -> dict[str, Any]:
            return {"x": q.tile[0], "y": q.tile[1], "d": q.direction // 4, "straight": q.straight}

        # 0: may not touch another piece, 1: may touch anything, from 2 on: which tile of a beacon this is (two pieces may share one)
        kind: dict[Tile, int] = {}
        for e in p.entities:
            quiet = e.role == "pole" or (e.recipe is not None and e.name.startswith(("assembling-machine", "electric-furnace")) and not any(
                x[2] == "fluid" for x in (*get_recipe(e.recipe).ingredients, *get_recipe(e.recipe).results)
            ))
            for k, t in enumerate((x, y) for y in range(e.y, e.y2) for x in range(e.x, e.x2)):
                kind[t] = 2 + k if e.role == "beacon" else int(quiet)
        solid = sorted(kind)
        return {
            "w": p.width, "h": p.height, "solid": solid, "kind": [kind[t] for t in solid],
            "beacons": [(e.x, e.y) for e in p.entities if e.role == "beacon"], "closed": closed,
            "touch": sorted(touch), "spans": spans, "inputs": [port(q) for q in p.inputs], "outputs": [port(q) for q in p.outputs],
        }

    def solve(
        self, seconds: float, workers: int = 1, seed: int = 1, start: Factory | None = None, enough: int = 0,
        tighten: bool = False, tools: tuple[str, ...] = (), stop: Callable[[], bool] | None = None,
    ) -> list[Factory]:
        """Factories that pass the flow check, smallest first. `start` is polished further; `enough` improvements end early.

        With `tighten` the second stage runs: its tools only make `start` smaller. `tries` and `gains` say what they did.
        When `stop` says yes the solver is killed within a moment and nothing is returned.
        """
        spec = {
            **self.spec, "time_limit_ms": round(seconds * 1000), "workers": workers, "seed": seed,
            "start": start.state if start else None, "enough": enough,
            "tighten": tighten, "tools": [TOOLS.index(t) for t in tools],
        }
        if dump := os.environ.get("BP_STUDIO_DUMP_PUZZLES"):  # tasks kept for measuring the engine on the same work again
            Path(dump).mkdir(parents=True, exist_ok=True)
            (Path(dump) / f"{time.time_ns()}{'-tighten' if tighten else ''}.json").write_text(json.dumps(spec), encoding="utf-8")
        run = run_stoppable([str(RUST_BIN)], seconds + 10.0, stop, json.dumps(spec) + "\n")
        if run is None:
            self.attempts, self.tries, self.gains = 0, dict.fromkeys(TOOLS, 0), []
            return []
        if run.returncode:
            raise RuntimeError(f"The puzzle solver failed: {run.stderr[-300:]}")
        answer = json.loads(run.stdout)
        self.attempts = answer["attempts"]
        self.tries = dict(zip(TOOLS, answer["tries"]))
        self.gains = [Gain(TOOLS[g["tool"]], tuple(g["from"]), tuple(g["to"])) for g in answer["gains"]]
        found = (self._finish(w) for w in answer["found"])
        return [f for f in found if f is not None and not f.flow_problems]

    def _finish(self, wired: dict[str, Any]) -> Factory | None:
        """Real entities for a wired puzzle, or None when a panel or pole does not fit."""
        state = wired["state"]
        entities = [
            e.model_copy(update={"x": e.x + x, "y": e.y + y})
            for c, (x, y, turn) in zip(self.owner, state["pos"])
            for e in self.turns[id(c)][turn].entities
        ]
        # Two pieces may share a beacon
        shared: set[Tile] = set()
        entities = [e for e in entities if e.role != "beacon" or not ((e.x, e.y) in shared or shared.add((e.x, e.y)))]  # type: ignore[func-returns-value]
        belt = BELTS[self.cfg.belt_tier]
        for what, x, y, d, k in wired["parts"]:
            net = self.nets[k]
            turn = Direction21(d * 4)
            role = "out_belt" if net.sources else "in_belt"
            if what == 0:
                e = PlacedEntity(name=belt.belt_name, x=x, y=y, direction=turn, role=role)
            elif what in (1, 2):
                io = "input" if what == 1 else "output"
                e = PlacedEntity(name=belt.underground_name, x=x, y=y, direction=turn, io_type=io, role=role)
            elif what == 3:
                wide, high = (2, 1) if d % 2 == 0 else (1, 2)
                e = PlacedEntity(name=belt.splitter_name, x=x, y=y, width=wide, height=high, direction=turn, role="in_belt")
            elif what == 4:
                e = PlacedEntity(name="pipe", x=x, y=y, role="pipe", fluid_name=net.name)
            else:
                e = PlacedEntity(name="pipe-to-ground", x=x, y=y, direction=turn, role="pipe", fluid_name=net.name)
            entities.append(e)
        if not surface_only(entities, self.cfg):
            return None
        if not self._signposts(entities, wired, state["h"]) or not _link_poles(entities, state["w"], state["h"], tries=12 + 2 * len(self.owner), choice=self.cfg.pole_type):
            return None
        top = min(e.y for e in entities)
        height = max(e.y2 for e in entities) - top
        moved = [e.model_copy(update={"y": e.y - top}) for e in entities]
        entries: dict[str, list[Tile]] = defaultdict(list)
        for net, at in zip(self.nets, wired["entries"]):
            if at and net.kind == "item":
                entries[net.name.split("#")[0]].append((at[0], at[1] - top))
        leaves: dict[str, list[Tile]] = defaultdict(list)
        for net, at in zip(self.nets, wired["exits"]):
            if at and net.kind == "item":
                leaves[net.name.split("#")[0]].append((at[0], at[1] - top))
        share, problems = check_flow(moved, entries, allow_side_entry=True, leaves=leaves)
        problems += check_fluids(moved)
        rows: dict[str, list[int]] = defaultdict(list)
        for net, at in zip(self.nets, wired["entries"]):
            if at:
                rows[net.name.split("#")[0]].append(at[1])
        gaps = sum(b - a > 3 for ys in map(sorted, rows.values()) for a, b in zip(ys, ys[1:]))
        exit_ys = sorted(at[1] for net, at in zip(self.nets, wired["exits"]) if at and net.exit_group > 0)
        exit_gaps = sum(b - a > 2 for a, b in zip(exit_ys, exit_ys[1:]))
        return Factory(moved, state["w"], height, share, problems, state, gaps, exit_gaps)

    def _flow(self, net: _Net, entry: bool) -> float:
        if net.flow is not None:
            return net.flow
        total = 0.0
        for i, k in net.sinks if entry else net.sources:
            c = self.owner[i]
            p = self.turns[id(c)][0]
            ports = p.inputs if entry else p.outputs
            rates = c.needs if entry else {**c.extra, c.item: c.rate}
            total += rates.get(ports[k].item, 0.0) / sum(q.item == ports[k].item for q in ports)
        return total

    def _signposts(self, entities: list[PlacedEntity], wired: dict[str, Any], height: int) -> bool:
        taken = {t for e in entities for t in tiles_of(e)}
        for places, entry in ((wired["entries"], True), (wired["exits"], False)):
            for net, at in zip(self.nets, places):
                if at is None:
                    continue
                x, y = at
                spots = [(x, y - 1)] if entry else [(x, y - 1), (x, y + 1), (x - 1, y)]
                spot = next((s for s in spots if s not in taken and 0 <= s[1] < height), None)
                if spot is None:
                    return False
                taken.add(spot)
                entities.append(
                    PlacedEntity(
                        name="display-panel", x=spot[0], y=spot[1], role="signpost",
                        icon_name=net.name.split("#")[0], icon_type=net.kind,  # type: ignore[arg-type]
                        flow_per_sec=round(self._flow(net, entry), 4),
                    )
                )
        return True


def _fuel_needed(entities: list[PlacedEntity], rates: dict[str, float]) -> float:
    """Nutrients a second that the chambers of this layout burn while each recipe makes its part of `rates`. It depends on their modules and on the
    beacons that really reach them, not on the plan: a row without beacons needs more machines and burns more for the same."""
    beacons = [e for e in entities if e.role == "beacon"]
    burnt: dict[str, float] = defaultdict(float)
    made: dict[str, float] = defaultdict(float)
    for m in (e for e in entities if e.role == "primary"):
        spec = MACHINES[m.name]
        if not fuel_per_sec(m.name, spec.power_kw):
            continue
        speed, prod, power = 0.0, spec.base_productivity, 0.0
        for name, n in m.modules.items():
            s, p, c = scaled_module_effects(name, m.quality)
            speed, prod, power = speed + s * n, prod + p * n, power + c * n
        near = [b for b in beacons if reaches(b, m)]
        for b in near:
            for name, n in b.modules.items():
                s, _, c = scaled_module_effects(name, b.quality)
                speed += s * n * BEACON_EFF[b.quality] / math.sqrt(len(near))
                power += c * n * BEACON_EFF[b.quality] / math.sqrt(len(near))
        rec = get_recipe(m.recipe or "")
        burnt[rec.name] += fuel_per_sec(m.name, spec.power_kw * max(0.2, 1.0 + power))
        crafts = spec.crafting_speed * QUALITY_MULT[m.quality] * max(0.2, 1.0 + speed) / rec.energy_required
        made[rec.name] += crafts * left_per_craft(rec, rec.results[0][0], 1.0 + prod)
    return sum(b * min(1.0, rates.get(r, 0.0) / made[r]) for r, b in burnt.items() if made[r] > 0)


def factory_variant(f: Factory, cells: list[CellLayout], dags: list[DagSolution], cfg: StudioConfig, name: str) -> BlueprintVariant:
    """Describe an assembled factory like any other blueprint."""
    share = min([c.capacity / c.rate for c in cells]) * f.flow_share
    # Same item and machine in several cells is one line in the report
    plans: dict[tuple[str, str], list[tuple[float, StageReport]]] = defaultdict(list)
    for c, dag in zip(cells, dags):
        for s in dag.stages:
            report = StageReport(
                stage_index=0, item_name=s.item_name, recipe_name=s.recipe.name, machine_name=s.machine.name,
                required_per_sec=s.required_per_sec * c.copies, actual_per_sec=s.required_per_sec * c.copies * share,
                exact_machines=s.exact_machines * c.copies, machine_count=s.machine_count * c.copies, parallel_rows=1,
                utilization_pct=0.0, effective_productivity=s.effective_productivity, power_mw=0.0, beacons_avg=0.0,
                max_belt_load_pct=s.max_belt_load_pct, inserter_status=s.inserter_status, inserter_out_count=s.inserter_out_count,
                dual_lane_output=False, stage_width=f.width, stage_height=f.height,
            )
            plans[s.item_name, s.machine.name].append((s.required_per_sec, report))
    built = Counter((e.recipe, e.name) for e in f.entities if e.role == "primary")
    stages = []
    for i, group in enumerate(plans.values()):
        r = group[0][1]
        for _, other in group[1:]:
            r.required_per_sec += other.required_per_sec
            r.actual_per_sec += other.actual_per_sec
            r.exact_machines += other.exact_machines
            r.machine_count += other.machine_count
        r.stage_index = i + 1
        r.required_per_sec, r.actual_per_sec = (round(x, 2) if x >= 0.1 else _short(x) for x in (r.required_per_sec, r.actual_per_sec))
        r.machine_count = built[r.recipe_name, r.machine_name] or r.machine_count  # patterns may do with fewer than planned
        r.utilization_pct = round(min(100.0, r.exact_machines / max(1, r.machine_count) * 100.0), 1)
        stages.append(r)
    machines = [e for e in f.entities if e.role == "primary"]
    beacons = [e for e in f.entities if e.role == "beacon"]
    per_machine = _count_beacons_per_machine(machines, beacons, f.width, f.height, TileMode.NONE)
    for r in stages:
        mine = [(e, n) for e, n in zip(machines, per_machine) if e.recipe == r.recipe_name]
        r.power_mw = estimate_power_mw([e for e, _ in mine], [n for _, n in mine], cfg)
    raw: dict[str, float] = defaultdict(float)
    made = {c.item for c in cells}
    spare: dict[str, float] = defaultdict(float)
    for c in cells:
        for item, rate in c.extra.items():
            spare[item] += rate * c.copies * share
        for item, rate in c.needs.items():
            if item not in made or item == FUEL_ITEM:
                raw[item] += rate * c.copies
    left = {i: feeds for i, (_, feeds) in leftovers(cells, cfg).items()}
    used = {i for c in cells for i in c.needs}
    leaves = {i: 0.0 if i in made and i in used else r - (raw.get(i, 0.0) if left.get(i, True) and i not in (FUEL_ITEM, WASTE) else 0.0) for i, r in spare.items()}
    entities = f.entities
    rates: dict[str, float] = defaultdict(float)
    planned = 0.0  # what the plan expected the chambers to burn; the rest of the nutrients is an ingredient, as of eggs
    for c, dag in zip(cells, dags):
        for s in dag.stages:
            rates[s.recipe.name] += s.required_per_sec * c.copies * share
            planned += fuel_per_sec(s.machine.name, s.power_kw_per_machine) * s.exact_machines * c.copies
    fuel = _fuel_needed(entities, rates)
    if fuel and FUEL_ITEM in raw:
        # the panels at the entries said what the plan expected
        said = raw[FUEL_ITEM]
        fuel += max(0.0, said - planned) if said > planned * 1.001 else 0.0
        raw[FUEL_ITEM] = round(fuel, 3)
        lines = max(1, sum(bool(e.flow_per_sec and e.icon_name and LANES in e.icon_name and FUEL_ITEM in e.icon_name.split(LANES)) and e.role != "out_belt" for e in entities))
        entities = [
            e.model_copy(update={"flow_per_sec": round(e.flow_per_sec * (fuel / said if e.icon_name == FUEL_ITEM else 1.0) + ((fuel - said) / lines if LANES in e.icon_name else 0.0), 4)})
            if e.flow_per_sec and e.icon_name and FUEL_ITEM in e.icon_name.split(LANES) and e.role != "out_belt" else e
            for e in entities
        ]
    products = make_product_rates(cfg, share=min(1.0, share)) if is_multi(cfg) else []
    first_ips = products[0].planned if products else _short(cells[-1].rate * cells[-1].copies * share)
    return BlueprintVariant(
        variant_id=name, path_name=name, path_tagline=f"{sum(c.copies for c in cells)} cells, inputs on the left wall",
        strategy_tag="auto|cells|med|s4", entities=entities, tile_width=f.width, tile_height=f.height,
        occupied_tiles=sum(e.width * e.height for e in f.entities), items_per_sec=first_ips, products=products,
        power_mw=estimate_power_mw(f.entities, per_machine, cfg), beacons_avg=round(sum(per_machine) / max(1, len(per_machine)), 2),
        max_belt_load_pct=max((s.max_belt_load_pct for s in stages), default=0.0), stages=stages,
        raw_inputs_per_sec={i: r for i, r in raw.items() if i not in spare or i in (FUEL_ITEM, WASTE) or not left.get(i, True)},
        stacks=stacks_in(cfg, raw),
        byproducts_per_sec={i: round(r, 3) for i, r in leaves.items() if r > 0}, flow_problems=f.flow_problems,
    )


def _same_ports(base: Piece, other: Piece) -> Piece | None:
    """`other` with its ports in the order of `base`, or None when it has different ones."""

    def ordered(want: list[Port], have: list[Port]) -> list[Port] | None:
        left = list(have)
        found = []
        for w in want:
            q = next((q for q in left if (q.item, q.kind) == (w.item, w.kind)), None)
            if q is None:
                return None
            left.remove(q)
            found.append(q)
        return None if left else found

    inputs, outputs = ordered(base.inputs, other.inputs), ordered(base.outputs, other.outputs)
    return None if inputs is None or outputs is None else replace(other, inputs=inputs, outputs=outputs)


def _share_out(
    outs: list[tuple[float, tuple[int, int]]], ins: list[tuple[float, tuple[int, int]]], belts: int, capacity: float
) -> list[tuple[list[tuple[int, int]], list[tuple[int, int]]]]:
    """Deal producers and consumers to separate belts so that none is overloaded and every belt is fed enough."""
    if belts == 1:
        return [([p for _, p in outs], [p for _, p in ins])]
    for count in range(belts, max(belts, len(ins) or len(outs)) + 1):
        groups: list[tuple[list[tuple[int, int]], list[tuple[int, int]]]] = [([], []) for _ in range(count)]
        need, have = [0.0] * count, [0.0] * count
        for r, p in sorted(ins, reverse=True):
            g = min(range(count), key=lambda g: need[g])
            need[g] += r
            groups[g][1].append(p)
        for r, p in sorted(outs, reverse=True):
            g = max(range(count), key=lambda g: need[g] - have[g])
            have[g] += r
            groups[g][0].append(p)
        fed = not outs or all(h >= n * 0.98 and o for h, n, (o, _) in zip(have, need, groups))
        if fed and max(need if ins else have) <= capacity * 1.005:
            return groups
    raise Unbuildable("an item needs more than one belt and cannot be dealt to several")


def link_pole(entities: list[PlacedEntity], choice: str | None) -> PoleSpec:
    """The pole that joins power grids: the player's pick. Without it, small poles stay with small ones."""
    if choice is None:
        choice = "small-electric-pole" if any(e.name == "small-electric-pole" for e in entities) else "medium-electric-pole"
    return POLES["medium-electric-pole" if choice == "auto_substation" else choice]


def wrong_pole(entities: list[PlacedEntity], choice: str) -> bool:
    return any(e.name in POLES and e.name not in poles_for(choice) for e in entities)


def _link_poles(entities: list[PlacedEntity], width: int, height: int, tries: int = 12, choice: str | None = None) -> bool:
    """Join separate power grids with extra poles."""
    taken = {t for e in entities for t in tiles_of(e)}
    link = link_pole(entities, choice)
    poles = [(e.x + e.width / 2, e.y + e.height / 2, POLES[e.name].wire_reach) for e in entities if e.role == "pole"]

    def near(a: tuple[float, float, float], b: tuple[float, float, float]) -> bool:
        return math.hypot(a[0] - b[0], a[1] - b[1]) <= min(a[2], b[2])

    for _ in range(tries):
        group = list(range(len(poles)))
        for i in range(len(poles)):
            for j in range(i):
                if near(poles[i], poles[j]) and group[i] != group[j]:
                    a, b = group[i], group[j]
                    group = [b if g == a else g for g in group]
        if len(set(group)) <= 1:
            return True
        best: tuple[float, Tile] | None = None
        for x in range(1, width - link.width):
            for y in range(height - link.height + 1):
                if any((x + i, y + j) in taken for i in range(link.width) for j in range(link.height)):
                    continue
                p = (x + link.width / 2, y + link.height / 2, link.wire_reach)
                reached = {g for g, q in zip(group, poles) if near(p, q)}
                if not reached:
                    continue
                gap = min((math.hypot(p[0] - q[0], p[1] - q[1]) for g, q in zip(group, poles) if g not in reached), default=0.0)
                key = -100.0 * len(reached) + gap
                if best is None or key < best[0]:
                    best = (key, (x, y))
        if best is None:
            return False
        x, y = best[1]
        taken.update((x + i, y + j) for i in range(link.width) for j in range(link.height))
        poles.append((x + link.width / 2, y + link.height / 2, link.wire_reach))
        entities.append(PlacedEntity(name=link.name, x=x, y=y, width=link.width, height=link.height, role="pole"))
    return False


BARE = "bare"  # `strategy_tag` part of a factory that is one cell with its belts starting right at its edge


def _behind(q: Port, piece: Piece, out: bool) -> Tile | None:
    """The tile outside the piece where the belt or pipe of this port has to come from (or go to); None if it is inside."""
    x, y = q.tile
    d = q.direction
    if q.kind == "fluid" and not out and any(e.name == "pipe-to-ground" and (e.x, e.y) == q.tile for e in piece.entities):
        d = (d + 8) % 16  # the open side of a pipe-to-ground looks out, the fluid moves in
    t = step((x, y), d) if out else step((x, y), (d + 8) % 16)
    if q.kind == "fluid" and not any(e.name == "pipe-to-ground" and (e.x, e.y) == q.tile for e in piece.entities):
        # A plain pipe takes from any side
        t = next((s for s in (step((x, y), k) for k in (12, 0, 8, 4)) if not (0 <= s[0] < piece.width and 0 <= s[1] < piece.height)), t)
    return None if 0 <= t[0] < piece.width and 0 <= t[1] < piece.height else t


def _lead(q: Port, piece: Piece, taken: set[Tile], out: bool, belt: str) -> tuple[list[PlacedEntity], Tile] | None:
    """A straight belt over free tiles from this port to the edge of the piece: the shortest one, or None.

    An entry belt may be fed from behind or turn in from either side; an exit belt goes on straight.
    """
    sides = [q.direction] if out else [(q.direction + 8) % 16, (q.direction + 4) % 16, (q.direction + 12) % 16]
    best: tuple[list[PlacedEntity], Tile] | None = None
    for s in sides:
        t, path = step(q.tile, s), []
        while 0 <= t[0] < piece.width and 0 <= t[1] < piece.height and t not in taken:
            path.append(t)
            t = step(t, s)
        if 0 <= t[0] < piece.width and 0 <= t[1] < piece.height:
            continue  # something is in the way
        way = s if out else (s + 8) % 16
        made = [PlacedEntity(name=belt, x=x, y=y, direction=Direction21(way), role="out_belt" if out else "in_belt") for x, y in path]
        if best is None or len(made) < len(best[0]):
            best = (made, path[-1] if path else q.tile)
    return best


def surface_only(entities: list[PlacedEntity], cfg: StudioConfig) -> bool:
    """Whether a layout keeps to plain belts where undergrounds and splitters are not researched yet."""
    return cfg.allow_logistics or not any(e.name in (b.underground_name, b.splitter_name) for e in entities for b in BELTS.values())


def bare_factory(cell: CellLayout, piece: Piece, belt: str) -> Factory | None:
    """One cell as the whole factory, as people build small ones: every belt and pipe starts and ends right at its edge.

    The assembled factory has lanes along its walls for entries and exits; a single cell with its ports on the outside
    does not need them. The ports get the item written on them, so the game test feeds them from outside.
    """
    if cell.copies != 1:
        return None
    entities = [e.model_copy() for e in piece.entities if e.role != "signpost"]
    taken = {t for e in entities for t in tiles_of(e)}
    ends: list[tuple[bool, Port, Tile]] = []
    for out, ports in ((False, piece.inputs), (True, piece.outputs)):
        for q in ports:
            if q.tile not in taken:
                return None
            if _behind(q, piece, out) is not None:
                ends.append((out, q, q.tile))
                continue
            lead = None if q.kind == "fluid" or q.straight else _lead(q, piece, taken, out, belt)
            if lead is None:
                return None
            entities += lead[0]
            taken |= {(e.x, e.y) for e in lead[0]}
            ends.append((out, q, lead[1]))
    at = {t: k for k, e in enumerate(entities) for t in tiles_of(e) if is_belt(e) or is_pipe(e)}
    entries: dict[str, list[Tile]] = defaultdict(list)
    for out, q, tile in ends:
        ports = piece.outputs if out else piece.inputs
        if True:
            e = entities[at[tile]]
            rates = {cell.item: cell.rate, **cell.extra} if out else cell.needs
            flow = round(rates.get(q.item, 0.0) / sum(p.item == q.item for p in ports), 4)
            if not out and q.kind == "item" and (q.lane or e.icon_name):
                # An entry kept to one lane, or two things on one entry belt, one on each lane: "left|right"
                if e.icon_name and e.icon_type != "item":
                    return None
                slots = e.icon_name.split(LANES) if e.icon_name and LANES in e.icon_name else [e.icon_name or "", ""]
                k = q.lane - 1 if q.lane else (slots.index("") if "" in slots else -1)
                if k < 0 or slots[k]:
                    return None
                slots[k] = q.item
                e.icon_name, e.icon_type, e.flow_per_sec = LANES.join(slots), "item", round((e.flow_per_sec or 0.0) + flow, 4)
            elif e.icon_name:
                return None  # anything else on one tile is a mistake
            else:
                e.icon_name, e.icon_type, e.flow_per_sec = q.item, q.kind, flow
            if not out and q.kind == "item":
                entries[q.item].append(tile)
    if not _link_poles(entities, piece.width, piece.height):
        return None
    share, problems = check_flow(entities, entries, allow_side_entry=True)
    problems += check_fluids(entities)
    if problems:
        return None
    return Factory(entities, piece.width, piece.height, share, problems)
