"""What stands in the way of a layout one tile narrower, taken out on purpose.

The squeeze of `own` is a set of rules "this stays at least so far right of that". When no narrower layout keeps them
all, there is a ring of rules that contradict each other. Every ring names what would have to give: a stretch of belt
(taken out and laid again by `reroute`), a pole, a lamp or a sign (put somewhere else). This takes one of them out and
looks again, until the rules can be met or only machines and arms are left in the ring.
"""

from __future__ import annotations

from collections import deque
import math
import random

from bp_studio import compact, own, reroute
from bp_studio.own import OwnEntity

Edge = tuple[int, int, int]  # x[b] - x[a] >= gap


def solve(count: int, edges: list[Edge]) -> tuple[list[int] | None, list[int]]:
    """The smallest places that keep every rule, or (None, the things of one ring of rules that cannot be kept)."""
    out: list[list[tuple[int, int]]] = [[] for _ in range(count)]
    for a, b, gap in edges:
        out[a].append((b, gap))
    far = [0] * count
    before = [-1] * count  # who pushed it there
    queue = deque(range(count))
    waiting = [True] * count
    pushes = 0
    while queue:
        a = queue.popleft()
        waiting[a] = False
        for b, gap in out[a]:
            if far[a] + gap > far[b]:
                far[b], before[b] = far[a] + gap, a
                pushes += 1
                if not pushes % count:  # a ring among those who pushed means the places grow without end
                    if ring := _ring(before):
                        return None, ring
                if not waiting[b]:
                    queue.append(b)
                    waiting[b] = True
    return far, []


def _ring(before: list[int]) -> list[int]:
    seen = [0] * len(before)
    for start in range(len(before)):
        k, path = start, []
        while k >= 0 and not seen[k]:
            seen[k] = start + 1
            path.append(k)
            k = before[k]
        if k >= 0 and seen[k] == start + 1:
            return path[path.index(k):]
    return []


class _Rules:
    """The rules of one axis for a layout with some things taken out."""

    def __init__(self, es: list[OwnEntity], across: bool, most: int, limit: int) -> None:
        nodes = compact._nodes(es)
        self.axis = own._Pinned(nodes if across else compact._turned(nodes), False)
        nodes = self.axis.nodes
        self.index = {i: n + 3 for n, i in enumerate(i for i in range(len(nodes)) if i not in self.axis.plain)}
        origin, low, high = 0, 1, 2
        edges: list[Edge] = [(high, low, -most), (origin, low, 0), (high, origin, -limit)]
        for i, v in self.index.items():
            n = nodes[i]
            edges += [(low, v, 0), (v, high, n.w)]
            port = getattr(n.e, "port", "")
            if port == "in" or (port == "out" and (n.d not in (1, 3) or n.e.role in own.PIPED)):
                edges += [(origin, v, n.x), (v, origin, -n.x)]
            elif port == "out":  # it may only move back along its line
                edges.append((v, origin, -n.x) if n.d == 1 else (origin, v, n.x))
        edges += [(self.index[i], self.index[j], gap) for (i, j), gap in self.axis.low.items() if i in self.index and j in self.index]
        self.edges = edges

    def places(self, rng: random.Random) -> tuple[list[compact._Node] | None, list[int]]:
        """The narrowed layout, or the places (in `es`) of what is in one ring that cannot be met."""
        count = len(self.index) + 3
        first, ring = solve(count, self.edges)
        nodes, axis = self.axis.nodes, self.axis
        if first is None:
            back = {v: i for i, v in self.index.items()}
            found = [back[v] for v in ring if v in back]
            inside = {(a, b) for a, b in zip(ring[1:] + ring[:1], ring)}
            for a, b, *_ in axis.runs:  # a rule of a run of plain belts is the belts' fault
                if (self.index.get(a), self.index.get(b)) in inside:
                    found += [k for k, ends in axis.run_at.items() if ends == (a, b)]
            return None, found
        # The furthest places keep every rule as well, and so does any mix of the two
        last, _ = solve(count, [(b, a, gap) for a, b, gap in self.edges])
        x = first
        if last is not None:
            t, up = rng.choice((0.0, 1.0, rng.random())), rng.random()
            x = [math.floor((1 - t) * (a - first[0]) + t * (last[0] - b) + up) for a, b in zip(first, last)]
        at = {i: x[v] - x[0] for i, v in self.index.items()}
        out = [compact._Node(n.e, at[i], n.y, n.w, n.h, n.d, n.ports) for i, n in enumerate(nodes) if i in at]
        for a, b, row, like, d, pipe in axis.runs:
            name = "pipe" if pipe else compact.BELT_OF[like.name]
            plain = like.model_copy(update={"name": name, "width": 1, "height": 1, "io_type": None, "port": "", "uid": -1, "open": False, "kept": False, "links": ()})
            out += [compact._Node(plain, t, row, 1, 1, d) for t in range(at[a] + nodes[a].w, at[b])]
        return out, []


def narrow(es: list[OwnEntity], links: list[reroute.Link], tails: list[int], across: bool, width: int,
           rng: random.Random,
           also: set[int] = frozenset(), loose_too: set[int] = frozenset(), rounds: int = 40) -> tuple[list[OwnEntity], list[tuple[OwnEntity, OwnEntity, reroute.Link]], list[int]] | None:
    """A layout one tile narrower (or lower) than now, the stretches that have to be laid again, and what was taken out."""
    link_of = {i: n for n, k in enumerate(links) for i in k.loose}
    size = own.box(es)[0 if across else 1]
    limit = max(e.x2 if across else e.y2 for e in es)
    ripped: set[int] = set(also)
    lifted: set[int] = set(tails) | set(loose_too)
    for _ in range(rounds):
        out = lifted | {i for n in ripped for i in links[n].loose}
        names: dict[int, int] = {}
        for n in ripped:
            for i in (links[n].start, links[n].end):
                names.setdefault(i, len(names))
        opened = {links[n].start for n in ripped}
        keep = [i for i in range(len(es)) if i not in out]
        left = [reroute.marked(es[i], names, opened, i) for i in keep]
        got, ring = _Rules(left, across, size - 1, limit).places(rng)
        if got is None:
            culprits: list[tuple[str, int]] = []
            for k in ring:
                i = keep[k]
                if i in link_of:
                    culprits.append(("link", link_of[i]))
                elif es[i].role in ("pole", "scenery", "signpost", "roboport"):
                    culprits.append(("thing", i))
            if not culprits:
                return None
            kind, n = rng.choice(culprits)
            (ripped if kind == "link" else lifted).add(n)
            continue
        moved = compact._entities(got if across else compact._turned(got))
        by = {e.uid: e for e in moved if e.uid >= 0}
        if len(by) != len(names):
            return None
        return moved, [(by[names[links[n].start]], by[names[links[n].end]], links[n]) for n in sorted(ripped)], sorted(lifted - set(tails))
    return None
