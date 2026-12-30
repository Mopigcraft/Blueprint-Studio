"""Production DAG solver with strict belt/lane/inserter throughput enforcement & multi-row belt splitting."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
import math
from typing import Any

from bp_studio.catalog import (
    stack_in,
    BEACON_POWER_KW,
    BELTS,
    INSERTERS,
    inserter_speed,
    MACHINES,
    QUALITY_MULT,
    RECIPES,
    MachineSpec,
    RecipeSpec,
    compute_beacon_effects,
    FUEL_ITEM,
    fuel_per_sec,
    left_per_craft,
    loop_items,
    made_per_craft,
    get_recipe,
    resolve_module_preset,
    scaled_module_effects,
    select_machine,
    spoil_ticks,
    swapped_machine,
    SILO,
    silo_rate,
)
from bp_studio.models import (
    BeaconStrategy,
    BeltLoadInfo,
    MachinePreferences,
    ModulePreset,
    PlacedEntity,
    MoreProduct,
    QualityTier,
    StudioConfig,
    SupplyChoices,
)

MAIN_BUS = {
    "iron-plate", "copper-plate", "steel-plate", "plastic-bar", "coal", "stone", "stone-brick",
    "sulfur", "water", "petroleum-gas", "light-oil", "heavy-oil", "sulfuric-acid", "lubricant", "crude-oil",
    "tungsten-plate", "tungsten-carbide", "holmium-plate", "holmium-solution", "electrolyte",
    "supercapacitor", "accumulator", "calcite", "carbon", "carbon-fiber",
}
PLANET_BASE_INPUTS: dict[str, set[str]] = {
    "direct_only": set(),
    "nauvis_main_bus": MAIN_BUS,
    # The main bus with its metal in pipes: foundries cast it, everything else (water, oil, acid) is as on the main bus.
    # Works on any planet, because casting asks for no planet; only lava and steam from acid tie a factory to Vulcanus
    "nauvis_molten_bus": MAIN_BUS - {"iron-plate", "copper-plate", "steel-plate"} | {"molten-iron", "molten-copper"},
    "vulcanus_raw_planet": {
        "lava", "calcite", "coal", "tungsten-ore", "sulfuric-acid",
    },
    "vulcanus_molten_bus": {  # the raw planet, but molten metal comes in instead of lava
        "molten-iron", "molten-copper", "calcite", "coal", "tungsten-ore", "sulfuric-acid",
    },
    # What recyclers make from scrap, sorted, and what comes out when some of it is recycled once more (gears -> iron plates,
    # cable -> copper plates, concrete -> bricks, red circuits -> green ones and plastic). Fulgora has no ore, coal or crude
    # oil; heavy oil is pumped from its sea, water is melted from the ice. Holmium plates are made from the ore
    "fulgora_scrap_bus": {
        "iron-gear-wheel", "solid-fuel", "concrete", "ice", "steel-plate", "battery", "stone", "advanced-circuit", "copper-cable",
        "processing-unit", "low-density-structure", "holmium-ore",
        "iron-plate", "copper-plate", "stone-brick", "electronic-circuit", "plastic-bar", "water", "heavy-oil",
    },
    "nauvis_raw_ores": {
        "iron-ore", "copper-ore", "coal", "stone", "water", "petroleum-gas", "light-oil", "heavy-oil", "sulfuric-acid",
        "lubricant", "sulfur", "crude-oil",
    },
}

VULCANUS_OVERRIDES: dict[str, str] = {
    "iron-plate": "casting-iron",
    "copper-plate": "casting-copper",
    "steel-plate": "casting-steel",
    "iron-gear-wheel": "casting-iron-gear-wheel",
    "copper-cable": "casting-copper-cable",
    "pipe": "casting-pipe",
    "low-density-structure": "casting-low-density-structure",
    "molten-iron": "molten-iron-from-lava",
    "molten-copper": "molten-copper-from-lava",
    "water": "steam-condensation",
    "steam": "acid-neutralisation",
    "heavy-oil": "simple-coal-liquefaction",
    "light-oil": "heavy-oil-cracking",
    "petroleum-gas": "light-oil-cracking",
    "solid-fuel": "solid-fuel-from-light-oil",  # not Vulcanus: where light oil comes by pipe (`_oil_source`)
}

# The planets as recipes and machines ask about them, from the game's own data (factorio-draftsman, planets.raw
# surface_properties). Nauvis lists none of the three there, so it has the game's defaults, the same as `oracle.surface_for`.
PLANETS: dict[str, dict[str, float]] = {
    "nauvis": {"pressure": 1000, "gravity": 10, "magnetic-field": 90},
    "vulcanus": {"pressure": 4000, "gravity": 40, "magnetic-field": 25},
    "gleba": {"pressure": 2000, "gravity": 20, "magnetic-field": 25},
    "fulgora": {"pressure": 800, "gravity": 8, "magnetic-field": 99},
    "aquilo": {"pressure": 300, "gravity": 15, "magnetic-field": 10},
}
# Fluids that one planet has in its ground or sea and that no recipe makes (same data: the planet's tiles and
# resources, and the recipes). Everything else can be made where it is needed, or comes by rocket.
ONLY_FROM: dict[str, str] = {"lava": "vulcanus", "ammoniacal-solution": "aquilo", "lithium-brine": "aquilo", "fluorine": "aquilo"}
# Sources to offer instead of one that does not fit, the most usual first
PRESETS_TO_OFFER = ("nauvis_main_bus", "vulcanus_molten_bus", "vulcanus_raw_planet", "fulgora_scrap_bus")
# The planet a set of sources is named after. The main bus is also how plates and fluids are brought to another planet.
HOME_OF = {"nauvis_main_bus": "nauvis", "nauvis_molten_bus": "nauvis", "nauvis_raw_ores": "nauvis", "vulcanus_raw_planet": "vulcanus", "vulcanus_molten_bus": "vulcanus", "fulgora_scrap_bus": "fulgora"}

IRON_CASTINGS = {"iron-plate", "steel-plate", "iron-gear-wheel", "pipe"}
COPPER_CASTINGS = {"copper-plate", "copper-cable"}
FROM_LAVA = {"molten-iron", "molten-copper"}  # in the overrides: melted from lava, else from ore and calcite
WATER_VULC = {"water", "steam"}
OIL_VULC = {"heavy-oil", "light-oil", "petroleum-gas"}
MAX_ROW_TILES = 36  # widest allowed stage row in machine tiles


@dataclass
class StagePlan:
    stage_index: int
    item_name: str
    recipe: RecipeSpec
    machine: MachineSpec
    required_per_sec: float
    exact_machines: float
    machine_count: int
    parallel_rows: int
    machines_per_row: int
    beacons_per_machine_est: float
    beacon_strategy_effective: BeaconStrategy
    machine_module: str
    beacon_module: str
    effective_speed: float
    effective_productivity: float
    power_kw_per_machine: float
    crafts_per_sec_each: float
    output_per_sec_each: float
    item_out_per_sec_each: float
    item_inputs_each: list[tuple[str, float]]
    fluid_inputs_each: list[tuple[str, float]]
    belt_cap: float
    lane_cap: float
    out_belt_cap: float
    max_belt_load_pct: float
    inserters_in: list[tuple[str, int, str]]   # (item_name, count_per_machine, inserter_name)
    inserter_out_count: int
    inserter_out_name: str
    inserter_status: str
    dual_lane_output: bool = False
    # What a layout has to carry away besides the product, when something in the stage spoils: "spoilage", and seeds
    waste: tuple[str, ...] = ()


WASTE = "spoilage"
WASTE_TRICKLE = 0.01  # spoilage hardly comes out of a running factory; the number only says that a way out is needed


def careful(stages: list[StagePlan]) -> bool:
    """Something in this factory spoils: only the row generator builds layouts that take spoilage out."""
    return any(s.waste for s in stages)


@dataclass
class DagSolution:
    stages: list[StagePlan]
    raw_inputs_per_sec: dict[str, float]
    byproducts_per_sec: dict[str, float]
    belt_loads: list[BeltLoadInfo]
    targets: dict[str, float] = field(default_factory=dict)


def on_one_planet(*names: str) -> bool:
    """Is there a planet that allows all these recipes? The game refuses a recipe where the pressure (and so on) is wrong."""
    from draftsman.data import recipes

    limits: dict[str, tuple[float, float]] = {}
    for name in names:
        for c in recipes.raw.get(name, {}).get("surface_conditions") or []:
            low, high = limits.get(c["property"], (-math.inf, math.inf))
            limits[c["property"]] = max(low, c.get("min", -math.inf)), min(high, c.get("max", math.inf))
    return all(low <= high for low, high in limits.values())


def water_from_outside(target_recipe: str, supply: SupplyChoices) -> bool:
    """Water would be made from acid, which works on Vulcanus only, for a product that cannot be made on Vulcanus."""
    acid = supply.water_source == "vulcanus_acid_steam" or (
        supply.water_source == "auto" and supply.planet_preset in ("vulcanus_molten_bus", "vulcanus_raw_planet"))
    return acid and not on_one_planet(target_recipe, VULCANUS_OVERRIDES["steam"])


def _oil_source(supply: SupplyChoices, base: set[str], overrides: set[str], roots: set[str]) -> None:
    """Changes `base` and `overrides`: the products of a refinery come by pipe, or are made here from coal."""
    if supply.oil_source == "gas_pipe":
        base |= OIL_VULC
        overrides -= OIL_VULC
    elif supply.oil_source == "vulcanus_coal_liquefaction":
        base -= OIL_VULC
        base |= {"coal", "calcite", "sulfuric-acid"}
        overrides |= OIL_VULC
    # Half the oil of the way from gas, and rocket fuel needs light oil anyway: one pipe instead of two
    if "light-oil" in base and "solid-fuel" not in roots:
        overrides.add("solid-fuel")


def _build_supply_rules(target_recipe: str, supply: SupplyChoices) -> tuple[set[str], set[str], str]:
    root_rec = get_recipe(target_recipe)
    root_item = root_rec.results[0][0]

    if supply.planet_preset == "exact":
        base = set(supply.external_items) - {root_item}
        return base, _break_loops(target_recipe, base, set()), target_recipe

    if supply.planet_preset == "direct_only":
        base = {ing[0] for ing in root_rec.ingredients}
        return base, set(), target_recipe

    base = set(PLANET_BASE_INPUTS[supply.planet_preset])
    overrides: set[str] = set()
    if supply.planet_preset in ("vulcanus_molten_bus", "vulcanus_raw_planet"):
        overrides |= IRON_CASTINGS | COPPER_CASTINGS | FROM_LAVA | WATER_VULC | OIL_VULC
    elif supply.planet_preset == "nauvis_molten_bus":
        overrides |= IRON_CASTINGS | COPPER_CASTINGS
    elif supply.planet_preset == "fulgora_scrap_bus":
        overrides |= OIL_VULC - {"heavy-oil"}  # cracked from the heavy oil of the sea: there is no crude oil

    # Per-lineage overrides chosen interactively by user
    if supply.iron_source != "auto":
        for k in ("iron-plate", "steel-plate", "iron-ore", "molten-iron"):
            base.discard(k)
        overrides -= IRON_CASTINGS | {"molten-iron"}
        if supply.iron_source == "plates":
            base.add("iron-plate")
            if root_item != "steel-plate":
                base.add("steel-plate")
        elif supply.iron_source == "ores":
            base.add("iron-ore")
        elif supply.iron_source == "molten":
            base.add("molten-iron")
            overrides |= IRON_CASTINGS
        elif supply.iron_source == "melt_ore":
            base.update({"iron-ore", "calcite"})
            overrides |= IRON_CASTINGS
        elif supply.iron_source == "lava":
            base.update({"lava", "calcite"})
            overrides |= IRON_CASTINGS | {"molten-iron"}

    if supply.copper_source != "auto":
        for k in ("copper-plate", "copper-ore", "molten-copper"):
            base.discard(k)
        overrides -= COPPER_CASTINGS | {"molten-copper"}
        if supply.copper_source == "plates":
            base.add("copper-plate")
        elif supply.copper_source == "ores":
            base.add("copper-ore")
        elif supply.copper_source == "molten":
            base.add("molten-copper")
            overrides |= COPPER_CASTINGS
        elif supply.copper_source == "melt_ore":
            base.update({"copper-ore", "calcite"})
            overrides |= COPPER_CASTINGS
        elif supply.copper_source == "lava":
            base.update({"lava", "calcite"})
            overrides |= COPPER_CASTINGS | {"molten-copper"}

    if ("iron-plate" in overrides) and ("copper-plate" in overrides):
        overrides.add("low-density-structure")
    else:
        overrides.discard("low-density-structure")

    if supply.water_source == "water_pipe" or water_from_outside(target_recipe, supply):
        base.add("water")
        overrides -= WATER_VULC
    elif supply.water_source == "vulcanus_acid_steam":
        base.discard("water")
        base.discard("steam")
        base.update({"calcite", "sulfuric-acid"})
        overrides |= WATER_VULC

    _oil_source(supply, base, overrides, {root_item})

    if supply.plastic_source == "ready_belt":
        base.add("plastic-bar")
    elif supply.plastic_source == "craft_on_site":
        base.discard("plastic-bar")

    for ext in supply.external_items:
        if ext != root_item:
            base.add(ext)

    base.discard(root_item)
    if root_item in loop_items(get_recipe(target_recipe)) and any(i == "steam" for i, _, _ in get_recipe(target_recipe).ingredients):
        base.add("steam")  # the block that feeds itself takes coal and steam from outside (`liquefaction.py`)

    eff_root = target_recipe
    if root_item in overrides and root_item in VULCANUS_OVERRIDES and VULCANUS_OVERRIDES[root_item] in RECIPES:
        eff_root = VULCANUS_OVERRIDES[root_item]
    return base, _break_loops(eff_root, base, overrides), eff_root


def _build_supply_rules_multi(recipes: list[str], supply: SupplyChoices) -> tuple[set[str], set[str], list[str]]:
    """Supply rules for 1 to 3 root recipes together. Single-recipe input delegates to `_build_supply_rules`."""
    if len(recipes) == 1:
        base, overrides, eff = _build_supply_rules(recipes[0], supply)
        return base, overrides, [eff]

    root_recs = [get_recipe(r) for r in recipes]
    root_items = {rec.results[0][0] for rec in root_recs}

    if supply.planet_preset == "exact":
        base = set(supply.external_items) - root_items
        return base, _break_loops_multi(recipes, base, set()), list(recipes)

    if supply.planet_preset == "direct_only":
        base = {ing[0] for rec in root_recs for ing in rec.ingredients} - root_items
        return base, set(), list(recipes)

    base = set(PLANET_BASE_INPUTS[supply.planet_preset])
    overrides: set[str] = set()
    if supply.planet_preset in ("vulcanus_molten_bus", "vulcanus_raw_planet"):
        overrides |= IRON_CASTINGS | COPPER_CASTINGS | FROM_LAVA | WATER_VULC | OIL_VULC
    elif supply.planet_preset == "nauvis_molten_bus":
        overrides |= IRON_CASTINGS | COPPER_CASTINGS
    elif supply.planet_preset == "fulgora_scrap_bus":
        overrides |= OIL_VULC - {"heavy-oil"}

    if supply.iron_source != "auto":
        for k in ("iron-plate", "steel-plate", "iron-ore", "molten-iron"):
            base.discard(k)
        overrides -= IRON_CASTINGS | {"molten-iron"}
        if supply.iron_source == "plates":
            base.add("iron-plate")
            if "steel-plate" not in root_items:
                base.add("steel-plate")
        elif supply.iron_source == "ores":
            base.add("iron-ore")
        elif supply.iron_source == "molten":
            base.add("molten-iron")
            overrides |= IRON_CASTINGS
        elif supply.iron_source == "melt_ore":
            base.update({"iron-ore", "calcite"})
            overrides |= IRON_CASTINGS
        elif supply.iron_source == "lava":
            base.update({"lava", "calcite"})
            overrides |= IRON_CASTINGS | {"molten-iron"}

    if supply.copper_source != "auto":
        for k in ("copper-plate", "copper-ore", "molten-copper"):
            base.discard(k)
        overrides -= COPPER_CASTINGS | {"molten-copper"}
        if supply.copper_source == "plates":
            base.add("copper-plate")
        elif supply.copper_source == "ores":
            base.add("copper-ore")
        elif supply.copper_source == "molten":
            base.add("molten-copper")
            overrides |= COPPER_CASTINGS
        elif supply.copper_source == "melt_ore":
            base.update({"copper-ore", "calcite"})
            overrides |= COPPER_CASTINGS
        elif supply.copper_source == "lava":
            base.update({"lava", "calcite"})
            overrides |= COPPER_CASTINGS | {"molten-copper"}

    if ("iron-plate" in overrides) and ("copper-plate" in overrides):
        overrides.add("low-density-structure")
    else:
        overrides.discard("low-density-structure")

    if supply.water_source == "water_pipe" or any(water_from_outside(r, supply) for r in recipes):
        base.add("water")
        overrides -= WATER_VULC
    elif supply.water_source == "vulcanus_acid_steam":
        base.discard("water")
        base.discard("steam")
        base.update({"calcite", "sulfuric-acid"})
        overrides |= WATER_VULC

    _oil_source(supply, base, overrides, root_items)

    if supply.plastic_source == "ready_belt":
        base.add("plastic-bar")
    elif supply.plastic_source == "craft_on_site":
        base.discard("plastic-bar")

    for ext in supply.external_items:
        if ext not in root_items:
            base.add(ext)

    base -= root_items

    eff_roots: list[str] = []
    for r, rec in zip(recipes, root_recs):
        item = rec.results[0][0]
        if item in overrides and item in VULCANUS_OVERRIDES and VULCANUS_OVERRIDES[item] in RECIPES:
            eff_roots.append(VULCANUS_OVERRIDES[item])
        else:
            eff_roots.append(r)
    return base, _break_loops_multi(eff_roots, base, overrides), eff_roots


def _break_loops_multi(eff_roots: list[str], base: set[str], overrides: set[str]) -> set[str]:
    """Like `_break_loops`, for several roots together."""
    if len(eff_roots) == 1:
        return _break_loops(eff_roots[0], base, overrides)
    root_items = {get_recipe(r).results[0][0] for r in eff_roots}
    while True:
        made = dict(_topological_order_multi(eff_roots, base, overrides))
        loop = {"water"} if "water" not in root_items and "water" in made and _needs("water", {"water", *root_items}, made, base) else set()
        if loop and "steam" in made and any(g[0] in root_items for g in get_recipe(made["steam"]).ingredients):
            loop.add("steam")
        if not loop:
            loop = {item for item, name in made.items() if item not in root_items and any(g[0] in root_items for g in get_recipe(name).ingredients)}
        if not loop:
            around = [item for item in made if item not in root_items and _needs(item, {item}, made, base)]
            loop = {"coal" if "coal" in around else around[0]} if around else set()
        if not loop:
            return overrides
        base |= loop
        if loop & {"steam", "water"}:
            base.add("water")
            overrides = overrides - WATER_VULC


def _break_loops(eff_root: str, base: set[str], overrides: set[str]) -> set[str]:
    """Adds to `base` what would otherwise be needed to make itself; returns the overrides that still hold."""
    root_item = get_recipe(eff_root).results[0][0]
    while True:
        made = dict(_topological_order(eff_root, base, overrides))
        # Water that needs water (steam from acid from water), or the product, to be made: it comes from outside
        loop = {"water"} if root_item != "water" and "water" in made and _needs("water", {"water", root_item}, made, base) else set()
        if loop and "steam" in made and any(g[0] == root_item for g in get_recipe(made["steam"]).ingredients):
            loop.add("steam")  # the steam is made from the product as well: parts of the factory have to know it
        if not loop:
            # Made from the product itself (coal from carbon, carbon from coal): the factory would eat more than it makes
            loop = {item for item, name in made.items() if item != root_item and any(g[0] == root_item for g in get_recipe(name).ingredients)}
        if not loop:
            # Or two things inside need each other: nothing would ever start
            around = [item for item in made if item != root_item and _needs(item, {item}, made, base)]
            loop = {"coal" if "coal" in around else around[0]} if around else set()
        if not loop:
            return overrides
        base |= loop
        if loop & {"steam", "water"}:
            base.add("water")
            overrides = overrides - WATER_VULC


def _needs(start: str, goals: set[str], made: dict[str, str], base: set[str]) -> bool:
    """Does making `start` take one of `goals`, directly or through other things made inside?"""
    seen: set[str] = set()
    todo = [start]
    while todo:
        for name, _, _ in get_recipe(made[todo.pop()]).ingredients:
            if name in goals and name not in base:
                return True
            if name in made and name not in base and name not in seen:
                seen.add(name)
                todo.append(name)
    return False


def settled(cfg: StudioConfig) -> StudioConfig:
    """The same settings with what has to come from outside because it is made from the product.

    Parts of the factory are planned on their own, for another product: without this they would make it again. The same
    for quality modules: they stay in the last stage, also when an earlier one is planned on its own.
    """
    as_is = cfg.supply
    recipes = [cfg.target_recipe, *(p.recipe for p in cfg.more_products)]
    base, overrides, eff_roots = _build_supply_rules_multi(recipes, as_is)
    if cfg.module_preset == ModulePreset.QUALITY_GRIND:
        inner = {name for _, name in _topological_order_multi(eff_roots, base, overrides)} - set(eff_roots) - set(recipes)
        if inner - set(cfg.speed_recipes):
            cfg = cfg.model_copy(update={"speed_recipes": sorted({*cfg.speed_recipes, *inner})})
    roots = {get_recipe(r).results[0][0] for r in recipes}
    if as_is.planet_preset == "exact":
        more = base - set(as_is.external_items) - roots  # loops only
    elif as_is.planet_preset == "direct_only":
        return cfg
    else:
        made_from = {i for i in base if (name := _resolve_recipe(i, overrides)) and any(g[0] in roots for g in get_recipe(name).ingredients)}
        more = made_from - set(PLANET_BASE_INPUTS.get(as_is.planet_preset, ())) - set(as_is.external_items)
    if not more:
        return cfg
    new = {"external_items": sorted({*as_is.external_items, *more})}
    if "steam" in more:
        new["water_source"] = "water_pipe"
    return cfg.model_copy(update={"supply": as_is.model_copy(update=new)})


def _resolve_recipe(item_name: str, overrides: set[str]) -> str | None:
    if item_name in overrides and item_name in VULCANUS_OVERRIDES and VULCANUS_OVERRIDES[item_name] in RECIPES:
        return VULCANUS_OVERRIDES[item_name]
    # What cannot be made here comes in from outside
    if item_name in RECIPES and RECIPES[item_name].problem in ("", "untested") and not RECIPES[item_name].top_only:
        return item_name
    for r_name, spec in RECIPES.items():
        if spec.problem in ("", "untested") and not spec.top_only and spec.results[0][0] == item_name and not r_name.startswith("casting-") and "from-lava" not in r_name:
            return r_name
    return None


def _topological_order(root_recipe: str, base_inputs: set[str], overrides: set[str]) -> list[tuple[str, str]]:
    visited: set[str] = set()
    post: list[tuple[str, str]] = []

    def dfs(item: str, explicit_rec: str | None = None) -> None:
        if item in visited:
            return
        if explicit_rec is None and item in base_inputs:
            return
        r_name = explicit_rec or _resolve_recipe(item, overrides)
        if r_name is None:
            return
        visited.add(item)
        spec = get_recipe(r_name)
        for iname, _, _ in spec.ingredients:
            if iname not in base_inputs:
                dfs(iname, None)
        post.append((item, r_name))

    r0 = get_recipe(root_recipe)
    dfs(r0.results[0][0], root_recipe)
    return list(reversed(post))


def _topological_order_multi(eff_roots: list[str], base_inputs: set[str], overrides: set[str]) -> list[tuple[str, str]]:
    """Top-down order (consumers before ingredients) for 1 to 3 root recipes."""
    if len(eff_roots) == 1:
        return _topological_order(eff_roots[0], base_inputs, overrides)
    explicit = {get_recipe(r).results[0][0]: r for r in eff_roots}
    visited: set[str] = set()
    post: list[tuple[str, str]] = []

    def dfs(item: str) -> None:
        if item in visited:
            return
        if item not in explicit and item in base_inputs:
            return
        r_name = explicit.get(item) or _resolve_recipe(item, overrides)
        if r_name is None:
            return
        visited.add(item)
        spec = get_recipe(r_name)
        for iname, _, _ in spec.ingredients:
            if iname not in base_inputs or iname in explicit:
                dfs(iname)
        post.append((item, r_name))

    for r in eff_roots:
        dfs(get_recipe(r).results[0][0])
    return list(reversed(post))


def _plan_inputs_multi(recipes: list[str], supply: SupplyChoices) -> tuple[list[str], list[str]]:
    """The recipes made inside the factory (inputs side first) and what has to be brought to it, for 1 to 3 roots."""
    if len(recipes) == 1:
        return _plan_inputs(recipes[0], supply)
    base, overrides, eff_roots = _build_supply_rules_multi(recipes, supply)
    topo = _topological_order_multi(eff_roots, base, overrides)
    outside: list[str] = []
    for _, rn in topo:
        for iname, _, _ in get_recipe(rn).ingredients:
            if iname == get_recipe(rn).results[0][0] and loop_items(get_recipe(rn)):
                continue
            if (iname in base or _resolve_recipe(iname, overrides) is None) and iname not in outside:
                outside.append(iname)
    burns = any(fuel_per_sec(select_machine(get_recipe(rn), MachinePreferences()).name, 1.0) for _, rn in topo)
    if burns and (FUEL_ITEM in base or _resolve_recipe(FUEL_ITEM, overrides) is None) and FUEL_ITEM not in outside:
        outside.append(FUEL_ITEM)
    return [rn for _, rn in reversed(topo)], outside


def _plan_inputs(recipe_name: str, supply: SupplyChoices) -> tuple[list[str], list[str]]:
    """The recipes made inside the factory (inputs side first) and what has to be brought to it."""
    from bp_studio import egg_farm

    if egg_farm.is_egg_farm(recipe_name):
        return [egg_farm.FEED, egg_farm.EGG, egg_farm.SCIENCE], [egg_farm.FLUX, "water"]
    base, overrides, eff_root = _build_supply_rules(recipe_name, supply)
    topo = _topological_order(eff_root, base, overrides)
    outside: list[str] = []
    for _, rn in topo:
        for iname, _, _ in get_recipe(rn).ingredients:
            if iname == get_recipe(rn).results[0][0] and loop_items(get_recipe(rn)):
                continue  # it makes that itself
            if (iname in base or _resolve_recipe(iname, overrides) is None) and iname not in outside:
                outside.append(iname)
    # What the machines burn comes in too, unless the factory makes it for them
    burns = any(fuel_per_sec(select_machine(get_recipe(rn), MachinePreferences()).name, 1.0) for _, rn in topo)
    if burns and (FUEL_ITEM in base or _resolve_recipe(FUEL_ITEM, overrides) is None) and FUEL_ITEM not in outside:
        outside.append(FUEL_ITEM)
    return [rn for _, rn in reversed(topo)], outside


def planets_for(made: list[str]) -> list[str]:
    """The planets that allow all these recipes and the machines that make them. None of them: only in space."""
    from draftsman.data import entities, recipes

    protos = [recipes.raw.get(n, {}) for n in made]
    protos += [entities.raw.get(select_machine(get_recipe(n), MachinePreferences()).name, {}) for n in made]
    conditions = [c for p in protos for c in p.get("surface_conditions") or []]
    return [
        planet for planet, has in PLANETS.items()
        if all(c.get("min", -math.inf) <= has[c["property"]] <= c.get("max", math.inf) for c in conditions)
    ]


def _no_common_planet(recipe_name: str, supply: SupplyChoices) -> dict[str, Any] | None:
    """What keeps this chain from running anywhere: a fluid that is not where the rest of it has to be."""
    made, outside = _plan_inputs(recipe_name, supply)
    # Steam from acid is only a way to get water, which can also come from outside: it does not tie a product to Vulcanus
    acid = VULCANUS_OVERRIDES["steam"]
    planets = planets_for([n for n in made if n != acid])
    bound = sorted(i for i in outside if i in ONLY_FROM)
    # Something made only in space has no planet to name
    if not planets or not bound:
        return None
    missing = [i for i in bound if ONLY_FROM[i] not in planets]
    at_home = False
    if not missing:
        # The product is not tied to a planet, but these sources are: lava, or acid that is taken apart for water
        vulcanus = supply.planet_preset.startswith("vulcanus") or str(supply.water_source).startswith("vulcanus") \
            or str(supply.oil_source).startswith("vulcanus")
        if "lava" not in bound and not (vulcanus and acid in made):
            return None
        missing = [i for i in bound if ONLY_FROM[i] != "vulcanus"]
        at_home = True
        if not missing:
            return None
    return {
        "planets": planets, "missing": missing, "vulcanus_sources": at_home,
        "missing_from": sorted({ONLY_FROM[i] for i in missing}),
    }


def _offer(recipe_name: str, supply: SupplyChoices) -> str | None:
    """A set of sources that works, keeping the player's other choices: first one of a planet where this can be made,
    else the main bus, whose plates and fluids can be brought anywhere. None when neither does."""
    fitting = []
    for preset in PRESETS_TO_OFFER:
        other = supply.model_copy(update={"planet_preset": preset})
        planets = planets_for(_plan_inputs(recipe_name, other)[0])
        home = HOME_OF[preset] in planets
        if preset != supply.planet_preset and planets and (home or preset == "nauvis_main_bus") and _no_common_planet(recipe_name, other) is None:
            fitting.append((not home, preset))
    return min(fitting, key=lambda f: f[0])[1] if fitting else None


def planet_conflict(recipe_name: str, supply: SupplyChoices) -> dict[str, Any] | None:
    """Does the chosen source ask for a fluid that is not on any planet where this can be made?

    None when it fits. Else the planets, the fluids, and the source to take instead (None when no source helps).
    """
    found = _no_common_planet(recipe_name, supply)
    return found and {**found, "preset": _offer(recipe_name, supply)}


def planet_note(recipe_name: str, supply: SupplyChoices) -> dict[str, Any] | None:
    """Where a factory with these recipes can stand, when that is not everywhere: every stage made inside counts.

    `planets` empty: no one planet allows them all (`space`: made on a space platform only). `here` False: not on the planet
    the chosen sources are named after, so it has to be built elsewhere and fed there; `preset` is then a better choice.
    """
    from draftsman.data import recipes

    made, _ = _plan_inputs(recipe_name, supply)
    why = [
        {"recipe": name, "display_name": get_recipe(name).display_name, "planets": where}
        for name in made if len(where := planets_for([name])) < len(PLANETS)
    ]
    if not why:
        return None
    planets = planets_for(made)
    home = HOME_OF.get(supply.planet_preset)
    here = bool(planets) and (home is None or home in planets)
    space = any(
        c["property"] == "gravity" and c.get("max") == 0 for n in made for c in recipes.raw.get(n, {}).get("surface_conditions") or []
    )
    offer = None if here else _offer(recipe_name, supply)
    if supply.planet_preset == "vulcanus_molten_bus" and planets == ["vulcanus"]:
        # Only the water and oil of Vulcanus keep it there, not the molten metal: the same bus with usual water works elsewhere too
        free = supply.model_copy(update={"planet_preset": "nauvis_molten_bus"})
        if "nauvis" in planets_for(_plan_inputs(recipe_name, free)[0]) and _no_common_planet(recipe_name, free) is None:
            offer = "nauvis_molten_bus"
    return {"planets": planets, "home": home, "here": here, "space": space, "why": why, "preset": offer}


def machine_swaps(made: list[str], prefs: MachinePreferences) -> list[dict[str, str]]:
    """Stages where the machine the player chose cannot make the recipe, so another one stands there."""
    return [
        {"recipe": name, "display_name": get_recipe(name).display_name, "wanted": wanted, "used": select_machine(get_recipe(name), prefs).name}
        for name in made if (wanted := swapped_machine(get_recipe(name), prefs))
    ]


def _no_common_planet_multi(recipes: list[str], supply: SupplyChoices) -> dict[str, Any] | None:
    if len(recipes) == 1:
        return _no_common_planet(recipes[0], supply)
    made, outside = _plan_inputs_multi(recipes, supply)
    acid = VULCANUS_OVERRIDES["steam"]
    planets = planets_for([n for n in made if n != acid])
    bound = sorted(i for i in outside if i in ONLY_FROM)
    if not planets or not bound:
        return None
    missing = [i for i in bound if ONLY_FROM[i] not in planets]
    at_home = False
    if not missing:
        vulcanus = supply.planet_preset.startswith("vulcanus") or str(supply.water_source).startswith("vulcanus") \
            or str(supply.oil_source).startswith("vulcanus")
        if "lava" not in bound and not (vulcanus and acid in made):
            return None
        missing = [i for i in bound if ONLY_FROM[i] != "vulcanus"]
        at_home = True
        if not missing:
            return None
    return {
        "planets": planets, "missing": missing, "vulcanus_sources": at_home,
        "missing_from": sorted({ONLY_FROM[i] for i in missing}),
    }


def _offer_multi(recipes: list[str], supply: SupplyChoices) -> str | None:
    if len(recipes) == 1:
        return _offer(recipes[0], supply)
    fitting = []
    for preset in PRESETS_TO_OFFER:
        other = supply.model_copy(update={"planet_preset": preset})
        planets = planets_for(_plan_inputs_multi(recipes, other)[0])
        home = HOME_OF[preset] in planets
        if preset != supply.planet_preset and planets and (home or preset == "nauvis_main_bus") and _no_common_planet_multi(recipes, other) is None:
            fitting.append((not home, preset))
    return min(fitting, key=lambda f: f[0])[1] if fitting else None


def planet_conflict_multi(recipes: list[str], supply: SupplyChoices) -> dict[str, Any] | None:
    if len(recipes) == 1:
        return planet_conflict(recipes[0], supply)
    found = _no_common_planet_multi(recipes, supply)
    return found and {**found, "preset": _offer_multi(recipes, supply)}


def planet_note_multi(recipes: list[str], supply: SupplyChoices) -> dict[str, Any] | None:
    if len(recipes) == 1:
        return planet_note(recipes[0], supply)
    from draftsman.data import recipes as raw_recipes

    made, _ = _plan_inputs_multi(recipes, supply)
    why = [
        {"recipe": name, "display_name": get_recipe(name).display_name, "planets": where}
        for name in made if len(where := planets_for([name])) < len(PLANETS)
    ]
    if not why:
        return None
    planets = planets_for(made)
    home = HOME_OF.get(supply.planet_preset)
    here = bool(planets) and (home is None or home in planets)
    space = any(
        c["property"] == "gravity" and c.get("max") == 0 for n in made for c in raw_recipes.raw.get(n, {}).get("surface_conditions") or []
    )
    offer = None if here else _offer_multi(recipes, supply)
    if supply.planet_preset == "vulcanus_molten_bus" and planets == ["vulcanus"]:
        free = supply.model_copy(update={"planet_preset": "nauvis_molten_bus"})
        if "nauvis" in planets_for(_plan_inputs_multi(recipes, free)[0]) and _no_common_planet_multi(recipes, free) is None:
            offer = "nauvis_molten_bus"
    return {"planets": planets, "home": home, "here": here, "space": space, "why": why, "preset": offer}


def inspect_recipe_supply(
    recipe_name: str,
    supply: SupplyChoices | None = None,
    machines: MachinePreferences | None = None,
    more_products: list[MoreProduct] | None = None,
) -> dict[str, Any]:
    """Fast (<1ms) dependency inspector powering the UI's interactive Required Materials selector."""
    rec = get_recipe(recipe_name)
    root_item = rec.results[0][0]
    all_recipes = [recipe_name, *(p.recipe for p in (more_products or []))]
    all_recs = [get_recipe(r) for r in all_recipes]
    root_items = {r.results[0][0] for r in all_recs}
    if len(root_items) < len(all_recipes):
        raise ValueError("Two chosen recipes make the same product.")
    raw_stop = {
        "iron-ore", "copper-ore", "coal", "stone", "tungsten-ore", "calcite",
        "water", "crude-oil", "petroleum-gas", "sulfuric-acid", "lubricant", "lava",
        "holmium-solution", "electrolyte",
    }
    seen: set[str] = set()
    upstream: list[str] = []

    def walk(item: str, explicit: str | None = None) -> None:
        if item in seen:
            return
        seen.add(item)
        r_name = explicit or _resolve_recipe(item, set())
        if r_name is None:
            return
        for iname, _, _ in get_recipe(r_name).ingredients:
            if iname not in upstream:
                upstream.append(iname)
            if iname not in raw_stop:
                walk(iname, None)

    for r_name, r_spec in zip(all_recipes, all_recs):
        walk(r_spec.results[0][0], r_name)
    up_set = set(upstream) | root_items

    uses_iron = bool(up_set & {"iron-plate", "iron-ore", "molten-iron", "steel-plate", "iron-gear-wheel", "pipe"})
    uses_copper = bool(up_set & {"copper-plate", "copper-ore", "molten-copper", "copper-cable"})
    uses_water = bool(up_set & {"water", "steam", "sulfur", "explosives", "sulfuric-acid"})
    uses_oil = bool(up_set & {"petroleum-gas", "light-oil", "heavy-oil", "plastic-bar", "sulfur"})
    uses_plastic = "plastic-bar" in up_set and "plastic-bar" not in root_items

    # Live preview of resulting stages & external bus inputs under current `supply`
    eff_supply = supply or SupplyChoices()
    made, ext_preview = _plan_inputs_multi(all_recipes, eff_supply)

    # Only what the plan really makes inside: what is delivered is not listed as made on site as well
    on_site = {get_recipe(rn).results[0][0] for rn in made}
    base_plates = {"iron-plate", "copper-plate", "steel-plate", "plastic-bar", "stone-brick", "calcite"}
    intermediates = [
        {"name": it, "display_name": RECIPES[it].display_name}
        for it in upstream
        if it in on_site and it not in root_items and it not in raw_stop and it not in base_plates and not it.startswith("molten-") and it in RECIPES
    ]

    if "agricultural-science-pack" in all_recipes:  # its eggs and nutrients go round inside: they cannot come from elsewhere
        intermediates = []

    return {
        "recipe": recipe_name,
        "display_name": rec.display_name,
        "group": rec.group,
        "root_item": root_item,
        "direct_ingredients": [{"name": n, "amount": a, "type": t} for n, a, t in rec.ingredients],
        "direct_results": [{"name": n, "amount": a, "type": t} for n, a, t in rec.results],
        "lineages": {
            "iron": uses_iron,
            "copper": uses_copper,
            "water": uses_water,
            "oil": uses_oil,
            "plastic": uses_plastic,
        },
        "intermediates": intermediates,
        "preview_stage_count": len(made),
        "preview_stages": made,
        "preview_external_inputs": sorted(ext_preview),
        "planet_conflict": planet_conflict_multi(all_recipes, eff_supply),
        "planet_note": planet_note_multi(all_recipes, eff_supply),
        "machine_swaps": machine_swaps(made, machines or MachinePreferences()),
    }


