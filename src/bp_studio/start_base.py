"""The first base: mines, laboratories, and a starter kit that joins them with smelting, red science and power.

Placed by rule, like the power plants. Nothing here needs Logistics: no splitters and no undergrounds, so everything can be
built as soon as Automation, electric drills and steam power are there. Two things share one belt by joining it from both
sides: a belt that joins from the side fills the near lane only, so neither can take the room of the other.

mine   Rows of electric drills on both sides of a belt. A pole in every second gap reaches four drills.

          D D D p D D D D D D p      D: drill, facing the belt
          > > > > > > > > > > >
          D D D   D D D D D D

labs   Laboratories on both sides of one belt (up to two kinds of packs, one on each lane) or two belts (up to four kinds).

kit    Separate pieces, because ore, coal and water lie apart: the mines, the power plant, and one block with everything else.
       The block, from left to right: furnaces for iron above and for copper below one belt of coal; red science, where one
       machine for gears hands them straight to its neighbours; laboratories.

scrap  The start on Fulgora: scrap recycled, the wanted things out, all the rest destroyed (`scrap.py`).
crushers  A row of crushers for one kind of asteroid on a space platform (`crushers.py`).
oilfuel  Solid fuel straight from crude oil (`fuel_refinery.py`).
"""

from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Any, Literal, get_args

from pydantic import BaseModel, Field

from bp_studio import fuel_refinery, scrap
from bp_studio.catalog import BELTS
from bp_studio.models import BlueprintVariant, Direction21, StudioConfig
from bp_studio.power_plants import FUEL_MJ, SIZE, E, N, PowerPlant, S, W, _Ground, blueprint_of as plant_blueprint, build_plant

BaseKind = Literal["mine", "labs", "kit", "scrap", "crushers", "oilfuel"]
Asteroid = Literal["metallic", "carbonic", "oxide"]
KINDS: tuple[BaseKind, ...] = get_args(BaseKind)
Ore = Literal["iron-ore", "copper-ore", "coal", "stone"]
ORES: tuple[Ore, ...] = get_args(Ore)
PACKS = ("automation-science-pack", "logistic-science-pack", "military-science-pack", "chemical-science-pack")
RED = PACKS[0]
MineBelt = Literal["transport-belt", "fast-transport-belt", "express-transport-belt"]
Side = Literal["east", "south", "west", "north"]
SIDES: tuple[Side, ...] = get_args(Side)

DRILL, LAB, FURNACE, MAKER = "electric-mining-drill", "lab", "stone-furnace", "assembling-machine-1"
ARM, LONG, POLE = "inserter", "long-handed-inserter", "small-electric-pole"
SIZE.update({DRILL: (3, 3), LAB: (3, 3), FURNACE: (2, 2), MAKER: (3, 3)})
DRILL_RATE = 0.5  # of iron, copper, coal and stone alike, per second
SMELT_RATE = 0.3125  # plates per second of a stone furnace
MAKER_SPEED = 0.5
PACK_RATE = MAKER_SPEED / 5  # red packs per second of one machine
KW = {DRILL: 90.0, LAB: 60.0, MAKER: 77.5, ARM: 13.6, LONG: 18.4}
FURNACE_KW = 90.0
RESEARCH_SEC = 30.0  # most technologies of the first hours take this long

LIMITS = {"mine": (0.5, 90.0), "labs": (0.05, 3.0), "kit": (0.1, 1.5), "scrap": scrap.LIMITS, "crushers": (0.5, 22.5), "oilfuel": (0.5, 45.0)}


class BaseError(ValueError):
    """The wanted thing cannot be built; the text is for the user."""


