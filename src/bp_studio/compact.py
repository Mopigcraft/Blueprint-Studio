"""Pull a finished layout together, the way a chip layout is compacted.

Straight belts, pipes and tunnels are springs: they may get shorter or longer. Everything else keeps its neighbours: an
inserter its two ends, a bend its belts, a machine its pipes, its beacons and its power pole. A solver finds the narrowest
layout that keeps all of this, then the same is done for the height. Nothing is connected in a new way, so the factory
makes exactly as much as before.
"""

from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
import math
import random
import time
from typing import Any

from ortools.sat.python import cp_model

try:
    from ortools.graph.python.min_cost_flow import SimpleMinCostFlow
except ImportError:
    SimpleMinCostFlow = None  # browser (Pyodide) falls back to `cp_model` (HiGHS)

from bp_studio.catalog import ALL_POLES as POLES, BELTS, MACHINES, PIPE_TUNNEL_REACH, get_fluidbox_ports, pipe_openings, pole_reach
from bp_studio.flow import BELT_NAMES, SPLITTER_NAMES, UNDERGROUND_SPAN, check_fluids
from bp_studio.models import BlueprintVariant, Direction21, PlacedEntity
from bp_studio.pieces import tiles_of
from bp_studio.signals import COPPER, reach

Tile = tuple[int, int]
N, E, S, W = range(4)
STEP = ((0, -1), (1, 0), (0, 1), (-1, 0))
MIRROR = (W, S, E, N)  # directions after x and y change places
BELT_OF = {name: b.belt_name for b in BELTS.values() for name in (b.belt_name, b.underground_name, b.splitter_name)}
BEACON_REACH = 3


@dataclass
class _Node:
    """One entity with its place along the axis that is being shortened (always called x here)."""

    e: PlacedEntity
    x: int
    y: int
    w: int
    h: int
    d: int
    ports: list[tuple[int, int, int]] = field(default_factory=list)  # tile outside the machine, relative; direction


def _turned(nodes: list[_Node]) -> list[_Node]:
    return [_Node(n.e, n.y, n.x, n.h, n.w, MIRROR[n.d], [(b, a, MIRROR[d]) for a, b, d in n.ports]) for n in nodes]