EASY = 0.9  # of what an inserter can move, before a better one is taken


def choose_inserter(flow_per_sec: float, config: StudioConfig, max_slots: int = 4) -> tuple[str, int, float]:
    """Select optimal inserter tier & parallel count (up to `max_slots` = machine width) guaranteeing `capacity >= flow_per_sec`."""
    order = ["inserter", "fast-inserter", "bulk-inserter", "stack-inserter"]
    max_idx = order.index(config.inserter_tier) if config.inserter_tier in order else 3
    slots = max(1, min(5, max_slots))

    # The simplest one that carries it alone (a little less than it can), else several of the best
    chosen = next((name for name in order[min(1, max_idx) : max_idx] if flow_per_sec <= inserter_speed(name, config) * EASY), order[max_idx])
    cap = inserter_speed(chosen, config)
    cnt = max(1, math.ceil(flow_per_sec / cap - 0.02))
    used = min(slots, cnt)
    return chosen, used, cap * used


def compute_stage_plan(
    stage_index: int,
    item_name: str,
    recipe_name: str,
    required_per_sec: float,
    config: StudioConfig,
    beacon_strategy_override: BeaconStrategy | None = None,
    min_parallel_rows: int = 1,
    reached_beacons: float | None = None,
    inner: bool = False,
) -> StagePlan:
    """`reached_beacons`: beacons per machine measured on a real layout; replaces the estimate when sizing the stage.
    `inner`: its product goes on into another machine of the factory, which only takes the normal quality."""
    rec = get_recipe(recipe_name)
    mach = select_machine(rec, config.machines)
    fast = rec.name in config.speed_recipes or (inner and config.module_preset == ModulePreset.QUALITY_GRIND)
    m_mod, b_mod, preset_allows_beacons = resolve_module_preset(config.module_preset, rec, mach, fast)

    eff_b_strat = beacon_strategy_override or config.beacon_strategy
    if not preset_allows_beacons:
        eff_b_strat = BeaconStrategy.NONE

    est_beacons: float = 0
    if eff_b_strat == BeaconStrategy.COMPACT:
        est_beacons = 2
    elif eff_b_strat == BeaconStrategy.SANDWICH:
        est_beacons = 6
    elif eff_b_strat == BeaconStrategy.AUTO:
        est_beacons = 3
    if reached_beacons is not None and eff_b_strat != BeaconStrategy.NONE:
        est_beacons = reached_beacons

    def _eval_with_beacons(n_beac: float) -> tuple[float, float, float, float, float, float]:
        base_spd = mach.crafting_speed * QUALITY_MULT[config.quality]
        m_spd = m_prod = m_cons = 0.0
        if m_mod and mach.module_slots > 0:
            s1, p1, c1 = scaled_module_effects(m_mod, config.quality)
            m_spd, m_prod, m_cons = s1 * mach.module_slots, p1 * mach.module_slots, c1 * mach.module_slots
        b_spd, b_cons = compute_beacon_effects(n_beac, b_mod, config.quality)
        eff_spd = base_spd * max(0.20, 1.0 + m_spd + b_spd)
        base_p = mach.base_productivity  # allow_productivity limits modules only, not the bonus built into a machine
        eff_prod = min(4.0, 1.0 + base_p + m_prod)
        pwr_kw = mach.power_kw * max(0.20, 1.0 + m_cons + b_cons)
        crafts_s = eff_spd / rec.energy_required
        out_each = crafts_s * left_per_craft(rec, rec.results[0][0], eff_prod)
        item_out_each = crafts_s * sum(made_per_craft(rec, n, eff_prod) for n, _, t in rec.results if t == "item")
        if mach.name == SILO:
            # its launches take time; the parts stay in the silo, so no arm takes them out
            slow = silo_rate(out_each, config.quality) / out_each
            crafts_s, out_each, item_out_each = crafts_s * slow, out_each * slow, 0.0
        return eff_spd, eff_prod, pwr_kw, crafts_s, out_each, item_out_each

    eff_spd, eff_prod, pwr_kw, crafts_s, out_each, item_out_each = _eval_with_beacons(est_beacons)
    exact_m = required_per_sec / max(1e-6, out_each)

    # Smart Rule: Skip beacons when a single machine works below 30% utilization (saves 480 kW/beacon + area!)
    if exact_m < 0.30 and eff_b_strat != BeaconStrategy.NONE:
        eff_b_strat = BeaconStrategy.NONE
        est_beacons = 0
        eff_spd, eff_prod, pwr_kw, crafts_s, out_each, item_out_each = _eval_with_beacons(0)
        exact_m = required_per_sec / max(1e-6, out_each)

    m_count = max(1, math.ceil(exact_m - 1e-9))

    item_in_each: list[tuple[str, float]] = []
    fluid_in_each: list[tuple[str, float]] = []
    for iname, iamt, itype in rec.ingredients:
        if iname in loop_items(rec):  # a part of it comes back: only the rest has to be brought
            iamt = -left_per_craft(rec, iname, eff_prod)
            if iamt <= 0:
                continue
        r = crafts_s * iamt
        if itype == "fluid":
            fluid_in_each.append((iname, r))
        else:
            item_in_each.append((iname, r))
    fuel = fuel_per_sec(mach.name, pwr_kw)
    if fuel:
        item_in_each.append((FUEL_ITEM, fuel))
    handled = [n for n, _ in item_in_each] + [n for n, _, t in rec.results if t == "item"]
    seeds = tuple(n for n, _, _ in rec.results[1:] if n.endswith("-seed"))
    waste = (WASTE, *seeds) if any(spoil_ticks(n) for n in handled) else ()
    # Rule #15: Sort solid inputs descending by flow rate so highest-flow item gets the NEAR belt (stack/bulk inserter)
    # and lowest-flow item gets the FAR belt (long-handed inserter)!
    item_in_each.sort(key=lambda x: -x[1])

    ins_in: list[tuple[str, int, str]] = []
    ins_ok = True
    fed = 1.0  # how much of its speed a machine can use: inserters and the belt beside it carry only so much
    for iname, rate in item_in_each:
        in_name, in_cnt, in_cap = choose_inserter(rate, config, max_slots=max(1, mach.width - (1 if len(item_in_each) >= 2 else 0)))
        ins_in.append((iname, in_cnt, in_name))
        fed = min(fed, in_cap / rate, BELTS[config.belt_tier].items_per_sec / rate)
        if in_cap < rate * 0.95:
            ins_ok = False

    if item_out_each > 0:
        out_ins_name, out_ins_cnt, out_cap = choose_inserter(item_out_each, config, max_slots=mach.width)
        fed = min(fed, out_cap / item_out_each)
        if out_cap < item_out_each * 0.95:
            ins_ok = False
    else:
        out_ins_name, out_ins_cnt = config.inserter_tier, 0

    # All of them have to find room beside the machine, and long arms carry about a third
    room = sum(rate / inserter_speed(config.inserter_tier, config) for _, rate in item_in_each)
    fed = min(fed, mach.width / max(1e-6, room))
    m_count = max(m_count, math.ceil(exact_m * config.headroom / max(0.02, fed) - 0.05))

    # Strict Belt Throughput & Automatic Multi-Row Belt Splitting!
    belt_spec = BELTS[config.belt_tier]
    belt_cap = belt_spec.items_per_sec
    lane_cap = belt_cap * 0.5
    out_belt_cap = belt_cap * (4.0 if out_ins_name == "stack-inserter" else 1.0)

    # Determine how many parallel rows are required so NO belt ever exceeds 100% capacity!
    max_input_ratio = max((rate * m_count / belt_cap for _, rate in item_in_each), default=0.0)
    output_ratio = (item_out_each * m_count / out_belt_cap) if item_out_each > 0 else 0.0
    auto_rows = max(1, min(4, math.ceil(max(max_input_ratio, output_ratio, 1e-6))))
    # Re-sized stages can need dozens of machines: split them so one row is not absurdly wide
    width_rows = min(4, math.ceil(m_count * mach.width / MAX_ROW_TILES))
    parallel_rows = max(auto_rows, width_rows, min(4, min_parallel_rows))
    if parallel_rows > m_count:
        parallel_rows = m_count
    m_per_row = max(1, math.ceil(m_count / parallel_rows))
    m_count = m_per_row * parallel_rows

    row_in_load = max((rate * m_per_row / belt_cap * 100.0 for _, rate in item_in_each), default=0.0)
    row_out_load = (item_out_each * m_per_row / out_belt_cap * 100.0) if item_out_each > 0 else 0.0
    max_belt_load = round(max(row_in_load, row_out_load), 1)
    # Use dual-lane side-loading when output exceeds 1 lane (>48% of belt capacity) or uses >=2 output inserters per machine
    dual_lane_out = (item_out_each > 0) and (row_out_load > 48.0 or out_ins_cnt >= 2) and (not fluid_in_each)

    return StagePlan(
        stage_index=stage_index,
        item_name=item_name,
        recipe=rec,
        machine=mach,
        required_per_sec=round(required_per_sec, 9),
        exact_machines=round(exact_m, 9),
        machine_count=m_count,
        parallel_rows=parallel_rows,
        machines_per_row=m_per_row,
        beacons_per_machine_est=est_beacons,
        beacon_strategy_effective=eff_b_strat,
        machine_module=m_mod,
        beacon_module=b_mod,
        effective_speed=round(eff_spd, 3),
        effective_productivity=round(eff_prod, 3),
        power_kw_per_machine=round(pwr_kw, 1),
        crafts_per_sec_each=crafts_s,
        output_per_sec_each=out_each,
        item_out_per_sec_each=item_out_each,
        item_inputs_each=item_in_each,
        fluid_inputs_each=fluid_in_each,
        belt_cap=belt_cap,
        lane_cap=lane_cap,
        out_belt_cap=out_belt_cap,
        max_belt_load_pct=max_belt_load,
        inserters_in=ins_in,
        inserter_out_count=out_ins_cnt,
        inserter_out_name=out_ins_name,
        inserter_status="OK" if ins_ok else "Bottleneck",
        dual_lane_output=dual_lane_out,
        waste=waste,
    )


