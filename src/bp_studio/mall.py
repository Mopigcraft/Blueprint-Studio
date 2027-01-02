"""Mall: many products in small amounts, each made by one machine into its own chest, the way people build it.

A long, low strip like the malls people build: a bus of a few belts on top, two items to a belt, and below it columns
of machines, two or more rows high. Between two columns a short branch of one bus belt comes down; a machine takes from
the branches on both sides and puts its product into a chest that stands on the branch east of it. Simple parts many
machines need (gears, pipes, sticks, engines) are made at the start of the strip and put on belts of their own that join
the bus; circuits come on the bus from the player's factory.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
import math
import subprocess
import threading
import time
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from bp_studio import words
from bp_studio.catalog import BELTS, INSERTERS, MACHINES, POLES, RECIPES, get_fluidbox_ports

Source = Literal["belt", "made", "chest"]

CHESTS = ("wooden-chest", "iron-chest", "steel-chest", "passive-provider-chest", "storage-chest", "buffer-chest")
LANES_PER_ITEM = 2  # lanes one item may take: on two belts or both lanes of one
LANE_USE = 1.0  # plan lanes this full; fewer belts matter more than how fast chests fill
MAX_HEADS = 4  # head machines for one made item
MAX_CHAIN = 4  # blocks: machines that hand over one to the next, through their chests
CIRCUITS = {"electronic-circuit", "advanced-circuit", "processing-unit"}  # they come on the bus from the player's factory

# Ready lists to start from; a click adds the list to what is already chosen
PRESETS: dict[str, list[str]] = {
    "early": [
        "transport-belt", "underground-belt", "splitter", "inserter", "long-handed-inserter", "fast-inserter",
        "medium-electric-pole", "pipe", "pipe-to-ground", "assembling-machine-1", "assembling-machine-2",
        "stone-furnace", "electric-mining-drill", "offshore-pump", "boiler", "steam-engine", "lab", "stone-wall",
        "gun-turret", "firearm-magazine", "repair-pack", "radar", "small-lamp", "iron-chest", "steel-chest",
    ],
    "belts": ["transport-belt", "underground-belt", "splitter", "fast-transport-belt", "fast-underground-belt", "fast-splitter",
              "express-transport-belt", "express-underground-belt", "express-splitter"],
    "inserters": ["burner-inserter", "inserter", "long-handed-inserter", "fast-inserter", "bulk-inserter"],
    "chests": ["wooden-chest", "iron-chest", "steel-chest", "storage-tank", "passive-provider-chest", "active-provider-chest",
               "storage-chest", "buffer-chest", "requester-chest"],
    "trains": ["rail", "rail-ramp", "rail-support", "train-stop", "rail-signal", "rail-chain-signal", "locomotive", "cargo-wagon", "fluid-wagon"],
    "power": ["small-electric-pole", "medium-electric-pole", "big-electric-pole", "substation", "power-switch", "boiler", "steam-engine",
              "solar-panel", "accumulator", "steam-turbine", "heat-pipe", "heat-exchanger"],
    "fluids": ["pipe", "pipe-to-ground", "pump", "offshore-pump", "storage-tank", "pumpjack", "chemical-plant", "oil-refinery"],
    "production": ["assembling-machine-1", "assembling-machine-2", "assembling-machine-3", "stone-furnace", "steel-furnace", "electric-furnace",
                   "burner-mining-drill", "electric-mining-drill", "lab", "beacon", "centrifuge"],
    "circuits": ["arithmetic-combinator", "decider-combinator", "selector-combinator", "constant-combinator", "small-lamp",
                 "programmable-speaker", "display-panel", "power-switch"],
    "military": ["stone-wall", "gate", "gun-turret", "laser-turret", "flamethrower-turret", "radar", "firearm-magazine",
                 "piercing-rounds-magazine", "grenade", "land-mine", "repair-pack"],
    # What a rocket and the first platforms ask for. The three parts of the rocket itself are not here: a silo eats a thousand
    # of each, that is work for a production line
    "space": ["cargo-landing-pad", "space-platform-starter-pack", "space-platform-foundation", "cargo-bay", "asteroid-collector", "crusher", "thruster"],
    "robots": ["roboport", "logistic-robot", "construction-robot", "passive-provider-chest", "requester-chest", "storage-chest", "buffer-chest"],
    "modules": ["speed-module", "efficiency-module", "productivity-module", "beacon"],
    # What other planets bring: all of them stations of their own (mall_stations.py), robots carry the ingredients
    "late": ["turbo-transport-belt", "turbo-underground-belt", "turbo-splitter", "big-mining-drill", "concrete", "refined-concrete", "foundation",
             "ice-platform", "lightning-collector", "teslagun", "tesla-ammo", "tesla-turret", "railgun", "railgun-turret", "flamethrower-ammo",
             "fusion-reactor", "fusion-generator"],
}


class MallProduct(BaseModel):
    recipe: str
    slots: int = Field(default=1, ge=1, le=48)  # usable slots of its chest; the rest are closed


MALL_POLES = ("small-electric-pole", "medium-electric-pole")  # 1x1 poles: the layout has no room for bigger ones
MALL_MACHINES = ("assembling-machine-1", "assembling-machine-2", "assembling-machine-3")
MAX_PRODUCTS = 150


class NoAdding(ValueError):
    """Why nothing can be added to a mall; `code` names the sentence the page shows (`why_add_*`)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class Standing(BaseModel):
    """A mall that already stands: new blocks go right against its east edge and go on with its belts (`standing`)."""
    lanes: dict[str, list[str]]  # belt of the blocks (T0, I8, B2...) -> what its north and south lane carry, "" for an empty one
    made: dict[str, list[bool]]  # the same lanes: True where the mall itself puts that part
    top: int = 0  # the row of a block its first row is: unused outer belts are left out
    width: int
    height: int
    poles: list[tuple[int, int]] = Field(default_factory=list)  # near the east edge, x counted from it (-1 is the last column)


class MallRequest(BaseModel):
    products: list[MallProduct] = Field(max_length=MAX_PRODUCTS)
    sources: dict[str, Source] = Field(default_factory=dict)  # the player's choices; the rest is suggested
    belt: str = "transport-belt"
    inserter: str = "inserter"  # long-handed inserters reach the far belt
    machine: str = "assembling-machine-2"
    pole: str = "medium-electric-pole"
    chest: str = "iron-chest"
    fill_minutes: float = Field(default=10.0, ge=1.0, le=120.0)  # how fast an empty chest should fill again
    segment_machines: int = Field(default=16, ge=4, le=40)  # machines per piece of the book
    rows: int = Field(default=3, ge=2, le=4)  # rows of machines: fewer is lower and longer (long strip only)
    # "blocks" (4.14.5): blocks 23 tiles high that work on their own, by theme, as people build (`mall_blocks.py`);
    # "strip": the long strip of 4.13, cut into pieces for the book;
    # "wagon" (1.6): stationary cargo wagons as shared filtered chests (`mall_wagon.py`)
    layout: Literal["blocks", "strip", "wagon"] = "blocks"
    search_sec: float = Field(default=15.0, ge=0.0, le=60.0)  # blocks: how long to look for a narrower layout
    # blocks: the last chest should be full after this many minutes; more machines make parts until the estimate gets
    # there (4.14.8). 0 = the machines the rates ask for, nothing more
    target_minutes: float = Field(default=60.0, ge=0.0, le=600.0)
    # set by the search for the time target (4.14.10): plates may take more lanes, the bus grows by outer belts for them
    bus_grow: bool = False
    lang: str = "en"  # one of words.LANGS; others are English
    add_to: Standing | None = None  # blocks only

    @field_validator("products")
    @classmethod
    def _known_recipes(cls, v: list[MallProduct]) -> list[MallProduct]:
        unknown = [p.recipe for p in v if p.recipe not in RECIPES]
        if unknown:
            raise ValueError(f"unknown recipes: {', '.join(unknown[:5])}")
        return v

    @model_validator(mode="after")
    def _known_gear(self) -> "MallRequest":
        # A name the page does not offer gave a KeyError deep in the layout; a substation (2x2) overlapped chests
        for name, value, allowed in (("belt", self.belt, BELTS), ("inserter", self.inserter, INSERTERS), ("machine", self.machine, MALL_MACHINES),
                                     ("pole", self.pole, MALL_POLES), ("chest", self.chest, CHESTS)):
            if value not in allowed:
                raise ValueError(f"{name} '{value}' is not one of: {', '.join(allowed)}")
        return self


# ---------------------------------------------------------------- sources


def _assembler_can(recipe: str, machine: str, fluids: bool = False) -> bool:
    """`fluids`: also what takes lubricant (a product of the list may; a helper or a part made on the bus may not)."""
    r = RECIPES.get(recipe)
    return bool(r) and not r.spoils and bool(set(r.categories) & set(MACHINES[machine].categories)) and all(
        k == "item" or (fluids and n in ("lubricant",)) for n, _a, k in r.ingredients)


def _maker(item: str, machine: str) -> str | None:
    """The recipe that makes the item in an assembler, if there is a plain one with the same name."""
    return item if item in RECIPES and _assembler_can(item, machine) and RECIPES[item].results[0][0] == item else None


# Fluids the mall brings in (the blocks only): lubricant for express belts comes in a pipe from the east edge (4.14.8)
MALL_FLUIDS = ("lubricant",)


def fluid_of(recipe: str) -> str:
    """The fluid a recipe takes, or ""."""
    return next((n for n, _a, k in RECIPES[recipe].ingredients if k == "fluid"), "")


def problems(req: MallRequest) -> dict[str, str]:
    """Products the mall cannot make, with the reason."""
    from bp_studio.mall_stations import STATIONS, possible

    out = {}
    for p in req.products:
        r = RECIPES.get(p.recipe)
        if p.recipe in STATIONS and req.layout == "blocks":  # a station of its own, fed by robots
            if not possible(p.recipe, req):
                out[p.recipe] = "machine"
            continue
        if r is None:
            out[p.recipe] = "unknown"
        elif any(k != "item" for _n, _a, k in r.results) or any(k != "item" and n not in MALL_FLUIDS for n, _a, k in r.ingredients) \
                or (sum(k != "item" for _n, _a, k in r.ingredients) > 1) or (fluid_of(p.recipe) and req.layout != "blocks"):
            out[p.recipe] = "fluid"
        elif not set(r.categories) & set(MACHINES[req.machine].categories) or r.spoils:
            out[p.recipe] = "machine"
    return out


def block_products(req: MallRequest) -> list[MallProduct]:
    """Products made in the blocks (or the strip): not the ones left out, not the ones with a station of their own."""
    from bp_studio.mall_stations import stations

    out = set(problems(req)) | {p.recipe for p in stations(req)}
    return [p for p in req.products if p.recipe not in out]


def uses(req: MallRequest) -> Counter[str]:
    """In how many products of the list every ingredient is used (stations take everything from robots, so not there)."""
    return Counter(n for p in block_products(req) for n, _a, k in RECIPES[p.recipe].ingredients if k == "item")


def _cheap(item: str, machine: str) -> bool:
    """Quick to make straight from plates (gears, pipes, cable, sticks): one ingredient, at most a second per craft.

    Deeper things (green circuits from cable, belts from gears) would need a lane for every step, so people bring
    them on a belt instead."""
    recipe = _maker(item, machine)
    if recipe is None:
        return False
    r = RECIPES[recipe]
    return len(r.ingredients) == 1 and r.energy_required <= 1.0 and _maker(r.ingredients[0][0], machine) is None


def _simple(item: str, machine: str) -> bool:
    """Simple enough to make at the start of the mall: from plates and cheap parts only (belts, engines). Circuits not."""
    recipe = _maker(item, machine)
    if recipe is None or item in CIRCUITS:
        return False
    r = RECIPES[recipe]
    return len(r.ingredients) <= 3 and r.energy_required <= 10.0 and all(
        _maker(n, machine) is None or _cheap(n, machine) for n, _a, _k in r.ingredients)


def suggest(req: MallRequest) -> dict[str, tuple[Source, str]]:
    """Where every ingredient should come from, with the reason, before the player's own choices."""
    count = uses(req)
    products = {p.recipe for p in block_products(req)}
    out: dict[str, tuple[Source, str]] = {}
    for item, n in count.items():
        # A lane of the bus is worth it from three products on: rarer things come from a chest, a belt costs a row
        if _maker(item, req.machine) is None:  # plates, bricks, wood: made elsewhere
            out[item] = ("belt", "raw_many") if n >= 3 else ("chest", "raw_few")
        elif (_cheap(item, req.machine) or _simple(item, req.machine)) and (n >= (2 if _cheap(item, req.machine) else 3) or item not in products):
            many = n >= 2 if _cheap(item, req.machine) else n >= 3
            out[item] = ("made", "cheap_many") if many else ("chest", "cheap_once")
        elif item in products:
            # made in the mall anyway (the fast belt for the express belt): taken from the chest of its machine (4.14.9)
            out[item] = ("made", "own_product")
        else:
            out[item] = ("belt", "common") if n >= 3 else ("chest", "rare")
    return out


def _chained(item: str, req: MallRequest, products: set[str]) -> bool:
    """A product of the list that "made in the mall" takes from its own machine's chest, not from a lane of the bus: all
    but the cheap or simple parts many products need (yellow belts for the underground belts and splitters keep a lane)."""
    simple = _cheap(item, req.machine) or _simple(item, req.machine)
    return item in products and not (simple and uses(req)[item] >= (2 if _cheap(item, req.machine) else 3))


def sources(req: MallRequest, as_chosen: bool = False) -> dict[str, Source]:
    """Suggestion with the player's choices on top. Ingredients of what is made on the spine come on belts too.

    "Made in the mall" for a product of the list (not a cheap part like gears) means: from the chest of the machine that
    makes it, the next machine taking from it as people chain tiers; internally that is the chest way. `as_chosen` keeps
    the player's word for the table of ingredients."""
    src = {i: s for i, (s, _why) in suggest(req).items()}
    src.update({i: s for i, s in req.sources.items() if i in src})
    products = {p.recipe for p in block_products(req)}
    for i, s in src.items():
        if s == "made" and i in products and _chained(i, req, products) and not as_chosen:
            src[i] = "chest"
    # a product of the list made in the mall needs nothing on the bus: its own machine takes care of its ingredients
    queue = [i for i, s in src.items() if s == "made" and not (i in products and _chained(i, req, products))]
    while queue:
        item = queue.pop()
        recipe = _maker(item, req.machine)
        if recipe is None:  # cannot be made here: it comes on a belt
            src[item] = "belt"
            continue
        for n, _a, _k in RECIPES[recipe].ingredients:
            if n not in src or src[n] == "chest":
                src[n] = "made" if _cheap(n, req.machine) or _simple(n, req.machine) else "belt"
                if src[n] == "made":
                    queue.append(n)
    return src


# ---------------------------------------------------------------- what every machine needs


def _crafts_per_sec(recipe: str, machine: str) -> float:
    return MACHINES[machine].crafting_speed / RECIPES[recipe].energy_required


def _stack(item: str) -> int:
    try:
        from draftsman.data import items

        return int(items.raw[item].get("stack_size", 50))
    except (ImportError, KeyError):
        return 50


