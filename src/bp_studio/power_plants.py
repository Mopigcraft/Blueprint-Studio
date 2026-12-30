"""Whole power plants for a wanted power: steam, solar, nuclear and fusion.

Everything is placed by rule, not searched for: the numbers of the game leave one good answer for each kind.
Every plant is one electric network, and all that has to be joined from outside is listed in `PowerPlant.ports`.

steam     Blocks of two rows of boilers around one fuel belt, always two steam engines behind every boiler. The belt decides
          how long a block can be. Burner inserters feed the boilers, so the plant also starts when the whole factory is dark. Small poles: buildable from the first hour.
solar     Tiles of 18 x 18 around a substation, edge to edge, with as many accumulators per panel as the light and the day of the
          planet ask for. Or blocks of 50 x 50 with one roboport each, 1, 4 or 9 of them: every copy joins the next one.
nuclear   One block at any power: reactors in two rows, as long as needed. Each inner one touches three others, the most an
          inserter can still reach (with four neighbours no side is free). Fuel in and spent cells out on two belts per row.
          Heat pipes go out like the teeth of a comb with heat exchangers on both sides; turbines stand behind them.
fusion    One block at any power: two rows of reactors, the second shifted by half a reactor like bricks. One shared opening is
          enough for the neighbour bonus, so each inner one has four neighbours and still a free side. There stand its fuel
          inserter and a zigzag column of generators (plasma goes only from a machine straight into the back of the next one).
          Cryogenic plants on both outer edges cool the fluoroketone; everything is one closed circuit.
heating   Heating towers instead of reactors (`heat_power.py`).
lightning One tile of a rod or collector with accumulators and how often to paste it, for Fulgora (`lightning.py`).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
import functools
import json
import math
from pathlib import Path
from typing import Any, Literal, get_args

from pydantic import BaseModel, Field

from bp_studio.catalog import BELTS, pole_reach
from bp_studio.models import BlueprintVariant, Direction21, PlacedEntity, StudioConfig

PowerKind = Literal["steam", "solar", "nuclear", "fusion", "heating", "lightning"]
KINDS: tuple[PowerKind, ...] = get_args(PowerKind)
# What a steam plant burns; heating towers take the seeds of Gleba too (and no wood: heat_power.py)
STEAM_FUELS = ("wood", "coal", "solid-fuel", "rocket-fuel", "nuclear-fuel")
Fuel = Literal["wood", "coal", "solid-fuel", "rocket-fuel", "nuclear-fuel", "yumako-seed", "jellynut-seed"]
# No turbo belt: burner inserters further than about 100 tiles never start on it (measured), although fuel lies before them
FuelBelt = Literal["transport-belt", "fast-transport-belt", "express-transport-belt"]  # not the turbo belt: burner inserters are too slow to catch things on it (216 MW planned, 117 measured)

N, E, S, W = Direction21.NORTH, Direction21.EAST, Direction21.SOUTH, Direction21.WEST
STEP = {N: (0, -1), E: (1, 0), S: (0, 1), W: (-1, 0)}
SIZE = {  # facing north: width, height
    "pump": (1, 2),
    "boiler": (3, 2), "steam-engine": (3, 5), "solar-panel": (3, 3), "accumulator": (2, 2), "substation": (2, 2),
    "nuclear-reactor": (5, 5), "heat-exchanger": (3, 2), "steam-turbine": (3, 5),
    "fusion-reactor": (6, 6), "fusion-generator": (3, 5), "cryogenic-plant": (5, 5), "roboport": (4, 4),
    "chemical-plant": (3, 3), "heating-tower": (3, 3), "beacon": (3, 3), "splitter": (2, 1), "fast-splitter": (2, 1), "express-splitter": (2, 1), "turbo-splitter": (2, 1),
}

ENGINE_MW = 0.9
BOILER_MW = 1.8
BOILER_WATER = 6.0  # per second
FUEL_MJ = {"wood": 2.0, "coal": 4.0, "solid-fuel": 12.0, "rocket-fuel": 100.0, "nuclear-fuel": 1210.0, "yumako-seed": 4.0, "jellynut-seed": 4.0}
WEAK_FUEL_MJ = 3.0  # below this one burner inserter (0.6 a second) does not keep up with a boiler
PANEL_PEAK_MW = 0.06  # at noon in full light
ACCUMULATOR_MJ = 5.0
ACCUMULATOR_FLOW_MW = 0.3
ROBOPORT_MW = 0.05  # idle
Planet = Literal["nauvis", "vulcanus", "gleba", "fulgora"]
# Light (1 = Nauvis) and seconds of a day, from the game's planets. Aquilo is not here: with a hundredth of the light one megawatt would take 2400 panels
PLANET_SUN: dict[Planet, tuple[float, float]] = {"nauvis": (1.0, 420.0), "vulcanus": (4.0, 90.0), "gleba": (0.5, 600.0), "fulgora": (0.2, 180.0)}
SOLAR_MOST: dict[Planet, float] = {"nauvis": 150.0, "vulcanus": 600.0, "gleba": 75.0, "fulgora": 40.0}  # megawatts; about 150 tiles
SOLAR_BLOCK = 50  # side of the block that is put next to itself: the square one roboport serves
SolarBlock = Literal[0, 1, 4, 9]
REACTOR_MW = 40.0
EXCHANGER_MW = 10.0
EXCHANGER_WATER = 10.31
TURBINE_MW = 5.82
FISSION_CELL_MJ = 8000.0
FUSION_BASE_MW = 100.0
FUSION_GEN_MW = 50.0
FUSION_OWN_MW = 10.0  # what a running reactor takes from the network
FUSION_CELL_MJ = 40_000.0
# Cold fluoroketone poured in once, for each generator. It goes round and none is used up. Measured in Factorio 2.1: 14 to 18
# for each generator give full power (513 in a plant of 1352 MW, 1555 in one of 5260 MW), 9 do not. Full pipes hold over ten times more.
FUSION_COOLANT = 40.0
CRYO_MW = 1.5
COOLED_PER_SEC = 4.0  # one cryogenic plant without modules

LIMITS: dict[str, tuple[float, float]] = {"steam": (1.0, 2000.0), "solar": (1.0, 600.0), "nuclear": (10.0, 20_000.0), "fusion": (25.0, 20_000.0), "heating": (40.0, 500.0), "lightning": (0.5, 20_000.0)}
DEFAULT_MW = {"steam": 40.0, "solar": 10.0, "nuclear": 480.0, "fusion": 1000.0, "heating": 120.0, "lightning": 48.0}
COLUMNS = 100  # boilers side by side that one offshore pump feeds (pipes that long still work); a longer row gets pumps between its parts
ROW_MOST = 500  # boilers side by side in one row at most: 1500 tiles, 1800 MW
TURBINE_ROWS = 17  # turbines one behind another at most, the steam goes through all of them
PIPES_WIDE = 306  # the game stops the flow in pipes that together reach further than 320 tiles


class PlantRequest(BaseModel):
    """What the page and the assistants ask for."""

    kind: PowerKind = "steam"
    mw: float = 40.0
    fuel: Fuel = "coal"
    belt: FuelBelt = "transport-belt"
    roboports: bool = False
    planet: Planet = "nauvis"
    row: int = Field(default=0, ge=0, le=1000)  # steam only: boilers side by side at most; 0: as many as the belt feeds
    surplus: dict[str, float] | None = None  # heating only: burn this much a second of what is left over (Gleba)
    top_up: bool = False  # with `surplus`: add `fuel` when it is too little for `mw`
    collector: bool = False  # lightning only: collectors instead of rods
    block: SolarBlock = 0  # solar only: so many roboports, each in a block of 50 x 50; `mw` is then not used

    def build(self) -> PowerPlant:
        if self.kind == "heating" and self.surplus is not None:
            from bp_studio import heat_power

            return heat_power.burn(self.surplus, self.top_up, self.mw, self.fuel)
        return build_plant(self.kind, self.mw, self.fuel, self.roboports, self.belt, self.planet, self.block, self.row, self.collector)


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
    planet: Planet = "nauvis"
    block: int = 0  # solar blocks: lies on a grid of the whole map, so that the next paste fits

    @property
    def config(self) -> StudioConfig:
        return StudioConfig(target_recipe=MAIN[self.kind], target_items_per_sec=1.0)

    def summary(self) -> dict[str, Any]:
        v = self.variant
        return {"kind": self.kind, "wanted_mw": self.wanted_mw, "planned_mw": self.planned_mw, "width": v.tile_width, "height": v.tile_height,
                "counts": self.counts, "ports": self.ports, "first_start": self.first_start, "copies": self.copies,
                "planet": self.planet, "block": self.block, "steps": power_steps(self.kind, self.planned_mw)}

    def supplies(self) -> dict[str, float]:
        out: dict[str, float] = {}
        for p in self.ports:
            if p["way"] == "in" and p["per_sec"]:
                for name, amount in p.get("mix", {p["name"]: p["per_sec"]}).items():  # a belt may bring several things
                    out[name] = round(out.get(name, 0.0) + amount, 4)
        return out


MAIN = {"steam": "steam-engine", "solar": "solar-panel", "nuclear": "nuclear-reactor", "fusion": "fusion-reactor", "heating": "heating-tower", "lightning": "lightning-rod"}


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
    spots = [(p.x + p.width / 2, p.y + p.height / 2, pole_reach(p)[1]) for p in poles]
    side = max((r for _, _, r in spots), default=1.0)
    near: dict[tuple[int, int], set[int]] = {}  # squares as big as the longest wire: only the nine around a pole matter
    for i, (x, y, _) in enumerate(spots):
        near.setdefault((int(x // side), int(y // side)), set()).add(i)
    left, out = set(range(len(poles))), []
    while left:
        group = [left.pop()]
        for i in group:
            x, y, reach = spots[i]
            for cx in (-1, 0, 1):
                for cy in (-1, 0, 1):
                    for j in near.get((int(x // side) + cx, int(y // side) + cy), set()) & left:
                        ox, oy, other = spots[j]
                        if math.hypot(x - ox, y - oy) <= min(reach, other) + 1e-6:
                            group.append(j)
                            left.discard(j)
        out.append([poles[i] for i in sorted(group)])
    return out


# --- one pipe in ------------------------------------------------------------------------------------------------------

def one_water(g: _Ground, row: int | None = None, banks: dict[int, float] | None = None) -> None:
    """The water comes in at one place only, whatever the plant is made of: a pipe down the west side joins the water pipes of
    all its parts and dives under every row a belt comes in on. `row`: where the pipe from outside arrives (else the free row
    nearest to the middle). `banks`: row -> water a second; in the four rows from there pumps carry it on, because one stretch
    of pipes must not reach further than 320 tiles."""
    water = [p for p in g.ports if p["way"] == "in" and p["kind"] == "fluid"]
    if len(water) < 2:
        return
    banks = banks or {}
    belts = [p for p in g.ports if p["kind"] == "item"]
    west = g.box()[0]
    at_edge = [p for p in belts if p["x"] == west]
    trunk = min(-1, min(p["x"] for p in water) - 1)  # west of every reactor, tower and boiler (they start at 0)
    top, bottom = min(p["y"] for p in water), max(p["y"] for p in water)

    for y, flow in banks.items():
        pumps, x = math.ceil(flow / PUMP_USE - 1e-9), trunk
        while pumps:
            if (trunk - x) % 5:  # a small pole lights two pumps on each side of it
                g.put("pump", x, y + 1, S, "pump", fluid_name="water")
                pumps -= 1
            else:
                g.pole(x, y + 1, "small-electric-pole")
            x -= 1
        last = trunk - x - 1
        if last % 5 > 2:  # the westmost pumps are lit from their other side
            g.pole(trunk - (last // 5 + 1) * 5, y + 1, "small-electric-pole")
        g.pipe(((q, side) for side in (y, y + 3) for q in range(x + 1, trunk + 1)), "water")

    pumped = {y + d for y in banks for d in (1, 2)}
    under = {p["y"] for p in belts} | {y for y in range(top, bottom + 1) if (trunk, y) in g.at and g.at[trunk, y].fluid_name != "water"}
    under -= {y + d for y in banks for d in range(4)}
    y = top
    while y <= bottom:
        if y + 1 in under:  # down in front of the belt, up behind the last one
            end = y + 1
            while end + 1 in under:
                end += 1
            g.tunnel((trunk, y), (trunk, end + 1), "water")
            y = end + 2
            continue
        if y not in pumped:
            g.pipe([(trunk, y)], "water")
        y += 1

    for p in water:
        g.pipe(((x, p["y"]) for x in range(trunk + 1, p["x"])), "water")
        e = g.at[p["x"], p["y"]]
        e.icon_name, e.icon_type, e.flow_per_sec = None, "item", None
    total = sum(p["per_sec"] for p in water)
    g.ports = [p for p in g.ports if p not in water]

    edge = min(g.box()[0], trunk)
    if row is None:
        free = [y for y in range(top, bottom + 1) if (trunk, y) in g.at and g.at[trunk, y].name == "pipe"  # not where the pipe goes under
                and all((x, y) not in g.at for x in range(edge, trunk))]
        row = min(free, key=lambda y: (abs(y - (top + bottom) / 2), y))
    g.pipe(((x, row) for x in range(edge, trunk)), "water")
    g.port("in", "water", "fluid", edge, row, W, total)

    for p in at_edge:  # a belt that began at the edge still does
        old = g.at[p["x"], p["y"]]
        for x in range(edge, p["x"]):
            if (x, p["y"]) not in g.at:
                g.put(old.name, x, p["y"], old.direction, old.role)
        if edge < p["x"]:
            new = g.at[edge, p["y"]]
            new.icon_name, new.icon_type, new.flow_per_sec = old.icon_name, old.icon_type, old.flow_per_sec
            old.icon_name, old.icon_type, old.flow_per_sec = None, "item", None
            p["x"] = edge


# --- steam ------------------------------------------------------------------------------------------------------------

FUEL_KEPT = 6  # pieces of fuel a boiler takes before its inserter lets the belt go on
GAP = 4  # tiles between two parts of a row: a pipe, a pump two tiles long, a pipe
BLOCKS_PIPED = 10  # blocks one below another on one stretch of water pipe: 30 rows each, and pipes reach 320 tiles
PUMP_USE = 720.0  # water a second one pump carries here; it can do 1200, but one that is full slows down with the first lack of power,
# then there is less steam and still less power (measured: 65% of the plan)


def _steam_block(boilers: int, fuel: str, belt: str) -> _Ground:
    """Two rows of boilers along one belt. All the water comes in at the west end and runs through the boilers; after every 100
    side by side pumps take it out of the last ones and push it into the next part."""
    g = _Ground()
    part = 2 * COLUMNS
    for k in range(math.ceil(boilers / part)):
        left = boilers - k * part
        x = k * (3 * COLUMNS + GAP)
        g.add(_steam_part(min(part, left), fuel, belt, west=not k), x, 0)
        if k:
            rows = ((12, -1), (16, 1)) if left > 1 else ((12, -1),)
            pumps = math.ceil(left * BOILER_WATER / len(rows) / PUMP_USE - 1e-9)
            for y, way in rows:
                ys = [y + way * i for i in range(pumps)]
                g.pipe(((x - 4, q) for q in ys), "water")
                g.pipe(((x - 1, q) for q in ys if (x - 1, q) not in g.at), "water")
                for q in ys:
                    g.put("pump", x - 3, q, E, "pump", fluid_name="water")
                g.pole(x - 3, y - way, "small-electric-pole")
                g.pole(x - 3, y + way * pumps, "small-electric-pole")
            for i in range(2, GAP + 2):
                g.put(belt, x - i, 14, E, "in_belt")
    g.port("in", fuel, "item", -1, 14, W, boilers * BOILER_MW / FUEL_MJ[fuel])
    g.port("in", "water", "fluid", -1, 12, W, boilers * BOILER_WATER)
    return g


def _steam_part(boilers: int, fuel: str, belt: str, west: bool = True) -> _Ground:
    """One stretch of a row; `west`: the first one, its own poles stand where the others have pumps."""
    g = _Ground()
    upper = math.ceil(boilers / 2)
    small = "small-electric-pole"

    def half(count: int) -> _Ground:
        """Rows 0-13: engines, engines, boilers, burner inserters. The belt is row 14."""
        h = _Ground()
        for k in range(count):
            x = 3 * k
            h.put("boiler", x, 11)
            for i in (1,) if FUEL_MJ[fuel] > WEAK_FUEL_MJ else (0, 2):
                h.inserter("burner-inserter", x + i, 13, S)
            h.put("steam-engine", x, 6)
            h.pipe([(x + 1, 5)], "steam")
            h.put("steam-engine", x, 0)
        for x in range(0, 3 * count + 1, 6):
            h.pole(x, 5, small)
        h.pole(-1, 5, small)
        if west:
            h.pole(-1, 11, small)
        h.pipe([(-1, 12)], "water")
        return h

    g.add(half(upper))
    if boilers > upper:
        g.add(half(boilers - upper).mirrored(28))
        g.tunnel((-1, 13), (-1, 15), "water")
        if west:
            g.pole(-1, 17, small)
    for x in range(-1, 3 * upper - 1):
        g.put(belt, x, 14, E, "in_belt")
    return g


def steam_block_mw(fuel: str, belt: str, row: int = 0) -> float:
    """The most one block gives: two rows of boilers (`row` side by side at most), fed by one belt that is 90% full."""
    columns = int(BELTS[belt].items_per_sec * 0.9 * FUEL_MJ[fuel] / BOILER_MW / 2 + 1e-9)
    return 2 * min(ROW_MOST, columns, row or ROW_MOST) * BOILER_MW


def fill_seconds(plant: PowerPlant) -> float:
    """How long the first fuel needs to reach the last boiler of a row at full load. Each boiler on the way first takes a few pieces
    for itself and then burns its share, so ever less goes on to the next one."""
    fuel = next(n for n in plant.variant.raw_inputs_per_sec if n in FUEL_MJ)
    belt = max(BELTS[e.name].items_per_sec for e in plant.variant.entities if e.name in BELTS)
    row, burns = plant.counts["boiler"] / plant.copies, BOILER_MW / FUEL_MJ[fuel]
    return plant.variant.tile_width / (belt / 8) + FUEL_KEPT / burns * math.log(belt / (belt - burns * row))


def _steam(mw: float, fuel: str, belt: str, row: int = 0) -> tuple[_Ground, float, dict[str, float], int]:
    boilers = math.ceil(mw / BOILER_MW - 1e-9)
    blocks = math.ceil(boilers * BOILER_MW / steam_block_mw(fuel, belt, row) - 1e-9)
    g, left, y, above = _Ground(), boilers, 0, 0
    banks: dict[int, float] = {}
    for b in range(blocks):
        n = math.ceil(left / (blocks - b))
        block = _steam_block(n, fuel, belt)
        g.add(block, 0, y)
        if b and b % BLOCKS_PIPED == 0:  # pumps under the belt of the block above
            banks[above + 20] = left * BOILER_WATER
        above = y
        left -= n
        y += block.box()[3] + 1
    one_water(g, min(p["y"] for p in g.ports if p["kind"] == "fluid"), banks)
    g.join_poles("small-electric-pole")
    return g, boilers * BOILER_MW, {}, blocks


# --- solar ------------------------------------------------------------------------------------------------------------

def steady_mw(panels: int, accumulators: int, planet: Planet = "nauvis") -> float:
    """Power that never stops, day and night. Of a day the sun is full for half, away for a tenth, and rises and sets in a fifth each."""
    light, day = PLANET_SUN[planet]
    top = PANEL_PEAK_MW * light * panels
    # What the accumulators have to give: all of the night, and the part of the dusk and the dawn when the panels give too little
    stored = ACCUMULATOR_MJ * accumulators
    a, b = 0.2 * day / top, 0.1 * day
    lasts = (math.sqrt(b * b + 4 * a * stored) - b) / (2 * a)
    return min(0.7 * top, lasts, ACCUMULATOR_FLOW_MW * accumulators)


@functools.cache
def solar_tiles() -> dict[str, dict[str, dict[str, list[list[int]]]]]:
    """Found with a solver (`tools/solar_tile.py`): planet -> tile, port, block -> thing -> its top left corners."""
    return json.loads(Path(__file__).with_name("solar_tiles.json").read_text(encoding="utf-8"))


def solar_mw(planet: Planet, shape: str) -> float:
    """What one piece gives for the factory; an idle roboport takes its own share first."""
    t = solar_tiles()[planet][shape]
    return steady_mw(len(t["solar-panel"]), len(t["accumulator"]), planet) - ROBOPORT_MW * len(t.get("roboport", ()))


def _solar(mw: float, roboports: bool, planet: Planet, block: int) -> tuple[_Ground, float, dict[str, float], int]:
    ports: set[int] = set()
    if block:
        side, tiles, across = SOLAR_BLOCK, block, math.isqrt(block)
        made = solar_mw(planet, "block") * tiles
    else:
        side, tiles = 18, math.ceil(mw / solar_mw(planet, "tile") - 1e-9)
        while True:
            across = math.ceil(math.sqrt(tiles))
            if roboports:
                # One in two tiles each way: the areas for logistic robots (50 wide) then join
                ports = {i for i in range(tiles) if i % across % 2 == 0 and i // across % 2 == 0}
            made = sum(solar_mw(planet, "port" if i in ports else "tile") for i in range(tiles))
            if made >= mw - 1e-9:
                break
            tiles += 1
    g = _Ground()
    for i in range(tiles):
        x, y = side * (i % across), side * (i // across)
        for name, spots in solar_tiles()[planet]["block" if block else "port" if i in ports else "tile"].items():
            for sx, sy in spots:
                g.put(name, x + sx, y + sy, role="pole" if name == "substation" else "primary")
    return g, made, {}, tiles


# --- nuclear ----------------------------------------------------------------------------------------------------------

def nuclear_mw(columns: int, rows: int = 2) -> float:
    """Heat of reactors in a block: every touching neighbour adds the whole power of one reactor. Only in straight rows: a
    nuclear reactor joins its neighbour in the middle of a side, so one tile of shift takes the bonus away (measured in 2.1).
    Bricks work for fusion reactors only, which join at two places of every side."""
    touching = rows * (columns - 1) + columns * (rows - 1)
    return REACTOR_MW * (rows * columns + 2 * touching)


def _arms(columns: int) -> int:
    """Heat pipes going out, 6 tiles apart: in a long row no wider than the reactors, which are 5 wide."""
    return columns if columns <= 5 else min(math.ceil(5 * columns / 6), PIPES_WIDE // 6 - 1)


def _turbines_wide(columns: int, exchangers: int, turbines: int) -> int:
    """How many turbines side by side make a small plant that is not a long strip: the least width and height together."""
    levels = math.ceil(exchangers / 2 / _arms(columns))
    least = max(5 * columns, 6 * _arms(columns)) + 2

    def sides(deep: int) -> int:
        return max(least, 3 * math.ceil(turbines / deep)) + 2 * (11 + 3 * levels + 6 * deep)

    fits = [deep for deep in range(1, TURBINE_ROWS + 1) if 3 * math.ceil(turbines / deep) <= PIPES_WIDE]
    return math.ceil(turbines / min(fits, key=sides))


def _from_middle(spot: tuple[int, int, int], arms: int) -> tuple[int, float]:
    """Exchangers fill a row from its middle, so that what a row lacks is missing at both ends alike."""
    row, arm, side = spot
    return row, abs(2 * arm + (side > 0) - (2 * arms - 1) / 2)


def turbine_places(turbines: int, wide: int) -> list[tuple[int, int]]:
    """(column, level) of every turbine, the left half like the right. A last level that is not full stands in the middle, or
    at both ends where the middle has no column of its own; one turbine more where a half would be left over."""
    full, rest = divmod(turbines, wide)
    places = [(k, level) for level in range(full) for k in range(wide)]
    if rest % 2 and not wide % 2:
        rest += 1
    if (wide - rest) % 2:
        last = [*range(rest // 2), *range(wide - rest // 2, wide)]
    else:
        last = [(wide - rest) // 2 + k for k in range(rest)]
    return places + [(k, full) for k in last]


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

    arms = max(1, min(_arms(columns), math.ceil(exchangers / 2)))
    first = round((5 * columns - 1) / 2 - 3 * (arms - 1))
    spots = sorted(((r, a, side) for r in range(math.ceil(exchangers / 2 / arms)) for a in range(arms) for side in (-1, 1)), key=lambda s: _from_middle(s, arms))[:exchangers]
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

    # Turbines in columns, steam goes through one into the next
    left = round((min(tall) + max(tall)) / 2 - 3 * wide / 2)
    centres = [left + 3 * k + 1 for k in range(wide)]
    g.pipe(((x, header) for x in range(min([*centres, *tall]), max([*centres, *tall]) + 1)), "steam")
    for k, level in turbine_places(turbines, wide):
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
    # With r reactors in a row two rows give 160 (2r - 1) MW: one long block always needs fewer reactors than several short ones
    columns, rows = (1, 1) if mw <= REACTOR_MW else (max(1, math.ceil((mw / (4 * REACTOR_MW) + 1) / 2 - 1e-9)), 2)
    one = (nuclear_mw(columns) if rows == 2 else REACTOR_MW) / rows  # all the reactors give: they burn their fuel at full anyway
    exchangers, turbines = math.ceil(one / EXCHANGER_MW - 1e-9), math.ceil(one / TURBINE_MW - 1e-9)
    g = _nuclear_half(columns, exchangers, turbines, _turbines_wide(columns, exchangers, turbines))
    if rows == 2:
        g.add(g.mirrored(9))
        one_water(g)
    g.join_poles()
    return g, rows * min(turbines * TURBINE_MW, exchangers * EXCHANGER_MW), {"uranium-fuel-cell": float(columns * rows)}, 1


# --- fusion -----------------------------------------------------------------------------------------------------------

def fusion_mw(reactors: int) -> float:
    """Two rows like bricks: every touching neighbour adds the whole power of one reactor, also when it is shifted by half."""
    upper, lower = math.ceil(reactors / 2), reactors // 2
    touching = upper - 1 + max(0, lower - 1) + (2 * lower - (upper == lower))
    return FUSION_BASE_MW * (reactors + 2 * touching)


def _coolers(generators: int, reactors: int) -> int:
    """Cryogenic plants for the coolant of so many generators; the hotter the plasma, the less of it they need."""
    flow = generators * FUSION_GEN_MW / (fusion_mw(reactors) / (4.0 * reactors))
    return max(1, math.ceil(flow * 1.05 / COOLED_PER_SEC - 1e-9))


FUSION_POLES = (-3, -12, -20, -29, -38, -47)  # rows between the hot pipes that reach every generator, the inserters and the reactors


def _fusion_half(counts: list[int], shift: int, plants: int, cells: float) -> tuple[_Ground, int]:
    """One row of reactors (rows 0-5, the first at `shift`) with everything above it; `counts`: generators behind each one."""
    g = _Ground()
    hot = -5 * max(counts) - 1
    end = shift + 6 * len(counts)
    for i, n in enumerate(counts):
        x = shift + 6 * i
        g.put("fusion-reactor", x, 0)
        for k in range(n):
            row = -5 * k - 6  # the free one of its two outlets for hot coolant
            g.put("fusion-generator", x + 1 + k % 2, row + 1)
            g.pipe([(x + 4, row), (x + 5, row), (x + 6, row)] if k % 2 else [(x + 1, row)], "fluoroketone-hot")
        g.pipe(((x, y) for y in range(hot, -5)), "fluoroketone-hot")
        # Fuel passes under the generators; the inserter takes it where the belt comes up
        g.put("underground-belt", x, -2, E, "in_belt", io_type="input")
        g.put("underground-belt", x + 5, -2, E, "in_belt", io_type="output")
        g.inserter("inserter", x + 5, -1, N)
        for y in FUSION_POLES:
            if y > hot:
                g.pole(x + 5, y)
    if counts[-1] > 1:
        g.pipe(((end, y) for y in range(hot, -10)), "fluoroketone-hot")
    for x in range(-5, shift):
        g.put("transport-belt", x, -2, E, "in_belt")
    g.port("in", "fusion-power-cell", "item", -5, -2, W, cells)

    top = hot - 6
    for k in range(plants):
        x = shift + 1 + 5 * k
        g.put("cryogenic-plant", x, top, recipe="fluoroketone-cooling")
        g.pipe([(x, hot - 1)], "fluoroketone-hot")
        g.pole(x + 2, hot - 1)
    last = shift + 5 * plants - 3
    g.pipe(((x, hot) for x in range(shift, max(end - 5, last))), "fluoroketone-hot")
    # Cold coolant: over the plants, down on the left and through the whole row of reactors
    g.pipe(((x, top - 1) for x in range(-3, last)), "fluoroketone-cold")
    g.pipe(((-3, y) for y in range(top - 1, -3)), "fluoroketone-cold")
    g.tunnel((-3, -3), (-3, -1), "fluoroketone-cold")
    g.pipe([(-3, 0), *((x, 1) for x in range(-3, shift))], "fluoroketone-cold")
    return g, hot


def _fusion_block(reactors: int, generators: int) -> tuple[_Ground, int]:
    counts = [generators // reactors + (i < generators % reactors) for i in range(reactors)]
    upper = math.ceil(reactors / 2)
    halves = [c for c in (counts[:upper], counts[upper:]) if c]
    # One circuit: what one half cannot cool the other one does, so the plants are counted together
    plants = _coolers(generators, reactors)
    cells = generators * FUSION_GEN_MW / fusion_mw(reactors) * FUSION_BASE_MW / FUSION_CELL_MJ
    shares = [plants] if len(halves) == 1 else [max(1, math.ceil(plants / 2)), max(1, plants // 2)]
    g, hot = _fusion_half(halves[0], 0, shares[0], cells * len(halves[0]))
    if len(halves) == 2:
        lower, below = _fusion_half(halves[1], 3, shares[1], cells * len(halves[1]))
        g.add(lower.mirrored(11))
        g.pipe(((-3, y) for y in range(2, 10)), "fluoroketone-cold")
        # One tile away from the last reactor: right beside it the hot pipe would join its opening for cold coolant
        aside = max(6 * upper, 6 * len(halves[1]) + 3, 5 * shares[0] - 3, 5 * shares[1]) + 1
        g.pipe(((x, hot) for x in range(0, aside + 1)), "fluoroketone-hot")
        g.pipe(((x, 11 - below) for x in range(3, aside + 1)), "fluoroketone-hot")
        g.pipe(((aside, y) for y in range(hot, 12 - below)), "fluoroketone-hot")
    y = hot - 7
    g.pipe([(-4, y), (-5, y)], "fluoroketone-cold")
    g.port("in", "fluoroketone-cold", "fluid", -5, y, W)
    return g, sum(shares)


def _fusion_net(reactors: int) -> float:
    """What so many reactors leave for the factory with all the generators they can feed."""
    generators = int(fusion_mw(reactors) / FUSION_GEN_MW)
    plants = max(_coolers(generators, reactors), min(reactors, 2))
    return generators * FUSION_GEN_MW - reactors * (FUSION_OWN_MW + 0.02) - plants * CRYO_MW - 0.1  # the inserters too


def power_steps(kind: str, made: float) -> tuple[float | None, float | None]:
    """The next smaller and the next bigger plant of whole reactors or towers; None where there is none."""
    if kind == "nuclear":
        sizes = [REACTOR_MW, *(nuclear_mw(n) for n in range(1, 70))]
    elif kind == "fusion":
        sizes = [_fusion_net(n) for n in range(1, 60)]
    elif kind == "heating":
        sizes = [40.0, *(80.0 * n for n in range(1, 8))]
    else:
        return None, None
    most = next((s for s in sizes if s >= LIMITS[kind][1]), sizes[-1]) if kind in LIMITS else sizes[-1]
    sizes = [round(s, 3) for s in sizes]
    return (max((s for s in sizes if s < made - 0.5), default=None), min((s for s in sizes if made + 0.5 < s <= most), default=None))


def _fusion(mw: float) -> tuple[_Ground, float, dict[str, float], int]:
    reactors = 1
    while _fusion_net(reactors) < mw - 1e-9:
        reactors += 1
    generators = int(fusion_mw(reactors) / FUSION_GEN_MW)  # a reactor cannot be halved: as many as it feeds
    g, _plants = _fusion_block(reactors, generators)
    g.join_poles()
    volume = 100.0 * math.ceil(max(500.0, FUSION_COOLANT * generators) / 100)
    return g, _fusion_net(reactors), {"fusion-power-cell": float(reactors), "fluoroketone-cold": volume, "electricity_mw": reactors * FUSION_OWN_MW}, 1


# ----------------------------------------------------------------------------------------------------------------------

def build_plant(kind: PowerKind, mw: float, fuel: Fuel = "coal", roboports: bool = False, belt: FuelBelt = "transport-belt",
                planet: Planet = "nauvis", block: SolarBlock = 0, row: int = 0, collector: bool = False) -> PowerPlant:
    """A whole plant that gives at least `mw` megawatts. `fuel`, `belt` and `row` (boilers side by
    side at most, 0: as many as the belt feeds at full load) are for steam only; `roboports`, `planet` and `block` for solar
    only. With `block` (1, 4 or 9 roboports) the size is fixed and `mw` is not used."""
    if kind not in KINDS:
        raise PlantError(f"unknown kind of power plant: {kind}; one of {', '.join(KINDS)}")
    if kind == "heating":
        from bp_studio import heat_power

        return heat_power.build(mw, fuel, belt)
    if kind == "lightning":
        from bp_studio import lightning

        return lightning.build(mw, collector)
    low, high = LIMITS[kind]
    if kind == "solar":
        if planet not in PLANET_SUN:
            raise PlantError(f"no solar plant for {planet}; one of {', '.join(PLANET_SUN)}")
        if block not in get_args(SolarBlock):
            raise PlantError(f"a solar block has 1, 4 or 9 roboports, not {block}")
        high = SOLAR_MOST[planet]
        mw = solar_mw(planet, "block") * block if block else mw
    else:
        planet, block = "nauvis", 0
    if not (block or math.isfinite(mw) and low <= mw <= high):
        raise PlantError(f"{kind}: from {low:g} to {high:g} MW, not {mw:g}")
    if kind == "steam":
        if fuel not in STEAM_FUELS:
            raise PlantError(f"unknown fuel: {fuel}; one of {', '.join(STEAM_FUELS)}")
        if belt not in get_args(FuelBelt):
            raise PlantError(f"unknown belt: {belt}; one of {', '.join(get_args(FuelBelt))}")
        if row and row < 2:
            raise PlantError("a row has at least 2 boilers side by side")
        g, made, first, copies = _steam(mw, fuel, belt, row)
    elif kind == "solar":
        g, made, first, copies = _solar(mw, roboports, planet, block)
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
    return PowerPlant(kind, mw, round(made, 3), variant, counts, ports, first, copies, planet, block)


def blueprint_of(p: PowerPlant) -> str:
    """The string to paste into the game; its text says what has to be brought and what the first start needs."""
    from bp_studio import __version__
    from bp_studio.exporter import to_draftsman_blueprint

    v = p.variant
    lines = [f"Blueprint Studio {__version__} (Vanilla Factorio 2.1 + Space Age)", f"{p.planned_mw:g} MW planned | {v.tile_width}x{v.tile_height}"]
    mix: dict[str, float] = getattr(p, "surplus", {})
    lines += [f"In: {name.replace('-', ' ')} {amount:.3g}/s" for name, amount in p.supplies().items() if name not in mix]
    lines += [f"For the first start: {start_text(name, amount)}" for name, amount in p.first_start.items()]
    if mix:
        lines.append("In, mixed on one belt: " + ", ".join(f"{name.replace('-', ' ')} {amount:.3g}" for name, amount in mix.items()) + "/s")
        if p.top_up:  # type: ignore[attr-defined]
            lines.append("Fuel on its own belt is taken only while a tower is colder than 800 degrees.")
    if p.kind == "lightning":
        lines = [lines[0], f"{p.planned_mw:g} MW planned: paste this {v.tile_width}x{v.tile_height} tile {p.copies} times, side by side; the islands may break the rows.",
                 "The accumulators need a few nights to fill."]
    if p.kind == "solar":
        lines.append(f"Average over a day and a night on {p.planet.capitalize()}; the accumulators need one sunny day to fill.")
        if p.block:
            lines.append("Paste the next copy beside it: they lie on one grid and join, power and robots.")
    bp = to_draftsman_blueprint(v, p.config, "\n".join(lines))
    where = f" {p.planet.capitalize()}" if p.kind == "solar" else ""
    bp.label = f"{p.kind.capitalize()} power{where} {p.planned_mw:g} MW [{v.tile_width}x{v.tile_height}]"
    if p.block or p.kind == "lightning":
        bp.snapping_grid_size = (v.tile_width, v.tile_height)
        bp.absolute_snapping = bool(p.block)
    return bp.to_string()


def start_text(name: str, amount: float) -> str:
    if name == "electricity_mw":
        return f"{amount:g} MW from another plant until it runs by itself"
    if name == "uranium-fuel-cell":
        return f"{amount:g} uranium fuel cells put in by hand if there is no power yet (one per reactor)"
    return f"{amount:g} {name.replace('-', ' ')}"
