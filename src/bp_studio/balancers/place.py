"""Lays a network of splitters out on a grid of given size with CP-SAT: splitters and belts at once.

Every tile is empty, a belt, the way down or up of an underground belt, or half of a splitter. What moves from a tile to
the next carries the number of its link (written in bits), so belts of different links cannot run into each other, and
every link gets from where it starts to where it ends.
"""

from __future__ import annotations

from ortools.sat.python import cp_model

from bp_studio.balancers import clock
from bp_studio.balancers.net import Net
from bp_studio.balancers.tiles import BELT, DOWN, EAST, NORTH, SOUTH, STEP, UP, WEST, Layout


MEMORY_MB = 2500  # for one solve; the builder gives less to each of its jobs


def _depths(net: Net) -> list[int]:
    """How far along every splitter has to be at least, not counting what goes back round."""
    depth = [0] * len(net.splitters)
    made: dict[int, int] = {}
    for k, (a, b, c, d) in enumerate(net.splitters):
        depth[k] = max((depth[made[l]] + 1 for l in (a, b) if l in made), default=0)
        made.update({l: k for l in (c, d) if l >= 0})
    return depth


class _Grid:
    """The variables of every tile and the rules between neighbours; what stands at the edges is said by the caller."""

    def __init__(self, width: int, length: int, links: int, reach: int) -> None:
        self.width, self.length, self.reach = width, length, reach
        self.bits = max(1, (links - 1).bit_length())
        cp = self.cp = cp_model.CpModel()
        self.cells = [(x, y) for y in range(width) for x in range(length)]
        new = self.new = cp.new_bool_var

        def table() -> dict:
            return {(c, d): new("") for c in self.cells for d in range(4)}

        self.belt, self.down, self.up = table(), table(), table()
        self.mid = table()  # a tunnel passes under this tile
        self.enters, self.leaves = table(), table()  # something comes onto / leaves the tile on the surface, moving d
        self.came = {c: [new("") for _ in range(self.bits)] for c in self.cells}  # link of what comes in
        self.goes = {c: [new("") for _ in range(self.bits)] for c in self.cells}  # link of what goes out
        self.top = {c: new("") for c in self.cells}
        self.bottom = {c: new("") for c in self.cells}
        self._tiles()

    def inside(self, x: int, y: int) -> bool:
        return 0 <= x < self.length and 0 <= y < self.width

    def number(self, vars_: list, value: int, when: cp_model.IntVar) -> None:
        for i, v in enumerate(vars_):
            self.cp.add(v == (value >> i & 1)).only_enforce_if(when)

    def same(self, one: list, other: list, when: cp_model.IntVar) -> None:
        for a, b in zip(one, other):
            self.cp.add(a == b).only_enforce_if(when)

    def _tiles(self) -> None:
        cp, belt, down, up, mid, enters, leaves, came, goes = self.cp, self.belt, self.down, self.up, self.mid, self.enters, self.leaves, self.came, self.goes
        false = cp.new_constant(0)
        for c in self.cells:
            splitter = [self.top[c], self.bottom[c]]
            cp.add(sum(splitter) + sum(belt[c, d] + down[c, d] + up[c, d] for d in range(4)) <= 1)
            for d in range(4):
                back, left, right = (d + 2) % 4, (d + 3) % 4, (d + 1) % 4
                # a belt goes on the way it points and takes from behind or from one side
                cp.add(leaves[c, d] == 1).only_enforce_if(belt[c, d])
                for other in (left, right, back):
                    cp.add(leaves[c, other] == 0).only_enforce_if(belt[c, d])
                cp.add(enters[c, d] + enters[c, left] + enters[c, right] == 1).only_enforce_if(belt[c, d])
                cp.add(enters[c, back] == 0).only_enforce_if(belt[c, d])
                # the way down takes from behind only, the way up gives forward only
                for other in range(4):
                    cp.add(enters[c, other] == (other == d)).only_enforce_if(down[c, d])
                    cp.add(leaves[c, other] == 0).only_enforce_if(down[c, d])
                    cp.add(leaves[c, other] == (other == d)).only_enforce_if(up[c, d])
                    cp.add(enters[c, other] == 0).only_enforce_if(up[c, d])
                # nothing comes onto or off an empty tile
                cp.add_bool_or([enters[c, d].negated(), *splitter, *(t[c, k] for t in (belt, down) for k in range(4))])
                cp.add_bool_or([leaves[c, d].negated(), *splitter, *(t[c, k] for t in (belt, up) for k in range(4))])
            none = cp.new_bool_var("")
            cp.add(sum(splitter) == 0).only_enforce_if(none)
            cp.add(sum(splitter) >= 1).only_enforce_if(none.negated())
            self.same(came[c], goes[c], none)
            x, y = c
            for d in range(4):
                nxt = (x + STEP[d][0], y + STEP[d][1])
                if self.inside(*nxt):
                    cp.add(leaves[c, d] == enters[nxt, d])
                    self.same(goes[c], came[nxt], leaves[c, d])
        # Two tunnels never share a tile of one line, also not when they run opposite ways: the game would join their
        # ends to one another and turn one round (measured; the simulator does not know this)
        for c in self.cells:
            for axis in (0, 1):
                cp.add(sum(down[c, d] + up[c, d] + mid[c, d] for d in (axis, axis + 2)) <= 1)
        # ---- under the ground
        carried = {(c, d): [self.new("") for _ in range(self.bits)] for c in self.cells for d in range(4)}
        for d in range(4):
            dx, dy = STEP[d]
            on = {c: self.new("") for c in self.cells}  # the tunnel goes on from this tile to the next one
            for c in self.cells:
                x, y = c
                prev, nxt = (x - dx, y - dy), (x + dx, y + dy)
                before = on[prev] if self.inside(*prev) else false
                cp.add(on[c] == down[c, d] + mid[c, d])
                cp.add(before == up[c, d] + mid[c, d])
                if not self.inside(*nxt):
                    cp.add(on[c] == 0)
                self.same(came[c], carried[c, d], down[c, d])
                if self.inside(*prev):
                    self.same(goes[c], carried[prev, d], up[c, d])
                    self.same(carried[c, d], carried[prev, d], mid[c, d])
                line = [(x + dx * i, y + dy * i) for i in range(self.reach + 1)]
                if all(self.inside(*t) for t in line):
                    cp.add(sum(mid[t, d] for t in line) <= self.reach)

    def closed_edges(self, open_: dict[tuple[tuple[int, int], int, str], cp_model.IntVar]) -> None:
        """Over the edge of the grid only what is said in `open_`: (tile, direction, "in"/"out") -> whether."""
        for c in self.cells:
            x, y = c
            for d in range(4):
                if not self.inside(x + STEP[d][0], y + STEP[d][1]):
                    self.cp.add(self.leaves[c, d] == open_.get((c, d, "out"), 0))
                if not self.inside(x - STEP[d][0], y - STEP[d][1]):
                    self.cp.add(self.enters[c, d] == open_.get((c, d, "in"), 0))

    def solve(self, seconds: float, workers: int, seed: int) -> list[list[str]] | None:
        solver = cp_model.CpSolver()
        solver.parameters.max_time_in_seconds = clock.left(seconds)
        solver.parameters.num_workers = workers
        solver.parameters.random_seed = seed
        solver.parameters.max_memory_in_mb = MEMORY_MB
        if solver.solve(self.cp) not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            clock.check()  # not found because the time ran out, which is not the same as there being none
            return None
        self.value = solver.value
        grid = [["."] * self.length for _ in range(self.width)]
        for c in self.cells:
            x, y = c
            if solver.value(self.top[c]):
                grid[y][x] = "P"
            elif solver.value(self.bottom[c]):
                grid[y][x] = "p"
            for d in range(4):
                for table, chars in ((self.belt, BELT), (self.down, DOWN), (self.up, UP)):
                    if solver.value(table[c, d]):
                        grid[y][x] = chars[d]
        return grid