def _short(rate: float) -> float:
    """Three places, and a trickle keeps its value: rounded to 0 it got no belt out, and the factory stood in the game."""
    return round(rate, 3) if rate >= 0.1 else round(rate, 9)


def validate_multi_products(config: StudioConfig) -> None:
    """Refuse combinations of products that cannot be planned together, with a plain reason."""
    if not config.more_products:
        return
    from bp_studio import egg_farm
    from bp_studio.loops import is_loop
    from bp_studio.refinery import is_refinery_recipe

    recipes = [config.target_recipe, *(p.recipe for p in config.more_products)]
    seen_items: dict[str, str] = {}
    for r in recipes:
        rec = get_recipe(r)
        if rec.problem and rec.problem != "untested":
            raise ValueError(f"'{r}' is not supported yet ({rec.problem}).")
        if egg_farm.is_egg_farm(r):
            raise ValueError(f"'{rec.display_name}' cannot be combined with other products yet.")
        if is_loop(r):
            raise ValueError(f"'{rec.display_name}' feeds itself and cannot be combined with other products yet.")
        if is_refinery_recipe(r):
            raise ValueError(f"'{rec.display_name}' cannot be combined with other products yet.")
        item = rec.results[0][0]
        if item in seen_items:
            raise ValueError(f"'{seen_items[item]}' and '{r}' both make {item}.")
        seen_items[item] = r
        if any(spoil_ticks(n) for n, _, _ in (*rec.ingredients, *rec.results)):
            raise ValueError(f"'{rec.display_name}' spoils and cannot be combined with other products yet.")
        if select_machine(rec, config.machines).name == SILO:
            raise ValueError(f"'{rec.display_name}' cannot be combined with other products yet.")
    made, _ = _plan_inputs_multi(recipes, config.supply)
    if any(spoil_ticks(n) for rn in made for n, _, _ in (*get_recipe(rn).ingredients, *get_recipe(rn).results)):
        raise ValueError("Perishable products cannot be combined with other products yet.")
    acid = VULCANUS_OVERRIDES["steam"]
    if not planets_for([n for n in made if n != acid]):
        from draftsman.data import recipes as raw_recipes

        all_space = all(
            any(c["property"] == "gravity" and c.get("max") == 0 for c in raw_recipes.raw.get(n, {}).get("surface_conditions") or [])
            or not (raw_recipes.raw.get(n, {}).get("surface_conditions") or [])
            for n in made
        )
        if not all_space:
            raise ValueError("These products cannot be made on the same planet.")


