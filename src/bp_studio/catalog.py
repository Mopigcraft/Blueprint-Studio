"""Pure Vanilla Factorio 2.1 + Space Age prototype catalog (ZERO third-party mods).

Loads official Factorio 2.1.20 + Space Age (`base`, `space-age`, `quality`, `elevated-rails`, `recycler`)
recipes, machine footprints, fluidboxes, modules, belts, inserters, and poles directly from `factorio-draftsman 4.0.1`.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
import functools
import math
from collections.abc import Iterable

from bp_studio.models import MachinePreferences, ModulePreset, QualityTier, StudioConfig

QUALITY_MULT: dict[QualityTier, float] = {
    QualityTier.NORMAL: 1.0,
    QualityTier.UNCOMMON: 1.3,
    QualityTier.RARE: 1.6,
    QualityTier.EPIC: 1.9,
    QualityTier.LEGENDARY: 2.5,
}

BEACON_EFF: dict[QualityTier, float] = {
    QualityTier.NORMAL: 1.5,
    QualityTier.UNCOMMON: 1.7,
    QualityTier.RARE: 1.9,
    QualityTier.EPIC: 2.1,
    QualityTier.LEGENDARY: 2.5,
}

BEACON_POWER_KW = 480.0


@dataclass(frozen=True)
class MachineSpec:
    name: str
    display_name: str
    width: int
    height: int
    crafting_speed: float
    module_slots: int
    categories: tuple[str, ...]
    base_productivity: float = 0.0
    supports_fluid: bool = False
    power_kw: float = 375.0


@dataclass(frozen=True)
class BeltSpec:
    belt_name: str
    display_name: str
    underground_name: str
    splitter_name: str
    items_per_sec: float
    max_underground_gap: int


@dataclass(frozen=True)
class InserterSpec:
    name: str
    display_name: str
    items_per_sec_belt: float
    reach: int = 1
    belt_stack_size: int = 1
    power_kw: float = 46.0


@dataclass(frozen=True)
class PoleSpec:
    name: str
    display_name: str
    width: int
    height: int
    supply_area_size: int
    wire_reach: float


@dataclass(frozen=True)
class ModuleSpec:
    name: str
    speed: float = 0.0
    productivity: float = 0.0
    consumption: float = 0.0
    quality: float = 0.0
    allowed_in_beacon: bool = False


@dataclass(frozen=True)
class RecipeSpec:
    name: str
    display_name: str
    group: str
    energy_required: float
    ingredients: tuple[tuple[str, float, str], ...]
    results: tuple[tuple[str, float, str], ...]
    categories: tuple[str, ...]
    allow_productivity: bool = True
    problem: str = ""  # why the planner cannot build it well: spoils, nutrients, loop, many, machine, outputs, untested
    main: str = ""  # another recipe that stands for the same product on the list
    listed: bool = True  # on the product list of the production line (not: rocket parts, asteroids, space only)
    # Something in it spoils (or it is made from spoilage): its layouts take spoilage out, see `perishables`
    spoils: bool = False
    # Made only when asked for: a factory never makes it for itself, it arrives from outside (biochamber recipes)
    top_only: bool = False
    # How much of a product a craft gets back and gives out again (cold fluid returned hot): productivity adds nothing to it
    catalyst: tuple[tuple[str, float], ...] = ()
    allow_quality: bool = True  # the game takes no quality modules for some recipes


def made_per_craft(recipe: RecipeSpec, name: str, productivity: float) -> float:
    """How much of `name` one craft gives; `productivity` is 1.0 without a bonus."""
    amount = next(a for n, a, _ in recipe.results if n == name)
    back = min(amount, dict(recipe.catalyst).get(name, 0.0))
    return back + (amount - back) * productivity


# Recipes that take back a part of what they give and have a block of their own for it (`loops.py`)
LOOP_OK = frozenset({"kovarex-enrichment-process", "coal-liquefaction", "pentapod-egg"})  # eggs: only inside `egg_farm.py`
# Multi-fluid-output recipes that have a dedicated layout generator (`refinery.py`)
MULTI_FLUID_OK = frozenset({"advanced-oil-processing"})


def loop_items(recipe: RecipeSpec) -> tuple[str, ...]:
    """What a recipe both takes and gives. Its layouts turn that round inside; a cold fluid that comes back hot is not it."""
    if recipe.name not in LOOP_OK:
        return ()
    return tuple(n for n, _, _ in recipe.results if any(i == n for i, _, _ in recipe.ingredients))


def left_per_craft(recipe: RecipeSpec, name: str, productivity: float) -> float:
    """What one craft gives beyond what it takes of the same thing: 1 uranium-235 of the 41 of Kovarex enrichment."""
    taken = sum(a for n, a, _ in recipe.ingredients if n == name) if name in loop_items(recipe) else 0.0
    return made_per_craft(recipe, name, productivity) - taken


# Recipes with something that spoils whose layouts were measured in the game, also after a standstill (docs/psucie.md).
# Biter eggs hatch when the factory waits, so productivity module 3 and the biolab are not here.
SPOIL_OK = frozenset({
    "stack-inserter", "efficiency-module-3", "agricultural-tower", "capture-robot-rocket", "artificial-yumako-soil", "artificial-jellynut-soil",
})
BIO_OK = frozenset({
    "yumako-processing", "jellynut-processing", "bioflux", "nutrients-from-bioflux", "bioplastic", "carbon-fiber",
    "nutrients-from-yumako-mash", "nutrients-from-spoilage", "nutrients-from-fish", "rocket-fuel-from-jelly", "biolubricant", "biosulfur", "burnt-spoilage",
    "copper-bacteria", "iron-bacteria",
    "agricultural-science-pack",  # with its own eggs and nutrients (`egg_farm.py`)
})
FUEL_ITEM = "nutrients"  # what a biochamber burns


def spoil_ticks(item: str) -> int:
    """How long the item lasts (0: it does not spoil). From the game's data."""
    from draftsman.data import items as d_items

    return int(d_items.raw.get(item, {}).get("spoil_ticks") or 0)


