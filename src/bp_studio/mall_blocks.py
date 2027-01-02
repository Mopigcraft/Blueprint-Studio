"""The mall in blocks, the way people build theirs (4.14.5).

Every block is 23 tiles high and works on its own, so blocks stand edge to edge in any order and the book has one page per
block that needs nothing from its neighbours. From north to south:

    y 0..2    the top bus: three belts going east (two items to a belt, a lane each)
    y 3       inserters of row A, splitters of the branches, poles
    y 4..6    machines, row A
    y 7       inserters
    y 8       inner belt 1: made parts (gears, pipes, ...) or plates, under chests and branches
    y 9       inserters
    y 10..12  machines, row B
    y 13      inserters
    y 14      inner belt 2
    y 15      inserters
    y 16..18  machines, row C
    y 19      inserters of row C, splitters of the branches
    y 20..22  the bottom bus: three belts going east

West to east a block is: a chest column, an inserter column, machines, then for every next column of machines a gap of
four tiles (inserter, a branch down from the top bus, a branch up from the bottom bus, inserter), and at the east end an
inserter column and a chest column again. Row A takes straight from the two lower belts of the top bus, row C from the two
upper belts of the bottom bus, row B from both inner belts; all of them from the branches on both sides. Row A puts its
product into a chest on inner belt 1, row C into one on inner belt 2 (the belt goes under the chest), row B into a chest
in the branch column east of it, or on an inner belt when the next column stands right beside it. A machine of row B may take straight from the chest of the machine above or below it:
helpers (cable for the lamp maker) and chains (the assembler 1 for the assembler 2) work that way.

Parts made in the mall (gears, pipes, engines, ...) come from a first block of their own that puts them on the inner belts.

Products that take lubricant (express belts, 4.14.8) stand in row B of a last block, turned so that their pipe connection
looks south: a pipe along y 13 (under everything in its way) brings lubricant from the east edge of the mall.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
import itertools
import math
from typing import Any

from bp_studio import words
from bp_studio.catalog import BELTS, MACHINES, PIPE_TUNNEL_REACH, RECIPES
from bp_studio.mall import (
    EAST,
    MAX_CHAIN,
    NORTH,
    NoPoles,
    PLATES,
    PRESETS,
    SOUTH,
    WEST,
    kept,
    MallRequest,
    Placed,
    Unit,
    _lane_count,
    _maker,
    _nice,
    _poles,
    _stack,
    _requests,
    _units,
    fluid_of as _fluid_name,
    problems,
    sources,
    uses,
)

HEIGHT = 23
ROW_Y = (4, 10, 16)  # top tile of machine rows A, B, C
# Three bus belts on each side; when more plates must come on a belt than their lanes hold, more belts grow outwards
# (T3 north of T0, B3 south of B2...), so no item chosen to come on a belt ends in a requester chest (4.14.9)
EXTRA_BUS = 6  # belts each side may grow by (4.14.10: 6, for a short time target)
BELT_Y = {**{f"T{3 + k}": -1 - k for k in reversed(range(EXTRA_BUS))}, "T0": 0, "T1": 1, "T2": 2, "I8": 8, "I14": 14,
          "B0": 20, "B1": 21, "B2": 22, **{f"B{3 + k}": 23 + k for k in range(EXTRA_BUS)}}
TOPS = tuple(b for b in BELT_Y if b[0] == "T")  # north to south
BOTTOMS = tuple(b for b in BELT_Y if b[0] == "B")  # north to south
# What a row takes without a branch: (belt, through the near tile or with a long inserter)
DIRECT = {0: (("T2", False), ("T1", True), ("I8", False)), 1: (("I8", False), ("I14", False)), 2: (("B0", False), ("B1", True), ("I14", False))}
# Made lanes: (belt, lane 0 = north / 1 = south, row of the machines that put items there). An inserter puts items on the
# far lane of a belt: from the north on the south lane, from the south on the north lane
MADE_LANES = (("I8", 1, 0), ("I14", 0, 2), ("I8", 0, 1), ("I14", 1, 1), ("T2", 0, 0), ("B0", 1, 2))
RAW_ORDER = ("T2", "B0", "T1", "B1", "I8", "I14", "T0", "B2")  # where plates go first: the belts most machines reach
THEMES = ("belts", "inserters", "power", "fluids", "production", "chests", "robots", "circuits", "military", "trains", "modules")
GAP = 4
EDGE = 2  # inserter column + chest column at each end of a block


class NoLayout(ValueError):
    """The blocks cannot hold this list (the old long strip still may)."""


@dataclass
class Lanes:
    close: bool = field(default=True, kw_only=True)  # columns may stand closer (SHIFTED, one-sided gaps, no empty edges)
    belts: dict[str, list[str]] = field(default_factory=dict)  # belt -> [north lane item, south lane item]
    made: dict[str, list[bool]] = field(default_factory=dict)

    def items(self, belt: str | None) -> frozenset[str]:
        return frozenset(i for i in self.belts.get(belt or "", ["", ""]) if i)

    def where(self, item: str) -> list[str]:
        return [b for b, lanes in self.belts.items() if item in lanes]


def _co(units: list[Unit], a: str, b: str) -> int:
    return sum(1 for u in units if a in u.lanes and b in u.lanes)


def assign_lanes(units: list[Unit], demand: dict[str, float], src: dict[str, str], req: MallRequest, together: bool = False) -> tuple[Lanes, list[str]]:
    """Plates on the bus, as many lanes as they are needed for (the most needed on both the top and the bottom bus, the
    innermost belts first, as people do: iron on the inner belt of each); made parts on the inner belts, the part most
    machines need (gears) on both. What finds no lane comes from requester chests.
    `together`: that part on both lanes of inner belt 1 instead (a list whose machines all take from it)."""
    lanes = Lanes({b: ["", ""] for b in BELT_Y}, {b: [False, False] for b in BELT_Y})
    lane = BELTS[req.belt].items_per_sec / 2.0
    needed = {i for u in units for i in u.lanes}
    left: list[str] = []
    # Made parts: inner belts only
    made = sorted((i for i in needed if src.get(i) == "made"), key=lambda i: (-demand.get(i, 0.0), i))
    deep = {i for i in made if any(src.get(n) == "made" for n, _a, _k in RECIPES[_maker(i, req.machine) or i].ingredients)}
    inner = [m for m in MADE_LANES if m[0] in ("I8", "I14")]
    outer = [m for m in MADE_LANES if m[0] not in ("I8", "I14")]
    simple = [i for i in made if i not in deep]
    order: list[tuple[str, tuple[str, int, int]]] = []
    if simple:
        spots = [m for m in inner if m[0] == "I8"] if together else inner[:2]
        order += [(simple[0], m) for m in spots]
        free = [m for m in inner if m not in spots]
        rest = simple[1:] + [i for i in made if i in deep]
    else:
        free = inner
        rest = list(made)
    for item in rest:
        pick = next((m for m in free if (m[2] == 1) == (item in deep)), free[0] if free else None)
        if pick is None and item not in deep and outer:
            pick = outer.pop(0)  # the outer made lanes: only parts made from plates (a row A or C head)
            order.append((item, pick))
            continue
        if pick is None:
            left.append(item)
            continue
        free.remove(pick)
        order.append((item, pick))
    for item, (b, k, _r) in order:
        lanes.belts[b][k] = item
        lanes.made[b][k] = True
    # Plates: lanes by demand, at least one; the two most needed at least one on each bus
    raw = sorted((i for i in needed if src.get(i) == "belt"), key=lambda i: (-demand.get(i, 0.0), i))
    tops = [(b, k) for b in ("T2", "T1", "T0") for k in (0, 1) if not lanes.belts[b][k]]
    bots = [(b, k) for b in ("B0", "B1", "B2") for k in (0, 1) if not lanes.belts[b][k]]
    spare_inner = [(m[0], m[1]) for m in free]
    room = len(tops) + len(bots)
    # Lanes each plate is wanted on: up to 4; with `bus_grow` (a short time target, 4.14.10) up to 8
    cap = 8 if req.bus_grow else 4
    want = {i: max(1, min(cap, math.ceil(demand.get(i, 0.0) / lane - 1e-9))) for i in raw}
    for i in raw[:2]:
        want[i] = max(2, want[i])
    # More plates than lanes even at one lane each (or, with `bus_grow`, fewer lanes than wanted): outer belts are
    # added, a pair at a time (north, then south)
    over = (sum(want.values()) if req.bus_grow else len(raw)) - room - len(spare_inner)
    for k in range(EXTRA_BUS):
        if over <= 0:
            break
        tops += [(f"T{3 + k}", 0), (f"T{3 + k}", 1)]
        over -= 2
        if over > 0:
            bots += [(f"B{3 + k}", 0), (f"B{3 + k}", 1)]
            over -= 2
    room = len(tops) + len(bots)
    while sum(want.values()) > room and any(v > 1 for v in want.values()):
        i = max((i for i in raw if want[i] > 1), key=lambda i: (want[i], -demand.get(i, 0.0)))
        want[i] -= 1
    for item in raw:
        n = want[item]
        up, down = (n + 1) // 2, n // 2
        if not tops and not bots and spare_inner:
            b, k = spare_inner.pop(0)
            lanes.belts[b][k] = item
            continue
        got = 0
        for side, k in ((tops, up), (bots, down)):
            for _n in range(k):
                pool = side or (bots if side is tops else tops)
                if not pool:
                    break
                b, ln = pool.pop(0)
                lanes.belts[b][ln] = item
                got += 1
        if not got:
            if spare_inner:
                b, k = spare_inner.pop(0)
                lanes.belts[b][k] = item
            else:
                left.append(item)
    return lanes, left


def slowdown(demand: dict[str, float], lanes: Lanes, req: MallRequest) -> float:
    """How much longer than planned empty chests take to fill: the busiest plate or part over what its lanes carry."""
    lane = BELTS[req.belt].items_per_sec / 2.0
    worst = 1.0
    for item, d in demand.items():
        n = sum(1 for b in lanes.belts for k in (0, 1) if lanes.belts[b][k] == item)
        if n:
            worst = max(worst, d / (n * lane))
    return worst


# ---------------------------------------------------------------- columns and blocks


@dataclass
class Column:
    rows: list[Unit | None] = field(default_factory=lambda: [None, None, None])
    long_from_west: Unit | None = None  # row B takes from the chest of row B in the column west of it


FLUID_Y = 13  # the lubricant pipe of the fluid block, under row B


def _direct(u: Unit, row: int) -> tuple[tuple[str, bool], ...]:
    """Belts a machine reaches straight; a machine on the lubricant pipe has no inserters on its south side."""
    return tuple(d for d in DIRECT[row] if not (u.fluid and row == 1 and BELT_Y[d[0]] > ROW_Y[1]))


def _residual(u: Unit, row: int, lanes: Lanes) -> frozenset[str]:
    direct = set().union(*(lanes.items(b) for b, _long in _direct(u, row)))
    return frozenset(u.lanes - direct)


def _gap_options(lanes: Lanes) -> list[tuple[str | None, str | None]]:
    tops = [None] + [b for b in TOPS if lanes.items(b)]
    bots = [None] + [b for b in BOTTOMS if lanes.items(b)]
    return [(d, u) for d in tops for u in bots]


Gap = tuple[str | None, ...]


TIGHT: Gap = ("0", None)  # no gap at all: two columns of machines side by side (they take only from the bus and inner belts)
# No gap either, but the product chest of row B west of the seam stands on an inner belt (the belt goes under it)
SHIFTED: Gap = ("1", None)
ONE_SIDED = "west"  # third word of a gap that only the machines west of it use: no inserter column on its east side


def gap_width(o: Gap) -> int:
    """Inserter, the branch columns (or one column of chests when there is no branch), inserter; none for TIGHT."""
    if o in (TIGHT, SHIFTED):
        return 0
    return (4 if o[0] and o[1] else 3) - (len(o) > 2)


def _lead_width(o: Gap) -> int:
    """Tiles west of the first machines: a chest column and the gap; nothing for TIGHT."""
    return 0 if o == TIGHT else EDGE if o == (None, None) else 1 + gap_width(o)


def _trail_width(o: Gap) -> int:
    """Tiles east of the last machines. SHIFTED keeps one, where the inner belt comes up again east of the chest."""
    return 1 if o == SHIFTED else EDGE if o == (None, None) else gap_width(o)


def _shift_belt(west: Column, east: Column | None) -> str | None:
    """The inner belt the product chest of row B west of a seam can stand on, so that the columns may touch.

    None when there is no such chest, when something else needs the tiles between the columns, or when part machines of
    these columns put their parts on both inner belts just where the chest would hide them."""
    both = [u for c in (west, east) if c is not None for u in c.rows if u is not None]
    made = west.rows[1]
    if made is None or made.kind == "head" or any(u.asks or u.fluid for u in both) or (east is not None and east.long_from_west is not None):
        return None
    taken = {getattr(u, "extra_lane", ("",))[0] for u in both if u.kind == "head"}
    return next((b for b in ("I8", "I14") if b not in taken), None)


def _one_sided_ok(east: Column) -> bool:
    """Nothing in row B of this column needs an inserter in the gap west of it (`solve_gaps` checks the belts)."""
    u = east.rows[1]
    return east.long_from_west is None and (u is None or not u.asks) and not any(v is not None and v.fluid for v in east.rows)


def _tight_ok(west: Column, east: Column) -> bool:
    """Two columns may touch when nothing of theirs needs the tiles between them: no product chest of row B west of the
    seam, no requester chest on either side of it, no chain across it."""
    for r, u in enumerate(west.rows):
        if u is None:
            continue
        if u.asks or (r == 1 and u.kind != "head"):
            return False
    if east.long_from_west is not None:
        return False
    return not any(u is not None and u.asks for u in east.rows)


def _crowded(west: Column | None, east: Column | None, o: Gap) -> bool:
    """A narrow gap has one column tile per row: the product chest of row B west of it and the requester chest of row B east
    of it would both want the middle tile of row B."""
    if (o[0] and o[1]) or west is None or east is None:
        return False
    w, e = west.rows[1], east.rows[1]
    return w is not None and w.kind != "head" and e is not None and bool(e.asks) and east.long_from_west is not e


def solve_gaps(cols: list[Column], lanes: Lanes, open_end: bool = False, ends: bool = True) -> list[Gap] | None:
    """Which bus belt every gap branches (one from the top, one from the bottom), so that every machine gets all it takes
    from belts, for the narrowest block (then the fewest branches). Gap j stands between columns j-1 and j; gap 0 and gap n
    are the ends of the block, used only when a column there needs a branch (`ends`). A chain of choices with a check per
    column: a small dynamic programme. `open_end`: the block may still grow, so the gap east of the last column is free."""
    # A machine that takes from the chest west of it and also from a requester chest has that chest above or below it,
    # so one of those two places of its column must stay empty (above only, when the lubricant pipe runs under it)
    if any((u := c.long_from_west) is not None and u.asks and c.rows[0] is not None and (u.fluid or c.rows[2] is not None) for c in cols):
        return None
    opts = _gap_options(lanes)
    n = len(cols)
    need = [frozenset().union(*(_residual(u, r, lanes) for r, u in enumerate(c.rows) if u is not None)) for c in cols]
    none: Gap = (None, None)
    touching = (TIGHT, SHIFTED)
    branches = lambda o: sum(x is not None for x in o[:2]) if o not in touching else 0  # noqa: E731
    close = lanes.close and not any(u is not None and u.fluid for c in cols for u in c.rows)
    first = opts if ends else [none]
    b0 = cols[0].rows[1] if cols else None
    if close and not (b0 is not None and b0.asks):
        first = first + [TIGHT]
    west_only = [(*o, ONE_SIDED) for o in opts] if close else []
    # asked for millions of times in a long list, so counted once: what a gap brings, how wide it is, how many branches
    brings = {o: lanes.items(o[0]) | lanes.items(o[1]) for o in {*opts, *west_only, none, *touching}}
    east_gets = {o: frozenset() if len(o) > 2 else i for o, i in brings.items()}  # what the machines east of it get
    wide = {o: gap_width(o) for o in brings}
    few = {o: branches(o) for o in brings}
    # cost = width * 10 + branches; per gap: choice -> (cost so far, previous choice)
    back: list[dict[Gap, tuple[float, Gap | None]]] = [{o: (_lead_width(o) * 10 + branches(o), None) for o in first}]
    for j in range(n):
        last = j == n - 1
        nxt = opts if (not last or open_end or ends) else [none]
        if not last:
            nxt = [o for o in (nxt + [TIGHT] if _tight_ok(cols[j], cols[j + 1]) else nxt) if not _crowded(cols[j], cols[j + 1], o)]
            if close and _shift_belt(cols[j], cols[j + 1]):
                nxt.append(SHIFTED)
            if close and _one_sided_ok(cols[j + 1]):
                nxt += west_only
        elif close and not open_end:
            if _tight_ok(cols[j], Column()):
                nxt = nxt + [TIGHT]
            elif _shift_belt(cols[j], None):
                nxt = nxt + [SHIFTED]
        cur: dict[Gap, tuple[float, Gap | None]] = {}
        for prev, (cost, _p) in back[j].items():
            rest = need[j] - east_gets[prev]
            # the inner belt is still under something when it reaches this column: no room for one more chest on it
            full = prev == SHIFTED or len(prev) > 2
            for o in nxt:
                if not rest <= brings[o] or (full and o == SHIFTED):
                    continue
                add = (3 + (_trail_width(o) if last and not open_end else wide[o])) * 10 + few[o]
                if o not in cur or cost + add < cur[o][0]:
                    cur[o] = (cost + add, prev)
        if not cur:
            return None
        back.append(cur)
    end = min(back[n], key=lambda o: back[n][o][0])
    out = [end]
    for j in range(n, 0, -1):
        p = back[j][out[-1]][1]
        out.append(p if p is not None else none)
    out.reverse()
    return out


def _clusters(units: list[Unit]) -> list[list[Unit]]:
    """Machines that hand over through a chest, west (provider) first; at most `MAX_CHAIN` in a chain."""
    by = {u.key: u for u in units}
    seen: set[int] = set()
    out = []
    for u in units:
        if u.key in seen or u.kind == "head":
            continue
        start = u
        while start.west is not None and start.west in by and start.west not in seen:
            start = by[start.west]
        chain = [start]
        while chain[-1].east is not None and chain[-1].east in by:
            chain.append(by[chain[-1].east])
        for v in chain:
            seen.add(v.key)
        while len(chain) > MAX_CHAIN:  # too long: the rest takes its part from a requester chest
            last, cut = chain[MAX_CHAIN - 1], chain[MAX_CHAIN]
            item = RECIPES[last.recipe].results[0][0]
            cut.asks = cut.asks | {item}
            cut.west = None
            last.east = None
            out.append(chain[:MAX_CHAIN])
            chain = chain[MAX_CHAIN:]
        out.append(chain)
    return out


def _theme(recipe: str) -> int:
    for k, t in enumerate(THEMES):
        if recipe in PRESETS.get(t, []):
            return k
    return len(THEMES)


def _row_choices(col: Column, u: Unit, lanes: Lanes) -> list[int]:
    """Free rows of a column, best first: what a branch cannot bring (the inner belts) must be reachable straight."""
    branchable = set().union(*(lanes.items(b) for b in TOPS + BOTTOMS))
    free = [r for r in (0, 2, 1) if col.rows[r] is None]
    ok = [r for r in free if _residual(u, r, lanes) <= branchable]
    return sorted(ok, key=lambda r: (len(_residual(u, r, lanes)), r == 1))


def _fill_blocks(clusters: list[list[Unit]], lanes: Lanes, per_block: int) -> list[list[Column]]:
    """Clusters into columns, columns into blocks, every block checked with `solve_gaps` as it grows."""
    blocks: list[list[Column]] = []
    cur: list[Column] = []
    todo = list(clusters)

    def fits(cols: list[Column], open_end: bool) -> bool:
        return solve_gaps(cols, lanes, open_end) is not None

    def close() -> None:
        nonlocal cur
        while cur and not fits(cur, False):
            # the last column needs the gap east of it: move its machines on to the next block
            last = cur.pop()
            back = [[u] for u in last.rows if u is not None]
            todo[0:0] = back
            if not cur:
                raise NoLayout("a column cannot get what it needs")
        if cur:
            blocks.append(cur)
        cur = []

    LOOK = 12  # clusters further down the list that may fill a free slot before a new column opens

    def top_up() -> None:
        """Free slots of the last column: singles from a little further down the list that fit there."""
        if not cur:
            return
        k = 0
        while k < min(LOOK, len(todo)) and None in cur[-1].rows:
            cand = todo[k]
            if len(cand) == 1:
                for r in _row_choices(cur[-1], cand[0], lanes):
                    trial = Column(list(cur[-1].rows), cur[-1].long_from_west)
                    trial.rows[r] = cand[0]
                    if fits(cur[:-1] + [trial], True):
                        cur[-1] = trial
                        todo.pop(k)
                        k = -1
                        break
            k += 1

    stuck = 0
    while todo:
        cl = todo.pop(0)
        placed = False
        if len(cl) == 1:
            u = cl[0]
            for c in cur[-1:]:
                for r in _row_choices(c, u, lanes):
                    trial = Column(list(c.rows), c.long_from_west)
                    trial.rows[r] = u
                    if fits(cur[:-1] + [trial], True):
                        cur[-1] = trial
                        placed = True
                        break
            if not placed:
                todo.insert(0, cl)
                top_up()
                cl = todo.pop(0)
                if cl[0] is not u:  # something else went in; come back to this one
                    todo.insert(0, cl)
                    continue
            if not placed and len(cur) < per_block:
                for r in _row_choices(Column(), u, lanes):
                    trial = Column()
                    trial.rows[r] = u
                    if fits(cur + [trial], True):
                        cur.append(trial)
                        placed = True
                        break
        else:
            top_up()
            # provider above (A) or below (C) the consumer in row B; the next ones in row B of the columns east of it
            for top in (0, 2):
                trial = Column()
                trial.rows[top], trial.rows[1] = cl[0], cl[1]
                extra = [Column([None, v, None], long_from_west=v) for v in cl[2:]]
                if len(cur) + 1 + len(extra) <= per_block and fits(cur + [trial] + extra, True):
                    cur += [trial] + extra
                    placed = True
                    break
        if placed:
            stuck = 0
            continue
        if cur:
            todo.insert(0, cl)
            close()
            continue
        stuck += 1
        if stuck > 2 or len(cl) == 1:
            raise NoLayout(f"no column works for {cl[0].recipe}")
        # a chain that fits nowhere: its members get requester chests and stand alone
        for a, b in zip(cl, cl[1:]):
            b.asks = b.asks | {RECIPES[a.recipe].results[0][0]}
            b.west, a.east = None, None
        todo[0:0] = [[v] for v in cl]
    close()
    return blocks


def _head_blocks(heads: list[Unit], lanes: Lanes, req: MallRequest, per_block: int) -> list[list[Column]]:
    """Head machines in the order things are made: a machine stands east of all machines that make what it takes."""
    if not heads:
        return []
    by_item: dict[str, list[Unit]] = {}
    for h in heads:
        by_item.setdefault(h.item, []).append(h)
    order: list[str] = []
    todo = set(by_item)
    while todo:
        ready = sorted(i for i in todo if not any(n in todo and n != i for n in by_item[i][0].lanes))
        if not ready:
            ready = sorted(todo)
        order.append(ready[0])
        todo.remove(ready[0])
    cols: list[Column] = []
    last_col: dict[str, int] = {}
    for item in order:
        spots = [(b, k, r) for b, k, r in MADE_LANES if lanes.belts[b][k] == item and lanes.made[b][k]]
        if not spots:
            continue
        after = max((last_col[n] for n in by_item[item][0].lanes if n in last_col), default=-1)
        for n, h in enumerate(by_item[item]):
            b, k, r = spots[n % len(spots)]
            h.extra_lane = (b, k)  # type: ignore[attr-defined]
            c = after + 1
            while True:
                while len(cols) <= c:
                    cols.append(Column())
                if cols[c].rows[r] is None:
                    cols[c].rows[r] = h
                    break
                c += 1
            last_col[item] = max(last_col.get(item, -1), c)
    blocks = [cols[a : a + per_block] for a in range(0, len(cols), per_block)]
    for b in blocks:
        if solve_gaps(b, lanes) is None:
            raise NoLayout("the parts made in the mall cannot get their plates")
    return blocks


def _fluid_block(clusters: list[list[Unit]], lanes: Lanes) -> list[list[Column]]:
    """The last block: machines that take lubricant stand in row B (the pipe runs under row B), the machine whose chest they
    take from west of them in row B, the first of a chain above its second in row A (the fast belt above the express belt).
    One block: the lubricant comes from its east edge, which is the east edge of the mall."""
    if not clusters:
        return []
    single: list[Column] = []
    chains: list[list[Unit]] = []
    for cl in clusters:
        k = next(i for i, v in enumerate(cl) if v.fluid)
        if k < len(cl) - 1:  # what takes from a lubricant machine gets its part from a requester chest instead
            nxt = cl[k + 1]
            nxt.asks = nxt.asks | {RECIPES[cl[k].recipe].results[0][0]}
            nxt.west, cl[k].east = None, None
            single.append(Column([None, nxt, None]))
            cl = cl[: k + 1]
        chains.append(cl)

    def columns(cl: list[Unit], top: int | None) -> list[Column]:
        """The first of a chain above (top 0) or below (2) its second; None: every machine alone in row B, each taking
        from the chest west of it (wider, but each machine gets the branches of two gaps; 4.14.9)."""
        if top is None:
            return [Column([None, cl[0], None])] + [Column([None, u, None], long_from_west=u) for u in cl[1:]]
        if len(cl) == 1:
            return [Column([None, cl[0], None])]
        first = Column()
        first.rows[top], first.rows[1] = cl[0], cl[1]
        return [first] + [Column([None, v, None], long_from_west=v) for v in cl[2:]]

    # The first of a chain stands above its second (row A), or below it (row C) where only row C reaches its parts and
    # the second takes no lubricant (the pipe runs under row B), or beside it. Where parts come on belts of the bus rather
    # than the inner ones, two machines of a column may need more belts than its two gaps bring. The narrowest one wins
    ways = [[0, 2, None] if len(cl) > 1 and not cl[1].fluid else [0, None] if len(cl) > 1 else [0] for cl in chains]
    found: list[tuple[int, int, list[Column]]] = []
    for k, choice in enumerate(itertools.islice(itertools.product(*ways), 200)):
        cols = single + [c for cl, top in zip(chains, choice) for c in columns(cl, top)]
        width = block_width(cols, lanes)
        if width is not None:
            found.append((width, k, cols))
    if not found:  # many chains: beyond the choices tried, all of them alone
        cols = single + [c for cl in chains for c in columns(cl, None)]
        if solve_gaps(cols, lanes) is None:
            raise NoLayout("the machines on the lubricant pipe cannot get their parts")
        return [cols]
    return [min(found)[2]]


def _takes_from(u: Unit, row: int, item: str, lanes: Lanes) -> str | None:
    """The belt a machine takes `item` from without a branch."""
    return next((b for b, _long in _direct(u, row) if item in u.lanes and item in lanes.items(b)), None)


def _local_heads(plan: list[list[Column]], heads: list[Unit], lanes: Lanes, demand: dict[str, float], first_key: int) -> list[Unit]:
    """Free slots of the last block get machines for the part the mall needs most (gears), each putting it on that part's
    lane right there: the last block gets parts last, and the express belts eat thousands of gears (86 products: the
    lubricant block was the last to fill, after 90 minutes). A slot is used only when its row reaches such a lane and the
    block still gets all it needs. Returns the new machines."""
    if not plan or not heads:
        return []
    made = sorted({h.item for h in heads}, key=lambda i: -demand.get(i, 0.0))
    if not made:
        return []
    item = made[0]
    proto = next(h for h in heads if h.item == item)
    cols = plan[-1]
    out: list[Unit] = []
    key = first_key
    for c, col in enumerate(cols):
        for r in (2, 0):
            if col.rows[r] is not None:
                continue
            spot = next(((b, k) for b, k, rr in MADE_LANES if rr == r and lanes.belts[b][k] == item and lanes.made[b][k]), None)
            if spot is None or not any(_takes_from(u, rr, item, lanes) == spot[0] for x in cols[c:] for rr, u in enumerate(x.rows) if u is not None):
                continue  # nobody east of here takes from that belt: the machine would fill it once and stand
            h = Unit(key, proto.recipe, "head", proto.lanes, item=item, needs=dict(proto.needs))
            h.extra_lane = spot  # type: ignore[attr-defined]
            trial = [Column(list(x.rows), x.long_from_west) for x in cols]
            trial[c].rows[r] = h
            if solve_gaps(trial, lanes) is None or block_width(trial, lanes) != block_width(cols, lanes):
                continue  # it would need a branch the block does not have: not for free
            col.rows[r] = h
            out.append(h)
            key += 1
    return out


def _fluid_pipe(blk: _Block, width: int, inputs: list[int], fluid: str) -> None:
    """A pipe along FLUID_Y from the east edge to the westmost machine that takes the fluid, under everything in its way.

    A free tile alone between two things in the way cannot be both the end of one tunnel and the start of the next, so the
    pipe stays under it (as the inner belts do)."""
    y = FLUID_Y
    start = min(inputs)
    for x in inputs:
        if (x, y) in blk.occ:
            raise NoLayout(f"the pipe connection of a lubricant machine at {x} is taken by {blk.occ[(x, y)]}")
    runs: list[list[int]] = []
    for x in range(start, width):
        if (x, y) in blk.occ:
            if runs and x - runs[-1][1] <= 2:
                runs[-1][1] = x
            else:
                runs.append([x, x])
    under: set[int] = set()
    ends: dict[int, int] = {}
    for a, b in runs:
        if a - 1 < start or b + 1 >= width or (b + 1) - (a - 1) > PIPE_TUNNEL_REACH or any(a <= x <= b for x in inputs):
            raise NoLayout(f"the lubricant pipe cannot pass under {a}..{b}")
        ends[b + 1], ends[a - 1] = EAST, WEST  # the open side of each end looks along the pipe: east to the edge, west on
        under.update(range(a, b + 1))
    for x in range(start, width):
        if x in under:
            continue
        name = "pipe-to-ground" if x in ends else "pipe"
        blk.occ[(x, y)] = name
        blk.ents.append(Placed(name, x + 0.5, y + 0.5, ends.get(x)))
    blk.fluid = (width - 1, y, fluid, "east")  # type: ignore[attr-defined]


def _pipe_runs(blk: _Block, y: int, xs: range, keep: set[int], inputs: list[int]) -> tuple[set[int], dict[int, int]] | None:
    """Tiles of a pipe along row y over `xs` that go under what is in the way, and its tunnel ends (open side). None when
    something in the way is too long or covers a machine's pipe connection or a tile in `keep`."""
    runs: list[list[int]] = []
    for x in xs:
        if (x, y) in blk.occ:
            if runs and x - runs[-1][1] <= 2:
                runs[-1][1] = x
            else:
                runs.append([x, x])
    under: set[int] = set()
    ends: dict[int, int] = {}
    for a, b in runs:
        if a - 1 < xs.start or b + 1 >= xs.stop or (b + 1) - (a - 1) > PIPE_TUNNEL_REACH \
                or any(a <= x <= b for x in inputs) or any(a - 1 <= x <= b + 1 for x in keep):
            return None
        ends[b + 1], ends[a - 1] = EAST, WEST
        under.update(range(a, b + 1))
    return under, ends


