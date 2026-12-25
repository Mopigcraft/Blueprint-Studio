"""Belts of a player's blueprint laid along another way, so that the rest can move closer together.

One try: some stretches of belt that no arm touches are taken out, with some poles and lamps. What is left is squeezed
by one tile (`own._Pinned`), then every stretch is laid again between the same two ends, on the ground or in tunnels.
A stretch leaves and arrives in the same direction as before, so both lanes carry what they carried.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import heapq
import random

from bp_studio import compact, own
from bp_studio.catalog import ALL_POLES as POLES, BELTS, pole_reach
from bp_studio.flow import UNDERGROUND_SPAN
from bp_studio.models import Direction21
from bp_studio.own import SPEED, SPLITTERS, STEP, OwnEntity, Port, Tile
from bp_studio.pieces import tiles_of

UNDER = {b.belt_name: b.underground_name for b in BELTS.values()}


@dataclass
class Link:
    """A stretch between two belts that stay: from `start` (offset of the tile in it) to `end`, arriving in direction `way`."""

    start: int
    end: int
    from_tile: Tile  # offset inside the start
    to_tile: Tile
    way: int
    loose: list[int]
    belt: str


def links_of(es: list[OwnEntity]) -> tuple[list[Link], list[int]]:
    """The stretches that may be laid again, and belts at the end of a line that nothing uses."""
    nxt, at = own._chain(es)
    fed: dict[int, list[int]] = defaultdict(list)
    for i, js in nxt.items():
        for j in js:
            fed[j].append(i)
    fixed = set()
    for e in es:
        if e.role == "inserter":
            reach = 2 if e.name == "long-handed-inserter" else 1
            dx, dy = STEP[e.direction.value // 4]
            for way in (reach, -reach):
                j = at.get((e.x + dx * way, e.y + dy * way))
                if j in nxt:
                    fixed.add(j)
    for i in nxt:
        if es[i].port or es[i].kept or es[i].name in SPLITTERS or len(fed[i]) != 1:
            fixed.add(i)
    for i, js in nxt.items():  # a tunnel stays or goes as a whole
        if es[i].name in UNDERGROUND_SPAN and es[i].io_type == "input" and js and (i in fixed or js[0] in fixed):
            fixed |= {i, js[0]}
    out, tails = [], []
    for i in fixed:
        a = es[i]
        if a.name in UNDERGROUND_SPAN and a.io_type == "input":
            continue
        d = a.direction.value // 4
        dx, dy = STEP[d]
        for t in tiles_of(a):
            j = at.get((t[0] + dx, t[1] + dy))
            if j not in nxt[i]:
                continue
            way, loose, last = d, [], t
            while j is not None and j not in fixed:
                loose.append(j)
                way, last = es[j].direction.value // 4, (es[j].x, es[j].y)
                j = nxt[j][0] if nxt[j] else None
            if j is None:
                if a.name not in SPLITTERS:
                    tails += loose
                continue
            b = es[j]
            into = (last[0] + STEP[way][0], last[1] + STEP[way][1])
            if b.name in UNDERGROUND_SPAN and b.io_type == "output":
                continue
            out.append(Link(i, j, (t[0] - a.x, t[1] - a.y), (into[0] - b.x, into[1] - b.y), way, loose, compact.BELT_OF[es[loose[0]].name if loose else a.name]))
    return out, tails


def marked(e: OwnEntity, names: dict[int, int], opened: set[int], i: int) -> OwnEntity:
    """The thing with its mark as an end of a stretch that is laid again in this try, and without one of an earlier try."""
    uid, open_ = names.get(i, -1), i in opened
    return e if e.uid == uid and e.open == open_ else e.model_copy(update={"uid": uid, "open": open_})


class _Ground:
    """What stands where, and which tiles a new belt must leave alone."""

    def __init__(self, es: list[OwnEntity], area: tuple[int, int, int, int]) -> None:
        self.area = area
        self.used: set[Tile] = {t for e in es for t in tiles_of(e)}
        self.aimed: dict[Tile, int] = defaultdict(int)  # a belt points here: a new belt on it would get its things
        self.tunnels: dict[tuple[str, int], set[Tile]] = defaultdict(set)  # tier and axis -> tiles of the ends and between them
        nxt, _ = own._chain(es)
        for i in nxt:
            e = es[i]
            d = e.direction.value // 4
            if e.name in UNDERGROUND_SPAN and e.io_type == "input":
                if nxt[i]:
                    o = es[nxt[i][0]]
                    n = abs(o.x - e.x) + abs(o.y - e.y)
                    self.tunnels[e.name, d % 2] |= {(e.x + STEP[d][0] * k, e.y + STEP[d][1] * k) for k in range(n + 1)}
                continue
            for t in tiles_of(e):
                self.aimed[t[0] + STEP[d][0], t[1] + STEP[d][1]] += 1

    def free(self, t: Tile) -> bool:
        x0, y0, x1, y1 = self.area
        return x0 <= t[0] < x1 and y0 <= t[1] < y1 and t not in self.used

    def way(self, a: Tile, d: int, b: Tile, into: int, belt: str, shut: set[Tile], rng: random.Random) -> list[tuple[str, Tile, int, str | None]] | None:
        """The cheapest belt that starts on `a`, reached in direction `d`, and hands over to `b` in direction `into`."""
        under = UNDER[belt]
        span = UNDERGROUND_SPAN[under]
        crossed = self.tunnels[under, d % 2], self.tunnels[under, (d + 1) % 2]
        blocked = {d % 2: crossed[0], (d + 1) % 2: crossed[1]}
        first = (a, d)
        best = {first: 0.0}
        back: dict[tuple[Tile, int], tuple[tuple[Tile, int], list[tuple[str, Tile, int, str | None]]]] = {}
        queue = [(abs(a[0] - b[0]) + abs(a[1] - b[1]), 0.0, a, d)]

        def ok(t: Tile) -> bool:
            return self.free(t) and t not in shut and self.aimed.get(t, 0) - (t == a) <= 0

        while queue:
            _, cost, t, w = heapq.heappop(queue)
            if (t, w) == (b, into):
                out: list[tuple[str, Tile, int, str | None]] = []
                k = (t, w)
                while k != first:
                    k, parts = back[k]
                    out = parts + out
                tiles = [p[1] for p in out]
                return out if len(set(tiles)) == len(tiles) else None
            if cost > best[t, w] or not ok(t):
                continue
            steps = []
            for o in (w, (w + 1) % 4, (w + 3) % 4):
                steps.append(((t[0] + STEP[o][0], t[1] + STEP[o][1]), o, 1.0 + 0.1 * (o != w), [(belt, t, o, None)]))
            if t not in blocked[w % 2]:
                for k in range(2, span + 1):
                    e = (t[0] + STEP[w][0] * k, t[1] + STEP[w][1] * k)
                    if (e[0] - STEP[w][0], e[1] - STEP[w][1]) in blocked[w % 2]:
                        break
                    if ok(e) and e not in blocked[w % 2]:
                        steps.append(((e[0] + STEP[w][0], e[1] + STEP[w][1]), w, 2.4 + 0.05 * k, [(under, t, w, "input"), (under, e, w, "output")]))
            for n, o, more, parts in steps:
                c = cost + more * (0.9 + 0.2 * rng.random())
                if c < best.get((n, o), 1e9):
                    best[n, o] = c
                    back[n, o] = ((t, w), parts)
                    heapq.heappush(queue, (c + 0.8 * (abs(n[0] - b[0]) + abs(n[1] - b[1])), c, n, o))
        return None


def _lay(es: list[OwnEntity], ends: list[tuple[OwnEntity, OwnEntity, Link]], area: tuple[int, int, int, int], rng: random.Random,
         lost: list[Link] | None = None) -> list[OwnEntity] | None:
    """All stretches again; the ones that found no way go first in the next round. `lost` gets the last one that did not."""
    order = sorted(ends, key=lambda t: abs(t[0].x - t[1].x) + abs(t[0].y - t[1].y) + rng.random())
    gates = []
    for a, b, k in order:
        d = a.direction.value // 4
        gates.append((((a.x + k.from_tile[0] + STEP[d][0], a.y + k.from_tile[1] + STEP[d][1]), d), ((b.x + k.to_tile[0], b.y + k.to_tile[1]), k.way)))
    todo = list(range(len(order)))
    for _ in range(4):
        now, ground, missed = list(es), _Ground(es, area), None
        for n in todo:
            a, b, k = order[n]
            (start, d), (goal, way) = gates[n]
            shut = {g[0][0] for m, g in enumerate(gates) if m != n} | {(g[1][0][0] - STEP[g[1][1]][0], g[1][0][1] - STEP[g[1][1]][1]) for m, g in enumerate(gates) if m != n and g[0][0] != g[1][0]}
            if start == goal:
                if d != way:
                    return None
                continue
            path = ground.way(start, d, goal, way, k.belt, shut - {start}, rng)
            if path is None:
                missed = n
                break
            for name, t, o, end in path:
                now.append(a.model_copy(update={"name": name, "x": t[0], "y": t[1], "width": 1, "height": 1, "direction": Direction21(o * 4), "io_type": end, "port": "", "uid": -1, "kept": False, "links": ()}))
            ground = _Ground(now, area)
        if missed is None:
            return now
        todo.remove(missed)
        todo.insert(0, missed)
    if lost is not None and missed is not None:
        lost.append(order[missed][2])
    return None


def _put_back(es: list[OwnEntity], gone: list[OwnEntity], area: tuple[int, int, int, int], rng: random.Random, free: set[int]) -> list[OwnEntity] | None:
    """Poles where they reach the most that is dark, then signs and lamps near their old places."""
    used = {t for e in es for t in tiles_of(e)}
    x0, y0, x1, y1 = area

    def room(e: OwnEntity) -> list[Tile]:
        return [(x, y) for x in range(x0, x1 - e.width + 1) for y in range(y0, y1 - e.height + 1)
                if all((x + i, y + j) not in used for i in range(e.width) for j in range(e.height))]

    def put(e: OwnEntity, t: Tile) -> None:
        new = e.model_copy(update={"x": t[0], "y": t[1]})
        es.append(new)
        used.update(tiles_of(new))

    needs = [e for e in es if e.role in ("primary", "inserter", "beacon", "roboport")]

    def lit(e: OwnEntity, t: Tile, n: OwnEntity) -> bool:
        m = (pole_reach(e)[0] - e.width) // 2
        return n.x < t[0] + e.width + m and n.x2 > t[0] - m and n.y < t[1] + e.height + m and n.y2 > t[1] - m

    poles = [e for e in gone if e.name in POLES]
    lines = any(p.name in POLES for p in [*es, *gone])  # without a pole all have power
    dark = [n for n in needs if lines and n.source not in free and not any(lit(p, (p.x, p.y), n) for p in es if p.name in POLES)]
    for e in poles:
        spots = room(e)
        if not spots:
            return None
        put(e, max(spots, key=lambda t: (sum(lit(e, t, n) for n in dark), -abs(t[0] - e.x) - abs(t[1] - e.y) + rng.random())))
        dark = [n for n in dark if not lit(e, (es[-1].x, es[-1].y), n)]
    if dark:
        return None
    for e in sorted(gone, key=lambda e: e.role != "roboport"):  # the big ones first
        if e.name not in POLES:
            spots = room(e)
            if lines and e.role == "roboport":  # it needs power where it goes
                spots = [t for t in spots if any(lit(p, (p.x, p.y), e.model_copy(update={"x": t[0], "y": t[1]})) for p in es if p.name in POLES)]
            if not spots:
                return None
            # near its old place; what needs power, where a pole reaches it
            put(e, min(spots, key=lambda t: (e.needs_power and not any(lit(p, (p.x, p.y), e.model_copy(update={"x": t[0], "y": t[1]})) for p in es if p.name in POLES),
                                             abs(t[0] - e.x) + abs(t[1] - e.y))))
    return es


def attempt(o: own.Own, es: list[OwnEntity], rng: random.Random, tighter: bool, across: bool, seconds: float) -> list[OwnEntity] | None:
    """One try of the squeeze: stretches picked by chance are taken out, the rest moves closer, they are laid again."""
    links, tails = links_of(es)
    w, h = max(e.x2 for e in es), max(e.y2 for e in es)
    share = rng.choice((0.15, 0.3, 0.6, 1.0))
    if rng.random() < 0.5:  # everything in one part of the layout
        cx, cy, r = rng.randrange(w), rng.randrange(h), rng.choice((4, 7, 12))
        chosen = [k for k in links if abs(es[k.start].x - cx) <= r and abs(es[k.start].y - cy) <= r or abs(es[k.end].x - cx) <= r and abs(es[k.end].y - cy) <= r]
        near = [i for i, e in enumerate(es) if e.role in ("pole", "scenery", "signpost") and abs(e.x - cx) <= r and abs(e.y - cy) <= r]
    else:
        chosen = [k for k in links if rng.random() < share]
        near = [i for i, e in enumerate(es) if e.role in ("pole", "scenery", "signpost") and rng.random() < share]
    if rng.random() < 0.3:
        near = [i for i in near if es[i].role != "pole"]
    gone = {i for k in chosen for i in k.loose} | set(near) | set(tails)
    names: dict[int, int] = {}
    for k in chosen:
        for i in (k.start, k.end):
            names.setdefault(i, len(names))
    opened = {k.start for k in chosen}
    left = [e.model_copy(update={"uid": names.get(i, -1), "open": i in opened}) for i, e in enumerate(es) if i not in gone]
    pairs = [(names[k.start], names[k.end]) for k in chosen]
    nodes = compact._nodes(left)
    axis = own._Pinned(nodes if across else compact._turned(nodes), False)
    size = own.box(es)[0 if across else 1]
    got = axis.squeeze(seconds, rng.randrange(1 << 30), True, most=size - tighter, pairs=pairs)
    if got is None:
        return None
    moved = compact._entities(got if across else compact._turned(got))
    by = {e.uid: e for e in moved if e.uid >= 0}
    if len(by) != len(names):
        return None
    x0, y0, x1, y1 = min(e.x for e in moved), min(e.y for e in moved), max(e.x2 for e in moved), max(e.y2 for e in moved)
    # Belts may go anywhere inside the box that is wanted now
    bw, bh = own.box(es)
    if across:
        y0, y1 = min(y0, min(e.y for e in es)), max(y1, max(e.y2 for e in es))
        x0, x1 = (x0, max(x1, min(o.width, x0 + bw - tighter)))
    else:
        x0, x1 = min(x0, min(e.x for e in es)), max(x1, max(e.x2 for e in es))
        y0, y1 = (y0, max(y1, min(o.height, y0 + bh - tighter)))
    area = (x0, y0, x1, y1)
    laid = _lay(moved, [(by[names[k.start]], by[names[k.end]], k) for k in chosen], area, rng)
    return _put_back(laid, [es[i] for i in near], area, rng, o.free) if laid is not None else None


def users(es: list[OwnEntity]) -> list[tuple]:
    """Who uses which line of belts; belts at the end of a line that nothing uses do not count."""
    return sorted(line[1:] for line in compact.belt_lines(es) if len(line) > 1)
