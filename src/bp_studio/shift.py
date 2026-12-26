"""The search for a smaller layout of a player's blueprint. One try is one of three:

- a tile is taken off the width or the height, and what blocks it is taken out and laid again (`blocking`);
- some stretches of belt, picked by chance, are laid again while the rest is squeezed (`reroute`);
- machines are moved together with what belongs to them, and the belts between them laid again.

A group is what cannot come apart: a machine, its arms, the belt tiles those arms touch, the other machine an arm
reaches, the pipes it stands on. One try moves a group (or a few, or everything past a line) by a tile or two, takes
out the stretches of belt that no longer fit and lays them again. It moves in both directions at once, which the
squeeze of `own` cannot.
"""

from __future__ import annotations

import math
import random
import time
from collections.abc import Callable

from bp_studio import blocking, compact, own, reroute, signals
from bp_studio.flow import UNDERGROUND_SPAN
from bp_studio.models import Direction21
from bp_studio.own import STEP, OwnEntity, Port, Tile
from bp_studio.pieces import tiles_of

LOOSE_ROLES = ("pole", "scenery", "signpost", "roboport")  # taken out and put somewhere else
POWERED = ("primary", "inserter", "beacon", "roboport")
NARROW, SQUEEZE = 0.6, 0.25  # shares of the tries that take a tile off and that squeeze with `reroute`; the rest move things about


