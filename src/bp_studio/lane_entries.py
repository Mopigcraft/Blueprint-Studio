"""Entries that care about lanes, made ready for the router: a belt of its own for each of two ingredients on one belt.

A layout may want copper on the left lane and plastic on the right lane of one belt. A player can lay that by hand, the
router cannot: it wires one item to one tile. Two belts that run into the sides of a third one do it, each fills the lane
it comes from. That takes two columns in front of the layout and one row on each side of the entry.

Also one ingredient that keeps to one lane, because a machine of the layout puts its product on the other: a full belt
wired straight to it took both lanes, and red science got no gears at all. It too comes in from the side, past an empty
belt tile: without that tile the belt would only turn, and a turn fills both lanes.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from bp_studio.compact import BELT_OF
from bp_studio.models import BlueprintVariant, Direction21, PlacedEntity, StudioConfig
from bp_studio.oracle import _detect_io_ports

COLUMNS = 2


def shared_entries(v: BlueprintVariant, cfg: StudioConfig) -> bool:
    """Does an entry of this layout take more than one thing, or one thing on one lane only?"""
    ports = _detect_io_ports(v, cfg)[0]
    return any("lane" in p for p in ports) or len(ports) != len({(p["x"], p["y"]) for p in ports})


def ready(v: BlueprintVariant, cfg: StudioConfig) -> BlueprintVariant | None:
    """The layout as belts that carry one thing on both lanes can feed it. None when it cannot be made so."""
    return own_entries(v, cfg) if shared_entries(v, cfg) else v


def own_entries(v: BlueprintVariant, cfg: StudioConfig) -> BlueprintVariant | None:
    """The same layout with one thing on every entry, for both lanes of its belt. None when there is no room for that at its left edge."""
    ports: dict[tuple[int, int], list[dict[str, Any]]] = defaultdict(list)
    entries, exits = _detect_io_ports(v, cfg)
    for p in entries:
        ports[p["x"], p["y"]].append(p)
    if any(p["x"] < COLUMNS for p in exits):  # the new belts would stand before it
        return None
    at = {(e.x, e.y): e for e in v.entities if e.role != "signpost"}
    rows: dict[int, str] = {}  # row -> what stands there in the new columns

    def take(y: int, what: str) -> bool:
        return rows.setdefault(y, what) == what

    for (x, y), here in ports.items():
        e = at.get((x, y))
        if x != 0 or e is None or e.direction != Direction21.EAST and e.name in BELT_OF:
            return None
        if len(here) == 1:
            side = {1: y - 1, 2: y + 1}.get(here[0].get("lane", 0), y)
            if not all(take(r, "one" if side == y else f"side {y}") for r in {y, side}):
                return None
        elif len(here) != 2 or {p.get("lane") for p in here} != {1, 2} or not all(take(r, f"two {y}") for r in (y - 1, y, y + 1)):
            return None
    down = max(0, -min(rows, default=0))
    # The label of a shared belt says what both make together: every entry gets its share of what the layout takes
    count: dict[str, int] = defaultdict(int)
    for here in ports.values():
        for p in here:
            count[p["name"]] += 1
    out: list[PlacedEntity] = []
    for e in v.entities:
        if e.role == "signpost" and any(abs(e.x - x) + abs(e.y - y) == 1 for x, y in ports) and e.icon_name in v.raw_inputs_per_sec:
            continue
        new = e.model_copy(update={"x": e.x + COLUMNS, "y": e.y + down})
        if (e.x, e.y) in ports and e.name != "display-panel":
            new.icon_name, new.flow_per_sec = None, None
        out.append(new)
    for (_, y), here in ports.items():
        e = at[0, y]
        y += down
        first = here[0]
        named = {"icon_name": first["name"], "icon_type": first["kind"], "flow_per_sec": first["flow"]}
        if first["kind"] == "fluid":
            pipe = {"name": "pipe-to-ground", "role": "pipe", "fluid_name": first["name"]}
            out.append(PlacedEntity(x=0, y=y, direction=Direction21.WEST, **pipe, **named))
            out.append(PlacedEntity(x=1, y=y, direction=Direction21.EAST, **pipe))
            continue
        belt = {"name": BELT_OF[e.name], "quality": e.quality, "role": e.role}
        if len(here) == 1 and "lane" not in first:
            out.append(PlacedEntity(x=0, y=y, direction=Direction21.EAST, **belt, **named))
            out.append(PlacedEntity(x=1, y=y, direction=Direction21.EAST, **belt))
            continue
        out.append(PlacedEntity(x=1, y=y, direction=Direction21.EAST, **belt))
        if len(here) == 1:
            out.append(PlacedEntity(x=0, y=y, direction=Direction21.EAST, **belt))
        for p in here:  # the left lane of a belt that runs east is the upper one
            side, into = (-1, Direction21.SOUTH) if p["lane"] == 1 else (1, Direction21.NORTH)
            out.append(PlacedEntity(x=0, y=y + side, direction=Direction21.EAST, icon_name=p["name"], flow_per_sec=round(v.raw_inputs_per_sec.get(p["name"], 0.0) / count[p["name"]], 5), **belt))
            out.append(PlacedEntity(x=1, y=y + side, direction=into, **belt))
    return v.model_copy(update={
        "variant_id": f"{v.variant_id} own entries", "entities": out,
        "tile_width": v.tile_width + COLUMNS, "tile_height": max(v.tile_height + down, max(rows) + 1 + down),
        "occupied_tiles": sum(e.width * e.height for e in out),
    })