# Furnaces that burn coal. Only the player's own blueprint has them (our layouts use electric ones), so they are not
# among `MACHINES`, which the search chooses from. From the game's data: 90 kW, coal holds 4 MJ
BURNERS: dict[str, "MachineSpec"] = {}
# Machines and recipes that only a player's own blueprint is read with (own_machines.py): the search never sees them
READ_ONLY: dict[str, "MachineSpec"] = {}
READ_RECIPES: dict[str, "RecipeSpec"] = {}
COAL_PER_SEC = 90.0 / 4000.0


def pole_reach(e: object) -> tuple[int, float]:
    """(supply area side, wire reach) of a pole. A player's pole of better quality carries `level`: each level adds a
    tile to every side of the area and two tiles to the wire (read from the game, 2.1)."""
    p, level = ALL_POLES[getattr(e, "name")], getattr(e, "level", 0)
    return p.supply_area_size + 2 * level, p.wire_reach + 2 * level


def fuel_per_sec(machine: str, power_kw: float) -> float:
    """Nutrients one machine burns every second at this power, 0 for a machine that does not burn them."""
    from draftsman.data import entities as d_entities, items as d_items

    source = d_entities.raw.get(machine, {}).get("energy_source") or {}
    if FUEL_ITEM not in (source.get("fuel_categories") or []):
        return 0.0
    joules = float(str(d_items.raw[FUEL_ITEM]["fuel_value"]).rstrip("MJ")) * 1000.0  # kJ
    return power_kw / joules


# A rocket silo makes parts and nothing leaves it: it sends a rocket up when it has enough of them (docs/silos.md)
SILO = "rocket-silo"
STAYS = frozenset({"rocket-part"})  # made things that never leave their machine
# Ticks from one rocket to the next when the parts are ready at once, by the silo's quality (measured in Factorio 2.1)
SILO_CYCLE = {QualityTier.NORMAL: 1617, QualityTier.UNCOMMON: 1426, QualityTier.RARE: 1304, QualityTier.EPIC: 1217, QualityTier.LEGENDARY: 1097}
SILO_CLOSED = 2260  # ticks from the start of a launch until a normal silo is shut again; better ones in proportion


def silo_times(quality: QualityTier) -> tuple[int, int]:
    """(ticks from rocket to rocket at the least, ticks until the silo is shut)."""
    return SILO_CYCLE[quality], round(SILO_CLOSED * SILO_CYCLE[quality] / SILO_CYCLE[QualityTier.NORMAL])


def rocket_parts_required() -> int:
    from draftsman.data import entities

    return int(entities.raw[SILO]["rocket_parts_required"])


def silo_rate(parts_per_sec: float, quality: QualityTier) -> float:
    """What a silo that could craft this many parts a second really makes in the long run, with its launches.

    It goes on crafting while a rocket leaves, up to the parts of the next one, and then waits. A rocket that becomes full
    while the doors are closing also loses a moment (up to 6%).
    """
    parts = rocket_parts_required()
    shortest, shut = silo_times(quality)
    ticks = parts / max(1e-9, parts_per_sec) * 60.0
    if ticks >= shut:
        return parts_per_sec
    return parts * 60.0 / max(shortest, min(shut, ticks * 1.05))


# Off the product list (4.14.11): asteroids and what they are for live in space,
# and what a space platform is built from is not a production line on a planet
SPACE_THINGS = {"asteroid-collector", "crusher", "thruster", "cargo-bay", "space-platform-foundation",
                "space-platform-starter-pack"}


MACHINES: dict[str, MachineSpec] = {
    "assembling-machine-1": MachineSpec(
        "assembling-machine-1", "Assembling Machine 1", 3, 3, 0.5, 0,
        ("crafting", "basic-crafting", "advanced-crafting"), power_kw=75.0,
    ),
    "assembling-machine-2": MachineSpec(
        "assembling-machine-2", "Assembling Machine 2", 3, 3, 0.75, 2,
        ("crafting", "basic-crafting", "advanced-crafting", "crafting-with-fluid", "electronics", "pressing"),
        supports_fluid=True, power_kw=150.0,
    ),
    "assembling-machine-3": MachineSpec(
        "assembling-machine-3", "Assembling Machine 3", 3, 3, 1.25, 4,
        ("crafting", "basic-crafting", "advanced-crafting", "crafting-with-fluid", "electronics",
         "electronics-with-fluid", "electronics-or-assembling", "pressing", "metallurgy-or-assembling",
         "organic-or-assembling", "cryogenics-or-assembling"),
        supports_fluid=True, power_kw=375.0,
    ),
    "electric-furnace": MachineSpec(
        "electric-furnace", "Electric Furnace", 3, 3, 2.0, 2, ("smelting",), power_kw=180.0,
    ),
    "chemical-plant": MachineSpec(
        "chemical-plant", "Chemical Plant", 3, 3, 1.0, 3,
        ("chemistry", "chemistry-or-cryogenics", "organic-or-chemistry"),
        supports_fluid=True, power_kw=210.0,
    ),
    "oil-refinery": MachineSpec(
        "oil-refinery", "Oil Refinery", 5, 5, 1.0, 3, ("oil-processing",),
        supports_fluid=True, power_kw=420.0,
    ),
    "electromagnetic-plant": MachineSpec(
        "electromagnetic-plant", "Electromagnetic Plant (4×4, +50% Prod)", 4, 4, 2.0, 5,
        ("electromagnetics", "electronics", "electronics-with-fluid", "electronics-or-assembling"),
        base_productivity=0.50, supports_fluid=True, power_kw=2000.0,
    ),
    "foundry": MachineSpec(
        "foundry", "Foundry (5×5, +50% Prod)", 5, 5, 4.0, 4,
        ("metallurgy", "pressing", "crafting-with-fluid-or-metallurgy", "metallurgy-or-assembling"),
        base_productivity=0.50, supports_fluid=True, power_kw=2500.0,
    ),
    "cryogenic-plant": MachineSpec(
        "cryogenic-plant", "Cryogenic Plant (5×5, 8 Slots)", 5, 5, 2.0, 8,
        # in the game only "cryogenics": plastic, acid, sulfur, batteries and explosives have it, cracking and lubricant do not
        ("cryogenics", "chemistry-or-cryogenics", "cryogenics-or-assembling"),
        base_productivity=0.0, supports_fluid=True, power_kw=1500.0,
    ),
    "biochamber": MachineSpec(
        "biochamber", "Biochamber (3×3, +50% Prod)", 3, 3, 2.0, 4,
        ("organic", "organic-or-assembling", "organic-or-chemistry"),
        base_productivity=0.50, supports_fluid=True, power_kw=500.0,
    ),
    "rocket-silo": MachineSpec(
        "rocket-silo", "Rocket Silo", 9, 9, 1.0, 4, ("rocket-building",), power_kw=250.0,
    ),
    "centrifuge": MachineSpec(
        "centrifuge", "Centrifuge", 3, 3, 1.0, 2, ("centrifuging",), power_kw=350.0,
    ),
}

