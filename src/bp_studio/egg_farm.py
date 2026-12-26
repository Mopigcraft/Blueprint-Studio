"""Agricultural science on Gleba from bioflux and water: a farm of pentapod eggs with the science beside it, one block.

    science  . . . . . . . . . . . . . > > > > > > a [C] a >   the chest: when it holds packs, the science takes no more eggs
    bioflux  > > > > > > > > > > > > > > > > > > > w v w       w: arms that take only spoilage
    water    = a = = = = = = = = = = . a . a . a . a v <
             [ N ]   [ E ]   [ E ]   [ S ]   [ S ]   v
             [   ]   [   ]   [   ]   [   ]   [   ]   v         N: nutrients from bioflux, E: eggs, S: science,
             [   ]   [   ]   [   ]   [   ]   [   ]   a         T: heating tower
             a w a   a a a   a a a   a a a   a a a [ T ]
    nutrients> > > > > > > > > > > > > > > > > > w [   ]
    eggs       > > > > > > > > > > > > > > > > > > a   ]

An egg hatches 15 minutes after it was made, wherever it lies, so none may ever stay anywhere. The belt of the eggs never
stops: it ends at a heating tower, which burns whatever comes (eggs and spoilage), however hot it is. Every egg machine
lays its eggs on that belt ahead of the arm it eats with: the farm feeds itself first. Then comes the science, and what
rides past it is burnt.

Two things were tried in the game and left out. With one arm and a fast belt the science missed most eggs: they come in
bunches, for the egg machines work in step (0.3/s instead of 0.6/s). So the eggs are laid one at a time, ride on the
slowest belt, and every science machine has two arms for them. And eggs that wait in a queue in front of the science are
all caught, but arms take what lies in the middle of a tile: the first ones in the queue lay behind it and hatched.

The one place where eggs could wait is a science machine whose packs do not leave. So the packs go through a chest, and
the arms that bring eggs to the science are wired to it: from `FULL` packs of one kind on they stop, while the chest still
has room for thousands. Every egg already taken becomes a pack, and none waits. The egg machines go on: their eggs burn.
What spoils in a science machine leaves with the packs, and an arm takes it from the chest to the tower.

It cannot start by itself: nutrients go into machine N once and an egg into every machine E (`PlacedEntity.start`).
It must not stop either: without bioflux, water or power for a quarter of an hour the eggs in the machines hatch.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
import math
from typing import Any

from bp_studio.catalog import BELTS, FUEL_ITEM, inserter_speed
from bp_studio.models import BeaconStrategy, BlueprintVariant, Direction21, ModulePreset, PlacedEntity, StudioConfig
from bp_studio.patterns import _No, _Plan, _power
from bp_studio.pieces import Piece, Port
from bp_studio.planner import DagSolution, StagePlan, WASTE, _short, choose_inserter, compute_stage_plan
from bp_studio.strips import cropped

NORTH, EAST, SOUTH, WEST = (Direction21(d) for d in (0, 4, 8, 12))
SCIENCE, EGG, FEED, FLUX = "agricultural-science-pack", "pentapod-egg", "nutrients-from-bioflux", "bioflux"
LONG = "long-handed-inserter"
FIRST_NUTRIENTS = 10  # by hand into machine N: 20 MJ, it has long made its own when they are burnt
FULL = 20  # packs in the chest from which on the science takes no more eggs
SPARE_EGGS = 1.12  # more eggs than the science needs: a tenth of them rides past its arms (measured) and burns
LANE_FULL = 0.85
ONE_AT_A_TIME = 1.2  # a second, a long arm with one thing in its hand
MOST_MACHINES = 40
EGG_BELT = "transport-belt"  # whatever the other belts are


def is_egg_farm(recipe_name: str) -> bool:
    return recipe_name == SCIENCE


@dataclass
class _Farm:
    science: StagePlan
    eggs: StagePlan
    feed: StagePlan
    science_run: float  # how much of their time the science machines work, for the rate that is asked for
    eggs_run: float  # the same for the egg machines, which never wait for anything but their arms
    nutrients: float
    appetite: float  # nutrients if no arm held the egg machines back, as after more research
    bioflux: float
    water: float


def _settings(cfg: StudioConfig) -> StudioConfig:
    """No beacons in this block; and no quality modules: the arms and the loop know the normal quality only."""
    preset = ModulePreset.NONE if cfg.module_preset == ModulePreset.QUALITY_GRIND else cfg.module_preset
    return cfg.model_copy(update={"beacon_strategy": BeaconStrategy.NONE, "module_preset": preset})


def _sized(cfg: StudioConfig) -> _Farm:
    cfg = _settings(cfg)
    rate = cfg.target_items_per_sec

    def stage(k: int, item: str, recipe: str, per_sec: float) -> StagePlan:
        return compute_stage_plan(k, item, recipe, per_sec, cfg, BeaconStrategy.NONE)

    s = stage(3, SCIENCE, SCIENCE, rate)
    takes = dict(s.item_inputs_each)
    fed = min(1.0, 2 * ONE_AT_A_TIME / takes[EGG], choose_inserter(takes[FLUX], cfg, 1)[2] / takes[FLUX], inserter_speed(LONG, cfg) / s.output_per_sec_each)
    s = replace(s, machine_count=max(1, math.ceil(rate * cfg.headroom / (s.output_per_sec_each * fed) - 1e-6)))

    eggs = rate / s.effective_productivity
    e = stage(2, EGG, EGG, eggs)
    eats = sum(r for _, r in e.item_inputs_each)  # what the recipe takes and what the machine burns, over one arm
    fed = min(1.0, choose_inserter(eats, cfg, 1)[2] / eats)
    e = replace(e, machine_count=max(1, math.ceil(eggs * SPARE_EGGS * cfg.headroom / (e.output_per_sec_each * fed) - 1e-6)))

    if e.machine_count > 1:  # one alone caught 67 to 100% of the eggs, depending on when they came; a second one sees what it missed
        s = replace(s, machine_count=max(2, s.machine_count))
    works = min(1.0, rate / (s.output_per_sec_each * s.machine_count))
    burnt = takes[FUEL_ITEM] * s.machine_count * works
    nutrients = eats * fed * e.machine_count + burnt
    n = stage(1, FUEL_ITEM, FEED, nutrients)
    own = dict(n.item_inputs_each)[FUEL_ITEM] * nutrients / n.output_per_sec_each
    nutrients += own
    n = replace(n, machine_count=max(1, math.ceil(nutrients / n.output_per_sec_each / 0.95 - 1e-6)), required_per_sec=nutrients, exact_machines=nutrients / n.output_per_sec_each)
    flux = nutrients / n.output_per_sec_each * dict(n.item_inputs_each)[FLUX] + rate / s.effective_productivity
    water = dict(e.fluid_inputs_each)["water"] * fed * e.machine_count
    return _Farm(s, e, n, works, fed, nutrients, eats * e.machine_count + takes[FUEL_ITEM] * s.machine_count + own, flux, water)


def farm_dag(cfg: StudioConfig) -> DagSolution:
    """The plan of the block. The egg machines never rest, so what comes in goes by their number, not by the science."""
    f = _sized(cfg)
    return DagSolution([f.feed, f.eggs, f.science], {FLUX: _short(f.bioflux), "water": _short(f.water)}, {}, [])


def farm_pieces(cfg: StudioConfig) -> list[Piece]:
    """The block, or none when the settings do not allow it or one block cannot hold this much."""
    f = _sized(cfg)
    if not cfg.allow_long_inserters or f.eggs.machine_count + f.science.machine_count > MOST_MACHINES:
        return []
    for gap in (0, 2, 1):  # poles that reach less far need a free column after every second machine, or after each
        try:
            return [_block(f, _settings(cfg), gap)]
        except _No:
            continue
    return []


def _block(f: _Farm, cfg: StudioConfig, gap: int) -> Piece:
    belt = BELTS[cfg.belt_tier]
    if f.appetite > belt.items_per_sec / 2 * LANE_FULL or f.appetite > f.feed.output_per_sec_each * 0.95 or f.feed.machine_count > 1:
        # All nutrients lie on one lane, and one machine makes them. The egg machines come first: when they can eat all of it,
        # the science behind them stands without fuel and with an egg inside, and that hatches (measured)
        raise _No
    if f.bioflux > belt.items_per_sec * LANE_FULL:
        raise _No
    plan = _Plan()

    def put(name: str, x: int, y: int, way: Direction21 = NORTH, role: str = "inserter", **more: Any) -> PlacedEntity:
        if role == "inserter":
            more.setdefault("quality", cfg.quality)
        plan.entities.append(PlacedEntity(name=name, x=x, y=y, direction=way, role=role, **more))
        return plan.entities[-1]

    def lay(x0: int, x1: int, y: int, way: Direction21 = EAST) -> None:
        for x in range(x0, x1 + 1):
            put(belt.belt_name, x, y, way, "in_belt")

    def machine(s: StagePlan, x: int, start: dict[str, int]) -> None:
        modules = {s.machine_module: s.machine.module_slots} if s.machine_module else {}
        put(s.machine.name, x, 0, role="primary", width=3, height=3, quality=cfg.quality, recipe=s.recipe.name, modules=modules, start=start)

    def arm(rate: float) -> str:
        return choose_inserter(rate, cfg, 1)[0]

    # Where the machines stand: nutrients first, then the eggs, then the science
    spots, x = [], 3
    for k in range(f.eggs.machine_count + f.science.machine_count):
        if gap and k % gap == 0:
            x += 1
        spots.append(x)
        x += 3
    farms, labs = spots[: f.eggs.machine_count], spots[f.eggs.machine_count :]
    end = labs[-1]  # everything on the right is placed from the last science machine

    # The machine that makes nutrients. Its own fuel comes from the belt, right behind where it puts them
    out_name, _, _ = choose_inserter(f.nutrients, cfg, 1)
    arms = max(1, math.ceil(f.nutrients / (inserter_speed(out_name, cfg) * 0.9)))
    if arms > 4:
        raise _No
    left = -2 if arms > 1 else 0
    machine(f.feed, 0, {FUEL_ITEM: FIRST_NUTRIENTS})
    flux_in = f.nutrients / f.feed.output_per_sec_each * dict(f.feed.item_inputs_each)[FLUX]
    if choose_inserter(flux_in, cfg, 1)[2] < flux_in:
        raise _No
    put(arm(flux_in), 1, -1, NORTH)
    put(out_name, 0, 3, NORTH, filters=[FUEL_ITEM])
    put(LONG, 1, 3, NORTH, filters=[WASTE])
    put(arm(0.5), 2, 3, SOUTH)
    for y in range(arms - 1):  # more arms on its left side, over a belt that leads down to the others
        put(out_name, -1, 2 - y, EAST, filters=[FUEL_ITEM])
    if arms > 1:
        for y in range(4 - arms, 4):
            put(belt.belt_name, -2, y, SOUTH, "in_belt")

    # Water: under the arm of the first machine, then along the egg machines
    for x in range(left, 0):
        put("pipe", x, -1, role="pipe", fluid_name="water")
    put("pipe-to-ground", 0, -1, WEST, "pipe", fluid_name="water")
    put("pipe-to-ground", 2, -1, EAST, "pipe", fluid_name="water")
    for x in range(3, farms[-1] + 1):
        put("pipe", x, -1, role="pipe", fluid_name="water")

    eats = sum(r for _, r in f.eggs.item_inputs_each)
    for x in farms:
        machine(f.eggs, x, {EGG: 1})
        put(LONG, x, 3, NORTH, hand=1)  # no filter: what spoils in the machine leaves the same way, and burns
        put(arm(eats), x + 1, 3, SOUTH)
        put(LONG, x + 2, 3, SOUTH, hand=1)
    takes = dict(f.science.item_inputs_each)
    chest = (end + 5, -3)
    for k, x in enumerate(labs):
        machine(f.science, x, {})
        put(LONG, x, -1, SOUTH)
        put(arm(takes[FLUX]), x + 2, -1, NORTH)
        put(arm(takes[FUEL_ITEM]), x + 1, 3, SOUTH)
        # One egg at a time: an arm that waited for a full hand would be switched off with an egg in it
        to = [labs[k + 1] - x, 0] if k + 1 < len(labs) else [chest[0] - x, chest[1] - 3]
        put(LONG, x, 3, SOUTH, hand=1, condition={"wire": [to] if k + 1 < len(labs) else [[2, 0]], "below": FULL})
        put(LONG, x + 2, 3, SOUTH, hand=1, condition={"wire": [[-2, 0]] if k + 1 < len(labs) else [[to[0] - 2, to[1]]], "below": FULL})

    lay(left, end + 2, -2)  # bioflux
    lay(labs[0], end + 3, -3)  # science
    lay(left, end + 1, 4)  # nutrients
    for x in range(1, end + 3):  # eggs, and everything that is to be burnt
        put(EGG_BELT, x, 5, EAST, "in_belt")

    # The end: the tower, and what brings spoilage to it from the ends of the belts and from the chest
    fire = arm(1.0)
    over = f.eggs.output_per_sec_each * f.eggs_run * f.eggs.machine_count  # when the science waits, all of it burns
    # With time to spare: only an arm that finds the end of the belt empty now and then leaves no egg lying there
    burn, _, most = choose_inserter(over * 2, cfg, 1)
    if most < over * 2:
        raise _No
    put("heating-tower", end + 4, 3, role="burner", width=3, height=3)
    put(burn, end + 3, 5, WEST)
    put(LONG, end + 3, 4, WEST, filters=[WASTE])
    put(fire, end + 3, -2, WEST, filters=[WASTE])
    for x, y, way in ((end + 4, -2, SOUTH), (end + 4, -1, SOUTH), (end + 4, 0, SOUTH), (end + 4, 1, SOUTH), (end + 5, -1, WEST)):
        put(belt.belt_name, x, y, way, "in_belt")
    put(fire, end + 4, 2, NORTH)
    leave = arm(cfg.target_items_per_sec * 1.5)
    put(leave, end + 4, -3, WEST)
    put("steel-chest", *chest, role="chest")
    put(leave, end + 6, -3, WEST, filters=[SCIENCE])
    put(fire, end + 5, -2, NORTH, filters=[WASTE])
    put(belt.belt_name, end + 7, -3, EAST, "out_belt")

    plan.inputs += [Port(FLUX, "item", (left, -2), EAST.value, False), Port("water", "fluid", (left, -1), EAST.value if left else WEST.value, not left)]
    plan.outputs.append(Port(SCIENCE, "item", (end + 7, -3), EAST.value, False))
    _power(plan, cfg, beyond=1)
    return cropped(plan.entities, plan.inputs, plan.outputs)


def first_start(v: BlueprintVariant) -> dict[str, Any] | None:
    """What has to go in by hand, once: nutrients into one machine and an egg into every egg machine. None for other layouts."""
    farms = [e for e in v.entities if e.recipe == EGG and e.start]
    feeds = [e for e in v.entities if e.recipe == FEED and e.start]
    if not farms or not feeds:
        return None
    return {"item": EGG, "machine": farms[0].name, "each": 1, "machines": len(farms), "total": len(farms), "minutes": 5,
            "farm": True, "nutrients_each": FIRST_NUTRIENTS, "feeders": len(feeds)}


FARM_BEFORE = (f"It breeds its own {EGG} and only the science leaves. Tell the player: before it can start, every machine that breeds eggs needs 1 {EGG} "
               f"by hand, once, and every machine that makes nutrients {FIRST_NUTRIENTS} {FUEL_ITEM} as fuel.")


def farm_words(first: dict[str, Any]) -> str:
    """What `first_start` found, for the description of the blueprint and for an agent that tells the player."""
    return (f"This block feeds itself. Connect bioflux, water and power first. Then by hand, once: 1 {EGG} into every machine that breeds eggs "
            f"({first['total']} in all), and {first['nutrients_each']} {FUEL_ITEM} as fuel into every machine that makes nutrients ({first['feeders']}). "
            f"Science leaves after about {first['minutes']} minutes. Never let it go without bioflux, water or power for 15 minutes: the eggs inside hatch. "
            "When nobody takes the packs nothing hatches: the spare eggs burn in the heating tower.")
