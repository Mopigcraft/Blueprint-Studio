"""Turn a finished cell into a puzzle piece: only the tiles it really uses, plus the places where belts and pipes attach.

A cell is laid out with its own feed belts from the top edge and an exit belt to the right edge. Those are peeled off
here, because the assembled factory feeds cells from any side. What is left can have any right-angled outline.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Literal

from bp_studio.catalog import BELTS, PIPE_TUNNEL_REACH, get_fluidbox_ports
from bp_studio.models import BlueprintVariant, Direction21, PlacedEntity, StudioConfig
from bp_studio.oracle import _detect_io_ports

Tile = tuple[int, int]
VEC: dict[int, Tile] = {0: (0, -1), 4: (1, 0), 8: (0, 1), 12: (-1, 0)}
BELT_NAMES = {b.belt_name for b in BELTS.values()}
SPLITTER_NAMES = {b.splitter_name for b in BELTS.values()}
UNDERGROUND_SPAN = {b.underground_name: b.max_underground_gap + 1 for b in BELTS.values()}


def is_belt(e: PlacedEntity) -> bool:
    return e.name in BELT_NAMES or e.name in SPLITTER_NAMES or e.name in UNDERGROUND_SPAN


def is_pipe(e: PlacedEntity) -> bool:
    return e.name in ("pipe", "pipe-to-ground")


def tiles_of(e: PlacedEntity) -> list[Tile]:
    return [(x, y) for x in range(e.x, e.x2) for y in range(e.y, e.y2)]


def step(t: Tile, direction: int, n: int = 1) -> Tile:
    dx, dy = VEC[direction]
    return t[0] + dx * n, t[1] + dy * n


@dataclass(frozen=True)
class Port:
    """Where a belt or pipe attaches. `tile` is the piece's own outermost tile, `direction` the way items move on it.

    For a pipe-to-ground `direction` is its open side. `straight` means it can only be joined along `direction`.
    `lane` keeps an entry to one lane of its belt (1: left, 2: right, looking the way it moves; 0: both).
    """

    item: str
    kind: Literal["item", "fluid"]
    tile: Tile
    direction: int
    straight: bool
    lane: int = 0


@dataclass
class Piece:
    entities: list[PlacedEntity]
    width: int
    height: int
    inputs: list[Port]
    outputs: list[Port]
    rows: list[int] = field(default_factory=list)  # bit x of rows[y] = tile in use

    def __post_init__(self) -> None:
        self.rows = [0] * self.height
        for e in self.entities:
            for x, y in tiles_of(e):
                self.rows[y] |= 1 << x


class _Network:
    """Belt and pipe connections inside one cell."""

    def __init__(self, entities: list[PlacedEntity]) -> None:
        self.at: dict[Tile, PlacedEntity] = {}
        self.touched: set[Tile] = set()  # tiles an inserter picks from or drops on
        self.machine_ports: set[Tile] = set()
        for e in entities:
            if is_belt(e) or is_pipe(e):
                self.at.update(dict.fromkeys(tiles_of(e), e))
            elif e.role == "inserter":
                reach = 2 if e.name == "long-handed-inserter" else 1
                self.touched |= {step((e.x, e.y), e.direction.value, reach), step((e.x, e.y), e.direction.value, -reach)}
            elif e.recipe:
                for kind in ("input", "output"):
                    self.machine_ports |= {(x, y) for x, y, _ in get_fluidbox_ports(e.name, e.x, e.y, e.direction.value, kind)}
        self.next: dict[Tile, list[Tile]] = {}
        self.feeders: dict[Tile, list[Tile]] = defaultdict(list)
        for t, e in self.at.items():
            if is_belt(e):
                self.next[t] = self._outlets(t, e)
                for n in self.next[t]:
                    self.feeders[n].append(t)

    def _outlets(self, t: Tile, e: PlacedEntity) -> list[Tile]:
        d = e.direction.value
        if e.name in UNDERGROUND_SPAN and e.io_type == "input":
            for k in range(1, UNDERGROUND_SPAN[e.name] + 1):
                o = self.at.get(step(t, d, k))
                if o is not None and o.name == e.name and o.direction == e.direction and o.io_type == "output":
                    return [step(t, d, k)]
            return []
        out = []
        for s in tiles_of(e):  # both halves of a splitter
            o = self.at.get(step(s, d))
            if o is not None and is_belt(o) and o.direction.value != (d + 8) % 16:
                out.append(step(s, d))
        return out

    def pipe_links(self, t: Tile) -> list[Tile]:
        e = self.at[t]
        if e.name == "pipe":
            out = []
            for d in VEC:
                o = self.at.get(step(t, d))
                if o is not None and (o.name == "pipe" or (o.name == "pipe-to-ground" and o.direction.value == (d + 8) % 16)):
                    out.append(step(t, d))
            return out
        d = e.direction.value
        links = []
        o = self.at.get(step(t, d))
        if o is not None and (o.name == "pipe" or (o.name == "pipe-to-ground" and o.direction.value == (d + 8) % 16)):
            links.append(step(t, d))
        for k in range(1, PIPE_TUNNEL_REACH + 1):
            o = self.at.get(step(t, d, -k))
            if o is not None and o.name == "pipe-to-ground" and o.direction.value == (d + 8) % 16:
                links.append(step(t, d, -k))
                break
        return links

    def _is_tunnel(self, t: Tile, io: str) -> bool:
        e = self.at[t]
        return e.name in UNDERGROUND_SPAN and e.io_type == io

    def _removable_belt(self, t: Tile) -> bool:
        return t not in self.touched and self.at[t].name not in SPLITTER_NAMES

    def peel_input(self, entry: Tile) -> tuple[Tile, set[Tile]]:
        """Follow a feed belt inwards; return the new first tile and the tiles that are not needed any more."""
        port, gone, walked = entry, set(), set()
        cur = entry
        while self._removable_belt(cur) and len(self.next[cur]) == 1:
            nxt = self.next[cur][0]
            straight = self.at[nxt].direction == self.at[cur].direction
            if len(self.feeders[nxt]) != 1 or (self._is_tunnel(nxt, "input") and not straight) or nxt in walked:
                break
            walked.add(cur)
            cur = nxt
            if not self._is_tunnel(cur, "output") and self.at[cur].name not in SPLITTER_NAMES:
                port, gone = cur, set(walked)
        return port, gone

    def peel_output(self, exit_tile: Tile) -> tuple[Tile, set[Tile]]:
        port, gone, walked = exit_tile, set(), set()
        cur = exit_tile
        while self._removable_belt(cur) and len(self.feeders[cur]) == 1:
            prev = self.feeders[cur][0]
            if len(self.next[prev]) != 1 or prev in walked:
                break
            walked.add(cur)
            cur = prev
            if not self._is_tunnel(cur, "input") and self.at[cur].name not in SPLITTER_NAMES:
                port, gone = cur, set(walked)
        return port, gone

    def peel_pipe(self, end: Tile) -> tuple[Tile, set[Tile]]:
        port, gone, walked = end, set(), set()
        cur = end
        while cur not in self.machine_ports:
            links = [t for t in self.pipe_links(cur) if t not in walked]
            if len(links) != 1:
                break
            walked.add(cur)
            came, cur = cur, links[0]
            e = self.at[cur]
            # A pipe-to-ground is a usable end only when its open side is the one we came from
            if e.name == "pipe" or step(cur, e.direction.value) == came:
                port, gone = cur, set(walked)
        return port, gone


def make_piece(v: BlueprintVariant, cfg: StudioConfig) -> Piece:
    """Peel the feed and exit lines of a cell and crop it."""
    raw, outs = _detect_io_ports(v, cfg)
    body = [e for e in v.entities if e.role != "signpost"]
    net = _Network(body)
    gone: set[Tile] = set()
    found: list[tuple[str, str, str, Tile]] = []
    for way, ports in (("in", raw), ("out", outs)):
        for p in ports:
            t = (p["x"], p["y"])
            if p["kind"] == "fluid":
                tile, rest = net.peel_pipe(t)
            else:
                tile, rest = net.peel_input(t) if way == "in" else net.peel_output(t)
            gone |= rest
            found.append((way, p["name"], p["kind"], tile))
    left = [e for e in body if not ((is_belt(e) or is_pipe(e)) and (e.x, e.y) in gone)]
    x0, y0 = min(e.x for e in left), min(e.y for e in left)

    def port(name: str, kind: str, tile: Tile) -> Port:
        e = net.at[tile]
        straight = e.name == "pipe-to-ground" or (e.name in UNDERGROUND_SPAN and e.io_type == "input")
        return Port(name, kind, (tile[0] - x0, tile[1] - y0), e.direction.value, straight)  # type: ignore[arg-type]

    return Piece(
        entities=[e.model_copy(update={"x": e.x - x0, "y": e.y - y0}) for e in left],
        width=max(e.x2 for e in left) - x0,
        height=max(e.y2 for e in left) - y0,
        inputs=[port(n, k, t) for way, n, k, t in found if way == "in"],
        outputs=[port(n, k, t) for way, n, k, t in found if way == "out"],
    )


def _turned_wire(e: PlacedEntity) -> dict[str, Any] | None:
    """Where the other end of a circuit wire is after the turn; it is told from the first tile of this entity."""
    c = e.condition
    if c and "wire" in c:
        return {**c, "wire": [[-dy, dx] for dx, dy in c["wire"]]}  # both ends are one tile big
    if c and "tank" in c:
        dx, dy = c["tank"]
        return {**c, "tank": [e.height - 3 - dy, dx]}
    return c


def rotate(p: Piece) -> Piece:
    """Quarter turn clockwise: tile (x, y) moves to (height - 1 - y, x)."""

    def turn(q: Port) -> Port:
        # Left and right lanes turn with the belt, so the lane stays the same
        return Port(q.item, q.kind, (p.height - 1 - q.tile[1], q.tile[0]), (q.direction + 4) % 16, q.straight, q.lane)

    return Piece(
        entities=[
            e.model_copy(
                update={
                    "x": p.height - e.y2,
                    "y": e.x,
                    "width": e.height,
                    "height": e.width,
                    "direction": Direction21((e.direction.value + 4) % 16),
                    "condition": _turned_wire(e),
                }
            )
            for e in p.entities
        ],
        width=p.height,
        height=p.width,
        inputs=[turn(q) for q in p.inputs],
        outputs=[turn(q) for q in p.outputs],
    )
