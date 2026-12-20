"""Cut off what leads nowhere: belts after the last machine that uses them, and pipes that join nothing new."""

from __future__ import annotations

from collections import defaultdict

from bp_studio.models import BlueprintVariant, PlacedEntity, StudioConfig
from bp_studio.oracle import _detect_io_ports
from bp_studio.pieces import SPLITTER_NAMES, Tile, _Network, is_belt, is_pipe, tiles_of


def trimmed(v: BlueprintVariant, cfg: StudioConfig) -> list[PlacedEntity]:
    """The things of this layout without dead ends."""
    ports = {(p["x"], p["y"]) for side in _detect_io_ports(v, cfg) for p in side}
    return _without_spare_pipes(_without_dead_belts(v.entities, ports), ports)


def _without_dead_belts(entities: list[PlacedEntity], ports: set[Tile]) -> list[PlacedEntity]:
    net = _Network(entities)
    belts = {t for t, e in net.at.items() if is_belt(e) and e.name not in SPLITTER_NAMES}
    gone: set[Tile] = set()
    while True:
        more = {t for t in belts - gone if t not in ports and t not in net.touched and all(n in gone for n in net.next[t])}
        if not more:
            break
        gone |= more
    return [e for e in entities if not is_belt(e) or (e.x, e.y) not in gone]


def _joined(entities: list[PlacedEntity], ports: set[Tile]) -> list[list[Tile]]:
    """Which connections of machines and entries hang on the same pipes."""
    net = _Network(entities)
    group: dict[Tile, int] = {}
    for t, e in net.at.items():
        if not is_pipe(e) or t in group:
            continue
        number, todo = len(group), [t]
        while todo:
            q = todo.pop()
            if q not in group:
                group[q] = number
                todo += net.pipe_links(q)
    found: dict[int, list[Tile]] = defaultdict(list)
    for t in sorted((net.machine_ports | ports) & set(group)):
        found[group[t]].append(t)
    return sorted(found.values())


def _without_spare_pipes(entities: list[PlacedEntity], ports: set[Tile]) -> list[PlacedEntity]:
    wanted = _joined(entities, ports)
    for e in [e for e in entities if e.name == "pipe" and not set(tiles_of(e)) & ports]:
        less = [o for o in entities if o is not e]
        if _joined(less, ports) == wanted:
            entities = less
    return entities


EAST, NORTH, SOUTH = 4, 0, 8


def without_wall_lanes(v: BlueprintVariant, cfg: StudioConfig) -> BlueprintVariant:
    """The same factory without the columns along its left and right walls that only carry entries and exits straight
    through, as people build small factories: their belts start right at the edge. Each entry and exit keeps its item,
    written on the belt or pipe at the new edge, and an icon panel where one still fits next to it."""
    while True:
        cut = _cut(v, cfg, left=True) or _cut(v, cfg, left=False)
        if cut is None:
            return v
        v = cut


def _cut(v: BlueprintVariant, cfg: StudioConfig, left: bool) -> BlueprintVariant | None:
    """The factory with one column less on this side, or None when the column holds anything but straight ends."""
    if v.tile_width <= 3:
        return None
    raw, outs = _detect_io_ports(v, cfg)
    col = 0 if left else v.tile_width - 1
    inner = 1 if left else v.tile_width - 2
    ends = {(p["x"], p["y"]): p for p in (raw if left else outs)}
    if not ends or any(p["x"] == col for p in (outs if left else raw)):
        return None
    at = {t: e for e in v.entities for t in tiles_of(e)}
    gone: list[PlacedEntity] = []
    moved: list[tuple[PlacedEntity, dict]] = []  # the thing at the new edge, and the end it now is
    for y in range(v.tile_height):
        e = at.get((col, y))
        if e is None:
            continue
        if e.name == "display-panel":
            gone.append(e)
            continue
        end = ends.get((col, y))
        nxt = at.get((inner, y))
        if end is None or nxt is None or e.width != 1 or e.height != 1:
            return None
        if is_belt(e):
            # A plain belt going straight east, fed or emptied only along its row
            if e.name in SPLITTER_NAMES or e.io_type or e.direction.value != EAST:
                return None
            if not is_belt(nxt):
                return None
            # The feeder of the test (and the belt of the player) keeps coming straight from the west
            if nxt.direction.value != EAST or (not left and nxt.io_type == "input"):
                return None
            for dy, into in ((-1, SOUTH), (1, NORTH)):
                o = at.get((col, y + dy))
                if o is not None and is_belt(o) and o.direction.value == into:
                    return None
        elif e.name == "pipe":
            if not is_pipe(nxt) or any(o is not None and is_pipe(o) for o in (at.get((col, y - 1)), at.get((col, y + 1)))):
                return None
            if nxt.name == "pipe-to-ground" and nxt.direction.value != (12 if left else EAST):
                return None
        else:
            return None
        gone.append(e)
        moved.append((nxt, end))
    if not moved:
        return None
    shift = 1 if left else 0
    keep = [o.model_copy(update={"x": o.x - shift}) for o in v.entities if all(o is not g for g in gone)]
    index = {id(o): k for k, o in enumerate(o for o in v.entities if all(o is not g for g in gone))}
    taken = {t for o in keep for t in tiles_of(o)}
    height = v.tile_height
    for nxt, end in moved:
        e = keep[index[id(nxt)]]
        e.icon_name, e.icon_type, e.flow_per_sec = end["name"], end["kind"], end.get("flow") or None
        # An icon panel right above an entry, or next to an exit, if there is room inside
        x = e.x
        spots = [(x, e.y - 1)] if left else [(x, e.y - 1), (x, e.y + 1)]
        spot = next((s for s in spots if s not in taken and 0 <= s[1] < height), None)
        if spot is not None:
            taken.add(spot)
            keep.append(PlacedEntity(name="display-panel", x=spot[0], y=spot[1], role="signpost", icon_name=end["name"], icon_type=end["kind"],
                                     flow_per_sec=end.get("flow") or None))
    out = v.model_copy(update={"entities": keep, "tile_width": v.tile_width - 1, "occupied_tiles": sum(o.width * o.height for o in keep)})
    # The cut must not lose an entry or exit
    raw2, outs2 = _detect_io_ports(out, cfg)
    if sorted(p["name"] for p in raw2) != sorted(p["name"] for p in raw) or sorted(p["name"] for p in outs2) != sorted(p["name"] for p in outs):
        return None
    return out