BELTS: dict[str, BeltSpec] = {
    "transport-belt": BeltSpec("transport-belt", "Yellow Belt (15/s)", "underground-belt", "splitter", 15.0, 4),
    "fast-transport-belt": BeltSpec("fast-transport-belt", "Red Fast Belt (30/s)", "fast-underground-belt", "fast-splitter", 30.0, 6),
    "express-transport-belt": BeltSpec("express-transport-belt", "Blue Express Belt (45/s)", "express-underground-belt", "express-splitter", 45.0, 8),
    "turbo-transport-belt": BeltSpec("turbo-transport-belt", "Green Turbo Belt (60/s)", "turbo-underground-belt", "turbo-splitter", 60.0, 10),
}

INSERTERS: dict[str, InserterSpec] = {
    "inserter": InserterSpec("inserter", "Inserter (0.9/s)", 0.86, reach=1, belt_stack_size=1, power_kw=13.0),
    "long-handed-inserter": InserterSpec("long-handed-inserter", "Long-Handed Inserter (1.2/s)", 1.20, reach=2, belt_stack_size=1, power_kw=18.0),
    "fast-inserter": InserterSpec("fast-inserter", "Fast Inserter (2.3/s)", 2.31, reach=1, belt_stack_size=1, power_kw=46.0),
    "bulk-inserter": InserterSpec("bulk-inserter", "Bulk Inserter (6.4/s)", 6.40, reach=1, belt_stack_size=1, power_kw=132.0),
    "stack-inserter": InserterSpec("stack-inserter", "Stack Inserter (14.4/s, 4× stack)", 14.4, reach=1, belt_stack_size=4, power_kw=160.0),
}


@dataclass(frozen=True)
class Research:
    """What a stage of the game has researched, as bonuses of the force, and what one inserter then really moves per second.

    The speeds were measured in Factorio between a belt and a chest, in both directions; the slower one counts.
    """

    stack: int  # things in the hand of a plain inserter, besides the first one
    bulk: int  # the same for bulk and stack inserters
    belt_stack: int  # things lying on each other on a belt, besides the first one
    speed: dict[str, float]


RESEARCH: dict[str, Research] = {
    "early": Research(0, 0, 0, {"inserter": 0.86, "long-handed-inserter": 1.2, "fast-inserter": 2.5, "bulk-inserter": 2.5, "stack-inserter": 6.2}),
    "green": Research(1, 2, 0, {"inserter": 1.68, "long-handed-inserter": 2.35, "fast-inserter": 4.8, "bulk-inserter": 6.4, "stack-inserter": 9.5}),
    "blue": Research(1, 3, 0, {"inserter": 1.68, "long-handed-inserter": 2.35, "fast-inserter": 4.8, "bulk-inserter": 8.5, "stack-inserter": 13.3}),
    "space": Research(2, 10, 3, {"inserter": 2.25, "long-handed-inserter": 3.4, "fast-inserter": 6.65, "bulk-inserter": 15.0, "stack-inserter": 17.0}),
}


def research_of(cfg: StudioConfig) -> Research:
    """The stage of the game that goes with the chosen belts and inserters, unless the settings name one.
    Stacks on belts come with stack inserters only."""
    if cfg.research != "auto":
        return RESEARCH[cfg.research]
    if cfg.inserter_tier == "stack-inserter":
        return RESEARCH["space"]
    if cfg.inserter_tier != "bulk-inserter":
        return RESEARCH["early"]
    return RESEARCH["green" if cfg.belt_tier in ("transport-belt", "fast-transport-belt") else "blue"]


def stack_in(cfg: StudioConfig, item: str) -> int:
    """How many pieces of a thing lie on each other on its belt: one belt carries that many times more.

    For what comes in from outside, and between the parts of a factory for the few things that would fill more than one belt
    (`cfg.stacked`, see `heavy`). All else that is made inside lies singly."""
    if item in cfg.stacked:
        return stack_made(cfg)
    return 1 + research_of(cfg).belt_stack if cfg.stacked_inputs and item not in cfg.loose else 1


def stack_made(cfg: StudioConfig) -> int:
    """How many pieces lie on each other where a stack inserter puts them on a belt; 1 without stack inserters or their research."""
    return 1 + research_of(cfg).belt_stack if cfg.inserter_tier == "stack-inserter" else 1