def _fluid_pipe_south(blk: _Block, width: int, inputs: list[int], fluid: str, exit_y: int) -> bool:
    """The lubricant comes in from the south edge, the shortest way (4.14.10): the pipe along FLUID_Y ends at a column
    where it turns down, over a short bridge one tile higher (a pipe-to-ground joins only straight on), and goes under
    the inner belt, row C and the bus to a pipe-to-ground just under the south edge, where the player's pipe joins it.
    Under a tall bus the pipe comes up once on two free tiles, as one tunnel reaches PIPE_TUNNEL_REACH tiles."""
    y = FLUID_Y
    start, last = min(inputs), max(inputs)
    best: tuple[int, list[tuple[str, int, int, int | None]]] | None = None
    for xd in range(start + 1, width):
        if xd in inputs or (xd, y) in blk.occ:
            continue
        east = last if xd < last else xd - 1
        sides = {xd - 1} | ({xd + 1} if xd < last else set())
        bridge = sorted(sides | {xd})
        if any((bx, y - 1) in blk.occ for bx in bridge):
            continue
        cut = _pipe_runs(blk, y, range(start, east + 1), sides, inputs)
        if cut is None:
            continue
        under, ends = cut
        if any(s in under or s in ends for s in sides):
            continue
        # the way down: one tunnel, or two with a stop on two free tiles
        down: list[tuple[int, int]] = [(y, NORTH)]
        if exit_y - y > PIPE_TUNNEL_REACH:
            stop = next((a for a in range(exit_y - PIPE_TUNNEL_REACH - 1, y + PIPE_TUNNEL_REACH + 1)
                         if a > y + 1 and (xd, a) not in blk.occ and (xd, a + 1) not in blk.occ), None)
            if stop is None:
                continue
            down += [(stop, SOUTH), (stop + 1, NORTH)]
        down.append((exit_y, SOUTH))
        if any((xd, dy) in blk.occ for dy, _d in down):
            continue
        parts: list[tuple[str, int, int, int | None]] = []
        for x in range(start, east + 1):
            if x != xd and x not in under:
                parts.append(("pipe-to-ground" if x in ends else "pipe", x, y, ends.get(x)))
        parts += [("pipe", bx, y - 1, None) for bx in bridge]
        parts += [("pipe-to-ground", xd, dy, d) for dy, d in down]
        cost = len(parts) * 2 + (exit_y - y)  # fewer pieces of pipe first, then the shorter way
        if best is None or cost < best[0]:
            best = (cost, parts)
    if best is None:
        return False
    for name, x, py, d in best[1]:
        blk.occ[(x, py)] = name
        blk.ents.append(Placed(name, x + 0.5, py + 0.5, d))
    xd, exit_row = next((x, py) for name, x, py, d in reversed(best[1]))
    blk.fluid = (xd, exit_row, fluid, "south")  # type: ignore[attr-defined]
    return True


