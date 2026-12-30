"""Belts and pipes from one point to another, over free tiles and under each other (used by `scrap_ring.py`)."""

from __future__ import annotations

from dataclasses import dataclass
import heapq
import math
import random

from bp_studio.catalog import BELTS
from bp_studio.models import Direction21, PlacedEntity

NORTH, EAST, SOUTH, WEST = (0, -1), (1, 0), (0, 1), (-1, 0)
WAYS = (NORTH, EAST, SOUTH, WEST)
VEC = {Direction21.NORTH: NORTH, Direction21.EAST: EAST, Direction21.SOUTH: SOUTH, Direction21.WEST: WEST}
WAY_OF = {NORTH: Direction21.NORTH, EAST: Direction21.EAST, SOUTH: Direction21.SOUTH, WEST: Direction21.WEST}
HOP = {"transport-belt": 5, "fast-transport-belt": 7, "express-transport-belt": 9, "turbo-transport-belt": 11}  # entrance to exit
PIPE_HOP = 11

Tile = tuple[int, int]
Path = list[tuple[str, Tile, Tile]]  # part ("belt", "pipe", "in", "out"), tile, way


@dataclass
class Net:
    name: str
    fluid: bool
    start: Tile  # the first tile to fill
    way: Tile  # the way it is entered
    goal: Tile  # the end of the line that it has to run into, from the west


def search(net: Net, blocked: set[Tile], bounds: tuple[int, int, int, int], tunnels: set[tuple[Tile, bool, bool]], hop: int) -> Path | None:
    """A*, over (tile to fill, way it is entered)."""
    x0, y0, x1, y1 = bounds
    first = (net.start, net.way)
    queue = [(0.0, 0.0, 0, first)]
    best: dict[tuple[Tile, Tile], float] = {first: 0.0}
    back: dict[tuple[Tile, Tile], tuple[tuple[Tile, Tile], Path]] = {}
    n = 0

    def free(t: Tile) -> bool:
        return x0 <= t[0] <= x1 and y0 <= t[1] <= y1 and t not in blocked

    while queue:
        _, cost, _, state = heapq.heappop(queue)
        tile, way = state
        if tile == net.goal and way == EAST:
            path: Path = []
            while state in back:
                state, parts = back[state]
                path = parts + path
            return path
        if cost > best[state] or not free(tile):
            continue
        steps: list[tuple[tuple[Tile, Tile], float, Path]] = []
        for to in WAYS:
            if to == (-way[0], -way[1]):
                continue
            after = (tile[0] + to[0], tile[1] + to[1])
            steps.append(((after, to), 1.0 if to == way else 1.3, [("pipe" if net.fluid else "belt", tile, to)]))
        for k in range(1 if net.fluid else 2, hop):
            out = (tile[0] + k * way[0], tile[1] + k * way[1])
            if not free(out):
                continue
            across = way[0] != 0
            between = [(tile[0] + i * way[0], tile[1] + i * way[1]) for i in range(k + 1)]
            if any((t, across, net.fluid) in tunnels for t in between):  # one of the two would take the other's end for its own
                continue
            steps.append((((out[0] + way[0], out[1] + way[1]), way), 2.0 + 0.7 * k, [("in", tile, way), ("out", out, way)]))
        for after, step, parts in steps:
            total = cost + step
            if total < best.get(after, math.inf):
                best[after], back[after] = total, (state, parts)
                n += 1
                h = abs(after[0][0] - net.goal[0]) + abs(after[0][1] - net.goal[1])
                heapq.heappush(queue, (total + h, total, n, after))
    return None


def simple(net: Net, blocked: set[Tile], bounds: tuple[int, int, int, int], tunnels: set[tuple[Tile, bool, bool]], hop: int) -> Path | None:
    """`search`, but never twice over one tile: the search remembers the way it enters a tile, not where it has been, so a
    path could come back and stand on itself (the line of EM science 30: "no room for a pipe-to-ground")."""
    for _ in range(20):
        path = search(net, blocked, bounds, tunnels, hop)
        if path is None:
            return None
        seen: set[Tile] = set()
        twice = next((t for _, t, _ in path if t in seen or seen.add(t)), None)
        if twice is None:
            return path
        blocked = blocked | {twice}
    return None