def stacks_in(cfg: StudioConfig, items: Iterable[str]) -> dict[str, int]:
    """The things that come in lying in stacks, for the finished layout."""
    return {i: stack_in(cfg, i) for i in items if stack_in(cfg, i) > 1}


def with_loose(cfg: StudioConfig, items: Iterable[str], product: str = "") -> dict[str, list[str]]:
    """For the settings of a part of a factory: these come from its other parts, `product` goes to them. Nothing without
    stacks, so kept cells stay valid."""
    items = set(items)
    own = {"loose": sorted({*cfg.loose, *items})} if cfg.stacked_inputs else {}
    return own | ({"stacked": sorted(set(cfg.stacked) & {*items, product})} if cfg.stacked else {})


def inserter_speed(name: str, cfg: StudioConfig) -> float:
    """Items per second of one inserter of the chosen quality."""
    speed = research_of(cfg).speed[name] * QUALITY_MULT[cfg.quality]
    return min(speed, 12.5 * QUALITY_MULT[cfg.quality]) if name == "stack-inserter" and cfg.belt_tier == "transport-belt" else speed


PIPE_TUNNEL_REACH = 10  # tiles from one pipe-to-ground to its partner

POLES: dict[str, PoleSpec] = {
    "small-electric-pole": PoleSpec("small-electric-pole", "Small Electric Pole (5×5)", 1, 1, 5, 7.5),
    "medium-electric-pole": PoleSpec("medium-electric-pole", "Medium Electric Pole (7×7)", 1, 1, 7, 9.0),
    "substation": PoleSpec("substation", "Substation (18×18)", 2, 2, 18, 18.0),
}


def _game_pole(name: str, label: str) -> PoleSpec:
    """A pole read from the game's data."""
    from draftsman.data import entities as d_entities

    raw = d_entities.raw[name]
    (x0, y0), (x1, y1) = raw["collision_box"]
    return PoleSpec(name, label, math.ceil(x1 - x0), math.ceil(y1 - y0), int(2 * raw["supply_area_distance"]), float(raw["maximum_wire_distance"]))


# The poles a player's own blueprint may have. The search for layouts of our own picks from `POLES` only
ALL_POLES: dict[str, PoleSpec] = {**POLES, "big-electric-pole": _game_pole("big-electric-pole", "Big Electric Pole (4×4)")}

MODULES: dict[str, ModuleSpec] = {
    "speed-module": ModuleSpec("speed-module", speed=0.20, consumption=0.50, allowed_in_beacon=True),
    "speed-module-2": ModuleSpec("speed-module-2", speed=0.30, consumption=0.60, allowed_in_beacon=True),
    "speed-module-3": ModuleSpec("speed-module-3", speed=0.50, consumption=0.70, allowed_in_beacon=True),
    "productivity-module": ModuleSpec("productivity-module", speed=-0.05, productivity=0.04, consumption=0.40),
    "productivity-module-2": ModuleSpec("productivity-module-2", speed=-0.10, productivity=0.06, consumption=0.60),
    "productivity-module-3": ModuleSpec("productivity-module-3", speed=-0.15, productivity=0.10, consumption=0.80),
    "efficiency-module": ModuleSpec("efficiency-module", consumption=-0.30, allowed_in_beacon=True),
    "efficiency-module-2": ModuleSpec("efficiency-module-2", consumption=-0.40, allowed_in_beacon=True),
    "efficiency-module-3": ModuleSpec("efficiency-module-3", consumption=-0.50, allowed_in_beacon=True),
    "quality-module-2": ModuleSpec("quality-module-2", speed=-0.05, quality=0.02),
    "quality-module-3": ModuleSpec("quality-module-3", speed=-0.05, quality=0.025),
}

MODULE_PRESET_INFO: list[dict[str, str]] = [
    {
        "id": ModulePreset.MAX_PROD_SPEED_BEACONS.value,
        "label": "Max Productivity + Speed Beacons (Prod-3, or Speed-3 where productivity is not allowed, + Speed-3 Beacons)",
    },
    {
        "id": ModulePreset.ECO_LOW_POWER.value,
        "label": "Eco / Low Power (Efficiency-3 in machines, -80% power, 0 beacons)",
    },
    {
        "id": ModulePreset.MAX_SPEED.value,
        "label": "Max Speed (Speed-3 in machines + Speed-3 in Beacons)",
    },
    {
        "id": ModulePreset.QUALITY_GRIND.value,
        "label": "Quality Grinding (Quality-3 in machines, 0 speed beacons)",
    },
    {
        "id": ModulePreset.MIDGAME_TIER2.value,
        "label": "Mid-Game Tier 2 (Prod-2 / Speed-2 + Speed-2 Beacons)",
    },
    {
        "id": ModulePreset.NAUVIS_TIER1.value,
        "label": "Mid Nauvis Tier 1 (Prod-1 / Speed-1, no Beacons)",
    },
    {
        "id": ModulePreset.NONE.value,
        "label": "No Modules (Vanilla Unmoduled)",
    },
]

