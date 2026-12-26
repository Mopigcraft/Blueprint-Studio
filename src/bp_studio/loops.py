"""Recipes that give back what they take, and a little more: Kovarex enrichment, 40 uranium-235 in and 41 out.

One block: rows of centrifuges on both sides of two belts, and a head on the left that sorts what comes out.

      a > v              fresh uranium-238 comes in here
      . > > > v   M M M  (arms)
      ^ . . . . > > > >  the belt in: uranium-235 on its right lane, uranium-238 on its left one
      ^ . > ^ v < < < <  the belt out: everything the centrifuges give
    < = < . . v   M M M  (arms); on the far left the uranium-235 that is over leaves
      ^ S S S S          two splitters: uranium-235 to one side; then the loop first, what it does not take goes out
      ^ . ^ < v
      ^ < < < <          uranium-238 that came back goes round the outside, ahead of the fresh one

Every lane that the arms take from carries one thing, so nothing can lie in the way of another. The loop takes
uranium-235 first and only what is over leaves: a block that was filled once does not run dry by itself.
It cannot start by itself either: every centrifuge needs its first pieces by hand (`PlacedEntity.start`). Before anything
leaves, the loop fills up: hours at one new piece a minute. The tests skip that: they lay uranium-235 on the loop
(the belt with a `start`) during the first half of the run-up, and measure what comes out when that is long over.
"""

from __future__ import annotations

from dataclasses import replace
import math
from typing import Any

from bp_studio.beacons import share
from bp_studio.catalog import BELTS, RecipeSpec, get_recipe, loop_items, made_per_craft
from bp_studio.egg_farm import first_start, is_egg_farm
from bp_studio.models import BlueprintVariant, Direction21, PlacedEntity, StudioConfig
from bp_studio.liquefaction import KEEP, liquefaction_pieces
from bp_studio.patterns import _fewer, _half, _need, _No, _Plan, _power
from bp_studio.pieces import Piece, Port
from bp_studio.planner import StagePlan
from bp_studio.strips import cropped

NORTH, EAST, SOUTH, WEST = (Direction21(d) for d in (0, 4, 8, 12))
LANE_FULL = 0.85
SPARE_MACHINES = 3  # with beacons the ones at the ends get fewer: a few more may be needed than planned


FILL = 2  # crafts put in by hand. With one, the machine at the head of the loop takes the next 40 from the others, and it
# takes two hours until all of them work again; arms hold two crafts ready, so with two nobody has to wait


def first_fill(recipe: RecipeSpec) -> dict[str, int]:
    """What one machine needs by hand before the loop can turn."""
    taken = {n: a for n, a, _ in recipe.ingredients}
    return {n: FILL * math.ceil(taken[n]) for n in loop_items(recipe) if taken[n] < made_per_craft(recipe, n, 1.0)}


def loop_pieces(stages: list[StagePlan], cfg: StudioConfig) -> list[Piece]:
    """The block for a recipe of this kind, or none when the recipe has another shape or too many machines are needed."""
    if len(stages) != 1 or not loop_items(stages[0].recipe):
        return []
    s = stages[0]
    if s.recipe.name == "coal-liquefaction":
        return liquefaction_pieces(s, cfg)
    grown = list(first_fill(s.recipe))
    fresh = [n for n, _, kind in s.recipe.ingredients if kind == "item" and n not in grown]
    if len(grown) != 1 or len(fresh) != 1 or any(kind != "item" for _, _, kind in (*s.recipe.ingredients, *s.recipe.results)):
        return []
    found = []
    for count in range(s.machine_count, s.machine_count + 1 + (SPARE_MACHINES if s.beacons_per_machine_est > 0 else 0)):
        try:
            found.append(_block(s, count, grown[0], fresh[0], cfg))
            break
        except _No:
            continue
    return found


