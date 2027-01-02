"""Balancers as players build them: any blueprint with belts taken apart into single balancers, each turned the same way.

Wider than `tiles.Layout`: splitters may face any way and have priorities, belts may run into the side of others (so lanes
are balanced too), exits may leave round a corner, and belts of two colours may share one line. Ways are as in `tiles`:
0 east, 1 south, 2 west, 3 north. Every layout is turned so that its first belts come in going east.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, replace
from typing import Any

from bp_studio.balancers.net import Net
from bp_studio.balancers.tiles import STEP
from bp_studio.catalog import BELTS

PARTS = {name: (kind, tier) for tier, b in BELTS.items() for name, kind in ((b.belt_name, "belt"), (b.underground_name, "under"), (b.splitter_name, "splitter"))}
REACH = {tier: b.max_underground_gap for tier, b in BELTS.items()}
Tile = tuple[int, int]


@dataclass(frozen=True, order=True)
class Part:
    x: int
    y: int
    kind: str  # belt, in, out (the two ends of an underground belt), splitter
    way: int
    tier: str
    first_in: str = ""  # priority of a splitter: "left" or "right" as one looks along it
    first_out: str = ""
    shut: bool = False  # nothing leaves on the side `first_out`: its filter is for a thing that is never on a belt

    def shut_tile(self) -> Tile | None:
        """The half that gives nothing. Left of a splitter that goes east or north is its first tile."""
        if not self.shut:
            return None
        return self.tiles()[(self.first_out == "left") != (self.way in (0, 3))]

    def tiles(self) -> list[Tile]:
        """A splitter covers two: first the one further north or west."""
        if self.kind != "splitter":
            return [(self.x, self.y)]
        return [(self.x, self.y), (self.x, self.y + 1) if self.way % 2 == 0 else (self.x + 1, self.y)]


class NotABalancer(ValueError):
    pass


def parts_of(bp: dict[str, Any]) -> list[Part]:
    """The belts of a decoded blueprint ({"entities": ...}); everything else in it is left out."""
    old = (int(bp.get("version") or 0) >> 48) < 2  # eight directions before 2.0, sixteen since
    found = [e for e in bp.get("entities") or [] if e.get("name") in PARTS]
    if not found:
        return []
    some = min(found, key=lambda e: PARTS[e["name"]][0] == "splitter")
    fx, fy = some["position"]["x"] % 1, some["position"]["y"] % 1  # where the middle of a tile lies in this blueprint
    if PARTS[some["name"]][0] == "splitter":  # nothing but splitters: along its long side the middle is on a line between two
        if (int(some.get("direction") or 0) // (2 if old else 4)) % 2:
            fy = (fy + 0.5) % 1
        else:
            fx = (fx + 0.5) % 1
    out = []
    for e in found:
        kind, tier = PARTS[e["name"]]
        way = (int(e.get("direction") or 0) // (2 if old else 4) - 1) % 4
        x, y = e["position"]["x"] - fx, e["position"]["y"] - fy
        if kind == "splitter":
            x, y = (x, y - 0.5) if way % 2 == 0 else (x - 0.5, y)
        elif kind == "under":
            kind = "out" if e.get("type") == "output" else "in"
        if (e.get("control_behavior") or {}).get("circuit_enabled") or (e.get("control_behavior") or {}).get("circuit_enable_disable"):
            raise NotABalancer("switched by a circuit")
        sieve = e.get("filter")
        sieve = sieve.get("name", "") if isinstance(sieve, dict) else sieve or ""
        side = e.get("output_priority") or ""
        # A filter for a planner or a blueprint is the usual way to shut one side; any other one sorts real things
        shut = bool(sieve) and side in ("left", "right") and ("planner" in sieve or "blueprint" in sieve)
        out.append(Part(round(x), round(y), kind, way, tier, e.get("input_priority") or "", "filter" if sieve and not shut else side, shut))
    return out


@dataclass(frozen=True, order=True)
class Port:
    """Where things come in or go out: the tile, and the way they move there."""

    x: int
    y: int
    way: int


class Board:
    """What gives to what. A node is one tile of a part; for a splitter its two halves are two nodes."""

    def __init__(self, parts: list[Part]) -> None:
        self.parts = parts
        self.at: dict[Tile, Part] = {}
        for p in parts:
            for t in p.tiles():
                if t in self.at:
                    raise NotABalancer("two things on one tile")
                self.at[t] = p
        self.pair: dict[Tile, Tile] = {}
        for p in parts:
            if p.kind == "in":
                self._tunnel(p)
        self.next: dict[Tile, Tile] = {}
        self.fed: dict[Tile, list[Tile]] = defaultdict(list)
        for p in parts:
            for t in p.tiles():
                to = self._leads_to(p, t)
                if to is not None:
                    self.next[t] = to
                    self.fed[to].append(t)

    def _tunnel(self, p: Part) -> None:
        dx, dy = STEP[p.way]
        for k in range(1, REACH[p.tier] + 2):
            q = self.at.get((p.x + dx * k, p.y + dy * k))
            if q is None or q.kind not in ("in", "out") or q.tier != p.tier or q.way % 2 != p.way % 2:
                continue
            if q.kind == "out" and q.way == p.way:
                self.pair[p.x, p.y] = (q.x, q.y)
                self.pair[q.x, q.y] = (p.x, p.y)
            return

    def turned(self) -> bool:
        """Would the game join ends that were not meant for one another? Any two whose open sides look at each other within
        reach are joined, and when both are ways up, one of them is turned round (measured)."""
        for p in self.parts:
            if p.kind not in ("in", "out"):
                continue
            look = p.way if p.kind == "in" else (p.way + 2) % 4
            for k in range(1, REACH[p.tier] + 2):
                q = self.at.get((p.x + STEP[look][0] * k, p.y + STEP[look][1] * k))
                if q is None or q.kind not in ("in", "out") or q.tier != p.tier or q.way % 2 != p.way % 2:
                    continue
                if (q.way if q.kind == "in" else (q.way + 2) % 4) == (look + 2) % 4 and self.pair.get((p.x, p.y)) != (q.x, q.y):
                    return True
                break
        return False

    def _leads_to(self, p: Part, t: Tile) -> Tile | None:
        if p.kind == "in":
            return self.pair.get(t)
        to = (t[0] + STEP[p.way][0], t[1] + STEP[p.way][1])
        q = self.at.get(to)
        if q is None or q.way == (p.way + 2) % 4:
            return None
        if q.way == p.way:
            return None if q.kind == "out" else to
        return None if q.kind == "splitter" else to

    def side(self, t: Tile) -> bool:
        """Does anything run into this tile from the side and share it, rather than just go round a bend?"""
        q = self.at[t]
        live = [f for f in self.fed[t] if self.at[f].shut_tile() != f]  # a shut half still shapes a belt, but gives nothing
        across = [f for f in live if self.at[f].way != q.way and not (q.kind == "out" and self.pair.get(t) == f)]
        return bool(across) and (q.kind != "belt" or len(live) > 1 or any(self.at[f].way == q.way for f in self.fed[t]))

    def pieces(self) -> Iterator[list[Part]]:
        """Parts joined by what moves over them. A balancer is always one piece: every entry reaches every exit."""
        group = {p: p for p in self.parts}

        def root(p: Part) -> Part:
            while group[p] is not p:
                group[p] = group[group[p]]
                p = group[p]
            return p

        for a, b in self.next.items():
            group[root(self.at[a])] = root(self.at[b])
        whole: dict[Part, list[Part]] = defaultdict(list)
        for p in self.parts:
            whole[root(p)].append(p)
        yield from whole.values()


@dataclass(frozen=True)
class Known:
    parts: tuple[Part, ...]
    ins: tuple[Port, ...]
    outs: tuple[Port, ...]

    @property
    def along(self) -> int:
        return 1 + max(t[0] for p in self.parts for t in p.tiles())

    @property
    def across(self) -> int:
        return 1 + max(t[1] for p in self.parts for t in p.tiles())

    @property
    def splitters(self) -> int:
        return sum(p.kind == "splitter" for p in self.parts)

    @property
    def bends(self) -> int:
        b = Board(list(self.parts))
        return sum(b.at[t].way != b.at[to].way for t, to in b.next.items())

    @property
    def symmetry(self) -> float:
        """How much of it is the same seen in a mirror laid along the way it runs: 1 is all."""
        top = self.across - 1
        cells = {(x, y, p.kind, p.way) for p in self.parts for x, y in p.tiles()}
        return sum((x, top - y, kind, -way % 4) in cells for x, y, kind, way in cells) / len(cells)

    @property
    def plain(self) -> bool:
        """Only splitters, bends and tunnels: lanes never mix, and the arithmetic of `net` is exact."""
        b = Board(list(self.parts))
        return not any(p.first_in or p.first_out and not p.shut for p in self.parts) and not any(b.side(t) for t in b.at)

    def gap(self) -> int:
        b = Board(list(self.parts))
        return max((abs(x - u) + abs(y - v) - 1 for (x, y), (u, v) in b.pair.items()), default=0)

    def in_tier(self, tier: str) -> Known:
        return replace(self, parts=tuple(sorted(replace(p, tier=tier) for p in self.parts)))

    def one_colour(self) -> bool:
        """Can it be built with belts of any one colour that reaches? Not when tunnels of two colours pass through one
        another, nor when a way up that stands alone would join another tunnel once its belts reach further."""
        long = "turbo-transport-belt"
        here, there = Board(list(self.parts)), Board(list(self.in_tier(long).parts))
        return here.pair == there.pair and not there.turned()

    def net(self) -> Net:
        """The splitters and which gives to which; only for a `plain` one."""
        b = Board(list(self.parts))
        number = {p: k for k, p in enumerate(p for p in self.parts if p.kind == "splitter")}
        ports = [[-1, -1, -1, -1] for _ in number]
        exits = {(p.x, p.y): k for k, p in enumerate(self.outs)}
        out_links = [-1] * len(self.outs)
        links = 0

        def follow(t: Tile | None, link: int) -> None:
            seen = set()
            while t is not None:
                p = b.at[t]
                if p.kind == "splitter":
                    ports[number[p]][p.tiles().index(t)] = link
                    return
                if t in seen:
                    return
                seen.add(t)
                if t in exits and t not in b.next:
                    out_links[exits[t]] = link
                    return
                t = b.next.get(t)

        ins = []
        for port in self.ins:
            ins.append(links)
            follow((port.x, port.y), links)
            links += 1
        for p, k in number.items():
            for side, t in enumerate(p.tiles()):
                if t != p.shut_tile() and (t in b.next or t in exits):
                    ports[k][2 + side] = links
                    if t in exits:
                        out_links[exits[t]] = links
                    else:
                        follow(b.next[t], links)
                    links += 1
        if min(out_links) < 0:
            raise NotABalancer("an exit gets nothing")
        return Net(len(self.ins), len(self.outs), tuple(tuple(p) for p in ports), tuple(ins), tuple(out_links), links)  # type: ignore[arg-type]


def backwards(known: Known) -> Known:
    """Everything running the other way: an n-m balancer as an m-n one. Only for a `plain` one, and to be worked out anew."""
    b = Board(list(known.parts))
    parts = []
    for p in known.parts:
        t = (p.x, p.y)
        came = p.way if p.kind != "belt" or not b.fed[t] else b.at[b.fed[t][0]].way  # a bend now points back where it came from
        parts.append(Part(p.x, p.y, {"in": "out", "out": "in"}.get(p.kind, p.kind), (came + 2) % 4, p.tier))
    way = {t: p.way for p in parts for t in p.tiles()}
    return Known(tuple(sorted(parts)), *(tuple(Port(p.x, p.y, way[p.x, p.y]) for p in side) for side in (known.outs, known.ins)))


def _turned(known: Known, quarters: int, flip: bool) -> Known:
    """Turned by quarters clockwise, then mirrored across the way it runs, and moved to the corner."""
    other = {"left": "right", "right": "left", "": ""}

    def tile(x: int, y: int) -> Tile:
        for _ in range(quarters):
            x, y = -y, x
        return (x, -y) if flip else (x, y)

    def way(w: int) -> int:
        w = (w + quarters) % 4
        return -w % 4 if flip else w

    parts = []
    for p in known.parts:
        x, y = min(tile(*t) for t in p.tiles())
        parts.append(Part(x, y, p.kind, way(p.way), p.tier, *((other[p.first_in], other[p.first_out]) if flip else (p.first_in, p.first_out)), p.shut))
    x0, y0 = min(p.x for p in parts), min(p.y for p in parts)

    def ports(old: tuple[Port, ...]) -> tuple[Port, ...]:
        new = [(tile(p.x, p.y), way(p.way)) for p in old]
        return tuple(Port(x - x0, y - y0, w) for (x, y), w in sorted(new, key=lambda q: (q[0][1], q[0][0])))

    return Known(tuple(sorted(replace(p, x=p.x - x0, y=p.y - y0) for p in parts)), ports(known.ins), ports(known.outs))


def upright(known: Known) -> Known:
    """One of the eight ways to lay it down, always the same one whoever drew it."""
    ways = [p.way for p in known.ins]
    most = max(ways.count(w) for w in range(4))
    turns = [-w % 4 for w in range(4) if ways.count(w) == most]
    return min((_turned(known, turn, flip) for turn in turns for flip in (False, True)), key=lambda k: (k.parts, k.ins, k.outs))


def sided(known: Known) -> Known | None:
    """The same balancer with all its entries side by side on the left edge and all its exits side by side on the right
    one, or None when it has no such form: turned as it needs, and with straight belts out to the edge where the way is free."""
    for quarters in range(4):
        k = _turned(known, quarters, False)
        at = {t: p for p in k.parts for t in p.tiles()}
        # A belt that bends at once is an entry from the left as well, given one belt to come from
        bent = {(p.x, p.y) for p in k.ins if p.way % 2 and at[p.x, p.y].kind == "belt"}
        rows = [sorted(p.y for p in side) for side in (k.ins, k.outs)]
        if any(p.way and (p.x, p.y) not in bent for p in k.ins) or any(p.way for p in k.outs) or any(ys != list(range(ys[0], ys[0] + len(ys))) for ys in rows):
            continue
        first, last = min([0, *(x - 1 for x, _ in bent)]), k.along - 1
        more = [Part(x, p.y, "belt", 0, at[p.x, p.y].tier) for p in k.ins for x in range(first, p.x)]
        more += [Part(x, p.y, "belt", 0, at[p.x, p.y].tier) for p in k.outs for x in range(p.x + 1, last + 1)]
        if any((p.x, p.y) in at for p in more):
            continue
        return Known(tuple(sorted(replace(p, x=p.x - first) for p in (*k.parts, *more))), tuple(Port(0, p.y, 0) for p in k.ins), tuple(Port(last - first, p.y, 0) for p in k.outs))
    return None


def readings(parts: list[Part]) -> Iterator[Known]:
    """What its entries and exits may be. Belts that nothing feeds are entries, belts that lead nowhere exits. The free
    half of a splitter is usually just not used, but some blueprints begin or end with splitters: then those at the rim count."""
    if any(p.first_out == "filter" for p in parts):
        raise NotABalancer("sorts things with a filter")
    b = Board(parts)
    # A way up with nothing below it is a trick of lane balancers: what runs into its side keeps only one lane
    if any(t not in b.pair and not (p.kind == "out" and b.fed[t]) for t, p in b.at.items() if p.kind in ("in", "out")):
        raise NotABalancer("half a tunnel")
    if b.turned():
        raise NotABalancer("tunnels the game would join another way")
    ends_in = [t for t, p in b.at.items() if p.kind != "splitter" and not b.fed[t]]
    ends_out = [t for t, p in b.at.items() if p.kind != "splitter" and t not in b.next]

    def rim(free: list[Tile], after: bool) -> list[Tile]:
        """Of the free halves those with nothing of the balancer further out."""
        out = []
        for x, y in free:
            dx, dy = STEP[b.at[x, y].way]
            s = 1 if after else -1
            if not any((u - x) * dx * s + (v - y) * dy * s > 0 for u, v in b.at):
                out.append((x, y))
        return out

    half_in = rim([t for t, p in b.at.items() if p.kind == "splitter" and not b.fed[t]], False)
    half_out = rim([t for t, p in b.at.items() if p.kind == "splitter" and t not in b.next and t != p.shut_tile()], True)
    # A belt laid only so that its neighbour stays straight has nothing running onto it and no room for that either
    room = [t for t in ends_in if (t[0] - STEP[b.at[t].way][0], t[1] - STEP[b.at[t].way][1]) not in b.at]
    seen = set()
    for ends_in, more_in in ((ends_in, []), (ends_in, half_in), (room, []), (room, half_in)):
        for more_out in ([], half_out):
            i, o = tuple(sorted(ends_in + more_in)), tuple(sorted(ends_out + more_out))
            if i and o and (i, o) not in seen:
                seen.add((i, o))
                yield Known(tuple(parts), tuple(Port(*t, b.at[t].way) for t in i), tuple(Port(*t, b.at[t].way) for t in o))


def trimmed(known: Known) -> Known:
    """Without the straight belts before its first and behind its last part, which say nothing about the balancer."""
    parts = set(known.parts)
    b = Board(list(known.parts))

    def cut(ports: tuple[Port, ...], onward: bool) -> tuple[Port, ...]:
        out = []
        for port in ports:
            t = (port.x, port.y)
            while True:
                p = b.at[t]
                to = b.next.get(t) if onward else (b.fed[t][0] if len(b.fed[t]) == 1 else None)
                if p.kind != "belt" or to is None or b.at[to].way != p.way:
                    break
                if onward and len(b.fed[to]) > 1:  # something runs into the next one from the side
                    break
                parts.discard(p)
                t = to
            out.append(Port(*t, b.at[t].way))
        return tuple(out)

    ins, outs = cut(known.ins, True), cut(known.outs, False)
    return Known(tuple(sorted(parts)), ins, outs) if parts else known


def key(known: Known) -> tuple:
    """The same for the same balancer, whatever colour it has and however long the belts in front of it are."""
    short = upright(trimmed(known))
    if known.one_colour():
        short = short.in_tier("transport-belt")
    return short.parts, short.ins, short.outs


def lowest_tier(gap: int) -> str:
    """The slowest belts whose tunnels reach over that many tiles."""
    return next(tier for tier, reach in REACH.items() if reach >= gap)


def write(known: Known) -> dict[str, Any]:
    """For the file: one short word per part, "x,y" + what it is + the way it goes, then priorities and colour where they matter."""
    one = known.one_colour()
    marks = {"belt": "", "in": "i", "out": "o", "splitter": "s"}
    colours = {tier: k for k, tier in enumerate(BELTS)}
    words = []
    for p in known.parts:
        more = (f"<{p.first_in[0]}" if p.first_in else "") + (f"{'!' if p.shut else '>'}{p.first_out[0]}" if p.first_out else "") + ("" if one else f"#{colours[p.tier]}")
        words.append(f"{p.x},{p.y}{marks[p.kind]}{'eswn'[p.way]}{more}")
    return {"n": len(known.ins), "m": len(known.outs), "gap": known.gap(), "parts": " ".join(words), "ins": [[p.x, p.y] for p in known.ins], "outs": [[p.x, p.y] for p in known.outs]}


def read(record: dict[str, Any]) -> Known:
    kinds = {"": "belt", "i": "in", "o": "out", "s": "splitter"}
    sides = {"l": "left", "r": "right"}
    tiers = list(BELTS)
    plain = lowest_tier(record["gap"])
    parts = []
    for word in record["parts"].split(" "):
        word, _, colour = word.partition("#")
        shut = "!" in word
        word, _, out = word.partition("!" if shut else ">")
        word, _, into = word.partition("<")
        x, rest = word.split(",")
        y = rest.rstrip("eswnio")
        mark = rest[len(y):]
        parts.append(Part(int(x), int(y), kinds[mark[:-1]], "eswn".index(mark[-1]), tiers[int(colour)] if colour else plain, sides.get(into, ""), sides.get(out, ""), shut))
    way = {t: p.way for p in parts for t in p.tiles()}
    return Known(tuple(parts), tuple(Port(x, y, way[x, y]) for x, y in record["ins"]), tuple(Port(x, y, way[x, y]) for x, y in record["outs"]))