FRIENDLY_ALIASES: dict[str, tuple[str, str]] = {
    # (Display Name, Category Tab)
    "electronic-circuit": ("Electronic Circuit (Green)", "Circuits & Modules"),
    "advanced-circuit": ("Advanced Circuit (Red)", "Circuits & Modules"),
    "processing-unit": ("Processing Unit (Blue)", "Circuits & Modules"),
    "copper-cable": ("Copper Cable", "Circuits & Modules"),
    "speed-module": ("Speed Module 1", "Circuits & Modules"),
    "speed-module-2": ("Speed Module 2", "Circuits & Modules"),
    "speed-module-3": ("Speed Module 3", "Circuits & Modules"),
    "productivity-module": ("Productivity Module 1", "Circuits & Modules"),
    "productivity-module-2": ("Productivity Module 2", "Circuits & Modules"),
    "productivity-module-3": ("Productivity Module 3", "Circuits & Modules"),
    "quality-module": ("Quality Module 1", "Circuits & Modules"),
    "quality-module-2": ("Quality Module 2", "Circuits & Modules"),
    "quality-module-3": ("Quality Module 3", "Circuits & Modules"),
    "automation-science-pack": ("Automation Science Pack (Red)", "Science Packs"),
    "logistic-science-pack": ("Logistic Science Pack (Green)", "Science Packs"),
    "military-science-pack": ("Military Science Pack (Black)", "Science Packs"),
    "chemical-science-pack": ("Chemical Science Pack (Blue)", "Science Packs"),
    "production-science-pack": ("Production Science Pack (Purple)", "Science Packs"),
    "utility-science-pack": ("Utility Science Pack (Yellow)", "Science Packs"),
    "metallurgic-science-pack": ("Metallurgic Science Pack (Vulcanus)", "Science Packs"),
    "electromagnetic-science-pack": ("Electromagnetic Science Pack (Fulgora)", "Science Packs"),
    "cryogenic-science-pack": ("Cryogenic Science Pack (Aquilo)", "Science Packs"),
    "artillery-shell": ("Artillery Shell", "Military & Artillery"),
    "explosive-cannon-shell": ("Explosive Cannon Shell", "Military & Artillery"),
    "explosives": ("Explosives", "Military & Artillery"),
    "piercing-rounds-magazine": ("Piercing Rounds Magazine", "Military & Artillery"),
    "grenade": ("Grenade", "Military & Artillery"),
    "molten-iron-from-lava": ("Molten Iron", "Metallurgy & Casting"),
    "molten-copper-from-lava": ("Molten Copper", "Metallurgy & Casting"),
    "casting-iron": ("Casting Iron Plate (Foundry)", "Metallurgy & Casting"),
    "casting-copper": ("Casting Copper Plate (Foundry)", "Metallurgy & Casting"),
    "casting-steel": ("Casting Steel Plate (Foundry)", "Metallurgy & Casting"),
    "casting-iron-gear-wheel": ("Casting Iron Gear Wheel (Foundry)", "Metallurgy & Casting"),
    "casting-copper-cable": ("Casting Copper Cable (Foundry)", "Metallurgy & Casting"),
    "casting-pipe": ("Casting Pipe (Foundry)", "Metallurgy & Casting"),
    "casting-low-density-structure": ("Casting Low Density Structure (Foundry)", "Metallurgy & Casting"),
    "tungsten-plate": ("Tungsten Plate (Vulcanus)", "Metallurgy & Casting"),
    "tungsten-carbide": ("Tungsten Carbide (Vulcanus)", "Metallurgy & Casting"),
    "iron-plate": ("Iron Plate", "Metallurgy & Casting"),
    "copper-plate": ("Copper Plate", "Metallurgy & Casting"),
    "steel-plate": ("Steel Plate", "Metallurgy & Casting"),
    "plastic-bar": ("Plastic Bar", "Oil & Chemistry"),
    "sulfur": ("Sulfur", "Oil & Chemistry"),
    "sulfuric-acid": ("Sulfuric Acid", "Oil & Chemistry"),
    "battery": ("Battery", "Oil & Chemistry"),
    "rocket-fuel": ("Rocket Fuel", "Oil & Chemistry"),
    "acid-neutralisation": ("Acid Neutralisation (Vulcanus Steam)", "Oil & Chemistry"),
    "steam-condensation": ("Steam Condensation (Water)", "Oil & Chemistry"),
    "simple-coal-liquefaction": ("Simple Coal Liquefaction (Vulcanus)", "Oil & Chemistry"),
    "heavy-oil-cracking": ("Heavy Oil Cracking", "Oil & Chemistry"),
    "light-oil-cracking": ("Light Oil Cracking", "Oil & Chemistry"),
    "iron-gear-wheel": ("Iron Gear Wheel", "Logistics & Intermediates"),
    "pipe": ("Pipe", "Logistics & Intermediates"),
    "transport-belt": ("Transport Belt", "Logistics & Intermediates"),
    "inserter": ("Inserter", "Logistics & Intermediates"),
    "engine-unit": ("Engine Unit", "Logistics & Intermediates"),
    "electric-engine-unit": ("Electric Engine Unit", "Logistics & Intermediates"),
    "flying-robot-frame": ("Flying Robot Frame", "Logistics & Intermediates"),
    "low-density-structure": ("Low Density Structure", "Logistics & Intermediates"),
    "superconductor": ("Superconductor (Fulgora)", "Space Age Planets"),
    "supercapacitor": ("Supercapacitor (Fulgora)", "Space Age Planets"),
    "holmium-plate": ("Holmium Plate (Fulgora)", "Space Age Planets"),
    "carbon-fiber": ("Carbon Fiber (Gleba)", "Space Age Planets"),
    "quantum-processor": ("Quantum Processor (Aquilo)", "Space Age Planets"),
}


def _infer_group(recipe_name: str, cats: tuple[str, ...]) -> str:
    if recipe_name in FRIENDLY_ALIASES:
        return FRIENDLY_ALIASES[recipe_name][1]
    if "science-pack" in recipe_name:
        return "Science Packs"
    if any(k in recipe_name for k in ("circuit", "module", "processing-unit", "cable")):
        return "Circuits & Modules"
    if any(k in recipe_name for k in ("casting-", "molten-", "tungsten", "plate", "steel")):
        return "Metallurgy & Casting"
    if any(k in recipe_name for k in ("shell", "ammo", "turret", "explosive", "grenade", "magazine", "rocket", "artillery")):
        return "Military & Artillery"
    if any(c in cats for c in ("chemistry", "oil-processing", "cryogenics")):
        return "Oil & Chemistry"
    if any(c in cats for c in ("electromagnetics", "organic", "metallurgy")):
        return "Space Age Planets"
    return "Logistics & Intermediates"


