"""Scrap recycling on Fulgora: scrap comes in, the chosen things leave on belts of their own, all the rest is destroyed.

    top      scrap > > > >                     holmium ^        ^ a wanted thing
             arms   v v v                              |        |  < < (what finds its belt full goes back)
             recyclers (4 long)                        |       [ ]  |
    main           > > > > > > > > > > > > > > > > > [filter] [filter] > > [filter] > > [filter] > >
             recyclers (4 long)                                            |              |
             arms   ^ ^ ^                                                  > > branch     > > branch
    bottom   scrap > > > >                                                 v v v          v
                                                                          recyclers      pair of recyclers
                                                                          > > back to the main belt

A splitter takes one kind off the main belt, so every branch carries one kind only. Three things were measured in the game
and decide the rest:

- Two recyclers facing each other destroy a thing that comes back as itself (or as one other kind). A thing that falls
  apart into several kinds (circuits, batteries, concrete, structures) jams such a pair within a minute. So those are
  recycled by single recyclers, whose products go back to the main belt, always further along than they left it.
  Nothing ever goes backwards there, so it cannot deadlock.
- Arms that carry stacks wait for a full hand of one kind, so only bulk inserters are used.
- A recycler lays its products on the near lane: the two rows of scrap recyclers fill both lanes.

Holmium ore is never destroyed: when its belt stops, the block stops. Every other wanted thing goes back to be destroyed
when its belt is full. No circuits, no quality modules.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import math
from typing import Any, Literal

from bp_studio.catalog import BELTS, INSERTERS
from bp_studio.models import BlueprintVariant, Direction21, PlacedEntity

NORTH, EAST, SOUTH, WEST = (Direction21(d) for d in (0, 4, 8, 12))

SCRAP, HOLMIUM, STEEL = "scrap", "holmium-ore", "steel-plate"
# What one scrap gives, at most one thing of these (game data 2.1, recipe "scrap-recycling")
ODDS = {
    "iron-gear-wheel": 0.20, "solid-fuel": 0.07, "concrete": 0.06, "ice": 0.05, "steel-plate": 0.04, "battery": 0.04, "stone": 0.04,
    "advanced-circuit": 0.03, "copper-cable": 0.03, "processing-unit": 0.02, "low-density-structure": 0.01, "holmium-ore": 0.01,
}
# Things that fall apart into several kinds, in the order they are destroyed: each only gives kinds that come later.
# Seconds of one craft in a recycler, and what comes out of it on average. Not from draftsman: it has the red circuit wrong
APART: dict[str, tuple[float, dict[str, float]]] = {
    "processing-unit": (1.25, {"electronic-circuit": 5.0, "advanced-circuit": 0.5}),
    "low-density-structure": (1.875, {"steel-plate": 0.5, "copper-plate": 5.0, "plastic-bar": 1.25}),
    "advanced-circuit": (0.75, {"electronic-circuit": 0.5, "plastic-bar": 0.5, "copper-cable": 1.0}),
    "electronic-circuit": (0.0625, {"iron-plate": 0.25, "copper-cable": 0.75}),
    "battery": (0.5, {"iron-plate": 0.25, "copper-plate": 0.25}),
    "concrete": (0.125, {"stone-brick": 0.125, "iron-ore": 0.025}),
}
# Things a pair of recyclers destroys, and how many of them one pair takes a second (measured; the arm may give less)
PAIRS = {
    "iron-gear-wheel": 5.0, "copper-cable": 9.0, "steel-plate": 0.42, "iron-plate": 2.25, "copper-plate": 2.25, "stone-brick": 2.25,
    "iron-ore": 10.0, "plastic-bar": 10.0, "solid-fuel": 10.0, "ice": 10.0, "stone": 10.0,
}
RECYCLER, ARM, POLE, ROD, CHEST_MAKER = "recycler", "bulk-inserter", "medium-electric-pole", "lightning-rod", "assembling-machine-2"
SCRAP_EACH = 2.5  # scrap a second in one recycler
ARM_RATE = 6.4  # a bulk inserter with the research of red and green science, the least this block is planned for
RESEARCH = "green"
# So much more than the average can be destroyed: things come in bunches, and after a full holmium belt a crowd of them waits.
# At 60 a second the block is back at its rate after 6 minutes with 1.3, after 4 with 1.6 or 2 (measured)
MARGIN = 1.6
ROD_REACH = 15
WIRE = 9.0  # of a medium pole
PAIRS_TOGETHER = 4  # then a free column: a pole beside more of them does not reach the middle
RECYCLER_KW = 180.0
LIMITS = (5.0, 60.0)  # scrap a second
OUTPUTS = tuple(ODDS)

M = 6  # the row of the main belt


class ScrapError(ValueError):
    """The wanted block cannot be built; the text is for the user."""


def flows(scrap: float) -> dict[str, float]:
    """Things a second that have to be destroyed at most: everything but holmium, as when nothing is taken away."""
    out = {name: scrap * p for name, p in ODDS.items() if name != HOLMIUM}
    for name, (_, gives) in APART.items():
        for result, amount in gives.items():
            out[result] = out.get(result, 0.0) + out.get(name, 0.0) * amount
    return out


def wanted(outputs: list[str]) -> list[str]:
    """The belts that leave, holmium first: it always does."""
    unknown = sorted(set(outputs) - set(OUTPUTS))
    if unknown:
        raise ScrapError(f"Scrap does not give {', '.join(unknown)}. It gives: {', '.join(OUTPUTS)}.")
    return [HOLMIUM] + [n for n in OUTPUTS if n in outputs and n != HOLMIUM]


@dataclass
class Plan:
    """How many of everything, before anything is placed."""

    scrap: float
    outputs: list[str]
    belt: str
    scrap_recyclers: int
    singles: dict[str, int]  # recyclers of a thing that falls apart
    pairs: dict[str, int]
    chests: bool  # steel becomes chests first: a chest is recycled 40 times as fast as its eight plates


def plan(scrap: float, outputs: list[str]) -> Plan:
    low, high = LIMITS
    if not (math.isfinite(scrap) and low <= scrap <= high):
        raise ScrapError(f"Scrap: from {low:g} to {high:g} per second, not {scrap:g}")
    out = wanted(outputs)
    belt = next(name for name, b in BELTS.items() if b.items_per_sec >= scrap - 1e-9)
    f = flows(scrap)
    count = lambda flow, rate: max(1, math.ceil(flow * MARGIN / rate - 1e-9))  # noqa: E731
    singles = {name: count(f[name], min(ARM_RATE, 1.0 / seconds)) for name, (seconds, _) in APART.items()}
    pairs = {name: count(f[name], min(ARM_RATE, rate)) for name, rate in PAIRS.items()}
    chests = pairs[STEEL] > 2
    if chests:  # a quarter of the steel comes back from the chests, and that goes to pairs
        pairs[STEEL] = count(f[STEEL] / 4, PAIRS[STEEL])
    return Plan(scrap, out, belt, max(2, math.ceil(scrap * 1.05 / SCRAP_EACH - 1e-9)), singles, pairs, chests)


class _Site:
    def __init__(self, belt: str) -> None:
        self.belt = BELTS[belt]
        self.at: dict[tuple[int, int], PlacedEntity] = {}
        self.things: list[PlacedEntity] = []
        self.ports: list[dict[str, Any]] = []

    def put(self, name: str, x: int, y: int, way: Direction21 = NORTH, role: str = "primary", width: int = 1, height: int = 1, **more: Any) -> PlacedEntity:
        e = PlacedEntity(name=name, x=x, y=y, width=width, height=height, direction=way, role=role, **more)
        for tile in ((i, j) for i in range(x, x + width) for j in range(y, y + height)):
            if tile in self.at:
                raise AssertionError(f"{name} at {tile} stands on {self.at[tile].name}")
            self.at[tile] = e
        self.things.append(e)
        return e

    def lay(self, x: int, y: int, way: Direction21 = EAST, to: tuple[int, int] | None = None) -> None:
        """Belt from (x, y) to `to`, both with it, all facing `way`."""
        x1, y1 = to or (x, y)
        for i in range(min(x, x1), max(x, x1) + 1):
            for j in range(min(y, y1), max(y, y1) + 1):
                self.put(self.belt.belt_name, i, j, way, "in_belt")

    def split(self, x: int, y: int, way: Direction21, **setting: str) -> None:
        wide = way in (NORTH, SOUTH)
        self.put(self.belt.splitter_name, x, y, way, "in_belt", 2 if wide else 1, 1 if wide else 2, splitter=setting or None)

    def recycler(self, x: int, y: int, way: Direction21) -> None:
        self.put(RECYCLER, x, y, way, "primary", 2, 4)

    def arm(self, x: int, y: int, takes_from: Direction21) -> None:
        self.put(ARM, x, y, takes_from, "inserter")

    def sign(self, x: int, y: int, item: str, per_sec: float) -> None:
        self.put("display-panel", x, y, role="signpost", icon_name=item, flow_per_sec=round(per_sec, 4))

    def port(self, way: str, item: str, x: int, y: int, out: Direction21, per_sec: float) -> None:
        dx, dy = {NORTH: (0, -1), WEST: (-1, 0)}[out]
        self.ports.append({"way": way, "name": item, "kind": "item", "x": x, "y": y, "dx": dx, "dy": dy, "per_sec": round(per_sec, 4)})


def _scrap_rows(s: _Site, p: Plan) -> int:
    """The belt that brings scrap, its two rows of recyclers, and the column where they end."""
    top = math.ceil(p.scrap_recyclers / 2)
    s.lay(-1, 0)
    s.split(0, 0, EAST)
    s.sign(-1, 1, SCRAP, p.scrap)
    s.port("in", SCRAP, -1, 0, WEST, p.scrap)
    s.lay(1, 0, to=(2 * top, 0))
    s.lay(1, 1, SOUTH, to=(1, 11))
    s.lay(1, 12, to=(2 * (p.scrap_recyclers - top), 12))
    for k in range(p.scrap_recyclers):
        upper, x = k < top, 2 + 2 * (k if k < top else k - top)
        s.arm(x, 1 if upper else 11, NORTH if upper else SOUTH)
        s.recycler(x, 2 if upper else 7, SOUTH if upper else NORTH)
    return 2 + 2 * top


def _wanted_belt(s: _Site, x: int, item: str, per_sec: float) -> int:
    """Takes `item` off the main belt and lets it leave at the top. Returns the next free column."""
    s.split(x, M - 1, EAST, output_priority="left", filter=item)
    s.sign(x, 0, item, per_sec)
    s.port("out", item, x + 1, 0, NORTH, per_sec)
    if item == HOLMIUM:  # no way back: it waits, and the block with it
        s.lay(x + 1, 0, NORTH, to=(x + 1, M - 1))
        return x + 2
    s.lay(x + 1, M - 2, NORTH, to=(x + 1, M - 1))
    s.split(x + 1, M - 3, NORTH, output_priority="left")  # to the player first
    s.lay(x + 1, 0, NORTH, to=(x + 1, M - 4))
    s.lay(x + 2, M - 4, EAST)  # what finds that belt full goes back, behind the splitter that took it
    s.lay(x + 3, M - 4, SOUTH, to=(x + 3, M - 1))
    return x + 4


def _branch(s: _Site, x: int, item: str, length: int) -> None:
    """One kind only, off the main belt and down, then east for `length` tiles from column x + 1."""
    s.split(x, M, EAST, output_priority="right", filter=item)
    s.lay(x + 1, M + 1, SOUTH, to=(x + 1, M + 2))
    s.lay(x + 1, M + 3, to=(x + length, M + 3))


def _apart(s: _Site, x: int, item: str, count: int) -> int:
    _branch(s, x, item, 2 * count)
    for k in range(count):
        s.arm(x + 1 + 2 * k, M + 4, NORTH)
        s.recycler(x + 1 + 2 * k, M + 5, SOUTH)
    back = x + 2 * count + 2  # a free column: the branch ends blind, or what no arm took would ride back to the main belt
    s.lay(x + 1, M + 9, to=(back - 1, M + 9))
    s.lay(back, M + 1, NORTH, to=(back, M + 9))
    return back + 1


def _pairs(s: _Site, x: int, item: str, count: int) -> int:
    at = [x + 1 + 2 * k + k // PAIRS_TOGETHER for k in range(count)]
    _branch(s, x, item, at[-1] - x)
    for i in at:
        s.arm(i, M + 4, NORTH)
        s.recycler(i, M + 5, SOUTH)
        s.recycler(i, M + 9, NORTH)
    return at[-1] + 2


def _chest_maker(s: _Site, x: int) -> int:
    """Steel plates into steel chests, chests into the recycler, a quarter of the plates back to the main belt."""
    _branch(s, x, STEEL, 2)
    s.arm(x + 2, M + 4, NORTH)
    s.put(CHEST_MAKER, x + 1, M + 5, role="primary", width=3, height=3, recipe="steel-chest")
    s.arm(x + 4, M + 6, WEST)
    s.recycler(x + 5, M + 5, SOUTH)
    s.lay(x + 5, M + 9, to=(x + 6, M + 9))
    s.lay(x + 7, M + 1, NORTH, to=(x + 7, M + 9))
    return x + 8


def _pole_way(free: list[tuple[int, int]], poles: list[tuple[int, int]], good: Callable[[tuple[int, int]], bool]) -> list[tuple[int, int]]:
    """The fewest poles, each in reach of the one before, from those that stand to a tile that is `good`."""
    came: dict[tuple[int, int], tuple[int, int] | None] = dict.fromkeys(poles)
    left, row = set(free), list(poles)
    while row:
        following = []
        for t in row:
            for n in sorted(n for n in left if math.dist(t, n) <= WIRE):
                came[n] = t
                left.discard(n)
                following.append(n)
        for n in following:
            if good(n):
                way, at = [], n
                while at is not None and at not in poles:
                    way.append(at)
                    at = came[at]
                return way[::-1]
        row = following
    raise AssertionError("no place for poles")


def _power(s: _Site) -> None:
    """Poles in the free tiles: the fewest greedy ones that feed every machine and arm, then joined."""
    users = [e for e in s.things if e.name in (RECYCLER, ARM, CHEST_MAKER)]
    x0, x1 = min(e.x for e in s.things), max(e.x2 for e in s.things)
    y0, y1 = min(e.y for e in s.things), max(e.y2 for e in s.things)
    free = [(x, y) for x in range(x0, x1) for y in range(y0, y1) if (x, y) not in s.at]
    feeds = {t: {i for i, e in enumerate(users) if e.x - 4 < t[0] < e.x2 + 3 and e.y - 4 < t[1] < e.y2 + 3} for t in free}
    left, poles = set(range(len(users))), []
    while left:
        near = [t for t in free if any(math.dist(t, q) <= WIRE for q in poles)] if poles else free
        best = max(near, key=lambda t: len(feeds[t] & left), default=None)
        way = [best] if best and feeds[best] & left else _pole_way(free, poles, lambda t: bool(feeds[t] & left))
        for t in way:
            poles.append(t)
            left -= feeds[t]
            free.remove(t)
    for x, y in poles:
        s.put(POLE, x, y, role="pole")


def _lightning_rods(s: _Site) -> None:
    """Rods in free tiles until everything that stands is within the reach of one."""
    todo = list(s.things)
    x0, x1 = min(e.x for e in todo), max(e.x2 for e in todo)
    y0, y1 = min(e.y for e in todo), max(e.y2 for e in todo)
    free = [(x, y) for x in range(x0, x1) for y in range(y0, y1) if (x, y) not in s.at]

    def covers(t: tuple[int, int], e: PlacedEntity) -> bool:  # its farthest corner, from the middle of the rod
        return math.hypot(max(abs(e.x - t[0] - 0.5), abs(e.x2 - t[0] - 0.5)), max(abs(e.y - t[1] - 0.5), abs(e.y2 - t[1] - 0.5))) <= ROD_REACH

    guards = {t: {i for i, e in enumerate(todo) if abs(e.x - t[0]) <= ROD_REACH and covers(t, e)} for t in free}
    left = set(range(len(todo)))
    while left:
        best = max(guards, key=lambda t: len(guards[t] & left))
        if not guards[best] & left:
            raise AssertionError("no place for lightning rods")
        s.put(ROD, best[0], best[1], role="pole")
        left -= guards.pop(best)


def build(scrap: float, outputs: list[str]) -> tuple[Plan, BlueprintVariant, list[dict[str, Any]]]:
    """The plan, the block and its ends (`ports`)."""
    p = plan(scrap, outputs)
    s = _Site(p.belt)
    x = start = _scrap_rows(s, p)
    taken = []
    for item in p.outputs:
        taken.append(x)
        x = _wanted_belt(s, x, item, p.scrap * ODDS[item])
    stations = []
    # First what nothing else gives: over half of the things. What comes back lies on one lane, which has room only then
    given = {result for _, gives in APART.values() for result in gives}
    early, late = [n for n in p.pairs if n not in given], [n for n in p.pairs if n in given]
    for item in early:
        stations.append(x)
        x = _pairs(s, x, item, p.pairs[item])
    for item, count in p.singles.items():  # in this order: each gives only what comes later
        stations.append(x)
        x = _apart(s, x, item, count)
    if p.chests:
        stations.append(x)
        x = _chest_maker(s, x)
    for item in late:
        stations.append(x)
        x = _pairs(s, x, item, p.pairs[item])
    # The main belt, between the splitters that stand on it; it ends at the last of them, with nothing left to carry
    splitters = set(taken) | set(stations)
    for i in range(2, max(splitters)):
        if i not in splitters:
            s.lay(i, M)
    assert start == min(splitters)
    _power(s)
    _lightning_rods(s)
    return p, _variant(s, p), [{**q, "x": q["x"] + 1} for q in s.ports]


def _variant(s: _Site, p: Plan) -> BlueprintVariant:
    things = [e.model_copy(update={"x": e.x + 1}) for e in s.things]  # the belt that brings scrap starts at -1
    kw = sum(RECYCLER_KW if e.name == RECYCLER else INSERTERS[ARM].power_kw if e.name == ARM else 0.0 for e in things)
    out = sum(p.scrap * ODDS[n] for n in p.outputs)
    return BlueprintVariant(
        variant_id="base-scrap", path_name="scrap", path_tagline="", strategy_tag="scrap|recycling|none", entities=things,
        tile_width=max(e.x2 for e in things), tile_height=max(e.y2 for e in things), occupied_tiles=len(s.at), items_per_sec=round(out, 4),
        power_mw=round(kw / 1000, 3), beacons_avg=0.0, max_belt_load_pct=round(100 * p.scrap / BELTS[p.belt].items_per_sec, 1),
        raw_inputs_per_sec={SCRAP: p.scrap}, planet="fulgora",
    )


Output = Literal["iron-gear-wheel", "solid-fuel", "concrete", "ice", "steel-plate", "battery", "stone", "advanced-circuit",
                 "copper-cable", "processing-unit", "low-density-structure", "holmium-ore"]
