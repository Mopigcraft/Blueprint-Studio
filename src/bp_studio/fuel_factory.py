"""Solid fuel from light oil for a steam plant: one blueprint that stands in front of one block of boilers.

    B B B B B B                                                        beacons (if wanted), shifted by one tile: four reach a plant
    o o o o o o  light oil      engines
    C C C C C C                 engines            > > > > > >         what the main belt has no room for
    i i i i i i                 boilers            i i i i i i         into the chests
    > > > > > > > > > > > > > > > > > > > > > > S > [chests] > > > >   to the boilers of the big plant
    i i i i i i                 boilers            i i i i i i         out of the chests, straight onto the main belt
    C C C C C C                 engines            (the same below)
    o o o o o o                 engines
    B B B B B B

Two dangers are met here, both because the factory runs on the plant it feeds:

own power   A few boilers of its own, first on the belt, on a network that is not joined to the rest. A shortage elsewhere
            then does not slow the fuel down. They also have power to spare for the refineries and pumpjacks behind the oil.
stock       Chests filled only with what the boilers leave (splitters with a priority), and emptied into every gap of the
            main belt. Only burner inserters, so the stock also leaves when everything is dark.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Any, Literal, get_args

from pydantic import BaseModel, Field

from bp_studio.catalog import BELTS, MACHINES
from bp_studio.models import BlueprintVariant, StudioConfig
from bp_studio.power_plants import BOILER_MW, BOILER_WATER, FUEL_MJ, E, N, PlantError, S, W, _Ground
from bp_studio.poles import feed_with_poles

FUEL, OIL, PLANT = "solid-fuel", "light-oil", "chemical-plant"
RECIPE = "solid-fuel-from-light-oil"
OIL_EACH, CRAFT_SEC = 10.0, 1.0
Module = Literal["none", "speed-module", "speed-module-2", "speed-module-3", "productivity-module", "productivity-module-2", "productivity-module-3",
                 "efficiency-module", "efficiency-module-2", "efficiency-module-3"]
MODULES: tuple[Module, ...] = get_args(Module)
BeaconModule = Literal["none", "speed-module", "speed-module-2", "speed-module-3"]
BEACON_MODULES: tuple[BeaconModule, ...] = get_args(BeaconModule)
# What one module does: speed, productivity, power (game data 2.1)
EFFECT: dict[str, tuple[float, float, float]] = {
    "none": (0, 0, 0), "speed-module": (0.2, 0, 0.5), "speed-module-2": (0.3, 0, 0.6), "speed-module-3": (0.5, 0, 0.7),
    "productivity-module": (-0.05, 0.04, 0.4), "productivity-module-2": (-0.1, 0.06, 0.6), "productivity-module-3": (-0.15, 0.1, 0.8),
    "efficiency-module": (0, 0, -0.3), "efficiency-module-2": (0, 0, -0.4), "efficiency-module-3": (0, 0, -0.5),
}
SLOTS, BEACON_SLOTS = 3, 2
BEACON_MW, BEACON_SHARE = 0.48, 1.5  # a beacon passes on so much of its modules, divided by the root of how many reach the machine
# A fast plant always has two: one arm leaves gaps in the lane that nothing fills (97% of a full belt in the game)
ARMS = ((2.3, "fast-inserter", 1), (4.6, "fast-inserter", 2), (12.4, "bulk-inserter", 2))  # up to so many a second
ARM_MW = {"fast-inserter": 0.046, "bulk-inserter": 0.132}
BURNER, BURNER_RATE = "burner-inserter", 0.6  # things a second between a chest and a belt
ARMS_SPARE = 1.6
CHEST, CHEST_SLOTS, STACK = "iron-chest", 32, 50
MINUTES = (0, 30)  # of stock
OIL_MW = 0.067  # for one light oil a second: a refinery (420 kW, 9 a second) and its two pumpjacks (90 kW each)
START_FUEL = 10  # put into each boiler of its own by hand
B = 14  # the row of the main belt


@dataclass
class FuelFactory:
    wanted: float  # solid fuel a second that has to leave
    made: float  # what the plants make, their own boilers fed first
    variant: BlueprintVariant
    counts: dict[str, int]
    ports: list[dict[str, Any]]
    uses_mw: float  # plants, beacons and arms
    own_mw: float  # of its own engines; 0: it takes its power from the big plant
    stock: int  # solid fuel in the chests when they are full
    for_oil: bool = False  # its own engines also carry the refineries and pumpjacks of its oil
    first_start: dict[str, float] = field(default_factory=dict)
    copies: int = 1  # one for each block of boilers

    @property
    def config(self) -> StudioConfig:
        return StudioConfig(target_recipe=RECIPE, target_items_per_sec=1.0)

    @property
    def stock_minutes(self) -> float:
        return self.stock / self.wanted / 60

    def summary(self) -> dict[str, Any]:
        v = self.variant
        return {"kind": "fuel", "wanted": round(self.wanted, 4), "made": round(self.made, 4), "width": v.tile_width, "height": v.tile_height, "counts": self.counts,
                "ports": self.ports, "uses_mw": round(self.uses_mw, 3), "own_mw": self.own_mw, "for_oil": self.for_oil, "stock": self.stock,
                "stock_minutes": round(self.stock_minutes, 1), "first_start": self.first_start, "copies": self.copies}


@dataclass
class _Row:
    """The plants on one side of the belt."""

    count: int
    each: list[float]  # solid fuel a second of every plant
    oil: float
    mw: float


def beacons_of(count: int) -> int:
    """One more than plants: the outer plants are reached by three, the others by four."""
    return count + 1 if count else 0


def _row(count: int, module: str, beacon: str, along: int | None = None) -> _Row:
    """`along`: the row of beacons is as long as for this many plants; a shared one can be longer than this row of plants."""
    along = count if along is None else along
    speed, more, power = EFFECT[module]
    b_speed, _, b_power = EFFECT[beacon]
    each, oil, mw = [], 0.0, 0.0
    for k in range(count):
        near = 0 if beacon == "none" else sum(-5 <= 3 * j + 1 - 3 * k <= 5 for j in range(-1, along))
        passed = BEACON_SLOTS * BEACON_SHARE * math.sqrt(near)
        crafts = (1 + SLOTS * speed + passed * b_speed) / CRAFT_SEC
        each.append(crafts * (1 + SLOTS * more))
        oil += crafts * OIL_EACH
        mw += MACHINES[PLANT].power_kw / 1000 * max(0.2, 1 + SLOTS * power + passed * b_power)
    return _Row(count, each, oil, mw)


def _arm(rate: float) -> tuple[str, int]:
    return next((name, n) for most, name, n in ARMS if rate <= most)


@dataclass
class _Plan:
    rows: list[_Row]
    made: float
    uses_mw: float
    boilers: int
    chests: int  # on each side of the belt
    slots: int
    for_oil: bool


def _plan(wanted: float, belt: str, module: str, beacon: str, minutes: float, own_power: bool) -> _Plan:
    """With power for the oil too, if the fuel for it still fits on the belt."""
    for for_oil in (True, False) if own_power else (False,):
        if p := _sized(wanted, belt, module, beacon, minutes, own_power, for_oil):
            return p
    raise PlantError(f"{wanted:g} solid fuel per second, and what the factory burns itself, do not fit on {belt.replace('-', ' ')}: "
                     "take a faster belt, modules that need less power, or no power of its own")


def _sized(wanted: float, belt: str, module: str, beacon: str, minutes: float, own_power: bool, for_oil: bool) -> _Plan | None:
    lane = BELTS[belt].items_per_sec / 2
    for n in range(1, 400):
        rows = [_row(math.ceil(n / 2), module, beacon), _row(n // 2, module, beacon)]
        out = sum(min(lane, sum(r.each)) for r in rows)  # each side fills one lane
        uses = sum(r.mw + sum(ARM_MW[a] * k for a, k in map(_arm, r.each)) for r in rows)
        if beacon != "none":
            uses += sum(BEACON_MW * beacons_of(r.count) for r in rows)
        need, boilers = wanted, 0
        if own_power:
            boilers = math.ceil((uses + sum(r.oil for r in rows) * OIL_MW * for_oil) / BOILER_MW - 1e-9)
            need += boilers * BOILER_MW / FUEL_MJ[FUEL]
        if out >= need - 1e-9:
            chests = math.ceil(wanted * ARMS_SPARE / BURNER_RATE / 2) if minutes else 0
            slots = math.ceil(wanted * 60 * minutes / STACK / (2 * chests)) if chests else 0
            return _Plan(rows, out - (need - wanted), uses, boilers, chests, min(CHEST_SLOTS, slots), for_oil)
        if min(sum(r.each) for r in rows) >= lane:
            break  # both lanes are full: more plants add nothing
    return None


def _plants(g: _Ground, r: _Row, module: str) -> None:
    """The plants above the belt with their arms."""
    for k, rate in enumerate(r.each):
        x = 3 * k
        g.put(PLANT, x, B - 4, N, "primary", recipe=RECIPE, modules={} if module == "none" else {module: SLOTS})
        name, arms = _arm(rate)
        for i in (1,) if arms == 1 else (0, 2):
            g.inserter(name, x + i, B - 1, N)


def _oil_row(g: _Ground, count: int, west: int = -1) -> None:
    """The pipe of light oil above `count` plants, from column `west`."""
    # A plant takes oil at either corner. Two neighbours share the short pipe between them, the rest runs under the ground
    y, end = B - 5, 3 * count - 1
    g.pipe([(x, y) for x in range(west, 1)], OIL)
    if count == 1:
        return
    g.pipe([(1, y)], OIL)
    x = 2
    while x <= end:
        g.pipe([(x, y)] + ([(x + 1, y)] if x + 1 <= end else []), OIL)
        after = x + 6  # the corner of the plant after the next one
        if after > end:
            break
        g.tunnel((x + 2, y), (after - 1, y), OIL)
        x = after


def _beacon_row(g: _Ground, count: int, beacon: str) -> None:
    for j in range(-1, count):
        g.put("beacon", 3 * j + 1, B - 8, N, "beacon", modules={beacon: BEACON_SLOTS})


def _side(g: _Ground, r: _Row, module: str) -> None:
    """The plants above the belt with their oil and arms."""
    _plants(g, r, module)
    _oil_row(g, r.count)


def _own_boilers(g: _Ground, x0: int, boilers: int) -> int:
    """Boilers on both sides of the belt with two engines behind each. Returns the first free column."""
    upper, lower = math.ceil(boilers / 2), boilers // 2

    def half(count: int) -> _Ground:
        h = _Ground()
        for x in range(x0, x0 + 3 * count, 3):
            h.put("boiler", x, 11)
            h.inserter(BURNER, x + 1, 13, S)
            h.put("steam-engine", x, 6)
            h.pipe([(x + 1, 5)], "steam")
            h.put("steam-engine", x, 0)
        return h

    g.add(half(upper))
    east = x0 + 3 * upper
    g.pipe([(east, 12), (east, 0)], "water")
    g.tunnel((east, 1), (east, 11), "water")
    if lower:
        g.add(half(lower).mirrored(2 * B))
        g.pipe([(x, 16) for x in range(x0 + 3 * lower, east + 1)], "water")
        g.tunnel((east, 13), (east, 15), "water")
    g.port("in", "water", "fluid", east, 0, N, boilers * BOILER_WATER)
    return east + 1


def _stock(g: _Ground, x0: int, belt: str, chests: int, slots: int) -> int:
    """Two splitters send to the chests only what the main belt has no room for. Returns the first free column."""
    splitter = BELTS[belt].splitter_name
    for x, dy, keep in ((x0, -1, "right"), (x0 + 1, 1, "left")):
        g.put(splitter, x, B + min(dy, 0), E, "in_belt", splitter={"output_priority": keep})
        # Out of the splitter, away from the main belt, and along the chests; it ends blind there
        for k in range(1, 4):
            g.put(belt, x + 1, B + dy * k, N if dy < 0 else S, "in_belt")
        for i in range(x + 1, x0 + 3 + chests):
            g.put(belt, i, B + 4 * dy, E, "in_belt")
        for i in range(x0 + 3, x0 + 3 + chests):
            g.inserter(BURNER, i, B + 3 * dy, N if dy < 0 else S)
            g.put(CHEST, i, B + 2 * dy, N, "chest", slots=slots)
            g.inserter(BURNER, i, B + dy, N if dy < 0 else S)
    return x0 + 3 + chests


def _check_parts(belt: str, module: str, beacon: str) -> None:
    if belt not in BELTS:
        raise PlantError(f"unknown belt: {belt}; one of {', '.join(BELTS)}")
    if module not in MODULES:
        raise PlantError(f"unknown module: {module}; one of {', '.join(MODULES)}")
    if beacon not in BEACON_MODULES:
        raise PlantError(f"beacons take no {beacon} here; one of {', '.join(BEACON_MODULES)}")


def fuel_factory(wanted: float, belt: str = "transport-belt", module: str = "none", beacon: str = "none", minutes: float = 10.0,
                 own_power: bool = True, copies: int = 1) -> FuelFactory:
    """A factory that lets at least `wanted` solid fuel a second leave."""
    _check_parts(belt, module, beacon)
    if not (math.isfinite(wanted) and 0 < wanted <= BELTS[belt].items_per_sec):
        raise PlantError(f"solid fuel: up to {BELTS[belt].items_per_sec:g} per second on this belt, not {wanted:g}")
    if not (math.isfinite(minutes) and MINUTES[0] <= minutes <= MINUTES[1]):
        raise PlantError(f"stock: from {MINUTES[0]} to {MINUTES[1]} minutes, not {minutes:g}")
    p = _plan(wanted, belt, module, beacon, minutes, own_power)
    g = _Ground()
    for up, r in zip((True, False), p.rows, strict=True):
        if r.count:
            h = _Ground()
            _side(h, r, module)
            if beacon != "none":
                _beacon_row(h, r.count, beacon)
            g.add(h if up else h.mirrored(2 * B))
    low = B + 5 if p.rows[1].count else B
    g.pipe([(-1, y) for y in range(B - 5, low + 1)], OIL)
    g.port("in", OIL, "fluid", -1, B, W, sum(r.oil for r in p.rows) * min(1.0, (wanted + p.boilers * BOILER_MW / FUEL_MJ[FUEL]) / sum(sum(r.each) for r in p.rows)))
    x = max(e.x2 for e in g.things)
    if p.boilers:
        x = _own_boilers(g, x + 1, p.boilers)
    if p.chests:
        x = _stock(g, x, belt, p.chests, p.slots)
    for i in range(x + 1):
        if (i, B) not in g.at:
            g.put(belt, i, B, E, "in_belt")
    g.port("out", FUEL, "item", x, B, E, wanted)
    _power(g)
    return _finished(g, wanted, p, 2 * p.chests * p.slots * STACK, copies)


def _power(g: _Ground) -> None:
    electric = {PLANT, "beacon", "steam-engine", *ARM_MW}
    feed_with_poles(g, [e for e in g.things if e.name in electric])


def _finished(g: _Ground, wanted: float, p: _Plan, stock: int, copies: int) -> FuelFactory:
    x0, y0, x1, y1 = g.box()
    things = [e.model_copy(update={"x": e.x - x0, "y": e.y - y0}) for e in g.things]
    ports = [{**q, "x": q["x"] - x0, "y": q["y"] - y0} for q in g.ports]
    counts: dict[str, int] = {}
    for e in things:
        counts[e.name] = counts.get(e.name, 0) + 1
    v = BlueprintVariant(
        variant_id="power-fuel", path_name="solid fuel", path_tagline="", strategy_tag="power|fuel|none", entities=things,
        tile_width=x1 - x0, tile_height=y1 - y0, occupied_tiles=len(g.at), items_per_sec=round(wanted, 4), power_mw=round(p.uses_mw, 3),
        beacons_avg=0.0, max_belt_load_pct=0.0, raw_inputs_per_sec={q["name"]: q["per_sec"] for q in ports if q["way"] == "in"},
    )
    own = p.boilers * BOILER_MW
    return FuelFactory(wanted, p.made, v, counts, ports, p.uses_mw, round(own, 2), stock, p.for_oil, {FUEL: float(START_FUEL * p.boilers)} if p.boilers else {}, copies)


def for_plant(mw: float, belt: str, row: int = 0, **wishes: Any) -> FuelFactory:
    """The factory for the steam plant of these settings; `copies` of it, one before each block of boilers."""
    from bp_studio.power_plants import steam_block_mw

    boilers = math.ceil(mw / BOILER_MW - 1e-9)
    blocks = math.ceil(boilers * BOILER_MW / steam_block_mw(FUEL, belt, row) - 1e-9)
    return fuel_factory(math.ceil(boilers / blocks) * BOILER_MW / FUEL_MJ[FUEL], belt, copies=blocks, **wishes)


class FuelRequest(BaseModel):
    """What the page and the assistants ask for besides the plant itself."""

    module: Module = "none"
    beacon: BeaconModule = "none"
    minutes: float = 10.0
    own_power: bool = True

    def build(self, mw: float, belt: str, row: int = 0) -> FuelFactory:
        return for_plant(mw, belt, row, **self.model_dump())


MOST_BELTS = 8


class FullBeltsRequest(BaseModel):
    """Whole belts of solid fuel, without a power plant."""

    belt: Literal["transport-belt", "fast-transport-belt", "express-transport-belt", "turbo-transport-belt"] = "transport-belt"
    belts: int = Field(default=1, ge=1, le=MOST_BELTS)
    module: Module = "none"
    beacon: BeaconModule = "none"

    def build(self) -> FuelFactory:
        return full_belts(self.belt, self.belts, self.module, self.beacon)


def full_belts(belt: str, belts: int = 1, module: str = "none", beacon: str = "none") -> FuelFactory:
    """`belts` full belts of solid fuel, one factory above another, with one column of light oil for all.

    Neighbours share what lies between them: the row of oil, or with beacons the row of beacons (each then has its own oil)."""
    _check_parts(belt, module, beacon)
    rate = BELTS[belt].items_per_sec
    a, b = (r.count for r in _plan(rate, belt, module, beacon, 0, False).rows)  # above and below the belt; a >= b
    beacons = beacon != "none"
    period = 14 if beacons else 10  # rows from one belt to the next
    west = -3 if beacons else -1  # the column of oil, left of the beacons
    g, rows = _Ground(), []

    def add(build: Any, dy: int, below: bool = False) -> None:
        h = _Ground()
        build(h)
        g.add(h.mirrored(2 * B) if below else h, 0, dy)

    for k in range(belts):
        dy, last = k * period, k == belts - 1
        # A shared row of beacons is as long as the plants above the next belt need, so those below this one get more
        pair = [_row(a, module, beacon), _row(b, module, beacon, b if last else a)]
        for below, r in enumerate(pair):
            add(lambda h: _plants(h, r, module), dy, bool(below))
        add(lambda h: _oil_row(h, a, west), dy)
        if beacons or last:  # without beacons the next belt's row of oil serves the plants below this one
            add(lambda h: _oil_row(h, b, west), dy, True)
        if beacons:
            add(lambda h: _beacon_row(h, a, beacon), dy)
            if last:
                add(lambda h: _beacon_row(h, b, beacon), dy, True)
        rows += pair
    low = (belts - 1) * period + B + 5
    g.pipe([(west, y) for y in range(B - 5, low + 1)], OIL)
    east = max(e.x2 for e in g.things)
    made = sum(min(BELTS[belt].items_per_sec / 2, sum(r.each)) for r in rows)
    for k in range(belts):
        y = B + k * period
        for i in range(east + 1):
            if (i, y) not in g.at:
                g.put(belt, i, y, E, "in_belt")
        g.port("out", FUEL, "item", east, y, E, rate)
    g.port("in", OIL, "fluid", west, B, W, sum(r.oil for r in rows) * min(1.0, rate * belts / sum(sum(r.each) for r in rows)))
    _power(g)
    uses = sum(r.mw for r in rows) + sum(ARM_MW[x] * n for r in rows for x, n in (_arm(q) for q in r.each)) + BEACON_MW * sum(e.name == "beacon" for e in g.things)
    return _finished(g, rate * belts, _Plan(rows, made, uses, 0, 0, 0, False), 0, 1)


def blueprint_of(f: FuelFactory) -> str:
    from bp_studio import __version__
    from bp_studio.exporter import to_draftsman_blueprint

    v = f.variant
    lines = [f"Blueprint Studio {__version__} (Vanilla Factorio 2.1 + Space Age)", f"{f.wanted:.3g} solid fuel/s | {v.tile_width}x{v.tile_height}"]
    lines += [f"In: {q['name'].replace('-', ' ')} {q['per_sec']:.3g}/s" for q in f.ports if q["way"] == "in"]
    if f.own_mw:
        lines.append(f"Own power {f.own_mw:g} MW: do not join its poles to the main network" + (", only to the refineries and pumpjacks of this oil." if f.for_oil else "."))
        lines.append(f"First start: {START_FUEL} solid fuel or coal into each of its boilers by hand.")
    else:
        lines.append(f"Uses {f.uses_mw:.3g} MW.")
    if f.stock:
        lines.append(f"Chests: {f.stock} solid fuel, about {f.stock_minutes:.0f} min.")
    bp = to_draftsman_blueprint(v, f.config, "\n".join(lines))
    bp.label = f"Solid fuel {f.wanted:.3g}/s [{v.tile_width}x{v.tile_height}]"
    return bp.to_string()