def _pretty_name(recipe_name: str) -> str:
    if recipe_name in FRIENDLY_ALIASES:
        return FRIENDLY_ALIASES[recipe_name][0]
    return recipe_name.replace("-", " ").title()


# Recipes for which no search has given a layout that works in Factorio (docs/receptury.md)
UNTESTED: frozenset[str] = frozenset()


def _load_vanilla_space_age_recipes() -> dict[str, RecipeSpec]:
    """Load 100% pure Factorio 2.1 + Space Age recipes directly from `factorio-draftsman 4.0.1`."""
    from draftsman.data import items as d_items, recipes as d_recipes

    spoiling = {str(n) for n, r in d_items.raw.items() if r.get("spoil_ticks")} | {"spoilage"}
    cats_by_recipe: dict[str, list[str]] = {}
    for cat_name, r_list in d_recipes.categories.items():
        for rn in r_list:
            cats_by_recipe.setdefault(str(rn), []).append(str(cat_name))

    loaded: dict[str, RecipeSpec] = {}

    for r_name, raw in d_recipes.raw.items():
        if raw.get("hidden") or raw.get("parameter"):
            continue
        if "barrel" in r_name or "recycling" in r_name:
            continue
        cats = tuple(cats_by_recipe.get(r_name) or ("crafting",))

        ing_list: list[tuple[str, float, str]] = []
        for ing in raw.get("ingredients") or []:
            if isinstance(ing, dict):
                ing_list.append((str(ing["name"]), float(ing.get("amount", 1)), str(ing.get("type", "item"))))
            elif isinstance(ing, (list, tuple)) and len(ing) >= 2:
                ing_list.append((str(ing[0]), float(ing[1]), "item"))

        res_list: list[tuple[str, float, str]] = []
        if "results" in raw and raw["results"]:
            for res in raw["results"]:
                if isinstance(res, dict):
                    amt = float(res.get("amount", 1))
                    if "amount_min" in res and "amount_max" in res:
                        amt = 0.5 * (float(res["amount_min"]) + float(res["amount_max"]))
                    # 2.1 has two kinds of chance: of its own, or a share of one throw for all products
                    share = res.get("shared_probability")
                    prob = float(res.get("independent_probability", res.get("probability", 1.0)))
                    if share:
                        prob *= float(share.get("max", 1.0)) - float(share.get("min", 0.0))
                    extra = float(res.get("extra_count_fraction", 0.0))
                    res_list.append((str(res["name"]), amt * prob + extra, str(res.get("type", "item"))))
        elif "result" in raw:
            res_list.append((str(raw["result"]), float(raw.get("result_count", 1)), "item"))

        if not res_list:
            continue

        if r_name in BIO_OK or r_name in SPOIL_OK:
            # what the recipe is for comes first: a yumako processing makes mash, the seed is only what is left over
            res_list.sort(key=lambda r: r[0].endswith("-seed"))

        fluid_in = sum(1 for _, _, t in ing_list if t == "fluid")
        item_in = sum(1 for _, _, t in ing_list if t == "item")
        names_in, names_out = {x[0] for x in ing_list}, {x[0] for x in res_list}
        machines = [m for m in MACHINES.values() if set(cats) & set(m.categories)]
        problem = ""
        perishable = bool((names_in | names_out) & spoiling)
        if perishable and r_name not in SPOIL_OK | BIO_OK:
            problem = "spoils"
        elif not machines or not ing_list:
            problem = "machine"
        elif fluid_in > 2 or item_in > 4:
            problem = "many"
        elif [m.name for m in machines] == ["biochamber"] and r_name not in BIO_OK:
            problem = "nutrients"
        elif names_in & names_out and r_name not in LOOP_OK:
            problem = "loop"
        elif sum(t == "fluid" for _, _, t in res_list) > 1 and r_name not in LOOP_OK | MULTI_FLUID_OK:
            problem = "outputs"
        elif r_name in UNTESTED:
            problem = "untested"

        loaded[r_name] = RecipeSpec(
            name=r_name,
            display_name=_pretty_name(r_name),
            group=_infer_group(r_name, cats),
            energy_required=max(0.05, float(raw.get("energy_required", 0.5))),
            ingredients=tuple(ing_list),
            results=tuple(res_list),
            categories=cats,
            allow_productivity=bool(raw.get("allow_productivity", False)),
            allow_quality=bool(raw.get("allow_quality", True)),
            problem=problem,
            spoils=perishable,
            top_only=r_name in BIO_OK | LOOP_OK | MULTI_FLUID_OK or "centrifuging" in cats,
            catalyst=tuple((str(x["name"]), float(x["ignored_by_productivity"])) for x in raw.get("results") or []
                           if isinstance(x, dict) and x.get("ignored_by_productivity")),
            # made only where there is no gravity (in space), from asteroids, or one of SPACE_THINGS
            listed=not (r_name in SPACE_THINGS or "crushing" in cats or "asteroid" in r_name
                        or any(c.get("property") == "gravity" and c.get("max") == 0 for c in raw.get("surface_conditions") or [])),
        )

    # One recipe stands for its product on the list: the one with its name, or else the first that can be built
    ways: dict[str, list[RecipeSpec]] = {}
    for r in loaded.values():
        ways.setdefault(r.results[0][0], []).append(r)
    for product, rs in ways.items():
        if len(rs) > 1:
            first = min(rs, key=lambda r: (bool(r.problem), r.name != product, not r.name.endswith("-from-lava")))
            for r in rs:
                if r is first and r.name != product and r.name not in FRIENDLY_ALIASES:
                    loaded[r.name] = replace(r, display_name=_pretty_name(product))
                elif r is not first:
                    loaded[r.name] = replace(r, main=first.name)
    return loaded


RECIPES: dict[str, RecipeSpec] = _load_vanilla_space_age_recipes()