@dataclass
class Block:
    """One blueprint. `makes`: what the test in the game counts."""

    name: str
    variant: BlueprintVariant
    counts: dict[str, int]
    ports: list[dict[str, Any]]
    makes: dict[str, float]
    power_mw: float
    notes: dict[str, Any] = field(default_factory=dict)
    key: str = ""  # what the page calls it
    icon: str = RED  # the icon of its blueprint

    @property
    def config(self) -> StudioConfig:
        return StudioConfig(target_recipe=self.icon, target_items_per_sec=1.0)

    def summary(self) -> dict[str, Any]:
        v = self.variant
        more = {k: n for k, n in self.notes.items() if k != "plant"}
        return {**more, "key": self.key, "name": self.name, "width": v.tile_width, "height": v.tile_height, "counts": self.counts, "ports": self.ports, "makes": self.makes,
                "power_mw": self.power_mw}


class BaseRequest(BaseModel):
    """What the page and the assistants ask for. `per_sec`: ore of the mine, or packs of each kind that are used up, or scrap;
    crushers and oilfuel: what they make."""

    kind: BaseKind = "kit"
    per_sec: float = 0.5
    ore: Ore = "iron-ore"
    belt: MineBelt = "transport-belt"
    patch_width: int = Field(32, ge=5, le=400)  # tiles of ore along the belt
    packs: list[str] = Field(default_factory=lambda: [RED], min_length=1, max_length=4)
    research_sec: float = Field(RESEARCH_SEC, ge=5, le=120)
    exit: Side = "east"
    outputs: list[str] = Field(default_factory=lambda: [scrap.HOLMIUM], max_length=12)  # scrap: what leaves; holmium always does
    asteroid: Asteroid = "metallic"  # crushers

    def build(self) -> list[Block]:
        low, high = LIMITS[self.kind]
        if not (math.isfinite(self.per_sec) and low <= self.per_sec <= high):
            raise BaseError(f"{self.kind}: from {low:g} to {high:g} per second, not {self.per_sec:g}")
        if self.kind == "mine":
            return [_called("mine", mine(self.ore, self.per_sec, self.belt, self.patch_width, self.exit))]
        if self.kind == "labs":
            return [_called("labs", labs(self.per_sec, self.packs, self.research_sec, self.exit))]
        if self.kind == "scrap":
            try:
                return [_called("scrap", scrap_block(self.per_sec, self.outputs))]
            except scrap.ScrapError as exc:
                raise BaseError(str(exc)) from exc
        if self.kind == "crushers":
            from bp_studio import crushers  # it needs Block of this module

            return [crushers.build(self.asteroid, self.per_sec)]
        if self.kind == "oilfuel":
            return [oilfuel_block(self.per_sec, self.belt)]
        return kit(self.per_sec, self.research_sec, self.patch_width)


def scrap_block(per_sec: float, outputs: list[str]) -> Block:
    p, v, ports = scrap.build(per_sec, outputs)
    counts: dict[str, int] = {}
    for e in v.entities:
        counts[e.name] = counts.get(e.name, 0) + 1
    makes = {name: round(per_sec * scrap.ODDS[name], 4) for name in p.outputs}
    return Block("scrap recycling", v, counts, ports, makes, v.power_mw, {"outputs": p.outputs}, icon="iron-gear-wheel")


def oilfuel_block(per_sec: float, belt: str) -> Block:
    f = fuel_refinery.build(per_sec, belt)
    return Block("solid fuel from oil", f.variant, f.counts, f.ports, {fuel_refinery.FUEL: per_sec}, round(f.uses_mw, 3), {"plant": f}, key="oilfuel", icon=fuel_refinery.FUEL)


def _called(key: str, b: Block) -> Block:
    b.key = key
    return b


def _turned(g: _Ground, times: int) -> _Ground:
    """The same turned clockwise by quarters. Everything here is square or one tile, so only places and directions change."""
    for _ in range(times):
        out = _Ground()
        for e in g.things:
            out._take(e.model_copy(update={"x": -e.y - e.height, "y": e.x, "width": e.height, "height": e.width,
                                           "direction": e.direction if e.role == "pole" or e.name == LAB else Direction21((e.direction.value + 4) % 16)}))
        out.ports = [{**p, "x": -p["y"] - 1, "y": p["x"], "dx": -p["dy"], "dy": p["dx"]} for p in g.ports]
        g = out
    return g


