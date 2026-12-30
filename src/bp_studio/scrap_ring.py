"""A scrap order on Fulgora as one construction: one loop belt, a row of chests, the line beside it, robots between them.

    scrap > > [recyclers above and below]  > >  the loop  > >
              [chests: the loop passes them twice, once above and once below]
              [recyclers for what nobody took: from one run of the loop onto the next]
                                                        ^ back to the start

- Everything rides on one belt that closes on itself. There is no splitter and no side loading.
- Each kind has a chest with a slot limit. A full chest leaves the thing on the belt, where it is recycled.
- New scrap comes in only while there is room on the loop (the whole belt is read and added up), so the recyclers can
  always put out what they make and the loop cannot stop.
- The line takes what it needs by logistic robots: a requester chest and an arm at the start of every input belt.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any

from bp_studio import scrap_block, storms
from bp_studio.bus import link_poles
from bp_studio.catalog import BELTS
from bp_studio.models import BlueprintVariant, Direction21, PlacedEntity
from bp_studio.oracle import _detect_io_ports
from bp_studio.poles import feed_with_poles
from bp_studio.scrap_block import ARM_RATE, ICE, ODDS, RECYCLE, SCRAP, SCRAP_EACH, STEEL, WATER, WATER_EACH, ScrapError
from bp_studio.scrap_pipes import PIPE_HOP, WAY_OF, Net, Tile, connect, entities_of, spans, tiles_of, unsigned

NORTH, EAST, SOUTH, WEST = (Direction21(d) for d in (0, 4, 8, 12))
ARM, RECYCLER, PLANT, ASSEMBLER = "bulk-inserter", "recycler", "chemical-plant", "assembling-machine-2"
REQUESTER, PROVIDER, ROBOPORT = "requester-chest", "passive-provider-chest", "roboport"
# Everything that can ride on the loop: what scrap gives, and what recycling that gives
KINDS = tuple(ODDS) + ("iron-plate", "copper-plate", "electronic-circuit", "plastic-bar", "stone-brick", "iron-ore")
KEPT = 50  # things of a kind the line does not take, for the player
SPARE = 1.25  # recyclers for so much more than what comes on average
# With the scrap recyclers in one row everything that goes onto the loop takes one lane, and an arm that picks from a
# full lane of mixed things moves less than the sums say: what goes round piles up, the last scrap recycler cannot put
# out and the ore stays in it (holmium plates 30 a minute: 26 to 29; 24 a minute: 21 in the third hour). So twice the
# recyclers for what nobody took.
SPARE_ONE_LANE = 2.0
# A very small order is given more than the sums ask for: three recyclers' worth. At 4.8 a second the rare things came so
# slowly that tesla ammo 10 made 4 a minute in its first half hour and reached its plan after two hours; at 7.2 it makes
# the plan from the start. The loop stops the scrap when it has enough on it.
LEAST_SCRAP = 7.2
FILL = 0.9  # new scrap stops when the loop holds this share of what fits on it (at 0.6 a small loop stopped its scrap: 52 of 60; at 0.8 EM 60 made 57 to 59)
LEFT = 3  # the column of the loop that runs north; the scrap goes down west of it
ROBOT_SPEED, ROBOT_CARGO = 3.0, 1  # tiles a second and things, without any research on robots
STATION = 3  # requester, arm and one tile of belt west of the line
STATION_RATE = 4.0  # things a second one arm puts from a requester chest onto a belt
ROBOTS_EACH = 30  # robots one roboport can keep charged with room to spare
ROBOTS_MOST = 50  # ... and with no more than so many it still has to do


@dataclass
class Factory:
    variant: BlueprintVariant
    ports: list[dict[str, Any]]  # way, name, kind, x, y: what comes in and what leaves
    chests: dict[str, list[tuple[int, int]]]  # the chests of the block, by kind
    requesters: dict[str, list[tuple[int, int]]]
    loop: tuple[int, int]  # one tile of the loop
    robots: int  # logistic robots the player puts into the roboports
    scrap_recyclers: int
    surplus_recyclers: int
    roboports: int
    shape: Shape | None = None


def surplus_needed(scrap: float, chests: bool = True, spare: float = SPARE) -> int:
    """Recyclers that destroy everything a second of `scrap` gives, when nobody takes anything."""
    s = scrap_block.sums(scrap, {}, chests)
    busy = sum(load * max(RECYCLE[k][0] / scrap_block.RECYCLER_SPEED, 1 / ARM_RATE) for k, load in s.load.items() if k in RECYCLE)
    return math.ceil(busy * spare)


def _one_lane_short(scrap: float, belt: str) -> bool:
    """A recycler drops onto one lane. With the scrap recyclers in one row everything that goes onto the loop takes the
    same lane: when it has not a quarter more room than the scrap, the last recycler cannot put anything out
    (superconductor on a basic belt: 43 a minute of 45; processing units on a turbo belt: 22 of 30)."""
    return scrap * 1.25 > BELTS[belt].items_per_sec / 2


def _belt_for(scrap: float) -> str:
    """The loop carries what comes out of the recyclers again and again: about a quarter more than the scrap. The basic
    belt only when one of its lanes is enough: a fast belt is cheap, a second row of recyclers takes ground. Above that
    the second row is taken rather than a belt the player may not have."""
    return next((name for name, b in BELTS.items() if b.items_per_sec >= scrap * 1.25
                 and not (name == "transport-belt" and _one_lane_short(scrap, name))), list(BELTS)[-1])


@dataclass(frozen=True)
class Shape:
    """How large the loop is: so many columns of machines and chests, and what stands in them."""

    width: int
    scrap_rows: int  # rows of recyclers for the scrap: 1 or 2
    scrap_recyclers: int
    chest_rows: int  # 1: every chest has an arm on both sides; 2: two chests in a column, an arm each
    surplus_rows: tuple[int, ...]  # recyclers in each row for what nobody took
    maker: bool  # steel becomes chests first, at the start of the first of those rows

    @property
    def height(self) -> int:
        chest_run = 13 if self.scrap_rows == 2 else 6
        last = chest_run + 3 + self.chest_rows + 6 * len(self.surplus_rows)
        runs = (2 if self.scrap_rows == 2 else 1) + 1 + len(self.surplus_rows)
        return last + 1 + runs % 2  # an odd number of runs needs one more that leads back west


MAKER_COLUMNS = 6  # the assembler, its arm and the recycler for steel chests


def shapes(scrap: float, wanted: dict[str, float], belt: str) -> list[Shape]:
    """The loop at every width it can have."""
    n = math.ceil(scrap * 1.03 / SCRAP_EACH)
    plates = scrap_block.sums(scrap, {}, chests=False).load[STEEL] * RECYCLE[STEEL][0] / scrap_block.RECYCLER_SPEED
    maker = plates > 3  # a few recyclers more are smaller than the assembler
    out = []
    for width in range(MAKER_COLUMNS + 2 if maker else 8, 61):
        # two rows, one above the loop and one below, drop onto both lanes
        scrap_rows = 1 if 2 * n <= width and not (n > 1 and _one_lane_short(scrap, belt)) else 2
        if scrap_rows == 2 and 2 * math.ceil(n / 2) > width:
            continue
        surplus = surplus_needed(scrap, maker, SPARE_ONE_LANE if scrap_rows == 1 else SPARE)
        single = len(KINDS) + len(wanted)
        chest_rows = 1 if single <= width else 2
        if chest_rows == 2 and len(wanted) + math.ceil((len(KINDS) - len(wanted)) / 2) > width:
            continue
        rows: list[int] = []
        left = surplus
        while left > 0:
            room = (width - (MAKER_COLUMNS if maker and not rows else 0)) // 2
            rows.append(min(room, left))
            left -= rows[-1]
        if not rows:
            rows = [0]
        out.append(Shape(width, scrap_rows, n, chest_rows, tuple(rows), maker))
    return out


def _run(s: scrap_block.Site, corners: list[tuple[int, int]]) -> int:
    """A closed belt along the corners; how many tiles it has."""
    tiles = 0
    for (x, y), (x1, y1) in zip(corners, corners[1:] + corners[:1]):
        dx, dy = (x1 > x) - (x1 < x), (y1 > y) - (y1 < y)
        way = {(1, 0): EAST, (-1, 0): WEST, (0, 1): SOUTH, (0, -1): NORTH}[dx, dy]
        while (x, y) != (x1, y1):
            s.lay(x, y, way)
            x, y, tiles = x + dx, y + dy, tiles + 1
    return tiles


def _block(shape: Shape, wanted: dict[str, float], belt: str) -> tuple[scrap_block.Site, dict[str, list[tuple[int, int]]], int]:
    """The loop with its recyclers and chests, and its last column. `wanted`: what the line takes a second, as things on the loop."""
    s = scrap_block.Site(belt)
    first = LEFT + 2  # the first column of machines
    right = first + shape.width  # the column of the loop that runs south
    chest_run = 13 if shape.scrap_rows == 2 else 6
    after = chest_run + 3 + shape.chest_rows  # the run below the chests
    runs = ([6] if shape.scrap_rows == 2 else []) + [chest_run] + [after + 6 * i for i in range(len(shape.surplus_rows) + 1)]
    if len(runs) % 2:
        runs.append(runs[-1] + 1)
    corners: list[tuple[int, int]] = []
    for i, y in enumerate(runs):  # east, west, east, ...: the turns are at the right and, one column in, at the left
        west_end = LEFT if i == 0 else LEFT + 1
        if i % 2 == 0:
            corners += [(west_end, y), (right, y)]
        else:
            corners += [(right, y), (LEFT if i == len(runs) - 1 else LEFT + 1, y)]
    tiles = _run(s, corners)

    # the scrap: in from the left, a belt over each row of the first recyclers
    n, top = shape.scrap_recyclers, shape.scrap_recyclers if shape.scrap_rows == 1 else math.ceil(shape.scrap_recyclers / 2)
    s.lay(-1, 0)
    if shape.scrap_rows == 1:
        s.lay(0, 0, to=(first + 2 * top - 2, 0))
    else:
        s.split(0, 0, EAST)
        s.lay(1, 0, to=(first + 2 * top - 2, 0))
        s.lay(1, 1, SOUTH, to=(1, 11))
        s.lay(1, 12)  # and under the loop
        s.put(s.belt.underground_name, LEFT - 1, 12, EAST, "in_belt", io_type="input")
        s.put(s.belt.underground_name, LEFT + 1, 12, EAST, "in_belt", io_type="output")
        s.lay(LEFT + 2, 12, to=(first + 2 * (n - top) - 2, 12))
    for k in range(n):
        up, x = k < top, first + 2 * (k if k < top else k - top)
        s.arm(x, 1 if up else 11, NORTH if up else SOUTH)
        s.recycler(x, 2 if up else 7, SOUTH if up else NORTH)

    # the chests: the loop passes above them and below them. What the line takes stands east, near the line
    others = [k for k in KINDS if k not in wanted]
    taken = [k for k in KINDS if k in wanted]
    columns: list[tuple[str, str | None]]
    if shape.chest_rows == 1:
        columns = [(k, None) for k in others + [k for k in taken for _ in range(2)]]
    else:
        columns = [(others[i], others[i + 1] if i + 1 < len(others) else None) for i in range(0, len(others), 2)] + [(k, k) for k in taken]
    chests: dict[str, list[tuple[int, int]]] = {}
    y = chest_run + 1

    def kept(kind: str, to_chest: int) -> dict[str, Any]:
        """Of what the line does not take only a little is kept, by a wire to its chest: what it is made of when
        recycled must not wait until hundreds lie in chests (in a small order the plastic came half an hour late)."""
        return {} if kind in wanted else {"condition": {"wire": [[0, to_chest]], "below": KEPT}}

    for i, (kind, second) in enumerate(columns):
        x = right - len(columns) + i
        stacked = [(kind, y + 1, y, NORTH)] + ([(second, y + 2, y + 3, SOUTH)] if second else [])
        for what, at, arm, side in stacked:
            s.arm(x, arm, side, filters=[what], **kept(what, at - arm))
            s.put(PROVIDER, x, at, role="chest", slots=4 if what in wanted else 1)
            chests.setdefault(what, []).append((x, at))
        if shape.chest_rows == 1:
            s.arm(x, y + 2, SOUTH, filters=[kind], **kept(kind, -1))

    # what nobody took: rows of recyclers, each from one run of the loop onto the next. Only the first row, the one next
    # after the chests, takes everything: what a row puts out has to pass the later rows before it is at the chests
    # again, so those leave alone what the line takes and recycling gives (in the game 23 processing units a minute of
    # 30: the green circuits were recycled on their way to the chests)
    made = {result for kind, (_, gives) in RECYCLE.items() for result in gives if result != kind}  # ice gives only ice
    spared = [k for k in taken if k in made][:5]  # an arm has five filters
    for i, count in enumerate(shape.surplus_rows):
        y, x = after + 6 * i + 1, first
        if shape.maker and i == 0:  # steel into chests first: a chest is recycled far faster than its plates
            s.arm(first, y, NORTH, filters=[STEEL])
            s.put(ASSEMBLER, first, y + 1, width=3, height=3, recipe="steel-chest")
            s.arm(first + 3, y + 2, WEST)
            s.recycler(first + 4, y + 1, SOUTH)
            x += MAKER_COLUMNS
        for k in range(count):
            s.arm(x + 2 * k, y, NORTH, **({"filters": spared, "filter_but": True} if i and spared else {}))
            s.recycler(x + 2 * k, y + 1, SOUTH)

    # the counter: the whole loop added up; new scrap only below the limit
    limit = int(tiles * 8 * FILL)
    s.put("arithmetic-combinator", 2, 1, SOUTH, "circuit", 1, 2, condition={"sum": [LEFT - 2, 5]})
    at = s.at[-1, 0]
    s.things[s.things.index(at)] = s.at[-1, 0] = at.model_copy(update={"condition": {"count": [3, 1], "below": limit}})
    return s, chests, right


class _NoFit(Exception):
    """This arrangement has no room for something; the text says for what."""


@dataclass(frozen=True)
class Line:
    """The line of an order, moved to (0, 0)."""

    entities: list[PlacedEntity]  # without the signs of its inputs
    goals: dict[str, tuple[int, int]]  # the first tile of every input, on its left side
    fluids: frozenset[str]
    product: str
    out: tuple[int, int]
    width: int
    height: int


def _line_of(line: BlueprintVariant, config: Any) -> Line:
    inputs, outputs = _detect_io_ports(line, config)
    names = [p["name"] for p in inputs]
    if doubled := sorted({k for k in names if names.count(k) > 1}):
        raise ScrapError(f"The line takes {', '.join(doubled)} on more than one belt")
    ox, oy = min(e.x for e in line.entities), min(e.y for e in line.entities)
    if any(p["x"] != ox for p in inputs):
        raise ScrapError("An input of the line is not on its left side")
    things = unsigned([e.model_copy(update={"x": e.x - ox, "y": e.y - oy}) for e in line.entities], set(names))
    return Line(things, {p["name"]: (0, p["y"] - oy) for p in inputs}, frozenset(p["name"] for p in inputs if p["kind"] == "fluid"),
                outputs[0]["name"], (outputs[0]["x"] - ox, outputs[0]["y"] - oy), max(e.x2 for e in things), max(e.y2 for e in things))


@dataclass(frozen=True)
class Place:
    """Where the line stands: its top left corner, in the tiles of the loop."""

    x: int
    y: int
    side: str  # "right" of the loop or "below" it





def places(shape: Shape, line: Line) -> list[Place]:
    east = LEFT + 2 + shape.width  # the last column of the loop
    out = [Place(east + 1 + STATION + more, y, "right") for more in (0, 1, 2, 4, 6, 9)
           for y in {0, max(0, shape.height - line.height)}]
    out += [Place(max(STATION, east + 1 - line.width), shape.height + more, "below") for more in (0, 1, 2, 4, 7)]
    return out


def _outline(shape: Shape, line: Line, place: Place) -> tuple[int, int]:
    """Width and height before anything that only fills free ground."""
    return max(LEFT + 3 + shape.width, place.x + line.width) + 1, max(shape.height, place.y + line.height)


def _covers(port: tuple[int, int], t: tuple[int, int]) -> bool:  # a logistic area is 50 by 50 around the middle of a roboport
    return -23 <= t[0] - port[0] < 27 and -23 <= t[1] - port[1] < 27


def _roboports(used: set[tuple[int, int]], box: tuple[int, int, int, int], points: list[tuple[int, int]], count: int,
               outside: bool) -> list[tuple[int, int]]:
    """Roboports in ground that is free: their areas over every chest, and enough of them to charge `count` robots.
    `outside`: they may also stand in a column west or east of everything (a page that is placed on its own)."""
    ox, oy, x1, y1 = box
    inside = [(x, y) for x in range(ox, x1 - 3) for y in range(oy, y1 - 3) if not {(x + i, y + j) for i in range(4) for j in range(4)} & used]
    beside = [(x, y) for x in (ox - 5, x1 + 1) for y in range(oy, max(y1 - 3, oy + 1), 4)] if outside else []
    wanted_ports, placed = math.ceil(count / ROBOTS_EACH), []
    uncovered = list(points)
    while uncovered or len(placed) < wanted_ports:
        best = None
        for squares in (inside, beside):
            free = [p for p in squares if all(abs(p[0] - q[0]) >= 4 or abs(p[1] - q[1]) >= 4 for q in placed)]
            found = max(free, key=lambda p: (sum(_covers(p, t) for t in uncovered), sum(_covers(p, t) for t in points)), default=None)
            if found is not None and (not uncovered or any(_covers(found, t) for t in uncovered)):
                best = found
                break
        if best is None:
            if uncovered or len(placed) < math.ceil(count / ROBOTS_MOST):
                raise _NoFit("no room for the roboports")
            break
        placed.append(best)
        uncovered = [t for t in uncovered if not _covers(best, t)]
    return placed


@dataclass
class _Laid:
    things: list[PlacedEntity]
    ports: list[dict[str, Any]]
    requesters: dict[str, list[tuple[int, int]]]
    robots: int
    roboports: int
    moved: tuple[int, int]  # what was added to every tile of the loop and the line


def _join(s: scrap_block.Site | None, chests: dict[str, list[tuple[int, int]]], line: Line | None, place: Place,
          needs: dict[str, float], wanted: dict[str, float], belt: str, scrap: float, count: int | None = None) -> _Laid:
    """The loop `s` with the line at `place`; or one of the two alone, with roboports of its own."""
    alone = s is None or line is None
    b = BELTS[belt]
    block = list(s.things) if s else []
    lines = [e.model_copy(update={"x": e.x + place.x, "y": e.y + place.y}) for e in line.entities] if line else []
    goal = {n: (x + place.x, y + place.y) for n, (x, y) in line.goals.items()} if line else {}
    things: list[PlacedEntity] = list(lines)
    used = tiles_of(block) | tiles_of(lines)
    if tiles_of(block) & tiles_of(lines):
        raise _NoFit("the line stands on the loop")
    requesters: dict[str, list[tuple[int, int]]] = {}
    ox, oy = min(e.x for e in block + lines), min(e.y for e in block + lines)
    x1, y1 = max(e.x2 for e in block + lines), max(e.y2 for e in block + lines)
    if s is None:  # room of its own for the stations west of the line and for the ice plant under it
        ox, y1 = ox - 8, y1 + 4

    def add(e: PlacedEntity) -> PlacedEntity:
        taken = tiles_of([e])
        if taken & used:
            raise _NoFit(f"no room for a {e.name}")
        used.update(taken)
        things.append(e)
        return e

    def free(tiles: set[tuple[int, int]]) -> bool:
        return not tiles & used and all(ox <= x < x1 and oy <= y < y1 for x, y in tiles)

    def request(name: str, x: int, y: int, amount: float, way: Direction21) -> None:
        """A requester chest at (x, y) and its arm, which takes from the side `way` of the arm."""
        dx, dy = way.dx_dy()
        add(PlacedEntity(name=REQUESTER, x=x, y=y, role="chest", requests={name: max(20, math.ceil(amount * 60))}))
        add(PlacedEntity(name=ARM, x=x - dx, y=y - dy, direction=way, role="inserter"))
        requesters.setdefault(name, []).append((x, y))

    solids = [n for n in line.goals if n not in line.fluids] if line else []
    arms = {n: max(1, math.ceil(needs[n] / STATION_RATE)) for n in solids}
    for name in solids:  # a belt tile and, where one arm is enough, the arm at its end
        gx, gy = goal[name]
        add(PlacedEntity(name=b.belt_name, x=gx - 1, y=gy, direction=EAST, role="in_belt"))
        if arms[name] == 1:
            request(name, gx - 3, gy, needs[name], WEST)
    for name in solids:  # where one arm is not enough: more from the sides, on a belt that grows west
        if arms[name] == 1:
            continue
        gx, gy = goal[name]
        left, column = arms[name] - 1, gx - 1  # the last one stands at the end of the belt
        while True:
            for side in (-1, 1):
                if left and free({(column, gy + side), (column, gy + 2 * side)}):
                    request(name, column, gy + 2 * side, needs[name] / arms[name], NORTH if side < 0 else SOUTH)
                    left -= 1
            if not left and free({(column - 1, gy), (column - 2, gy)}):
                request(name, column - 2, gy, needs[name] / arms[name], WEST)
                break
            column -= 1
            if column < gx - 8:
                raise _NoFit(f"no room for the arms that bring {name}")
            add(PlacedEntity(name=b.belt_name, x=column, y=gy, direction=EAST, role="in_belt"))

    # pipes: water from ice that robots bring into a chemical plant, the other fluids from an edge of the whole
    ports: list[dict[str, Any]] = []
    if line:
        near = {(e.x + dx, e.y + dy) for e in lines if e.name.startswith("pipe") for dx, dy in ((0, 1), (1, 0), (0, -1), (-1, 0))}
        standing = spans(block + lines)
        bounds = (ox, oy, x1 - 1, y1 - 1)
        outside = sorted(line.fluids - {WATER})
        starts: list[tuple[tuple[int, int], tuple[int, int]]] = []  # a tile at an edge and the way into the whole
        starts += [((x, y1 - 1), (0, -1)) for x in range(ox, x1)] + [((ox, y), (1, 0)) for y in range(oy, y1)] + [((x, oy), (0, 1)) for x in range(ox, x1)]

        def inlets(name: str) -> list[tuple[tuple[int, int], tuple[int, int]]]:
            open_ = [t for t in starts if t[0] not in used and t[0] not in near]
            return sorted(open_, key=lambda t: math.dist(t[0], goal[name]))[::3][:6]

        plants: list[tuple[int, int] | None] = [None]
        if WATER in line.fluids:
            spots = [(x, y) for x in range(ox + 2, x1 - 3) for y in range(oy, y1 - 2)
                     if free({(x + i, y + j) for i in range(4) for j in range(3)} | {(x - 1, y + 1), (x - 2, y + 1)})
                     and not {(x + i, y + j) for i in range(-1, 5) for j in range(-1, 4)} & near]
            plants = sorted(spots, key=lambda t: math.dist(t, goal[WATER]))[:60:5]
            if not plants:
                raise _NoFit("no room for the plant that melts ice")
        found = None
        for spot, shift in ((spot, shift) for spot in plants for shift in range(3)):
            nets: list[Net] = []
            blocked = set(used)
            if spot is not None:
                px, py = spot
                blocked |= {(px + i, py + j) for i in range(3) for j in range(3)} | {(px - 1, py + 1), (px - 2, py + 1)}
                nets.append(Net(WATER, True, (px + 3, py), (1, 0), goal[WATER]))
            for name in outside:
                choice = inlets(name)
                if len(choice) <= shift:
                    break
                nets.append(Net(name, True, choice[shift][0], choice[shift][1], goal[name]))
            else:
                if found := connect(nets, blocked, near, bounds, belt, tries=6, standing=standing):
                    break
        if found is None:
            raise _NoFit("no way for the pipes")
        if spot is not None:
            request(ICE, spot[0] - 2, spot[1] + 1, wanted[ICE], WEST)
            add(PlacedEntity(name=PLANT, x=spot[0], y=spot[1], width=3, height=3, direction=WEST, role="primary", recipe="ice-melting"))
        for net in nets:
            for e in entities_of(found[0][net.name], net.fluid, belt):
                add(e)
        ports += [{"way": "in", "name": net.name, "kind": "fluid", "x": net.start[0], "y": net.start[1], "per_sec": needs[net.name]}
                  for net in nets if net.name != WATER]
        ports.append({"way": "out", "name": line.product, "kind": "item", "x": line.out[0] + place.x, "y": line.out[1] + place.y})
    if s:
        ports.append({"way": "in", "name": SCRAP, "kind": "item", "x": -1, "y": 0, "per_sec": scrap})

    if count is None:
        count = robots(wanted, chests, requesters)
    points = [t for v in chests.values() for t in v] + [t for v in requesters.values() for t in v]
    squares = _roboports(used, (ox, oy, x1, y1), points, count, alone)
    for x, y in squares:
        add(PlacedEntity(name=ROBOPORT, x=x, y=y, width=4, height=4, role="roboport"))

    whole = block + things
    dx, dy = -min(e.x for e in whole), -min(e.y for e in whole)
    whole = [e.model_copy(update={"x": e.x + dx, "y": e.y + dy}) for e in whole]
    width, height = max(e.x2 for e in whole), max(e.y2 for e in whole)
    try:
        _power(whole, width, height)
    except ScrapError as exc:
        raise _NoFit(str(exc)) from exc
    if not link_poles(whole, width, height, "substation"):
        raise _NoFit("no place for the poles")
    return _Laid(whole, [{**p, "x": p["x"] + dx, "y": p["y"] + dy} for p in ports],
                 {k: [(x + dx, y + dy) for x, y in v] for k, v in requesters.items()}, count, len(squares), (dx, dy))


def _wanted(needs: dict[str, float]) -> dict[str, float]:
    """What the line takes a second, as things on the loop: water is ice."""
    out = {k: r for k, r in needs.items() if k in RECYCLE}
    if WATER in needs:
        out[ICE] = out.get(ICE, 0.0) + needs[WATER] / WATER_EACH
    return out


def _made(shape: Shape, wanted: dict[str, float], belt: str) -> tuple[scrap_block.Site, dict[str, list[tuple[int, int]]]]:
    s, chests, _ = _block(shape, wanted, belt)
    try:
        feed_with_poles(s, [e for e in s.things if e.name in (RECYCLER, ARM, ASSEMBLER, "arithmetic-combinator")])
    except AssertionError as exc:  # a loop so tight that no free tile feeds one of the machines
        raise _NoFit(str(exc)) from exc
    return s, chests


def _factory(laid: _Laid, chests: dict[str, list[tuple[int, int]]], shape: Shape, line: BlueprintVariant | None,
             kw: float, rate: float) -> Factory:
    """`kw`: what the loop takes; `line`: whose other numbers the drawing keeps."""
    dx, dy = laid.moved
    for p in laid.ports:
        if p["way"] == "out":
            p["per_sec"] = rate
    width, height = max(e.x2 for e in laid.things), max(e.y2 for e in laid.things)
    fields = {"entities": laid.things, "tile_width": width, "tile_height": height, "path_name": "Scrap order", "copies": 1, "repeat": None,
              "occupied_tiles": sum(e.width * e.height for e in laid.things), "power_mw": round((line.power_mw if line else 0.0) + kw / 1000, 3),
              "raw_inputs_per_sec": {p["name"]: p["per_sec"] for p in laid.ports if p["way"] == "in"}, "byproducts_per_sec": {}}
    variant = (line.model_copy(update={**fields, "variant_id": f"{line.variant_id} scrap"}) if line else
               BlueprintVariant(variant_id="scrap loop", path_tagline="", strategy_tag="scrap|recycling|none", items_per_sec=0.0,
                                beacons_avg=0.0, max_belt_load_pct=0.0, planet="fulgora", **fields))
    return Factory(storms.with_rods(variant), laid.ports, {k: [(x + dx, y + dy) for x, y in v] for k, v in chests.items()},
                   laid.requesters, (LEFT + dx, 6 + dy), laid.robots, shape.scrap_recyclers, sum(shape.surplus_rows), laid.roboports, shape)


def _kw(things: list[PlacedEntity]) -> float:
    return sum(scrap_block.POWER_KW.get(e.name, 0.0) for e in things)


# Not the smallest layout at any price: one may take this much more ground than the smallest when it saves at least twice
# that share of logistic robots (EM 60 takes some 300 of them, and the player has to make every one)
MORE_GROUND = 0.15
MOST_LAYOUTS = 40  # of one line: joining them takes time


def ground(factory: Factory) -> int:
    return factory.variant.tile_width * factory.variant.tile_height


def preferred(found: list[Factory]) -> list[Factory]:
    """Layouts of one order in the order they are to be taken: the one to give out first, then the others by ground."""
    by_ground = sorted(found, key=lambda f: (ground(f), f.robots))
    least = by_ground[0]

    def worth(f: Factory) -> bool:
        more = ground(f) / ground(least) - 1
        return f.robots < least.robots and more <= MORE_GROUND and least.robots - f.robots >= 2 * more * least.robots

    first = min((f for f in by_ground if worth(f)), key=lambda f: (f.robots, ground(f)), default=least)
    return [first, *(f for f in by_ground if f is not first)]


def layouts(scrap: float, needs: dict[str, float], line: BlueprintVariant, config: Any, belt: str | None = None) -> list[Factory]:
    """`needs`: what the line takes a second, fluids too; `line`: the line as the search gave it. Of every width of the
    loop and every place of the line those on which everything finds room, from the smallest outline to one that is
    MORE_GROUND larger."""
    wanted, belt = _wanted(needs), belt or _belt_for(scrap)
    beside = _line_of(line, config)
    tries = [(shape, place) for shape in shapes(scrap, wanted, belt) for place in places(shape, beside)]
    tries.sort(key=lambda t: (math.prod(_outline(t[0], beside, t[1])), max(_outline(t[0], beside, t[1]))))
    made: dict[Shape, tuple[scrap_block.Site, dict[str, list[tuple[int, int]]]] | str] = {}
    out: list[Factory] = []
    why, most = "no shape", math.inf
    for shape, place in tries:
        area = math.prod(_outline(shape, beside, place))
        if area > most or len(out) >= MOST_LAYOUTS:
            break
        if shape not in made:
            try:
                made[shape] = _made(shape, wanted, belt)
            except _NoFit as exc:
                made[shape] = str(exc)
        if isinstance(block := made[shape], str):
            why = block
            continue
        s, chests = block
        try:
            laid = _join(s, chests, beside, place, needs, wanted, belt, scrap)
        except _NoFit as exc:
            why = str(exc)
            continue
        most = min(most, area * (1 + MORE_GROUND))
        out.append(_factory(laid, chests, shape, line, _kw(s.things), config.target_items_per_sec))
    if not out:
        raise ScrapError(f"The loop and the line cannot be put together: {why}")
    return out


def _dug(row: list[Tile], taken: set[Tile]) -> list[PlacedEntity]:
    """Pipe over the tiles of a straight run, one after another, under the ground wherever it can be. On a tile of `taken`
    nothing comes up."""
    out: list[PlacedEntity] = []
    i = 0
    while i < len(row):
        if row[i] in taken:
            raise ScrapError("no way for the pipe between the factories")
        ends = [k for k in range(i + 1, min(i + PIPE_HOP, len(row))) if row[k] not in taken and (k + 1 == len(row) or row[k + 1] not in taken)]
        if not ends:
            out.append(PlacedEntity(name="pipe", x=row[i][0], y=row[i][1], role="pipe"))
            i += 1
            continue
        end = ends[-1]
        way = (row[i + 1][0] - row[i][0], row[i + 1][1] - row[i][1])
        for (x, y), side in ((row[i], (-way[0], -way[1])), (row[end], way)):  # it points at its open side
            out.append(PlacedEntity(name="pipe-to-ground", x=x, y=y, direction=WAY_OF[side], role="pipe"))
        i = end + 1
    return out


def stacked(factory: Factory, count: int) -> Factory:
    """The same factory `count` times, one under another, in one blueprint. Each has its own belt of scrap; the fluid from
    outside comes in once, at the left, and the product leaves on one belt at the right where that belt can carry it."""
    v = factory.variant
    fluids = [p for p in factory.ports if p["kind"] == "fluid"]
    if len(fluids) > 1:
        raise ScrapError("more than one fluid from outside")
    fluid = fluids[0] if fluids else None
    out = next(p for p in factory.ports if p["way"] == "out")
    scrap = next(p for p in factory.ports if p["name"] == SCRAP)
    pitch, left, down = v.tile_height + (3 if fluid else 2), 2 if fluid else 0, 2 if fluid else 0
    things = [e.model_copy(update={"x": e.x + left, "y": e.y + down + i * pitch}) for i in range(count) for e in v.entities]
    taken = tiles_of(things)

    def add(new: list[PlacedEntity]) -> None:
        for e in new:
            if tiles_of([e]) & taken:
                raise ScrapError(f"no room for a {e.name} between the factories")
            taken.update(tiles_of([e]))
            things.append(e)

    def at(p: dict[str, Any], i: int) -> Tile:
        return p["x"] + left, p["y"] + down + i * pitch

    def stands(p: dict[str, Any]) -> PlacedEntity:
        return next(e for e in v.entities if (e.x, e.y) == (p["x"], p["y"]))

    ports: list[dict[str, Any]] = []
    if fluid:
        belt, end = stands(scrap).name, stands(fluid)
        for i in range(count):  # the belt of scrap goes over the pipe
            x, y = at(scrap, i)
            add([PlacedEntity(name=belt, x=k, y=y, direction=EAST, role="in_belt") for k in range(x)])
        side = end.direction if end.name == "pipe-to-ground" else NORTH if fluid["y"] == 0 else WEST if fluid["x"] == 0 else SOUTH
        joins: list[int] = []
        for i in range(count):  # from every factory to the first column
            x, y = at(fluid, i)
            if side == WEST:
                add(_dug([(k, y) for k in range(x - 1, 0, -1)], taken))
                joins.append(y)
                continue
            step = -1 if side == NORTH else 1
            row = down + i * pitch + (-2 if side == NORTH else v.tile_height)  # two above: the column has to dive before the scrap, which may be on the first row
            add(_dug([(x, k) for k in range(y + step, row, step)], taken))
            add([PlacedEntity(name="pipe", x=x, y=row, role="pipe"), *_dug([(k, row) for k in range(x - 1, 0, -1)], taken)])
            joins.append(row)
        for a, b in zip(joins, joins[1:]):
            add([PlacedEntity(name="pipe", x=0, y=a, role="pipe"), *_dug([(0, k) for k in range(a + 1, b)], taken)])
        add([PlacedEntity(name="pipe", x=0, y=joins[-1], role="pipe")])
        ports.append({**fluid, "x": 0, "y": joins[0], "per_sec": fluid["per_sec"] * count})
    ports += [{**scrap, "x": 0, "y": at(scrap, i)[1]} for i in range(count)]

    # the product: every end runs on to the right edge and into one belt that goes down beside the factories
    width, name = max(e.x2 for e in things), stands(out).name
    tier = next((b for b in BELTS.values() if name in (b.belt_name, b.underground_name)), None)
    rate = float(out.get("per_sec") or 0.0)
    rows = [[(x, at(out, i)[1]) for x in range(at(out, i)[0] + 1, width)] for i in range(count)]
    if tier and (count - 1) * rate <= tier.items_per_sec / 2 * 0.9 and not any(t in taken for row in rows for t in row):
        top, bottom = at(out, 0)[1], at(out, count - 1)[1]
        add([PlacedEntity(name=tier.belt_name, x=x, y=y, direction=EAST, role="out_belt") for row in rows for x, y in row])
        add([PlacedEntity(name=tier.belt_name, x=width, y=y, direction=EAST if y == bottom else SOUTH, role="out_belt") for y in range(top, bottom + 1)])
        ports.append({**out, "x": width, "y": bottom, "per_sec": rate * count})
    else:
        ports += [{**out, "x": at(out, i)[0], "y": at(out, i)[1]} for i in range(count)]

    width, height = max(e.x2 for e in things), max(e.y2 for e in things)
    if not link_poles(things, width, height, "substation"):
        raise ScrapError("no place for the poles between the factories")
    variant = v.model_copy(update={
        "entities": things, "tile_width": width, "tile_height": height, "occupied_tiles": sum(e.width * e.height for e in things),
        "power_mw": round(v.power_mw * count, 3), "items_per_sec": v.items_per_sec * count, "variant_id": f"{v.variant_id} x{count}",
        "raw_inputs_per_sec": {k: r * count for k, r in v.raw_inputs_per_sec.items()}})

    def all_of(places: dict[str, list[Tile]]) -> dict[str, list[Tile]]:
        return {k: [(x + left, y + down + i * pitch) for i in range(count) for x, y in tiles] for k, tiles in places.items()}

    return Factory(storms.with_rods(variant), ports, all_of(factory.chests), all_of(factory.requesters),
                   (factory.loop[0] + left, factory.loop[1] + down), factory.robots * count, factory.scrap_recyclers * count,
                   factory.surplus_recyclers * count, factory.roboports * count, factory.shape)


def build(scrap: float, needs: dict[str, float], line: BlueprintVariant, config: Any, belt: str | None = None) -> Factory:
    """The layout of `layouts` to give out: see `preferred`."""
    return preferred(layouts(scrap, needs, line, config, belt))[0]


def ring_alone(scrap: float, needs: dict[str, float], belt: str | None = None, shape: Shape | None = None) -> Factory:
    """The loop with its recyclers and chests, and roboports of its own. Without `shape`, the smallest that can be built."""
    wanted, belt = _wanted(needs), belt or _belt_for(scrap)
    tries = [shape] if shape else sorted(shapes(scrap, wanted, belt), key=lambda c: ((c.width + 7) * c.height, max(c.width + 7, c.height)))
    why = "no shape"
    for shape in tries:
        try:  # no line: nobody knows how far the robots fly, so enough roboports for the chests
            s, chests = _made(shape, wanted, belt)
            laid = _join(s, chests, None, Place(0, 0, "right"), needs, wanted, belt, scrap, count=ROBOTS_EACH)
        except _NoFit as exc:
            why = str(exc)
            continue
        return _factory(laid, chests, shape, None, _kw(s.things), 0.0)
    raise ScrapError(f"The loop cannot be built: {why}")


def line_alone(scrap: float, needs: dict[str, float], line: BlueprintVariant, config: Any, count: int, belt: str | None = None) -> Factory:
    """The line with its requester chests, the ice plant and roboports of its own, for `count` robots."""
    wanted, belt = _wanted(needs), belt or _belt_for(scrap)
    shape = Shape(0, 1, 0, 1, (), False)
    try:
        laid = _join(None, {}, _line_of(line, config), Place(0, 0, "right"), needs, wanted, belt, scrap, count=count)
    except _NoFit as exc:
        raise ScrapError(f"The line cannot be given its stations: {exc}") from exc
    return _factory(laid, {}, shape, line, 0.0, config.target_items_per_sec)


def _power(things: list[PlacedEntity], width: int, height: int) -> None:
    """A pole for everything that takes power and has none yet: roboports, stations, the ice plant."""
    taken = tiles_of(things)
    poles = [e for e in things if e.role == "pole"]

    def fed(e: PlacedEntity, x: int, y: int, size: int, supply: int) -> bool:
        x0, y0 = x + size / 2 - supply / 2, y + size / 2 - supply / 2
        return e.x < x0 + supply and e.x2 > x0 and e.y < y0 + supply and e.y2 > y0

    supply = {"medium-electric-pole": 7, "substation": 18, "small-electric-pole": 5, "big-electric-pole": 4}
    left = [e for e in things if e.name in (RECYCLER, ARM, ASSEMBLER, PLANT, ROBOPORT, "arithmetic-combinator")
            and not any(fed(e, p.x, p.y, p.width, supply[p.name]) for p in poles)]
    free = [(x, y) for x in range(width) for y in range(height) if (x, y) not in taken]
    while left:
        best = max(free, key=lambda t: sum(fed(e, t[0], t[1], 1, 7) for e in left))
        got = [e for e in left if fed(e, best[0], best[1], 1, 7)]
        if not got:
            raise ScrapError(f"No place for a pole at {left[0].name}")
        things.append(PlacedEntity(name="medium-electric-pole", x=best[0], y=best[1], role="pole"))
        free.remove(best)
        left = [e for e in left if e not in got]


def robots(wanted: dict[str, float], chests: dict[str, list[tuple[int, int]]], requesters: dict[str, list[tuple[int, int]]]) -> int:
    """Logistic robots that carry everything the line takes, without research on robots, twice as many as the flow needs, for charging and waiting."""
    busy = 0.0
    for kind, rate in wanted.items():
        far = sum(math.dist(c, requesters[kind][0]) for c in chests[kind]) / len(chests[kind])
        busy += rate * (2 * far / ROBOT_SPEED + 2.0) / ROBOT_CARGO
    return max(20, math.ceil(busy * 2 / 10) * 10)