# ---------------------------------------------------------------- entities


@dataclass
class _Block:
    ents: list[Placed] = field(default_factory=list)
    occ: dict[tuple[int, int], str] = field(default_factory=dict)
    machines: list[dict[str, Any]] = field(default_factory=list)


def _lane_row(occupied: set[int], width: int, y: int, belt: str, ug: str, reach: int, out: _Block, start: int = 0) -> None:
    """A belt going east along row y from `start` to the east edge, under every occupied tile."""
    x = start
    runs: list[list[int]] = []
    for t in range(start, width):
        if t in occupied:
            if runs and runs[-1][1] == t - 1:
                runs[-1][1] = t
            else:
                runs.append([t, t])
    # a single free tile between two runs cannot be both an exit and an entrance: the belt stays under it
    merged: list[list[int]] = []
    for r in runs:
        if merged and r[0] - merged[-1][1] <= 2:
            merged[-1][1] = r[1]
        else:
            merged.append(r)
    under: set[int] = set()
    ends: dict[int, str] = {}
    for a, b in merged:
        if a - 1 < start or b + 1 >= width or (b + 1) - (a - 1) - 1 > reach:
            raise NoLayout(f"belt row {y} cannot pass under {a}..{b}")
        ends[a - 1], ends[b + 1] = "input", "output"
        under.update(range(a, b + 1))
    for t in range(x, width):
        if t in under:
            continue
        if t in ends:
            out.ents.append(Placed(ug, t + 0.5, y + 0.5, EAST, {"type": ends[t]}))
        else:
            out.ents.append(Placed(belt, t + 0.5, y + 0.5, EAST))
        out.occ[(t, y)] = "belt"