def _block(name: str, g: _Ground, makes: dict[str, float], notes: dict[str, Any] | None = None, turn: Side = "east") -> Block:
    g = _turned(g, SIDES.index(turn))
    x0, y0, x1, y1 = g.box()
    things = [e.model_copy(update={"x": e.x - x0, "y": e.y - y0}) for e in g.things]
    ports = [{**p, "x": p["x"] - x0, "y": p["y"] - y0} for p in g.ports]
    counts: dict[str, int] = {}
    for e in things:
        counts[e.name] = counts.get(e.name, 0) + 1
    power = sum(KW.get(n, 0.0) * c for n, c in counts.items()) / 1000
    into: dict[str, float] = {}
    for p in ports:
        if p["way"] == "in":
            into[p["name"]] = round(into.get(p["name"], 0.0) + p["per_sec"], 4)
    v = BlueprintVariant(variant_id=f"base-{name}", path_name=name, path_tagline="", strategy_tag=f"base|{name}|none", entities=things,
                         tile_width=x1 - x0, tile_height=y1 - y0, occupied_tiles=len(g.at), items_per_sec=round(sum(makes.values()), 4), power_mw=round(power, 3),
                         beacons_avg=0.0, max_belt_load_pct=0.0, raw_inputs_per_sec=into)
    return Block(name, v, counts, ports, makes, round(power, 3), notes or {})


# --- mine -------------------------------------------------------------------------------------------------------------