@dataclass
class Unit:
    """One machine of the mall."""

    key: int
    recipe: str
    kind: str  # "product" into its chest, "head" onto a belt of the bus, "helper" into a chest for the machine east of it
    lanes: frozenset[str]  # what it takes from the belts beside it
    asks: frozenset[str] = frozenset()  # what comes from a requester chest west of it
    west: int | None = None  # the machine west of it whose chest it takes from
    east: int | None = None  # the machine east of it that takes from its chest
    product: MallProduct | None = None
    item: str = ""  # what a head puts on its belt
    capacity: int = 0  # crafts until its chest is full
    needs: dict[str, float] = field(default_factory=dict)  # items per second it takes from the belts
    fluid: str = ""  # a fluid it takes from the pipe of the fluid block (lubricant)


@dataclass
class BusBelt:
    """One belt of the bus. Made lanes get their items where the head machines send them up; a belt of made items alone
    starts there."""

    lanes: tuple[str, str]  # north lane, south lane ("" = empty)
    made: tuple[bool, bool] = (False, False)

    @property
    def has_made(self) -> bool:
        return any(self.made)

    @property
    def items(self) -> frozenset[str]:
        return frozenset(i for i in self.lanes if i)


@dataclass
class Plan:
    units: list[Unit]
    belts: list[BusBelt]
    src: dict[str, Source]
    demand: dict[str, float]
    notes: list[str]  # items moved to a requester chest because no two belts bring them together
    slower: float  # how much longer than planned empty chests take to fill (a lane asked for more than it carries)


def _design_rate(p: MallProduct, req: MallRequest) -> float:
    """Crafts per second: an empty chest fills in `fill_minutes`, never faster than the machine."""
    r = RECIPES[p.recipe]
    crafts = p.slots * _stack(r.results[0][0]) / r.results[0][1]
    return min(_crafts_per_sec(p.recipe, req.machine), crafts / (req.fill_minutes * 60.0))


TIER_WORDS = ("fast-", "express-", "turbo-", "bulk-", "stack-")


def _family(name: str) -> str:
    """The family of a building without its tier: "fast-transport-belt" -> "transport-belt", "assembling-machine-2" ->
    "assembling-machine", "bulk-inserter" -> "inserter"."""
    for w in TIER_WORDS:
        if name.startswith(w):
            name = name[len(w):]
    return name.rstrip("-0123456789") or name


def _units(req: MallRequest, src: dict[str, Source]) -> tuple[list[Unit], dict[str, float]]:
    """Products, the helpers next to them and the head machines of what is made on the bus, with the demand of every
    item that comes on a belt."""
    products = block_products(req)
    units: list[Unit] = []
    rate: dict[int, float] = {}
    for p in products:
        r = RECIPES[p.recipe]
        units.append(Unit(len(units), p.recipe, "product", frozenset(), product=p,
                          capacity=math.ceil(p.slots * _stack(r.results[0][0]) / r.results[0][1])))
        rate[units[-1].key] = _design_rate(p, req)
    # What comes from a chest: the chest of the machine west of it, a product of the list or a helper, as people do
    # (the assembler 1 maker next to the assembler 2 maker, cable into the lamp maker), else a requester chest.
    # A machine takes from one neighbour only. The next tier of a family takes the one before from its neighbour and
    # whatever else it needs from a requester chest (blocks only); any other machine with two such items gets a
    # requester chest for both
    # A product's chest feeds one machine: the next tier of the same family first (yellow belt -> fast belt -> express
    # belt, inserter -> fast -> bulk, assembler 1 -> 2 -> 3), so families stand together and no helper makes again
    # what the list makes anyway (4.14.7)
    def chest_of(u: Unit) -> list[str]:
        return [n for n, _a, k in RECIPES[u.recipe].ingredients if k == "item" and src.get(n) not in ("belt", "made")]

    by_recipe = {v.recipe: v for v in units if v.kind == "product"}

    def tier_of(u: Unit) -> str | None:
        """The tier below in the list that comes from a chest (assembler 2 for the assembler 3 maker). The blocks only:
        the strip keeps its order, its columns are planned around it."""
        if req.layout != "blocks":
            return None
        return next((n for n in chest_of(u) if n in by_recipe and _family(n) == _family(u.recipe)), None)

    upgrades = [u for u in units if tier_of(u)]
    # a tier that leads on to the next one goes first (fast inserter before long inserter: bulk inserter follows it)
    leads = {u.recipe for u in upgrades if any(tier_of(v) == u.recipe for v in upgrades)}

    def reaches(u: Unit) -> int:
        """Machines in the chain from u on: a block holds `MAX_CHAIN` side by side."""
        n = 1
        while u.east is not None:
            u, n = units[u.east], n + 1
        return n

    for u in sorted(units, key=lambda v: (v not in upgrades, v.recipe not in leads)):
        ings = [n for n, _a, k in RECIPES[u.recipe].ingredients if k == "item"]
        u.fluid = fluid_of(u.recipe)
        u.lanes = frozenset(n for n in ings if src.get(n) in ("belt", "made"))
        chest = [n for n in ings if n not in u.lanes]
        below = tier_of(u)
        if below is not None and by_recipe[below].east is None:
            prov = by_recipe[below]
            prov.east, u.west = u.key, prov.key
            u.asks = frozenset(chest) - {below}
            continue
        maker = _maker(chest[0], req.machine) if len(chest) == 1 else None
        if req.layout == "blocks" and reaches(u) >= MAX_CHAIN:
            maker = None  # a helper or provider here would cut the chain of tiers it already stands in
        prov = next((v for v in units if v.kind == "product" and v.recipe == maker and v.east is None and v.key != u.key), None)
        if prov is not None or maker is not None and all(src.get(m) in ("belt", "made") for m, _b, _k in RECIPES[maker].ingredients):
            if prov is None:
                prov = Unit(len(units), maker, "helper", frozenset(m for m, _b, _k in RECIPES[maker].ingredients), capacity=1)
                units.append(prov)
                rate[prov.key] = 0.0
            prov.east, u.west = u.key, prov.key
        else:
            u.asks = frozenset(chest)
    # Helpers run as fast as the product they feed
    for u in units:
        if u.kind == "helper" and u.east is not None:
            consumer = units[u.east]
            a = next(a for n, a, _k in RECIPES[consumer.recipe].ingredients if _maker(n, req.machine) == u.recipe)
            rate[u.key] = rate[consumer.key] * a / RECIPES[u.recipe].results[0][1]
    demand: Counter[str] = Counter()
    for u in units:
        for n, a, _k in RECIPES[u.recipe].ingredients:
            if n in u.lanes:
                demand[n] += a * rate[u.key]
                u.needs[n] = a * rate[u.key]
    # Made items need head machines; an item is sized once nothing still unsized needs it (belts need gears)
    sized: set[str] = set()
    while True:
        todo = [i for i in demand if src.get(i) == "made" and i not in sized and demand[i] > 0]
        if not todo:
            break
        free = [i for i in todo if not any(i in {n for n, _a, _k in RECIPES[_maker(j, req.machine) or j].ingredients} for j in todo if j != i)]
        item = sorted(free or todo)[0]
        sized.add(item)
        recipe = RECIPES[_maker(item, req.machine) or item]
        made = recipe.results[0][1]
        per_machine = _crafts_per_sec(recipe.name, req.machine) * made
        heads = max(1, min(req.rows, MAX_HEADS, math.ceil(demand[item] / per_machine)))
        for _h in range(heads):
            units.append(Unit(len(units), recipe.name, "head", frozenset(n for n, _a, _k in recipe.ingredients), item=item,
                              needs={n: a * demand[item] / made / heads for n, _a2, _k in recipe.ingredients for a in [_a2]}))
        for n, a, _k in recipe.ingredients:
            demand[n] += a * demand[item] / made
    return units, dict(demand)


def _lane_count(demand: dict[str, float], req: MallRequest) -> dict[str, int]:
    lane = BELTS[req.belt].items_per_sec / 2.0
    return {i: max(1, min(LANES_PER_ITEM, math.ceil(d / (lane * LANE_USE) - 1e-9))) for i, d in demand.items() if d > 0}


# ---------------------------------------------------------------- the strip
#
# From north to south: the bus (raw belts from the west edge, then the made belts, each starting where its head machines
# put their items on it), one free row, then `rows` rows of machines. Between two columns of machines is a gap of three
# tiles: inserter, belt, inserter. The belt of a gap is a branch of one bus belt (a splitter, then down) or, next to head
# machines, a belt that takes their items up to the bus. A machine takes from the belts on both sides and puts its product
# into a chest in the belt column east of it; the belt passes under the chest. The machine east of a chest may take from
# it (helpers, the assembler 1 for the assembler 2), or from a requester chest standing there instead.

GAP0 = 3  # belt column of the first gap: the splitter of a branch stands one tile west of it, the bus dives from two west


Gap = tuple[str, int, int]  # ("feed", belt, second belt or -1), ("ret", belt that gets made items, -1) or ("none", -1, -1)
WIDE = 0.25  # a gap with two belts costs a tile: about a quarter of a column


@dataclass
class _State:
    gaps: list[Gap]
    cols: list[list[int | None]]
    left: frozenset[int]
    built: dict[int, int]  # belt -> the gap where its made items come up
    pending: list[tuple[int, int | None]]  # machines the next column must take: (unit, row or None = lowest free row)
    score: float = 0.0
    units: list[Unit] | None = None  # the machines this walk placed (heads added for made items on two lanes)


class _Walk:
    """Columns from west to east, a few candidates kept at every step (beam search)."""

    def __init__(self, units: list[Unit], belts: list[BusBelt], rows: int, beam: int = 10, wide: bool = True):
        self.u, self.b, self.R, self.beam, self.wide = list(units), belts, rows, beam, wide
        # Heads of a belt's south lane stand west of its gap, of its north lane east of it. A made item on two lanes
        # shares its head machines between them, one more machine when there are fewer machines than lanes
        self.heads: dict[int, tuple[list[int], list[int]]] = {k: ([], []) for k, b in enumerate(belts) if b.has_made}
        lanes_of: dict[str, list[tuple[int, int]]] = {}
        for k, b in enumerate(belts):
            for side, (i, m) in enumerate(zip(b.lanes, b.made)):
                if i and m:
                    lanes_of.setdefault(i, []).append((k, side))
        for item, lanes in lanes_of.items():
            hs = [u.key for u in self.u if u.kind == "head" and u.item == item]
            while hs and len(hs) < len(lanes):
                t = self.u[hs[0]]
                self.u.append(Unit(len(self.u), t.recipe, "head", t.lanes, item=item, needs=dict(t.needs)))
                hs.append(len(self.u) - 1)
            for j, h in enumerate(hs):
                k, side = lanes[j % len(lanes)]
                self.heads[k][0 if side == 1 else 1].append(h)
        self.flex = {u.key: self._flex(u) for u in self.u}

    def _flex(self, u: Unit) -> int:
        """In how many pairs of belts the machine finds everything (fewer: place it first)."""
        n = 0
        for a in range(len(self.b)):
            for c in range(a, len(self.b)):
                if u.lanes <= self.b[a].items | self.b[c].items:
                    n += 1
        return n

    def belt_items(self, k: int, built: dict[int, int], g: int) -> frozenset[str]:
        """What a branch of belt k at gap g brings: raw lanes always, made lanes east of where they come up."""
        b = self.b[k]
        ready = built.get(k, 10**9) < g
        return frozenset(i for i, m in zip(b.lanes, b.made) if i and (ready or not m))

    def items(self, gap: Gap, row: int, west: list[int | None] | None, east: list[int | None] | None,
              built: dict[int, int], g: int) -> frozenset[str]:
        kind, k, k2 = gap
        if kind == "feed":
            return self.belt_items(k, built, g) | (self.belt_items(k2, built, g) if k2 >= 0 else frozenset())
        if kind == "ret":
            out = set()
            north, south = self.b[k].lanes
            for col, item in ((west, south), (east, north)):
                if col is None or not item:
                    continue
                if any(col[r] is not None and self.u[col[r]].kind == "head" and self.u[col[r]].item == item for r in range(row, self.R)):
                    out.add(item)
            return frozenset(out)
        return frozenset()

    def available(self, built: dict[int, int], g: int) -> list[int]:
        return [k for k in range(len(self.b)) if self.belt_items(k, built, g)]

    def fill(self, state: _State, gr: Gap) -> _State | None:
        c = len(state.cols)
        gl = state.gaps[c]
        R = self.R
        prev = state.cols[c - 1] if c > 0 else [None] * R
        slots: list[int | None] = [None] * R
        for key, row in state.pending:
            if row is None:
                row = next((r for r in range(R - 1, -1, -1) if slots[r] is None), None)
                if row is None:
                    return None
            if slots[row] is not None:
                return None
            slots[row] = key
        if gr[0] == "ret":
            for key in self.heads[gr[1]][0]:
                row = next((r for r in range(R - 1, -1, -1) if slots[r] is None), None)
                if row is None:
                    return None
                slots[row] = key
        built = state.built
        after = {**built, **({gr[1]: c + 1} if gr[0] == "ret" else {})}
        next_avail = self.available(after, c + 2)

        def left_items(r: int) -> frozenset[str]:
            return self.items(gl, r, prev, slots, built, c)

        def right_items(r: int) -> frozenset[str]:
            return self.items(gr, r, slots, None, built, c + 1)

        def ok(u: Unit, r: int) -> bool:
            if not u.lanes <= left_items(r) | right_items(r):
                return False
            if u.asks and prev[r] is not None and self.u[prev[r]].kind != "head":
                return False
            if u.west is not None and prev[r] != u.west:
                return False
            if u.east is not None:  # its consumer stands east of it in the next column
                v = self.u[u.east]
                rest = v.lanes - right_items(r)
                if rest and not any(rest <= self.belt_items(k, after, c + 2) for k in next_avail):
                    return False
            return True

        if not all(ok(self.u[s], r) for r, s in enumerate(slots) if s is not None):
            return None
        placed = {s for s in slots if s is not None}
        lone_l, lone_r = left_items(0), right_items(0)
        here = lone_l | lone_r
        cands = [self.u[k] for k in state.left if k not in placed and self.u[k].kind != "head" and self.u[k].west is None and self.u[k].lanes <= here]
        cands.sort(key=lambda u: (u.lanes <= lone_l or u.lanes <= lone_r, self.flex[u.key], u.east is not None, u.key))
        for r in range(R):
            if slots[r] is not None:
                continue
            for u in cands:
                if u.key not in placed and ok(u, r):
                    slots[r] = u.key
                    placed.add(u.key)
                    break
        pending: list[tuple[int, int | None]] = []
        if gr[0] == "ret":
            pending += [(k, None) for k in self.heads[gr[1]][1]]
        for r, s in enumerate(slots):
            if s is not None and self.u[s].east is not None:
                pending.append((self.u[s].east, r))
        heads_done = sum(1 for k in placed if self.u[k].kind == "head")
        new = _State(state.gaps + [gr], state.cols + [slots], state.left - placed, after, pending)
        new.score = state.score + len(placed) + 3.0 * heads_done + 0.01 * sum(self.flex[k] for k in placed) - WIDE * (gr[2] >= 0)
        return new

    def options(self, state: _State) -> list[Gap]:
        g = len(state.cols) + 1
        avail = self.available(state.built, g)
        out: list[Gap] = [("feed", k, -1) for k in avail]
        out += [("ret", k, -1) for k in self.heads if k not in state.built]
        out.append(("none", -1, -1))
        # Two belts in one gap where a machine needs both of them (a long inserter reaches the far one)
        if not self.wide:
            return out
        c = len(state.cols)
        prev = state.cols[c - 1] if c > 0 else [None] * self.R
        here = self.items(state.gaps[c], 0, prev, None, state.built, c)
        have = {k: self.belt_items(k, state.built, g) for k in avail}
        wants: Counter[tuple[int, int]] = Counter()
        todo = [self.u[k] for k in state.left if self.u[k].kind != "head" and self.u[k].west is None]
        for a in avail:
            for b in avail:
                if a < b and not (have[a] <= have[b] or have[b] <= have[a]):
                    both = have[a] | have[b] | here
                    n = sum(1 for u in todo if u.lanes <= both and not u.lanes <= have[a] | here and not u.lanes <= have[b] | here)
                    if n:
                        wants[(a, b)] = n
        out += [("feed", a, b) for (a, b), _n in wants.most_common(6)]
        return out

    def run(self) -> _State | None:
        found = self._run()
        if found is not None:
            found.units = self.u
        return found

    def _run(self) -> _State | None:
        everyone = frozenset(u.key for u in self.u)
        states = [_State([("feed", k, -1)], [], everyone, {}, []) for k in self.available({}, 0)]
        states.append(_State([("none", -1, -1)], [], everyone, {}, []))
        best_partial = None
        for _step in range(2 * len(self.u) + 8):
            nxt: dict[Any, _State] = {}
            for s in states:
                for gr in self.options(s):
                    t = self.fill(s, gr)
                    if t is None:
                        continue
                    if not t.left and not t.pending:
                        return t
                    sig = (t.left, tuple(t.pending), t.gaps[-1], tuple(sorted(t.built)))
                    if sig not in nxt or nxt[sig].score < t.score:
                        nxt[sig] = t
            if not nxt:
                break
            states = sorted(nxt.values(), key=lambda s: -s.score)[: self.beam]
            if best_partial is None or len(states[0].left) < len(best_partial.left):
                best_partial = states[0]
            if all(len(s.cols) >= 3 and s.cols[-1] == [None] * self.R and s.cols[-2] == [None] * self.R for s in states):
                break  # nothing more fits anywhere
        return best_partial