def _hidden(chests: set[int], branches: set[int]) -> set[int]:
    """Tiles of an inner belt that lie under something, as `_lane_row` puts it: nothing can be taken from it there."""
    under = sorted(chests | branches)
    return set(under) | {a + 1 for a, b in zip(under, under[1:]) if b - a == 2}


def build_block(cols: list[Column], gaps: list[Gap], lanes: Lanes, req: MallRequest) -> tuple[_Block, int]:
    """Entities of one block, its west edge at x = 0. Returns the block and its width."""
    spec = BELTS[req.belt]
    belt, ug, spl = req.belt, spec.underground_name, spec.splitter_name
    reach = spec.max_underground_gap
    ins, long_ins = req.inserter, "long-handed-inserter"
    n = len(cols)
    blk = _Block()
    lead = gaps[0] not in ((None, None), TIGHT)
    trail = gaps[n] not in ((None, None), TIGHT, SHIFTED)
    wd = [gap_width(o) for o in gaps]
    # x = 0 is the chest column; then a gap (its last tile is the inserter column of the first machines) or an inserter column
    gx: list[int | None] = [1 if lead else None]
    xm = [_lead_width(gaps[0])]  # west tile of every machine column
    for c in range(1, n):
        gx.append(xm[-1] + 3)
        xm.append(xm[-1] + 3 + wd[c])
    gx.append(xm[-1] + 3 if trail else None)
    width = xm[-1] + 3 + _trail_width(gaps[n])

    def down_x(j: int) -> int:
        return gx[j] + 1  # type: ignore[operator]

    def up_x(j: int) -> int:
        return gx[j] + (2 if gaps[j][0] and gaps[j][1] else 1)  # type: ignore[operator]

    def put(name: str, x: int, y: int, d: int | None = None, extra: dict[str, Any] | None = None) -> None:
        if (x, y) in blk.occ:
            raise NoLayout(f"{name} on {blk.occ[(x, y)]} at {x},{y}")
        blk.occ[(x, y)] = name
        blk.ents.append(Placed(name, x + 0.5, y + 0.5, d, dict(extra or {})))

    chest_extra = lambda u: {"bar": u.product.slots if u.product else 1}  # noqa: E731

    def keeping(u: Unit, dx: int, dy: int) -> dict[str, Any]:
        """The inserter that takes a tier from the chest (dx, dy) tiles away: only what is over half of it."""
        p = by_key.get(u.west) if u.west is not None else None
        if p is None or kept(p) <= 0:
            return {}
        item = RECIPES[p.recipe].results[0][0]
        return {"wire_to": (dx, dy), "control_behavior": {"circuit_enabled": True, "circuit_condition": {
            "first_signal": {"name": item}, "constant": kept(p), "comparator": ">"}}}

    by_key = {v.key: v for col in cols for v in col.rows if v is not None}

    def requester(u: Unit) -> dict[str, Any]:
        return {"request_filters": {"sections": [{"index": 1, "filters": _requests(u.recipe, u.asks)}]}}

    # Column tiles at the middle of a machine row that hold a chest: (x, y) -> (name, extra)
    col_chests: dict[tuple[int, int], tuple[str, dict[str, Any]]] = {}
    lane_chests: dict[tuple[int, int], tuple[str, dict[str, Any]]] = {}
    side: list[tuple[int, int, str, int, bool]] = []  # inserters to place: x, y, name, direction, picks (vs drops)

    def east_slot(c: int) -> int:
        return xm[c] + 4  # the column tile next to the inserter east of the machines (in a gap or the chest column)

    def west_slot(c: int) -> int:
        return xm[c] - 2

    def gap_items(j: int) -> tuple[frozenset[str], frozenset[str]]:
        d, u = gaps[j][:2]
        return lanes.items(d), lanes.items(u)

    shifted = {c: _shift_belt(cols[c], cols[c + 1] if c + 1 < n else None) for c in range(n) if gaps[c + 1] == SHIFTED}
    crossing = {f(j) for j in range(n + 1) if gx[j] is not None and gaps[j] not in (TIGHT, SHIFTED)
                for k, f in ((0, down_x), (1, up_x)) if gaps[j][k]}
    hidden_at = {b: _hidden({xm[c] + 1 for c in range(n) if (v := cols[c].rows[r]) is not None and v.kind != "head"}
                            | {xm[c] + 2 for c, on in shifted.items() if on == b}, crossing) for b, r in (("I8", 0), ("I14", 2))}

    for c, col in enumerate(cols):
        x0 = xm[c]
        xl, xr = x0 - 1, x0 + 3
        for r, u in enumerate(col.rows):
            if u is None:
                continue
            y0 = ROW_Y[r]
            # a machine on the lubricant pipe looks south: its pipe connection is then under the middle of its south side
            blk.ents.append(Placed(req.machine, x0 + 1.5, y0 + 1.5, SOUTH if u.fluid else None, {"recipe": u.recipe}))
            for dx in range(3):
                for dy in range(3):
                    blk.occ[(x0 + dx, y0 + dy)] = req.machine
            head_lane = getattr(u, "extra_lane", None) if u.kind == "head" else None
            need = set(u.lanes)
            chest_at: tuple[int, int] | None = None  # its product chest, for the test in the game
            # Straight from the belts above and below
            above, below = y0 - 1, y0 + 3
            used: dict[int, set[int]] = {above: set(), below: set()}
            takes: list[tuple[str, str, int]] = []  # item, belt and tile it comes from: for the time the chests take
            out_y = None
            if head_lane is not None:
                b = head_lane[0]
                out_y = above if BELT_Y[b] < y0 else below
                put(ins, x0 + 1, out_y, NORTH if out_y == below else SOUTH)  # picks from the machine
                used[out_y].add(x0 + 1)
            elif r in (0, 2):
                out_y = below if r == 0 else above
                put(ins, x0 + 1, out_y, NORTH if r == 0 else SOUTH)
                used[out_y].add(x0 + 1)
                chest_at = (x0 + 1, out_y + (1 if r == 0 else -1))
                lane_chests[chest_at] = (req.chest, chest_extra(u))
            for b, far in _direct(u, r):
                have = need & lanes.items(b)
                if not have:
                    continue
                yb = BELT_Y[b]
                y_ins = above if yb < y0 else below
                # a part machine of this column puts its parts on the middle tile: whoever takes them stands east of that
                fresh = any(v is not None and v is not u and getattr(v, "extra_lane", ("",))[0] == b for v in col.rows)
                spot = next((x for x in ((x0 + 2, x0, x0 + 1) if fresh else (x0, x0 + 2, x0 + 1))
                             if x not in used[y_ins] and x not in hidden_at.get(b, ())), None)
                if spot is None:
                    continue
                used[y_ins].add(spot)
                put(long_ins if far else ins, spot, y_ins, NORTH if yb < y0 else SOUTH)
                takes += [(i, b, spot) for i in have]
                need -= have
            # Row B from the chest of the machine above or below (helpers, chains)
            if r == 1:
                for prov_row, y_ins, d in ((0, above, NORTH), (2, below, SOUTH)):
                    p = col.rows[prov_row]
                    if p is not None and p.east == u.key:
                        put(ins, x0 + 1, y_ins, d, keeping(u, 0, -1 if d == NORTH else 1))
                        used[y_ins].add(x0 + 1)
            # From the branches: west gap (branch up near, branch down far), east gap (down near, up far)
            for j, xi, near_k, d in ((c, xl, 1, WEST), (c + 1, xr, 0, EAST)):
                if gx[j] is None or not need or gaps[j] in (TIGHT, SHIFTED) or (near_k == 1 and len(gaps[j]) > 2):
                    continue
                down, up = gap_items(j)
                if not (gaps[j][0] and gaps[j][1]):  # one column, next to both inserters
                    near, far = down | up, frozenset()
                else:
                    near, far = (up, down) if near_k == 1 else (down, up)
                ys = [y0, y0 + 2]
                if need & near:
                    put(ins, xi, ys.pop(0), d)
                    takes += [(i, next(b for b in gaps[j] if i in lanes.items(b)), xi) for i in need & near]
                    need -= near
                if need & far:
                    put(long_ins, xi, ys.pop(0), d)
                    takes += [(i, next(b for b in gaps[j] if i in lanes.items(b)), xi) for i in need & far]
                    need -= far
            if need:
                raise NoLayout(f"{u.recipe} gets no {sorted(need)}")
            # Its product, and what comes from a requester chest
            if r == 1 and head_lane is None and c in shifted:
                top = shifted[c] == "I8"
                put(ins, x0 + 2, above if top else below, SOUTH if top else NORTH)
                chest_at = (x0 + 2, above - 1 if top else below + 1)
                lane_chests[chest_at] = (req.chest, chest_extra(u))
            elif r == 1 and head_lane is None:
                cx = east_slot(c)
                put(ins, xr, y0 + 1, WEST)
                chest_at = (cx, y0 + 1)
                col_chests[chest_at] = (req.chest, chest_extra(u))
            chained = r == 1 and col.long_from_west is u
            if u.asks and chained:
                # its west side takes from the neighbour's chest: the requester chest stands above or below it, on an inner
                # belt that goes under it
                top = col.rows[0] is None
                put(ins, x0 + 1, y0 - 1 if top else y0 + 3, NORTH if top else SOUTH)
                lane_chests[(x0 + 1, y0 - 2 if top else y0 + 4)] = ("requester-chest", requester(u))
            elif u.asks:
                if r == 1:
                    cx = west_slot(c)
                    put(ins, xl, y0 + 1, WEST)
                else:
                    cx = east_slot(c)
                    put(ins, xr, y0 + 1, EAST)
                if (cx, y0 + 1) in col_chests:
                    raise NoLayout("two chests on one tile")
                col_chests[(cx, y0 + 1)] = ("requester-chest", requester(u))
            if r == 1 and col.long_from_west is u and c > 0:
                if (xl, y0 + 1) in blk.occ:
                    raise NoLayout("something stands where the chain takes from the chest west of it")
                put(long_ins if gx[c] is not None and wd[c] == 4 else ins, xl, y0 + 1, WEST, keeping(u, east_slot(c - 1) - xl, 0))
            blk.machines.append({"key": u.key, "takes": takes, "puts": [head_lane[0], x0 + 1] if head_lane else None, "recipe": u.recipe, "x": x0, "y": y0, "col": c, "row": r, "head": u.kind == "head",
                                 "helper": u.kind == "helper", "item": u.item, "capacity": u.capacity if u.kind == "product" else 0,
                                 "chest": list(chest_at) if chest_at and u.kind == "product" else None,
                                 "holds": u.product.slots * _stack(RECIPES[u.recipe].results[0][0]) if u.product else 0})
    for (x, y), (name, extra) in {**col_chests, **lane_chests}.items():
        put(name, x, y, None, extra)

    # Branches: down from a top belt (column gx+1, splitter at gx), up from a bottom belt (column gx+2, splitter at gx+1)
    dive_top: dict[str, list[tuple[int, int]]] = {b: [] for b in TOPS}
    dive_bot: dict[str, list[tuple[int, int]]] = {b: [] for b in BOTTOMS}
    split_tiles: set[tuple[int, int]] = set()
    for j in range(n + 1):
        g = gx[j]
        if g is None:
            continue
        if gaps[j] in (TIGHT, SHIFTED):
            continue
        down, upb = gaps[j][:2]
        if down:
            k = BELT_Y[down]
            x = down_x(j)
            for b in TOPS:
                if BELT_Y[b] > k:  # the belts between this one and the machines dive under the branch
                    dive_top[b].append((x - 2, x + 1))
            blk.ents.append(Placed(spl, x - 1 + 0.5, k + 1.0, EAST))
            split_tiles |= {(x - 1, k), (x - 1, k + 1)}
            blk.occ[(x - 1, k + 1)] = spl
            chest_ys = sorted(y for (cx, y) in col_chests if cx == x)
            _column(blk, x, k + 1, 18, SOUTH, chest_ys, belt, ug)
        if upb:
            k = BELT_Y[upb]
            x = up_x(j)
            for b in BOTTOMS:
                if BELT_Y[b] < k:
                    dive_bot[b].append((x - 2, x + 1))
            blk.ents.append(Placed(spl, x - 1 + 0.5, k - 1 + 1.0, EAST))
            split_tiles |= {(x - 1, k - 1), (x - 1, k)}
            blk.occ[(x - 1, k - 1)] = spl
            chest_ys = sorted(y for (cx, y) in col_chests if cx == x)
            _column(blk, x, k - 1, 4, NORTH, chest_ys, belt, ug)
    # The bus belts and the inner belts: east along the whole block, under splitters' other tile, dives and chests
    for b, y in BELT_Y.items():
        if not lanes.items(b) and not any(lanes.made[b]):
            continue
        if b in ("I8", "I14"):
            occupied = {x for (x, yy) in blk.occ if yy == y}
            _lane_row(occupied, width, y, belt, ug, reach, blk)
            continue
        dives = dive_top.get(b) or dive_bot.get(b) or []
        hidden = {x for a, z in dives for x in range(a + 1, z)}
        for x in range(width):
            if x in hidden:
                continue
            if any(x == a for a, _z in dives):
                put(ug, x, y, EAST, {"type": "input"})
            elif any(x == z for _a, z in dives):
                put(ug, x, y, EAST, {"type": "output"})
            elif (x, y) in split_tiles:
                continue
            else:
                put(belt, x, y, EAST)
    # The lubricant pipe, before the poles take free tiles
    fed = [m for m in blk.machines if m["row"] == 1 and _fluid_name(m["recipe"])]
    if fed:
        inputs, fname = [m["x"] + 1 for m in fed], _fluid_name(fed[0]["recipe"])
        for x in inputs:
            if (x, FLUID_Y) in blk.occ:
                raise NoLayout(f"the pipe connection of a lubricant machine at {x} is taken by {blk.occ[(x, FLUID_Y)]}")
        # from the south edge, under the lowest bus belt in use; the east edge only when no column lets the pipe down
        used = [BELT_Y[b] for b in BOTTOMS if any(lanes.belts[b])]
        exit_y = max(max(used) if used else max(ty for _tx, ty in blk.occ), FLUID_Y) + 1  # never on the pipe itself
        if not _fluid_pipe_south(blk, width, inputs, fname, exit_y):
            _fluid_pipe(blk, width, inputs, fname)
    # Poles on free tiles away from the belts
    free = [(x, y) for x in range(width) for y in range(3, 20) if (x, y) not in blk.occ and y not in (8, 14)]
    _poles(blk.ents, req.pole, free)
    taken = {(int(e.x), int(e.y)) for e in blk.ents if e.name == req.pole}
    blk.free = [t for t in free if t not in taken]  # type: ignore[attr-defined]
    return blk, width