def route(width: int, length: int, terminals: list[tuple[int, str, int, int]], empty: list[tuple[int, int]], reach: int,
          seconds: float = 10.0, workers: int = 4, straight: bool = False) -> list[str] | None:
    """Belts only, in a strip between two columns. `terminals`: (link, "in" or "out", side 0 west / 1 east, row); every link
    has one of each. `empty`: tiles that must stay free. `straight`: what comes in from the west must not turn at once."""
    links = sorted({t[0] for t in terminals})
    g = _Grid(width, length, len(links), reach)
    cp = g.cp
    for c in g.cells:
        cp.add(g.top[c] == 0)
        cp.add(g.bottom[c] == 0)
    opened = {}
    for link, kind, side, row in terminals:
        cell = (0 if side == 0 else length - 1, row)
        d = (EAST if side == 0 else WEST) if kind == "in" else (WEST if side == 0 else EAST)
        opened[cell, d, kind] = 1
        g.number(g.came[cell] if kind == "in" else g.goes[cell], links.index(link), cp.new_constant(1))
        if straight and kind == "in" and side == 0:
            cp.add(g.belt[cell, SOUTH] + g.belt[cell, NORTH] == 0)
    g.closed_edges(opened)
    for c in empty:
        cp.add(sum(g.belt[c, d] + g.down[c, d] + g.up[c, d] for d in range(4)) == 0)
    grid = g.solve(seconds, workers, 0)
    return None if grid is None else ["".join(r) for r in grid]