def spans(entities: list[PlacedEntity]) -> set[tuple[Tile, bool, bool]]:
    """Every tile from one end of a tunnel to the other (with its axis, and pipe or belt) of the tunnels that stand."""
    at = {(e.x, e.y): e for e in entities}
    out: set[tuple[Tile, bool, bool]] = set()
    for e in entities:
        fluid = e.name == "pipe-to-ground"
        if not fluid and e.io_type != "input":
            continue
        dx, dy = VEC[e.direction]
        if fluid:  # its direction points at the open side: the tunnel goes the other way
            dx, dy = -dx, -dy
        for k in range(1, PIPE_HOP + 1):
            other = at.get((e.x + k * dx, e.y + k * dy))
            if other is not None and other.name == e.name:
                out |= {((e.x + i * dx, e.y + i * dy), dx != 0, fluid) for i in range(k + 1)}
                break
    return out


def connect(nets: list[Net], blocked: set[Tile], near_pipes: set[Tile], bounds: tuple[int, int, int, int], belt: str,
            tries: int = 40, standing: set[tuple[Tile, bool, bool]] | None = None) -> tuple[dict[str, Path], int] | None:
    """All the nets, one after another; the order is shuffled until every one finds its way, and the shortest is kept.
    None when no order works. Also gives the number of tunnels under another net."""
    rng = random.Random(1)
    order = list(nets)
    found: tuple[float, dict[str, Path]] | None = None
    good = 0
    for _ in range(tries):
        taken = set(blocked)
        tunnels = set(standing or ())  # every tile of every tunnel: no other of its kind may dig along there
        paths: dict[str, Path] = {}
        for net in order:
            # nobody else may stand on the first tile of a net or before its goal
            ends = {t for other in nets if other is not net for t in (other.start, other.goal, (other.goal[0] - 1, other.goal[1]))}
            apart = near_pipes - {net.start, net.goal, (net.goal[0] - 1, net.goal[1])} if net.fluid else set()
            path = simple(net, taken | ends | apart, bounds, tunnels, PIPE_HOP if net.fluid else HOP[belt])
            if path is None:
                order.remove(net)
                order.insert(rng.randrange(max(1, len(order) // 2)), net)  # it goes earlier next time
                break
            paths[net.name] = path
            for (part, t, way), (_, after, _) in zip(path, [*path[1:], path[-1]]):
                if part == "in":
                    tunnels |= {((t[0] + i * way[0], t[1] + i * way[1]), way[0] != 0, net.fluid)
                                for i in range(abs(after[0] - t[0]) + abs(after[1] - t[1]) + 1)}
            for part, t, way in path:
                taken.add(t)
                if net.fluid:  # pipes of two fluids must not touch
                    taken |= {(t[0] + dx, t[1] + dy) for dx, dy in WAYS}
        else:
            length = sum(len(p) for p in paths.values())
            if found is None or length < found[0]:
                found = (length, paths)
            good += 1
            if good >= 6:
                break
            rng.shuffle(order)
    if found is None:
        return None
    paths = found[1]
    over = {name: {t for _, t, _ in path} for name, path in paths.items()}
    crossings = 0
    for name, path in paths.items():
        for (part, a, way), (_, b, _) in zip(path, path[1:]):
            if part == "in":
                under = {(a[0] + i * way[0], a[1] + i * way[1]) for i in range(1, abs(b[0] - a[0]) + abs(b[1] - a[1]))}
                crossings += sum(1 for other, tiles in over.items() if other != name and under & tiles)
    return paths, crossings


def entities_of(path: Path, fluid: bool, belt: str) -> list[PlacedEntity]:
    b = BELTS[belt]
    out = []
    for part, (x, y), way in path:
        if part == "pipe":
            out.append(PlacedEntity(name="pipe", x=x, y=y, role="pipe"))
        elif part == "belt":
            out.append(PlacedEntity(name=b.belt_name, x=x, y=y, direction=WAY_OF[way], role="in_belt"))
        elif fluid:  # the direction of a pipe to ground points at its open side
            side = (-way[0], -way[1]) if part == "in" else way
            out.append(PlacedEntity(name="pipe-to-ground", x=x, y=y, direction=WAY_OF[side], role="pipe"))
        else:
            out.append(PlacedEntity(name=b.underground_name, x=x, y=y, direction=WAY_OF[way], io_type="input" if part == "in" else "output", role="in_belt"))
    return out


def tiles_of(entities: list[PlacedEntity]) -> set[Tile]:
    return {(x, y) for e in entities for x in range(e.x, e.x2) for y in range(e.y, e.y2)}


def unsigned(entities: list[PlacedEntity], joined: set[str]) -> list[PlacedEntity]:
    """Without the signs of the ends that are now joined: they would ask the player to bring what already comes."""
    out = []
    for e in entities:
        if e.icon_name in joined:
            if e.name == "display-panel":
                continue
            e = e.model_copy(update={"icon_name": None})  # a belt that stood in for a sign
        out.append(e)
    return out