def _norm(a: str, b: str, made: set[str]) -> BusBelt:
    """Two lanes on one belt. A made item rides the south lane next to a raw one: it comes up from the south and joins
    the belt from the side, which fills the south lane."""
    if a in made and b and b not in made:
        a, b = b, a
    return BusBelt((a, b), (a in made, b in made))


def _pair_lanes(units: list[Unit], counts: dict[str, int], made: list[str]) -> list[BusBelt]:
    """Every lane on a belt with the lane machines most often need together. An item on two lanes goes on two belts,
    next to two different partners (iron with gears, iron with circuits), as people do."""
    copies = Counter({i: n for i, n in counts.items() if i not in made})
    copies.update({i: 1 for i in made})
    together: Counter[tuple[str, str]] = Counter()
    for u in units:
        lane = sorted(u.lanes & set(copies))
        for a in range(len(lane)):
            for b in range(a + 1, len(lane)):
                together[(lane[a], lane[b])] += 1
    belts: list[BusBelt] = []
    ms = set(made)
    for (a, b), _n in sorted(together.items(), key=lambda x: (-x[1], x[0])):
        if copies[a] and copies[b]:
            belts.append(_norm(a, b, ms))
            copies[a] -= 1
            copies[b] -= 1
    rest = sorted(i for i, n in copies.items() for _ in range(n))
    for k in range(0, len(rest), 2):
        belts.append(_norm(rest[k], rest[k + 1] if k + 1 < len(rest) else "", ms))
    return belts


def _lane_loads(units: list[Unit], belts: list[BusBelt], state: _State, rows: int) -> dict[tuple[int, str], float]:
    """Items per second every lane of every bus belt brings, per lane (an item on both lanes of a belt counts half)."""
    walk = _Walk(units, belts, rows)
    loads: Counter[tuple[int, str]] = Counter()
    for c, slots in enumerate(state.cols):
        gl, gr = state.gaps[c], state.gaps[c + 1]
        prev = state.cols[c - 1] if c > 0 else [None] * rows
        for r, key in enumerate(slots):
            if key is None:
                continue
            u = units[key]
            left = walk.items(gl, r, prev, slots, state.built, c)
            right = walk.items(gr, r, slots, None, state.built, c + 1)
            need = set(u.lanes)
            take_left = need & left if need and (need <= left or not need <= right) else set()
            for gap, items in ((gl, take_left), (gr, need - take_left)):
                if gap[0] == "feed":
                    for i in items:
                        k = next(b for b in (gap[1], gap[2]) if b >= 0 and i in belts[b].items)
                        loads[(k, i)] += u.needs.get(i, 0.0) / max(1, belts[k].lanes.count(i))
    return dict(loads)


def _overloaded(units: list[Unit], belts: list[BusBelt], state: _State, rows: int, lane: float) -> set[str]:
    return {i for (_b, i), v in _lane_loads(units, belts, state, rows).items() if v > lane}


def _cost(state: _State | None) -> float:
    if state is None:
        return 1e9
    return len(state.cols) + 100.0 * (len(state.left) + len(state.pending))


def plan(req: MallRequest, tries: int = 80, near: bool = False) -> tuple[Plan, _State | None]:
    """Units, the bus and the best walk found. A made item whose head machines find no place comes on the bus
    instead (an engine and the belts both want the only lane of gears). `near`: gaps as for poles of a short reach."""
    src = sources(req)
    for _round in range(3):
        p, best = _plan_with(req, src, tries, last=False, near=near)
        stuck = sorted({p.units[k].item for k in (best.left if best else ()) if p.units[k].kind == "head"})
        if not stuck:
            break
        src = dict(src)
        for m in stuck:
            src[m] = "belt"
    return _plan_with(req, src, tries, last=True, near=near)


def _plan_with(req: MallRequest, src: dict[str, Source], tries: int, last: bool, near: bool = False) -> tuple[Plan, _State | None]:
    """Units, the bus and the best walk found for these sources: lanes swapped between belts while the strip gets shorter."""
    import random

    units, demand = _units(req, src)
    made_items = sorted({u.item for u in units if u.kind == "head"})
    counts = _lane_count({i: d for i, d in demand.items() if src.get(i) == "belt"}, req)
    lane = BELTS[req.belt].items_per_sec / 2.0
    ms = set(made_items)
    notes: list[str] = []

    # Small poles do not reach the inserters of a gap with two belts: then a missing pair of belts costs a belt more
    wide = POLES[req.pole].supply_area_size >= 7 and not near

    def walk(bs: list[BusBelt]) -> _State | None:
        return _Walk(units, bs, req.rows, wide=wide).run()

    def swapped(bs: list[BusBelt], a: int, sa: int, b: int, sb: int) -> list[BusBelt] | None:
        la, lb = list(bs[a].lanes), list(bs[b].lanes)
        la[sa], lb[sb] = lb[sb], la[sa]
        if not (la[0] or la[1]) or not (lb[0] or lb[1]) or la == list(bs[a].lanes):
            return None
        out = list(bs)
        out[a], out[b] = _norm(la[0], la[1], ms), _norm(lb[0], lb[1], ms)
        return out

    def lost(bs: list[BusBelt]) -> int:
        """Machines that find their belt items on no two belts (they need a gap with two belts, which costs a tile).
        A head machine has its own belt on one side, so the other side must bring everything; east of its belt it may
        also take what the heads west of it put there."""
        sets = [b.items for b in bs]
        pairs = {x | y for x in sets for y in sets}
        n = 0
        for u in units:
            if u.kind != "head":
                n += not any(u.lanes <= q for q in pairs)
                continue
            owns = [b for b in bs if any(i == u.item and m for i, m in zip(b.lanes, b.made))]
            if not owns:
                n += 1
                continue
            for own in owns:
                extra = {own.lanes[1]} if own.lanes[0] == u.item and own.made[1] else set()
                if not any(u.lanes <= q | extra for q in pairs):  # its feed side may hold two belts
                    n += 1
                    break
        return n

    def attempt(counts: dict[str, int]) -> tuple[list[BusBelt], _State | None]:
        belts = _pair_lanes(units, counts, made_items)
        # First every machine finds what it needs on two belts: lanes swapped, a free lane given a second copy of a raw
        # item, and when that is not enough one more belt (cheaper than a requester chest, which early games do not have)
        raw_items = sorted(i for i in counts if i not in ms) + sorted(ms)  # a free lane may take a second copy

        def climb(bs: list[BusBelt]) -> tuple[list[BusBelt], int]:
            score = lost(bs)
            while score:
                found = None
                for a in range(len(bs)):
                    for sa in range(2):
                        moves = [swapped(bs, a, sa, b, sb) for b in range(a + 1, len(bs)) for sb in range(2)]
                        if sa == 0 and all(bs[a].made) and bs[a].lanes[1]:  # two made items: which side gets which
                            moves.append(bs[:a] + [BusBelt((bs[a].lanes[1], bs[a].lanes[0]), (True, True))] + bs[a + 1:])
                        if sa == 0 and bs[a].lanes == ("", ""):  # a new belt: both lanes at once
                            moves += [bs[:a] + [_norm(i, j, ms)] + bs[a + 1:] for i in raw_items for j in raw_items if i <= j]
                        elif not bs[a].lanes[sa]:
                            for i in raw_items:
                                other = bs[a].lanes[1 - sa]
                                lanes = (i, other) if sa == 0 else (other, i)
                                moves.append(bs[:a] + [_norm(lanes[0], lanes[1], ms)] + bs[a + 1:])
                        for t in moves:
                            if t is not None and (n := lost(t)) < score:
                                found, score = t, n
                if found is None:
                    break
                bs = found
            return bs, score

        belts, score = climb(belts)
        for _extra in range(0 if wide else 2):
            if not score:
                break
            more, n = climb(belts + [BusBelt(("", ""))])
            more = [b for b in more if b.lanes != ("", "")]
            if n < score:
                belts, score = more, n
        # Then shorter strips
        best = walk(belts)
        rng = random.Random(7)
        for _t in range(tries if len(belts) >= 2 else 0):
            a, b = rng.sample(range(len(belts)), 2)
            trial = swapped(belts, a, rng.randrange(2), b, rng.randrange(2))
            if trial is None or lost(trial) > score:
                continue
            got = walk(trial)
            if _cost(got) < _cost(best):
                best, belts = got, trial
        return belts, best

    # Lanes asked for more than they carry (the machines on one lane are never spread evenly) get one more copy
    for _round in range(4):
        belts, best = attempt(counts)
        over = _overloaded(best.units or units, belts, best, req.rows, lane) if best is not None else set()
        over = {i for i in over if counts.get(i, 0) < LANES_PER_ITEM and src.get(i) == "belt"}
        if not over:
            break
        for i in over:
            counts[i] += 1
    loads = _lane_loads(best.units or units, belts, best, req.rows) if best is not None else {}
    slower = max([v / lane for v in loads.values()] + [1.0])
    # A machine that still finds no place: its least used belt items come from a requester chest instead
    if last and best is not None and best.left:
        count = uses(req)
        for k in sorted(best.left):
            u = (best.units or units)[k]
            if u.kind != "product" or u.west is not None:
                continue
            while u.lanes and not any(u.lanes <= belts[a].items | belts[c].items for a in range(len(belts)) for c in range(a, len(belts))):
                item = sorted(u.lanes - ms, key=lambda i: (count[i], i))[:1] or sorted(u.lanes)[:1]
                u.lanes = u.lanes - set(item)
                u.asks = u.asks | set(item)
                notes += item
        best = walk(belts)
    return Plan(best.units if best is not None and best.units else units, belts, src, demand, sorted(set(notes)), slower), best


# ---------------------------------------------------------------- building it

NORTH, EAST, SOUTH, WEST = 0, 4, 8, 12


@dataclass
class Placed:
    name: str
    x: float  # centre
    y: float
    direction: int | None = None
    extra: dict[str, Any] = field(default_factory=dict)
    col: int = 0  # the machine column it belongs to, for the pieces of the book


def _requests(recipe: str, asks: frozenset[str]) -> list[dict[str, Any]]:
    """Enough for ten crafts, at least a stack's worth."""
    out = []
    for k, (n, a, _k) in enumerate(i for i in RECIPES[recipe].ingredients if i[0] in asks):
        out.append({"index": k + 1, "name": n, "quality": "normal", "comparator": "=", "count": int(max(a * 10, min(_stack(n), a * 20)))})
    return out


def _row_order(order: list[int], doubles: list[tuple[int, int]]) -> list[int]:
    """Bus rows in the preferred order, moved as little as needed so the two belts of every double gap are two rows or
    more apart (the splitter of the upper one needs the row under it)."""
    import random

    def bad(o: list[int]) -> int:
        pos = {k: y for y, k in enumerate(o)}
        return sum(1 for a, b in doubles if abs(pos[a] - pos[b]) < 2)

    best = list(order)
    if not bad(best):
        return best
    rng = random.Random(3)
    for _t in range(3000):
        o = list(best)
        i, j = rng.sample(range(len(o)), 2)
        o[i], o[j] = o[j], o[i]
        if bad(o) <= bad(best):
            best = o
            if not bad(best):
                break
    return best