def solve_production_dag(
    config: StudioConfig,
    beacon_strategy_override: BeaconStrategy | None = None,
    stage_row_overrides: dict[str, int] | None = None,
    stage_beacon_overrides: dict[str, BeaconStrategy] | None = None,
    reached_beacons: dict[str, float] | None = None,
) -> DagSolution:
    """Solve full production DAG from `config.target_recipe` (and any `config.more_products`) down to supply sources."""
    from bp_studio import egg_farm  # it builds on this module

    if not config.more_products and egg_farm.is_egg_farm(config.target_recipe):
        return egg_farm.farm_dag(config)
    if config.more_products:
        validate_multi_products(config)
    orders = [(config.target_recipe, config.target_items_per_sec), *((p.recipe, p.items_per_sec) for p in config.more_products)]
    recipes = [r for r, _ in orders]
    base_inputs, overrides, eff_roots = _build_supply_rules_multi(recipes, config.supply)
    top_down = _topological_order_multi(eff_roots, base_inputs, overrides)
    targets = {get_recipe(r).results[0][0]: rate for r, rate in orders}
    root_items = set(targets)
    row_ovr = stage_row_overrides or {}
    beac_ovr = stage_beacon_overrides or {}

    item_demand: dict[str, float] = defaultdict(float)
    for item, rate in targets.items():
        item_demand[item] += rate
    raw_demand: dict[str, float] = defaultdict(float)
    byproducts: dict[str, float] = defaultdict(float)
    consumed_internally = {
        iname for _, rn in top_down for iname, _, _ in get_recipe(rn).ingredients
        if iname not in base_inputs and _resolve_recipe(iname, overrides) is not None
    }

    plans_top_down: list[StagePlan] = []
    for idx, (item_name, rec_name) in enumerate(top_down):
        req = item_demand[item_name]
        is_inner = (idx > 0) if len(orders) == 1 else (item_name not in root_items or item_name in consumed_internally)
        sp = compute_stage_plan(
            stage_index=idx + 1,
            item_name=item_name,
            recipe_name=rec_name,
            required_per_sec=req,
            config=config,
            beacon_strategy_override=beac_ovr.get(rec_name, beacon_strategy_override),
            reached_beacons=(reached_beacons or {}).get(rec_name),
            min_parallel_rows=row_ovr.get(rec_name, 1),
            inner=is_inner,
        )
        # Track secondary byproducts (e.g., stone from lava!); a stage with waste takes its seeds out with it
        if sp.waste:
            byproducts[WASTE] += WASTE_TRICKLE
        for res_name, _, _ in () if sp.waste else [r for r in sp.recipe.results[1:] if r[0] not in loop_items(sp.recipe)]:
            byproducts[res_name] += sp.crafts_per_sec_each * made_per_craft(sp.recipe, res_name, sp.effective_productivity) * sp.exact_machines

        for iname, irate_one in (*sp.item_inputs_each, *sp.fluid_inputs_each):
            flow = irate_one * sp.exact_machines
            # With several products one of them can feed another. A recipe that takes what it makes (fish from fish) still
            # gets it from outside when it is the only product
            if iname not in base_inputs and (len(orders) > 1 and iname in root_items or _resolve_recipe(iname, overrides) is not None):
                item_demand[iname] += flow
            else:
                raw_demand[iname] += flow

        plans_top_down.append(sp)

    # Reverse to upstream-first order and renumber 1..K
    stages = list(reversed(plans_top_down))
    for i, sp in enumerate(stages, start=1):
        sp.stage_index = i

    belt_cap = BELTS[config.belt_tier].items_per_sec
    fluid_names = {
        x[0] for sp in stages for x in (*sp.recipe.ingredients, *sp.recipe.results) if x[2] == "fluid"
    }
    belt_loads: list[BeltLoadInfo] = []
    for iname, flow in sorted(raw_demand.items()):
        if iname in fluid_names:
            continue
        carries = belt_cap * stack_in(config, iname)
        lanes = max(1, math.ceil(flow / (carries * 0.5)))
        belts = max(1, math.ceil(flow / carries))
        util = round((flow / (belts * carries)) * 100.0, 1)
        belt_loads.append(
            BeltLoadInfo(
                item_name=iname,
                flow_per_sec=round(flow, 2),
                belt_capacity=carries,
                lanes_needed=lanes,
                belts_needed=belts,
                utilization_pct=util,
                overloaded=flow > carries * 4,
            )
        )

    return DagSolution(
        stages=stages,
        raw_inputs_per_sec={k: _short(v) for k, v in sorted(raw_demand.items())},
        byproducts_per_sec={k: _short(v) for k, v in sorted(byproducts.items())},
        belt_loads=belt_loads,
        targets=targets,
    )


