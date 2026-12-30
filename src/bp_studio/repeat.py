"""One piece to be placed again and again, side by side: everything fits together, and it is known how often.

The piece is cut out of a main bus (bus.py) with several copies of the factory. Every belt and pipe runs through it from
left to right and goes on in the next piece. One piece may take 20% of a belt: then five of them fit on it.
"""

from __future__ import annotations

import math

from bp_studio.bus import EAST, ENTRY, SOUTH, WEST, _build, _No, link_poles
from bp_studio.lane_entries import ready
from bp_studio.catalog import BELTS, PIPE_TUNNEL_REACH
from bp_studio.compact import BELT_OF
from bp_studio.flow import BELT_NAMES, SPLITTER_NAMES, UNDERGROUND_SPAN
from bp_studio.models import BlueprintVariant, PlacedEntity, Repeat, StudioConfig
from bp_studio.pieces import tiles_of

PIECES = 5  # so many are built to find the part that repeats
PIPELINE = 300  # longer ones need pumps
TESTED = 3  # pieces side by side in the test

Tile = tuple[int, int]


def _follow(at: dict[Tile, PlacedEntity], x: int, y: int, goal: int) -> bool:
    """Does what is on this belt or pipe get to column `goal` of the same row, never leaving the row?"""
    while x < goal:
        e = at.get((x, y))
        if e is None:
            return False
        step = 1
        if e.name in UNDERGROUND_SPAN or e.name in BELT_NAMES or e.name in SPLITTER_NAMES:
            if e.direction != EAST:
                return False
            if e.io_type == "input":
                step = next((k for k in range(1, UNDERGROUND_SPAN[e.name] + 1) if (o := at.get((x + k, y))) and o.name == e.name and o.direction == EAST), 0)
        elif e.name == "pipe-to-ground":
            if e.direction == WEST:
                step = next((k for k in range(1, PIPE_TUNNEL_REACH + 1) if (o := at.get((x + k, y))) and o.name == e.name and o.direction == EAST), 0)
            elif e.direction != EAST:
                return False
        elif e.name != "pipe":
            return False
        if not step:
            return False
        x += step
    return x == goal


def _plain(e: PlacedEntity | None) -> bool:
    return e is not None and (e.name == "pipe" or (e.name in BELT_NAMES and e.direction == EAST))


def _reachable(own: set[Tile], runs: dict[int, list[PlacedEntity]], places: dict[int, list[int]], pitch: int) -> dict[int, int] | None:
    """Cut every line where a straight belt can reach it from the outside on both ends: nothing of the piece may be in the way."""
    pick = dict.fromkeys(places, 0)
    while True:
        cut = {y: places[y][k] for y, k in pick.items()}
        taken = own | {t for y, run in runs.items() for e in run if cut[y] <= e.x < cut[y] + pitch for t in tiles_of(e)}
        left, right = min(x for x, _ in taken), max(x for x, _ in taken) + 1
        bad = [y for y, x in cut.items() if any((t, y) in taken for t in (*range(left, x), *range(x + pitch, right)))]
        if not bad:
            return cut
        for y in bad:
            pick[y] += 1
            if pick[y] == len(places[y]):
                return None