def _drill_columns(count: int) -> tuple[list[int], list[int]]:
    """Where the drills of one side stand and the gaps with poles: every drill has a pole beside it."""
    xs = [3 * k + (k + 1) // 2 for k in range(count)]
    return xs, [7 * j + 3 for j in range(count // 2 + count % 2)]


def mine(ore: Ore, per_sec: float, belt: str = "transport-belt", patch_width: int = 32, exit_side: Side = "east") -> Block:
    if ore not in ORES:
        raise BaseError(f"unknown ore: {ore}; one of {', '.join(ORES)}")
    lane = BELTS[belt].items_per_sec / 2
    drills = math.ceil(per_sec / DRILL_RATE - 1e-9)
    most = max(1, sum(1 for x in _drill_columns(200)[0] if x + 3 <= patch_width))  # columns that fit on the ore
    columns = min(most, int(lane / DRILL_RATE + 1e-9))
    rows = math.ceil(drills / (2 * columns))
    shares = [drills // rows + (k < drills % rows) for k in range(rows)]
    long = max(_drill_columns(math.ceil(n / 2))[0][-1] + 3 for n in shares)
    # all rows on one belt: the others join the last one from the side, onto one lane that also carries half of its own
    joined = rows > 1 and (sum(shares[:-1]) + math.ceil(shares[-1] / 2)) * DRILL_RATE <= lane + 1e-9
    if joined:  # the belt that collects the rows runs past the last pole
        long = max(long, max(_drill_columns(math.ceil(n / 2))[1][-1] + 1 for n in shares))
    g = _Ground()
    for r, n in enumerate(shares):
        y = 7 * r
        xs, poles = _drill_columns(math.ceil(n / 2))
        for k in range(n):
            lower = k % 2 == 1
            g.put(DRILL, xs[k // 2], y + 4 if lower else y, N if lower else S)
        for x in poles:
            g.pole(x, y + 2, POLE)
        down = joined and r < rows - 1
        for x in range(long):
            g.put(belt, x, y + 3, E, "out_belt")
        if joined:
            g.put(belt, long, y + 3, S if down else E, "out_belt")
            if down:
                for k in range(y + 4, y + 10):
                    g.put(belt, long, k, S, "out_belt")
        if not down:
            g.port("out", ore, "item", long if joined else long - 1, y + 3, E, (drills if joined else n) * DRILL_RATE)
    g.join_poles(POLE)
    made = drills * DRILL_RATE
    x0, y0, x1, y1 = g.box()
    size = (long + 2, y1 - y0 + 2)  # a drill reaches one tile further than it stands
    return _block(f"{ore} mine", g, {ore: made}, {"drills": drills, "rows": rows, "ore_needed": list(size if exit_side in ("east", "west") else size[::-1])}, exit_side)


# --- laboratories -----------------------------------------------------------------------------------------------------

def _lab_columns(g: _Ground, x0: int, middle: int, count: int, belt: str) -> int:
    """Laboratories above and below one belt in row `middle`; returns the first free column."""
    columns = math.ceil(count / 2)
    for k in range(count):
        x, lower = x0 + 3 * (k // 2), k % 2 == 1
        g.put(LAB, x, middle + 2 if lower else middle - 4)
        g.inserter(ARM, x + 1, middle + 1 if lower else middle - 1, N if lower else S)
    for c in range(0, columns, 2):  # one pole for two laboratories of a side
        for y in (middle - 1, middle + 1):
            g.pole(x0 + 3 * c + 2, y, POLE)
    for x in range(x0, x0 + 3 * columns - 1):
        g.put(belt, x, middle, E, "in_belt")
    return x0 + 3 * columns


def labs(per_sec: float, packs: list[str], research_sec: float = RESEARCH_SEC, exit_side: Side = "east") -> Block:
    packs = list(dict.fromkeys(packs))
    if bad := [p for p in packs if p not in PACKS]:
        raise BaseError(f"unknown or later science pack: {', '.join(bad)}; any of {', '.join(PACKS)}")
    if not 1 <= len(packs) <= 4:
        raise BaseError("from one to four kinds of science packs")
    count = math.ceil(per_sec * research_sec - 1e-6)
    belt = "transport-belt"
    g = _Ground()

    def two(x: int, y: int, above: str, below: str) -> None:
        """A belt that starts at x, y and gets one kind of packs from each side."""
        g.put(belt, x, y - 1, S, "in_belt")
        g.put(belt, x, y, E, "in_belt")
        g.put(belt, x, y + 1, N, "in_belt")
        g.port("in", above, "item", x, y - 1, W, used)
        g.port("in", below, "item", x, y + 1, W, used)

    used = count / research_sec
    if len(packs) <= 2:
        _lab_columns(g, 0, 4, count, belt)
        if len(packs) == 1:
            g.port("in", packs[0], "item", 0, 4, W, used)
        else:
            two(-1, 4, *packs)
    else:  # two belts side by side: the near one by a short arm, the far one by a long one
        columns = math.ceil(count / 2)
        for k in range(count):
            x, lower = 3 * (k // 2), k % 2 == 1
            g.put(LAB, x, 7 if lower else 0)
            y, side = (6, N) if lower else (3, S)
            g.inserter(ARM, x, y, side)
            g.inserter(LONG, x + 2, y, side)
            g.pole(x + 1, y, POLE)
        for x in range(3 * columns):
            for y in (4, 5):
                g.put(belt, x, y, E, "in_belt")
        for x, y, way in ((-2, 2, E), (-1, 2, S), (-1, 3, S), (-1, 4, E), (-2, 7, E), (-1, 7, N), (-1, 6, N), (-1, 5, E)):
            g.put(belt, x, y, way, "in_belt")
        two(-3, 2, packs[0], packs[1])
        if len(packs) == 4:
            two(-3, 7, packs[2], packs[3])
        else:
            g.put(belt, -3, 7, E, "in_belt")
            g.port("in", packs[2], "item", -3, 7, W, used)
    g.join_poles(POLE)
    return _block("labs", g, {p: used for p in packs}, {"labs": count, "research_sec": research_sec}, exit_side)


# --- starter kit ------------------------------------------------------------------------------------------------------

def _furnaces(g: _Ground, iron: int, copper: int, belt: str, per_sec: float) -> int:
    """Rows 0-12: iron plates, iron ore, arms, furnaces, arms, coal, and the same mirrored for copper. Returns the first free column."""
    def spots(count: int) -> tuple[list[int], list[int]]:
        return [2 * k + (k + 1) // 2 for k in range(count)], [5 * j + 2 for j in range((count + 1) // 2)]

    long = max(end for count in (iron, copper) for end in (spots(count)[0][-1] + 2, spots(count)[1][-1] + 1))  # past the last pole too
    for count, item, ore, up in ((iron, "iron-plate", "iron-ore", True), (copper, "copper-plate", "copper-ore", False)):
        row = (lambda y: y) if up else (lambda y: 12 - y)
        out, back = (N, S) if up else (S, N)
        xs, poles = spots(count)
        for x in xs:
            g.put(FURNACE, x, 3 if up else 8, recipe=item)
            g.inserter(ARM, x, row(2), out)  # the ore
            g.inserter(LONG, x + 1, row(2), back)  # the plates, over the ore
            g.inserter(ARM, x, row(5), back)  # the coal
        for x in poles:
            g.pole(x, row(2), POLE)
            g.pole(x, row(5), POLE)
        for x in range(xs[-1] + 1):
            g.put(belt, x, row(1), E, "in_belt")
        for x in range(1, long):
            g.put(belt, x, row(0), E, "in_belt")
        g.port("in", ore, "item", 0, row(1), W, per_sec * (2 if up else 1))
    for x in range(max(spots(iron)[0][-1], spots(copper)[0][-1]) + 1):
        g.put(belt, x, 6, E, "in_belt")
    g.port("in", "coal", "item", 0, 6, W, 3 * per_sec / SMELT_RATE * FURNACE_KW / 1000 / FUEL_MJ["coal"])
    return long


def _to_the_middle(g: _Ground, x: int, belt: str, lower: bool = True) -> None:
    """The belts of rows 0 and 12 meet in row 6, each on a lane of its own."""
    for y in range(6):
        g.put(belt, x, y, S, "in_belt")
        if lower:
            g.put(belt, x, 12 - y, N, "in_belt")
    g.put(belt, x, 6, E, "in_belt")


def _science(g: _Ground, x0: int, count: int, belt: str) -> tuple[int, bool]:
    """Red science above and below row 6, which brings iron on one lane and copper on the other. Returns (free column, anything below)."""
    halves = [2] * (count // 2) + [1] * (count % 2)  # pairs of machines around one that makes gears
    end = x0 + 11 * math.ceil(len(halves) / 2) - (4 if len(halves) % 2 and halves[-1] == 1 else 0)
    for k, n in enumerate(halves):
        x, up = x0 + 11 * (k // 2), k % 2 == 0
        row = (lambda y: y) if up else (lambda y: 12 - y)
        out, back = (N, S) if up else (S, N)
        top = 2 if up else 8
        g.put(MAKER, x + 4, top, recipe="iron-gear-wheel")
        g.inserter(ARM, x + 5, row(5), back)
        for left in (True, False)[:n]:
            m = x if left else x + 8
            g.put(MAKER, m, top, recipe=RED)
            g.inserter(ARM, m + 1, row(5), back)  # copper
            g.inserter(ARM, x + 3 if left else x + 7, row(3), E if left else W)  # gears from the neighbour
            g.inserter(ARM, m + 1, row(1), back)
        for px in (x + 3, x + 7)[:n]:
            g.pole(px, 5, POLE)
            g.pole(px, row(1), POLE)
    for x in range(x0, end - 1):
        g.put(belt, x, 6, E, "in_belt")
    below = len(halves) > 1
    for x in range(x0 + 1, end):
        g.put(belt, x, 0, E, "in_belt")
        if below:
            g.put(belt, x, 12, E, "in_belt")
    return end, below


def first_base(per_sec: float, research_sec: float = RESEARCH_SEC) -> Block:
    """Ore and coal in, research out."""
    belt = "transport-belt"
    makers = math.ceil(per_sec / PACK_RATE - 1e-6)
    made = makers * PACK_RATE
    g = _Ground()
    x = _furnaces(g, math.ceil(2 * made / SMELT_RATE - 1e-6), math.ceil(made / SMELT_RATE - 1e-6), belt, made)
    _to_the_middle(g, x, belt)
    x, below = _science(g, x + 1, makers, belt)
    _to_the_middle(g, x, belt, below)
    count = math.ceil(made * research_sec - 1e-6)
    _lab_columns(g, x + 1, 6, count, belt)
    g.join_poles(POLE)
    return _block("first base", g, {RED: round(made, 4)}, {"labs": count, "research_sec": research_sec})


def kit(per_sec: float, research_sec: float = RESEARCH_SEC, patch_width: int = 32) -> list[Block]:
    """In the order to build them: coal and power first, for without power nothing else runs."""
    base = first_base(per_sec, research_sec)
    into = base.variant.raw_inputs_per_sec
    iron, copper = (mine(o, into[o], patch_width=patch_width) for o in ("iron-ore", "copper-ore"))
    coal = mine("coal", into["coal"], patch_width=patch_width)
    need = base.power_mw + iron.power_mw + copper.power_mw + coal.power_mw
    # the mine of the power plant runs on its power too
    for _ in range(4):
        plant = build_plant("steam", max(1.0, need))
        fuel = mine("coal", plant.supplies()["coal"], patch_width=patch_width)
        need = base.power_mw + iron.power_mw + copper.power_mw + coal.power_mw + fuel.power_mw
        if plant.planned_mw >= need:
            break
    fuel.name, coal.name = "coal mine for power", "coal mine for furnaces"
    power = Block("power plant", plant.variant, plant.counts, plant.ports, {}, 0.0, {"planned_mw": plant.planned_mw, "needed_mw": round(need, 2), "first_coal": 10 * plant.counts["boiler"]})
    power.notes["plant"] = plant
    for b, to in ((fuel, "power plant"), (iron, base.name), (copper, base.name), (coal, base.name)):
        b.notes["to"] = to
    return [_called(k, b) for k, b in zip(("fuel", "power", "iron", "copper", "coal", "base"), (fuel, power, iron, copper, coal, base))]


def blueprint_of(b: Block) -> str:
    """The string to paste; its text says what comes in and what the block gives."""
    from bp_studio import __version__
    from bp_studio.exporter import to_draftsman_blueprint

    plant: PowerPlant | fuel_refinery.RefineryFuel | None = b.notes.get("plant")
    if isinstance(plant, fuel_refinery.RefineryFuel):
        return fuel_refinery.blueprint_of(plant)
    if plant:
        return plant_blueprint(plant)
    v = b.variant
    lines = [f"Blueprint Studio {__version__} (Vanilla Factorio 2.1 + Space Age)", f"{v.tile_width}x{v.tile_height} | {b.power_mw:.2g} MW"]
    lines += [f"In: {n.replace('-', ' ')} {a:.3g}/s" for n, a in v.raw_inputs_per_sec.items()]
    if "outputs" in b.notes:  # scrap: short, the game cuts a description after 500 bytes
        lines.append("Fulgora. Power from outside; its rods guard it. Only a full holmium belt stops it. Bulk inserters: capacity bonus 2.")
        lines.append("Out: " + ", ".join(n.replace("-", " ") for n in b.makes))
    else:
        lines += [f"{'Uses' if b.name != 'first base' and LAB in b.counts else 'Makes'}: {n.replace('-', ' ')} {a:.3g}/s" for n, a in b.makes.items()]
    if ore := b.notes.get("ore_needed"):
        lines.append(f"Needs ore under {ore[0]}x{ore[1]} tiles.")
    bp = to_draftsman_blueprint(v, b.config, "\n".join(lines))
    bp.label = f"{b.name.capitalize()} [{v.tile_width}x{v.tile_height}]"
    return bp.to_string()


def book_of(blocks: list[Block], label: str) -> str:
    """All pieces in one book, in the order to build them."""
    from bp_studio.rivals import decode, encode

    return encode({"blueprint_book": {"item": "blueprint-book", "label": label, "active_index": 0, "version": 2 << 48 | 1 << 32,
                                      "blueprints": [{"index": k, **decode(blueprint_of(b))} for k, b in enumerate(blocks)]}})