def lay_out(p: Plan, state: _State, req: MallRequest) -> dict[str, Any]:
    """Entities of the whole strip, the bus rows and what stands where."""
    spec = BELTS[req.belt]
    belt, ug, spl = req.belt, spec.underground_name, spec.splitter_name
    R = req.rows
    C = len(state.cols)
    gaps = state.gaps
    walk = _Walk(p.units, p.belts, R)
    built = state.built
    # Where every gap stands: inserter, one or two belts, inserter; then three columns of machines
    gx: list[int] = [GAP0]
    for g in range(C):
        gx.append(gx[g] + (4 if gaps[g][2] >= 0 else 3) + 3)

    def ins_l(g: int) -> int:
        return gx[g] - 1

    def ins_r(g: int) -> int:
        return gx[g] + (2 if gaps[g][2] >= 0 else 1)

    def colof_x(x: int) -> int:
        return max(0, min(C - 1, max((c for c in range(C + 1) if gx[c] - 2 <= x), default=0)))

    def colof(g: int) -> int:
        return max(0, min(C - 1, g))

    # Bus rows: belts with a raw lane come in from the west edge, belts of made items alone start where they come up
    used = sorted({k for kind, k, k2 in gaps if kind != "none"} | {k2 for _kind, _k, k2 in gaps if k2 >= 0})
    first = {k: min(g for g, (_kind, b, b2) in enumerate(gaps) if k in (b, b2)) for k in used}
    curve = {k: not any(i and not m for i, m in zip(p.belts[k].lanes, p.belts[k].made)) for k in used}
    order = _row_order(sorted(used, key=lambda k: (curve[k], first[k], k)), [(k, k2) for kind, k, k2 in gaps if k2 >= 0])
    row_of: dict[int, int] = {}
    close = {frozenset((k, k2)) for kind, k, k2 in gaps if k2 >= 0}
    y = 0
    for i, k in enumerate(order):
        # no order kept such a pair apart (four pairs in a ring): an empty row between them, for the upper splitter
        y += 1 if i and frozenset((order[i - 1], k)) in close else 0
        row_of[k], y = y, y + 1
    B = y
    top = B + 1

    def my(r: int) -> int:
        return top + 3 * r

    bottom = my(R - 1) + 2
    # Which belt of a double gap stands in which column: the lower one west (its splitter is west of the gap)
    cols_of: dict[int, list[int]] = {}
    for g, (kind, k, k2) in enumerate(gaps):
        if kind == "none":
            cols_of[g] = []
        elif k2 < 0:
            cols_of[g] = [k]
        else:
            cols_of[g] = sorted((k, k2), key=lambda b: -row_of[b])
    split_x: dict[int, list[int]] = {k: [] for k in order}  # splitter columns of every bus belt
    for g, (kind, _k, _k2) in enumerate(gaps):
        if kind == "feed":
            for j, b in enumerate(cols_of[g]):
                split_x[b].append(gx[g] - 1 + j)
    start = {k: (gx[built[k]] if curve[k] else 0) for k in order}
    end = {k: max(split_x[k] + ([gx[built[k]]] if k in built else []) + [start[k]]) for k in order}

    ents: list[Placed] = []
    occ: dict[tuple[int, int], str] = {}

    def put(x: int, y: int, name: str, d: int | None = None, extra: dict[str, Any] | None = None, col: int = 0) -> None:
        if (x, y) in occ:
            raise ValueError(f"two things on {x},{y}: {occ[(x, y)]} and {name}")
        occ[(x, y)] = name
        ents.append(Placed(name, x + 0.5, y + 0.5, d, extra or {}, col))

    long_ins = "long-handed-inserter"

    def side_items(g: int, near_first: bool) -> list[frozenset[str]]:
        """Items of each belt column of a gap, the one nearer the machine first."""
        kind = gaps[g][0]
        if kind != "feed":
            return []
        out = [walk.belt_items(b, built, g) for b in cols_of[g]]
        return out if near_first else out[::-1]

    # What stands in each machine slot, and the chests in the first belt column of every gap
    chest_at: dict[tuple[int, int], dict[str, Any]] = {}
    machines: list[dict[str, Any]] = []
    for c, slots in enumerate(state.cols):
        gl, gr = gaps[c], gaps[c + 1]
        prev = state.cols[c - 1] if c > 0 else [None] * R
        xl, xr = ins_r(c), ins_l(c + 1)  # inserter columns west and east of the machines
        for r, key in enumerate(slots):
            if key is None:
                continue
            u = p.units[key]
            x0, y0 = xl + 1, my(r)
            put(x0 + 1, y0 + 1, req.machine, None, {"recipe": u.recipe}, c)
            ents[-1].x, ents[-1].y = x0 + 1.5, y0 + 1.5
            for dx in range(3):
                for dy in range(3):
                    occ[(x0 + dx, y0 + dy)] = req.machine
            left = walk.items(gl, r, prev, slots, built, c)
            right = walk.items(gr, r, slots, None, built, c + 1)
            need = set(u.lanes)
            take_l = need & left if need and (need <= left or not need <= right) else set()
            take_r = need - take_l
            for x, d, items, near_first in ((xl, WEST, take_l, False), (xr, EAST, take_r, True)):
                if not items:
                    continue
                belts_here = side_items(c if x == xl else c + 1, near_first) if (gl if x == xl else gr)[0] == "feed" else [left if x == xl else right]
                near = belts_here[0]
                far = belts_here[1] if len(belts_here) > 1 else frozenset()
                if items <= near or not items <= far:
                    put(x, y0, req.inserter, d, None, c)
                    items = items - near
                if items:
                    put(x, y0 + 2, long_ins, d, None, c)
            if u.kind in ("product", "helper"):
                put(xr, y0 + 1, req.inserter, WEST, None, c)
                chest_at[(c + 1, r)] = {"name": req.chest, "extra": {"bar": u.product.slots if u.product else 1}, "col": c}
            if u.west is not None or u.asks:
                put(xl, y0 + 1, long_ins if gl[2] >= 0 else req.inserter, WEST, None, c)
                if u.asks:
                    chest_at[(c, r)] = {"name": "requester-chest", "col": c,
                                        "extra": {"request_filters": {"sections": [{"index": 1, "filters": _requests(u.recipe, u.asks)}]}}}
            if u.kind == "head":
                b = p.belts[gr[1]] if gr[0] == "ret" else None
                if b is not None and b.made[1] and u.item == b.lanes[1] and u.key in walk.heads[gr[1]][0]:  # west of its gap
                    put(xr, y0 + 2, req.inserter, WEST, None, c)
                else:
                    put(xl, y0 + 2, req.inserter, EAST, None, c)
            machines.append({"recipe": u.recipe, "x": x0, "y": y0, "col": c, "row": r, "head": u.kind == "head", "helper": u.kind == "helper",
                             "item": u.item, "capacity": u.capacity if u.kind == "product" else 0})
    for (g, r), ch in chest_at.items():
        put(gx[g], my(r) + 1, ch["name"], None, ch["extra"], ch["col"])

    # Where belts cross the bus (branches going down, made items going up), the bus belts nearer the machines dive under
    hidden: set[tuple[int, int]] = set()

    def present(j: int, a: int, b: int) -> bool:
        return start[j] < a and end[j] > b

    def dive(a: int, b: int, below: int, skip: set[int], col: int) -> None:
        """Bus rows under `below` (except `skip`) go under from column a to column b."""
        for j in order:
            yj = row_of[j]
            if yj > below and j not in skip and present(j, a, b):
                put(a, yj, ug, EAST, {"type": "input"}, col)
                put(b, yj, ug, EAST, {"type": "output"}, col)
                hidden.update((x, yj) for x in range(a + 1, b))

    quiet: dict[str, list[str]] = {}
    for g, (kind, k, k2) in enumerate(gaps):
        if kind == "none":
            continue
        x = gx[g]
        d = SOUTH if kind == "feed" else NORTH
        for j, bk in enumerate(cols_of[g]):
            xc = x + j
            for r in range(R):
                y0 = my(r)
                if j == 0 and (g, r) in chest_at:
                    a, b = (y0, y0 + 2) if kind == "feed" else (y0 + 2, y0)
                    put(xc, a, ug, d, {"type": "input"}, colof(g))
                    put(xc, b, ug, d, {"type": "output"}, colof(g))
                else:
                    for y in range(y0, y0 + 3):
                        put(xc, y, belt, d, None, colof(g))
        if kind == "ret":
            y = row_of[k]
            dive(x - 2, x + 1, y, set(), colof(g))
            quiet[f"{x},{bottom}"] = ["", ""]
            for yy in range(y + 1, top):
                put(x, yy, belt, NORTH, None, colof(g))
            if curve[k]:  # the belt starts here and turns east
                put(x, y, belt, EAST, None, colof(g))
            continue  # otherwise it joins the raw belt from the side and fills its south lane
        if k2 < 0:
            y = row_of[k]
            dive(x - 2, x + 1, y, set(), colof(g))
            occ[(x - 1, y)] = occ[(x - 1, y + 1)] = spl
            ents.append(Placed(spl, x - 1 + 0.5, y + 1.0, EAST, {"output_priority": "right"}, colof(g)))
            for yy in range(y + 1, top):
                put(x, yy, belt, SOUTH, None, colof(g))
            continue
        # Two belts: the lower one (A) branches in the first column, the upper one (B) in the second; A passes under
        # the branch of B, the rows between and under them pass under both branches
        ka, kb = cols_of[g]
        ya, yb = row_of[ka], row_of[kb]
        dive(x - 2, x + 2, yb, {ka}, colof(g))
        occ[(x - 1, ya)] = occ[(x - 1, ya + 1)] = spl
        ents.append(Placed(spl, x - 1 + 0.5, ya + 1.0, EAST, {"output_priority": "right"}, colof(g)))
        if end[ka] > x - 1:
            put(x, ya, ug, EAST, {"type": "input"}, colof(g))
            put(x + 2, ya, ug, EAST, {"type": "output"}, colof(g))
            hidden.add((x + 1, ya))
        for yy in range(ya + 1, top):
            put(x, yy, belt, SOUTH, None, colof(g))
        occ[(x, yb)] = occ[(x, yb + 1)] = spl
        ents.append(Placed(spl, x + 0.5, yb + 1.0, EAST, {"output_priority": "right"}, colof(g)))
        for yy in range(yb + 1, top):
            put(x + 1, yy, belt, SOUTH, None, colof(g))
    # The bus belts themselves
    entries: dict[str, list[str]] = {}
    for k in order:
        y = row_of[k]
        for x in range(start[k], end[k] + 1):
            if (x, y) not in occ and (x, y) not in hidden:
                put(x, y, belt, EAST, None, colof_x(x))
        if not curve[k]:
            entries[f"0,{y}"] = [i if not m else "" for i, m in zip(p.belts[k].lanes, p.belts[k].made)]
    width = ins_r(C) + 1
    height = bottom + 1
    # Poles on free tiles of the inserter columns and the free row under the bus
    ins_cols = {ins_l(g) for g in range(C + 1)} | {ins_r(g) for g in range(C + 1)}
    free = [(x, y) for y in range(B, height) for x in range(1, width) if (x, y) not in occ and (x in ins_cols or y == B)]
    _poles(ents, req.pole, free)
    for e in ents:
        if e.name == req.pole:
            e.col = colof_x(int(e.x))
    return {"entities": ents, "machines": machines, "entries": entries, "quiet": quiet, "width": width, "height": height,
            "bus": [{"lanes": list(p.belts[k].lanes), "made": list(p.belts[k].made), "row": row_of[k], "from": start[k]} for k in order]}


def _tiles(e: Placed) -> list[tuple[int, int]]:
    if e.name == "straight-rail":
        left, top = int(math.floor(e.x - 1.0 + 1e-6)), int(math.floor(e.y - 1.0 + 1e-6))
        return [(left + i, top + j) for i in range(2) for j in range(2)]
    if e.name == "cargo-wagon":
        horiz = e.extra.get("orientation") == 0.25
        w, h = (6, 2) if horiz else (2, 6)
        left, top = int(math.floor(e.x - w / 2 + 1e-6)), int(math.floor(e.y - h / 2 + 1e-6))
        return [(left + i, top + j) for i in range(w) for j in range(h)]
    size = MACHINES[e.name].width if e.name in MACHINES else 1
    left, top = int(math.floor(e.x - size / 2 + 1e-6)), int(math.floor(e.y - size / 2 + 1e-6))
    if "splitter" in e.name:
        return [(int(math.floor(e.x)), int(math.floor(e.y - 0.5))), (int(math.floor(e.x)), int(math.floor(e.y + 0.5)))]
    return [(left + i, top + j) for i in range(size) for j in range(size)]


def check_free(ents: list[Placed]) -> None:
    """The last look at a whole layout: the game would leave out what stands on something else."""
    taken: dict[tuple[int, int], str] = {}
    for e in ents:
        for x, y in _tiles(e):
            prev = taken.get((x, y))
            if prev is not None and not (e.name == "cargo-wagon" and prev == "straight-rail") and not (e.name == "straight-rail" and prev == "cargo-wagon"):
                raise ValueError(f"The layout came out with two things on top of each other ({e.name} at {x},{y}), so it is not shown. "
                                 "Please change the list a little.")
            taken[(x, y)] = e.name


class NoPoles(ValueError):
    """Something that needs power stands where no pole reaches it."""


def _poles(ents: list[Placed], pole: str, free: list[tuple[int, int]]) -> None:
    """As few poles as cover every machine and inserter, on the free tiles given."""
    reach = (POLES[pole].supply_area_size - 1) // 2
    powered = [e for e in ents if e.name in MACHINES or "inserter" in e.name]
    wants = [set(_tiles(e)) for e in powered]
    free = list(free)
    left = set(range(len(powered)))
    chosen: list[tuple[int, int]] = []
    while left:
        best, cover = None, set()
        for (px, py) in free:
            c = {k for k in left if any(abs(tx - px) <= reach and abs(ty - py) <= reach for tx, ty in wants[k])}
            if len(c) > len(cover):
                best, cover = (px, py), c
        if best is None:
            raise NoPoles("no room for poles")
        chosen.append(best)
        free.remove(best)
        left -= cover
    # Join them: add poles in between while the grid is split
    wire = POLES[pole].wire_reach
    while True:
        groups = _groups(chosen, wire)
        if len(groups) == 1:
            break
        a, b = groups[0], [q for g in groups[1:] for q in g]
        best = min(free, key=lambda f: min(math.dist(f, q) for q in a) + min(math.dist(f, q) for q in b))
        chosen.append(best)
        free.remove(best)
    for (px, py) in chosen:
        ents.append(Placed(pole, px + 0.5, py + 0.5))


def _groups(points: list[tuple[int, int]], reach: float) -> list[list[tuple[int, int]]]:
    left = list(points)
    groups = []
    while left:
        group = [left.pop()]
        k = 0
        while k < len(group):
            near = [q for q in left if math.dist(q, group[k]) <= reach + 1e-6]
            for q in near:
                left.remove(q)
            group += near
            k += 1
        groups.append(group)
    return groups


# ---------------------------------------------------------------- what comes by requester chest


def by_robots(req: MallRequest, units: list[Unit], no_lane: set[str]) -> list[dict[str, Any]]:
    """Everything that comes by requester chest, for which products and why: the player sees it before copying.

    "chosen": the player's own choice; "no_lane": no place on the belts; "maker": made in the mall, but its maker's chest
    cannot hand it to this machine; "few": used by too few products for the page to suggest a belt (`used` of them)."""
    count, made = uses(req), sources(req, as_chosen=True)
    listed = {p.recipe for p in req.products}
    out = []
    for item in sorted({i for u in units for i in u.asks}):
        if item in no_lane:
            why = "no_lane"
        elif req.sources.get(item) == "chest":
            why = "chosen"
        elif made.get(item) == "made" or (item in listed and req.sources.get(item) != "belt"):
            why = "maker"
        elif req.sources.get(item) in (None, "chest") and count.get(item, 0) < 3:
            why = "few"
        else:
            why = "no_lane"
        out.append({"item": item, "why": why, "used": count.get(item, 0), "for": sorted({u.recipe for u in units if item in u.asks})})
    return out