# A beacon of higher quality draws less (`beacon_power_usage_multiplier` of the game)
BEACON_POWER_MULT = {QualityTier.NORMAL: 1.0, QualityTier.UNCOMMON: 5 / 6, QualityTier.RARE: 4 / 6,
                     QualityTier.EPIC: 3 / 6, QualityTier.LEGENDARY: 1 / 6}


def estimate_power_mw(
    entities: list[PlacedEntity],
    beacon_counts_by_primary: list[int],
    config: StudioConfig,
) -> float:
    total_kw = 0.0
    p_idx = 0
    for e in entities:
        if e.role in ("primary", "sub_craft") and e.name in MACHINES:
            bc = beacon_counts_by_primary[p_idx] if (e.role == "primary" and p_idx < len(beacon_counts_by_primary)) else 0
            if e.role == "primary":
                p_idx += 1
            mspec = MACHINES[e.name]
            m_cons = 0.0
            for mn, mc in e.modules.items():
                _, _, c1 = scaled_module_effects(mn, config.quality)
                m_cons += c1 * mc
            _, b_mod, _ = resolve_module_preset(config.module_preset, get_recipe(e.recipe or config.target_recipe), mspec)
            _, b_cons = compute_beacon_effects(bc, b_mod, config.quality)
            total_kw += mspec.power_kw * max(0.20, 1.0 + m_cons + b_cons)
        elif e.role == "beacon":
            total_kw += BEACON_POWER_KW * BEACON_POWER_MULT[e.quality]
        elif e.role == "inserter" and e.name in INSERTERS:
            total_kw += INSERTERS[e.name].power_kw
    return round(total_kw / 1000.0, 3)