ITEMS_PER_TILE = 8  # a full belt tile, both lanes


def _belt_fill_minutes(ents: list[Placed], lanes: Lanes, req: MallRequest) -> float:
    """Minutes the plates need to fill the belts first (bus, branches and the inner belts with parts) before chests get
    much: in a big mall several thousand items stay on the belts."""
    tiles = sum(1 for e in ents if e.name == req.belt or "underground" in e.name)
    plate_lanes = sum(1 for b in lanes.belts for k in (0, 1) if lanes.belts[b][k] and not lanes.made[b][k])
    flow = max(1.0, plate_lanes * BELTS[req.belt].items_per_sec / 2.0)
    plates = tiles * ITEMS_PER_TILE / flow / 60.0
    # The inner belts fill at the pace of the machines that make the parts, not of the plates
    from bp_studio.mall import _crafts_per_sec

    width = max((e.x for e in ents), default=0.0)
    slowest = 0.0
    for item in {i for b in ("I8", "I14") for i, m in zip(lanes.belts[b], lanes.made[b]) if m and i}:
        makers = [e for e in ents if e.name == req.machine and e.extra.get("recipe") == (_maker(item, req.machine) or item)]
        made = len(makers) * _crafts_per_sec(_maker(item, req.machine) or item, req.machine) * RECIPES[_maker(item, req.machine) or item].results[0][1]
        n_lanes = sum(1 for b in ("I8", "I14") for k in (0, 1) if lanes.belts[b][k] == item)
        if made > 0:
            slowest = max(slowest, width * n_lanes * ITEMS_PER_TILE / 2 / made / 60.0)
    return plates + slowest