def _groups(es: list[OwnEntity], loose: set[int]) -> list[int]:
    """For every thing the number of its group; -1 for loose belts, poles, lamps and signs."""
    group = list(range(len(es)))

    def root(i: int) -> int:
        while group[i] != i:
            group[i] = group[group[i]]
            i = group[i]
        return i

    def join(i: int, j: int) -> None:
        group[root(i)] = root(j)

    at = {t: i for i, e in enumerate(es) for t in tiles_of(e)}
    nxt, _ = own._chain(es)
    ports: dict[Tile, int] = {}  # tile a machine takes a fluid from or gives it to
    for i, e in enumerate(es):
        if e.role == "inserter":
            reach = 2 if e.name == "long-handed-inserter" else 1
            dx, dy = STEP[e.direction.value // 4]
            for way in (reach, -reach):
                j = at.get((e.x + dx * way, e.y + dy * way))
                if j is not None and es[j].role not in LOOSE_ROLES:
                    join(i, j)
        elif e.recipe and e.name in own.MACHINES:
            for kind in ("input", "output"):
                for x, y, _ in own.get_fluidbox_ports(e.name, e.x, e.y, e.direction.value, kind, e.mirror):
                    ports[x, y] = i
        elif e.name in UNDERGROUND_SPAN and e.io_type == "input" and nxt.get(i) and i not in loose:
            join(i, nxt[i][0])
    for i, e in enumerate(es):
        if e.role != "pipe":
            continue
        for dx, dy in STEP:
            j = at.get((e.x + dx, e.y + dy))
            if j is not None and es[j].role == "pipe":
                join(i, j)
        if (e.x, e.y) in ports:
            join(i, ports[e.x, e.y])
        if e.name == "pipe-to-ground":  # the other end of the tunnel lies behind it
            dx, dy = STEP[e.direction.value // 4]
            for k in range(1, own.compact.PIPE_TUNNEL_REACH + 1):
                j = at.get((e.x - dx * k, e.y - dy * k))
                if j is not None and es[j].name == "pipe-to-ground":
                    join(i, j)
                    break
    for i, e in enumerate(es):
        if e.role not in ("tank", "pump"):
            continue
        for x, y, d in own.pipe_openings(e.name, e.x, e.y, e.direction.value):
            j = at.get((x + STEP[d // 4][0], y + STEP[d // 4][1]))
            if j is not None and (es[j].role in own.PIPED or es[j].recipe):
                join(i, j)
    return [-1 if i in loose or e.role in LOOSE_ROLES else root(i) for i, e in enumerate(es)]


def _beacons(es: list[OwnEntity]) -> dict[int, int]:
    """Machine (its place in the player's blueprint) -> beacons that reach it."""
    reach = compact.BEACON_REACH
    beacons = [e for e in es if e.role == "beacon"]
    if not beacons:
        return {}
    return {m.source: sum(m.x < b.x2 + reach and m.x2 > b.x - reach and m.y < b.y2 + reach and m.y2 > b.y - reach for b in beacons) for m in es if m.recipe}


def _score(es: list[OwnEntity]) -> float:
    """Lower is better: the area first, then how close an outer line is to being empty, then the belts."""
    x0, y0 = min(e.x for e in es), min(e.y for e in es)
    x1, y1 = max(e.x2 for e in es), max(e.y2 for e in es)
    edge = [0, 0, 0, 0]
    belts = 0
    for e in es:
        if e.name in own.SPEED:
            belts += 1
        if e.role in LOOSE_ROLES:
            continue
        if e.x == x0:
            edge[0] += e.height
        if e.x2 == x1:
            edge[1] += e.height
        if e.y == y0:
            edge[2] += e.width
        if e.y2 == y1:
            edge[3] += e.width
    return 100.0 * (x1 - x0) * (y1 - y0) + sum(600.0 / (1 + n) - 10.0 * n for n in edge) * -1.0 + 4.0 * belts


class _State:
    """A layout and what is needed to move parts of it."""

    def __init__(self, es: list[OwnEntity]) -> None:
        self.es = es
        self.links, tails = reroute.links_of(es)
        self.tails = set(tails)
        loose = {i for k in self.links for i in k.loose} | self.tails
        self.group = _groups(es, loose)
        self.members: dict[int, list[int]] = {}
        for i, g in enumerate(self.group):
            if g >= 0:
                self.members.setdefault(g, []).append(i)
        self.at = {t: i for i, e in enumerate(es) for t in tiles_of(e)}
        self.link_of = {i: n for n, k in enumerate(self.links) for i in k.loose}
        self.score = _score(es)


def _choose(s: _State, rng: random.Random) -> tuple[set[int], int, int]:
    """Which groups move, and where to. Half of the tries pull one group, the others a whole part of the layout."""
    es = s.es
    x0, y0 = min(e.x for e in es), min(e.y for e in es)
    x1, y1 = max(e.x2 for e in es), max(e.y2 for e in es)
    dx, dy = rng.choice(STEP)
    kind = rng.random()
    keys = list(s.members)
    if kind < 0.35:  # what is on an outer line goes inwards, and pushes what is in its way
        return _push(s, dx, dy, (x0, y0, x1, y1)), dx, dy
    kind = rng.random()
    if kind < 0.45:
        g = rng.choice(keys)
        if rng.random() < 0.35:  # further, or slantwise
            dx, dy = rng.randint(-3, 3), rng.randint(-3, 3)
        return {g}, dx, dy
    if kind < 0.65:  # a few that are near each other
        e = es[rng.choice(s.members[rng.choice(keys)])]
        r = rng.choice((2, 4, 7))
        return {s.group[i] for i, o in enumerate(es) if s.group[i] >= 0 and abs(o.x - e.x) <= r and abs(o.y - e.y) <= r}, dx, dy
    if kind < 0.95:  # everything past a line comes one step back over it
        if dx:
            line = rng.randrange(x0 + 1, x1)
            far = {g for g, m in s.members.items() if (min(es[i].x for i in m) >= line if dx < 0 else max(es[i].x2 for i in m) <= line)}
        else:
            line = rng.randrange(y0 + 1, y1)
            far = {g for g, m in s.members.items() if (min(es[i].y for i in m) >= line if dy < 0 else max(es[i].y2 for i in m) <= line)}
        return far, dx, dy
    return set(), 0, 0  # only belts are laid another way


def _push(s: _State, dx: int, dy: int, area: tuple[int, int, int, int]) -> set[int]:
    """The groups on the side that (dx, dy) leads away from, and every group they would run into."""
    es = s.es
    x0, y0, x1, y1 = area
    on = (lambda e: e.x == x0) if dx > 0 else (lambda e: e.x2 == x1) if dx < 0 else (lambda e: e.y == y0) if dy > 0 else (lambda e: e.y2 == y1)
    chosen = {s.group[i] for i, e in enumerate(es) if s.group[i] >= 0 and on(e)}
    queue = list(chosen)
    while queue:
        for i in s.members[queue.pop()]:
            for x, y in tiles_of(es[i]):
                j = s.at.get((x + dx, y + dy))
                if j is not None and s.group[j] >= 0 and s.group[j] not in chosen:
                    chosen.add(s.group[j])
                    queue.append(s.group[j])
    return chosen


def _move(o: own.Own, s: _State, rng: random.Random, homes: dict[int, int]) -> list[OwnEntity] | None:
    es = s.es
    chosen, dx, dy = _choose(s, rng)
    x0, y0 = min(e.x for e in es), min(e.y for e in es)
    x1, y1 = max(e.x2 for e in es), max(e.y2 for e in es)
    # A group with an entry stays; one with an exit keeps its line and does not move further along than it was
    for g in list(chosen):
        for i in s.members[g]:
            e = es[i]
            if e.port == "in" and (dx or dy):
                chosen.discard(g)
            elif e.port == "out" and (dy or e.direction.value // 4 not in (1, 3) or e.role == "pipe"
                                      or (e.x + dx - homes[e.source]) * (1 if e.direction == Direction21.EAST else -1) > 0):
                chosen.discard(g)
    moving = {i for g in chosen for i in s.members[g]}
    # A stretch with both ends on the way moves with them
    for k in s.links:
        if k.start in moving and k.end in moving:
            moving.update(k.loose)
    new: dict[int, OwnEntity] = {i: es[i].model_copy(update={"x": es[i].x + dx, "y": es[i].y + dy}) for i in moving} if dx or dy else {}
    taken: set[Tile] = set()
    for e in new.values():
        if e.x < x0 or e.y < y0 or e.x2 > x1 or e.y2 > y1:
            return None
        taken.update(tiles_of(e))
    ripped = {n for n, k in enumerate(s.links) if (k.start in new) != (k.end in new)}
    out: set[int] = set(s.tails)
    near: set[int] = set()
    for t in taken:
        j = s.at.get(t)
        if j is None or j in new:
            continue
        if es[j].role in LOOSE_ROLES:
            near.add(j)
        elif j in s.link_of:
            ripped.add(s.link_of[j])
        elif j not in s.tails:
            return None
    # Some stretches close by are laid again as well, to get out of the way
    if s.links and (not new or rng.random() < 0.5):
        spot = rng.choice(list(taken)) if taken else (rng.randrange(x0, x1), rng.randrange(y0, y1))
        r = rng.choice((2, 3, 5))
        close = [n for n, k in enumerate(s.links) if any(abs(es[i].x - spot[0]) <= r and abs(es[i].y - spot[1]) <= r for i in (k.start, k.end, *k.loose))]
        ripped.update(rng.sample(close, min(len(close), rng.choice((1, 2, 3, 6)))))
    if not new and not ripped:
        return None
    for n in ripped:
        out.update(s.links[n].loose)
    # Poles, lamps and signs that stand in the way, and now and then ones close by
    for i, e in enumerate(es):
        if e.role in LOOSE_ROLES and (any(t in taken for t in tiles_of(e)) or taken and rng.random() < 0.08):
            near.add(i)
    out |= near
    names: dict[int, int] = {}
    for n in ripped:
        for i in (s.links[n].start, s.links[n].end):
            names.setdefault(i, len(names))
    opened = {s.links[n].start for n in ripped}
    left, by = [], {}
    for i, e in enumerate(es):
        if i in out:
            continue
        e = reroute.marked(new.get(i, e), names, opened, i)
        if i in names:
            by[i] = e
        left.append(e)
    if len({t for e in left for t in tiles_of(e)}) != sum(e.width * e.height for e in left):
        return None
    area = (x0, y0, x1, y1)
    laid = reroute._lay(left, [(by[s.links[n].start], by[s.links[n].end], s.links[n]) for n in sorted(ripped)], area, rng)
    if laid is None:
        return None
    return reroute._put_back(laid, [es[i] for i in sorted(near, key=lambda i: es[i].role != "pole")], area, rng, o.free)


def _around(s: _State, spot: Tile, r: int) -> tuple[list[int], list[int]]:
    """Stretches with an end or a tile near the spot, and the poles, lamps and signs there."""
    es = s.es

    def near(i: int) -> bool:
        return abs(es[i].x - spot[0]) <= r and abs(es[i].y - spot[1]) <= r

    return ([n for n, k in enumerate(s.links) if any(near(i) for i in (k.start, k.end, *k.loose))],
            [i for i, e in enumerate(es) if e.role in LOOSE_ROLES and near(i)])


def _narrow(o: own.Own, s: _State, rng: random.Random) -> list[OwnEntity] | None:
    """One tile off the width or the height: what blocks it is taken out, the rest closes up, the belts are laid again.
    A stretch that finds no way gets room: what is close to its ends is taken out as well, and all is tried again."""
    es = s.es
    across = rng.random() < 0.5
    also: set[int] = set()
    things: set[int] = set()
    share = rng.choice((0.0, 0.5, 1.0))  # poles and lamps are put back anyway: they need not stand in the way
    things.update(i for i, e in enumerate(es) if e.role in ("pole", "scenery", "roboport") and rng.random() < share)
    if s.links and rng.random() < 0.5:
        close, _ = _around(s, (es[(at := rng.choice(s.links).start)].x, es[at].y), rng.choice((3, 5, 8)))
        also.update(rng.sample(close, min(len(close), rng.choice((2, 4, 8)))))
    x0, y0, x1, y1 = min(e.x for e in es), min(e.y for e in es), max(e.x2 for e in es), max(e.y2 for e in es)
    for turn in range(3):
        got = blocking.narrow(es, s.links, sorted(s.tails), across, 1, rng, also, things)
        if got is None:
            return None
        moved, ends, lifted = got
        # The new ways have to fit in the box that is wanted: as it is now, one tile less on this side
        if across:
            left = min(e.x for e in moved)
            area = (left, y0, left + x1 - x0 - 1, y1)
        else:
            top = min(e.y for e in moved)
            area = (x0, top, x1, top + y1 - y0 - 1)
        lost: list[reroute.Link] = []
        laid = reroute._lay(moved, ends, area, rng, lost)
        if laid is not None:
            return reroute._put_back(laid, [es[i] for i in sorted(lifted, key=lambda i: es[i].role != "pole")], area, rng, o.free)
        if not lost or turn == 2:
            return None
        e = es[rng.choice((lost[0].start, lost[0].end))]
        close, loose = _around(s, (e.x, e.y), 3 + 2 * turn)
        also.update(rng.sample(close, min(len(close), 3 + 3 * turn)))
        things.update(loose)
    return None


def search(o: own.Own, es: list[OwnEntity], works: Callable[[list[OwnEntity]], tuple[list[Port], float] | None], seconds: float, seed: int = 0,
           stop: Callable[[], bool] = lambda: False, tell: Callable[[list[OwnEntity]], None] = lambda _: None) -> tuple[list[OwnEntity], tuple[list[Port], float] | None]:
    """Tries until the time is up. A layout that is a little worse is sometimes taken, to get past a dead end.
    Every smaller layout has to pass `works` (the simulator) before it counts."""
    rng = random.Random(seed)
    begin = time.perf_counter()
    end = begin + seconds
    lines = reroute.users(es)
    homes = {e.source: e.x for e in o.entities if e.port == "out"}
    reached = _beacons(es)
    lit = sum(e.role in POWERED and id(e) in own.powered(o, es) for e in es)
    best, proof = es, None
    now = _State(es)
    since = 0
    while time.perf_counter() < end and not stop():
        since += 1
        if since > 3_000:  # nothing smaller for long: back to the best one
            now, since = _State(best), 0
        r = rng.random()
        if r < NARROW:
            new = _narrow(o, now, rng)
        elif r < NARROW + SQUEEZE:
            new = reroute.attempt(o, now.es, rng, rng.random() < 0.7, rng.random() < 0.5, 0.4)
        else:
            new = _move(o, now, rng, homes)
        if new is None:
            continue
        score = _score(new)
        heat = 15.0 + 80.0 * max(0.0, (end - time.perf_counter()) / seconds)
        if score > now.score - heat * math.log(1.0 - rng.random()):
            continue
        if not compact._sound(new) or reroute.users(new) != lines:
            continue
        if any(n < reached[m] for m, n in _beacons(new).items()) or not signals.holds(o.entities, new):
            continue
        powered = own.powered(o, new)
        if sum(e.role in POWERED and id(e) in powered for e in new) < lit:
            continue
        state = _State(new)
        if own._cost(new)[0] < own._cost(best)[0]:
            ok = works(new)
            if ok is None:
                continue
            best, proof, since = new, ok, 0
            tell(best)
        now = state
    return best, proof