def place(net: Net, width: int, length: int, reach: int, seconds: float = 20.0, workers: int = 4, seed: int = 0) -> Layout | None:
    """A layout `width` across and `length` along, or None when there is none, or none was found in time."""
    n, m, S = net.n, net.m, len(net.splitters)
    if width < max(n, m, 2 if S else 1) or length < 1:
        return None
    g = _Grid(width, length, net.links, reach)
    cp, new, cells, enters, leaves, came, goes, belt, down, top, bottom = g.cp, g.new, g.cells, g.enters, g.leaves, g.came, g.goes, g.belt, g.down, g.top, g.bottom

    # ---- where the splitters stand
    depth = _depths(net)
    deepest = max(depth, default=0)
    spots = []
    for k in range(S):
        here = {(x, y): new("") for x in range(depth[k], length - (deepest - depth[k]) // 2) for y in range(width - 1)}
        if not here:
            return None
        cp.add_exactly_one(here.values())
        spots.append(here)
    for x, y in cells:
        cp.add(top[x, y] == sum(s[x, y] for s in spots if (x, y) in s))
        cp.add(bottom[x, y] == sum(s[x, y - 1] for s in spots if (x, y - 1) in s))

    # ---- entries and exits: a block of rows that lie side by side, in any order
    def block(links: tuple[int, ...]) -> tuple[list, dict]:
        start = [new("") for _ in range(width - len(links) + 1)]
        cp.add_exactly_one(start)
        at = {(i, y): new("") for i in range(len(links)) for y in range(width)}
        used = []
        for y in range(width):
            used.append(new(""))
            cp.add(used[y] == sum(s for k, s in enumerate(start) if k <= y < k + len(links)))
            cp.add(used[y] == sum(at[i, y] for i in range(len(links))))
        for i in range(len(links)):
            cp.add_exactly_one(at[i, y] for y in range(width))
        return used, at

    in_used, in_at = block(net.inputs)
    out_used, out_at = block(net.outputs)

    # ---- splitter sides: which link on which half
    in_side = [None] * S
    out_side = [None] * S
    for k, (a, b, c, d) in enumerate(net.splitters):
        # the two halves are alike: the two links may sit either way round
        in_side[k], out_side[k] = new(""), new("")
        for (x, y), spot in spots[k].items():
            for half in (0, 1):
                cell = (x, y + half)
                for pair, swap, arrows, carried in (((a, b), in_side[k], enters, came), ((c, d), out_side[k], leaves, goes)):
                    for turned in (0, 1):
                        link = pair[half ^ turned]
                        lit = swap if turned else swap.negated()
                        if link < 0:
                            cp.add(arrows[cell, EAST] == 0).only_enforce_if(spot, lit)
                            # the tile beside an unused side stays empty: turned end for end, that side becomes an output
                            beside = (cell[0] + (1 if arrows is leaves else -1), cell[1])
                            if g.inside(*beside):
                                for used in (top[beside], bottom[beside], *(t[beside, k] for t in (belt, down, g.up) for k in range(4))):
                                    cp.add(used == 0).only_enforce_if(spot, lit)
                        else:
                            cp.add(arrows[cell, EAST] == 1).only_enforce_if(spot, lit)
                            for i, v in enumerate(carried[cell]):
                                cp.add(v == (link >> i & 1)).only_enforce_if(spot, lit)
                for way in (SOUTH, WEST, NORTH):
                    cp.add(enters[cell, way] == 0).only_enforce_if(spot)
                    cp.add(leaves[cell, way] == 0).only_enforce_if(spot)

    # ---- the edges: in from the west on the rows of the entries, out to the east on those of the exits
    opened = {}
    for y in range(width):
        opened[(0, y), EAST, "in"] = in_used[y]
        opened[(length - 1, y), EAST, "out"] = out_used[y]
    g.closed_edges(opened)
    for i, link in enumerate(net.inputs):
        for y in range(width):
            g.number(came[0, y], link, in_at[i, y])
            for d in (SOUTH, NORTH):  # an entry goes straight on, else a belt from behind would meet its side
                cp.add(belt[(0, y), d] == 0).only_enforce_if(in_at[i, y])
    for i, link in enumerate(net.outputs):
        for y in range(width):
            g.number(goes[length - 1, y], link, out_at[i, y])

    grid = g.solve(seconds, workers, seed)
    if grid is None:
        return None
    ins = tuple(next(y for y in range(width) if g.value(in_at[i, y])) for i in range(n))
    outs = tuple(next(y for y in range(width) if g.value(out_at[i, y])) for i in range(m))
    return cleaned(grid, ins, outs)


def cleaned(grid: list[list[str]], ins: tuple[int, ...], outs: tuple[int, ...]) -> Layout:
    """The solver may leave rings of belts that nothing gets onto: they are taken out, and empty rows at the edges too."""
    for _ in range(len(grid) * len(grid[0])):
        layout = Layout(tuple("".join(r) for r in grid), ins, outs)
        try:
            layout.network()
            break
        except ValueError as bad:
            if "nothing runs on" not in str(bad):
                raise
            for part in str(bad).split("[")[1].rstrip("]").split("), ("):
                x, y = (int(v) for v in part.strip("()").split(","))
                grid[y][x] = "."
    used = [y for y, r in enumerate(grid) if any(c != "." for c in r)]
    low, high = used[0], used[-1]
    return Layout(tuple("".join(r) for r in grid[low:high + 1]), tuple(y - low for y in ins), tuple(y - low for y in outs))
