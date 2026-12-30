"""Fewer belts in and out (1.1.1).

A layout made of copies one above another (`modules.stack`, `cells.stacked_patterns`, puzzles of repeated cells) brings
every copy its own belts: four copies of a green circuit row want four iron belts at 16% each. A player brings one belt
per item and splits it. `merged` does the same to a finished layout:

* inputs: a trunk per item (or per full belt of it) runs down on the left. A splitter above each entry sends a share
  to the right; the trunk turns into the last entry. A branch that has to cross the trunks of other items goes under
  them in a tunnel, fed straight (a tunnel fed from the side would take one lane only). The trunks start in rows on top,
  entered from the left wall like every entry, the innermost trunk first so no header crosses a running trunk.
* outputs: when one item leaves through several exits, one more column on the right gathers them, the exits above a
  gathering row on one lane, those below on the other (as `modules._collect` does for stacks of modules).

`extra_belts` counts the belts beyond the ones the amounts need; `scoring` charges for them, so that a layout with a
trunk can win against copies with belts of their own.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import math

from bp_studio.catalog import BELTS, BeltSpec
from bp_studio.flow import check_flow
from bp_studio.models import BlueprintVariant, Direction21, PlacedEntity, StudioConfig
from bp_studio.oracle import LANES, _detect_io_ports
from bp_studio.pieces import tiles_of

FULL = 0.98  # share of a belt one trunk may carry
E, S, N = Direction21.EAST, Direction21.SOUTH, Direction21.NORTH
_SPEC = {name: b for b in BELTS.values() for name in (b.belt_name, b.underground_name, b.splitter_name)}


def _belt_of(v: BlueprintVariant) -> BeltSpec | None:
    """The belt the layout is made of: the fastest one on its entries and exits."""
    found = [_SPEC[e.name] for e in v.entities if e.role in ("in_belt", "out_belt") and e.name in _SPEC]
    return max(found, key=lambda b: b.items_per_sec) if found else None


def _ends(v: BlueprintVariant) -> list[tuple[str, bool, float, bool]]:
    """Every belt in or out: (item, is an entry, amount, on one lane only), from panels and from labelled belts."""
    out = []
    for e in v.entities:
        if not (e.icon_name and e.icon_type == "item" and e.flow_per_sec):
            continue
        if e.role == "signpost":
            out.append((e.icon_name, e.x < v.tile_width / 2, e.flow_per_sec, False))
        elif e.role in ("in_belt", "out_belt") and e.name != "display-panel":
            names = [n for n in e.icon_name.split(LANES) if n]
            if len(names) == 1:  # one thing; "|iron-plate" is iron on one lane
                out.append((names[0], e.role == "in_belt", e.flow_per_sec, LANES in e.icon_name))
    return out


def extra_belts(v: BlueprintVariant) -> int:
    """Belts in and out beyond what the amounts need: four iron belts at 16% count three.

    Also for stacks as if things lay singly: gathering two belts into one that could carry both made 196 tiles of 78."""
    belt = _belt_of(v)
    if belt is None:
        return 0
    sides: dict[tuple[str, bool], list[float]] = defaultdict(list)
    for item, entry, flow, one_lane in _ends(v):
        sides[item, entry].append(flow * (2 if one_lane else 1))  # one lane is half a belt
    return _extra_pairs(v, belt) + sum(max(0, len(f) - math.ceil(sum(f) / (belt.items_per_sec * FULL) - 1e-9)) for f in sides.values())


def _extra_pairs(v: BlueprintVariant, belt: BeltSpec) -> int:
    """The same for belts that bring two things, one on each lane: the fuller lane says how many are needed."""
    pairs: dict[frozenset[str], int] = defaultdict(int)
    for e in v.entities:
        names = [n for n in (e.icon_name or "").split(LANES) if n] if e.role == "in_belt" and e.flow_per_sec else []
        if len(set(names)) == 2:
            pairs[frozenset(names)] += 1
    seen = [n for p in pairs for n in p] + [i for i, entry, _, _ in _ends(v) if entry]
    lane = belt.items_per_sec / 2
    return sum(max(0, have - math.ceil(max(v.raw_inputs_per_sec.get(n, 0.0) for n in p) / lane - 1e-9))
               for p, have in pairs.items() if all(seen.count(n) == 1 and n in v.raw_inputs_per_sec for n in p))


@dataclass
class _Feed:
    item: str
    rows: list[int]  # entry rows, top to bottom
    rates: list[float]
    lane: int | None  # 1 or 2 when the entries take one lane only
    label: str | None  # how the entries were labelled on the belt itself ("|iron-plate"), None: by a panel


def _feeds(entries: list[dict], belt: BeltSpec, labels: dict[tuple[int, int], str], stacks: dict[str, int] = {}) -> list[_Feed] | None:
    """Entries of one item (and lane) on as few trunks as the amounts need, neighbours together."""
    by_item: dict[tuple[str, int | None], list[dict]] = defaultdict(list)
    for p in entries:
        by_item[p["name"], p.get("lane")].append(p)
    feeds = []
    for (item, lane), ps in by_item.items():
        ps.sort(key=lambda p: p["y"])
        label = labels.get((ps[0]["x"], ps[0]["y"]))
        cap = belt.items_per_sec * stacks.get(item, 1) * FULL / (2 if lane else 1)
        trunks = max(1, math.ceil(sum(p["flow"] for p in ps) / cap - 1e-9))
        share = sum(p["flow"] for p in ps) / trunks
        cur: list[dict] = []
        for p in ps:
            if cur and (sum(q["flow"] for q in cur) + p["flow"] > cap or sum(q["flow"] for q in cur) >= share - 1e-9):
                feeds.append(_Feed(item, [q["y"] for q in cur], [q["flow"] for q in cur], lane, label))
                cur = []
            cur.append(p)
        feeds.append(_Feed(item, [q["y"] for q in cur], [q["flow"] for q in cur], lane, label))
    if any(b - a < 2 for f in feeds for a, b in zip(f.rows, f.rows[1:])):
        return None  # a splitter needs the row above its entry
    return feeds


class _Grid:
    def __init__(self, entities: list[PlacedEntity]) -> None:
        self.entities = entities
        self.taken = {t for e in entities for t in tiles_of(e)}

    def put(self, e: PlacedEntity) -> bool:
        tiles = set(tiles_of(e))
        if tiles & self.taken:
            return False
        self.taken |= tiles
        self.entities.append(e)
        return True


def _unlabelled(e: PlacedEntity) -> PlacedEntity:
    return e.model_copy(update={"icon_name": None, "flow_per_sec": None})


def _inputs(v: BlueprintVariant, entries: list[dict], belt: BeltSpec) -> tuple[list[PlacedEntity], int, int, dict[str, list[tuple[int, int]]], dict[tuple[int, int], tuple[int, ...]]] | None:
    """The layout moved right and down, with trunks on the left. Returns entities, width, height, the new entries and their lanes."""
    entry_tiles = {(p["x"], p["y"]) for p in entries}
    labels = {(e.x, e.y): e.icon_name for e in v.entities if (e.x, e.y) in entry_tiles and e.icon_name and e.name != "display-panel"}
    feeds = _feeds(entries, belt, labels, v.stacks)
    if feeds is None:
        return None
    widths = [3] * (len(feeds) - 1) + [2]  # trunk, branch and the tunnel's entrance; the innermost needs no tunnel
    x0 = 1 + sum(widths)  # column 0 holds the headers' first tile
    step = 1 if all(f.label for f in feeds) else 2  # a panel needs a row of its own above its header
    height_top = step * len(feeds) + 1
    if len(feeds) > 1 and (x0 - 1) - 3 - 1 > belt.max_underground_gap:  # the outermost branch: tunnel from column 3 to the wall
        return None
    panels = {(e.x, e.y) for e in v.entities if e.role == "signpost" and (e.x == 0 and (e.x, e.y + 1) in entry_tiles or e.x == 1 and (0, e.y) in entry_tiles)}
    moved = [
        (_unlabelled(e) if (e.x, e.y) in labels else e).model_copy(update={"x": e.x + x0, "y": e.y + height_top})
        for e in v.entities if (e.x, e.y) not in panels
    ]
    g = _Grid(moved)
    belt_name, tunnel, splitter = belt.belt_name, belt.underground_name, belt.splitter_name
    new_entries: dict[str, list[tuple[int, int]]] = defaultdict(list)
    lanes: dict[tuple[int, int], tuple[int, ...]] = {}
    t = 1
    for k, (f, wide) in enumerate(zip(feeds, widths)):
        trunk, branch, spacer = t, t + 1, t + 2
        inner = k == len(feeds) - 1
        header = step * (len(feeds) - 1 - k) + step - 1  # the innermost trunk starts on top, so no header crosses a running trunk
        rows = [y + height_top for y in f.rows]
        total = round(sum(f.rates), 4)
        ok = True
        if f.label is None:
            ok = g.put(PlacedEntity(name="display-panel", x=0, y=header - 1, role="signpost", icon_name=f.item, flow_per_sec=total))
        for x in range(0, trunk):
            first = x == 0 and f.label is not None
            ok = ok and g.put(PlacedEntity(name=belt_name, x=x, y=header, direction=E, role="in_belt",
                                           icon_name=f.label if first else None, flow_per_sec=total if first else None))
        ok = ok and g.put(PlacedEntity(name=belt_name, x=trunk, y=header, direction=S, role="in_belt"))
        new_entries[f.item].append((0, header))
        lanes[0, header] = (f.lane - 1,) if f.lane else (0, 1)
        y = header + 1
        for n, row in enumerate(rows):
            last = n == len(rows) - 1
            stop = row if last else row - 1
            while ok and y < stop:
                ok = g.put(PlacedEntity(name=belt_name, x=trunk, y=y, direction=S, role="in_belt"))
                y += 1
            if not ok:
                return None
            if last:  # the trunk turns into its last entry
                ok = g.put(PlacedEntity(name=belt_name, x=trunk, y=row, direction=E, role="in_belt"))
            else:  # a splitter above the entry; its right half turns into it, the left one goes on down
                ok = g.put(PlacedEntity(name=splitter, x=trunk, y=row - 1, width=2, height=1, direction=S, role="in_belt"))
                ok = ok and g.put(PlacedEntity(name=belt_name, x=trunk, y=row, direction=S, role="in_belt"))
                y = row + 1
            ok = ok and g.put(PlacedEntity(name=belt_name, x=branch, y=row, direction=E, role="in_belt"))
            if not inner:  # under the trunks nearer the wall, fed straight so both lanes go through
                ok = ok and g.put(PlacedEntity(name=tunnel, x=spacer, y=row, direction=E, io_type="input", role="in_belt"))
                ok = ok and g.put(PlacedEntity(name=tunnel, x=x0 - 1, y=row, direction=E, io_type="output", role="in_belt"))
            if not ok:
                return None
        t += wide
    return g.entities, v.tile_width + x0, v.tile_height + height_top, dict(new_entries), lanes


def _outputs(entities: list[PlacedEntity], width: int, height: int, exits: list[dict], belt: BeltSpec, labelled: bool) -> tuple[list[PlacedEntity], int] | None:
    """One more column on the right that gathers the exits of the one product: those above the way out on one lane,
    those below on the other."""
    lane = belt.items_per_sec / 2 * FULL
    ex = sorted(exits, key=lambda p: p["y"])
    rows = [p["y"] for p in ex]
    exit_tiles = {(p["x"], p["y"]) for p in ex}
    near = {(p["x"] + dx, p["y"] + dy) for p in ex for dx, dy in ((0, -1), (0, 1), (-1, 0))}
    kept = [
        _unlabelled(e) if (e.x, e.y) in exit_tiles and e.name != "display-panel" else e
        for e in entities if not (e.role == "signpost" and (e.x, e.y) in near and e.icon_name == ex[0]["name"])
    ]
    g = _Grid(kept)
    x = width
    def meet_row(grp: list[int]) -> int | None:
        if len(grp) == 1:
            return rows[grp[0]]
        top, bottom = rows[grp[0]], rows[grp[-1]]
        flow = [ex[i]["flow"] for i in grp]
        best = None
        for y in range(top, bottom + 1):
            if (x - 1, y) in exit_tiles:
                continue
            above = sum(f for i, f in zip(grp, flow) if rows[i] < y)
            below = sum(f for i, f in zip(grp, flow) if rows[i] > y)
            if above <= lane and below <= lane and (best is None or abs(above - below) < best[0]):
                best = (abs(above - below), y)
        return best[1] if best is not None else None

    groups: list[list[int]] = []
    cur: list[int] = []
    for k in range(len(ex)):
        if cur and meet_row([*cur, k]) is None:
            groups.append(cur)
            cur = []
        cur.append(k)
    groups.append(cur)
    for grp in groups:
        top, bottom = rows[grp[0]], rows[grp[-1]]
        flow = [ex[i]["flow"] for i in grp]
        y_out = meet_row(grp)
        if y_out is None:
            return None
        if len(grp) == 1:
            if not g.put(PlacedEntity(name=belt.belt_name, x=x, y=y_out, direction=E, role="out_belt")):
                return None
        else:
            for y in range(top, bottom + 1):
                d = E if y == y_out else S if y < y_out else N
                if not g.put(PlacedEntity(name=belt.belt_name, x=x, y=y, direction=d, role="out_belt")):
                    return None
        total = round(sum(flow), 4)
        if labelled:
            out = next(e for e in g.entities if (e.x, e.y) == (x, y_out) and e.role == "out_belt")
            g.entities[g.entities.index(out)] = out.model_copy(update={"icon_name": ex[0]["name"], "flow_per_sec": total})
            continue
        spot = next((s for s in ((x - 1, y_out), (x, y_out - 1), (x, y_out + 1)) if s not in g.taken and 0 <= s[1] < height), None)
        if spot is None:
            return None
        g.put(PlacedEntity(name="display-panel", x=spot[0], y=spot[1], role="signpost", icon_name=ex[0]["name"], flow_per_sec=total))
    return g.entities, width + 1


def merged(v: BlueprintVariant, cfg: StudioConfig) -> BlueprintVariant | None:
    """`v` with one trunk per item where its copies had a belt each, or None when that does not fit or changes nothing."""
    belt = _belt_of(v)
    if belt is None or extra_belts(v) == 0:
        return None
    entries, exits = _detect_io_ports(v, cfg)
    at = {(e.x, e.y): e for e in v.entities}
    old_lanes = {(p["x"], p["y"]): (p["lane"] - 1,) if p.get("lane") else (0, 1) for p in entries}
    before = check_flow(v.entities, _by_item(entries), True, old_lanes)[0]
    movable = bool(entries) and all(
        p["kind"] == "item" and p["x"] == 0 and at.get((p["x"], p["y"])) is not None and at[p["x"], p["y"]].name == belt.belt_name
        and at[p["x"], p["y"]].direction == E and p.get("flow") for p in entries
    )  # pipes, entries from the top or belts with two things stay as they are
    built = _inputs(v, entries, belt) if movable else None
    if built is None:  # the exits alone may still be gathered
        entities, width, height, new_entries, lanes = list(v.entities), v.tile_width, v.tile_height, _by_item(entries), old_lanes
    else:
        entities, width, height, new_entries, lanes = built
    # A gathering column on the right would wall off what comes in there
    open_right = all(p["x"] < v.tile_width - 1 for p in entries)
    if open_right and len(exits) > 1 and len({p["name"] for p in exits}) == 1 and all(p["kind"] == "item" and p["x"] == v.tile_width - 1 for p in exits):
        labelled = all(at.get((p["x"], p["y"])) is not None and at[p["x"], p["y"]].icon_name for p in exits)
        shifted = [{**p, "x": width - 1, "y": p["y"] + height - v.tile_height, "flow": _exit_flow(v, p)} for p in exits]
        got = _outputs(entities, width, height, shifted, belt, labelled)
        if got is not None:
            entities, width = got
    w = v.model_copy(update={
        "entities": entities, "tile_width": width, "tile_height": height, "variant_id": f"{v.variant_id} merged",
        "occupied_tiles": sum(e.width * e.height for e in entities), "real_items_per_sec": None, "simulated_items_per_sec": None,
    })
    if check_flow(entities, new_entries, True, lanes)[0] < before - 1e-6 or extra_belts(w) >= extra_belts(v):
        return None
    return w


def _by_item(entries: list[dict]) -> dict[str, list[tuple[int, int]]]:
    out: dict[str, list[tuple[int, int]]] = defaultdict(list)
    for p in entries:
        out[p["name"]].append((p["x"], p["y"]))
    return dict(out)


def _exit_flow(v: BlueprintVariant, p: dict) -> float:
    """What leaves through one exit: its label, or the panel beside it."""
    on = next((e for e in v.entities if (e.x, e.y) == (p["x"], p["y"]) and e.icon_name and e.flow_per_sec and e.name != "display-panel"), None)
    if on is not None:
        return on.flow_per_sec or 0.0
    near = {(p["x"] + dx, p["y"] + dy) for dx, dy in ((0, -1), (0, 1), (-1, 0))}
    return next((e.flow_per_sec or 0.0 for e in v.entities if e.role == "signpost" and (e.x, e.y) in near and e.icon_name == p["name"]), 0.0)