def repeatable(v: BlueprintVariant, cfg: StudioConfig) -> BlueprintVariant | None:
    """A piece made of this factory, or None when it has none: then its product is too much for one lane, or it has no plain exit."""
    counts: list[int] = []
    made = ready(v, cfg)
    if made is None:
        return None
    v = made
    try:
        bus = _build(v, PIECES, cfg, 1, 1e9, counts)
    except _No:
        return None
    signs = [e for e in bus.entities if e.role == "signpost"]
    entities = bus.entities
    at = {t: e for e in entities if e.role != "signpost" for t in tiles_of(e)}
    belt = BELTS[cfg.belt_tier].items_per_sec
    one, two = entities[counts[1] : counts[2]], entities[counts[2] : counts[3]]  # the third and the fourth factory
    pitch = min(e.x for e in two) - min(e.x for e in one)
    lines = entities[counts[PIECES - 1] : counts[PIECES + 1]]
    own = {t for e in one for t in tiles_of(e)}
    start = min(x for x, _ in own)

    runs: dict[int, list[PlacedEntity]] = {}
    places: dict[int, list[int]] = {}  # rows that run through, and where they could be cut
    for y in range(bus.tile_height):
        # Not behind the first branch of this factory, and not before the last branch of the one on its left
        first = min((e.x for e in one if e.name in SPLITTER_NAMES and e.y <= y < e.y2 and _follow(at, e.x, y, e.x + pitch)), default=start + pitch)
        # What this factory makes has to join its own piece of the row, not the one before
        joins = [x for x in range(start, start + pitch) if (e := at.get((x, y - 1))) and e.direction == SOUTH and e.io_type != "input" and e.name in BELT_OF]
        if joins and y > max(e.y for e in one):
            first = min(joins)
        if not any((x, y) in at and _follow(at, x, y, x + pitch) for x in range(max(0, first - pitch), first + 1)):
            continue
        # A tunnel is cut where nothing lies above it: it comes up for two tiles, one in each piece
        xs = [x for x in range(first, max(0, first - pitch), -1) if all(_plain(at.get(t)) for t in ((x, y), (x - 1, y))) or not {(x, y), (x - 1, y)} & set(at)]
        if xs:
            runs[y] = [e for e in lines if e.y == y]
            places[y] = sorted(xs, key=lambda x: abs(x - start))
    # Products on their way to the rows below
    one = [*one, *(e for e in entities[counts[PIECES] : counts[PIECES + 1]] if e.y not in runs and start <= e.x < start + pitch)]
    own |= {t for e in one for t in tiles_of(e)}
    into = sorted((s for s in signs if s.x < ENTRY), key=lambda s: s.y)
    out = sorted((s for s in signs if s.x >= ENTRY), key=lambda s: s.y)
    cut = _reachable(own, runs, places, pitch) if len(places) == len(into) + len(out) else None
    if cut is None:
        return None
    what = dict(zip(sorted(cut), [*into, *out]))  # the bus lies above the factories, what they make runs below them
    if any((s.icon_type == "fluid") != any("pipe" in e.name for e in runs[y] if cut[y] <= e.x < cut[y] + pitch) for y, s in what.items()):
        return None
    mine = [e for e in one if e.role != "signpost"]
    for y, run in runs.items():
        sign = what[y]
        if (cut[y], y) not in at:
            pipe = sign.icon_type == "fluid"
            mouth = run[0].model_copy(update={"name": "pipe-to-ground" if pipe else BELTS[cfg.belt_tier].underground_name, "io_type": None if pipe else "input", "direction": WEST if pipe else EAST, "x": cut[y]})
            run = [*run, mouth, mouth.model_copy(update={"x": cut[y] + pitch - 1, "io_type": None if pipe else "output", "direction": EAST})]
        for e in run:
            if cut[y] <= e.x < cut[y] + pitch:
                marked = e.x == cut[y] + (pitch - 1 if sign in out else 0)
                mine.append(e.model_copy(update={"icon_name": sign.icon_name, "icon_type": sign.icon_type, "flow_per_sec": round((sign.flow_per_sec or 0) / PIECES, 4)}) if marked else e)
    left, top = min(e.x for e in mine), min(e.y for e in mine)
    mine = [e.model_copy(update={"x": e.x - left, "y": e.y - top}) for e in mine]
    shares: dict[str, float] = {}
    most = 999
    for s in what.values():
        rate, name = (s.flow_per_sec or 0.0) / PIECES, s.icon_name or ""
        if s.icon_type == "fluid":
            most = min(most, PIPELINE // pitch)
            continue
        carries = belt / 2 if s in out else belt * v.stacks.get(name, 1)  # products join from one side, so they fill one lane
        shares[name] = round(max(shares.get(name, 0.0), rate / carries), 4)
        most = min(most, math.floor(carries / max(1e-9, rate) + 0.01))
    if most < 1:
        return None
    piece = v.model_copy(update={
        "entities": mine, "tile_width": pitch, "tile_height": max(e.y2 for e in mine), "variant_id": f"{v.variant_id} piece",
        "real_items_per_sec": None, "simulated_items_per_sec": None, "occupied_tiles": sum(e.width * e.height for e in mine), "repeat": Repeat(most=most, pitch=pitch, shares=shares),
    })
    return _wired(piece, cfg.pole_type)


def _wired(piece: BlueprintVariant, choice: str) -> BlueprintVariant | None:
    """Poles that join every piece with the next one."""
    assert piece.repeat
    pitch = piece.repeat.pitch
    for _ in range(8):
        row = side_by_side(piece, TESTED)
        before = len(row.entities)
        if not link_poles(row.entities, row.tile_width, row.tile_height, choice):
            return None
        if len(row.entities) == before:
            return piece
        taken = {(x % pitch, y) for e in piece.entities for x, y in tiles_of(e)}
        new = next((e for e in row.entities[before:] if (e.x % pitch, e.y) not in taken), None)
        if new is None:
            return None
        middle = min((new.x + k * pitch for k in range(-TESTED, TESTED)), key=lambda x: abs(2 * x - max(e.x2 for e in piece.entities)))
        if middle < 0:
            middle += pitch
        piece = piece.model_copy(update={"entities": [*piece.entities, new.model_copy(update={"x": middle})]})
    return None


def side_by_side(piece: BlueprintVariant, count: int) -> BlueprintVariant:
    """Several pieces in a row. The belts begin at the left wall and end at the right one, so that the row can be tested."""
    assert piece.repeat
    pitch = piece.repeat.pitch
    ends = [e for e in piece.entities if e.icon_name]
    products = {e.icon_name for e in ends} - set(piece.raw_inputs_per_sec)
    wide = max(e.x2 for e in piece.entities) + (count - 1) * pitch
    out = [e.model_copy(update={"x": e.x + k * pitch, "icon_name": None}) for k in range(count) for e in piece.entities]
    for e in ends:
        tiles = range(e.x + 1 + (count - 1) * pitch, wide) if e.icon_name in products else range(e.x)
        plain = e.model_copy(update={"name": "pipe" if e.icon_type == "fluid" else BELT_OF[e.name], "icon_name": None, "io_type": None, "direction": EAST})
        more = [plain.model_copy(update={"x": x}) for x in tiles]
        wall = wide - 1 if e.icon_name in products else 0
        for group in (more, out):
            for k, o in enumerate(group):
                if o.x == wall and o.y == e.y:
                    group[k] = o.model_copy(update={"icon_name": e.icon_name, "icon_type": e.icon_type})
        out += more
    return piece.model_copy(update={
        "entities": out, "tile_width": wide, "variant_id": f"{piece.variant_id} x{count}", "items_per_sec": piece.items_per_sec * count, "copies": count,
        "raw_inputs_per_sec": {k: r * count for k, r in piece.raw_inputs_per_sec.items()}, "repeat": None,
    })