BURNERS.update({
    "stone-furnace": MachineSpec("stone-furnace", "Stone Furnace", 2, 2, 1.0, 0, ("smelting",), power_kw=90.0),
    "steel-furnace": MachineSpec("steel-furnace", "Steel Furnace", 2, 2, 2.0, 0, ("smelting",), power_kw=90.0),
})


def get_recipe(recipe_name: str) -> RecipeSpec:
    found = RECIPES.get(recipe_name) or READ_RECIPES.get(recipe_name)
    if found is None:
        raise ValueError(f"Unknown vanilla Factorio 2.1 + Space Age recipe '{recipe_name}'.")
    return found


def _machine_choice(recipe: RecipeSpec, prefs: MachinePreferences) -> tuple[str | None, str]:
    """(the machine the player chose for this kind of recipe, or None; the one that stands there when that one cannot)."""
    cats = set(recipe.categories)

    # 1. Oil processing always uses oil-refinery
    if "oil-processing" in cats:
        return None, "oil-refinery"

    # 2. Pure smelting uses electric-furnace (casting-* uses metallurgy -> Foundry!)
    if cats == {"smelting"}:
        return None, "electric-furnace"

    if "centrifuging" in cats:
        return None, "centrifuge"

    if "rocket-building" in cats:
        return None, SILO

    # 3. Electronics domain: user chooses EM Plant vs Assembler 3 vs Assembler 2 vs 1
    if cats & {"electromagnetics", "electronics", "electronics-with-fluid", "electronics-or-assembling"}:
        return prefs.electronics, "electromagnetic-plant"

    # 4. Metallurgy / Pressing domain: user chooses Foundry vs Assembler/Furnace
    if cats & {"metallurgy", "crafting-with-fluid-or-metallurgy", "metallurgy-or-assembling", "pressing"}:
        return prefs.metallurgy, "foundry"

    # 5. Chemistry / Cryogenics domain: user chooses Chemical Plant vs Cryogenic Plant
    if cats & {"chemistry", "chemistry-or-cryogenics", "cryogenics", "cryogenics-or-assembling"}:
        return prefs.chemistry, "cryogenic-plant" if "cryogenics" in cats else "chemical-plant"

    # 6. Pure Gleba organic, and the recipes that are made in the biochamber for its extra output
    if cats == {"organic"} or recipe.name in BIO_OK:
        return None, "biochamber"

    # 7. Standard assembling domain: user chooses Assembler 3 / 2 / 1
    return prefs.assembling, "assembling-machine-3"


def select_machine(recipe: RecipeSpec, prefs: MachinePreferences) -> MachineSpec:
    """Select the crafting building honoring the user's explicit MachinePreferences."""
    wanted, other = _machine_choice(recipe, prefs)
    if wanted and set(recipe.categories) & set(MACHINES[wanted].categories):
        return MACHINES[wanted]
    return MACHINES[other]


def swapped_machine(recipe: RecipeSpec, prefs: MachinePreferences) -> str | None:
    """The chosen machine when it cannot make this recipe and another one takes its place."""
    wanted = _machine_choice(recipe, prefs)[0]
    return wanted if wanted and select_machine(recipe, prefs).name != wanted else None


def takes_quality(machine: str) -> bool:
    from draftsman.data import entities

    return "quality" in (entities.raw.get(machine, {}).get("allowed_effects") or [])


def resolve_module_preset(
    preset: ModulePreset,
    recipe: RecipeSpec,
    machine: MachineSpec,
    fast: bool = False,
) -> tuple[str, str, bool]:
    """Return `(machine_module_name, beacon_module_name, allow_beacons)` for `preset`.

    `fast`: the user wants speed here even though productivity is allowed.
    """
    productive = recipe.allow_productivity and not fast
    if preset == ModulePreset.NONE:
        return ("", "", False)
    if preset == ModulePreset.ECO_LOW_POWER:
        return ("efficiency-module-3" if machine.module_slots > 0 else "", "efficiency-module-3", False)
    if preset == ModulePreset.MAX_SPEED:
        return ("speed-module-3" if machine.module_slots > 0 else "", "speed-module-3", True)
    if preset == ModulePreset.QUALITY_GRIND:
        # Never put speed beacons on quality grinding (speed modules reduce quality chance!)
        if machine.module_slots <= 0:
            return ("", "", False)
        # Quality only in the last stage (`fast` marks the others): a machine takes ingredients of one quality, so better
        # ones made inside stay on the belt and stop the factory (measured: 0/s). Not where the game refuses the module.
        # Speed in the earlier stages: the smallest layout for what the last one needs
        # (not for uranium: the filter that parts its products knows the normal quality only, better U-235 would take the wrong exit)
        if not fast and recipe.results[0][2] == "item" and takes_quality(machine.name) and recipe.allow_quality and recipe.name != "uranium-processing":
            return ("quality-module-3", "", False)
        return ("productivity-module-3" if productive else "speed-module-3", "", False)
    if preset == ModulePreset.NAUVIS_TIER1:  # beacons come later in the game
        m_mod = "productivity-module" if productive else "speed-module"
        return (m_mod if machine.module_slots > 0 else "", "", False)
    if preset == ModulePreset.MIDGAME_TIER2:
        m_mod = "productivity-module-2" if productive else "speed-module-2"
        return (m_mod if machine.module_slots > 0 else "", "speed-module-2", True)

    # Default: MAX_PROD_SPEED_BEACONS (Prod-3 where allowed, Speed-3 where forbidden: fewer machines)
    m_mod = "productivity-module-3" if productive else "speed-module-3"
    return (m_mod if machine.module_slots > 0 else "", "speed-module-3", True)