def _join_power(ents: list[Placed], free: list[tuple[int, int, int]], pole: str) -> None:
    """One power network for the whole mall: every block has its own, so where two do not reach each other a pole goes on
    a free tile between them (it belongs to the block it stands in; each block alone still has its own network)."""
    from bp_studio.catalog import POLES

    reach = POLES[pole].wire_reach
    spots = list(dict.fromkeys(free))  # a tile listed twice got two poles (a station with a fluid beside a block)
    for _try in range(200):
        pts = [(e.x - 0.5, e.y - 0.5) for e in ents if e.name == pole]
        groups = _groups_of(pts, reach)
        if len(groups) <= 1:
            return
        groups.sort(key=lambda g: min(p[0] for p in g))
        a, b = groups[0], [q for g in groups[1:] for q in g]
        best = min(spots, key=lambda f: min(math.dist(f[:2], q) for q in a) + min(math.dist(f[:2], q) for q in b), default=None)
        if best is None:
            raise NoLayout("no room for a pole between two blocks")
        spots.remove(best)
        ents.append(Placed(pole, best[0] + 0.5, best[1] + 0.5, None, {}, best[2]))
    raise NoLayout("the power of the blocks cannot be joined")


def _power_from(ents: list[Placed], free: list[tuple[int, int, int]], pole: str, old: list[tuple[int, int]], top: int) -> None:
    """A wire to the mall west of the new blocks: when none of their poles reaches one of its poles, one more pole does."""
    from bp_studio.catalog import POLES

    reach = POLES[pole].wire_reach
    mine = [(e.x - 0.5, e.y - 0.5) for e in ents if e.name == pole]
    theirs = [(x, y + top) for x, y in old]  # their rows are counted from the top of the old mall
    far = lambda f, pts: min(math.dist(f[:2], q) for q in pts)  # noqa: E731
    if not theirs or not mine or any(far(p, theirs) <= reach for p in mine):
        return
    taken = {(int(x), int(y)) for x, y in mine}
    ok = [f for f in free if f[:2] not in taken and far(f, theirs) <= reach and far(f, mine) <= reach]
    if not ok:
        raise NoLayout("no pole joins the new blocks with the mall")
    best = min(ok, key=lambda f: far(f, theirs) + far(f, mine))
    ents.append(Placed(pole, best[0] + 0.5, best[1] + 0.5, None, {}, best[2]))


def _groups_of(points: list[tuple[float, float]], reach: float) -> list[list[tuple[float, float]]]:
    left = list(points)
    out = []
    while left:
        group = [left.pop()]
        k = 0
        while k < len(group):
            near = [q for q in left if math.dist(q, group[k]) <= reach + 1e-6]
            for q in near:
                left.remove(q)
            group += near
            k += 1
        out.append(group)
    return out


def _column(blk: _Block, x: int, y_from: int, y_to: int, d: int, chest_ys: list[int], belt: str, ug: str) -> None:
    """A branch from the splitter output at (x, y_from) to y_to, going under every chest in it."""
    step = 1 if d == SOUTH else -1
    skip: dict[int, str] = {}
    for cy in chest_ys:
        if not min(y_from, y_to) < cy < max(y_from, y_to):
            continue
        a, b = cy - step, cy + step
        skip[a], skip[b] = "input", "output"
        skip[cy] = "chest"
    for y in range(y_from, y_to + step, step):
        kind = skip.get(y)
        if kind == "chest":
            continue
        if (x, y) in blk.occ:
            raise NoLayout(f"branch at {x},{y} meets {blk.occ[(x, y)]}")
        blk.occ[(x, y)] = belt
        if kind:
            blk.ents.append(Placed(ug, x + 0.5, y + 0.5, d, {"type": kind}))
        else:
            blk.ents.append(Placed(belt, x + 0.5, y + 0.5, d))


# ---------------------------------------------------------------- the whole mall


MAX_PART_MACHINES = 24  # machines for one made part
PART_MARGIN = 1.0  # by the score (area + 40 per entry belt + 5 per minute), measured in the game 2026-12-20 (0.7 left
# the assemblers of the early list without gears, 1.5 costs more area than the minutes it saves)


def _enough_heads(heads: list[Unit], demand: dict[str, float], lanes: Lanes, req: MallRequest, first_key: int, slower: float = 1.0,
                  margin: float = PART_MARGIN) -> list[Unit]:
    """As many machines for a made part as the mall takes of it, up to what its lanes carry (the long strip had at most one
    per row: in a big mall gears ran out and a fifth of the products made nothing). Never fewer than its lanes: a machine
    fills one lane, and whoever takes from a lane left empty stands still."""
    from bp_studio.mall import _crafts_per_sec

    lane = BELTS[req.belt].items_per_sec / 2.0
    out: list[Unit] = []
    key = first_key
    for item in dict.fromkeys(h.item for h in heads):
        mine = [h for h in heads if h.item == item]
        recipe = RECIPES[mine[0].recipe]
        per = _crafts_per_sec(recipe.name, req.machine) * recipe.results[0][1]
        n_lanes = sum(1 for b in lanes.belts for k in (0, 1) if lanes.belts[b][k] == item and lanes.made[b][k])
        # The plates come no faster than `rate`; half as many again, because the inner belts must fill first (hundreds of
        # gears) before the last blocks get any
        rate = demand.get(item, 0.0) / slower * margin
        n = max(1, n_lanes, min(MAX_PART_MACHINES, math.ceil(rate / per - 1e-9), math.ceil(n_lanes * lane / per)))
        for _k in range(n):
            h = mine[0]
            out.append(Unit(key, h.recipe, "head", h.lanes, asks=h.asks, item=item, needs={i: v * len(mine) / n for i, v in h.needs.items()}))
            key += 1
    return out


# ---------------------------------------------------------------- the search


def block_width(cols: list[Column], lanes: Lanes) -> int | None:
    """Width of a block with the narrowest branches that serve all its machines; None when no branches can."""
    if not cols:
        return 0
    gaps = solve_gaps(cols, lanes)
    if gaps is None:
        return None
    n = len(cols)
    return _lead_width(gaps[0]) + 3 * n + sum(gap_width(o) for o in gaps[1:n]) + _trail_width(gaps[n])


def _glued(cols: list[Column], c: int) -> tuple[int, int]:
    """The run of columns that must move together with column c: a chain of three ends in row B of the next column."""
    a = c
    while a > 0 and cols[a].long_from_west is not None:
        a -= 1
    b = c + 1
    while b < len(cols) and cols[b].long_from_west is not None:
        b += 1
    return a, b


def _free_single(u: Unit | None) -> bool:
    return u is not None and u.west is None and u.east is None


UNEVEN = 2.0  # tiles of width: as much as it costs when everybody takes a part from one of its two belts


def _loads(cols: list[Column], makers: dict[tuple[str, str], int]) -> dict[tuple[str, str], float]:
    """How much of every part that two inner belts carry the machines of a block take from each of them."""
    out: dict[tuple[str, str], float] = {}
    for c in cols:
        for r, u in enumerate(c.rows):
            if u is not None:
                for i, amount in u.needs.items():
                    b = ("I8", "I8", "I14")[r]
                    if (i, b) in makers:
                        out[i, b] = out.get((i, b), 0.0) + amount
    return out


def _uneven(blocks: list[dict[tuple[str, str], float]], makers: dict[tuple[str, str], int]) -> float:
    """What it costs when one belt of a part has many takers for its machines and the other few: those chests fill last."""
    cost = 0.0
    for i in {i for i, _b in makers}:
        load = {b: sum(x.get((i, b), 0.0) for x in blocks) for b in ("I8", "I14")}
        if sum(load.values()) > 0:
            fair = sum(load.values()) / sum(makers[i, b] for b in load)
            cost += UNEVEN * (max(load[b] / makers[i, b] for b in load) / fair - 1.0)
    return cost


