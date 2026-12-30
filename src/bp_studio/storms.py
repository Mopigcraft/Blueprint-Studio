"""Lightning on Fulgora: where the planet is Fulgora, what stands there gets lightning rods.

Without them the storms of the night strike down belts and machines within minutes (measured on the scrap order: 28
things lost in 20 minutes). Rods go into free tiles; a layout grows only when it has none where one is needed.
"""

from __future__ import annotations

from functools import lru_cache
import math

from bp_studio.lamps import _protected_io_tiles
from bp_studio.models import BlueprintVariant, PlacedEntity, StudioConfig

ROD = "lightning-rod"
REACH = 15  # tiles from the middle of a rod to the farthest corner of what it guards

Tile = tuple[int, int]
Area = tuple[int, int, int, int]  # x0, y0, x1, y1; the far edges not included


@lru_cache(maxsize=1024)
def _fulgora_only(target: str, preset: str) -> bool:
    from bp_studio.models import SupplyChoices
    from bp_studio.planner import planets_for, solve_production_dag

    try:
        plan = solve_production_dag(StudioConfig(target_recipe=target, supply=SupplyChoices(planet_preset=preset)))
    except Exception:  # nothing that can be planned: the search will say so itself
        return False
    return planets_for([s.recipe.name for s in plan.stages]) == ["fulgora"]


def on_fulgora(cfg: StudioConfig) -> bool:
    """Is this factory built on Fulgora: fed from its scrap, or making what can be made only there."""
    preset = cfg.supply.planet_preset
    return preset == "fulgora_scrap_bus" or _fulgora_only(cfg.target_recipe, preset)


def _far(dx: int, size: int) -> float:
    """From the middle of a rod at offset `dx` tiles before the thing to the far side of it, along one axis."""
    return max(abs(dx + 0.5), abs(dx + 0.5 - size))


@lru_cache(maxsize=64)
def _around(w: int, h: int) -> tuple[Tile, ...]:
    """Offsets from a thing of w by h tiles at which a rod reaches all of it."""
    return tuple((dx, dy) for dx in range(-REACH, REACH + w) for dy in range(-REACH, REACH + h)
                 if math.hypot(_far(dx, w), _far(dy, h)) <= REACH)


def covered(e: PlacedEntity, rods: list[Tile]) -> bool:
    return any(math.hypot(_far(x - e.x, e.width), _far(y - e.y, e.height)) <= REACH for x, y in rods)


def rod_places(todo: list[PlacedEntity], taken: set[Tile], areas: list[Area] | None = None) -> list[Tile] | None:
    """Free tiles for rods until everything in `todo` is within the reach of one; None when there is no such place.

    `areas`: where rods may stand, the best first; a later one is used only for what the ones before cannot reach.
    """
    if not todo:
        return []
    if areas is None:
        x0, y0 = min(e.x for e in todo), min(e.y for e in todo)
        x1, y1 = max(e.x2 for e in todo), max(e.y2 for e in todo)
        areas = [(x0, y0, x1, y1), (x0 - 8, y0 - 8, x1 + 8, y1 + 8)]
    guards: dict[Tile, int] = {}  # free tile -> the things a rod there reaches, one bit each
    for i, e in enumerate(todo):
        bit = 1 << i
        for dx, dy in _around(e.width, e.height):
            t = (e.x + dx, e.y + dy)
            guards[t] = guards.get(t, 0) | bit
    left, out = (1 << len(todo)) - 1, []
    for x0, y0, x1, y1 in areas:
        free = sorted(t for t in guards if x0 <= t[0] < x1 and y0 <= t[1] < y1 and t not in taken and t not in out)
        while left and free:
            best = max(free, key=lambda t: (guards[t] & left).bit_count())
            if not guards[best] & left:
                break
            out.append(best)
            left &= ~guards[best]
            free.remove(best)
        if not left:
            return out
    return None


def _tiles(entities: list[PlacedEntity]) -> set[Tile]:
    return {(x, y) for e in entities for x in range(e.x, e.x2) for y in range(e.y, e.y2)}


def with_rods(v: BlueprintVariant) -> BlueprintVariant:
    """The layout with rods over everything on it. A layout that is covered comes back as it is.

    Rods never stand before a belt or a pipe at the edge. A layout grows, only to the right and down, when it has no free
    tile where a rod is needed; a piece that is placed again and again never grows, or its belts would not meet.
    """
    rods = [(e.x, e.y) for e in v.entities if e.name == ROD]
    todo = [e for e in v.entities if e.name != ROD and not covered(e, rods)]
    if not todo:
        return v
    x0, y0 = min(e.x for e in v.entities), min(e.y for e in v.entities)
    x1, y1 = max(e.x2 for e in v.entities), max(e.y2 for e in v.entities)
    taken = _tiles(v.entities) | _protected_io_tiles(v)
    if v.repeat:  # a rod stands within one pitch and on nothing of the neighbours
        pitch = v.repeat.pitch
        taken = {(x + k * pitch, y) for x, y in taken for k in range(-2, 3)}
        areas = [(x0, y0, x0 + pitch, y1)]
    else:
        ends = [e for e in v.entities if e.role in ("in_belt", "out_belt", "pipe") and (e.x2 == x1 or e.y2 == y1)]
        for e in ends:  # the way out of the box past an end stays free
            if e.x2 == x1:
                taken |= {(e.x + k, e.y) for k in range(1, 9)}
            if e.y2 == y1:
                taken |= {(e.x, e.y + k) for k in range(1, 9)}
        areas = [(x0, y0, x1 + more, y1 + more) for more in (0, 2, 4, 8)]
    spots = rod_places(todo, taken, areas)
    if spots is None:  # no room at all: better the layout as it is than none
        return v
    new = [PlacedEntity(name=ROD, x=x, y=y, role="rod") for x, y in spots]
    entities = [*v.entities, *new]
    update: dict[str, object] = {"entities": entities, "occupied_tiles": v.occupied_tiles + len(new)}
    if not v.repeat:
        update["tile_width"] = max(v.tile_width, max(e.x2 for e in entities) - min(0, x0))
        update["tile_height"] = max(v.tile_height, max(e.y2 for e in entities) - min(0, y0))
    return v.model_copy(update=update)
