"""What the player (or an agent in the game) has researched, and what that means for a layout.

The defaults of the app are end game. An agent that plays from the start says `tech_stage` or gives the list of what it has
researched; from that come the belts, inserters, poles, machines, modules and the inserter research a layout is planned
with, and an order that needs more than that is refused with the name of the technology.

`TECHS` was read out of Factorio 2.1.28 with Space Age by `agent/dump_techs.py`.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable
from dataclasses import dataclass, field
import difflib
import functools
from typing import Any

from bp_studio.catalog import BELTS, RESEARCH
from bp_studio.models import BlueprintVariant, StudioConfig

DISPLAY = "display-panel"
LONG = "long-handed-inserter"

NAUVIS = ("automation-science-pack", "logistic-science-pack", "military-science-pack", "chemical-science-pack",
          "production-science-pack", "utility-science-pack", "space-science-pack")


@dataclass(frozen=True)
class Stage:
    """A usual set of gear for a stage of the game. `packs`: what may be researched by then; None: everything.

    `techs`: only these (with what comes before them), when the stage is over before all of its packs' technologies are there.
    """

    packs: tuple[str, ...] | None
    gear: dict[str, Any]
    techs: tuple[str, ...] = ()


# `research` is a step behind what the packs allow on purpose: the bonuses of inserters are researched later than the gear
# itself, and a layout planned with bonuses the player does not have yet makes less than it promised.
_EARLY = {
    "belt_tier": "transport-belt", "inserter_tier": "inserter", "pole_type": "small-electric-pole", "module_preset": "none",
    "beacon_strategy": "none", "research": "early",
    "machines": {"electronics": "assembling-machine-1", "metallurgy": "assembling-machine-1", "assembling": "assembling-machine-1",
                 "chemistry": "chemical-plant", "furnace": "stone-furnace"}}
STAGES: dict[str, Stage] = {
    # before Logistics: no splitters and no undergrounds
    "start": Stage(NAUVIS[:1], _EARLY, ("automation", "electric-mining-drill")),
    "early": Stage(NAUVIS[:1], _EARLY),
    "green": Stage(NAUVIS[:2], {
        "belt_tier": "fast-transport-belt", "inserter_tier": "fast-inserter", "pole_type": "medium-electric-pole", "module_preset": "none",
        "beacon_strategy": "none", "research": "early",
        "machines": {"electronics": "assembling-machine-2", "metallurgy": "assembling-machine-2", "assembling": "assembling-machine-2",
                     "chemistry": "chemical-plant", "furnace": "steel-furnace"}}),
    "blue": Stage(NAUVIS[:4], {
        "belt_tier": "fast-transport-belt", "inserter_tier": "bulk-inserter", "pole_type": "auto_substation", "module_preset": "nauvis_tier1",
        "beacon_strategy": "none", "research": "green",
        "machines": {"electronics": "assembling-machine-2", "metallurgy": "assembling-machine-2", "assembling": "assembling-machine-2",
                     "chemistry": "chemical-plant", "furnace": "electric-furnace"}}),
    "space": Stage(NAUVIS, {
        "belt_tier": "express-transport-belt", "inserter_tier": "bulk-inserter", "pole_type": "auto_substation", "module_preset": "midgame_tier2",
        "beacon_strategy": "auto", "research": "blue",
        "machines": {"electronics": "assembling-machine-3", "metallurgy": "assembling-machine-3", "assembling": "assembling-machine-3",
                     "chemistry": "chemical-plant", "furnace": "electric-furnace"}}),
    "endgame": Stage(None, {}),
}

# Best first. Electric furnaces are left out of metallurgy: they press no gears, and the planner then takes a foundry
MACHINE_ORDER = {
    "electronics": ("electromagnetic-plant", "assembling-machine-3", "assembling-machine-2", "assembling-machine-1"),
    "metallurgy": ("foundry", "assembling-machine-3", "assembling-machine-2", "assembling-machine-1"),
    "assembling": ("assembling-machine-3", "assembling-machine-2", "assembling-machine-1"),
    "chemistry": ("chemical-plant",),  # the cryogenic plant only when asked for: it is not better at everything
    "furnace": ("electric-furnace", "steel-furnace", "stone-furnace"),
}
# What a set of modules needs, best set first
MODULE_NEEDS = {
    "max_prod_speed_beacons": ("productivity-module-3", "speed-module-3", "beacon"),
    "midgame_tier2": ("productivity-module-2", "speed-module-2", "beacon"),
    "nauvis_tier1": ("productivity-module", "speed-module"),
}
QUALITY_TECH = {"uncommon": "quality-module", "rare": "quality-module", "epic": "epic-quality", "legendary": "legendary-quality"}


class UnknownName(ValueError):
    """Neither a technology nor an item of the game."""


@functools.cache
def _unlocked_by() -> dict[str, tuple[str, ...]]:
    """recipe -> the technologies that give it."""
    out: dict[str, tuple[str, ...]] = {}
    for tech, (_, recipes, _, _) in TECHS.items():
        for r in recipes.split():
            out[r] = (*out.get(r, ()), tech)
    return out


def with_prerequisites(techs: Iterable[str]) -> frozenset[str]:
    seen: set[str] = set()
    todo = list(techs)
    while todo:
        if (t := todo.pop()) not in seen:
            seen.add(t)
            todo += TECHS[t][0].split()
    return frozenset(seen)


@functools.cache
def _packs_of(tech: str) -> frozenset[str]:
    """Every science pack that has to be made before this technology is there, its prerequisites included."""
    return frozenset(p for t in with_prerequisites([tech]) for p in TECHS[t][2].split())


@dataclass(frozen=True)
class Known:
    """What can be built. `extra`: gear the caller named itself, which counts as there."""

    techs: frozenset[str]
    recipes: frozenset[str]
    stage: str = ""  # known from a stage and not from a list
    extra: frozenset[str] = field(default_factory=frozenset)

    def has(self, name: str) -> bool:
        return name in self.recipes or name in self.extra or (name not in START_RECIPES and name not in _unlocked_by())

    def to_research(self, name: str) -> list[str]:
        """The technologies still missing for this recipe, the nearest way, in the order they can be researched."""
        ways = [with_prerequisites([t]) - self.techs for t in _unlocked_by().get(name, ())]
        return in_order(min(ways, key=lambda w: (len(w), sorted(w)))) if ways else []

    def why_not(self, name: str) -> str:
        need = self.to_research(name)
        shown = ", ".join(need[-4:])
        more = f" and {len(need) - 4} before it" if len(need) > 4 else ""
        return f"'{name}' (needs technology: {shown}{more})"


def in_order(techs: Collection[str]) -> list[str]:
    return sorted(techs, key=lambda t: (len(with_prerequisites([t])), t))


def _known(techs: frozenset[str], single: Iterable[str] = (), **more: Any) -> Known:
    return Known(techs, START_RECIPES | set(single) | {r for t in techs for r in TECHS[t][1].split()}, **more)


def at_stage(stage: str) -> Known | None:
    """Everything the science packs of this stage allow; None for the end game, where nothing is missing."""
    packs, only = STAGES[stage].packs, STAGES[stage].techs
    if packs is None:
        return None
    if only:
        return _known(with_prerequisites(only), stage=stage)
    return _known(frozenset(t for t in TECHS if _packs_of(t) <= set(packs)), stage=stage)


def from_list(names: Iterable[str]) -> Known:
    """From names of technologies or items. Whoever has a technology has what comes before it, and whoever can make an item
    has its technology; where several give the item, only what all of them need."""
    techs: set[str] = set()
    single: set[str] = set()
    for name in names:
        if name in TECHS:
            techs.add(name)
        elif name in _unlocked_by():
            single.add(name)
            techs |= frozenset.intersection(*(with_prerequisites([t]) for t in _unlocked_by()[name]))
        elif name not in START_RECIPES:
            near = difflib.get_close_matches(name, [*TECHS, *_unlocked_by()], 4, 0.6)
            raise UnknownName(f"'{name[:80]}' is neither a technology nor a craftable item of Factorio 2.1 + Space Age."
                              + (f" Close names: {', '.join(near)}." if near else ""))
    return _known(with_prerequisites(techs), single)


def research_level(techs: Collection[str]) -> str:
    """The highest step of `catalog.RESEARCH` whose bonuses are all there."""
    have = {"hand": 0, "bulk": 0, "belt": 0}
    for t in techs:
        for part in TECHS[t][3].split():
            kind, amount = part.split("=")
            have[kind] += int(amount)
    good = [name for name, r in RESEARCH.items() if r.stack <= have["hand"] and r.bulk <= have["bulk"] and r.belt_stack <= have["belt"]]
    return good[-1] if good else "early"


def gear_for(known: Known) -> dict[str, Any]:
    """The best gear that is there, as fields of `StudioConfig`. What is missing altogether gets the simplest thing, and
    `missing_gear` then says what to research."""
    best = lambda order: next((n for n in order if known.has(n)), order[-1])  # noqa: E731
    return {
        "belt_tier": best(tuple(reversed(BELTS))),
        "inserter_tier": best(("stack-inserter", "bulk-inserter", "fast-inserter", "inserter")),
        "pole_type": "auto_substation" if known.has("substation") else best(("medium-electric-pole", "small-electric-pole")),
        "module_preset": next((p for p, needs in MODULE_NEEDS.items() if all(known.has(n) for n in needs)), "none"),
        "beacon_strategy": "auto" if known.has("beacon") else "none",
        "research": research_level(known.techs),
        "machines": {kind: best(order) for kind, order in MACHINE_ORDER.items()},
    }


def choose(stage: str | None, researched: list[str] | None, named: Collection[str] = ()) -> tuple[dict[str, Any], Known | None]:
    """(settings that take the place of the end game defaults, what is known or None when nothing has to be checked).

    A list is the truth: it decides also when a stage is given, which then only says what is usual. `named`: gear the
    caller asked for by name. Beside a stage, which is a guess, that counts as there; against a list it does not."""
    if researched is not None:
        known = from_list(researched)
        gear = gear_for(known)
        if stage is not None and STAGES[stage].gear:
            usual = STAGES[stage].gear
            gear = {k: _lower(k, usual[k], v, known) for k, v in gear.items()}
    elif stage is not None:
        gear, known = dict(STAGES[stage].gear), at_stage(stage)
        if known is not None:
            more = {n for name in named for n in (family(name) if name in BELTS and name != "transport-belt" else (name,))}  # plain belts are there from the start, without Logistics
            known = Known(known.techs, known.recipes, known.stage, frozenset(more))
    else:
        return {}, None
    if known is not None:
        gear["allow_long_inserters"] = known.has(LONG)
        gear["allow_logistics"] = known.has("splitter") and known.has("underground-belt")
        gear["add_io_signposts"] = known.has(DISPLAY)  # the panels that name what comes in where
    return gear, known


def gear_items(pole: str, modules: str, beacons: str) -> list[str]:
    """The items behind settings that are not named after one."""
    out = [{"auto_substation": "substation"}.get(pole, pole)] if pole else []
    tier = {"max_prod_speed_beacons": "-3", "max_speed": "-3", "eco_low_power": "-3", "quality_grind": "-3", "midgame_tier2": "-2", "nauvis_tier1": ""}.get(modules)
    if tier is not None:
        out += [f"{kind}-module{tier}" for kind in ("speed", "productivity", "efficiency", "quality")]
    if beacons not in ("", "none") or modules in ("max_prod_speed_beacons", "max_speed", "midgame_tier2"):
        out.append("beacon")
    return out


def _lower(key: str, usual: Any, best: Any, known: Known) -> Any:
    """The usual thing of a stage when it is there, else the best that is."""
    if key == "machines":
        return {kind: usual[kind] if known.has(usual[kind]) else best[kind] for kind in best}
    if key == "research":
        return min(usual, best, key=list(RESEARCH).index)
    if key == "module_preset":
        return usual if all(known.has(n) for n in MODULE_NEEDS.get(usual, ())) else best
    if key == "beacon_strategy":
        return "none" if "none" in (usual, best) else best
    return usual if known.has("substation" if usual == "auto_substation" else usual) else best


def family(belt: str) -> tuple[str, str, str]:
    b = BELTS[belt]
    return b.belt_name, b.underground_name, b.splitter_name


def missing_gear(cfg: StudioConfig, known: Known) -> list[str]:
    """Gear of the settings that is not there yet, in words."""
    want = [cfg.belt_tier, cfg.inserter_tier, "substation" if cfg.pole_type == "auto_substation" else cfg.pole_type]
    out = [known.why_not(n) for n in want if not known.has(n)]
    tech = QUALITY_TECH.get(cfg.quality.value)
    if tech and tech not in known.techs and not known.extra & {cfg.quality.value}:
        out.append(f"{cfg.quality.value} quality (needs technology: {tech})")
    return out


def missing_in_plan(stages: Iterable[tuple[str, str, str, str]], target: str, known: Known) -> list[str]:
    """`stages`: (recipe, machine, module, beacon module). What of them cannot be made or built yet, in words."""
    out: dict[str, str] = {}
    for recipe, machine, module, beacon in stages:
        if not known.has(recipe):
            out[recipe] = f"the recipe {known.why_not(recipe)}" + ("" if recipe == target else " unless it comes from outside (external_items)")
        for thing in (machine, module, *((beacon, "beacon") if beacon else ())):
            if thing and not known.has(thing):
                out.setdefault(thing, known.why_not(thing))
    return list(out.values())


def not_allowed(v: BlueprintVariant, cfg: StudioConfig, known: Known | None) -> list[str]:
    """Things in a finished layout that the settings rule out or that are not researched. The search does not keep to all
    of it by itself: the block engine places beacons also with `beacon_strategy` none."""
    names = {e.name for e in v.entities} | {m for e in v.entities for m in e.modules}
    if not cfg.add_io_signposts:
        names.discard(DISPLAY)  # not in the blueprint string
    bad = {n for n in names if known is not None and not known.has(n)}
    if cfg.beacon_strategy.value == "none":
        bad |= names & {"beacon"}
    if not cfg.allow_long_inserters:
        bad |= names & {LONG}
    return sorted(bad)


# name -> (prerequisites, recipes it gives, science packs, bonuses for inserters and belts)
TECHS: dict[str, tuple[str, str, str, str]] = {
    "advanced-asteroid-processing": ("agricultural-science-pack production-science-pack utility-science-pack", "advanced-metallic-asteroid-crushing advanced-carbonic-asteroid-crushing advanced-oxide-asteroid-crushing advanced-thruster-fuel advanced-thruster-oxidizer", "automation-science-pack logistic-science-pack chemical-science-pack production-science-pack utility-science-pack space-science-pack agricultural-science-pack", ""),
    "advanced-circuit": ("plastics", "advanced-circuit", "automation-science-pack logistic-science-pack", ""),
    "advanced-combinators": ("circuit-network chemical-science-pack", "selector-combinator", "automation-science-pack logistic-science-pack chemical-science-pack", ""),
    "advanced-material-processing": ("steel-processing logistic-science-pack", "steel-furnace", "automation-science-pack logistic-science-pack", ""),
    "advanced-material-processing-2": ("advanced-material-processing chemical-science-pack", "electric-furnace", "automation-science-pack logistic-science-pack chemical-science-pack", ""),
    "advanced-oil-processing": ("chemical-science-pack", "advanced-oil-processing heavy-oil-cracking light-oil-cracking solid-fuel-from-heavy-oil solid-fuel-from-light-oil", "automation-science-pack logistic-science-pack chemical-science-pack", ""),
    "agricultural-science-pack": ("bioflux-processing bacteria-cultivation artificial-soil", "agricultural-science-pack", "", ""),
    "agriculture": ("planet-discovery-gleba", "agricultural-tower nutrients-from-spoilage", "", ""),
    "artificial-soil": ("yumako jellynut", "artificial-yumako-soil artificial-jellynut-soil", "", ""),
    "artillery": ("military-4 metallurgic-science-pack radar", "artillery-wagon artillery-turret artillery-shell", "automation-science-pack logistic-science-pack chemical-science-pack military-science-pack utility-science-pack space-science-pack metallurgic-science-pack", ""),
    "artillery-shell-damage-1": ("artillery", "", "automation-science-pack logistic-science-pack chemical-science-pack military-science-pack utility-science-pack space-science-pack metallurgic-science-pack", ""),
    "artillery-shell-range-1": ("artillery", "", "automation-science-pack logistic-science-pack chemical-science-pack military-science-pack utility-science-pack space-science-pack metallurgic-science-pack", ""),
    "artillery-shell-speed-1": ("artillery", "", "automation-science-pack logistic-science-pack chemical-science-pack military-science-pack utility-science-pack space-science-pack metallurgic-science-pack", ""),
    "asteroid-productivity": ("advanced-asteroid-processing", "", "automation-science-pack logistic-science-pack chemical-science-pack production-science-pack utility-science-pack space-science-pack agricultural-science-pack", ""),
    "asteroid-reprocessing": ("metallurgic-science-pack", "metallic-asteroid-reprocessing oxide-asteroid-reprocessing carbonic-asteroid-reprocessing", "automation-science-pack logistic-science-pack chemical-science-pack space-science-pack metallurgic-science-pack", ""),
    "atomic-bomb": ("military-4 kovarex-enrichment-process rocketry", "atomic-bomb", "automation-science-pack logistic-science-pack chemical-science-pack military-science-pack utility-science-pack space-science-pack", ""),
    "automated-rail-transportation": ("railway", "train-stop rail-signal rail-chain-signal", "automation-science-pack logistic-science-pack", ""),
    "automation": ("automation-science-pack", "assembling-machine-1 long-handed-inserter", "automation-science-pack", ""),
    "automation-2": ("automation steel-processing logistic-science-pack", "assembling-machine-2", "automation-science-pack logistic-science-pack", ""),
    "automation-3": ("speed-module production-science-pack electric-engine", "assembling-machine-3", "automation-science-pack logistic-science-pack chemical-science-pack production-science-pack", ""),
    "automation-science-pack": ("steam-power electronics", "automation-science-pack", "", ""),
    "automobilism": ("logistics-2 engine", "car", "automation-science-pack logistic-science-pack", ""),
    "bacteria-cultivation": ("bioflux", "copper-bacteria-cultivation iron-bacteria-cultivation", "", ""),
    "battery": ("sulfur-processing", "battery", "automation-science-pack logistic-science-pack", ""),
    "battery-equipment": ("battery solar-panel-equipment", "battery-equipment", "automation-science-pack logistic-science-pack", ""),
    "battery-mk2-equipment": ("battery-equipment power-armor utility-science-pack", "battery-mk2-equipment", "automation-science-pack logistic-science-pack chemical-science-pack utility-science-pack", ""),
    "battery-mk3-equipment": ("battery-mk2-equipment electromagnetic-science-pack", "battery-mk3-equipment", "automation-science-pack logistic-science-pack chemical-science-pack utility-science-pack space-science-pack electromagnetic-science-pack", ""),
    "belt-immunity-equipment": ("solar-panel-equipment", "belt-immunity-equipment", "automation-science-pack logistic-science-pack", ""),
    "big-mining-drill": ("foundry electric-mining-drill", "big-mining-drill", "", ""),
    "biochamber": ("yumako jellynut", "biochamber nutrients-from-yumako-mash burnt-spoilage pentapod-egg", "", ""),
    "bioflux": ("biochamber", "bioflux nutrients-from-bioflux", "", ""),
    "bioflux-processing": ("bioflux", "bioplastic rocket-fuel-from-jelly biosulfur biolubricant coal-synthesis", "", ""),
    "biolab": ("biter-egg-handling production-science-pack utility-science-pack uranium-processing", "biolab", "automation-science-pack logistic-science-pack chemical-science-pack military-science-pack production-science-pack utility-science-pack space-science-pack agricultural-science-pack", ""),
    "biter-egg-handling": ("captivity", "biter-egg nutrients-from-biter-egg", "", ""),
    "braking-force-1": ("railway chemical-science-pack", "", "automation-science-pack logistic-science-pack chemical-science-pack", ""),
    "braking-force-2": ("braking-force-1", "", "automation-science-pack logistic-science-pack chemical-science-pack", ""),
    "braking-force-3": ("braking-force-2 production-science-pack", "", "automation-science-pack logistic-science-pack chemical-science-pack production-science-pack", ""),
    "braking-force-4": ("braking-force-3", "", "automation-science-pack logistic-science-pack chemical-science-pack production-science-pack", ""),
    "braking-force-5": ("braking-force-4", "", "automation-science-pack logistic-science-pack chemical-science-pack production-science-pack", ""),
    "braking-force-6": ("braking-force-5 utility-science-pack", "", "automation-science-pack logistic-science-pack chemical-science-pack production-science-pack utility-science-pack", ""),
    "braking-force-7": ("braking-force-6", "", "automation-science-pack logistic-science-pack chemical-science-pack production-science-pack utility-science-pack", ""),
    "bulk-inserter": ("fast-inserter logistics-2 advanced-circuit", "bulk-inserter", "automation-science-pack logistic-science-pack", "bulk=1"),
    "calcite-processing": ("planet-discovery-vulcanus", "acid-neutralisation steam-condensation simple-coal-liquefaction", "", ""),
    "captive-biter-spawner": ("cryogenic-science-pack biter-egg-handling kovarex-enrichment-process", "captive-biter-spawner", "automation-science-pack logistic-science-pack chemical-science-pack military-science-pack production-science-pack utility-science-pack space-science-pack metallurgic-science-pack agricultural-science-pack electromagnetic-science-pack cryogenic-science-pack", ""),
    "captivity": ("agricultural-science-pack military-3 rocketry", "capture-robot-rocket", "automation-science-pack logistic-science-pack chemical-science-pack military-science-pack space-science-pack agricultural-science-pack", ""),
    "carbon-fiber": ("agricultural-science-pack", "carbon-fiber", "automation-science-pack logistic-science-pack chemical-science-pack space-science-pack agricultural-science-pack", ""),
    "chemical-science-pack": ("advanced-circuit sulfur-processing", "chemical-science-pack", "automation-science-pack logistic-science-pack", ""),
    "circuit-network": ("logistic-science-pack", "arithmetic-combinator decider-combinator constant-combinator power-switch programmable-speaker display-panel iron-stick", "automation-science-pack logistic-science-pack", ""),
    "cliff-explosives": ("explosives military-science-pack metallurgic-science-pack", "cliff-explosives", "automation-science-pack logistic-science-pack chemical-science-pack space-science-pack metallurgic-science-pack", ""),
    "coal-liquefaction": ("metallurgic-science-pack", "coal-liquefaction", "automation-science-pack logistic-science-pack chemical-science-pack space-science-pack metallurgic-science-pack", ""),
    "concrete": ("advanced-material-processing automation-2", "concrete hazard-concrete refined-concrete refined-hazard-concrete iron-stick", "automation-science-pack logistic-science-pack", ""),
    "construction-robotics": ("robotics", "roboport passive-provider-chest storage-chest construction-robot", "automation-science-pack logistic-science-pack chemical-science-pack", ""),
    "cryogenic-plant": ("lithium-processing", "cryogenic-plant fluoroketone fluoroketone-cooling", "", ""),
    "cryogenic-science-pack": ("cryogenic-plant", "cryogenic-science-pack", "", ""),
    "defender": ("military-science-pack", "defender-capsule", "automation-science-pack logistic-science-pack military-science-pack", ""),
    "destroyer": ("military-4 distractor speed-module", "destroyer-capsule", "automation-science-pack logistic-science-pack chemical-science-pack military-science-pack utility-science-pack", ""),
    "discharge-defense-equipment": ("laser-turret military-3 power-armor solar-panel-equipment", "discharge-defense-equipment", "automation-science-pack logistic-science-pack chemical-science-pack military-science-pack", ""),
    "distractor": ("defender military-3 laser", "distractor-capsule", "automation-science-pack logistic-science-pack chemical-science-pack military-science-pack", ""),
    "effect-transmission": ("processing-unit production-science-pack", "beacon", "automation-science-pack logistic-science-pack chemical-science-pack production-science-pack", ""),
    "efficiency-module": ("modules", "efficiency-module", "automation-science-pack logistic-science-pack", ""),
    "efficiency-module-2": ("efficiency-module space-science-pack", "efficiency-module-2", "automation-science-pack logistic-science-pack chemical-science-pack space-science-pack", ""),
    "efficiency-module-3": ("efficiency-module-2 agricultural-science-pack", "efficiency-module-3", "automation-science-pack logistic-science-pack chemical-science-pack space-science-pack agricultural-science-pack", ""),
    "electric-energy-accumulators": ("electric-energy-distribution-1 battery", "accumulator", "automation-science-pack logistic-science-pack", ""),
    "electric-energy-distribution-1": ("steel-processing logistic-science-pack", "medium-electric-pole big-electric-pole iron-stick", "automation-science-pack logistic-science-pack", ""),
    "electric-energy-distribution-2": ("electric-energy-distribution-1 chemical-science-pack", "substation", "automation-science-pack logistic-science-pack chemical-science-pack", ""),
    "electric-engine": ("lubricant", "electric-engine-unit", "automation-science-pack logistic-science-pack chemical-science-pack", ""),
    "electric-mining-drill": ("automation-science-pack", "electric-mining-drill", "automation-science-pack", ""),
    "electric-weapons-damage-1": ("destroyer", "", "automation-science-pack logistic-science-pack military-science-pack chemical-science-pack utility-science-pack", ""),
    "electric-weapons-damage-2": ("electric-weapons-damage-1 space-science-pack", "", "automation-science-pack logistic-science-pack chemical-science-pack military-science-pack utility-science-pack space-science-pack", ""),
    "electric-weapons-damage-3": ("electric-weapons-damage-2 tesla-weapons", "", "automation-science-pack logistic-science-pack chemical-science-pack military-science-pack utility-science-pack space-science-pack electromagnetic-science-pack", ""),
    "electric-weapons-damage-4": ("electric-weapons-damage-3", "", "automation-science-pack logistic-science-pack chemical-science-pack military-science-pack utility-science-pack space-science-pack electromagnetic-science-pack", ""),
    "electromagnetic-plant": ("holmium-processing", "electromagnetic-plant superconductor supercapacitor electrolyte", "", ""),
    "electromagnetic-science-pack": ("electromagnetic-plant", "electromagnetic-science-pack", "", ""),
    "electronics": ("", "copper-cable electronic-circuit lab inserter small-electric-pole", "", ""),
    "elevated-rail": ("concrete production-science-pack", "rail-support rail-ramp", "automation-science-pack logistic-science-pack chemical-science-pack production-science-pack", ""),
    "energy-shield-equipment": ("solar-panel-equipment military-science-pack", "energy-shield-equipment", "automation-science-pack logistic-science-pack military-science-pack", ""),
    "energy-shield-mk2-equipment": ("energy-shield-equipment military-4 electromagnetic-science-pack power-armor", "energy-shield-mk2-equipment", "automation-science-pack logistic-science-pack chemical-science-pack military-science-pack space-science-pack utility-science-pack electromagnetic-science-pack", ""),
    "engine": ("steel-processing logistic-science-pack", "engine-unit", "automation-science-pack logistic-science-pack", ""),
    "epic-quality": ("agricultural-science-pack utility-science-pack quality-module", "", "automation-science-pack logistic-science-pack chemical-science-pack utility-science-pack space-science-pack agricultural-science-pack", ""),
    "exoskeleton-equipment": ("processing-unit electric-engine solar-panel-equipment", "exoskeleton-equipment", "automation-science-pack logistic-science-pack chemical-science-pack", ""),
    "explosive-rocketry": ("rocketry military-3", "explosive-rocket", "automation-science-pack logistic-science-pack chemical-science-pack military-science-pack", ""),
    "explosives": ("sulfur-processing", "explosives", "automation-science-pack logistic-science-pack", ""),
    "fast-inserter": ("automation-science-pack", "fast-inserter", "automation-science-pack", ""),
    "fish-breeding": ("tree-seeding", "fish-breeding nutrients-from-fish", "automation-science-pack logistic-science-pack chemical-science-pack space-science-pack agricultural-science-pack", ""),
    "fission-reactor-equipment": ("utility-science-pack power-armor military-science-pack nuclear-power", "fission-reactor-equipment", "automation-science-pack logistic-science-pack chemical-science-pack military-science-pack utility-science-pack", ""),
    "flamethrower": ("flammables military-science-pack", "flamethrower flamethrower-ammo flamethrower-turret", "automation-science-pack logistic-science-pack military-science-pack", ""),
    "flammables": ("oil-processing", "", "automation-science-pack logistic-science-pack", ""),
    "fluid-handling": ("automation-2 engine", "storage-tank pump barrel", "automation-science-pack logistic-science-pack", ""),
    "fluid-wagon": ("railway fluid-handling", "fluid-wagon", "automation-science-pack logistic-science-pack", ""),
    "follower-robot-count-1": ("defender", "", "automation-science-pack logistic-science-pack military-science-pack", ""),
    "follower-robot-count-2": ("follower-robot-count-1", "", "automation-science-pack logistic-science-pack military-science-pack", ""),
    "follower-robot-count-3": ("follower-robot-count-2 chemical-science-pack", "", "automation-science-pack logistic-science-pack chemical-science-pack military-science-pack", ""),
    "follower-robot-count-4": ("follower-robot-count-3 destroyer", "", "automation-science-pack logistic-science-pack chemical-science-pack military-science-pack utility-science-pack", ""),
    "follower-robot-count-5": ("follower-robot-count-4 space-science-pack production-science-pack", "", "automation-science-pack logistic-science-pack chemical-science-pack military-science-pack production-science-pack utility-science-pack space-science-pack", ""),
    "foundation": ("cryogenic-science-pack", "foundation", "automation-science-pack logistic-science-pack chemical-science-pack production-science-pack utility-science-pack space-science-pack metallurgic-science-pack agricultural-science-pack electromagnetic-science-pack cryogenic-science-pack", ""),
    "foundry": ("calcite-processing tungsten-carbide", "foundry molten-iron-from-lava molten-copper-from-lava concrete-from-molten-iron casting-low-density-structure iron-ore-melting copper-ore-melting casting-iron casting-steel casting-copper casting-iron-gear-wheel casting-iron-stick casting-pipe casting-pipe-to-ground casting-copper-cable", "", ""),
    "fusion-reactor": ("quantum-processor", "fusion-reactor fusion-generator fusion-power-cell", "automation-science-pack logistic-science-pack chemical-science-pack production-science-pack utility-science-pack space-science-pack metallurgic-science-pack agricultural-science-pack electromagnetic-science-pack cryogenic-science-pack", ""),
    "fusion-reactor-equipment": ("fusion-reactor fission-reactor-equipment", "fusion-reactor-equipment", "automation-science-pack logistic-science-pack chemical-science-pack production-science-pack utility-science-pack space-science-pack metallurgic-science-pack agricultural-science-pack electromagnetic-science-pack cryogenic-science-pack", ""),
    "gate": ("stone-wall military-2", "gate", "automation-science-pack logistic-science-pack", ""),
    "gun-turret": ("automation-science-pack", "gun-turret", "automation-science-pack", ""),
    "health": ("agricultural-science-pack utility-science-pack", "", "automation-science-pack logistic-science-pack chemical-science-pack utility-science-pack space-science-pack agricultural-science-pack", ""),
    "heating-tower": ("planet-discovery-gleba", "heating-tower heat-pipe heat-exchanger steam-turbine", "", ""),
    "heavy-armor": ("military steel-processing", "heavy-armor", "automation-science-pack", ""),
    "holmium-processing": ("recycling", "holmium-solution holmium-plate", "", ""),
    "inserter-capacity-bonus-1": ("bulk-inserter", "", "automation-science-pack logistic-science-pack", "bulk=1"),
    "inserter-capacity-bonus-2": ("inserter-capacity-bonus-1", "", "automation-science-pack logistic-science-pack", "hand=1 bulk=1"),
    "inserter-capacity-bonus-3": ("inserter-capacity-bonus-2 chemical-science-pack", "", "automation-science-pack logistic-science-pack chemical-science-pack", "bulk=1"),
    "inserter-capacity-bonus-4": ("inserter-capacity-bonus-3 production-science-pack", "", "automation-science-pack logistic-science-pack chemical-science-pack production-science-pack", "bulk=1"),
    "inserter-capacity-bonus-5": ("inserter-capacity-bonus-4", "", "automation-science-pack logistic-science-pack chemical-science-pack production-science-pack", "bulk=2"),
    "inserter-capacity-bonus-6": ("inserter-capacity-bonus-5", "", "automation-science-pack logistic-science-pack chemical-science-pack production-science-pack", "bulk=2"),
    "inserter-capacity-bonus-7": ("inserter-capacity-bonus-6 utility-science-pack", "", "automation-science-pack logistic-science-pack chemical-science-pack production-science-pack utility-science-pack", "hand=1 bulk=2"),
    "jellynut": ("agriculture", "jellynut-processing iron-bacteria", "", ""),
    "kovarex-enrichment-process": ("uranium-processing space-science-pack", "kovarex-enrichment-process nuclear-fuel", "automation-science-pack logistic-science-pack chemical-science-pack space-science-pack", ""),
    "lamp": ("automation-science-pack", "small-lamp", "automation-science-pack", ""),
    "land-mine": ("explosives military-science-pack", "land-mine", "automation-science-pack logistic-science-pack military-science-pack", ""),
    "landfill": ("logistic-science-pack", "landfill", "automation-science-pack logistic-science-pack", ""),
    "landing-pad-unloading-bay": ("space-science-pack", "landing-pad-unloading-bay", "automation-science-pack logistic-science-pack chemical-science-pack space-science-pack", ""),
    "laser": ("battery chemical-science-pack", "", "automation-science-pack logistic-science-pack chemical-science-pack", ""),
    "laser-shooting-speed-1": ("laser military-science-pack", "", "automation-science-pack logistic-science-pack military-science-pack chemical-science-pack", ""),
    "laser-shooting-speed-2": ("laser-shooting-speed-1", "", "automation-science-pack logistic-science-pack military-science-pack chemical-science-pack", ""),
    "laser-shooting-speed-3": ("laser-shooting-speed-2", "", "automation-science-pack logistic-science-pack chemical-science-pack military-science-pack", ""),
    "laser-shooting-speed-4": ("laser-shooting-speed-3", "", "automation-science-pack logistic-science-pack chemical-science-pack military-science-pack", ""),
    "laser-shooting-speed-5": ("laser-shooting-speed-4 utility-science-pack", "", "automation-science-pack logistic-science-pack chemical-science-pack military-science-pack utility-science-pack", ""),
    "laser-shooting-speed-6": ("laser-shooting-speed-5", "", "automation-science-pack logistic-science-pack chemical-science-pack military-science-pack utility-science-pack", ""),
    "laser-shooting-speed-7": ("laser-shooting-speed-6", "", "automation-science-pack logistic-science-pack chemical-science-pack military-science-pack utility-science-pack", ""),
    "laser-turret": ("laser military-science-pack", "laser-turret", "automation-science-pack logistic-science-pack military-science-pack chemical-science-pack", ""),
    "laser-weapons-damage-1": ("laser military-science-pack", "", "automation-science-pack logistic-science-pack military-science-pack chemical-science-pack", ""),
    "laser-weapons-damage-2": ("laser-weapons-damage-1", "", "automation-science-pack logistic-science-pack military-science-pack chemical-science-pack", ""),
    "laser-weapons-damage-3": ("laser-weapons-damage-2", "", "automation-science-pack logistic-science-pack military-science-pack chemical-science-pack", ""),
    "laser-weapons-damage-4": ("laser-weapons-damage-3", "", "automation-science-pack logistic-science-pack military-science-pack chemical-science-pack", ""),
    "laser-weapons-damage-5": ("laser-weapons-damage-4 utility-science-pack", "", "automation-science-pack logistic-science-pack chemical-science-pack military-science-pack utility-science-pack", ""),
    "laser-weapons-damage-6": ("laser-weapons-damage-5", "", "automation-science-pack logistic-science-pack chemical-science-pack military-science-pack utility-science-pack", ""),
    "laser-weapons-damage-7": ("laser-weapons-damage-6 space-science-pack", "", "automation-science-pack logistic-science-pack chemical-science-pack military-science-pack utility-science-pack space-science-pack", ""),
    "legendary-quality": ("cryogenic-science-pack epic-quality", "", "automation-science-pack logistic-science-pack chemical-science-pack production-science-pack utility-science-pack space-science-pack metallurgic-science-pack agricultural-science-pack electromagnetic-science-pack cryogenic-science-pack", ""),
    "lightning-collector": ("electromagnetic-science-pack", "lightning-collector", "automation-science-pack logistic-science-pack chemical-science-pack space-science-pack electromagnetic-science-pack", ""),
    "lithium-processing": ("planet-discovery-aquilo", "lithium lithium-plate", "", ""),
    "logistic-robotics": ("robotics", "roboport passive-provider-chest storage-chest logistic-robot", "automation-science-pack logistic-science-pack chemical-science-pack", ""),
    "logistic-science-pack": ("automation-science-pack", "logistic-science-pack", "automation-science-pack", ""),
    "logistic-system": ("space-science-pack", "active-provider-chest requester-chest buffer-chest", "automation-science-pack logistic-science-pack chemical-science-pack space-science-pack", ""),
    "logistics": ("automation-science-pack", "underground-belt splitter", "automation-science-pack", ""),
    "logistics-2": ("logistics logistic-science-pack", "fast-transport-belt fast-underground-belt fast-splitter", "automation-science-pack logistic-science-pack", ""),
    "logistics-3": ("production-science-pack lubricant", "express-transport-belt express-underground-belt express-splitter", "automation-science-pack logistic-science-pack chemical-science-pack production-science-pack", ""),
    "low-density-structure": ("advanced-material-processing chemical-science-pack", "low-density-structure", "automation-science-pack logistic-science-pack chemical-science-pack", ""),
    "low-density-structure-productivity": ("production-science-pack metallurgic-science-pack", "", "automation-science-pack logistic-science-pack chemical-science-pack production-science-pack metallurgic-science-pack", ""),
    "lubricant": ("advanced-oil-processing", "lubricant", "automation-science-pack logistic-science-pack chemical-science-pack", ""),
    "mech-armor": ("electromagnetic-science-pack power-armor-mk2", "mech-armor", "automation-science-pack logistic-science-pack chemical-science-pack military-science-pack utility-science-pack space-science-pack electromagnetic-science-pack", ""),
    "metallurgic-science-pack": ("tungsten-steel", "metallurgic-science-pack", "", ""),
    "military": ("automation-science-pack", "submachine-gun shotgun shotgun-shell", "automation-science-pack", ""),
    "military-2": ("military steel-processing logistic-science-pack", "piercing-rounds-magazine grenade", "automation-science-pack logistic-science-pack", ""),
    "military-3": ("chemical-science-pack military-science-pack", "poison-capsule slowdown-capsule piercing-shotgun-shell", "automation-science-pack logistic-science-pack chemical-science-pack military-science-pack", ""),
    "military-4": ("military-3 utility-science-pack explosives", "cluster-grenade combat-shotgun", "automation-science-pack logistic-science-pack chemical-science-pack military-science-pack utility-science-pack", ""),
    "military-science-pack": ("military-2 stone-wall", "military-science-pack", "automation-science-pack logistic-science-pack", ""),
    "mining-productivity-1": ("advanced-circuit", "", "automation-science-pack logistic-science-pack", ""),
    "mining-productivity-2": ("mining-productivity-1 chemical-science-pack", "", "automation-science-pack logistic-science-pack chemical-science-pack", ""),
    "mining-productivity-3": ("mining-productivity-2 production-science-pack", "", "automation-science-pack logistic-science-pack chemical-science-pack production-science-pack", ""),
    "modular-armor": ("heavy-armor advanced-circuit", "modular-armor", "automation-science-pack logistic-science-pack", ""),
    "modules": ("advanced-circuit", "", "automation-science-pack logistic-science-pack", ""),
    "night-vision-equipment": ("solar-panel-equipment", "night-vision-equipment", "automation-science-pack logistic-science-pack", ""),
    "nuclear-fuel-reprocessing": ("nuclear-power production-science-pack", "nuclear-fuel-reprocessing", "automation-science-pack logistic-science-pack chemical-science-pack production-science-pack", ""),
    "nuclear-power": ("uranium-processing", "nuclear-reactor heat-exchanger heat-pipe steam-turbine uranium-fuel-cell", "automation-science-pack logistic-science-pack chemical-science-pack", ""),
    "oil-gathering": ("fluid-handling", "pumpjack", "automation-science-pack logistic-science-pack", ""),
    "oil-processing": ("oil-gathering", "oil-refinery chemical-plant basic-oil-processing solid-fuel-from-petroleum-gas", "", ""),
    "overgrowth-soil": ("biter-egg-handling production-science-pack utility-science-pack", "overgrowth-yumako-soil overgrowth-jellynut-soil", "automation-science-pack logistic-science-pack chemical-science-pack production-science-pack utility-science-pack space-science-pack agricultural-science-pack", ""),
    "personal-laser-defense-equipment": ("laser-turret military-3 low-density-structure power-armor solar-panel-equipment", "personal-laser-defense-equipment", "automation-science-pack logistic-science-pack chemical-science-pack military-science-pack", ""),
    "personal-roboport-equipment": ("construction-robotics solar-panel-equipment", "personal-roboport-equipment", "automation-science-pack logistic-science-pack chemical-science-pack", ""),
    "personal-roboport-mk2-equipment": ("personal-roboport-equipment electromagnetic-science-pack utility-science-pack", "personal-roboport-mk2-equipment", "automation-science-pack logistic-science-pack chemical-science-pack utility-science-pack space-science-pack electromagnetic-science-pack", ""),
    "physical-projectile-damage-1": ("military", "", "automation-science-pack", ""),
    "physical-projectile-damage-2": ("physical-projectile-damage-1 logistic-science-pack", "", "automation-science-pack logistic-science-pack", ""),
    "physical-projectile-damage-3": ("physical-projectile-damage-2 military-science-pack", "", "automation-science-pack logistic-science-pack military-science-pack", ""),
    "physical-projectile-damage-4": ("physical-projectile-damage-3", "", "automation-science-pack logistic-science-pack military-science-pack", ""),
    "physical-projectile-damage-5": ("physical-projectile-damage-4 chemical-science-pack", "", "automation-science-pack logistic-science-pack chemical-science-pack military-science-pack", ""),
    "physical-projectile-damage-6": ("physical-projectile-damage-5 utility-science-pack", "", "automation-science-pack logistic-science-pack chemical-science-pack military-science-pack utility-science-pack", ""),
    "physical-projectile-damage-7": ("physical-projectile-damage-6 space-science-pack", "", "automation-science-pack logistic-science-pack chemical-science-pack military-science-pack utility-science-pack space-science-pack", ""),
    "planet-discovery-aquilo": ("rocket-turret advanced-asteroid-processing heating-tower asteroid-reprocessing electromagnetic-science-pack", "ammoniacal-solution-separation solid-fuel-from-ammonia ammonia-rocket-fuel ice-platform", "automation-science-pack logistic-science-pack chemical-science-pack production-science-pack utility-science-pack space-science-pack metallurgic-science-pack agricultural-science-pack electromagnetic-science-pack", ""),
    "planet-discovery-fulgora": ("space-platform-thruster electric-energy-accumulators", "lightning-rod", "automation-science-pack logistic-science-pack chemical-science-pack space-science-pack", ""),
    "planet-discovery-gleba": ("space-platform-thruster landfill", "", "automation-science-pack logistic-science-pack chemical-science-pack space-science-pack", ""),
    "planet-discovery-vulcanus": ("space-platform-thruster", "", "automation-science-pack logistic-science-pack chemical-science-pack space-science-pack", ""),
    "plastic-bar-productivity": ("agricultural-science-pack production-science-pack", "", "automation-science-pack logistic-science-pack chemical-science-pack production-science-pack agricultural-science-pack", ""),
    "plastics": ("oil-processing", "plastic-bar", "automation-science-pack logistic-science-pack", ""),
    "power-armor": ("modular-armor electric-engine processing-unit", "power-armor", "automation-science-pack logistic-science-pack chemical-science-pack", ""),
    "power-armor-mk2": ("power-armor military-4 speed-module efficiency-module", "power-armor-mk2", "automation-science-pack logistic-science-pack chemical-science-pack military-science-pack utility-science-pack", ""),
    "processing-unit": ("chemical-science-pack", "processing-unit", "automation-science-pack logistic-science-pack chemical-science-pack", ""),
    "processing-unit-productivity": ("electromagnetic-science-pack production-science-pack", "", "automation-science-pack logistic-science-pack chemical-science-pack production-science-pack electromagnetic-science-pack", ""),
    "production-science-pack": ("productivity-module advanced-material-processing-2 railway", "production-science-pack", "automation-science-pack logistic-science-pack chemical-science-pack", ""),
    "productivity-module": ("modules", "productivity-module", "automation-science-pack logistic-science-pack", ""),
    "productivity-module-2": ("productivity-module space-science-pack", "productivity-module-2", "automation-science-pack logistic-science-pack chemical-science-pack space-science-pack", ""),
    "productivity-module-3": ("productivity-module-2 biter-egg-handling", "productivity-module-3", "automation-science-pack logistic-science-pack chemical-science-pack space-science-pack agricultural-science-pack", ""),
    "promethium-science-pack": ("biter-egg-handling stellar-discovery-solar-system-edge", "promethium-science-pack", "automation-science-pack logistic-science-pack chemical-science-pack production-science-pack utility-science-pack space-science-pack metallurgic-science-pack agricultural-science-pack electromagnetic-science-pack cryogenic-science-pack", ""),
    "quality-module": ("modules", "quality-module", "automation-science-pack logistic-science-pack", ""),
    "quality-module-2": ("quality-module space-science-pack", "quality-module-2", "automation-science-pack logistic-science-pack chemical-science-pack space-science-pack", ""),
    "quality-module-3": ("quality-module-2 electromagnetic-science-pack", "quality-module-3", "automation-science-pack logistic-science-pack chemical-science-pack space-science-pack electromagnetic-science-pack", ""),
    "quantum-processor": ("cryogenic-science-pack", "quantum-processor", "automation-science-pack logistic-science-pack chemical-science-pack production-science-pack utility-science-pack space-science-pack metallurgic-science-pack agricultural-science-pack electromagnetic-science-pack cryogenic-science-pack", ""),
    "radar": ("automation-science-pack", "radar", "automation-science-pack", ""),
    "rail-support-foundations": ("electromagnetic-science-pack utility-science-pack metallurgic-science-pack elevated-rail", "", "automation-science-pack logistic-science-pack chemical-science-pack production-science-pack utility-science-pack space-science-pack metallurgic-science-pack electromagnetic-science-pack", ""),
    "railgun": ("quantum-processor", "railgun railgun-turret railgun-ammo", "automation-science-pack logistic-science-pack chemical-science-pack military-science-pack utility-science-pack space-science-pack metallurgic-science-pack electromagnetic-science-pack agricultural-science-pack cryogenic-science-pack", ""),
    "railgun-damage-1": ("railgun", "", "automation-science-pack logistic-science-pack chemical-science-pack military-science-pack utility-science-pack space-science-pack metallurgic-science-pack agricultural-science-pack", ""),
    "railgun-shooting-speed-1": ("railgun", "", "automation-science-pack logistic-science-pack chemical-science-pack military-science-pack utility-science-pack space-science-pack electromagnetic-science-pack cryogenic-science-pack", ""),
    "railway": ("logistics-2 engine", "rail locomotive cargo-wagon iron-stick", "automation-science-pack logistic-science-pack", ""),
    "recycling": ("planet-discovery-fulgora", "recycler", "", ""),
    "refined-flammables-1": ("flamethrower", "", "automation-science-pack logistic-science-pack military-science-pack", ""),
    "refined-flammables-2": ("refined-flammables-1", "", "automation-science-pack logistic-science-pack military-science-pack", ""),
    "refined-flammables-3": ("refined-flammables-2 chemical-science-pack", "", "automation-science-pack logistic-science-pack military-science-pack chemical-science-pack", ""),
    "refined-flammables-4": ("refined-flammables-3 utility-science-pack", "", "automation-science-pack logistic-science-pack military-science-pack chemical-science-pack utility-science-pack", ""),
    "refined-flammables-5": ("refined-flammables-4", "", "automation-science-pack logistic-science-pack military-science-pack chemical-science-pack utility-science-pack", ""),
    "refined-flammables-6": ("refined-flammables-5 space-science-pack", "", "automation-science-pack logistic-science-pack chemical-science-pack military-science-pack utility-science-pack space-science-pack", ""),
    "refined-flammables-7": ("refined-flammables-6 agricultural-science-pack", "", "automation-science-pack logistic-science-pack chemical-science-pack military-science-pack utility-science-pack space-science-pack agricultural-science-pack", ""),
    "repair-pack": ("automation-science-pack", "repair-pack", "automation-science-pack", ""),
    "research-productivity": ("promethium-science-pack", "", "automation-science-pack logistic-science-pack military-science-pack chemical-science-pack production-science-pack utility-science-pack space-science-pack metallurgic-science-pack electromagnetic-science-pack agricultural-science-pack cryogenic-science-pack promethium-science-pack", ""),
    "research-speed-1": ("automation-2", "", "automation-science-pack logistic-science-pack", ""),
    "research-speed-2": ("research-speed-1", "", "automation-science-pack logistic-science-pack", ""),
    "research-speed-3": ("research-speed-2 chemical-science-pack", "", "automation-science-pack logistic-science-pack chemical-science-pack", ""),
    "research-speed-4": ("research-speed-3", "", "automation-science-pack logistic-science-pack chemical-science-pack", ""),
    "research-speed-5": ("research-speed-4 production-science-pack", "", "automation-science-pack logistic-science-pack chemical-science-pack production-science-pack", ""),
    "research-speed-6": ("research-speed-5 utility-science-pack", "", "automation-science-pack logistic-science-pack chemical-science-pack production-science-pack utility-science-pack", ""),
    "robotics": ("electric-engine battery", "flying-robot-frame", "automation-science-pack logistic-science-pack chemical-science-pack", ""),
    "rocket-fuel": ("flammables advanced-oil-processing", "rocket-fuel", "automation-science-pack logistic-science-pack chemical-science-pack", ""),
    "rocket-fuel-productivity": ("agricultural-science-pack production-science-pack", "", "automation-science-pack logistic-science-pack chemical-science-pack production-science-pack agricultural-science-pack", ""),
    "rocket-part-productivity": ("cryogenic-science-pack", "", "automation-science-pack logistic-science-pack chemical-science-pack production-science-pack cryogenic-science-pack", ""),
    "rocket-silo": ("concrete rocket-fuel processing-unit logistic-robotics low-density-structure advanced-material-processing-2", "rocket-silo rocket-part cargo-landing-pad space-platform-starter-pack space-platform-foundation", "automation-science-pack logistic-science-pack chemical-science-pack", ""),
    "rocket-turret": ("rocketry carbon-fiber stronger-explosives-2", "rocket-turret", "automation-science-pack logistic-science-pack military-science-pack chemical-science-pack space-science-pack agricultural-science-pack", ""),
    "rocketry": ("explosives flammables military-science-pack", "rocket-launcher rocket", "automation-science-pack logistic-science-pack military-science-pack", ""),
    "scrap-recycling-productivity": ("electromagnetic-science-pack production-science-pack", "", "automation-science-pack logistic-science-pack chemical-science-pack production-science-pack electromagnetic-science-pack", ""),
    "solar-energy": ("steel-processing logistic-science-pack", "solar-panel", "automation-science-pack logistic-science-pack", ""),
    "solar-panel-equipment": ("modular-armor solar-energy", "solar-panel-equipment", "automation-science-pack logistic-science-pack", ""),
    "space-platform": ("rocket-silo", "asteroid-collector crusher metallic-asteroid-crushing carbonic-asteroid-crushing oxide-asteroid-crushing cargo-bay", "", ""),
    "space-platform-thruster": ("space-science-pack", "thruster ice-melting thruster-fuel thruster-oxidizer", "automation-science-pack logistic-science-pack chemical-science-pack space-science-pack", ""),
    "space-science-pack": ("space-platform", "space-science-pack", "", ""),
    "speed-module": ("modules", "speed-module", "automation-science-pack logistic-science-pack", ""),
    "speed-module-2": ("speed-module space-science-pack", "speed-module-2", "automation-science-pack logistic-science-pack chemical-science-pack space-science-pack", ""),
    "speed-module-3": ("speed-module-2 metallurgic-science-pack", "speed-module-3", "automation-science-pack logistic-science-pack chemical-science-pack space-science-pack metallurgic-science-pack", ""),
    "spidertron": ("rocket-turret exoskeleton-equipment fission-reactor-equipment military-4 production-science-pack radar", "spidertron", "automation-science-pack logistic-science-pack military-science-pack chemical-science-pack production-science-pack utility-science-pack space-science-pack agricultural-science-pack", ""),
    "stack-inserter": ("carbon-fiber production-science-pack utility-science-pack bulk-inserter", "stack-inserter", "automation-science-pack logistic-science-pack chemical-science-pack production-science-pack utility-science-pack space-science-pack agricultural-science-pack", "belt=1"),
    "steam-power": ("", "pipe pipe-to-ground offshore-pump boiler steam-engine", "", ""),
    "steel-axe": ("steel-processing", "", "", ""),
    "steel-plate-productivity": ("production-science-pack", "", "automation-science-pack logistic-science-pack chemical-science-pack production-science-pack", ""),
    "steel-processing": ("automation-science-pack", "steel-plate steel-chest", "automation-science-pack", ""),
    "stellar-discovery-solar-system-edge": ("fusion-reactor railgun", "", "automation-science-pack logistic-science-pack chemical-science-pack production-science-pack utility-science-pack space-science-pack metallurgic-science-pack agricultural-science-pack electromagnetic-science-pack cryogenic-science-pack", ""),
    "stone-wall": ("automation-science-pack", "stone-wall", "automation-science-pack", ""),
    "stronger-explosives-1": ("military-2", "", "automation-science-pack logistic-science-pack", ""),
    "stronger-explosives-2": ("stronger-explosives-1 military-science-pack", "", "automation-science-pack logistic-science-pack military-science-pack", ""),
    "stronger-explosives-3": ("stronger-explosives-2 chemical-science-pack", "", "automation-science-pack logistic-science-pack military-science-pack chemical-science-pack", ""),
    "stronger-explosives-4": ("stronger-explosives-3 utility-science-pack", "", "automation-science-pack logistic-science-pack military-science-pack chemical-science-pack utility-science-pack", ""),
    "stronger-explosives-5": ("stronger-explosives-4 space-science-pack", "", "automation-science-pack logistic-science-pack military-science-pack chemical-science-pack utility-science-pack space-science-pack", ""),
    "stronger-explosives-6": ("stronger-explosives-5", "", "automation-science-pack logistic-science-pack chemical-science-pack military-science-pack utility-science-pack space-science-pack", ""),
    "stronger-explosives-7": ("stronger-explosives-6 agricultural-science-pack", "", "automation-science-pack logistic-science-pack chemical-science-pack military-science-pack utility-science-pack space-science-pack agricultural-science-pack", ""),
    "sulfur-processing": ("oil-processing", "sulfuric-acid sulfur", "automation-science-pack logistic-science-pack", ""),
    "tank": ("automobilism military-3 explosives", "tank cannon-shell explosive-cannon-shell", "automation-science-pack logistic-science-pack chemical-science-pack military-science-pack", ""),
    "tesla-weapons": ("electromagnetic-science-pack military-4", "teslagun tesla-turret tesla-ammo", "automation-science-pack logistic-science-pack chemical-science-pack military-science-pack utility-science-pack space-science-pack electromagnetic-science-pack", ""),
    "toolbelt": ("logistic-science-pack", "", "automation-science-pack logistic-science-pack", ""),
    "toolbelt-equipment": ("power-armor toolbelt carbon-fiber", "toolbelt-equipment", "automation-science-pack logistic-science-pack chemical-science-pack space-science-pack agricultural-science-pack", ""),
    "transport-belt-capacity-1": ("stack-inserter", "", "automation-science-pack logistic-science-pack chemical-science-pack production-science-pack utility-science-pack space-science-pack agricultural-science-pack", "belt=1"),
    "transport-belt-capacity-2": ("transport-belt-capacity-1 inserter-capacity-bonus-7", "", "automation-science-pack logistic-science-pack chemical-science-pack production-science-pack utility-science-pack space-science-pack agricultural-science-pack", "belt=1 hand=1"),
    "tree-seeding": ("agricultural-science-pack", "tree-seed", "automation-science-pack logistic-science-pack chemical-science-pack space-science-pack agricultural-science-pack", ""),
    "tungsten-carbide": ("planet-discovery-vulcanus", "carbon tungsten-carbide", "", ""),
    "tungsten-steel": ("big-mining-drill", "tungsten-plate", "", ""),
    "turbo-transport-belt": ("metallurgic-science-pack logistics-3", "turbo-transport-belt turbo-underground-belt turbo-splitter", "automation-science-pack logistic-science-pack chemical-science-pack production-science-pack space-science-pack metallurgic-science-pack", ""),
    "uranium-ammo": ("uranium-processing military-4 tank", "uranium-rounds-magazine uranium-cannon-shell explosive-uranium-cannon-shell", "automation-science-pack logistic-science-pack chemical-science-pack military-science-pack utility-science-pack", ""),
    "uranium-mining": ("chemical-science-pack concrete", "", "automation-science-pack logistic-science-pack chemical-science-pack", ""),
    "uranium-processing": ("uranium-mining", "centrifuge uranium-processing", "", ""),
    "utility-science-pack": ("robotics processing-unit low-density-structure", "utility-science-pack", "automation-science-pack logistic-science-pack chemical-science-pack", ""),
    "weapon-shooting-speed-1": ("military", "", "automation-science-pack", ""),
    "weapon-shooting-speed-2": ("weapon-shooting-speed-1 logistic-science-pack", "", "automation-science-pack logistic-science-pack", ""),
    "weapon-shooting-speed-3": ("weapon-shooting-speed-2 military-science-pack", "", "automation-science-pack logistic-science-pack military-science-pack", ""),
    "weapon-shooting-speed-4": ("weapon-shooting-speed-3", "", "automation-science-pack logistic-science-pack military-science-pack", ""),
    "weapon-shooting-speed-5": ("weapon-shooting-speed-4 chemical-science-pack", "", "automation-science-pack logistic-science-pack chemical-science-pack military-science-pack", ""),
    "weapon-shooting-speed-6": ("weapon-shooting-speed-5 utility-science-pack", "", "automation-science-pack logistic-science-pack chemical-science-pack military-science-pack utility-science-pack", ""),
    "worker-robots-speed-1": ("robotics", "", "automation-science-pack logistic-science-pack chemical-science-pack", ""),
    "worker-robots-speed-2": ("worker-robots-speed-1", "", "automation-science-pack logistic-science-pack chemical-science-pack", ""),
    "worker-robots-speed-3": ("worker-robots-speed-2 utility-science-pack", "", "automation-science-pack logistic-science-pack chemical-science-pack utility-science-pack", ""),
    "worker-robots-speed-4": ("worker-robots-speed-3", "", "automation-science-pack logistic-science-pack chemical-science-pack utility-science-pack", ""),
    "worker-robots-speed-5": ("worker-robots-speed-4 production-science-pack", "", "automation-science-pack logistic-science-pack chemical-science-pack production-science-pack utility-science-pack", ""),
    "worker-robots-speed-6": ("worker-robots-speed-5 space-science-pack", "", "automation-science-pack logistic-science-pack chemical-science-pack production-science-pack utility-science-pack space-science-pack", ""),
    "worker-robots-speed-7": ("worker-robots-speed-6 electromagnetic-science-pack", "", "automation-science-pack logistic-science-pack chemical-science-pack production-science-pack utility-science-pack space-science-pack electromagnetic-science-pack", ""),
    "worker-robots-storage-1": ("robotics", "", "automation-science-pack logistic-science-pack chemical-science-pack", ""),
    "worker-robots-storage-2": ("worker-robots-storage-1 production-science-pack", "", "automation-science-pack logistic-science-pack chemical-science-pack production-science-pack", ""),
    "worker-robots-storage-3": ("worker-robots-storage-2 utility-science-pack", "", "automation-science-pack logistic-science-pack chemical-science-pack production-science-pack utility-science-pack", ""),
    "yumako": ("agriculture", "yumako-processing copper-bacteria", "", ""),
}
START_RECIPES = frozenset("burner-inserter burner-mining-drill copper-plate firearm-magazine iron-chest iron-gear-wheel iron-plate light-armor stone-brick stone-furnace transport-belt wooden-chest".split())