def _block(planned: StagePlan, count: int, grown: str, fresh: str, cfg: StudioConfig) -> Piece:
    s = _fewer(planned, count) if count < planned.machine_count else replace(planned, machine_count=count)
    crafts = planned.crafts_per_sec_each
    into = [(n, a * crafts) for n, a, _ in s.recipe.ingredients]
    out = sum(made_per_craft(s.recipe, n, s.effective_productivity) for n, _, _ in s.recipe.results) * crafts
    round_and_round = max(a for n, a, _ in s.recipe.ingredients if n == grown) * crafts * count
    if round_and_round > BELTS[cfg.belt_tier].items_per_sec / 2 * LANE_FULL:
        raise _No  # it all has to pass over one lane
    busy = replace(s, exact_machines=count)  # the arms are for a machine that never waits
    plan = _Plan()
    rows = 2 if count > 1 else 1
    for side in range(rows):
        needs = [_need(busy, cfg, [n for n, _ in into], sum(r for _, r in into), side), _need(busy, cfg, [n for n, _, _ in s.recipe.results], out, 1 - side, out=True)]
        _half(plan, side == 0, 2, needs if side == 0 else needs[::-1], busy, (count + rows - 1 - side) // rows, None, 0, cfg, False, 0, 0, False)
    fill = first_fill(s.recipe)
    for e in plan.entities:
        if e.recipe:
            e.start = dict(fill)
    if planned.beacons_per_machine_est > 0 and share(plan.entities, [planned], cfg) < 1.0:
        raise _No
    _head(plan, grown, fresh, cfg)
    try:
        _power(plan, cfg)
    except _No:  # beacons stand too far from the poles between the arms: a row of poles behind them
        _power(plan, cfg, beyond=1)
    return cropped(plan.entities, plan.inputs, plan.outputs)


def _head(plan: _Plan, grown: str, fresh: str, cfg: StudioConfig) -> None:
    """The two belts between the rows, and the part on the left that sorts, turns back and lets out. See the drawing above."""
    belt = BELTS[cfg.belt_tier]

    def lay(name: str, x: int, y: int, way: Direction21, **more: object) -> None:
        plan.entities.append(PlacedEntity(name=name, x=x, y=y, direction=way, role="in_belt", **more))  # type: ignore[arg-type]

    for x in range(-2, max(plan.used[0]) + 1):
        lay(belt.belt_name, x, 0, EAST)
    for x in range(0, max(plan.used[1]) + 1):
        lay(belt.belt_name, x, 1, WEST)
    lay(belt.belt_name, -1, 1, SOUTH)
    lay(belt.belt_name, -1, 2, SOUTH)
    # What grows goes to the west side of the first splitter; of that the loop gets the east side of the second one first
    lay(belt.splitter_name, -2, 3, SOUTH, width=2, splitter={"output_priority": "right", "filter": grown})
    lay(belt.belt_name, -2, 4, WEST)
    # Centrifuges that started together also end together, and that wave fills both lanes of the belt out, twice what the
    # loop's one lane takes in: the rest left, and the block ran dry (0.15/s out of 0.1/s made). So the wave is brought
    # down to one lane first: with a belt behind it (an empty one) the next tile is entered from the side
    lay(belt.belt_name, -3, 5, NORTH)
    lay(belt.belt_name, -3, 4, NORTH)
    lay(belt.splitter_name, -4, 3, NORTH, width=2, splitter={"output_priority": "right"})
    for x, y, way in ((-3, 2, NORTH), (-3, 1, EAST), (-2, 1, NORTH), (-4, 2, WEST), (-5, 2, WEST)):
        lay(belt.belt_name, x, y, way, **({"start": {grown: 1}} if (x, y) == (-3, 1) else {}))
    plan.outputs.append(Port(grown, "item", (-5, 2), WEST.value, False))
    # The other thing that came back goes round the outside, under the exit
    for x, y, way in ((-1, 4, SOUTH), (-1, 5, WEST), (-5, 5, NORTH), (-5, 4, NORTH)):
        lay(belt.belt_name, x, y, way)
    lay(belt.underground_name, -2, 5, WEST, io_type="input")
    lay(belt.underground_name, -4, 5, WEST, io_type="output")
    lay(belt.underground_name, -5, 3, NORTH, io_type="input")
    lay(belt.underground_name, -5, 1, NORTH, io_type="output")
    for x, y, way in ((-5, 0, NORTH), (-5, -1, EAST), (-4, -1, EAST), (-3, -1, EAST), (-2, -1, SOUTH), (-5, -2, EAST), (-4, -2, SOUTH)):
        lay(belt.belt_name, x, y, way)
    plan.inputs.append(Port(fresh, "item", (-5, -2), EAST.value, False))


def fill_note(entities: list[PlacedEntity]) -> dict[str, int]:
    """Everything that has to be put into the machines by hand before a layout can start."""
    total: dict[str, int] = {}
    for e in entities:
        for name, n in (e.start if e.recipe else {}).items():
            total[name] = total.get(name, 0) + n
    return total


# What the loop holds before anything leaves, per centrifuge. Simulated with only the first fill, 1 to 30 machines: 43 to 55
LOOP_HOLDS, BELTS_HOLD = 48, 17  # ... and the belts of the head, however small the block


def self_feeding(v: BlueprintVariant) -> dict[str, Any] | None:
    """What the player has to know about a block that feeds itself: what goes in by hand, once, and when the first
    surplus leaves at the latest. None for every other layout."""
    if farm := first_start(v):
        return farm
    rate = v.real_items_per_sec or v.items_per_sec
    tanks = [e for e in v.entities if e.name == "storage-tank" and e.start]  # a fluid that goes round
    if tanks:
        item, each = next(iter(tanks[0].start.items()))
        return {"item": item, "fluid": True, "machine": "storage-tank", "each": each, "machines": len(tanks), "total": each * len(tanks),
                "minutes": max(1, math.ceil(2 * KEEP * len(tanks) / rate / 60))}
    machines = [e for e in v.entities if e.recipe and e.start]
    if not machines:
        return None
    item, each = next(iter(machines[0].start.items()))
    stage = v.stages[-1] if v.stages else None  # what the centrifuges can do, not what was asked for: the loop fills with that
    rate = max(v.real_items_per_sec or 0.0, v.items_per_sec, v.items_per_sec / stage.exact_machines * len(machines) if stage and stage.exact_machines else 0.0)
    return {"item": item, "machine": machines[0].name, "each": each, "machines": len(machines), "total": fill_note(machines)[item],
            "minutes": max(5, math.ceil((LOOP_HOLDS * len(machines) + BELTS_HOLD) / rate / 60 / 5) * 5)}


def is_loop(recipe_name: str) -> bool:
    return is_egg_farm(recipe_name) or bool(loop_items(get_recipe(recipe_name)))