def scaled_module_effects(mod_name: str, quality: QualityTier) -> tuple[float, float, float]:
    mod = MODULES.get(mod_name)
    if mod is None:
        return (0.0, 0.0, 0.0)
    q = QUALITY_MULT[quality]
    spd = mod.speed * q if mod.speed > 0 else mod.speed
    prod = mod.productivity * q if mod.productivity > 0 else mod.productivity
    cons = mod.consumption * q if mod.consumption < 0 else mod.consumption
    return (spd, prod, cons)


def compute_beacon_effects(
    beacon_count: float,
    beacon_module: str,
    quality: QualityTier,
) -> tuple[float, float]:
    """Factorio 2.1 diminishing-returns beacon transmission: `sqrt(N) * eff(quality) * 2 * mod_effect`."""
    if beacon_count <= 0 or not beacon_module:
        return (0.0, 0.0)
    mod = MODULES.get(beacon_module)
    if mod is None or not mod.allowed_in_beacon:
        return (0.0, 0.0)
    spd1, _, cons1 = scaled_module_effects(beacon_module, quality)
    factor = math.sqrt(beacon_count) * BEACON_EFF[quality] * 2.0
    return (factor * spd1, factor * cons1)


def get_fluidbox_ports(
    machine_name: str,
    mx: int,
    my: int,
    direction_val: int = 0,
    prod_type: str = "input",
    mirror: bool = False,
) -> list[tuple[int, int, int]]:
    """Query Draftsman 4.0.1 for exact external pipe connection tiles `(px, py, dir16)`.

    They come in the order of the fluids of a recipe. A machine with three inlets gives the first of two fluids the first two
    inlets and the second one the last (measured in Factorio on the cryogenic plant), so the middle inlet comes last here.
    `port_fluid` says what each of them carries.

    `mirror`: as in a blueprint. The game flips the machine left to right as it stands facing north and then turns it; which
    opening carries which fluid stays (measured in Factorio 2.1 on every machine with fluid boxes, every direction).
    """
    spec = MACHINES[machine_name]
    rot_steps = (direction_val // 4) % 4
    w = spec.width if rot_steps % 2 == 0 else spec.height
    h = spec.height if rot_steps % 2 == 0 else spec.width
    cx = mx + w / 2.0
    cy = my + h / 2.0

    results: list[tuple[int, int, int]] = []
    try:
        from draftsman.data import entities as d_entities

        raw = d_entities.raw.get(machine_name, {})
        for fb in raw.get("fluid_boxes", []):
            if fb.get("production_type") != prod_type:
                continue
            for conn in fb.get("pipe_connections", []):
                rx, ry = float(conn["position"][0]), float(conn["position"][1])
                cdir = int(conn.get("direction", 0))
                if mirror:
                    rx, cdir = -rx, (16 - cdir) % 16
                for _ in range(rot_steps):
                    rx, ry = -ry, rx
                    cdir = (cdir + 4) % 16
                ix = math.floor(cx + rx)
                iy = math.floor(cy + ry)
                dx = 1 if cdir == 4 else (-1 if cdir == 12 else 0)
                dy = 1 if cdir == 8 else (-1 if cdir == 0 else 0)
                results.append((ix + dx, iy + dy, cdir))
                break
    except Exception:
        pass
    if not results and spec.supports_fluid:  # a furnace has no pipes: a made-up opening kept pipes away from it
        results.append((mx + w // 2, my - 1, 0))
    if prod_type == "input" and len(results) == 3:
        results = [results[0], results[2], results[1]]
    return results


PUMP_PER_SEC = 1_200  # a pump of normal quality (20 a tick)


def pipe_openings(name: str, x: int, y: int, direction: int) -> list[tuple[int, int, int]]:
    """Where pipes join a storage tank or a pump: (its own tile, way of the opening as 0, 4, 8 or 12). A pump gives the way
    out first, then the way in. Read from Factorio 2.1; neither can be mirrored there."""
    if name == "storage-tank":  # two opposite corners with two openings each
        return [(x + a, y + b, d) for a, b, d in (((0, 0, 0), (2, 2, 4), (2, 2, 8), (0, 0, 12)) if direction % 8 == 0 else ((2, 0, 0), (2, 0, 4), (0, 2, 8), (0, 2, 12)))]
    dx, dy = ((0, -1), (1, 0), (0, 1), (-1, 0))[direction // 4]
    return [(x + max(dx, 0), y + max(dy, 0), direction), (x + max(-dx, 0), y + max(-dy, 0), (direction + 8) % 16)]


def port_fluid(k: int, fluids: list[str], side: str) -> str | None:
    """What the connection number `k` of `get_fluidbox_ports` carries for a recipe with these fluids; None = nothing."""
    if len(fluids) == 1 or k < len(fluids):
        return fluids[min(k, len(fluids) - 1)]
    return fluids[0] if side == "input" and len(fluids) == 2 and k == 2 else None


@functools.lru_cache(maxsize=None)
def port_fluids(recipe: str, side: str) -> dict[int, str]:
    """Number of the connection (as `get_fluidbox_ports` lists them) -> the fluid it carries for this recipe.

    A recipe may name the opening of a fluid: basic oil processing takes crude oil by the second inlet and gives gas by the
    third outlet, as advanced oil processing does. Else a single fluid uses all of them, and more take turns.
    """
    from draftsman.data import recipes as d_recipes

    r = get_recipe(recipe)
    fluids = [n for n, _, kind in (r.ingredients if side == "input" else r.results) if kind == "fluid"]
    parts = d_recipes.raw.get(recipe, {}).get("ingredients" if side == "input" else "results") or []
    named = {p["name"]: p["fluidbox_index"] - 1 for p in parts if isinstance(p, dict) and p.get("fluidbox_index")}
    out = {k: n for n, k in named.items() if n in fluids}
    loose = [n for n in fluids if n not in named]
    if not named:
        return {k: f for k in range(9) if (f := port_fluid(k, loose, side))} if loose else {}
    free = [k for k in range(9) if k not in out]
    return out | dict(zip(free, loose))