def bring(req: MallRequest, units: list[Unit], bus: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Items and fluids per second the mall takes when every machine works: the most that has to arrive. What comes on
    belts is never more than its lanes carry."""
    lane = BELTS[req.belt].items_per_sec / 2.0
    lanes = Counter(i for b in bus for i, made in zip(b["lanes"], b["made"]) if i and not made)
    total: Counter[tuple[str, str]] = Counter()
    for u in units:
        for n, a, kind in RECIPES[u.recipe].ingredients:
            by = "pipe" if kind != "item" else "chest" if n in u.asks else "belt" if n in u.lanes and n in lanes else ""
            if by:
                total[(n, by)] += a * _crafts_per_sec(u.recipe, req.machine)
    return [{"item": n, "by": by, "per_sec": round(min(v, lanes[n] * lane) if by == "belt" else v, 2)}
            for (n, by), v in sorted(total.items(), key=lambda kv: (("belt", "chest", "pipe").index(kv[0][1]), -kv[1], kv[0][0]))]


# ---------------------------------------------------------------- blueprints

VERSION = 562954248388608  # Factorio 2.1, as draftsman writes it


def _bp_dict(ents: list[Placed], pole: str, label: str, description: str, icons: list[str]) -> dict[str, Any]:
    # Factorio's 2x2 rail grid requires straight-rail centers at odd (x, y); if a trimmed layout put rails on an even
    # coordinate, shift every entity of the blueprint by +1 on that axis so Factorio does not snap only the rails.
    rails = [e for e in ents if e.name == "straight-rail"]
    rx = 1.0 if rails and int(round(rails[0].x)) % 2 == 0 else 0.0
    ry = 1.0 if rails and int(round(rails[0].y)) % 2 == 0 else 0.0
    out = []
    for k, e in enumerate(ents):
        d: dict[str, Any] = {"entity_number": k + 1, "name": e.name, "position": {"x": e.x + rx, "y": e.y + ry}}
        if e.direction:
            d["direction"] = e.direction
        d.update({key: v for key, v in e.extra.items() if key != "wire_to"})
        out.append(d)
    poles = [(k + 1, e.x, e.y) for k, e in enumerate(ents) if e.name == pole]
    wires = []
    reach = POLES[pole].wire_reach
    # Shortest wires that join every pole (Factorio does not join pasted poles by itself)
    joined = {poles[0][0]} if poles else set()
    while poles and len(joined) < len(poles):
        best = min(((math.dist((a[1], a[2]), (b[1], b[2])), a[0], b[0]) for a in poles if a[0] in joined for b in poles if b[0] not in joined), default=None)
        if best is None or best[0] > reach + 1e-6:
            rest = [q for q in poles if q[0] not in joined]
            joined.add(rest[0][0])
            continue
        wires.append([best[1], 5, best[2], 5])
        joined.add(best[2])
    at = {(e.x, e.y): k + 1 for k, e in enumerate(ents)}
    for k, e in enumerate(ents):  # a red wire from the inserter to the chest it counts
        if "wire_to" in e.extra:
            wires.append([k + 1, 1, at[e.x + e.extra["wire_to"][0], e.y + e.extra["wire_to"][1]], 1])
    bp: dict[str, Any] = {"item": "blueprint", "label": label, "description": description[:500], "entities": out, "version": VERSION}
    if wires:
        bp["wires"] = wires
    bp["icons"] = [{"signal": {"name": n}, "index": k + 1} for k, n in enumerate(icons[:4])]
    return bp


def _nice(item: str, lang: str) -> str:
    """The name of an item in the player's language, from the installed game; else the English one."""
    if lang != "en":
        from bp_studio.locale_names import names

        got = names(lang).get(item)
        if got:
            return got
    r = RECIPES.get(item)
    return r.display_name if r else item.replace("-", " ")


# As the game writes them; a language that is missing here writes them as English does
PLANET_NAME = {"pl": {"vulcanus": "Wulkanus", "aquilo": "Akwilo"}, "es-ES": {"vulcanus": "Vulcano"}, "pt-BR": {"aquilo": "Áquilo"},
               "ja": {"vulcanus": "ヴルカヌス", "fulgora": "フルゴラ", "aquilo": "アクィロ"},
               "zh-CN": {"vulcanus": "祝融星", "fulgora": "雷神星", "aquilo": "玄冥星"}}

TEXT = {
    "pl": {"made": "robione na miejscu", "empty": "pusty", "chest": "Skrzynie żądań", "segment": "Odcinek", "whole": "Mall",
           "added": "Dołożone bloki", "products": "produktów", "bus": "Magistrala wchodzi z lewej, od góry (pas północny | pas południowy):", "belt": "Taśma",
           "fluid_in": "{f} wchodzi rurą na prawej krawędzi, {y}. pole od góry",
           "station": "Stanowisko", "panel": "{f}: rura", "robots": "Roboty przynoszą: {items}",
           "cold": "Na Akwilo wszystko zamarza: połóż rury cieplne przy maszynach, podajnikach i rurach.",
           "fluid_station": "{f}: podłącz rurę do stanowiska \"{p}\", {x}. pole od lewej, {y}. od góry",
           "fluid_in_south": "{f} wchodzi od dołu: rura podziemna pod {x}. polem od lewej",
           "fluid_joined": "{f}: jedna rura od dołu, {x}. pole od lewej, {y}. od góry; zasila: {p}"},
    "en": {"made": "made here", "empty": "empty", "chest": "Requester chests", "segment": "Segment", "whole": "Mall",
           "added": "Added blocks", "products": "products", "bus": "The bus comes in from the west, from the top (north lane | south lane):", "belt": "Belt",
           "fluid_in": "{f} comes in by a pipe at the east edge, tile {y} from the top",
           "station": "Station", "panel": "{f} in", "robots": "Robots bring: {items}",
           "cold": "Everything freezes on Aquilo: lay heat pipes beside the machines, inserters and pipes.",
           "fluid_station": "{f}: connect a pipe to the {p} station, tile {x} from the west, {y} from the top",
           "fluid_in_south": "{f} comes in from the south: a pipe-to-ground under tile {x} from the west",
           "fluid_joined": "{f}: one pipe from below, tile {x} from the west, {y} from the top; it feeds {p}"},
}
TEXT = words.section("mall", TEXT)


def bus_text(bus: list[dict[str, Any]], lang: str) -> str:
    """Belts from the west edge, top first, lane by lane; made lanes get their items inside the mall."""
    t = TEXT[words.norm(lang)]
    lines = [t["bus"]]
    for k, b in enumerate(bus):
        lanes = [t["empty"] if not i else (f"{_nice(i, lang)} ({t['made']})" if m else _nice(i, lang)) for i, m in zip(b["lanes"], b["made"])]
        lines.append(f"{t['belt']} {k + 1}: {lanes[0]} | {lanes[1]}")
    return "\n".join(lines)


def _pieces(lay: dict[str, Any], C: int, per: int) -> list[tuple[int, int]]:
    """Column ranges of the pieces of the book, about `per` columns each."""
    n = max(1, round(C / max(1, per)))
    size = math.ceil(C / n)
    return [(a, min(C, a + size)) for a in range(0, C, size)]


FIRST_SHARE = 0.35
PARTS_FACTOR = 1.9  # 4.14.8, with the heads that really stand there (before: the first guess, 3 at most): it never sets the time above what the game measured (early 18.1 min)
SUPPLY_FACTOR = 1.4  # measured in the game (2026-12-19): the last chest filled 1.34 to 1.45 times later than the plates allow


def _work_minutes(u: Unit, units: dict[int, Unit], machine: str) -> float:
    """Minutes the machine itself needs to fill its chest, or its helper to make what it takes (the flamethrower turret: 250
    engines from one helper, 55 minutes), whichever is longer."""
    crafts = u.capacity
    t = crafts * RECIPES[u.recipe].energy_required / MACHINES[machine].crafting_speed / 60.0
    p = units.get(u.west) if u.west is not None else None
    if p is not None:
        item = RECIPES[p.recipe].results[0][0]
        amount = next((a for n, a, _k in RECIPES[u.recipe].ingredients if n == item), 0)
        made = RECIPES[p.recipe].results[0][1]
        t = max(t, crafts * amount / made * RECIPES[p.recipe].energy_required / MACHINES[machine].crafting_speed / 60.0)
    return t


def kept(u: Unit) -> int:
    """Pieces that stay in a product's chest for the player when the next tier takes from it: half of what it holds. The
    next tier took all of it before, so the lower one was full last, hours later with modules."""
    if u.kind != "product" or u.product is None:
        return 0
    return u.product.slots * _stack(RECIPES[u.recipe].results[0][0]) // 2


def parts_minutes(req: MallRequest, units: list[Unit]) -> float:
    """Minutes the head machines need to make every part (gears, pipes, cable) all chests take until they are full: the
    gears of 83 products took longer than their plates (4.14.7)."""
    by = {u.key: u for u in units}
    crafts: dict[int, float] = {}

    def total(u: Unit) -> float:
        """Crafts until its own chest is full, and what the machine east of it takes from that chest (the fast belt for
        the express belt: 25 express tunnels take 50 fast ones, 2000 more gears; 4.14.8)."""
        if u.key in crafts:
            return crafts[u.key]
        n = float(u.capacity) if u.kind == "product" else 0.0
        if u.east is not None and u.east in by:
            c = by[u.east]
            a = next((a for m, a, _k in RECIPES[c.recipe].ingredients if m == RECIPES[u.recipe].results[0][0]), 1)
            n += total(c) * a / RECIPES[u.recipe].results[0][1]
        crafts[u.key] = n
        return n

    for u in units:
        if u.kind in ("product", "helper"):
            total(u)
    need: Counter[str] = Counter()
    for k, n in crafts.items():
        for item, a, _k in RECIPES[by[k].recipe].ingredients:
            if item in by[k].lanes:
                need[item] += n * a
    heads: dict[str, list[Unit]] = {}
    for u in units:
        if u.kind == "head":
            heads.setdefault(u.item, []).append(u)
    worst = 0.0
    for item, hs in heads.items():
        r = RECIPES[hs[0].recipe]
        per_sec = len(hs) * _crafts_per_sec(r.name, req.machine) * r.results[0][1]
        worst = max(worst, need.get(item, 0.0) / per_sec / 60.0)
    return worst


def fill_estimate(req: MallRequest, lay: dict[str, Any]) -> float:
    """Minutes until the last chest is full: the plates and parts (fewer lanes than wanted make it longer, the belts fill
    first, the last blocks get plates last) or the slowest machine with its helper."""
    supply = req.fill_minutes * max(1.0, lay["slower"]) + lay["fill_first_min"]
    units = {u.key: u for u in lay["units"]}
    work = max((_work_minutes(u, units, req.machine) for u in lay["units"] if u.kind == "product"), default=0.0)
    # a slow machine starts only when its plates first come: about a third of the supply time in the last blocks (the
    # flamethrower turret got its first item after 19 of 51 minutes and was full after 74)
    # or the parts: the heads work all the time, but the last blocks get them only after the first ones took their share
    parts = parts_minutes(req, lay["units"]) * PARTS_FACTOR
    return round(max(supply * SUPPLY_FACTOR, work + supply * SUPPLY_FACTOR * FIRST_SHARE, parts), 1)


def fill_limit(req: MallRequest, lay: dict[str, Any]) -> dict[str, Any]:
    """What sets the fill time: "plates" (the bus brings them no faster), "machine" (one slow product with its helper:
    the flamethrower turret waits 55 minutes for 250 engines from one machine) or "parts" (gears and the like)."""
    supply = req.fill_minutes * max(1.0, lay["slower"]) + lay["fill_first_min"]
    units = {u.key: u for u in lay["units"]}
    work, slow = max(((_work_minutes(u, units, req.machine), u.recipe) for u in lay["units"] if u.kind == "product"), default=(0.0, ""))
    terms = {"plates": supply * SUPPLY_FACTOR, "machine": work + supply * SUPPLY_FACTOR * FIRST_SHARE,
             "parts": parts_minutes(req, lay["units"]) * PARTS_FACTOR}
    kind = max(terms, key=lambda k: terms[k])
    return {"kind": kind, "recipe": slow if kind == "machine" else "", "work_min": round(work, 1)}


# The run-through of `run_minutes`; the two numbers were fitted to 14 lists measured in the game (2026-12-24)
INSERTER_PER_SEC = 2.1  # what a machine takes of one ingredient through a plain inserter; faster inserters in proportion
HEAD_PER_SEC = 2.5  # the same for a head, which takes one ingredient from a full lane (measured: 1642 gears in 22.9 minutes, two plates each)
AHEAD = 4  # crafts a machine takes the parts for ahead of its chest: a finished one, one in work, two waiting (measured: 300 platform foundations for the first starter pack, not 60)
BELT_DELAY = 0.5  # share of the time the belts need to fill before plates reach the machines


def _belt_rows(lay: dict[str, Any]) -> dict[str, int]:
    """Belt of the blocks -> its row in the finished layout (unused bus rows at the top are cut off)."""
    from bp_studio.mall_blocks import BELT_Y

    return {b: y - lay["cut"] for b, y in BELT_Y.items()}


def _even_share(there: float, wants: list[float]) -> float:
    """The most one taker gets when `there` pieces are shared evenly and who wants less leaves the rest to the others."""
    left = there
    for i, w in enumerate(sorted(wants)):
        if w * (len(wants) - i) >= left:
            return left / (len(wants) - i)
        left -= w
    return math.inf


def run_minutes(req: MallRequest, lay: dict[str, Any], step: float = 4.0, most: float = 600.0) -> float:
    """Minutes until the last chest is full, by running the mall through: every few seconds each machine takes what its
    belts, its requester chest or the chest beside it have. Plates go to the machines in the west first; parts made here are
    shared evenly while they are short (measured: 25 gun turrets in 7.2 minutes, the flamethrowers behind them never waited,
    though the turrets alone could take nearly every gear). The number
    the player sees; `fill_estimate` (rougher, made to choose how many part machines to build) stays for planning."""
    units = lay["units"]
    by = {u.key: u for u in units}
    lane = BELTS[req.belt].items_per_sec / 2.0
    # A part is counted belt by belt: what lies on inner belt 2 is no use to a machine that takes from inner belt 1
    # (three colours of belts, said 9 minutes, took 31 in the game). `flow`: (item, belt) -> items a second its lanes carry
    flow: Counter[tuple[str, str]] = Counter()
    names = {y: b for b, y in _belt_rows(lay).items()}
    for b in lay["bus"]:
        for item in b["lanes"]:
            if item:
                flow[item, names[b["row"]]] += lane
    takes = INSERTER_PER_SEC * INSERTERS[req.inserter].items_per_sec_belt / INSERTERS["inserter"].items_per_sec_belt
    stand = {m["key"]: m for m in lay["machines"]}
    # The machines that fill a belt cut it into stretches: a stretch has what they made west of it, and what is left moves on
    puts: dict[tuple[str, str], list[int]] = {}
    for m in lay["machines"]:
        if m["puts"]:
            puts.setdefault((m["item"], m["puts"][0]), []).append(m["puts"][1])
    for xs in puts.values():
        xs.sort()
    pool = {k: [0.0] * len(xs) for k, xs in puts.items()}
    room = {k: flow[k] * 30.0 / len(xs) for k, xs in puts.items()}  # half a minute of them on the belt
    jobs = []  # one per machine, west to east: (unit, what comes on belts, output per craft, most crafts a step, chest beside, its stretch)
    for u in sorted((u for u in units if u.key in stand), key=lambda u: stand[u.key]["x"]):
        m, r = stand[u.key], RECIPES[u.recipe]
        amount = {n: a for n, a, kind in r.ingredients if kind == "item"}
        arm = takes * HEAD_PER_SEC / INSERTER_PER_SEC if u.kind == "head" and len(amount) == 1 else takes
        crafts = min([_crafts_per_sec(u.recipe, req.machine) * step] + [arm * step / a for a in amount.values()])
        beside = None
        if u.west is not None and u.west in by:
            made = RECIPES[by[u.west].recipe].results[0][0]
            beside = next(((u.west, a) for n, a in amount.items() if n == made), None)
        wants = [((n, b), amount[n], sum(px < x for px in puts.get((n, b), ())) - 1) for n, b, x in m["takes"]]
        mine = ((m["item"], m["puts"][0]), puts[m["item"], m["puts"][0]].index(m["puts"][1])) if m["puts"] else None
        jobs.append((u, wants, r.results[0][1], crafts, beside, mine))
    goal = {u.key: u.capacity for u in units if u.kind == "product"}
    chest: Counter[int] = Counter()  # what waits for the machine east of it
    stays = {u.key: kept(u) for u in units}
    ahead = {u.key: AHEAD * beside[1] for u, _w, _o, _c, beside, _m in jobs if beside}
    start = lay.get("fill_first_min", 0.0) * 60.0 * BELT_DELAY
    t = 0.0
    while goal and t < most * 60.0:
        t += step
        plates = {k: f * step if t > start else 0.0 for k, f in flow.items() if k not in pool}
        passing = {k: [flow[k] * step] * len(v) for k, v in pool.items()}
        asks: dict[tuple[tuple[str, str], int], list[float]] = {}
        for u, wants, out, crafts, _b, _m in jobs:
            if u.kind != "product" or chest[u.key] / out < u.capacity:
                for k, a, at in wants:
                    if k in pool and at >= 0:
                        asks.setdefault((k, at), []).append(a * crafts)
        share = {(k, at): _even_share(min(pool[k][at], passing[k][at]), w) for (k, at), w in asks.items()}
        for u, wants, out, crafts, beside, mine in jobs:
            if u.kind == "product":  # its chest takes no more than its open slots; the machine east of it makes room
                crafts = min(crafts, u.capacity - chest[u.key] / out)
            elif u.kind == "helper":
                crafts = min(crafts, 10 * step - chest[u.key] / out)
            elif mine:  # a head stops when its stretch is full
                crafts = min(crafts, (room[mine[0]] - pool[mine[0]][mine[1]]) / out)
            if beside:
                over = max(0.0, chest[beside[0]] - stays[beside[0]])
                more = min(ahead[u.key], over, takes * step)
                ahead[u.key] -= more
                chest[beside[0]] -= more
                crafts = min(crafts, (over - more) / beside[1])
            for k, a, at in wants:
                crafts = min(crafts, (plates.get(k, 0.0) if k not in pool else min(pool[k][at], passing[k][at], share.get((k, at), math.inf)) if at >= 0 else 0.0) / a)
            if crafts <= 1e-9:
                continue
            for k, a, at in wants:
                if k in pool:
                    pool[k][at] = max(0.0, pool[k][at] - a * crafts)
                    passing[k][at] -= a * crafts
                else:
                    plates[k] -= a * crafts
            if beside:
                chest[beside[0]] -= beside[1] * crafts
            if mine:
                pool[mine[0]][mine[1]] += out * crafts
            else:
                chest[u.key] += out * crafts
            if u.key in goal and chest[u.key] / out >= goal[u.key] - 1e-6:
                del goal[u.key]
        for k, stretches in pool.items():
            for i in range(len(stretches) - 1, 0, -1):
                on = min(stretches[i - 1], max(0.0, room[k] - stretches[i]), flow[k] * step)
                stretches[i - 1] -= on
                stretches[i] += on
    return round(t / 60.0, 1)


def _build_blocks(req: MallRequest, watch: Any = None) -> dict[str, Any] | None:
    """The mall in blocks (`mall_blocks`); None when the blocks cannot hold the list (the strip is tried then)."""
    from bp_studio import mall_blocks

    asked = req.fill_minutes
    from bp_studio import mall_stations

    if req.add_to is not None and mall_stations.stations(req):
        names = ", ".join(p.recipe for p in mall_stations.stations(req))
        raise NoAdding("why_add_station", f"these stand as stations of their own, not in a mall: {names}")

    try:
        if req.add_to is not None:  # its part machines stand in the old mall: nothing to try them out on
            margin, lay = mall_blocks.PART_MARGIN, mall_blocks.lay_out(req, watch)
        elif mall_stations.stations(req) and not block_products(req):  # station things only: no blocks at all
            margin, lay = mall_blocks.PART_MARGIN, mall_stations.empty_layout()
        else:
            margin, _reached, req = _margin_for(req, watch)
            if watch is not None and hasattr(watch, "req"):
                watch.req = req  # the pictures on the way use the pace that was chosen
            lay = mall_blocks.lay_out(req, watch, margin=margin)
    except mall_blocks.NoLayout:
        if req.add_to is not None:  # a strip of its own would not go on with the belts that stand there
            raise NoAdding("why_add_fit", "These things do not fit beside that mall: its belts do not bring what they need. Order a mall of their own.") from None
        return None
    out = _blocks_result(req, lay)
    if req.add_to is not None:
        # rows counted from the top of these blocks; they stand `up` rows higher than the mall when they have more belts
        out["new_lanes"] = [{**n, "row": n["row"] - out["top"]} for n in lay["new_lanes"]]
        out["up"] = req.add_to.top - out["top"]
        mine = [(int(e["x"]), int(e["y"])) for e in out["entities"] if e["name"] == req.pole]
        theirs = [(x, y + out["up"]) for x, y in req.add_to.poles]  # in the rows of these blocks
        # a blueprint joins only its own poles: this pair needs a wire, or the new blocks have no power
        out["wire"] = min(([a, b] for a in theirs for b in mine), key=lambda w: math.dist(*w), default=None)
    limit = fill_limit(req, lay) if lay["units"] else {"kind": "machine", "recipe": "", "work_min": 0.0}
    slow = max(mall_stations.stations(req), key=lambda p: mall_stations.minutes(p, req), default=None)
    if slow is not None and mall_stations.minutes(slow, req) >= out["fill_minutes"] - 0.1:
        limit = {"kind": "machine", "recipe": slow.recipe, "work_min": round(mall_stations.minutes(slow, req), 1)}
    out.update({"target_minutes": req.target_minutes, "target_reached": out["fill_minutes"] <= req.target_minutes or req.target_minutes <= 0,
                "part_margin": margin, "limit": limit,
                # the plates were planned faster than asked, on more lanes, to meet the time target
                "pace": {"asked": asked, "planned": req.fill_minutes} if req.fill_minutes < asked else None})
    return out


MARGINS = (1.0, 1.3, 1.7, 2.2, 3.0, 4.0)  # more machines for parts, step by step, until the target time is met
PACES = (0.7, 0.5, 0.35, 0.25)  # plates planned this much faster (more lanes on a taller bus) when they set the time


def _margin_for(req: MallRequest, watch: Any = None) -> tuple[float, bool, MallRequest]:
    """How many more part machines (gears, pipes, cable) than the rates ask for, so the last chest is full within
    `target_minutes`. Tried on the first layout of every step (no search: a fraction of a second each); the smallest
    margin that meets the target wins. When none does, the plates are planned faster (4.14.10): more lanes for each,
    the bus grows by outer belts, and the part machines are tried again (a slow machine gains too: its plates come
    sooner); while that keeps the estimate going down. When nothing meets the target, the one with the shortest
    estimate. Returns the request to build with (its pace may be faster)."""
    from bp_studio import mall_blocks

    if req.target_minutes <= 0:
        return mall_blocks.PART_MARGIN, True, req
    best: tuple[float, float, MallRequest] | None = None
    for pace in (1.0, *PACES):
        base = req if pace == 1.0 else req.model_copy(update={"fill_minutes": max(1.0, req.fill_minutes * pace), "bus_grow": True})
        quick = base.model_copy(update={"search_sec": 0.0})
        last = None
        better = False
        for m in MARGINS:
            # in the browser a look at the clock answers the page's waiting requests (`web._clock`): without one here
            # a long list left the page without an answer for most of a minute (no lock is held, see `MallJob.show`)
            time.monotonic()
            if isinstance(watch, MallJob):
                if best is not None and watch.stop():
                    return best[1], False, best[2]
                watch.trying(best[0] if best else None)
            try:
                lay = mall_blocks.lay_out(quick, margin=m)
            except mall_blocks.NoLayout:
                if pace == 1.0:
                    raise
                break
            est = max(fill_estimate(quick, lay), run_minutes(quick, lay))  # the second counts who really gets which part
            if est <= req.target_minutes:
                return m, True, base
            if best is None or est < best[0] - 0.5:
                best, better = (est, m, base), True
            if last is not None and est >= last - 0.1:
                break  # more machines no longer help: something else sets the time
            last = est
        if not better:
            break  # faster plates no longer shorten the time
    return (best[1], False, best[2]) if best else (MARGINS[0], False, req)


def _fluid_text(fl: dict[str, Any], lang: str, left: int = 0) -> str:
    """Where the player's pipe joins, said in a blueprint's description; `left`: where the blueprint begins in the mall."""
    key = {"south": "fluid_in_south", "station": "fluid_station", "joined": "fluid_joined"}.get(fl.get("edge"), "fluid_in")
    served = ", ".join(_nice(n, lang) for n in fl.get("stations") or [fl.get("for", "")])
    return TEXT[words.norm(lang)][key].format(f=_nice(fl["name"], lang), p=served, x=fl["x"] - left + 1, y=fl["y"] + 1)


def _blocks_result(req: MallRequest, lay: dict[str, Any]) -> dict[str, Any]:
    """What the page gets for a layout of blocks: the book, the drawing, the bus and the numbers."""
    from bp_studio import mall_stations
    from bp_studio.rivals import encode

    t = TEXT[words.norm(req.lang)]
    units_lay = lay  # what the belts feed: the times of the blocks come from this
    lay = mall_stations.append(req, lay)
    whole = lay["entities"]
    check_free(whole)
    text = bus_text(lay["bus"], req.lang) if lay["bus"] else ""
    pieces, report = [], []
    blocks = sum(not p.get("station") for p in lay["pieces"])
    away = {k: p["planet"] for k, p in enumerate(lay["pieces"]) if p.get("planet")}  # built on another planet
    here = [k for k in range(len(lay["pieces"])) if k not in away]
    for k, piece in enumerate(lay["pieces"]):
        own = [e for e in whole if e.col == k] + ([lay["signs"][k]] if k in lay.get("signs", {}) else [])
        ents = [Placed(e.name, e.x - piece["from"], e.y, e.direction, dict(e.extra), e.col) for e in own]
        ms = [m for m in lay["machines"] if m["col"] == k]
        names = [m["recipe"] for m in ms if not m["head"] and not m["helper"]]
        made = sorted({m["item"] for m in ms if m["head"]})
        shown = names or made
        station = piece.get("station")
        kind = f"{t['station']} {k + 1 - blocks}" if station else f"{t['segment']} {k + 1}"
        label = f"{kind}: " + ", ".join(_nice(n, req.lang) for n in shown[:3]) + ("…" if len(shown) > 3 else "")
        about = text
        if station:  # its own page says what comes by robots and which pipe to connect
            about = t["robots"].format(items=", ".join(_nice(n, req.lang) for n, _a in mall_stations.solids(station)))
            if port := piece.get("port"):
                about += "\n" + t["fluid_station"].format(f=_nice(port["name"], req.lang), p=_nice(station, req.lang), x=port["x"] - piece["from"] + 1, y=port["y"] + 1)
        if k not in away:  # things of another planet share one page, below
            pieces.append({"index": len(pieces) + 1, "blueprint": _bp_dict(ents, req.pole, label, about, shown or [m["recipe"] for m in ms])})
        report.append({"products": names, "heads": made, "helpers": [m["recipe"] for m in ms if m["helper"]], "machines": ms,
                       "columns": [k, k + 1], "width": piece["width"], **({"station": station} if station else {}),
                       **({"planet": away[k]} if k in away else {})})
    for planet in dict.fromkeys(away.values()):  # one page for each planet: all of it is pasted there at once
        cols = [k for k, w in away.items() if w == planet]
        left = lay["pieces"][cols[0]]["from"]
        mine = {*cols, *(lay["pieces"][k].get("joined", k) for k in cols)}
        ents = [Placed(e.name, e.x - left, e.y, e.direction, dict(e.extra), e.col) for e in whole if e.col in mine]
        made = [lay["pieces"][k]["station"] for k in cols]
        about = "\n".join([t["robots"].format(items=", ".join(dict.fromkeys(_nice(n, req.lang) for s in made for n, _a in mall_stations.solids(s)))),
                           *(_fluid_text(fl, req.lang, left) for fl in lay["fluids"] if fl.get("for") in made), *([t["cold"]] if planet == "aquilo" else [])])
        label = f"[planet={planet}] {PLANET_NAME.get(words.norm(req.lang), {}).get(planet, planet.capitalize())}: " + ", ".join(_nice(n, req.lang) for n in made)
        pieces.append({"index": len(pieces) + 1, "blueprint": _bp_dict(ents, req.pole, label, about, made)})
    # The whole is what stands here; only a list of nothing but things of other planets is copied as it is drawn
    there = here or range(len(lay["pieces"]))
    at_home = {-1, *there, *(lay["pieces"][k].get("joined", -1) for k in there)}
    names = [m["recipe"] for m in lay["machines"] if not m["head"] and not m["helper"] and m["col"] in at_home]
    asks = sorted({i for u in lay["units"] for i in u.asks} | {r["item"] for r in mall_stations.by_robots(req)})
    whole_text = f"Blueprint Studio — {len(names)} {t['products']}\n{text}" + (f"\n{t['chest']}: " + ", ".join(_nice(i, req.lang) for i in asks) if asks else "")
    for fl in lay.get("fluids", []):
        if here and fl.get("edge") == "station" and mall_stations.planet_of(fl["for"]):
            continue
        whole_text += "\n" + _fluid_text(fl, req.lang)
    whole_bp = _bp_dict([e for e in whole if e.col in at_home], req.pole, f"{t['whole']}: {len(names)} {t['products']}", whole_text, names)
    everything = sum(not m["head"] and not m["helper"] for m in lay["machines"])
    if req.add_to is not None:  # these are only the new blocks, not the whole mall
        added = t.get("added", TEXT["en"]["added"])
        whole_bp["label"] = f"{added}: {len(names)} {t['products']}"
    else:
        added = t["whole"]
    book = {"blueprint_book": {"item": "blueprint-book", "label": f"{added} ({everything})", "active_index": 0, "version": VERSION,
                               "blueprints": [{"index": 0, "blueprint": whole_bp}] + pieces}}
    stations_min = max((mall_stations.minutes(p, req) for p in mall_stations.stations(req)), default=0.0)
    fill_min = max(run_minutes(req, units_lay) if units_lay["units"] else 0.0, round(stations_min, 1))
    plan_min = max(fill_estimate(req, units_lay) if units_lay["units"] else 0.0, stations_min)
    needs = bring(req, lay["units"], lay["bus"])
    for (item, by), rate in mall_stations.bring(req).items():
        row = next((r for r in needs if r["item"] == item and r["by"] == by), None)
        if row:
            row["per_sec"] = round(row["per_sec"] + rate, 2)
        else:
            needs.append({"item": item, "by": by, "per_sec": round(rate, 2)})
    needs.sort(key=lambda r: (("belt", "chest", "pipe").index(r["by"]), -r["per_sec"], r["item"]))
    robots = by_robots(req, lay["units"], set(lay["notes"]) | lay.get("crowded", set()))
    for r in mall_stations.by_robots(req):
        row = next((x for x in robots if x["item"] == r["item"]), None)
        if row:
            row["for"] = sorted({*row["for"], *r["for"]})
        else:
            robots.append(r)
    out = {
        "ok": True, "layout": "blocks", "book": encode(book), "whole": encode({"blueprint": whole_bp}), "segments": report,
        "sources": lay["src"], "moved_to_chest": lay["notes"], "chest_items": asks, "problems": problems(req),
        "by_robots": robots, "bring": needs,
        "here_width": max((lay["pieces"][k]["from"] + lay["pieces"][k]["width"] for k in here), default=lay["width"]),  # without other planets
        "width": lay["width"], "height": lay["height"], "area": lay["width"] * lay["height"], "rows": 3, "columns": len(lay["pieces"]),
        "fill_minutes": fill_min, "plan_minutes": round(plan_min, 2), "bus": lay["bus"], "bus_text": text, "entries": lay["entries"], "quiet": lay["quiet"],
        "fluids": lay.get("fluids", []), "machines": lay["machines"], "view": view(lay, req),
        "entities": [{"name": e.name, "x": e.x, "y": e.y, "direction": e.direction, **({"recipe": e.extra["recipe"]} if "recipe" in e.extra else {}),
                      **({"type": e.extra["type"]} if "type" in e.extra else {})} for e in whole],
    }
    out["top"] = units_lay.get("cut", 0)
    out["test_minutes"] = test_minutes(out, req.fill_minutes)  # the limit the game gets, and the page names
    try:  # what the page keeps to add more things later; or why nothing can be added
        out["stands"] = standing(out).model_dump(mode="json")
    except NoAdding as exc:
        out["no_add"] = exc.code
    if blocks < len(lay["pieces"]):
        out["test_parts"] = _test_parts(req, lay, blocks)
    return out


def standing(built: dict[str, Any]) -> Standing:
    """What new blocks must know of a mall to go on from its east edge. ValueError says why they cannot."""
    if built.get("layout") != "blocks" or not built.get("bus"):
        raise NoAdding("why_add_layout", "only a mall made of blocks with belts can be made longer")
    if any(s.get("station") for s in built["segments"]):
        raise NoAdding("why_add_station", "stations stand at its east edge, in the way of its belts")
    if any(f.get("edge") == "east" for f in built.get("fluids", [])):
        raise NoAdding("why_add_fluid", "its lubricant pipe comes in at the east edge")
    w = built["width"]
    poles = [(int(e["x"]) - w, int(e["y"])) for e in built["entities"] if e["name"] in MALL_POLES and e["x"] > w - 10]
    return Standing(lanes={b["belt"]: b["lanes"] for b in built["bus"]}, made={b["belt"]: b["made"] for b in built["bus"]},
                    top=built.get("top", 0), width=w, height=built["height"], poles=poles)


def _test_parts(req: MallRequest, lay: dict[str, Any], blocks: int) -> list[dict[str, Any]]:
    """For the game: the blocks together and every station apart. Each goes on a surface of its own, because what one
    station needs of its planet (turbo belts: Vulcanus) another one forbids (fusion: Aquilo)."""
    from types import SimpleNamespace

    from bp_studio.rival_measure import conditions
    from bp_studio.rivals import encode

    parts = []
    groups = [(0, list(range(blocks)))] if blocks else []
    piped: dict[int, list[int]] = {}  # stations that share pipes are tested together: the pipe from outside joins one place
    for k, p in enumerate(lay["pieces"]):
        if "joined" in p:
            piped.setdefault(p["joined"], []).append(k)
        elif p.get("station"):
            groups.append((p["from"], [k]))
    groups += [(lay["pieces"][cols[0]]["from"], [*cols, mark]) for mark, cols in piped.items()]
    for left, cols in groups:
        ents = [Placed(e.name, e.x - left, e.y, e.direction, dict(e.extra), e.col) for e in lay["entities"] if e.col in cols]
        ms = [m for m in lay["machines"] if m["col"] in cols]
        station = lay["pieces"][cols[0]].get("station")
        made = [lay["pieces"][k]["station"] for k in cols if k >= 0 and lay["pieces"][k].get("station")]
        fluids = [f for f in lay["fluids"] if (f.get("for") in made if station else f.get("edge") in ("east", "south"))]
        need = conditions(SimpleNamespace(recipes=made, machines={k: m["machine"] for k, m in enumerate(ms)})) if station else []
        parts.append({
            "left": left, "station": bool(station), "bp": encode({"blueprint": _bp_dict(ents, req.pole, "test", "", [ms[0]["recipe"]])}),
            "width": int(math.ceil(max(e.x for e in ents) + 1)), "height": lay["height"], "conditions": need,
            # a station gets its fluid from an infinity pipe under its port; a pipe of the blocks that ends at the old
            # east edge is inside the layout now and is said to be joined
            "pipes": [{"x": f["x"] - left, "y": f["y"] + 1, "name": f["name"]} for f in fluids if station],
            "fluid_ends": [{"x": f["x"] - left, "y": f["y"]} for f in fluids if not station],
        })
    return parts


class MallJob:
    """A mall built in the background, so the page can show how the search goes (like the production line): the first
    layout at once, every narrower one at most every two seconds, the share of the time, the width and the tries."""

    PICTURE_EVERY = 2.0

    def __init__(self, req: MallRequest, job_id: str) -> None:
        self.req, self.id = req, job_id
        self.started = time.monotonic()
        self.share, self.width, self.tries = 0.0, None, 0
        self.trials, self.best_minutes = 0, None  # layouts tried for the number of machines, before the first picture
        self.picture: dict[str, Any] | None = None
        self.pictures = 0
        self.state, self.error = "running", None
        self.code: str | None = None  # why nothing can be added, for the page's own words
        self._stop = False
        self._shown_at = 0.0
        self._lock = threading.Lock()

    # what `mall_blocks.lay_out` calls
    def show(self, lay: dict[str, Any]) -> None:
        out = _blocks_result(self.req, lay)
        # the clock is read before the lock is taken: in the browser a look at it answers the page's waiting request
        # (`web._clock`), and `status` then asks for this lock on the same, only thread: it would never get it
        now = time.monotonic()
        with self._lock:
            self.picture, self.pictures, self._shown_at = out, self.pictures + 1, now
            self.width = out["width"]

    def wants_picture(self) -> bool:
        return time.monotonic() - self._shown_at >= self.PICTURE_EVERY

    def trying(self, best: float | None) -> None:
        self.trials, self.best_minutes = self.trials + 1, best

    def step(self, share: float, width: int, tries: int) -> None:
        self.share, self.width, self.tries = min(1.0, share), width, tries

    def stop(self) -> bool:
        return self._stop

    def ask_stop(self) -> None:
        self._stop = True

    def run(self) -> None:
        try:
            out = build(self.req, watch=self)
            with self._lock:
                self.picture, self.pictures = out, self.pictures + 1
                self.share, self.state = 1.0, "done"
                if out.get("ok"):
                    self.width = out["width"]
        except Exception as exc:  # noqa: BLE001 - the page says what went wrong
            self.code = getattr(exc, "code", None)
            self.state, self.error = "error", str(exc)

    def status(self, have: int = -1) -> dict[str, Any]:
        """Where the search is; the layout only when the page does not have this one yet."""
        seconds = round(time.monotonic() - self.started, 1)  # not under the lock, see `show`
        with self._lock:
            return {"id": self.id, "state": self.state, "error": self.error, "code": self.code, "share": round(self.share, 3), "width": self.width,
                    "tries": self.tries, "trials": self.trials, "best_minutes": self.best_minutes, "target": self.req.target_minutes, "seconds": seconds, "search_sec": self.req.search_sec,
                    "pictures": self.pictures, "result": self.picture if self.pictures != have else None}


def _build_wagon(req: MallRequest) -> dict[str, Any]:
    """The wagon mall (`mall_wagon.py`): stationary cargo wagons as shared filtered chests, in the same format as blocks."""
    from bp_studio import mall_wagon
    from bp_studio.rivals import encode

    lay = mall_wagon.lay_out(req)
    t = TEXT[words.norm(req.lang)]
    wt = mall_wagon.TEXT[words.norm(req.lang)]
    whole = lay["entities"]
    check_free(whole)
    text = bus_text(lay["bus"], req.lang) if lay["bus"] else ""
    pieces, report = [], []
    for k, piece in enumerate(lay["pieces"]):
        own = [e for e in whole if e.col == k]
        ents = [Placed(e.name, e.x - piece["from"], e.y, e.direction, dict(e.extra), e.col) for e in own]
        ms = [m for m in lay["machines"] if m["col"] == k]
        names = [m["recipe"] for m in ms if not m["head"] and not m["helper"]]
        helpers = [m["recipe"] for m in ms if m["helper"]]
        w_info = piece["wagon"]
        slot_desc = ", ".join(f"{_nice(s['item'], req.lang)} ×{s['slots']}" for s in w_info["slots"])
        about = "\n".join(p for p in [text, wt["slots_line"].format(u=w_info["used_slots"], m=w_info["max_slots"], items=slot_desc)] if p)
        label = f"{wt['wagon']} {k + 1}: " + ", ".join(_nice(n, req.lang) for n in names[:3]) + ("…" if len(names) > 3 else "")
        pieces.append({"index": k + 1, "blueprint": _bp_dict(ents, req.pole, label, about, ["cargo-wagon", *names[:3]])})
        report.append({
            "products": names,
            "heads": [],
            "helpers": helpers,
            "machines": ms,
            "columns": [k, k + 1],
            "width": piece["width"],
            "wagon": w_info,
        })
    names = [m["recipe"] for m in lay["machines"] if not m["head"] and not m["helper"]]
    asks = sorted({i for u in lay["units"] for i in u.asks})
    whole_text = f"Blueprint Studio — {len(names)} {t['products']}\n{text}" + (f"\n{t['chest']}: " + ", ".join(_nice(i, req.lang) for i in asks) if asks else "")
    whole_bp = _bp_dict(whole, req.pole, f"{t['whole']} ({wt['wagon'].lower()}): {len(names)} {t['products']}", whole_text, ["cargo-wagon", *names[:3]])
    book = {
        "blueprint_book": {
            "item": "blueprint-book",
            "label": f"{t['whole']} ({len(names)})",
            "active_index": 0,
            "version": VERSION,
            "blueprints": [{"index": 0, "blueprint": whole_bp}] + pieces,
        }
    }
    fill_min = lay["fill_minutes"]
    out = {
        "ok": True,
        "layout": "wagon",
        "book": encode(book),
        "whole": encode({"blueprint": whole_bp}),
        "segments": report,
        "wagons": lay["wagons"],
        "max_slots": lay["max_slots"],
        "sources": lay["src"],
        "moved_to_chest": lay["notes"],
        "chest_items": asks,
        "problems": problems(req),
        "by_robots": by_robots(req, lay["units"], set(lay["notes"])),
        "bring": bring(req, lay["units"], lay["bus"]),
        "here_width": lay["width"],
        "width": lay["width"],
        "height": lay["height"],
        "area": lay["width"] * lay["height"],
        "rows": 3,
        "columns": len(lay["pieces"]),
        "fill_minutes": fill_min,
        "plan_minutes": fill_min,
        "bus": lay["bus"],
        "bus_text": text,
        "entries": lay["entries"],
        "quiet": lay["quiet"],
        "fluids": [],
        "machines": lay["machines"],
        "view": view(lay, req),
        "entities": [
            {
                "name": e.name,
                "x": e.x,
                "y": e.y,
                "direction": e.direction,
                **({"recipe": e.extra["recipe"]} if "recipe" in e.extra else {}),
                **({"type": e.extra["type"]} if "type" in e.extra else {}),
            }
            for e in whole
        ],
    }
    out["test_minutes"] = test_minutes(out, req.fill_minutes)
    return out


def build(req: MallRequest, watch: Any = None) -> dict[str, Any]:
    """The whole mall and its pieces, as a book, with what the bus brings."""
    from bp_studio.rivals import encode

    if req.add_to is not None and req.layout != "blocks":
        raise NoAdding("why_add_layout", "only a mall made of blocks with belts can be made longer")
    if req.layout == "wagon":
        return _build_wagon(req)
    fell_back = False
    if req.layout == "blocks":
        out = _build_blocks(req, watch)
        if out is not None:
            return out
        # The blocks cannot hold this list: the long strip, said on the page. It has no pipe for lubricant, so what
        # takes it is left out with that reason (it was built without it, and nobody was told)
        fell_back = True
        req = req.model_copy(update={"layout": "strip"})
    bad = problems(req)
    if all(p.recipe in bad for p in req.products):  # nothing to lay out: the strip has no empty form
        return {"ok": False, "error": "no_products", "problems": bad}
    p, state = plan(req)
    if state is None or not state.cols:
        return {"ok": False, "error": "no_products", "problems": problems(req)}
    try:
        lay = lay_out(p, state, req)
    except NoPoles:  # two inserters out of reach of every free tile: another strip, a little longer, has them elsewhere
        lay = None
        for tries, near in ((80, True), (0, True), (0, False), (20, False)):
            p, state = plan(req, tries, near)
            try:
                lay = lay_out(p, state, req) if state is not None and state.cols else None
            except NoPoles:
                continue
            if lay is not None:
                break
        if lay is None or state is None:
            raise
    t = TEXT[words.norm(req.lang)]
    whole = lay["entities"]
    check_free(whole)
    C = len(state.cols)
    text = bus_text(lay["bus"], req.lang)
    pieces, report = [], []
    for k, (a, b) in enumerate(_pieces(lay, C, max(1, req.segment_machines // req.rows))):
        ents = [e for e in whole if a <= e.col < b]
        dx = -min(e.x for e in ents) + 0.5 if a > 0 else 0.0
        ents = [Placed(e.name, e.x + dx, e.y, e.direction, dict(e.extra), e.col) for e in ents]
        ms = [m for m in lay["machines"] if a <= m["col"] < b]
        names = [m["recipe"] for m in ms if not m["head"] and not m["helper"]]
        label = f"{t['segment']} {k + 1}: " + ", ".join(_nice(n, req.lang) for n in names[:3]) + ("…" if len(names) > 3 else "")
        pieces.append({"index": k + 1, "blueprint": _bp_dict(ents, req.pole, label, text, names or [m["recipe"] for m in ms])})
        report.append({"products": names, "heads": sorted({m["item"] for m in ms if m["head"]}), "helpers": [m["recipe"] for m in ms if m["helper"]],
                       "machines": ms, "columns": [a, b], "width": int(math.ceil(max(e.x for e in ents) - min(e.x for e in ents) + 1))})
    names = [m["recipe"] for m in lay["machines"] if not m["head"] and not m["helper"]]
    asks = sorted({i for u in p.units for i in u.asks})
    whole_text = f"Blueprint Studio — {len(names)} {t['products']}\n{text}" + (f"\n{t['chest']}: " + ", ".join(_nice(i, req.lang) for i in asks) if asks else "")
    whole_bp = _bp_dict(whole, req.pole, f"{t['whole']}: {len(names)} {t['products']}", whole_text, names)
    book = {"blueprint_book": {"item": "blueprint-book", "label": f"{t['whole']} ({len(names)})", "active_index": 0, "version": VERSION,
                               "blueprints": [{"index": 0, "blueprint": whole_bp}] + pieces}}
    missing = sorted({p.units[k].recipe for k in state.left | {k for k, _r in state.pending} if p.units[k].kind == "product"})
    return {
        "ok": True,
        "layout": "strip",
        "fell_back": fell_back,
        "book": encode(book),
        "whole": encode({"blueprint": whole_bp}),
        "segments": report,
        "sources": p.src,
        "moved_to_chest": p.notes,
        "chest_items": asks,
        "by_robots": by_robots(req, p.units, set(p.notes)),
        "bring": bring(req, p.units, lay["bus"]),
        "problems": {**problems(req), **{m: "no_room" for m in missing}},
        "width": lay["width"],
        "height": lay["height"],
        "area": lay["width"] * lay["height"],
        "rows": req.rows,
        "columns": C,
        "fill_minutes": round(req.fill_minutes * p.slower, 1),  # how long empty chests take to fill again
        "test_minutes": test_minutes({"fill_minutes": round(req.fill_minutes * p.slower, 1)}, req.fill_minutes),
        "bus": lay["bus"],
        "bus_text": text,
        "entries": lay["entries"],
        "quiet": lay["quiet"],
        "machines": lay["machines"],
        "view": view(lay, req),
        "entities": [{"name": e.name, "x": e.x, "y": e.y, "direction": e.direction, **({"recipe": e.extra["recipe"]} if "recipe" in e.extra else {}),
                      **({"type": e.extra["type"]} if "type" in e.extra else {})} for e in whole],
    }


def view(lay: dict[str, Any], req: MallRequest) -> dict[str, Any]:
    """The mall in the form the page draws layouts of the production line in (`static/canvas.js`, `drawSvg`).

    The same drawing then works for both: zoom and moving, belts as coloured ribbons, inserter arrows, power, the panels
    with what comes in on the left (here: the two lanes of each bus belt)."""
    entries = {(int(k.split(",")[0]), int(k.split(",")[1])): lanes for k, lanes in lay["entries"].items()}
    out = []
    for e in lay["entities"]:
        n = e.name
        if n in MACHINES:
            w = h = MACHINES[n].width
            role = "primary"
        elif "splitter" in n:
            w, h = (1, 2) if e.direction in (EAST, WEST) else (2, 1)
            role = "in_belt"
        elif "belt" in n:
            w = h = 1
            role = "in_belt"
        elif "inserter" in n:
            w = h = 1
            role = "inserter"
        elif "pole" in n:
            w = h = 1
            role = "pole"
        elif n == "lightning-rod":
            w = h = 1
            role = "rod"
        elif n == "display-panel":
            w = h = 1
            role = "signpost"  # the port of a station: which fluid to connect
        elif n in ("pipe", "pipe-to-ground"):
            w = h = 1
            role = "pipe"  # drawn as pipes that join each other and the machines, as on the production line
        elif n == "straight-rail":
            w = h = 2
            role = "rail"
        elif n == "cargo-wagon":
            w, h = (6, 2) if e.extra.get("orientation") == 0.25 else (2, 6)
            role = "wagon"
        else:
            w = h = 1
            role = "requester" if "requester" in n else "chest"
        x, y = int(math.floor(e.x - w / 2 + 1e-6)), int(math.floor(e.y - h / 2 + 1e-6))
        d: dict[str, Any] = {"name": n, "x": x, "y": y, "width": w, "height": h, "direction": e.direction or 0, "role": role,
                             "recipe": e.extra.get("recipe"), "io_type": e.extra.get("type"), "modules": {}, "icon_type": "item"}
        if role == "wagon":
            inv = e.extra.get("inventory") or {}
            filt_counts: Counter[str] = Counter(f["name"] for f in inv.get("filters") or [] if f.get("name"))
            d["wagon"] = {"used_slots": int(inv.get("bar") or len(inv.get("filters") or [])), "max_slots": lay.get("max_slots", 40),
                          "distinct": len(filt_counts), "slots": [{"item": i, "slots": c} for i, c in filt_counts.items()]}
        if "control_behavior" in e.extra:
            d["condition"] = {"keeps": e.extra["control_behavior"]["circuit_condition"]["constant"]}
        rec = RECIPES.get(e.extra.get("recipe") or "")
        if role == "primary" and rec:
            # where the fluid goes into the machine (the same ports the production line shows)
            wet = [name for name, _a, kind in rec.ingredients if kind == "fluid"]
            if wet:
                d["fluids"] = [{"x": px, "y": py, "d": pd, "item": wet[0], "out": False}
                               for px, py, pd in get_fluidbox_ports(n, x, y, e.direction or 0, "input")]
        if role == "signpost":
            d.update({"icon_name": e.extra["icon"]["name"], "icon_type": "fluid", "text": e.extra.get("text")})
        lanes = entries.get((x, y))
        if lanes and "belt" in n:
            items = [i for i in lanes if i]
            d["icon_name"] = items[0] if items else None
            d["text"] = " | ".join(_nice(i, req.lang) for i in items) or None
            if len(items) > 1:
                d["icons"] = items  # the badge shows both lanes as pictures
        out.append(d)
    return {
        "variant_id": "mall", "tile_width": lay["width"], "tile_height": lay["height"], "entities": out,
        "pole_specs": {k: {"supply": p.supply_area_size, "reach": p.wire_reach} for k, p in POLES.items()},
        "byproducts_per_sec": {}, "cells": [], "stages": [],
        # the drawing says "in" at the port of a station, not "out"
        "raw_inputs_per_sec": {e["icon_name"]: 0 for e in out if e["role"] == "signpost"},
    }


def table(req: MallRequest) -> list[dict[str, Any]]:
    """Every ingredient of the list: how many products use it, the suggestion and the choice in force."""
    if req.add_to is not None:
        return _table_beside(req)
    count = uses(req)
    hint = suggest(req)
    src = sources(req, as_chosen=True)
    rows = []
    for i in src:
        suggested, why = hint.get(i, (src[i], "needed_inside"))
        if i not in req.sources and src[i] != suggested:  # moved to a belt because something made at the start needs it
            suggested, why = src[i], "needed_inside"
        rows.append({"item": i, "uses": count.get(i, 0), "suggested": suggested, "why": why, "source": src[i], "can_make": _maker(i, req.machine) is not None})
    rows.sort(key=lambda r: _step(r["item"]))
    return rows


def _table_beside(req: MallRequest) -> list[dict[str, Any]]:
    """The table of new blocks: what the belts of the standing mall bring is settled; anything else comes on an empty
    lane or a new belt, or from a chest (the machines that make parts stand in the old mall)."""
    from bp_studio import mall_blocks

    old = req.add_to
    assert old is not None
    there = {i for lanes in old.lanes.values() for i in lanes if i}
    count = uses(req)
    chosen = mall_blocks._standing_lanes(req)[0]
    hint = mall_blocks._standing_lanes(req.model_copy(update={"sources": {}}))[0]
    rows = []
    for i in chosen:
        stands = i in there
        rows.append({"item": i, "uses": count.get(i, 0), "suggested": chosen[i] if stands else hint[i],
                     "why": "stands" if stands else "add_belt" if hint[i] == "belt" else "add_chest",
                     "source": chosen[i], "can_make": False, "stands": stands})
    rows.sort(key=lambda r: _step(r["item"]))
    return rows


PLATES = {"iron-plate", "copper-plate", "steel-plate", "stone-brick", "plastic-bar", "sulfur"}


def _step(item: str) -> tuple[int, str, str, str]:
    """Where an ingredient stands on the way from plates to machines: plates first, then what is made of them, then what is
    made of that. Inside one step as in the menus of the game."""
    from draftsman.data import items

    def deep(name: str, above: frozenset[str] = frozenset()) -> int:
        made = RECIPES.get(name)  # also what no mall makes (a processing unit): it still stands high
        if made is None or name in above or name in PLATES:
            return 0
        return 1 + max((deep(n, above | {name}) for n, _a, k in made.ingredients if k == "item"), default=0)

    raw = items.raw.get(item, {})
    return deep(item), "" if raw.get("subgroup") == "raw-material" else raw.get("subgroup", ""), raw.get("order", ""), item


# ---------------------------------------------------------------- the game

NOBODY_MAKES = "space-science-pack"  # the measuring scenario wants one product to count; a mall has none


def test_minutes(built: dict[str, Any], fill_minutes: float) -> float:
    """The most game time a test in the game may take; the page says the same number.

    The game ends by itself once every chest is full, so a long limit costs nothing; 1.5x the estimate cut a mall with
    assembler 3 short at 28 minutes (22 of 25 full, 4.14.8)."""
    return round(max(fill_minutes, built.get("fill_minutes") or 0.0, built.get("plan_minutes") or 0.0, 1.2) * 2.5, 2)


def verify(built: dict[str, Any], fill_minutes: float = 10.0, need: int = 3, fast: bool = True, stop: Callable[[], bool] | None = None) -> dict[str, Any]:
    """Run the whole mall in Factorio: belts fed lane by lane as planned, requester chests kept full.

    The game runs one and a half times the time an empty chest should take to fill. Passes when every product chest
    is full, or its machine made at least `need` items and waits for nothing; `full` says which chests filled.
    Each machine comes back with what it made and what it waited for."""
    from bp_studio.rival_measure import measure

    lane_items = sorted({i for lanes in built["entries"].values() for i in lanes if i})
    base = {"target": NOBODY_MAKES, "kind": "item", "waste": [], "keep_belts": True}
    parts = built.get("test_parts") or [{"left": 0, "station": False, "bp": built["whole"], "width": built["width"], "height": built["height"]}]
    items = []
    for k, part in enumerate(parts):
        left = part["left"]
        mine = [m for piece in built["segments"] for m in piece["machines"] if bool(m.get("size")) == part["station"]
                and (not part["station"] or left <= m["x"] < left + part["width"])]
        items.append({**base, "id": f"mall{k}", "bp": part["bp"], "external": [] if part["station"] else lane_items,
                      "width": part["width"], "height": part["height"], "conditions": part.get("conditions", []),
                      "pipes": part.get("pipes", []), "fluid_ends": part.get("fluid_ends", []),
                      "overrides": {} if part["station"] else {**built.get("quiet", {}), **built["entries"]},
                      # product chests the game watches: when the first item came, half full, full (4.14.5; blocks only know them)
                      "fill": [{"x": m["chest"][0] - left, "y": m["chest"][1], "name": RECIPES[m["recipe"]].results[0][0], "count": m["holds"]}
                               for m in mine if m.get("chest") and m.get("holds")]})
    total = int((built.get("test_minutes") or test_minutes(built, fill_minutes)) * 3600)
    # Only the chest times matter when fast: chests looked at every 5 s and the game ends once all are full (4.14.5: the
    # test took 1.5 times the estimate every time); what machines wait for is counted in the second half
    timed = any(i["fill"] for i in items)
    how = dict(warmup=total // 2, measure_ticks=total - total // 2, fill_every=300, stop_when_full=True) if fast and timed \
        else dict(warmup=max(3600, total - 7200), measure_ticks=7200)
    try:
        run = measure(items, stop=stop, **how)
    except subprocess.TimeoutExpired:  # the game was still running after the longest wait and was closed
        return {"ok": False, "error": "timeout", "machines": []}
    if not run["ok"] or not run["results"]:
        return {"ok": False, "error": run.get("error") or "no result", "machines": []}
    bad = next((r["error"] for r in run["results"] if r.get("error")), None)
    if bad:
        return {"ok": False, "error": bad, "machines": []}
    # back to the places of the whole mall
    res = {"machines": [], "fill": [], "failed": 0, "failed_names": [], "stopped_at": None}
    for part, r in zip(parts, run["results"]):
        res["machines"] += [{**m, "x": m["x"] + part["left"]} for m in r["machines"]]
        res["fill"] += [{**f, "x": f["x"] + part["left"]} for f in r.get("fill") or []]
        res["failed"] += r.get("failed", 0)
        res["failed_names"] += r.get("failed_names", [])
        res["stopped_at"] = r.get("stopped_at")
    seen = {(m["x"], m["y"]): m for m in res["machines"]}
    minute = lambda tick: round(tick / 3600.0, 1) if tick is not None and tick >= 0 else None  # noqa: E731
    chests = {(f["x"], f["y"]): f for f in res.get("fill") or []}
    out = []
    for k, piece in enumerate(built["segments"]):
        for m in piece["machines"]:
            mid = m.get("size", 3) // 2
            got = seen.get((m["x"] + mid, m["y"] + mid), {})
            made = int(got.get("made") or 0)  # finished crafts; a craft may give more than one piece
            # a station's machine may give half as much again (foundry, electromagnetic plant)
            pieces = int(made * m.get("per_craft", RECIPES[m["recipe"]].results[0][1])) if m["recipe"] in RECIPES else made
            short = sorted((got.get("short") or {}).keys()) if isinstance(got.get("short"), dict) else []
            light = m["head"] or m["helper"]
            # in pieces, as `made`: "capacity" counts crafts, and a craft may give two (belts, cable, rails)
            holds = m.get("holds") or m["capacity"] * RECIPES[m["recipe"]].results[0][1]
            c = chests.get(tuple(m["chest"])) if m.get("chest") else None
            out.append({"segment": k + 1, "recipe": m["recipe"], "head": m["head"], "helper": m["helper"], "made": pieces, "in_chest": min(pieces, holds) if not light else None, "short": short,
                        "working_pct": round(float(got.get("working_pct") or 0.0), 1),
                        "ok": made >= 1 if light else pieces >= holds or (c or {}).get("full", -1) >= 0 or (made >= need and not short),
                        "full": not light and (pieces >= holds or (c or {}).get("full", -1) >= 0),
                        # minutes of game time until its chest had a first item, was half full, full (None: not in time)
                        "first_min": minute(c.get("first")) if c else None, "half_min": minute(c.get("half")) if c else None,
                        "full_min": minute(c.get("full")) if c else None})
    watched = [m for m in out if not m["head"] and not m["helper"] and m["first_min"] is not None or m.get("full_min") is not None]
    fulls = [m["full_min"] for m in out if not m["head"] and not m["helper"]]
    timed = bool(chests)
    return {# the chests decide: a spare part machine that made nothing is no fault, a product that starves short of full is
            "ok": all(m["ok"] for m in out if not m["head"] and not m["helper"]) and res.get("failed", 0) == 0, "error": None, "failed": res.get("failed", 0),
            "failed_names": res.get("failed_names", []), "machines": out, "elapsed_sec": run.get("elapsed_sec"),
            "game_min": round(float(res.get("stopped_at") or total) / 3600.0, 1), "timed": timed and bool(watched),
            # the last chest to fill; None when one did not fill in the game time
            "all_full_min": max(fulls) if timed and fulls and all(f is not None for f in fulls) else None,
            "full_count": sum(1 for f in fulls if f is not None) if timed else None, "estimate_min": built.get("fill_minutes")}