def improve(blocks: list[list[Column]], lanes: Lanes, per_block: int, seconds: float, seed: int = 1,
            progress: Any = None, makers: dict[tuple[str, str], int] | None = None) -> list[list[Column]]:
    # makers: (part, inner belt) -> machines that fill it, for the parts that both inner belts carry
    # progress(share of the time, best width, best blocks, steps) is called every 200 steps; True ends the search
    """Simulated annealing over where the machines stand: swap two machines, move one to a free slot, move a column (with
    its chain) to another place or block. The cost is the width of the mall; every block is checked by `solve_gaps`, so
    a change that leaves a machine without what it takes is never kept. Narrower blocks, fewer columns, single branches."""
    import random
    import time as _time

    rng = random.Random(seed)
    cur = [[Column(list(c.rows), c.long_from_west) for c in b] for b in blocks]
    widths = [block_width(b, lanes) for b in cur]
    if any(w is None for w in widths):
        return blocks
    makers = makers or {}
    loads = [_loads(b, makers) for b in cur]
    total = sum(widths) + _uneven(loads, makers)  # type: ignore[arg-type]
    best, best_total = [[Column(list(c.rows), c.long_from_west) for c in b] for b in cur], total
    t0 = _time.perf_counter()
    end = t0 + seconds
    temp0, temp1 = 6.0, 0.2
    step = 0
    while True:
        now = _time.perf_counter()
        if now >= end:
            break
        step += 1
        if progress is not None and step % 200 == 0 and progress((now - t0) / max(1e-9, seconds), sum(block_width(b, lanes) or 0 for b in best), best, step):
            break  # the player said "enough": the best found so far
        temp = temp0 * (temp1 / temp0) ** ((now - t0) / max(1e-9, seconds))
        trial = [list(b) for b in cur]
        touched: set[int] = set()
        kind = rng.random()
        slots = [(bi, ci, r) for bi, b in enumerate(trial) for ci, c in enumerate(b) for r in range(3)]
        if kind < 0.45:
            # swap two machines that stand alone (or a machine and an empty slot)
            (b1, c1, r1), (b2, c2, r2) = rng.sample(slots, 2)
            u1, u2 = trial[b1][c1].rows[r1], trial[b2][c2].rows[r2]
            if not (_free_single(u1) or u1 is None) or not (_free_single(u2) or u2 is None) or (u1 is None and u2 is None):
                continue
            k1 = Column(list(trial[b1][c1].rows), trial[b1][c1].long_from_west)
            trial[b1][c1] = k1
            k2 = k1 if (b1, c1) == (b2, c2) else Column(list(trial[b2][c2].rows), trial[b2][c2].long_from_west)
            trial[b2][c2] = k2
            k1.rows[r1], k2.rows[r2] = u2, u1
            touched |= {b1, b2}
        elif kind < 0.8:
            # move a column with its chain to another place, maybe another block
            b1 = rng.randrange(len(trial))
            if not trial[b1]:
                continue
            a, z = _glued(trial[b1], rng.randrange(len(trial[b1])))
            run = trial[b1][a:z]
            del trial[b1][a:z]
            b2 = rng.randrange(len(trial) + (1 if rng.random() < 0.05 else 0))
            if b2 == len(trial):
                trial.append([])
            if len(trial[b2]) + len(run) > per_block:
                continue
            pos = rng.randrange(len(trial[b2]) + 1)
            while 0 < pos < len(trial[b2]) and trial[b2][pos].long_from_west is not None:
                pos -= 1
            trial[b2][pos:pos] = run
            touched |= {b1, b2}
        else:
            # empty a column: its lone machines go to free slots elsewhere
            b1 = rng.randrange(len(trial))
            if not trial[b1]:
                continue
            c1 = rng.randrange(len(trial[b1]))
            col = trial[b1][c1]
            if col.long_from_west is not None or (c1 + 1 < len(trial[b1]) and trial[b1][c1 + 1].long_from_west is not None):
                continue
            movers = [u for u in col.rows if u is not None]
            if not all(_free_single(u) for u in movers):
                continue
            del trial[b1][c1]
            ok = True
            for u in movers:
                free = [(bi, ci, r) for bi, b in enumerate(trial) for ci, c in enumerate(b) for r in range(3) if c.rows[r] is None]
                if not free:
                    ok = False
                    break
                bi, ci, r = rng.choice(free)
                k = Column(list(trial[bi][ci].rows), trial[bi][ci].long_from_west)
                k.rows[r] = u
                trial[bi][ci] = k
                touched.add(bi)
            if not ok:
                continue
            touched.add(b1)
        new_w = list(widths) + [0] * (len(trial) - len(widths))
        new_loads = list(loads) + [{} for _ in range(len(trial) - len(loads))]
        bad = False
        for bi in touched:
            w = block_width(trial[bi], lanes)
            if w is None:
                bad = True
                break
            new_w[bi] = w
            new_loads[bi] = _loads(trial[bi], makers) if makers else {}
        if bad:
            continue
        new_total = sum(new_w) + _uneven(new_loads, makers)
        delta = new_total - total
        if delta <= 0 or rng.random() < math.exp(-delta / temp):
            keep = [(b, w, x) for b, w, x in zip(trial, new_w, new_loads) if b]
            cur = [b for b, _w, _x in keep]
            widths = [w for _b, w, _x in keep]
            loads = [x for _b, _w, x in keep]
            total = new_total
            if total < best_total:
                best_total = total
                best = [[Column(list(c.rows), c.long_from_west) for c in b] for b in cur]
    return best


OUTER_PARTS = 2  # parts made by many helpers that go on the outer made lanes instead (T2 north, B0 south)
OUTER_MIN_HELPERS = 3


def _outer_parts(req: MallRequest, src: dict[str, str]) -> list[str]:
    """Parts that helpers make next to three or more products (iron sticks, steel chests): as in the human mall, where
    engines and pipes ride the outer bus belt, one head machine puts them on a lane and the helpers go (4.14.7)."""
    units, _demand = _units(req.model_copy(update={"rows": 3}), src)
    count: dict[str, int] = {}
    for u in units:
        if u.kind == "helper":
            item = RECIPES[u.recipe].results[0][0]
            # only parts made from plates: a head of it needs nothing that is made itself
            # and not what the player asked to come another way
            if item not in req.sources and all(src.get(n) == "belt" for n, _a, _k in RECIPES[u.recipe].ingredients):
                count[item] = count.get(item, 0) + 1
    many = sorted((i for i, c in count.items() if c >= OUTER_MIN_HELPERS), key=lambda i: (-count[i], i))
    return many[:OUTER_PARTS]


# Why nothing can be built, in the words of the list of products left out (`ml_why_...` on the page)
TEXT = words.section("mall_blocks", {
    "pl": {"empty": "Na liście nie ma żadnego produktu.", "none": "Nie da się zrobić żadnego produktu z listy: ",
           "unknown": "nieznana receptura", "fluid": "potrzebuje płynu", "machine": "potrzebuje innej maszyny"},
    "en": {"empty": "The list has no products.", "none": "No product on the list can be made: ",
           "unknown": "unknown recipe", "fluid": "needs a fluid", "machine": "needs another machine"},
})


def _check_something_to_make(req: MallRequest) -> None:
    bad = problems(req)
    if any(p.recipe not in bad for p in req.products):
        return
    t = TEXT[words.norm(req.lang)]
    if not bad:
        raise ValueError(t["empty"])
    raise ValueError(t["none"] + ", ".join(f"{_nice(n, req.lang)} ({t[why]})" for n, why in bad.items()))


def lay_out(req: MallRequest, watch: Any = None, margin: float = PART_MARGIN) -> dict[str, Any]:
    """`_lay_out` with a made part on every lane it got. Every lane of a part has its own machine, and now and then one
    of them finds no place: then that part keeps one of its lanes only (each tried in turn), and the blocks stand.

    When nobody takes from one of the lanes of a part (three colours of belts: all of them take gears from inner belt 1),
    the machines that fill it only stand there, and the others take three times as long: both lanes then go on inner belt 1."""
    if req.add_to is not None:
        return _lay_out(req, watch, margin)
    try:
        quick = req.model_copy(update={"search_sec": 0.0})
        if _idle_lane(_lay_out(quick, None, margin)):
            try:
                if not _idle_lane(_lay_out(quick, None, margin, together=True)):
                    return _lay_out(req, watch, margin, together=True)
            except NoLayout:
                pass
        return _lay_out(req, watch, margin)
    except NoLayout as exc:
        failed = exc
    lanes = _lanes_of_parts(req)
    for item, n in lanes.items():
        for keep in range(n):
            try:
                return _lay_out(req, watch, margin, {item: keep})
            except NoLayout:
                pass
    try:  # every part on one lane
        return _lay_out(req, watch, margin, {item: 0 for item in lanes})
    except NoLayout:
        raise failed from None


def _idle_lane(lay: dict[str, Any]) -> bool:
    """Some machines put a part on a belt that no machine takes it from."""
    taken = {(i, b) for m in lay["machines"] for i, b, _x in m["takes"]}
    return any(m["puts"] and (m["item"], m["puts"][0]) not in taken for m in lay["machines"])


def _lanes_of_parts(req: MallRequest) -> dict[str, int]:
    """Made parts that got more than one lane, with the number of their lanes."""
    lanes = _lanes(req)[2]
    count: dict[str, int] = {}
    for b, k, _r in MADE_LANES:
        if lanes.made[b][k]:
            count[lanes.belts[b][k]] = count.get(lanes.belts[b][k], 0) + 1
    return {i: n for i, n in count.items() if n > 1}


