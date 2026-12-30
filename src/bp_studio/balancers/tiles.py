"""A balancer on tiles: how it is written down, turned around, read back as a network and handed to the simulator.

Things move east. A layout is a list of rows of one character per tile (row = one place across, column = along):
  .        nothing
  > v < ^  belt, the way it moves
  a b c d  way down into an underground belt, moving east, south, west, north
  A B C D  way up out of it
  P p      a splitter facing east: its northern and its southern half
Things come in on the western edge, on the rows `ins`, and leave over the eastern edge, on the rows `outs`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from bp_studio.balancers.net import Net
from bp_studio.catalog import BELTS
from bp_studio.models import Direction21, PlacedEntity

EAST, SOUTH, WEST, NORTH = range(4)
STEP = ((1, 0), (0, 1), (-1, 0), (0, -1))
BELT, DOWN, UP = ">v<^", "abcd", "ABCD"
TIERS = ("transport-belt", "fast-transport-belt", "express-transport-belt", "turbo-transport-belt")


@dataclass(frozen=True)
class Layout:
    rows: tuple[str, ...]
    ins: tuple[int, ...]  # rows of the entries, north first
    outs: tuple[int, ...]

    @property
    def width(self) -> int:
        """Across the way things move: how many belts side by side it takes."""
        return len(self.rows)

    @property
    def length(self) -> int:
        return len(self.rows[0])

    def at(self, x: int, y: int) -> str:
        return self.rows[y][x] if 0 <= y < self.width and 0 <= x < self.length else "."

    def tunnels(self) -> list[tuple[int, int, int, int]]:
        """(x, y, direction, tiles skipped) of every pair of underground belts."""
        out = []
        for y, row in enumerate(self.rows):
            for x, c in enumerate(row):
                if c not in DOWN:
                    continue
                d = DOWN.index(c)
                dx, dy = STEP[d]
                for k in range(1, max(self.length, self.width) + 1):
                    other = self.at(x + dx * k, y + dy * k)
                    # The game joins two ends that look at each other, whatever they were meant for (measured): so the first
                    # end along this line, running either way, has to be the one that belongs here
                    end = DOWN.find(other) if other in DOWN else UP.find(other) if other in UP else -1
                    if end >= 0 and end % 2 == d % 2:
                        if other != UP[d]:
                            raise ValueError(f"underground belt at {x},{y} meets another tunnel before its way up")
                        out.append((x, y, d, k - 1))
                        break
                else:
                    raise ValueError(f"underground belt at {x},{y} has no way up")
        return out

    @property
    def gap(self) -> int:
        """The longest tunnel: the belts must reach at least this far (yellow 4, red 6, blue 8, turbo 10)."""
        return max((t[3] for t in self.tunnels()), default=0)

    def mirrored(self) -> Layout:
        """Turned end for end with everything running backwards: the same splitters as an m-n balancer."""
        came: dict[tuple[int, int], int] = {}
        self.network(came)
        flipped = {EAST: EAST, WEST: WEST, NORTH: SOUTH, SOUTH: NORTH}

        def turned(x: int, y: int, c: str) -> str:
            if c in BELT:  # it now points back where it came from, which on a bend is not where it pointed
                return BELT[flipped[came[x, y]]]
            for mine, other in ((DOWN, UP), (UP, DOWN)):
                if c in mine:
                    return other[flipped[mine.index(c)]]
            return c

        rows = tuple("".join(turned(x, y, row[x]) for x in range(self.length - 1, -1, -1)) for y, row in enumerate(self.rows))
        return Layout(rows, self.outs, self.ins)

    def network(self, came: dict[tuple[int, int], int] | None = None) -> Net:
        """The splitters and which gives to which, read from the tiles alone (independent of how the layout was made).

        `came`: filled with the way things move when they come onto every belt tile."""
        tunnel_ends = {(x, y): (x + STEP[d][0] * (g + 1), y + STEP[d][1] * (g + 1)) for x, y, d, g in self.tunnels()}
        splitters = [(x, y) for y, row in enumerate(self.rows) for x, c in enumerate(row) if c == "P"]
        half = {}
        for k, (x, y) in enumerate(splitters):
            if self.at(x, y + 1) != "p":
                raise ValueError("half a splitter")
            half[x, y], half[x, y + 1] = (k, 0), (k, 1)
        if sum(row.count("p") for row in self.rows) != len(splitters):
            raise ValueError("half a splitter")
        ports = [[-1, -1, -1, -1] for _ in splitters]
        fed: set[tuple[int, int]] = set()
        links = 0
        out_links = [-1] * len(self.outs)

        def follow(x: int, y: int, heading: int, link: int) -> None:
            """Something moves `heading` onto tile (x, y): where does it end up?"""
            passed: set[tuple[int, int]] = set()
            while True:
                if x == self.length and heading == EAST and y in self.outs:
                    out_links[self.outs.index(y)] = link
                    return
                c = self.at(x, y)
                if c == ".":
                    raise ValueError(f"a belt ends at {x},{y}")
                if (x, y) in fed or (x, y) in passed:
                    raise ValueError(f"two belts run into {x},{y}")
                passed.add((x, y))
                fed.add((x, y))
                if c in "Pp":
                    if heading != EAST:
                        raise ValueError(f"a belt runs into the side of a splitter at {x},{y}")
                    k, side = half[x, y]
                    ports[k][side] = link
                    return
                if c in DOWN:
                    if DOWN.index(c) != heading:
                        raise ValueError(f"underground belt entered from the side at {x},{y}")
                    x, y = tunnel_ends[x, y]
                    fed.add((x, y))
                    x, y = x + STEP[heading][0], y + STEP[heading][1]
                    continue
                if c in UP:
                    raise ValueError(f"a belt runs into the way up at {x},{y}")
                d = BELT.index(c)
                if came is not None:
                    came[x, y] = heading
                if d == (heading + 2) % 4:
                    raise ValueError(f"belts run against each other at {x},{y}")
                heading = d
                x, y = x + STEP[d][0], y + STEP[d][1]

        for y in self.ins:
            follow(0, y, EAST, links)
            links += 1
        for k, (x, y) in enumerate(splitters):
            for side in (0, 1):
                c = self.at(x + 1, y + side)
                on_edge = x + 1 == self.length and y + side in self.outs
                if on_edge or c in "Pp" and c != "." or c in BELT and BELT.index(c) != WEST or c == DOWN[EAST]:
                    ports[k][2 + side] = links
                    follow(x + 1, y + side, EAST, links)
                    links += 1
                elif c != "." and c != UP[EAST] and c not in BELT + DOWN + UP:
                    raise ValueError("unknown tile")
        if any(o < 0 for o in out_links):
            raise ValueError("an exit gets nothing")
        loose = [(x, y) for y, row in enumerate(self.rows) for x, c in enumerate(row) if c not in ".Pp" and (x, y) not in fed]
        if loose:
            raise ValueError(f"belts nothing runs on at {loose[:3]}")
        return Net(len(self.ins), len(self.outs), tuple(tuple(p) for p in ports), tuple(range(len(self.ins))), tuple(out_links), links)  # type: ignore[arg-type]

    def entities(self, tier: str = "transport-belt") -> list[PlacedEntity]:
        """For a blueprint or the drawing: x along, y across, things moving east."""
        belt = BELTS[tier]
        ways = (Direction21.EAST, Direction21.SOUTH, Direction21.WEST, Direction21.NORTH)
        out = []
        for y, row in enumerate(self.rows):
            for x, c in enumerate(row):
                if c in BELT:
                    out.append(PlacedEntity(name=belt.belt_name, x=x, y=y, direction=ways[BELT.index(c)], role="in_belt"))
                elif c in DOWN or c in UP:
                    d = DOWN.index(c) if c in DOWN else UP.index(c)
                    out.append(PlacedEntity(name=belt.underground_name, x=x, y=y, direction=ways[d], io_type="input" if c in DOWN else "output", role="in_belt"))
                elif c == "P":
                    out.append(PlacedEntity(name=belt.splitter_name, x=x, y=y, width=1, height=2, direction=Direction21.EAST, role="in_belt"))
        return out


def sim_spec(belts: list[dict[str, Any]], feeds: list[tuple[int, int, int]], exits: list[tuple[int, int]], item: str = "iron-plate",
             warmup: int = 3600, measure: int = 1800) -> dict[str, Any]:
    """`feeds`: (x, y, lane) with lane 0 both, 1 left, 2 right. `exits`: the tiles that are emptied."""
    return {
        "machines": [], "arms": [], "belts": belts, "product": item, "trace": True, "warmup": warmup, "measure": measure,
        "feeds": [{"x": x, "y": y, "item": item, "lane": lane} for x, y, lane in feeds],
        "exits": [{"x": x, "y": y, "way": [1, 0]} for x, y in exits],
    }


def sim_belts(entities: list[PlacedEntity], tier: str) -> list[dict[str, Any]]:
    belt = BELTS[tier]
    speed, span = round(belt.items_per_sec * 256 / 480), belt.max_underground_gap + 1
    kinds = {belt.belt_name: "belt", belt.underground_name: "under", belt.splitter_name: "splitter"}
    return [{"x": e.x, "y": e.y, "w": e.width, "h": e.height, "dir": e.direction.value // 4, "kind": kinds[e.name], "enter": e.io_type != "output",
             "speed": speed, "span": span if kinds[e.name] == "under" else 0, "name": e.name} for e in entities]


def padded(layout: Layout) -> Layout:
    """One straight belt before every entry and behind every exit, so that what goes in and out can be counted there."""
    rows = tuple((">" if y in layout.ins else ".") + row + (">" if y in layout.outs else ".") for y, row in enumerate(layout.rows))
    return Layout(rows, layout.ins, layout.outs)
