"""Whole power plants for a wanted power: steam, solar, nuclear and fusion.

Everything is placed by rule, not searched for: the numbers of the game leave one good answer for each kind.
Every plant is one electric network, and all that has to be joined from outside is listed in `PowerPlant.ports`.

steam     Blocks of two rows of boilers around one fuel belt, two steam engines behind every boiler. Burner inserters feed
          the boilers, so the plant also starts when the whole factory is dark. Small poles: buildable from the first hour.
solar     Tiles of 18 x 18 around a substation: 25 panels and 21 accumulators (or 24 and 20 with a roboport), edge to edge.
nuclear   Reactors in two rows (each touches all the neighbours it can), fuel in and spent cells out on two belts per row.
          Heat pipes go out like the teeth of a comb with heat exchangers on both sides; turbines stand behind them.
fusion    Up to 2 x 2 reactors, generators in a zigzag column behind every reactor (plasma goes only from a machine
          straight into the back of the next one), cryogenic plants that cool the fluoroketone, one closed circuit.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
import math
from typing import Any, Literal, get_args

from pydantic import BaseModel

from bp_studio.catalog import BELTS, pole_reach
from bp_studio.models import BlueprintVariant, Direction21, PlacedEntity, StudioConfig

PowerKind = Literal["steam", "solar", "nuclear", "fusion"]
KINDS: tuple[PowerKind, ...] = get_args(PowerKind)
Fuel = Literal["coal", "solid-fuel"]

N, E, S, W = Direction21.NORTH, Direction21.EAST, Direction21.SOUTH, Direction21.WEST
STEP = {N: (0, -1), E: (1, 0), S: (0, 1), W: (-1, 0)}
SIZE = {  # facing north: width, height
    "boiler": (3, 2), "steam-engine": (3, 5), "solar-panel": (3, 3), "accumulator": (2, 2), "substation": (2, 2),
    "nuclear-reactor": (5, 5), "heat-exchanger": (3, 2), "steam-turbine": (3, 5),
    "fusion-reactor": (6, 6), "fusion-generator": (3, 5), "cryogenic-plant": (5, 5), "roboport": (4, 4),
}

ENGINE_MW = 0.9
BOILER_MW = 1.8
BOILER_WATER = 6.0  # per second
FUEL_MJ = {"coal": 4.0, "solid-fuel": 12.0}
PANEL_MW = 0.042  # average over a day on Nauvis
ACCUMULATOR_MW = 0.05  # steady power one accumulator carries through the night
REACTOR_MW = 40.0
EXCHANGER_MW = 10.0
EXCHANGER_WATER = 10.31
TURBINE_MW = 5.82
FISSION_CELL_MJ = 8000.0
FUSION_BASE_MW = 100.0
FUSION_GEN_MW = 50.0
FUSION_OWN_MW = 10.0  # what a running reactor takes from the network
FUSION_CELL_MJ = 40_000.0
CRYO_MW = 1.5
COOLED_PER_SEC = 4.0  # one cryogenic plant without modules

LIMITS: dict[str, tuple[float, float]] = {"steam": (1.0, 500.0), "solar": (1.0, 150.0), "nuclear": (10.0, 5000.0), "fusion": (25.0, 5000.0)}
DEFAULT_MW = {"steam": 40.0, "solar": 10.0, "nuclear": 480.0, "fusion": 1000.0}
COLUMNS = 16  # boilers side by side in one block; one yellow belt of coal feeds two rows of them
REACTOR_COLUMNS = 4  # longer rows would need heat pipes too long to carry the heat


class PlantRequest(BaseModel):
    """What the page and the assistants ask for."""

    kind: PowerKind = "steam"
    mw: float = 40.0
    fuel: Fuel = "coal"
    roboports: bool = False

    def build(self) -> PowerPlant:
        return build_plant(self.kind, self.mw, self.fuel, self.roboports)


class PlantError(ValueError):
    """The wanted plant cannot be built; the text is for the user."""


@dataclass
class PowerPlant:
    kind: PowerKind
    wanted_mw: float
    planned_mw: float  # what leaves the plant for the factory, its own use already taken off
    variant: BlueprintVariant
    counts: dict[str, int]
    ports: list[dict[str, Any]]  # way ("in"/"out"), name, kind, x, y of the end tile, dx, dy outwards, per_sec
    first_start: dict[str, float] = field(default_factory=dict)  # what has to be there once, before it runs by itself
    copies: int = 1

    @property
    def config(self) -> StudioConfig:
        return StudioConfig(target_recipe=MAIN[self.kind], target_items_per_sec=1.0)

    def summary(self) -> dict[str, Any]:
        v = self.variant
        return {"kind": self.kind, "wanted_mw": self.wanted_mw, "planned_mw": self.planned_mw, "width": v.tile_width, "height": v.tile_height,
                "counts": self.counts, "ports": self.ports, "first_start": self.first_start, "copies": self.copies}

    def supplies(self) -> dict[str, float]:
        out: dict[str, float] = {}
        for p in self.ports:
            if p["way"] == "in" and p["per_sec"]:
                out[p["name"]] = round(out.get(p["name"], 0.0) + p["per_sec"], 4)
        return out


MAIN = {"steam": "steam-engine", "solar": "solar-panel", "nuclear": "nuclear-reactor", "fusion": "fusion-reactor"}


class _Ground:
    """Things on tiles. Two things on one tile are a mistake in this file and stop at once."""

    def __init__(self) -> None:
        self.at: dict[tuple[int, int], PlacedEntity] = {}
        self.things: list[PlacedEntity] = []
        self.ports: list[dict[str, Any]] = []

    def put(self, name: str, x: int, y: int, way: Direction21 = N, role: str = "primary", **more: Any) -> PlacedEntity:
        w, h = SIZE.get(name, (1, 1))
        if way in (E, W):
            w, h = h, w
        e = PlacedEntity(name=name, x=x, y=y, width=w, height=h, direction=way, role=role, **more)
        for i in range(x, x + w):
            for j in range(y, y + h):
                if (i, j) in self.at:
                    raise AssertionError(f"{name} at {i},{j} stands on {self.at[i, j].name}")
                self.at[i, j] = e
        self.things.append(e)
        return e

    def pipe(self, tiles: Iterable[tuple[int, int]], fluid: str) -> None:
        for x, y in tiles:
            if (x, y) not in self.at:
                self.put("pipe", x, y, role="pipe", fluid_name=fluid)

    def tunnel(self, a: tuple[int, int], b: tuple[int, int], fluid: str) -> None:
        """A pipe under the ground from `a` to `b`; both ends open away from each other."""
        way = (W if a[0] < b[0] else E) if a[1] == b[1] else (N if a[1] < b[1] else S)
        self.put("pipe-to-ground", *a, way, "pipe", fluid_name=fluid)
        self.put("pipe-to-ground", *b, Direction21((way.value + 8) % 16), "pipe", fluid_name=fluid)

    def heat(self, tiles: Iterable[tuple[int, int]]) -> None:
        for x, y in tiles:
            if (x, y) not in self.at:
                self.put("heat-pipe", x, y, role="heat")

    def inserter(self, name: str, x: int, y: int, takes_from: Direction21) -> None:
        self.put(name, x, y, takes_from, "inserter")

    def pole(self, x: int, y: int, name: str = "medium-electric-pole") -> None:
        if (x, y) not in self.at:
            self.put(name, x, y, role="pole")

    def port(self, way: str, name: str, kind: str, x: int, y: int, out: Direction21, per_sec: float = 0.0) -> None:
        e = self.at[x, y]
        e.icon_name, e.icon_type, e.flow_per_sec = name, kind, round(per_sec, 4)  # type: ignore[assignment]
        dx, dy = STEP[out]
        self.ports.append({"way": way, "name": name, "kind": kind, "x": x, "y": y, "dx": dx, "dy": dy, "per_sec": round(per_sec, 4)})

    def mirrored(self, axis: int) -> _Ground:
        """The same upside down: row `y` becomes `axis - y`."""
        g = _Ground()
        for e in self.things:
            way = e.direction if e.name == "nuclear-reactor" else {N: S, S: N}.get(e.direction, e.direction)
            c = e.model_copy(update={"y": axis - e.y - e.height + 1, "direction": way})
            g._take(c)
        g.ports = [{**p, "y": axis - p["y"], "dy": -p["dy"]} for p in self.ports]
        return g

    def add(self, other: _Ground, dx: int = 0, dy: int = 0) -> None:
        for e in other.things:
            self._take(e.model_copy(update={"x": e.x + dx, "y": e.y + dy}))
        self.ports += [{**p, "x": p["x"] + dx, "y": p["y"] + dy} for p in other.ports]

    def _take(self, e: PlacedEntity) -> None:
        for i in range(e.x, e.x2):
            for j in range(e.y, e.y2):
                if (i, j) in self.at:
                    raise AssertionError(f"{e.name} at {i},{j} stands on {self.at[i, j].name}")
                self.at[i, j] = e
        self.things.append(e)

    def box(self) -> tuple[int, int, int, int]:
        return (min(e.x for e in self.things), min(e.y for e in self.things), max(e.x2 for e in self.things), max(e.y2 for e in self.things))

    def join_poles(self, name: str = "medium-electric-pole") -> None:
        """More poles where two groups of poles do not reach each other, until all of them are one network."""
        reach = pole_reach(PlacedEntity(name=name, x=0, y=0))[1]
        steps = [(dx, dy) for dx in range(-9, 10) for dy in range(-9, 10) if 0 < math.hypot(dx, dy) <= reach]
        steps.sort(key=lambda s: -math.hypot(*s))
        x0, y0, x1, y1 = self.box()
        shut = {(p["x"] + k * p["dx"], p["y"] + k * p["dy"]) for p in self.ports for k in range(1, 40)}  # the way in stays free
        while True:
            poles = [e for e in self.things if e.role == "pole"]
            group = _networks(poles)
            if len(group) < 2:
                return
            start = min(group, key=len)
            others = [p for g in group if g is not start for p in g]
            near = {(p.x, p.y): None for p in start}
            seen: dict[tuple[int, int], tuple[int, int] | None] = dict(near)
            row = list(near)
            found: tuple[int, int] | None = None
            while row and found is None:
                following = []
                for t in row:
                    if any(math.hypot(t[0] - o.x, t[1] - o.y) <= reach for o in others):
                        found = t
                        break
                    for dx, dy in steps:
                        n = (t[0] + dx, t[1] + dy)
                        if n not in seen and n not in self.at and n not in shut and x0 <= n[0] < x1 and y0 <= n[1] < y1:
                            seen[n] = t
                            following.append(n)
                row = following
            if found is None:
                raise AssertionError("poles cannot be joined")
            t: tuple[int, int] | None = found
            while t is not None:
                if seen[t] is not None:
                    self.put(name, *t, role="pole")
                t = seen[t]


def _networks(poles: list[PlacedEntity]) -> list[list[PlacedEntity]]:
    left, out = list(poles), []
    while left:
        group = [left.pop()]
        for a in group:
            ar = pole_reach(a)[1]
            close = [b for b in left if math.hypot(a.x + a.width / 2 - b.x - b.width / 2, a.y + a.height / 2 - b.y - b.height / 2) <= min(ar, pole_reach(b)[1]) + 1e-6]
            group += close
            left = [b for b in left if b not in close]
        out.append(group)
    return out


# --- steam ------------------------------------------------------------------------------------------------------------

def _steam_block(engines: int, fuel: str) -> _Ground:
    g = _Ground()
    boilers = math.ceil(engines / 2)
    upper = math.ceil(boilers / 2)
    small = "small-electric-pole"

    def half(count: int, engines: int) -> _Ground:
        """Rows 0-13: engines, engines, boilers, burner inserters. The belt is row 14."""
        h = _Ground()
        for k in range(count):
            x = 3 * k
            h.put("boiler", x, 11)
            h.inserter("burner-inserter", x + 1, 13, S)
            h.put("steam-engine", x, 6)
            if 2 * k + 1 < engines:
                h.pipe([(x + 1, 5)], "steam")
                h.put("steam-engine", x, 0)
        for x in range(0, 3 * count + 1, 6):
            h.pole(x, 5, small)
        h.pole(-1, 5, small)
        h.pole(-1, 11, small)
        h.pipe([(-1, 12)], "water")
        return h

    top = half(upper, min(engines, 2 * upper))
    g.add(top)
    lower = boilers - upper
    if lower:
        g.add(half(lower, engines - 2 * upper).mirrored(28))
        g.tunnel((-1, 13), (-1, 15), "water")
        g.pole(-1, 17, small)
    for x in range(-1, 3 * upper - 1):
        g.put("transport-belt", x, 14, E, "in_belt")
    burnt = engines * ENGINE_MW / FUEL_MJ[fuel]
    g.port("in", fuel, "item", -1, 14, W, burnt)
    g.port("in", "water", "fluid", -1, 12, W, boilers * BOILER_WATER)
    return g


def _steam(mw: float, fuel: str) -> tuple[_Ground, float, dict[str, float], int]:
    engines = math.ceil(mw / ENGINE_MW - 1e-9)
    most = min(4 * COLUMNS, 4 * int(BELTS["transport-belt"].items_per_sec * 0.9 * FUEL_MJ[fuel] / BOILER_MW / 2))
    blocks = math.ceil(engines / most)
    g, left, y = _Ground(), engines, 0
    for b in range(blocks):
        n = math.ceil(left / (blocks - b))
        block = _steam_block(n, fuel)
        g.add(block, 0, y)
        left -= n
        y += block.box()[3] + 1
    g.join_poles("small-electric-pole")
    return g, engines * ENGINE_MW, {}, blocks


# --- solar ------------------------------------------------------------------------------------------------------------

# Found with a solver (`tools/solar_tile.py`): the top left corners in a tile of 18 x 18 with the substation at 8,8
SOLAR_TILE: dict[bool, dict[str, list[tuple[int, int]]]] = {
    False: {
        "substation": [(8, 8)],
        "solar-panel": [
            (0, 0), (0, 3), (0, 12), (0, 15), (2, 9), (3, 0), (3, 3), (5, 8), (5, 15), (6, 5), (7, 2), (7, 12), (8, 15), (9, 5), (10, 0), (10,
            9), (10, 12), (11, 15), (12, 3), (12, 6), (13, 0), (15, 4), (15, 7), (15, 10), (15, 13),
        ],
        "accumulator": [
            (0, 6), (0, 8), (0, 10), (2, 6), (3, 12), (3, 14), (3, 16), (4, 6), (5, 11), (5, 13), (6, 0), (8, 0), (8, 10), (10, 3), (13, 9),
            (13, 11), (13, 13), (14, 16), (16, 0), (16, 2), (16, 16),
        ],
    },
    True: {
        "substation": [(8, 8)],
        "solar-panel": [
            (0, 6), (0, 9), (0, 12), (0, 15), (3, 6), (3, 9), (3, 12), (3, 15), (4, 0), (4, 3), (6, 10), (6, 15), (7, 0), (7, 3), (9, 10),
            (10, 13), (12, 2), (12, 7), (12, 10), (13, 15), (15, 2), (15, 5), (15, 8), (15, 11),
        ],
        "accumulator": [
            (0, 4), (2, 4), (6, 6), (6, 8), (6, 13), (8, 6), (8, 13), (9, 16), (10, 0), (10, 2), (10, 4), (10, 6), (10, 8), (11, 16), (12, 0),
            (12, 5), (13, 13), (14, 0), (16, 0), (16, 14),
        ],
        "roboport": [(0, 0)],
    },
}


def _solar(mw: float, roboports: bool) -> tuple[_Ground, float, dict[str, float], int]:
    # Panels by day, accumulators through the night: the scarcer of the two decides; an idle roboport takes 50 kW
    each = {r: min(len(t["solar-panel"]) * PANEL_MW, len(t["accumulator"]) * ACCUMULATOR_MW) - 0.05 * r for r, t in SOLAR_TILE.items()}
    ports: set[int] = set()
    tiles = math.ceil(mw / each[False] - 1e-9)
    while True:
        across = math.ceil(math.sqrt(tiles))
        if roboports:
            # One in two tiles each way: the areas for logistic robots (50 wide) then join
            ports = {i for i in range(tiles) if i % across % 2 == 0 and i // across % 2 == 0}
        made = sum(each[i in ports] for i in range(tiles))
        if made >= mw - 1e-9:
            break
        tiles += 1
    g = _Ground()
    for i in range(tiles):
        x, y = 18 * (i % across), 18 * (i // across)
        for name, spots in SOLAR_TILE[i in ports].items():
            for sx, sy in spots:
                g.put(name, x + sx, y + sy, role="pole" if name == "substation" else "primary")
    return g, made, {}, tiles


# --- nuclear ----------------------------------------------------------------------------------------------------------

def nuclear_mw(columns: int, rows: int = 2) -> float:
    """Heat of reactors in a block: every touching neighbour adds the whole power of one reactor."""
    touching = rows * (columns - 1) + columns * (rows - 1)
    return REACTOR_MW * (rows * columns + 2 * touching)


def _nuclear_half(columns: int, exchangers: int, turbines: int, wide: int) -> _Ground:
    """One row of reactors (rows 0-4) with everything above it; `wide`: turbines side by side."""
    g = _Ground()
    for i in range(columns):
        x = 5 * i
        g.put("nuclear-reactor", x, 0)
        g.inserter("inserter", x, -1, N)
        g.pole(x + 1, -1)
        g.inserter("long-handed-inserter", x + 4, -1, S)
        g.heat((x + 2, y) for y in range(-4, 0))
        g.put("transport-belt", x, -2, E, "in_belt")
        g.put("transport-belt", x, -3, W, "out_belt")
        if i < columns - 1:
            g.put("underground-belt", x + 1, -2, E, "in_belt", io_type="input")
            g.put("underground-belt", x + 3, -2, E, "in_belt", io_type="output")
            g.put("transport-belt", x + 4, -2, E, "in_belt")
        g.put("underground-belt", x + 1, -3, W, "out_belt", io_type="output")
        g.put("underground-belt", x + 3, -3, W, "out_belt", io_type="input")
        g.put("transport-belt", x + 4, -3, W, "out_belt")
    for x in (-1, -2):
        g.put("transport-belt", x, -2, E, "in_belt")
        g.put("transport-belt", x, -3, W, "out_belt")
    g.port("in", "uranium-fuel-cell", "item", -2, -2, W, columns * REACTOR_MW / FISSION_CELL_MJ)
    g.port("out", "depleted-uranium-fuel-cell", "item", -2, -3, W, columns * REACTOR_MW / FISSION_CELL_MJ)

    arms = max(1, min(columns, math.ceil(exchangers / 2)))
    first = round((5 * columns - 1) / 2 - 3 * (arms - 1))
    spots = sorted(((r, a, side) for r in range(math.ceil(exchangers / 2 / arms)) for a in range(arms) for side in (-1, 1)), key=lambda s: s[0])[:exchangers]
    rows = spots[-1][0] + 1
    main = -5 - 3 * rows  # the row of the water pipe
    header = main - 2
    ends = [first, first + 6 * (arms - 1), 2, 5 * columns - 3]
    g.heat((x, -4) for x in range(min(ends), max(ends) + 1))
    tall: dict[int, int] = {}  # steam column -> its lowest row
    for a in range(arms):
        c = first + 6 * a
        deep = max(r for r, k, _ in spots if k == a) + 1
        g.heat((c, y) for y in range(-4 - 3 * deep, -4))
        for r, k, side in spots:
            if k != a:
                continue
            y = -7 - 3 * r
            g.put("heat-exchanger", c + 1 if side > 0 else c - 2, y, E if side > 0 else W)
            tall[c + 3 * side] = max(tall.get(c + 3 * side, -999), y + 1)
        for side in (-1, 1):
            count = max((r + 1 for r, k, s in spots if (k, s) == (a, side)), default=0)
            if count:
                g.pipe(((c + side, y) for y in range(main, -4 - 3 * count)), "water")
        g.pipe([(c - 1, main), (c, main), (c + 1, main)], "water")
        if a < arms - 1:
            g.tunnel((c + 2, main), (c + 4, main), "water")
    g.tunnel((first - 4, main), (first - 2, main), "water")
    g.port("in", "water", "fluid", first - 4, main, W, exchangers * EXCHANGER_WATER)
    for x, low in tall.items():
        g.pipe(((x, y) for y in range(header, low + 1)), "steam")

    # Turbines: columns of four, steam goes through one into the next
    left = round((min(tall) + max(tall)) / 2 - 3 * wide / 2)
    centres = [left + 3 * k + 1 for k in range(wide)]
    g.pipe(((x, header) for x in range(min([*centres, *tall]), max([*centres, *tall]) + 1)), "steam")
    for n in range(turbines):
        k, level = n % wide, n // wide
        y = header - 5 - 6 * level
        g.put("steam-turbine", left + 3 * k, y)
        if level:
            g.pipe([(left + 3 * k + 1, y + 5)], "steam")
    for level in range(1, math.ceil(turbines / wide)):
        for x in range(left, left + 3 * wide + 1, 6):
            g.pole(x, header - 6 * level)
    if turbines <= wide:
        for x in range(left, left + 3 * wide + 1, 6):
            g.pole(x, header - 6)
    elif (turbines - 1) % wide + 1 < wide or wide % 2:
        g.pole(left + 3 * wide, header - 6)
    return g


def _nuclear(mw: float) -> tuple[_Ground, float, dict[str, float], int]:
    most = nuclear_mw(REACTOR_COLUMNS)
    copies = math.ceil(mw / most - 1e-9)
    g, y, made, reactors = _Ground(), 0, 0.0, 0
    for _ in range(copies):
        want = mw / copies
        shape = (1, 1) if want <= REACTOR_MW else next((c, 2) for c in range(1, REACTOR_COLUMNS + 1) if nuclear_mw(c) >= want - 1e-9)
        columns, rows = shape
        reactors += columns * rows
        one = want / rows
        exchangers, turbines = math.ceil(one / EXCHANGER_MW - 1e-9), math.ceil(one / TURBINE_MW - 1e-9)
        block = _nuclear_half(columns, exchangers, turbines, math.ceil(turbines / 4))
        if rows == 2:
            block.add(block.mirrored(9))
        made += rows * min(turbines * TURBINE_MW, exchangers * EXCHANGER_MW)
        g.add(block, 0, y - block.box()[1])
        y = g.box()[3] + 2
    g.join_poles()
    return g, made, {"uranium-fuel-cell": float(reactors)}, copies


# --- fusion -----------------------------------------------------------------------------------------------------------

def fusion_mw(columns: int, rows: int) -> float:
    touching = rows * (columns - 1) + columns * (rows - 1)
    return FUSION_BASE_MW * (rows * columns + 2 * touching)


def _generators(columns: int, counts: list[int]) -> tuple[_Ground, int, list[int]]:
    """Generators above a row of reactors whose top row is 0: the hot row and the columns of the hot pipes too."""
    g = _Ground()
    levels = max(max(1, n - 1) for n in counts)
    hot = -5 * levels - 1
    risers: dict[int, int] = {}
    for i, n in enumerate(counts):
        x = 6 * i
        risers[x + 1] = -6
        g.put("fusion-generator", x - 1, -5)
        for k in range(1, n):
            g.put("fusion-generator", x + (2 if k % 2 else 3), -5 * k)
            row = -5 * k - 1
            if k % 2:  # its free outlet is on the left
                g.pipe([(x + 2, row)], "fluoroketone-hot")
            else:
                g.pipe([(x + 5, row), (x + 6, row)], "fluoroketone-hot")
                if x + 7 not in risers or risers[x + 7] < row:
                    risers[x + 7] = row
    for x, low in risers.items():
        g.pipe(((x, y) for y in range(hot, low + 1)), "fluoroketone-hot")
    g.pipe(((x, hot) for x in range(min(risers), max(risers) + 1)), "fluoroketone-hot")
    for i in range(columns + 1):
        for y in (-8, -17, -24):
            if y > hot and y >= -5 * max(counts[max(0, i - 1)], counts[min(i, columns - 1)]):
                g.pole(6 * i, y)
    return g, hot, sorted(risers)


def _fusion_block(columns: int, rows: int, generators: int) -> tuple[_Ground, int]:
    g = _Ground()
    faces = columns * rows
    counts = [generators // faces + (i < generators % faces) for i in range(faces)]
    upper, hot, risers = _generators(columns, counts[:columns])
    g.add(upper)
    for r in range(rows):
        for c in range(columns):
            g.put("fusion-reactor", 6 * c, 6 * r)
    left, right = -5, 6 * columns + 4
    high = 6 * rows
    if rows == 2:
        lower, below, others = _generators(columns, counts[columns:])
        g.add(lower.mirrored(high - 1))
        bottom = high - 1 - below
        if below == -6:  # one level of generators: no room for poles between the pipes, so behind them
            for c in range(columns):
                g.pole(6 * c + 3, bottom + 1)
        aside = 6 * columns + 3
        g.pipe(((x, hot) for x in range(risers[-1], aside + 1)), "fluoroketone-hot")
        g.pipe(((x, bottom) for x in range(others[-1], aside + 1)), "fluoroketone-hot")
        g.pipe(((aside, y) for y in [*range(hot, 4), *range(7, bottom + 1)]), "fluoroketone-hot")
        g.tunnel((aside, 4), (aside, 6), "fluoroketone-hot")

    # Cryogenic plants above, their cold row over them and down on the left into the reactors
    flow = generators * FUSION_GEN_MW / (fusion_mw(columns, rows) / (4.0 * faces))  # units of plasma, so also of coolant, per second
    plants = max(1, math.ceil(flow * 1.05 / COOLED_PER_SEC))
    top = hot - 6
    for k in range(plants):
        x = 1 + 5 * k
        g.put("cryogenic-plant", x, top, recipe="fluoroketone-cooling")
        g.pipe([(x, hot - 1)], "fluoroketone-hot")
        g.pole(x + 2, hot - 1)
    g.pipe(((x, hot) for x in range(risers[-1], 5 * plants - 3)), "fluoroketone-hot")
    g.pipe(((x, top - 1) for x in range(left, 5 * plants - 3)), "fluoroketone-cold")
    g.pipe(((-3, y) for y in range(top - 1, 4)), "fluoroketone-cold")
    g.pipe([(-2, 1), (-1, 1)], "fluoroketone-cold")
    if rows == 2:
        g.tunnel((-3, 4), (-3, 6), "fluoroketone-cold")
        g.pipe([*((-3, y) for y in range(7, 11)), (-2, 10), (-1, 10)], "fluoroketone-cold")
    g.port("in", "fluoroketone-cold", "fluid", left, top - 1, W)

    # Fuel cells: one belt on the left, for two columns one on the right too
    cells = generators * FUSION_GEN_MW / fusion_mw(columns, rows) * faces * FUSION_BASE_MW / FUSION_CELL_MJ
    sides = [(-1, -1, left, E)] + ([(6 * columns, 1, right, W)] if columns == 2 else [])
    for x, out, end, way in sides:
        for r in range(rows):
            g.inserter("inserter", x, 5 + r, W if out < 0 else E)
        for bx in range(min(x + 2 * out, end), max(x + 2 * out, end) + 1):
            g.put("transport-belt", bx, 5, way, "in_belt")
        if rows == 2:
            g.put("transport-belt", x + out, 5, S, "in_belt")
            g.put("transport-belt", x + out, 6, S, "in_belt")
        else:
            g.put("transport-belt", x + out, 5, way, "in_belt")
        g.pole(x, 2)
        if rows == 2:
            g.pole(x, 8)
        g.port("in", "fusion-power-cell", "item", end, 5, W if out < 0 else E, cells / len(sides))
    return g, plants


def _fusion(mw: float) -> tuple[_Ground, float, dict[str, float], int]:
    def fits(want: float) -> tuple[int, int, int, float] | None:
        for columns, rows in ((1, 1), (2, 1), (2, 2)):
            full, n = fusion_mw(columns, rows), columns * rows
            for generators in range(n, int(full / FUSION_GEN_MW) + 1):
                plants = max(1, math.ceil(generators * FUSION_GEN_MW * 4 * n / full * 1.05 / COOLED_PER_SEC))
                net = generators * FUSION_GEN_MW - n * FUSION_OWN_MW - plants * CRYO_MW - 0.1  # the inserters too
                if net >= want - 1e-9:
                    return columns, rows, generators, net
        return None

    copies = 1
    while (shape := fits(mw / copies)) is None:
        copies += 1
    columns, rows, generators, net = shape
    g, y = _Ground(), 0
    for _ in range(copies):
        block, _plants = _fusion_block(columns, rows, generators)
        g.add(block, 0, y - block.box()[1])
        y = g.box()[3] + 2
    g.join_poles()
    volume = 100.0 * sum(e.name in ("pipe", "pipe-to-ground") and e.fluid_name == "fluoroketone-cold" for e in g.things) + 1000.0 * columns * rows * copies
    n = columns * rows * copies
    return g, copies * net, {"fusion-power-cell": float(n), "fluoroketone-cold": volume, "electricity_mw": n * FUSION_OWN_MW}, copies


# ----------------------------------------------------------------------------------------------------------------------

def build_plant(kind: PowerKind, mw: float, fuel: Fuel = "coal", roboports: bool = False) -> PowerPlant:
    """A whole plant that gives at least `mw` megawatts. `fuel` is for steam only, `roboports` for solar only."""
    if kind not in KINDS:
        raise PlantError(f"unknown kind of power plant: {kind}; one of {', '.join(KINDS)}")
    low, high = LIMITS[kind]
    if not (math.isfinite(mw) and low <= mw <= high):
        raise PlantError(f"{kind}: from {low:g} to {high:g} MW, not {mw:g}")
    if kind == "steam":
        if fuel not in FUEL_MJ:
            raise PlantError(f"unknown fuel: {fuel}; one of {', '.join(FUEL_MJ)}")
        g, made, first, copies = _steam(mw, fuel)
    elif kind == "solar":
        g, made, first, copies = _solar(mw, roboports)
    elif kind == "nuclear":
        g, made, first, copies = _nuclear(mw)
    else:
        g, made, first, copies = _fusion(mw)
    x0, y0, x1, y1 = g.box()
    things = [e.model_copy(update={"x": e.x - x0, "y": e.y - y0}) for e in g.things]
    ports = [{**p, "x": p["x"] - x0, "y": p["y"] - y0} for p in g.ports]
    counts: dict[str, int] = {}
    for e in things:
        counts[e.name] = counts.get(e.name, 0) + 1
    supplies: dict[str, float] = {}
    for p in ports:
        if p["way"] == "in" and p["per_sec"]:
            supplies[p["name"]] = supplies.get(p["name"], 0.0) + p["per_sec"]
    leaves: dict[str, float] = {}
    for p in ports:
        if p["way"] == "out":
            leaves[p["name"]] = leaves.get(p["name"], 0.0) + p["per_sec"]
    variant = BlueprintVariant(
        variant_id=f"power-{kind}", path_name=f"{kind} power", path_tagline="", strategy_tag=f"power|{kind}|none", entities=things,
        tile_width=x1 - x0, tile_height=y1 - y0, occupied_tiles=len(g.at), items_per_sec=round(made, 3), power_mw=0.0, beacons_avg=0.0,
        max_belt_load_pct=0.0, raw_inputs_per_sec=supplies, byproducts_per_sec=leaves,
    )
    return PowerPlant(kind, mw, round(made, 3), variant, counts, ports, first, copies)


def blueprint_of(p: PowerPlant) -> str:
    """The string to paste into the game; its text says what has to be brought and what the first start needs."""
    from bp_studio import __version__
    from bp_studio.exporter import to_draftsman_blueprint

    v = p.variant
    lines = [f"Blueprint Studio {__version__} (Vanilla Factorio 2.1 + Space Age)", f"{p.planned_mw:g} MW planned | {v.tile_width}x{v.tile_height}"]
    lines += [f"In: {name.replace('-', ' ')} {amount:.3g}/s" for name, amount in p.supplies().items()]
    lines += [f"For the first start: {start_text(name, amount)}" for name, amount in p.first_start.items()]
    if p.kind == "solar":
        lines.append("Average over a day and a night on Nauvis; the accumulators need one sunny day to fill.")
    bp = to_draftsman_blueprint(v, p.config, "\n".join(lines))
    bp.label = f"{p.kind.capitalize()} power {p.planned_mw:g} MW [{v.tile_width}x{v.tile_height}]"
    return bp.to_string()


def start_text(name: str, amount: float) -> str:
    if name == "electricity_mw":
        return f"{amount:g} MW from another plant until the reactors run"
    if name == "uranium-fuel-cell":
        return f"{amount:g} uranium fuel cells put in by hand if there is no power yet (one per reactor)"
    return f"{amount:g} {name.replace('-', ' ')}"