def _standing_lanes(req: MallRequest) -> tuple[dict[str, str], Lanes, list[dict[str, Any]]]:
    """The lanes of the mall the new blocks go on from, and how everything comes to them.

    What those belts carry comes on them. A plate they do not carry gets an empty lane of their bus, fed where the old
    mall is fed, or else a belt of its own that runs along the outer side of the old mall. All the rest comes from a
    chest: of a machine beside it that makes it, or a requester chest.
    Third: the lanes that got something new, and whether their belt stands there already."""
    old = req.add_to
    assert old is not None
    lanes = Lanes({b: list(old.lanes.get(b, ["", ""])) for b in BELT_Y}, {b: list(old.made.get(b, [False, False])) for b in BELT_Y})
    made = {i for b in BELT_Y for i, m in zip(lanes.belts[b], lanes.made[b]) if i and m}
    there = {i for both in lanes.belts.values() for i in both if i}
    used = {b for b in BELT_Y if lanes.items(b)}
    outer = [b for b in ("T2", "B0", "T1", "B1", "T0", "B2") if b not in used]
    empty = [(b, k) for b in (*(b for b in RAW_ORDER if b[0] != "I" and b in used), *outer) for k in (0, 1) if not lanes.belts[b][k]]
    src = sources(req)
    new: list[dict[str, Any]] = []
    for i, how in list(src.items()):
        if i in there:
            continue
        if (how == "belt" or i in PLATES and i not in req.sources) and empty:
            b, k = empty.pop(0)
            lanes.belts[b][k], src[i] = i, "belt"
            new.append({"item": i, "lane": ("north", "south")[k], "row": BELT_Y[b], "belt_stands": b in used})
        else:
            src[i] = "chest"
    src.update({i: "made" if i in made else "belt" for i in there})
    return src, lanes, new


def _lanes(req: MallRequest, together: bool = False) -> tuple:
    """Who comes how: sources, machines, demand, the lanes of the bus and what found none."""
    _check_something_to_make(req)
    if req.add_to is not None:
        src, lanes, _new = _standing_lanes(req)
        units, demand = _units(req.model_copy(update={"rows": 3}), src)
        return src, set(), lanes, units, demand, []
    src = sources(req)
    outer_parts = _outer_parts(req, src) if OUTER_PARTS else []
    for i in outer_parts:
        src[i] = "made"
    crowded: set[str] = set()  # made parts that found no lane in an earlier round: they end in requester chests
    for _round in range(4):
        units, demand = _units(req.model_copy(update={"rows": 3}), src)
        lanes, homeless = assign_lanes(units, demand, src, req, together)
        # A made part without a lane: its users take it from a chest instead (a helper next to them, a product's chest
        # or a requester chest), as `_units` decides for anything that comes from a chest
        no_lane = [i for i in homeless if src.get(i) == "made"]
        if not no_lane:
            break
        for i in no_lane:
            src[i] = "chest"
        crowded |= set(no_lane)
    return src, crowded, lanes, units, demand, homeless


def _lay_out(req: MallRequest, watch: Any, margin: float, one_lane: dict[str, int] | None = None, together: bool = False) -> dict[str, Any]:
    """Blocks of the mall, west to east: the parts block first, then the products by theme.

    `watch` (optional) follows the search: `show(layout)` gets the first layout and every narrower one, `step(share,
    width, tries)` how far it is, `stop()` says the player wants the best found so far.
    `one_lane`: made parts that keep one lane only, and which; `together`: see `assign_lanes` (`lay_out`)."""
    src, crowded, lanes, units, demand, homeless = _lanes(req, together)
    for item, keep in (one_lane or {}).items():
        spots = [(b, k) for b, k, _r in MADE_LANES if lanes.made[b][k] and lanes.belts[b][k] == item]
        for b, k in spots[:keep] + spots[keep + 1:]:
            lanes.belts[b][k], lanes.made[b][k] = "", False
    notes = sorted(homeless)
    for u in units:  # what found no lane comes from a requester chest
        moved = u.lanes & set(homeless)
        if moved:
            u.lanes = u.lanes - moved
            u.asks = u.asks | moved
    slower = slowdown(demand, lanes, req)
    heads = [u for u in units if u.kind == "head"] if req.add_to else _enough_heads([u for u in units if u.kind == "head" and u.item not in homeless], demand, lanes, req, len(units), slower, margin)
    rest = [u for u in units if u.kind != "head"]
    per = max(2, req.segment_machines // 3)
    clusters = sorted(_clusters(rest), key=lambda cl: min(_theme(v.recipe) for v in cl))
    wet = [cl for cl in clusters if any(v.fluid for v in cl)]
    clusters = [cl for cl in clusters if cl not in wet]
    head_plan = [] if req.add_to else _head_blocks(heads, lanes, req, per)  # the parts come from the old mall
    fluid_plan = _fluid_block(wet, lanes)  # last, at the east edge where the lubricant comes in; the search leaves it be
    local = _local_heads(fluid_plan, heads, lanes, demand, len(units) + len(heads) + 1000)
    # the machines that really stand there: the estimate counts these heads, not the first guess of `_units`
    units = rest + ([] if req.add_to else heads) + local
    greedy = _fill_blocks(clusters, lanes, per) if clusters else []
    new_lanes = _standing_lanes(req)[2] if req.add_to else []
    makers: dict[tuple[str, str], int] = {}
    for h in heads:
        if (on := getattr(h, "extra_lane", None)) and on[0] in ("I8", "I14"):
            makers[h.item, on[0]] = makers.get((h.item, on[0]), 0) + 1
    makers = {(i, b): n for (i, b), n in makers.items() if (i, "I8") in makers and (i, "I14") in makers}
    finish = lambda found: {**_finish(req, head_plan + found + fluid_plan, len(head_plan), lanes, units, notes, src, slower),  # noqa: E731
                            "crowded": crowded, "new_lanes": new_lanes}
    if watch is None or req.search_sec <= 0 or not greedy:
        found = improve(greedy, lanes, per, req.search_sec, seed=1, makers=makers) if req.search_sec > 0 and greedy else greedy
        return finish(found)
    head_w = sum(block_width(b, lanes) or 0 for b in head_plan + fluid_plan)
    watch.show(finish(greedy))
    shown = [sum(block_width(b, lanes) or 0 for b in greedy)]

    def progress(share: float, best_total: int, best: list[list[Column]], tries: int) -> bool:
        watch.step(share, head_w + best_total, tries)
        if best_total < shown[0] and watch.wants_picture():
            shown[0] = best_total
            watch.show(finish(best))
        return bool(watch.stop())

    return finish(improve(greedy, lanes, per, req.search_sec, seed=1, progress=progress, makers=makers))


def _built(cols: list[Column], lanes: Lanes, req: MallRequest) -> tuple[_Block, int]:
    """A block as narrow as it goes; when its poles find no place there, the same machines with the usual gaps."""
    for spaced in (lanes, replace(lanes, close=False)):
        gaps = solve_gaps(cols, spaced)
        if gaps is None:
            raise NoLayout("block lost its branches")
        try:
            return build_block(cols, gaps, lanes, req)
        except (NoLayout, NoPoles):
            if not spaced.close:
                raise
    raise NoLayout("unreachable")


def _finish(req: MallRequest, plan: list[list[Column]], n_heads: int, lanes: Lanes, units: list[Unit], notes: list[str],
            src: dict[str, str], slower: float) -> dict[str, Any]:
    """The entities of the mall for a plan of blocks."""
    head_plan = plan[:n_heads]
    ents: list[Placed] = []
    machines: list[dict[str, Any]] = []
    free_all: list[tuple[int, int, int]] = []  # free tiles of every block, with its number, for poles between blocks
    fluids: list[dict[str, Any]] = []  # where a fluid comes in (the east edge of the fluid block)
    x = 0
    pieces = []
    for k, cols in enumerate(plan):
        blk, w = _built(cols, lanes, req)
        for e in blk.ents:
            ents.append(Placed(e.name, e.x + x, e.y, e.direction, e.extra, k))
        for m in blk.machines:
            machines.append({**m, "x": m["x"] + x, "col": k, "chest": [m["chest"][0] + x, m["chest"][1]] if m["chest"] else None,
                             "takes": [(i, b, tx + x) for i, b, tx in m["takes"]], "puts": [m["puts"][0], m["puts"][1] + x] if m["puts"] else None})
        free_all += [(fx + x, fy, k) for fx, fy in blk.free]  # type: ignore[attr-defined]
        if getattr(blk, "fluid", None):
            fx, fy, fname, edge = blk.fluid  # type: ignore[attr-defined]
            fluids.append({"x": fx + x, "y": fy, "name": fname, "edge": edge})
        pieces.append({"from": x, "width": w, "heads": k < len(head_plan)})
        x += w
    _join_power(ents, free_all, req.pole)
    if req.add_to is not None:
        _power_from(ents, free_all, req.pole, req.add_to.poles, req.add_to.top)
    entries: dict[str, list[str]] = {}
    quiet: dict[str, list[str]] = {}
    for b, y in BELT_Y.items():
        items = lanes.belts[b]
        made = lanes.made[b]
        if not any(items):
            continue
        feed = [i if not m else "" for i, m in zip(items, made)]
        if any(feed):
            entries[f"0,{y}"] = feed
        else:
            quiet[f"0,{y}"] = ["", ""]
    bus = [{"belt": b, "lanes": list(lanes.belts[b]), "made": list(lanes.made[b]), "row": y, "from": 0} for b, y in BELT_Y.items() if any(lanes.belts[b])]
    # Outer bus rows nobody uses are left out: the mall is lower (blocks of one mall still match each other)
    top = min(int(math.floor(e.y)) for e in ents)
    bottom = max(int(math.floor(e.y)) for e in ents)
    if top:
        ents = [Placed(e.name, e.x, e.y - top, e.direction, e.extra, e.col) for e in ents]
        machines = [{**m, "y": m["y"] - top, "chest": [m["chest"][0], m["chest"][1] - top] if m["chest"] else None} for m in machines]
        shift = lambda d: {f"{k.split(',')[0]},{int(k.split(',')[1]) - top}": v for k, v in d.items()}  # noqa: E731
        entries, quiet = shift(entries), shift(quiet)
        bus = [{**b, "row": b["row"] - top} for b in bus]
        fluids = [{**fl, "y": fl["y"] - top} for fl in fluids]
    return {"entities": ents, "machines": machines, "entries": entries, "quiet": quiet, "width": x, "height": bottom - top + 1, "bus": bus,
            "pieces": pieces, "notes": notes, "units": units, "src": src, "slower": slower, "fluids": fluids, "cut": top, "fill_first_min": _belt_fill_minutes(ents, lanes, req)}