def _nodes(entities: list[PlacedEntity]) -> list[_Node]:
    out = []
    for e in entities:
        n = _Node(e, e.x, e.y, e.width, e.height, e.direction.value // 4)
        if e.recipe and e.name in MACHINES:
            for kind in ("input", "output"):
                for x, y, d in get_fluidbox_ports(e.name, e.x, e.y, e.direction.value, kind, getattr(e, "mirror", False)):
                    n.ports.append((x - e.x, y - e.y, d // 4))
        elif e.name in ("pump", "storage-tank") and hasattr(e, "source"):  # of a player; the pumps of our bus stay as they were
            for x, y, d in pipe_openings(e.name, e.x, e.y, e.direction.value):
                n.ports.append((x - e.x + STEP[d // 4][0], y - e.y + STEP[d // 4][1], d // 4))
        out.append(n)
    return out


class _Axis:
    """The constraints of one direction."""

    def __init__(self, nodes: list[_Node], walls: bool) -> None:
        self.nodes = nodes
        self.walls = walls  # entries and exits sit on the two walls of this axis
        self.width = max(n.x + n.w for n in nodes)
        self.at: dict[Tile, int] = {}
        for i, n in enumerate(nodes):
            for a in range(n.w):
                for b in range(n.h):
                    self.at[n.x + a, n.y + b] = i
        self.low: dict[tuple[int, int], int] = {}  # (i, j) -> x[j] - x[i] is at least this
        self.runs: list[tuple[int, int, int, PlacedEntity, int, bool]] = []  # left, right, row, like, direction, pipe
        self.plain: set[int] = set()
        self.run_at: dict[int, tuple[int, int]] = {}  # plain belt or pipe -> the two ends of its run
        self._belts()
        self._pipes()
        self._inserters()
        self._power_and_beacons()
        self._wires()
        self._order()

    # -- building blocks --
    def least(self, i: int, j: int, gap: int) -> None:
        if i != j:
            self.low[i, j] = max(self.low.get((i, j), -10**6), gap)

    def rigid(self, i: int, j: int) -> None:
        gap = self.nodes[j].x - self.nodes[i].x
        self.least(i, j, gap)
        self.least(j, i, -gap)

    def _is_belt(self, i: int | None) -> bool:
        return i is not None and (self.nodes[i].e.name in BELT_NAMES or self.nodes[i].e.name in SPLITTER_NAMES or self.nodes[i].e.name in UNDERGROUND_SPAN)

    def _partner(self, i: int) -> int | None:
        """The other end of a tunnel, seen from its entrance."""
        n = self.nodes[i]
        dx, dy = STEP[n.d]
        for k in range(1, UNDERGROUND_SPAN[n.e.name] + 1):
            j = self.at.get((n.x + dx * k, n.y + dy * k))
            if j is not None and self.nodes[j].e.name == n.e.name and self.nodes[j].d == n.d:
                return j if self.nodes[j].e.io_type == "output" else None
        return None

    def _belts(self) -> None:
        feeds: dict[int, list[tuple[int, int]]] = defaultdict(list)  # belt -> (next belt, row or column of the contact)
        fed_by: dict[int, list[int]] = defaultdict(list)
        tunnels: list[tuple[int, int]] = []
        for i, n in enumerate(self.nodes):
            if not self._is_belt(i):
                continue
            if n.e.name in UNDERGROUND_SPAN and n.e.io_type == "input":
                j = self._partner(i)
                if j is not None:
                    tunnels.append((i, j))
                continue
            dx, dy = STEP[n.d]
            for a in range(n.w):
                for b in range(n.h):
                    t = (n.x + a + dx, n.y + b + dy)
                    j = self.at.get(t)
                    if j is None or j == i or not self._is_belt(j) or self.nodes[j].d == (n.d + 2) % 4:
                        continue
                    m = self.nodes[j]
                    if m.e.name in SPLITTER_NAMES and m.d != n.d:
                        continue
                    if m.e.name in UNDERGROUND_SPAN and m.e.io_type == "output" and m.d == n.d:
                        continue
                    feeds[i].append((j, t[1] if dx else t[0]))
                    fed_by[j].append(i)
        flat = (E, W)
        for i, n in enumerate(self.nodes):
            if n.e.name in BELT_NAMES and n.d in flat and len(feeds[i]) == 1 and len(fed_by[i]) == 1 and self.nodes[fed_by[i][0]].d == n.d and not getattr(n.e, "kept", False):
                if not (self.walls and n.x in (0, self.width - 1)):
                    self.plain.add(i)
        for i, n in enumerate(self.nodes):
            if self._is_belt(i) and not feeds[i] and not (n.e.name in UNDERGROUND_SPAN and n.e.io_type == "input"):
                self._dead_end(i)
        for i, j in tunnels:
            a, b = self.nodes[i], self.nodes[j]
            if a.d in flat:
                left, right = (i, j) if a.d == E else (j, i)
                self.least(left, right, 1)
                self.least(right, left, -UNDERGROUND_SPAN[a.e.name])
            else:
                self.rigid(i, j)
                self._keep_out(i, j, {a.e.name})
        for i, n in enumerate(self.nodes):
            if i in self.plain:
                continue
            for j, row in feeds[i]:
                if n.d not in flat:
                    self.rigid(i, j)
                    continue
                inside = []
                while j in self.plain:
                    inside.append(j)
                    j = feeds[j][0][0]
                left, right = (i, j) if n.d == E else (j, i)
                like = self.nodes[inside[0]].e if inside else n.e
                self._run(left, right, row, like, n.d, inside, False)

    def _run(self, left: int, right: int, row: int, like: PlacedEntity, d: int, inside: list[int], pipe: bool) -> None:
        self.least(left, right, self.nodes[left].w)
        self.runs.append((left, right, row, like, d, pipe))
        for k in inside:
            self.run_at[k] = (left, right)

    def _dead_end(self, i: int) -> None:
        """A belt that leads nowhere must not come to touch another belt: its items would run onto it."""
        n = self.nodes[i]
        dx, dy = STEP[n.d]
        for k, m in enumerate(self.nodes):
            if k == i or not self._is_belt(k):
                continue
            if dx and m.y < n.y + n.h and n.y < m.y + m.h and (m.x - n.x) * dx > 0:
                left, right = (i, k) if dx > 0 else (k, i)
                apart = self.nodes[right].x - self.nodes[left].x
                self.least(left, right, min(apart, self.nodes[left].w + 1))
            elif dy and m.y <= (n.y + n.h if dy > 0 else n.y - 1) < m.y + m.h:
                if m.x + m.w <= n.x:
                    self.least(k, i, m.w)
                elif n.x + n.w <= m.x:
                    self.least(i, k, n.w)
                else:
                    self.rigid(i, k)

    def _keep_out(self, i: int, j: int, names: set[str]) -> None:
        """Nothing of the same kind may get between the two ends of a tunnel that crosses this axis."""
        a, b = self.nodes[i], self.nodes[j]
        low, high = sorted((a.y, b.y))
        for k, n in enumerate(self.nodes):
            if k not in (i, j) and n.e.name in names and low < n.y < high and n.x != a.x:
                self._stay_on_side(k, i)

    def _stay_on_side(self, i: int, j: int) -> None:
        left, right = (i, j) if self.nodes[i].x < self.nodes[j].x else (j, i)
        self.least(left, right, 1)

    def _pipes(self) -> None:
        opening: dict[tuple[int, int, int], tuple[int, int]] = {}  # own tile, direction -> node, offset of the tile in it
        for i, n in enumerate(self.nodes):
            if n.e.name == "pipe":
                for d in range(4):
                    opening[n.x, n.y, d] = (i, 0)
            elif n.e.name == "pipe-to-ground":
                opening[n.x, n.y, n.d] = (i, 0)
            for a, b, d in n.ports:
                dx, dy = STEP[d]
                opening[n.x + a - dx, n.y + b - dy, d] = (i, a - dx)
        joined: dict[int, dict[int, int]] = defaultdict(dict)  # pipe -> direction -> neighbour
        net = list(range(len(self.nodes)))  # machines get one more net per opening, see spot()

        def root(k: int) -> int:
            while net[k] != k:
                net[k] = net[net[k]]
                k = net[k]
            return k

        spots: dict[tuple[int, int, int], int] = {}

        def spot(x: int, y: int, d: int) -> int:
            i = opening[x, y, d][0]
            if self.nodes[i].e.name in ("pipe", "pipe-to-ground"):
                return i
            if (x, y, d) not in spots:
                spots[x, y, d] = len(net)
                net.append(len(net))
            return spots[x, y, d]

        links = []
        for (x, y, d), (i, _) in opening.items():
            dx, dy = STEP[d]
            other = opening.get((x + dx, y + dy, (d + 2) % 4))
            if other:
                net[root(spot(x, y, d))] = root(spot(x + dx, y + dy, (d + 2) % 4))
                if self.nodes[i].e.name == "pipe":
                    joined[i][d] = other[0]
                if d in (E, S):
                    links.append((i, other[0], d, (x, y)))
        tunnels = []
        for i, n in enumerate(self.nodes):
            if n.e.name != "pipe-to-ground":
                continue
            dx, dy = STEP[n.d]
            for k in range(1, PIPE_TUNNEL_REACH + 1):
                j = self.at.get((n.x - dx * k, n.y - dy * k))
                if j is None or self.nodes[j].e.name != "pipe-to-ground" or self.nodes[j].d % 2 != n.d % 2:
                    continue
                if self.nodes[j].d != n.d and i < j:
                    tunnels.append((i, j))
                    net[root(i)] = root(j)
                break
        for i, j in tunnels:
            if self.nodes[i].d in (E, W):
                left, right = (i, j) if self.nodes[i].x < self.nodes[j].x else (j, i)
                self.least(left, right, 1)
                self.least(right, left, -PIPE_TUNNEL_REACH)
            else:
                self.rigid(i, j)
                self._keep_out(i, j, {"pipe-to-ground"})
        for i, n in enumerate(self.nodes):
            marked = getattr(n.e, "kept", False) or getattr(n.e, "port", "") or n.e.icon_name  # an entry, or wired: it stays
            if n.e.name == "pipe" and set(joined[i]) == {E, W} and not marked and not (self.walls and n.x in (0, self.width - 1)):
                self.plain.add(i)
        for i, j, d, (_, y) in links:
            if d == S:
                self.rigid(i, j)
                continue
            if i in self.plain:
                continue  # counted from the left end of its run
            inside = []
            while j in self.plain:
                inside.append(j)
                j = joined[j][E]
            like = self.nodes[inside[0]].e if inside else next(
                (self.nodes[k].e for k in (i, j) if self.nodes[k].e.name in ("pipe", "pipe-to-ground")), None
            )
            if like is None:
                self.rigid(i, j)  # two machines joined directly
                continue
            self._run(i, j, y, like, E, inside, True)
        # Pipes and connections of different fluids must not touch
        self.gap_after: set[tuple[int, int, int]] = set()
        rows: dict[tuple[int, int], list[tuple[int, int, int, int, int]]] = defaultdict(list)  # (row, N or S) -> openings
        for (x, y, d), (i, off) in opening.items():
            if d in (N, S):
                a, b = (i, i) if i not in self.plain else self.run_at[i]
                rows[y, d].append((x, root(spot(x, y, d)), a, b, off if i not in self.plain else -1))
        for (y, d), upper in rows.items():
            if d != S:
                continue
            for x1, net1, a1, b1, off1 in upper:
                for x2, net2, a2, b2, off2 in rows.get((y + 1, N), []):
                    if net1 == net2 or x1 == x2:
                        continue
                    if x1 < x2:
                        self._before(a1 if off1 >= 0 else b1, off1, a2, off2)
                    else:
                        self._before(a2 if off2 >= 0 else b2, off2, a1, off1)
        self.side = {(x, y, d): root(spot(x, y, d)) for (x, y, d) in opening if d in (E, W)}

    def _before(self, i: int, off_i: int, j: int, off_j: int) -> None:
        """An opening of i stays left of an opening of j. Offset -1: a run of plain pipes that ends at i or starts at j."""
        last = off_i if off_i >= 0 else -1  # a run reaches up to the tile before its right end
        first = off_j if off_j >= 0 else self.nodes[j].w
        self.least(i, j, last + 1 - first)

    def _inserters(self) -> None:
        on_run: dict[tuple[int, int, int], list[tuple[int, int]]] = defaultdict(list)  # run -> inserters, belt in front or behind
        for i, n in enumerate(self.nodes):
            if n.e.role != "inserter":
                continue
            reach = 2 if n.e.name == "long-handed-inserter" else 1
            dx, dy = STEP[n.d]
            for way in (1, -1):
                j = self.at.get((n.x + dx * reach * way, n.y + dy * reach * way))
                if j is None:
                    continue
                m = self.nodes[j]
                if dx or not (m.e.recipe or j in self.plain):
                    self.rigid(i, j)
                elif m.e.recipe:
                    self.least(j, i, 0)
                    self.least(i, j, 1 - m.w)
                else:  # anywhere along the straight belt
                    left, right = self.run_at[j]
                    self.least(left, i, self.nodes[left].w)
                    self.least(i, right, 1)
                    on_run[left, right, m.y].append((i, way))
        # One puts things on the belt, the other takes them off: it has to stay further down the belt
        for users in on_run.values():
            for i, way in users:
                for j, other in users:
                    gap = self.nodes[j].x - self.nodes[i].x
                    if way != other and gap >= 0:
                        self.least(i, j, min(gap, 1))
                        if gap == 0:
                            self.least(j, i, 0)

    def _power_and_beacons(self) -> None:
        poles = [i for i, n in enumerate(self.nodes) if n.e.role == "pole" and n.e.name in POLES]
        powered = [i for i, n in enumerate(self.nodes) if n.e.role in ("primary", "sub_craft", "inserter", "beacon", "roboport", "pump") or getattr(n.e, "needs_power", False)]
        for i in powered:
            n = self.nodes[i]
            best = None
            for p in poles:
                q = self.nodes[p]
                m = (pole_reach(q.e)[0] - q.w) // 2
                if n.x < q.x + q.w + m and n.x + n.w > q.x - m and n.y < q.y + q.h + m and n.y + n.h > q.y - m:
                    off = abs(2 * n.x + n.w - 2 * q.x - q.w)
                    best = min(best or (off, p, m), (off, p, m))
            if best:
                _, p, m = best
                self.least(i, p, -(self.nodes[p].w + m - 1))
                self.least(p, i, -(m + n.w - 1))
        # A tree of wires that is enough to join all poles
        links = []
        for k, i in enumerate(poles):
            for j in poles[:k]:
                a, b = self.nodes[i], self.nodes[j]
                reach = min(pole_reach(a.e)[1], pole_reach(b.e)[1])
                ax, ay, bx, by = a.x + a.w / 2, a.y + a.h / 2, b.x + b.w / 2, b.y + b.h / 2
                if math.hypot(ax - bx, ay - by) <= reach:
                    links.append((math.hypot(ax - bx, ay - by), i, j, math.sqrt(reach**2 - (ay - by) ** 2), (a.w - b.w) / 2))
        group = {i: i for i in poles}

        def root(i: int) -> int:
            while group[i] != i:
                i = group[i]
            return i

        for _, i, j, most, shift in sorted(links):
            if root(i) != root(j):
                group[root(i)] = root(j)
                # |x[i] - x[j] + shift| <= most
                self.least(j, i, math.ceil(-most - shift - 1e-9))
                self.least(i, j, math.ceil(shift - most - 1e-9))
        for b, q in enumerate(self.nodes):
            if q.e.role != "beacon":
                continue
            for i, n in enumerate(self.nodes):
                if n.e.recipe and n.x < q.x + q.w + BEACON_REACH and n.x + n.w > q.x - BEACON_REACH and n.y < q.y + q.h + BEACON_REACH and n.y + n.h > q.y - BEACON_REACH:
                    self.least(i, b, -(q.w + BEACON_REACH - 1))
                    self.least(b, i, -(BEACON_REACH + n.w - 1))

    def _wires(self) -> None:
        """A wire of a player's blueprint keeps within its reach, or no longer than it is now."""
        by = {n.e.source: i for i, n in enumerate(self.nodes) if getattr(n.e, "kept", False)}
        for i, a in enumerate(self.nodes):
            for connector, other, _ in getattr(a.e, "links", ()):
                j = by.get(other)
                if j is None or j == i:
                    continue
                b = self.nodes[j]
                most_far = min(reach(a.e.name, connector in COPPER), reach(b.e.name, connector in COPPER))
                shift, dy = (a.w - b.w) / 2, a.y + a.h / 2 - b.y - b.h / 2
                most = max(abs(a.x - b.x + shift), math.sqrt(max(0.0, most_far**2 - dy**2)))
                self.least(j, i, math.ceil(-most - shift - 1e-9))
                self.least(i, j, math.ceil(shift - most - 1e-9))

    def _order(self) -> None:
        rows: dict[int, list[int]] = defaultdict(list)
        for i, n in enumerate(self.nodes):
            if i not in self.plain:
                for b in range(n.h):
                    rows[n.y + b].append(i)
        for y, row in rows.items():
            row.sort(key=lambda i: self.nodes[i].x)
            for i, j in zip(row, row[1:]):
                a, b = self.nodes[i], self.nodes[j]
                one, two = self.side.get((a.x + a.w - 1, y, E)), self.side.get((b.x, y, W))
                apart = one is not None and two is not None and one != two
                self.least(i, j, a.w + apart)
        for i, n in enumerate(self.nodes):
            if n.e.role == "signpost":
                for t in ((n.x - 1, n.y), (n.x + 1, n.y), (n.x, n.y - 1), (n.x, n.y + 1)):
                    j = self.at.get(t)
                    if j is not None and j not in self.plain and (self._is_belt(j) or self.nodes[j].e.role == "pipe"):
                        self.rigid(i, j)

    def _solve_flow(self, seed: int, shake: bool) -> dict[int, int] | None:
        """Exact difference-constraint solver via dual min-cost flow and longest paths (SPFA).

        Every constraint here has the form `x[j] - x[i] >= gap`, so the LP is totally unimodular and its dual is an
        uncapacitated min-cost flow problem. Much faster than CP-SAT with the same optimal integer value.
        """
        if SimpleMinCostFlow is None:
            return None
        kept = [i for i in range(len(self.nodes)) if i not in self.plain]
        if not kept:
            return {}
        idx = {i: k + 1 for k, i in enumerate(kept)}
        w_node = len(kept) + 1
        n_nodes = w_node + 1

        cost = [0] * n_nodes
        cost[w_node] = 10_000
        if shake:
            rng = random.Random(seed)
            for i in kept:
                cost[idx[i]] += rng.randint(-20, 20)
        else:
            for a, b, *_ in self.runs:
                cost[idx[b]] += 1
                cost[idx[a]] -= 1
        cost[0] = -sum(cost[1:])

        edges: list[tuple[int, int, int]] = [(0, w_node, 1), (w_node, 0, -self.width)]
        for i in kept:
            u = idx[i]
            n = self.nodes[i]
            edges.append((0, u, 0))
            edges.append((u, 0, -self.width))
            edges.append((u, w_node, n.w))
            if self.walls and (self._is_belt(i) or n.e.name in ("pipe", "pipe-to-ground")):
                if n.x == 0:
                    edges.append((u, 0, 0))
                if n.x + n.w == self.width:
                    edges.append((w_node, u, -n.w))
        for (i, j), gap in self.low.items():
            if i in idx and j in idx:
                edges.append((idx[i], idx[j], gap))

        smcf = SimpleMinCostFlow()
        cap = max(1_000_000, sum(abs(v) for v in cost))
        for u, v, gap in edges:
            smcf.add_arc_with_capacity_and_unit_cost(u, v, cap, -gap)
        for u, c in enumerate(cost):
            smcf.set_node_supply(u, -c)
        if smcf.solve() != smcf.OPTIMAL:
            return None

        # Complementary slackness: arcs with positive flow are tight (`p[v] - p[u] == gap`)
        adj: list[list[tuple[int, int]]] = [[] for _ in range(n_nodes)]
        for e_idx, (u, v, gap) in enumerate(edges):
            adj[u].append((v, gap))
            if smcf.flow(e_idx) > 0:
                adj[v].append((u, -gap))

        dist = [-10**9] * n_nodes
        dist[0] = 0
        in_q = [False] * n_nodes
        in_q[0] = True
        visits = [0] * n_nodes
        queue = deque([0])
        while queue:
            u = queue.popleft()
            in_q[u] = False
            du = dist[u]
            for v, w in adj[u]:
                if du + w > dist[v]:
                    dist[v] = du + w
                    if not in_q[v]:
                        visits[v] += 1
                        if visits[v] > n_nodes:
                            return None
                        in_q[v] = True
                        queue.append(v)

        if any(dist[v] - dist[u] < gap for u, v, gap in edges):
            return None
        return {i: dist[idx[i]] for i in kept}

    def solve(self, seconds: float, workers: int, seed: int, shake: bool = False) -> list[_Node] | None:
        """The narrowest layout. `shake`: no wider than now, with the slack at random places: the other axis may gain from it."""
        vals = self._solve_flow(seed, shake)
        if vals is None:
            m = cp_model.CpModel()
            x = {i: m.new_int_var(0, self.width, "") for i in range(len(self.nodes)) if i not in self.plain}
            width = m.new_int_var(1, self.width, "")
            for i, v in x.items():
                n = self.nodes[i]
                m.add(v + n.w <= width)
                m.add_hint(v, n.x)
                if self.walls and (self._is_belt(i) or n.e.name in ("pipe", "pipe-to-ground")) and n.x == 0:
                    m.add(v == 0)
                if self.walls and (self._is_belt(i) or n.e.name in ("pipe", "pipe-to-ground")) and n.x + n.w == self.width:
                    m.add(v + n.w == width)
            for (i, j), gap in self.low.items():
                if i in x and j in x:
                    m.add(x[j] - x[i] >= gap)
            length = sum(x[b] - x[a] for a, b, *_ in self.runs)
            rng = random.Random(seed)
            m.minimize(10_000 * width + (sum(rng.randint(-20, 20) * v for v in x.values()) if shake else length))
            s = cp_model.CpSolver()
            s.parameters.max_time_in_seconds = seconds
            s.parameters.num_workers = workers
            s.parameters.random_seed = seed
            if s.solve(m) not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
                return None
            vals = {i: s.value(v) for i, v in x.items()}
        out = [_Node(n.e, vals[i], n.y, n.w, n.h, n.d, n.ports) for i, n in enumerate(self.nodes) if i in vals]
        for a, b, row, like, d, pipe in self.runs:
            name = "pipe" if pipe else BELT_OF[like.name]
            plain = like.model_copy(update={"name": name, "width": 1, "height": 1, "io_type": None})
            for t in range(vals[a] + self.nodes[a].w, vals[b]):
                out.append(_Node(plain, t, row, 1, 1, d))
        return out


def _entities(nodes: list[_Node]) -> list[PlacedEntity]:
    return [
        n.e.model_copy(update={"x": n.x, "y": n.y} if n.ports or n.e.recipe else {"x": n.x, "y": n.y, "direction": Direction21(n.d * 4)})
        for n in nodes
    ]


def belt_lines(entities: list[PlacedEntity], ports: Iterable[tuple[Tile, str]] = ()) -> list[tuple]:
    """Every connected line of belts with the inserters that use it, without saying where it is. `ports`: entries and exits, they count as users."""
    nodes = _nodes(entities)
    at = {(n.x + a, n.y + b): i for i, n in enumerate(nodes) for a in range(n.w) for b in range(n.h)}
    belts = {i for i, n in enumerate(nodes) if n.e.name in BELT_OF}
    group = {i: i for i in belts}

    def root(i: int) -> int:
        while group[i] != i:
            group[i] = group[group[i]]
            i = group[i]
        return i

    ends: set[int] = set()
    for i in belts:
        n = nodes[i]
        dx, dy = STEP[n.d]
        if n.e.name in UNDERGROUND_SPAN and n.e.io_type == "input":
            for k in range(1, UNDERGROUND_SPAN[n.e.name] + 1):
                j = at.get((n.x + dx * k, n.y + dy * k))
                if j in belts and nodes[j].e.name == n.e.name and nodes[j].d == n.d:
                    group[root(i)] = root(j)
                    break
            continue
        ahead = {at.get((n.x + a + dx, n.y + b + dy)) for a in range(n.w) for b in range(n.h)} & belts - {i}
        ahead = {j for j in ahead if nodes[j].d != (n.d + 2) % 4}
        for j in ahead:
            group[root(i)] = root(j)
        if not ahead:
            ends.add(i)
    users: dict[int, list[tuple[int, str, str]]] = defaultdict(list)
    for n in nodes:
        if n.e.role == "inserter":
            reach = 2 if n.e.name == "long-handed-inserter" else 1
            dx, dy = STEP[n.d]
            there = [at.get((n.x + dx * reach * way, n.y + dy * reach * way)) for way in (1, -1)]
            for way in (0, 1):
                if there[way] in belts:
                    other = there[1 - way]
                    users[root(there[way])].append((way, n.e.name, (nodes[other].e.recipe or "") if other is not None else ""))
    for t, item in ports:
        if at.get(t) in belts:
            users[root(at[t])].append((2, "port", item))
    count: dict[int, int] = defaultdict(int)
    for i in ends:
        count[root(i)] += 1
    return sorted((count[r], *sorted(users[r])) for r in {root(i) for i in belts})


def _sound(entities: list[PlacedEntity]) -> bool:
    tiles = [t for e in entities for t in tiles_of(e)]
    if len(tiles) != len(set(tiles)):
        return False
    # a player's tanks and pumps carry fluids that `check_fluids` cannot follow: `own` compares who shares a system
    return any(e.name in ("pump", "storage-tank") and hasattr(e, "source") for e in entities) or not check_fluids(entities)


def size_of(entities: list[PlacedEntity]) -> tuple[int, int]:
    return max(e.x2 for e in entities) * max(e.y2 for e in entities), len(entities)


def compact(
    entities: list[PlacedEntity], seconds: float = 10.0, workers: int = 8, patience: int = 4, ok: Callable[[list[PlacedEntity]], bool] = lambda _: True,
    cost: Callable[[list[PlacedEntity]], Any] = size_of, stop: Callable[[], bool] = lambda: False,
) -> list[PlacedEntity]:
    """The same factory, pulled together as far as its connections allow. Entries stay on the left wall, exits on the right.

    `cost`: what counts as better; `ok`: a last check before a better one is taken; `stop`: the best so far will do.
    """
    start = time.perf_counter()

    def left() -> float:
        return seconds - (time.perf_counter() - start)

    def pull(now: list[PlacedEntity], across: bool, seed: int, shake: bool = False) -> list[PlacedEntity] | None:
        if stop():
            return None
        nodes = _nodes(now)
        found = _Axis(nodes if across else _turned(nodes), across).solve(max(0.3, min(left(), seconds / 4)), workers, seed, shake)
        new = _entities(found if across else _turned(found)) if found else []
        return new if found and _sound(new) and belt_lines(new) == lines else None

    best = now = entities
    lines = belt_lines(entities)
    least = cost(entities)
    idle = turn = 0
    while idle < patience and left() > 0 and not stop():
        turn += 1
        if turn > 1:  # the first round goes without shaking
            for across in (turn % 2 == 0, turn % 2 == 1):
                now = pull(now, across, turn, True) or now
        for _ in range(4):  # both ways until nothing moves
            size = size_of(now)
            for across in (turn % 2 == 1, turn % 2 == 0):
                now = pull(now, across, turn) or now
            if size_of(now) >= size:
                break
        new = cost(now)
        if new < least and ok(now):
            best, least, idle = now, new, 0
        else:
            idle += 1
            if size_of(now)[0] > size_of(best)[0]:
                now = best
    return best


def resized(v: BlueprintVariant, entities: list[PlacedEntity]) -> BlueprintVariant:
    """The same blueprint with its things in other places."""
    return v.model_copy(
        update={
            "entities": entities, "tile_width": max(e.x2 for e in entities), "tile_height": max(e.y2 for e in entities),
            "occupied_tiles": sum(e.width * e.height for e in entities),
        }
    )


def surfaced(entities: list[PlacedEntity]) -> list[PlacedEntity]:
    """Tunnels with nothing above them become plain belts and pipes: they cost less and can be read at a glance."""
    at = {t: e for e in entities for t in tiles_of(e)}
    gone: set[int] = set()
    new: list[PlacedEntity] = []

    def drives_into(tile: tuple[int, int], behind: int) -> bool:
        """Would a belt next to this tile start to push its items onto it? The one that feeds it from behind may."""
        for d, (dx, dy) in enumerate(STEP):
            e = at.get((tile[0] - dx, tile[1] - dy))
            if e is None or e.name not in BELT_OF or e.direction.value != d * 4 or (e.name in UNDERGROUND_SPAN and e.io_type == "input"):
                continue
            if d != behind:
                return True
        return False

    for e in entities:
        if e.name in UNDERGROUND_SPAN and e.io_type == "input":
            d, span = e.direction.value // 4, UNDERGROUND_SPAN[e.name]
        elif e.name == "pipe-to-ground" and e.direction.value // 4 in (N, W):
            d, span = (e.direction.value // 4 + 2) % 4, PIPE_TUNNEL_REACH
        else:
            continue
        dx, dy = STEP[d]
        row = [(e.x + dx * k, e.y + dy * k) for k in range(1, span + 1)]
        end = next((k for k, t in enumerate(row) if t in at), None)
        other = at[row[end]] if end is not None else None
        if other is None or other.name != e.name or id(other) in gone:
            continue
        tiles = row[:end]
        if e.name == "pipe-to-ground":
            if other.direction.value != d * 4:
                continue
            plain = [PlacedEntity(name="pipe", x=x, y=y, role=e.role, fluid_name=e.fluid_name) for x, y in ((e.x, e.y), *tiles, (other.x, other.y))]
            here = {(p.x, p.y): p for p in plain}
            trial = [*(o for o in entities if id(o) not in gone and o is not e and o is not other), *new, *plain]
            if len(check_fluids(trial)) > len(check_fluids(entities)):
                continue
        else:
            if other.io_type != "output" or other.direction != e.direction:
                continue
            first, *rest = ((e.x, e.y), *tiles, (other.x, other.y))
            if drives_into(first, d) or any(drives_into(t, -1) for t in rest):
                continue
            plain = [
                PlacedEntity(name=BELT_OF[e.name], x=x, y=y, direction=e.direction, quality=e.quality, role=e.role) for x, y in (first, *rest)
            ]
            here = {(p.x, p.y): p for p in plain}
        gone |= {id(e), id(other)}
        new += plain
        at.update(here)
    if not new:
        return entities
    out = [*(e for e in entities if id(e) not in gone), *new]
    return out if _sound(out) and belt_lines(out) == belt_lines(entities) else entities
