"""Modules side by side along a main bus, the way people build big factories.

Every ingredient comes in on the left and runs to the right in the middle. Modules stand above and below the bus, turned so
that their inputs face it. Products are collected on the outer edges and leave on the right.

The lines of the bus lie next to each other, one row each. Where a module takes something, a splitter reaches into the next
row and the branch dives under the rest of the bus; the neighbours go under that place themselves. Pipes always have a belt
or an empty row between them, so that two fluids never touch.

Everything comes in on the left, the short side. An ingredient of which modules take so much that a belt cannot feed both
sides of the bus gets lines for single entries. They lie on the outside of the bus, the one that ends first outermost, so
that no other line is in their way. No belt is ever planned for more than it carries.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import suppress
from dataclasses import dataclass
from functools import lru_cache
import math
from random import Random

import numpy as np

from bp_studio.assemble import link_pole
from bp_studio.catalog import BELTS, POLES, get_fluidbox_ports, stack_in
from bp_studio.flow import check_fluids, one_lane_entries
from bp_studio.layout import validate_factory_physical
from bp_studio.lane_entries import ready
from bp_studio.models import BlueprintVariant, Direction21, PlacedEntity, StudioConfig
from bp_studio.oracle import _detect_io_ports
from bp_studio.pieces import Piece, is_pipe, rotate, tiles_of

Tile = tuple[int, int]
NORTH, EAST, SOUTH, WEST = Direction21.NORTH, Direction21.EAST, Direction21.SOUTH, Direction21.WEST
PIPE_SPAN = 10  # from one end of a pipe tunnel to the other
NOBODY = -1  # "line" of a module that is not there
DEAD, LAST, ON = 0, 1, 2  # a line at one pair of modules: ended before, ends here, runs on
FULL = 0.97  # share of a belt that is planned for
LOOSE = 0.7  # when modules empty the two lanes of a belt unevenly
MAX_PIPE = 230  # a pipeline may be 320 tiles long with its branches; then a pump has to start a new one
PUMP_RATE = 1200.0
ORDERS = 6  # shuffles tried before an empty row is added
MAX_TRIES = 60  # orders of the lines, when none of them works
ENTRY = 3  # columns of an entry: tunnel in, panel, tunnel out
MAX_MARGIN = 5  # rows on each side of the bus for branches that have to step aside
SHIFTS = (0, 1, -1, 2, -2, 3, -3, 4, -4, 5, -5, 6, -6)


class _No(Exception):
    """This cannot be built."""


@dataclass(frozen=True)
class _Line:
    item: str  # "" = an empty row
    fluid: bool
    rate: float  # for one entry of a module
    single: bool = False  # it feeds one entry only and turns into its branch at the end


EMPTY = ("", _Line("", False, 0.0))


@dataclass(frozen=True)
class _Want:
    """A branch to one entry of a module."""

    line: int
    x: int
    up: bool
    item: str
    fluid: bool


@dataclass
class _Pattern:
    """The branches of one pair of modules."""

    margin: int
    parts: list[tuple[PlacedEntity, bool]]  # with "goes up"
    taps: list[tuple[int, int, bool]]  # line, column, goes up


def ways_along_bus(v: BlueprintVariant, copies: int, cfg: StudioConfig, full: float = FULL) -> list[BlueprintVariant]:
    """`copies` of a finished module around a main bus: on both sides of it and all on one side, the smallest factory first."""
    found = []
    made = ready(v, cfg)
    if made is None:
        return []
    v, narrow = made, narrow_entries(made, cfg)
    for sides in (2, 1) if copies > 1 else ():
        for tight in (True, False):
            with suppress(_No):
                found.append(_build(v, copies, cfg, sides, full, tight=tight, narrow=narrow))
    return sorted(found, key=lambda b: b.area)


def preview(v: BlueprintVariant, copies: int, cfg: StudioConfig) -> BlueprintVariant | None:
    """One way along the bus, to look at while the search goes on."""
    made, rows = ready(v, cfg), 2 * len(v.raw_inputs_per_sec) + 3

    def about(sides: int) -> int:
        return math.ceil(copies / sides) * (v.tile_height + 1) * (sides * (v.tile_width + 2) + rows)

    for sides in sorted((1, 2), key=about) if copies > 1 else ():
        with suppress(_No):
            return _build(made, copies, cfg, sides) if made else None
    return None


def along_bus(v: BlueprintVariant, copies: int, cfg: StudioConfig, full: float = FULL) -> BlueprintVariant | None:
    """The smallest factory along a main bus. None when the module does not fit to one."""
    return next(iter(ways_along_bus(v, copies, cfg, full)), None)


def narrow_entries(v: BlueprintVariant, cfg: StudioConfig) -> set[Tile]:
    """Entries of a module that take from one lane of their belt only."""
    entries: dict[str, list[Tile]] = {}
    for p in _detect_io_ports(v, cfg)[0]:
        if p["kind"] == "item":
            entries.setdefault(p["name"], []).append((p["x"], p["y"]))
    return one_lane_entries(v.entities, entries)


def _taken(v: BlueprintVariant, into: list[dict], i: int) -> float:  # type: ignore[type-arg]
    """What one entry takes in. The panels say how much, when an item comes in through several."""
    same = [p for p in into if p["name"] == into[i]["name"]]
    said = sum(p["flow"] for p in same)
    return v.raw_inputs_per_sec[into[i]["name"]] * (into[i]["flow"] / said if all(p["flow"] > 0 for p in same) else 1 / len(same))


def entries_of(v: BlueprintVariant) -> int:
    """In how many places something has to be brought in."""
    return sum(1 for e in v.entities if e.role == "signpost" and e.icon_name in v.raw_inputs_per_sec)


def _orders(lines: list[tuple[str, _Line]], empty_allowed: bool = True) -> Iterator[list[tuple[str, _Line]]]:
    """Ways to put the lines next to each other: as they are, shuffled, and with more and more empty rows between them."""
    shuffled = Random(1)
    for empty in range(len(lines) + 1 if empty_allowed else 1):
        for trial in range(ORDERS):
            mixed = list(lines)
            if trial:
                shuffled.shuffle(mixed)
            rows = _apart(mixed)
            for k in range(empty):
                rows.insert((k + 1) * len(rows) // (empty + 1) if trial % 2 else min(len(rows) - 1, 2 * k + 1), EMPTY)
            yield rows


def _apart(lines: list[tuple[str, _Line]]) -> list[tuple[str, _Line]]:
    """Pipes never next to each other: belts between them, or an empty row."""
    pipes, belts = [t for t in lines if t[1].fluid], [t for t in lines if not t[1].fluid]
    if len(pipes) < 2:
        return lines
    out: list[tuple[str, _Line]] = []
    between = [belts[k :: len(pipes) - 1] for k in range(len(pipes) - 1)]
    for k, p in enumerate(pipes):
        out.append(p)
        if k < len(between):
            out += between[k] or [EMPTY]
    return out


def _build(
    v: BlueprintVariant, copies: int, cfg: StudioConfig, sides: int = 2, full: float = FULL, parts: list[int] | None = None, tight: bool = False,
    narrow: set[Tile] = frozenset(),  # type: ignore[assignment]
) -> BlueprintVariant:
    """`parts` is filled with how many things there are after every pair of modules, after the lines of the bus, and after the exits.
    `tight`: the lines of the products lie next to each other. `narrow`: entries that use one lane of their belt only."""
    into, out = _detect_io_ports(v, cfg)
    at = {t: e for e in v.entities for t in tiles_of(e)}
    if not out or any(p["x"] != v.tile_width - 1 for p in out) or any(p["x"] != 0 for p in into) or {p["name"] for p in into} != set(v.raw_inputs_per_sec):
        raise _No
    if any(at[p["x"], p["y"]].direction != EAST for p in (*into, *out) if p["kind"] == "item"):
        raise _No
    # A module in one piece has its entries written on its belts and pipes. Inside the factory they are no entries any more:
    # the list of what comes in where named them, and the test in the game tried to feed every module there as well
    plain = Piece([e.model_copy(update={"icon_name": None, "flow_per_sec": None}) if e.icon_name else e for e in v.entities if e.role != "signpost"], v.tile_width, v.tile_height, [], [])
    below = rotate(plain)  # entries on top
    above = rotate(rotate(below))  # entries at the bottom
    size = v.tile_height
    pitch = size + int(_touching(below))
    belt = BELTS[cfg.belt_tier]
    columns = math.ceil(copies / sides)  # pairs of modules, one below and one above the bus
    half = sides == 2 and copies % 2 == 1  # the last pair has no module above

    # One line for every ingredient, more only when a belt cannot carry it
    ports = [p["name"] for p in into]
    fluid_of = {p["name"]: p["kind"] == "fluid" for p in into}
    taken = [_taken(v, into, i) for i in range(len(into))]  # by every entry of a module
    high = [1 if p["kind"] == "fluid" else stack_in(cfg, p["name"]) for p in into]
    # Splitters keep the lanes of a belt apart, so modules that use the same lane share half a belt
    load = [r / h * (2 if (p["x"], p["y"]) in narrow else 1) for r, h, p in zip(taken, high, into)]
    room = belt.items_per_sec * full
    groups: dict[str, tuple[str, list[tuple[int, int]], int]] = {}  # name -> item, entries (port, side), pairs of modules on one line
    for item in sorted(set(ports), key=lambda i: v.raw_inputs_per_sec[i]):
        mine = [i for i, name in enumerate(ports) if name == item]
        if fluid_of[item]:
            groups[item] = (item, [(i, s) for i in mine for s in range(sides)], columns)
            continue
        if any(taken[i] > belt.items_per_sec * high[i] * 1.005 for i in mine):
            raise _No  # no belt carries that much
        for ways in (
            [[(i, s) for i in mine for s in range(sides)]], [[(i, s) for s in range(sides)] for i in mine], [[(i, s)] for i in mine for s in range(sides)],
        ):
            per = min(columns, math.floor(room / max(1e-9, max(sum(load[i] for i, _ in way) for way in ways)) + 1e-6))
            if per >= 1 or len(ways[0]) == 1:
                break
        for n, entries in enumerate(ways):
            groups[f"{item}#{n}" if len(ways) > 1 else item] = (item, entries, max(1, per))

    shared: list[tuple[str, _Line]] = []
    outer: tuple[list[tuple[int, int, str, _Line]], ...] = ([], [])  # below and above the bus: where it ends, group, line
    for name, (item, entries, per) in groups.items():
        one_side = len({s for _, s in entries}) == 1 and sides == 2 or (sides == 1 and len(entries) == 1 and per < columns)
        there = columns - (half and {s for _, s in entries} == {1})  # pairs that have a module on this side
        for first in range(0, there, per):
            last = min(there, first + per) - 1
            line = _Line(item, fluid_of[item], sum(taken[i] for i, _ in entries) / len(entries), len(entries) == 1 and last == first)
            if one_side:
                i, s = entries[0]
                at_x = into[i]["y"] if s else size - 1 - into[i]["y"]
                outer[s].append((last, at_x, name, line))
            else:
                shared.append((name, line))

    def rows_of(names: list[str]) -> dict[str, list[int]]:
        """Line of every group at every pair of modules."""
        found: dict[str, list[int]] = {}
        for name, (_, entries, per) in groups.items():
            of = [k for k, n in enumerate(names) if n == name]
            if one_row_each[name]:  # the one that ends first is the outermost
                of.sort(key=lambda k: ends_at[k])
            there = columns - (half and {s for _, s in entries} == {1})
            found[name] = [of[c // per] if c < there else NOBODY for c in range(columns)]
        return found

    one_row_each = {name: any(o[2] == name for side in outer for o in side) for name in groups}
    ends_at: dict[int, int] = {}

    def branches(lines: list[_Line], serves: dict[str, list[int]]) -> list[_Pattern] | None:
        known: dict[tuple[object, ...], _Pattern] = {}
        last = [max((c for of in serves.values() for c in range(columns) if of[c] == k), default=-1) for k in range(len(lines))]
        mixed = any(t.single for t in lines) or len({tuple(of[c] for of in serves.values()) for c in range(columns)}) > 1
        found = []
        for c in range(columns):
            state = tuple((DEAD if last[k] < c else LAST if last[k] == c else ON) if mixed else ON for k in range(len(lines)))
            key = (tuple(of[c] for of in serves.values()), state)
            if key not in known:
                wants = []
                for name, (item, entries, _) in groups.items():
                    for i, s in entries:
                        if serves[name][c] != NOBODY:
                            wants.append(_Want(serves[name][c], into[i]["y"] if s else size - 1 - into[i]["y"], bool(s), item, fluid_of[item]))
                pattern = _branches(wants, lines, pitch, cfg, mixed, state)
                if pattern is None:
                    return None
                known[key] = pattern
            found.append(known[key])
        return found

    best = None
    tried = 0
    above_rows, below_rows = sorted(outer[1], key=lambda o: o[:2]), sorted(outer[0], key=lambda o: o[:2], reverse=True)
    for middle in _orders(shared, empty_allowed=not (above_rows or below_rows) or len(shared) < 8):
        tried += 1
        size_now = len(above_rows) + len(middle) + len(below_rows)
        if best and (size_now >= best[0] or tried > ORDERS * 3):
            break
        if tried > MAX_TRIES:
            break
        named = [(o[2], o[3]) for o in above_rows] + middle + [(o[2], o[3]) for o in below_rows]
        ends_at = {k: o[0] for k, o in [*enumerate(above_rows), *((len(above_rows) + len(middle) + n, o) for n, o in enumerate(below_rows))]}
        serves = rows_of([n for n, _ in named])
        rows = [t for _, t in named]
        patterns = branches(rows, serves)
        if patterns is not None:
            need = len(rows) + sides * max(p.margin for p in patterns)
            if best is None or need < best[0]:
                best = (need, rows, serves, patterns)
    if best is None:
        raise _No
    _, lines, serves, patterns = best
    count = len(lines)
    margin = max(p.margin for p in patterns)
    top, bottom = -2 - margin, count + 1 + margin  # first rows of the modules above and below the bus

    # Every line comes in on its own row: into a tunnel, under its panel, and out again. So the entries lie next to each other
    left = ENTRY + 2

    entities: list[PlacedEntity] = []
    taps: dict[int, list[int]] = {k: [] for k in range(count)}
    for c, pattern in enumerate(patterns):
        x0 = left + c * pitch
        alone = sides == 1 or (half and c == columns - 1)
        entities += [e.model_copy(update={"x": e.x + x0}) for e, up in pattern.parts if not (up and alone)]
        for k, x, up in pattern.taps:
            if not (up and alone):
                taps[k].append(x + x0)
        entities += _moved(below, x0, bottom)
        if not alone:
            entities += _moved(above, x0, top - v.tile_width + 1)
        for p in into:  # from the last row of the branches to the module
            for x, rows, way, up in (
                (x0 + size - 1 - p["y"], range(count + 1 + pattern.margin, bottom), SOUTH, False), (x0 + p["y"], range(top + 1, -1 - pattern.margin), NORTH, True),
            ):
                if not (up and alone):
                    entities += [_pipe(x, y, p["name"]) if p["kind"] == "fluid" else _belt(belt.belt_name, x, y, way) for y in rows]
        if parts is not None:
            parts.append(len(entities))
    blocked: dict[int, set[int]] = {k: set() for k in range(count)}
    own = {(x - 1, k) for k, xs in taps.items() for x in xs if not (lines[k].fluid or lines[k].single)}
    for e in entities:
        for x, y in tiles_of(e):
            if 0 <= y < count and (x, y) not in own:
                blocked[y].add(x)
    for k, line in enumerate(lines):
        if line.item:
            entities += _lay(k, line, taps[k], blocked[k], cfg)

    if parts is not None:
        parts.append(len(entities))
    made = [(p["name"], p["kind"] == "fluid", _rate_of(v, p["name"], out), p["y"]) for p in out]
    right = left + columns * pitch
    if tight and len(_lanes_of(made, full, columns, cfg)) < 2:
        raise _No  # one line: the same as without
    collect = _collect_tight if tight else _collect
    lanes, signs = collect(made, full, columns, columns - half if sides == 2 else 0, left, pitch, size, (bottom + v.tile_width, top - v.tile_width), right, count // 2, cfg)
    entities += lanes
    if parts is not None:
        parts.append(len(entities))
    signs += [(1, k, t.item, t.fluid, t.rate * len(taps[k])) for k, t in enumerate(lines) if t.item]
    if full < 1e6 and any(not fluid and rate > belt.items_per_sec * (stack_in(cfg, item) if x <= 1 else 1) * 1.005 for x, _, item, fluid, rate in signs):
        raise _No
    for x, y, item, fluid, rate in signs:
        taken = next((i for i, e in enumerate(entities) if (e.x, e.y) == (x, y)), None)
        if taken is not None:  # no room for a panel: the belt itself says what runs on it
            if x > 1:  # an exit: never the belt of the bus that happens to lie there
                taken = next((i for t in ((x, y), (x + 1, y)) for i, e in enumerate(entities) if (e.x, e.y) == t and (
                    e.name == "pipe" and e.fluid_name == item if fluid else e.role == "out_belt")), None)
                if taken is None:
                    raise _No
            entities[taken] = entities[taken].model_copy(update={"icon_name": item, "icon_type": "fluid" if fluid else "item", "flow_per_sec": round(rate, 4)})
            continue
        entities.append(PlacedEntity(name="display-panel", x=x, y=y, role="signpost", icon_name=item, icon_type="fluid" if fluid else "item", flow_per_sec=round(rate, 4)))

    up = min(e.y for e in entities)
    entities = [e.model_copy(update={"y": e.y - up}) for e in entities]
    tiles = [t for e in entities for t in tiles_of(e)]
    if len(tiles) != len(set(tiles)):
        raise _No
    width, height = max(e.x2 for e in entities), max(e.y2 for e in entities)
    _power_pumps(entities, width, height, cfg.pole_type)
    if not link_poles(entities, width, height, cfg.pole_type):
        raise _No
    if not validate_factory_physical(entities)[0] or check_fluids(entities):
        raise _No
    from bp_studio.modules import stack  # it describes the machines of all copies

    whole = stack(v, copies)
    return whole.model_copy(
        update={
            "entities": entities, "tile_width": width, "tile_height": height, "occupied_tiles": sum(e.width * e.height for e in entities),
            "variant_id": f"{v.variant_id} bus", "stages": [s.model_copy(update={"stage_height": height, "stage_width": width}) for s in whole.stages],
        }
    )


def _rate_of(v: BlueprintVariant, item: str, out: list[dict]) -> float:  # type: ignore[type-arg]
    """What leaves one module through one of its exits for this item."""
    rate = v.byproducts_per_sec.get(item, v.items_per_sec)
    return rate / sum(p["name"] == item for p in out)


def _touching(p: Piece) -> bool:
    """Pipes of two neighbours would join."""
    xs = [e.x for e in p.entities if is_pipe(e)]
    for e in p.entities:
        if e.recipe:
            xs += [x for kind in ("input", "output") for x, _, _ in get_fluidbox_ports(e.name, e.x, e.y, e.direction.value, kind)]
    return any(x <= 0 for x in xs) and any(x >= p.width - 1 for x in xs)


def _moved(p: Piece, dx: int, dy: int) -> list[PlacedEntity]:
    return [e.model_copy(update={"x": e.x + dx, "y": e.y + dy}) for e in p.entities]


def _belt(name: str, x: int, y: int, way: Direction21, role: str = "in_belt") -> PlacedEntity:
    return PlacedEntity(name=name, x=x, y=y, direction=way, role=role)


def _pipe(x: int, y: int, fluid: str) -> PlacedEntity:
    return PlacedEntity(name="pipe", x=x, y=y, role="pipe", fluid_name=fluid)


def _tunnel(item: str, fluid: bool, a: Tile, b: Tile, way: Direction21, cfg: StudioConfig, role: str = "in_belt") -> list[PlacedEntity]:
    """Both ends of a tunnel from `a` to `b`."""
    if fluid:
        back = Direction21((way.value + 8) % 16)
        return [PlacedEntity(name="pipe-to-ground", x=x, y=y, direction=d, role="pipe", fluid_name=item) for (x, y), d in ((a, back), (b, way))]
    name = BELTS[cfg.belt_tier].underground_name
    return [
        PlacedEntity(name=name, x=x, y=y, direction=way, io_type=io, role=role)  # type: ignore[arg-type]
        for (x, y), io in ((a, "input"), (b, "output"))
    ]


def _branches(wants: list[_Want], lines: list[_Line], pitch: int, cfg: StudioConfig, mixed: bool, state: tuple[int, ...]) -> _Pattern | None:
    """All branches of one pair of modules, with as few rows beyond the bus as possible.

    `mixed`: other pairs are wired in another way, so every line has to be on the surface where two pairs meet. `state`: DEAD,
    LAST or ON for every line.
    """
    count = len(lines)
    for margin in range(MAX_MARGIN + 1):
        taken: set[Tile] = set()
        under: set[tuple[int, int, bool]] = set()  # tiles that a branch passes below: two tunnels of one kind must not overlap
        blocked: dict[int, set[int]] = {k: set() for k in range(count)}
        splits: dict[int, set[int]] = {k: set() for k in range(count)}
        out = _Pattern(margin, [], [])

        def runs(k: int, now: set[int], cuts: set[int]) -> bool:
            """Can line `k` still get past everything, or to its end?"""
            if not lines[k].item or state[k] == DEAD:
                return True
            if mixed and (0 in now or (state[k] == ON and pitch - 1 in now)):
                return False
            if state[k] == ON:
                return _passes(frozenset(now), frozenset(cuts), pitch, lines[k].fluid, cfg.belt_tier)
            end = max(cuts, default=0)
            return end == 0 or _route({b for b in now if b <= end}, cuts, -1, end, PIPE_SPAN if lines[k].fluid else BELTS[cfg.belt_tier].max_underground_gap + 1) is not None

        ends = {(w.x, -2 - k if w.up else count + 1 + k): w for w in wants for k in range(margin)}  # nothing else may stand there
        crowd = {w: min((abs(w.x - o.x) for o in wants if o is not w and o.up == w.up), default=99) for w in wants}
        for w in sorted(wants, key=lambda w: (crowd[w], w.up, w.x)):
            for shift, jog in ((s, j) for s in SHIFTS for j in range(margin if s else 1)):
                x = w.x + shift
                if not 1 <= x < pitch:
                    continue
                way = _one_branch(w, x, jog, margin, count, cfg, lines[w.line].single)
                if way is None:
                    continue
                tiles = {t for e in way for t in tiles_of(e)}
                ends_of = [e for e in way if e.io_type or e.name == "pipe-to-ground"]
                below = {(x, y, w.fluid) for a, b in zip(ends_of[::2], ends_of[1::2]) for y in range(min(a.y, b.y), max(a.y, b.y) + 1)}
                if below & under or tiles & taken or any(ends.get(t, w) is not w for t in tiles):
                    continue
                if w.fluid and any((e.x + dx, e.y + dy) in taken for e in way if e.name == "pipe" for dx, dy in ((0, 1), (1, 0), (0, -1), (-1, 0))):
                    continue
                # Every line must still get past all the places where others are tapped
                now = {k: set(b) for k, b in blocked.items()}
                cuts = {k: set(b) for k, b in splits.items()}
                for tx, ty in tiles:
                    if 0 <= ty < count and not (ty == w.line and tx == x - 1):
                        now[ty].add(tx)
                cuts[w.line].add(x if w.fluid else x - 1)
                if not all(runs(k, now[k], cuts[k]) for k in range(count) if now[k] != blocked[k] or cuts[k] != splits[k]):
                    continue
                taken |= tiles
                under |= below
                taken.add((x if w.fluid else x - 1, w.line))
                blocked, splits = now, cuts
                out.parts += [(e, w.up) for e in way]
                out.taps.append((w.line, x, w.up))
                break
            else:
                break
        else:
            return out
    return None


def _one_branch(w: _Want, x: int, jog: int, margin: int, count: int, cfg: StudioConfig, single: bool = False) -> list[PlacedEntity] | None:
    """From the line at column `x` to the entry at `w.x`. Upwards it is the mirror image of the way down."""
    line = count - 1 - w.line if w.up else w.line
    way = NORTH if w.up else SOUTH
    belt = BELTS[cfg.belt_tier]
    out: list[PlacedEntity] = []

    def row(r: int) -> int:
        return count - 1 - r if w.up else r

    def plain(px: int, r: int, d: Direction21) -> PlacedEntity:
        return _pipe(px, row(r), w.item) if w.fluid else _belt(belt.belt_name, px, row(r), d)

    r = line + 1
    if not w.fluid:
        if single:  # nobody else needs the line: it turns
            out.append(plain(x, line, way))
        else:  # the second half of the splitter feeds the branch
            out.append(PlacedEntity(name=belt.splitter_name, x=x - 1, y=min(row(line), row(r)), height=2, direction=EAST, role="in_belt"))
        if r <= count:
            out.append(plain(x, r, way))
        r += 1
    span = PIPE_SPAN if w.fluid else belt.max_underground_gap + 1
    while r <= count:
        if r == count:
            out.append(plain(x, r, way))
            break
        end = min(count, r + span)
        if end == count - 1:
            end -= 1  # two rows are needed to come up and go down again
        if end <= r:
            return None
        out += _tunnel(w.item, w.fluid, (x, row(r)), (x, row(end)), way, cfg)
        r = end + 1
    for k in range(margin):
        here = count + 1 + k
        if x == w.x or k < jog:
            out.append(plain(x, here, way))
        elif k == jog:
            step = 1 if w.x > x else -1
            out += [plain(px, here, EAST if step > 0 else WEST) for px in range(x, w.x, step)]
            out.append(plain(w.x, here, way))
        else:
            out.append(plain(w.x, here, way))
    return None if x != w.x and jog >= margin else out


@lru_cache(maxsize=20_000)
def _passes(blocked: frozenset[int], cuts: frozenset[int], pitch: int, fluid: bool, tier: str) -> bool:
    """Can a line run on through many pairs of modules like this one?"""
    far = 3 * pitch
    return _route(
        {b + k * pitch for b in blocked for k in range(3)}, {c + k * pitch for c in cuts for k in range(3)}, -2, far, PIPE_SPAN if fluid else BELTS[tier].max_underground_gap + 1
    ) is not None


def _route(blocked: set[int], cuts: set[int], a: int, b: int, span: int, pipe: bool = False) -> list[tuple[int, int]] | None:
    """From column `a` to `b` along one row: steps (x, x) on the surface and tunnels (from, to). Cuts must stay on the surface.

    A belt stays on the surface unless something is in its way. A pipe takes as few things as possible: a tunnel is two of them,
    however long it is, so either few long tunnels or plain pipes come out, never many short ones.
    """
    if a in blocked or b in blocked or blocked & cuts:
        return None
    # (column, reached by tunnel) -> cost and the state before. The end of one tunnel cannot be the start of the next one.
    best: dict[tuple[int, bool], tuple[int, tuple[int, bool]]] = {(a, False): (0, (a, False))}

    def offer(state: tuple[int, bool], cost: int, before: tuple[int, bool]) -> None:
        if state not in best or cost < best[state][0]:
            best[state] = (cost, before)

    for x in range(a, b):
        for by_tunnel in (False, True):
            here = (x, by_tunnel)
            if here not in best:
                continue
            cost = best[here][0]
            if x + 1 not in blocked:
                offer((x + 1, False), cost + 1, here)
            if by_tunnel or x in cuts or x == a:
                continue
            for n in range(x + 2, min(b - 1, x + span) + 1):
                if n - 1 in cuts:
                    break
                if n not in blocked and n not in cuts:
                    offer((n, True), cost + (2 if pipe else n - x + 3), here)
    state = (b, False)
    if state not in best:
        return None
    steps = []
    while state != (a, False):
        before = best[state][1]
        steps.append((before[0], state[0]) if state[1] else (state[0], state[0]))
        state = before
    return [(a, a), *reversed(steps)]


def _lay(k: int, line: _Line, taps: list[int], blocked: set[int], cfg: StudioConfig) -> list[PlacedEntity]:
    """A line of the bus from the left edge, under its panel, to its last branch."""
    belt = BELTS[cfg.belt_tier]

    def plain(x: int, y: int, way: Direction21) -> PlacedEntity:
        return _pipe(x, y, line.item) if line.fluid else _belt(belt.belt_name, x, y, way)

    out = _tunnel(line.item, line.fluid, (0, k), (ENTRY - 1, k), EAST, cfg)
    cuts = set(taps) if line.fluid else {x - 1 for x in taps}
    pumps: set[int] = set()
    if line.fluid:
        begin = 0
        while max(cuts) - begin > MAX_PIPE:
            room = [x for x in range(begin + MAX_PIPE, begin + MAX_PIPE // 2, -1) if not {x - 1, x, x + 1, x + 2} & (blocked | cuts)]
            if not room or line.rate * sum(t > room[0] for t in taps) > PUMP_RATE:
                raise _No
            begin = room[0]
            pumps.add(begin)
    surface = cuts | pumps | {x + 1 for x in pumps}
    way = _route(blocked, surface, ENTRY, max(cuts), PIPE_SPAN if line.fluid else belt.max_underground_gap + 1, line.fluid)
    if way is None:
        raise _No
    for a, b in way:
        if a != b:
            if not line.fluid:  # its ends are belts in the route already
                out = [e for e in out if not (e.x == a and e.y == k and e.name == belt.belt_name)]
            else:
                out = [e for e in out if not (e.x == a and e.y == k and e.name == "pipe")]
            out += _tunnel(line.item, line.fluid, (a, k), (b, k), EAST, cfg)
        elif a in pumps:
            out.append(PlacedEntity(name="pump", x=a, y=k, width=2, direction=EAST, role="pump", fluid_name=line.item))
        elif a - 1 in pumps or (a in cuts and not line.fluid and not line.single):
            continue  # second half of a pump; splitters belong to the branches
        else:
            out.append(plain(a, k, EAST))
    return out


Made = list[tuple[str, bool, float, int]]
Signs = list[tuple[int, int, str, bool, float]]


def _lanes_of(made: Made, full: float, lower: int, cfg: StudioConfig) -> list[tuple[str, bool, range, float]]:
    """Lines for the products: item, is a fluid, pairs of modules on it, rate of one module."""
    lanes = []
    for item in dict.fromkeys(m[0] for m in made):
        fluid = next(m[1] for m in made if m[0] == item)
        rate = sum(m[2] for m in made if m[0] == item)
        per = lower if fluid else math.floor(BELTS[cfg.belt_tier].items_per_sec / 2 * full * 1.03 / max(1e-9, rate) + 1e-6)
        if per < 1:
            raise _No
        size = math.ceil(lower / math.ceil(lower / per))
        lanes += [(item, fluid, range(a, min(lower, a + size)), rate) for a in range(0, lower, size)]
    return lanes


def _collect_tight(
    made: Made, full: float, lower: int, upper: int, left: int, pitch: int, size: int, edges: tuple[int, int], right: int, middle: int, cfg: StudioConfig,
) -> tuple[list[PlacedEntity], Signs]:
    """Like `_collect`, with the lines of the products next to each other. Only for belts.

    The first line starts in the row where the modules end. Where a product of a line further out leaves a module, it runs
    straight to its line, and the lines in between dive under it. On the right the same way: a line dives under the exits of
    the ones further in.
    """
    belt = BELTS[cfg.belt_tier]
    # Of one product, the line that starts last lies innermost: then no other one has to pass it
    order = {m[0]: k for k, m in enumerate(made)}
    lanes = sorted(_lanes_of(made, full, lower, cfg), key=lambda lane: (order[lane[0]], -lane[2].start))
    n, span = len(lanes), belt.max_underground_gap + 1
    if any(lane[1] for lane in lanes):
        raise _No
    out: list[PlacedEntity] = []
    signs: Signs = []

    def plain(x: int, y: int, way: Direction21) -> PlacedEntity:
        return _belt(belt.belt_name, x, y, way, "out_belt")

    def outlets(item: str, pairs: range, modules: int, sign: int) -> list[int]:
        return [left + c * pitch + (size - 1 - m[3] if sign > 0 else m[3]) for c in pairs if c < modules for m in made if m[0] == item]

    exits = [middle + 2 * k - (n - 1) + 1 for k in range(n)] if upper else [edges[0] + k for k in range(n)]
    wall = right + n if upper else right
    for k, (item, _, pairs, rate) in enumerate(lanes):
        column = right + k if upper else right
        for edge, modules, sign in ((edges[0], lower, 1), (edges[1], upper, -1)):
            xs = outlets(item, pairs, modules, sign)
            if not xs:
                continue
            row = edge + sign * k
            away, home = (SOUTH, NORTH) if sign > 0 else (NORTH, SOUTH)
            out += [plain(x, edge + sign * j, away) for x in xs for j in range(k)]
            over = sorted(x for other in lanes[k + 1:] for x in outlets(other[0], other[2], modules, sign) if min(xs) < x < column)
            x = min(xs)
            while x < column:
                if x + 1 not in over:
                    out.append(plain(x, row, EAST))
                    x += 1
                    continue
                end = x + 2
                while end in over:
                    end += 1
                if x in xs or end in xs or end >= column or end - x > span:
                    raise _No  # a belt can be joined from the side, the end of a tunnel not
                out += _tunnel(item, False, (x, row), (end, row), EAST, cfg, "out_belt")
                x = end + 1
            if not upper:
                continue
            passed = [y for y in exits[:k] if (row - y) * sign > 0 and (y - exits[k]) * sign > 0]
            y = row
            while y != exits[k]:
                if passed and y - sign == (max(passed) if sign > 0 else min(passed)):
                    end = (min(passed) if sign > 0 else max(passed)) - sign
                    if y == row or end == exits[k] or abs(end - y) > span:
                        raise _No
                    out += _tunnel(item, False, (column, y), (column, end), home, cfg, "out_belt")
                    y, passed = end - sign, []
                    continue
                out.append(plain(column, y, home))
                y -= sign
        out += [plain(x, exits[k], EAST) for x in range(column, wall + 1)]
        fed = sum(len([c for c in pairs if c < modules]) for modules in (lower, upper))
        signs.append((wall, exits[k] - 1 if upper or k == 0 else exits[k], item, False, rate * fed))
    return out, signs


def _collect(
    made: list[tuple[str, bool, float, int]], full: float, lower: int, upper: int, left: int, pitch: int, size: int, edges: tuple[int, int], right: int, middle: int, cfg: StudioConfig,
) -> tuple[list[PlacedEntity], list[tuple[int, int, str, bool, float]]]:
    """Bring everything the modules make to the right edge. `made`: item, is a fluid, rate, and row of every exit of a module.

    Lines along the outer edges, one for every item, more when one lane cannot carry it. The ones from above and from below
    meet on the right, each on its own lane.
    """
    belt = BELTS[cfg.belt_tier]
    lanes = _lanes_of(made, full, lower, cfg)
    n = len(lanes)
    beside = not upper  # nothing comes from the other side of the bus: every line leaves where it runs
    # the tunnels under the lines nearer to the modules
    if 2 * (n - 1) > belt.max_underground_gap + 1 or any(fluid and 2 * k > PIPE_SPAN for k, (_, fluid, _, _) in enumerate(lanes)):
        raise _No
    wall = right if n == 1 or beside else right + 2 * n - 1
    out: list[PlacedEntity] = []
    signs: list[tuple[int, int, str, bool, float]] = []

    def plain(x: int, y: int, way: Direction21, item: str, fluid: bool) -> PlacedEntity:
        return _pipe(x, y, item) if fluid else _belt(belt.belt_name, x, y, way, "out_belt")

    for k, (item, fluid, pairs, rate) in enumerate(lanes):
        column, exit_y = right + 2 * k, middle + 2 * k - (n - 1) + 1
        if beside:
            column, exit_y = right, edges[0] + (0 if n == 1 else 2 * k + 1)
        fed = 0
        for edge, modules, sign in ((edges[0], lower, 1), (edges[1], upper, -1)):
            mine = [c for c in pairs if c < modules]
            if not mine:
                continue
            fed += len(mine)
            away, home = (SOUTH, NORTH) if sign > 0 else (NORTH, SOUTH)
            row = edge + sign * (0 if n == 1 else 2 * k + 1)
            xs = [left + c * pitch + (size - 1 - m[3] if sign > 0 else m[3]) for c in mine for m in made if m[0] == item]
            for x in xs if n > 1 else ():
                if k == 0:
                    out.append(plain(x, edge, away, item, fluid))
                else:
                    out += _tunnel(item, fluid, (x, edge), (x, edge + sign * 2 * k), away, cfg, "out_belt")
            out += [plain(x, row, EAST, item, fluid) for x in range(min(xs), column)]
            out += [plain(column, y, home, item, fluid) for y in range(row, exit_y, -sign)]
        out.append(plain(column, exit_y, EAST, item, fluid))
        if beside:
            signs.append((right, exit_y - 1, item, fluid, rate * fed))
            continue
        if column + 1 < wall - 1:
            if wall - 1 - column > (PIPE_SPAN if fluid else belt.max_underground_gap + 1):
                raise _No
            out += _tunnel(item, fluid, (column + 1, exit_y), (wall, exit_y), EAST, cfg, "out_belt")
        elif n > 1:
            out.append(plain(wall, exit_y, EAST, item, fluid))
        signs.append((wall if n > 1 else wall - 1, exit_y - 1 if n > 1 else exit_y, item, fluid, rate * fed))
    return out, signs


def _power_pumps(entities: list[PlacedEntity], width: int, height: int, choice: str) -> None:
    pole = link_pole(entities, choice)
    margin = (pole.supply_area_size - pole.width) // 2
    taken = {t for e in entities for t in tiles_of(e)}
    for p in [e for e in entities if e.name == "pump"]:
        spot = next(
            (
                (x, y) for dy in (1, -1, 2, -2, 3, -3) for dx in (0, 1, -1, 2, -2, 3, -3, 4) for x, y in [(p.x + dx, p.y + dy)]
                if 0 <= x <= width - pole.width and 0 <= y <= height - pole.height
                and x - margin < p.x2 and x + pole.width + margin > p.x and y - margin < p.y2 and y + pole.height + margin > p.y
                and not any((x + i, y + j) in taken for i in range(pole.width) for j in range(pole.height))
            ),
            None,
        )
        if spot is None:
            raise _No
        taken.update((spot[0] + i, spot[1] + j) for i in range(pole.width) for j in range(pole.height))
        entities.append(PlacedEntity(name=pole.name, x=spot[0], y=spot[1], width=pole.width, height=pole.height, role="pole"))


def link_poles(entities: list[PlacedEntity], width: int, height: int, choice: str | None = None) -> bool:
    """Join separate power grids with extra poles. Made for factories with hundreds of poles."""
    taken = np.zeros((width, height), dtype=bool)
    for e in entities:
        taken[e.x : e.x2, e.y : e.y2] = True
    link = link_pole(entities, choice)
    room = ~taken
    if link.width == 2:  # top left corners of free 2x2 squares
        room = room[:-1, :-1] & room[1:, :-1] & room[:-1, 1:] & room[1:, 1:]
    free = np.argwhere(room)
    mid = link.width / 2
    poles = [(e.x + e.width / 2, e.y + e.height / 2, POLES[e.name].wire_reach) for e in entities if e.role == "pole"]
    if not poles:
        return False
    far = np.array([np.hypot(free[:, 0] + mid - px, free[:, 1] + mid - py) for px, py, _ in poles], dtype=np.float32)
    reach = [min(r, link.wire_reach) for _, _, r in poles]
    for _ in range(300):
        p = np.array(poles)
        near = np.hypot(p[:, None, 0] - p[None, :, 0], p[:, None, 1] - p[None, :, 1]) <= np.minimum(p[:, None, 2], p[None, :, 2])
        group = np.full(len(poles), -1)
        count = 0
        for i in range(len(poles)):
            if group[i] >= 0:
                continue
            todo = [i]
            group[i] = count
            while todo:
                for j in np.flatnonzero(near[todo.pop()] & (group < 0)):
                    group[j] = count
                    todo.append(int(j))
            count += 1
        if count == 1:
            return True
        # For the smallest grid: a place in reach of it that is nearest to any other
        mine = group == np.argmin(np.bincount(group))
        ok = (far[mine] <= np.array(reach)[mine][:, None]).any(axis=0)
        others = np.where(far[~mine] <= np.array(reach)[~mine][:, None], 0.0, far[~mine]).min(axis=0)
        if not ok.any():
            return False
        best = int(np.argmin(np.where(ok, others, 1e9)))
        x, y = int(free[best][0]), int(free[best][1])
        entities.append(PlacedEntity(name=link.name, x=x, y=y, width=link.width, height=link.height, role="pole"))
        poles.append((x + mid, y + mid, link.wire_reach))
        reach.append(link.wire_reach)
        far = np.vstack([far, np.hypot(free[:, 0] - x, free[:, 1] - y)])
        far[:, (np.abs(free[:, 0] - x) < link.width) & (np.abs(free[:, 1] - y) < link.height)] = 1e6
    return False
