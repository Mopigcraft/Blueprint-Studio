"""Post-processing step: place `small-lamp` entities in free 1x1 tiles inside a layout.

Hard guarantees:
- Never increases `tile_width`, `tile_height`, or bounding box `[0, tile_width) x [0, tile_height)`.
- Zero collisions: only places on completely unoccupied 1x1 tiles.
- Full power coverage: every placed lamp lies strictly inside the supply area of an existing power pole.
- Never blocks I/O ports, their adjacent connection tiles, or inserter pickup/drop tiles.
- Even, human-like illumination via farthest-point greedy spacing (~8-10 tile spacing).
"""

from __future__ import annotations

import math

from bp_studio.catalog import ALL_POLES, pole_reach
from bp_studio.flow import VEC
from bp_studio.models import BlueprintVariant, PlacedEntity

LAMP_NAME = "small-lamp"
LAMP_POWER_KW = 5.0
LIGHT_RADIUS = 10.0  # Factorio small-lamp illumination radius (tiles)
MIN_SPACING = 8.0    # minimum distance between lamps so layouts are evenly lit without spam


def _pole_area(pole: PlacedEntity) -> tuple[int, int, int, int]:
    """Supply rectangle `[x0, x1) x [y0, y1)` of a power pole."""
    side = pole_reach(pole)[0]
    margin = (side - pole.width) // 2
    return pole.x - margin, pole.y - margin, pole.x2 + margin, pole.y2 + margin


def _occupied_tiles(v: BlueprintVariant) -> set[tuple[int, int]]:
    return {(x, y) for e in v.entities for x in range(e.x, e.x2) for y in range(e.y, e.y2)}


def _protected_io_tiles(v: BlueprintVariant) -> set[tuple[int, int]]:
    """Free tiles that must stay empty so I/O belts, pipes, and inserters are never obstructed."""
    w, h = v.tile_width, v.tile_height
    blocked: set[tuple[int, int]] = set()
    for e in v.entities:
        # Never place a lamp directly adjacent to a port/signpost tile
        if e.icon_name or e.role == "signpost":
            for x in range(e.x, e.x2):
                for y in range(e.y, e.y2):
                    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                        nx, ny = x + dx, y + dy
                        if 0 <= nx < w and 0 <= ny < h:
                            blocked.add((nx, ny))
        # Keep edge belt/pipe entry/exit neighborhoods clear
        if e.role in ("in_belt", "out_belt", "pipe"):
            on_edge = e.x == 0 or e.x2 == w or e.y == 0 or e.y2 == h
            if on_edge:
                for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    nx, ny = e.x + dx, e.y + dy
                    if 0 <= nx < w and 0 <= ny < h and (nx in (0, w - 1) or ny in (0, h - 1)):
                        blocked.add((nx, ny))
        # Keep inserter pickup and drop tiles clear
        if e.role == "inserter" or e.name.endswith("inserter"):
            reach = 2 if e.name == "long-handed-inserter" else 1
            dx, dy = VEC.get(e.direction.value, (0, -1))
            for mult in (-reach, reach):
                nx, ny = e.x + dx * mult, e.y + dy * mult
                if 0 <= nx < w and 0 <= ny < h:
                    blocked.add((nx, ny))
    return blocked


def _powered_tiles(v: BlueprintVariant) -> set[tuple[int, int]]:
    """All tiles inside `[0, w) x [0, h)` covered by at least one existing power pole."""
    w, h = v.tile_width, v.tile_height
    covered: set[tuple[int, int]] = set()
    for e in v.entities:
        if e.name not in ALL_POLES:
            continue
        x0, y0, x1, y1 = _pole_area(e)
        for x in range(max(0, x0), min(w, x1)):
            for y in range(max(0, y0), min(h, y1)):
                covered.add((x, y))
    return covered


def add_lamps(v: BlueprintVariant) -> BlueprintVariant:
    """Return a copy of `v` with `small-lamp` entities added in free powered 1x1 tiles."""
    if v.tile_width <= 0 or v.tile_height <= 0:
        return v
    powered = _powered_tiles(v)
    if not powered:
        return v
    occupied = _occupied_tiles(v)
    protected = _protected_io_tiles(v)
    candidates = sorted(powered - occupied - protected, key=lambda t: (t[1], t[0]))
    if not candidates:
        return v

    # Farthest-point greedy placement starting near the center of the factory
    cx, cy = (v.tile_width - 1) / 2.0, (v.tile_height - 1) / 2.0
    first = min(candidates, key=lambda t: (math.hypot(t[0] - cx, t[1] - cy), t[1], t[0]))
    chosen: list[tuple[int, int]] = [first]
    min_d2 = MIN_SPACING * MIN_SPACING

    while True:
        best_tile: tuple[int, int] | None = None
        best_d2 = -1.0
        for t in candidates:
            d2 = min((t[0] - c[0]) ** 2 + (t[1] - c[1]) ** 2 for c in chosen)
            if d2 >= min_d2 and d2 > best_d2:
                best_d2 = d2
                best_tile = t
        if best_tile is None:
            break
        # Stop once all remaining candidates are already well-lit within LIGHT_RADIUS
        if best_d2 < LIGHT_RADIUS * LIGHT_RADIUS and len(chosen) >= 1:
            # Allow placing down to MIN_SPACING so corners/edges still get lit cleanly
            pass
        chosen.append(best_tile)

    lamps = [
        PlacedEntity(name=LAMP_NAME, x=x, y=y, width=1, height=1, role="lamp")
        for x, y in sorted(chosen)
    ]
    new_entities = [*v.entities, *lamps]
    return v.model_copy(update={
        "entities": new_entities,
        "occupied_tiles": v.occupied_tiles + len(lamps),
        "power_mw": round(v.power_mw + len(lamps) * LAMP_POWER_KW / 1000.0, 3),
    })
