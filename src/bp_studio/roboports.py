"""The last step of a layout: roboports, so that robots can build it, repair it and bring things to it.

A roboport takes 4x4 tiles. Two of them join when their logistic areas (50x50) touch, which is closer than their
construction areas (110x110) reach. So the goal is: one network, all of the factory inside the construction area, and as
much of it as possible inside the logistic area.

Free places inside the factory are used first. Only when they are not enough does the factory grow by a strip of 4 tiles,
at the bottom or on the right, where nothing stands in the way of belts and pipes that leave there.
"""

from __future__ import annotations

from collections.abc import Iterator
import math

import numpy as np

from bp_studio.catalog import ALL_POLES, POLES, pole_reach
from bp_studio import storms
from bp_studio.lamps import LAMP_NAME, LAMP_POWER_KW, _protected_io_tiles, add_lamps
from bp_studio.layout import poles_for
from bp_studio.models import BlueprintVariant, PlacedEntity, StudioConfig
from bp_studio.oracle import _detect_io_ports, _way

ROBOPORT = "roboport"
SIDE = 4
LOGISTIC = 25  # half the side of the square served by logistic robots
BUILDS = 55  # and by construction robots
POWER_KW = 50.0  # standing by; charging robots takes up to 5 MW for a moment
ENOUGH = 0.75  # of the factory inside the logistic area: for less than that the factory grows by a strip
WORTH_FROM = 40  # tiles: a factory with no side this long (80% of the logistic area) fits next to a roboport that is there already
WORTH = 0.08  # one more roboport has to serve at least this part of its area anew,
EXTRA = 0.25  # and more than that once most of the factory is served

Tile = tuple[int, int]


def has_roboports(v: BlueprintVariant) -> bool:
    return any(e.name == ROBOPORT for e in v.entities)


def big_enough(v: BlueprintVariant) -> bool:
    return max(v.tile_width, v.tile_height) >= WORTH_FROM


def joined(a: PlacedEntity | Tile, b: PlacedEntity | Tile) -> bool:
    """Do the logistic areas of two roboports touch?"""
    ax, ay = a if isinstance(a, tuple) else (a.x, a.y)
    bx, by = b if isinstance(b, tuple) else (b.x, b.y)
    return abs(ax - bx) <= 2 * LOGISTIC and abs(ay - by) <= 2 * LOGISTIC


def one_network(ports: list[Tile]) -> bool:
    if not ports:
        return False
    seen, todo = {0}, [0]
    while todo:
        here = ports[todo.pop()]
        for i, other in enumerate(ports):
            if i not in seen and joined(here, other):
                seen.add(i)
                todo.append(i)
    return len(seen) == len(ports)


def share_served(ports: list[Tile], width: int, height: int, radius: int) -> float:
    """The part of the factory inside the areas of these roboports."""
    served = np.zeros((height, width), dtype=bool)
    for x, y in ports:
        served[max(0, y + 2 - radius) : max(0, y + 2 + radius), max(0, x + 2 - radius) : max(0, x + 2 + radius)] = True
    return float(served.mean()) if served.size else 0.0


class _Ground:
    """The factory with a strip of free tiles at some of its sides, and the roboports chosen so far."""

    def __init__(self, v: BlueprintVariant, right: int, below: int, pole: str, exits: list[Tile]) -> None:
        self.v, self.pole = v, POLES[pole]
        self.width, self.height = v.tile_width + right, v.tile_height + below
        self.free = np.ones((self.height, self.width), dtype=bool)
        for e in v.entities:
            self.free[max(0, e.y) : e.y2, max(0, e.x) : e.x2] = False
        for x, y in _protected_io_tiles(v):
            self.free[y, x] = False
        for _, y in exits:  # they go on to the right through the strip: their row stays open, with one tile on both sides
            self.free[max(0, y - 1) : y + 2, v.tile_width :] = False
        self.poles = [e for e in v.entities if e.name in ALL_POLES]
        self.ports: list[Tile] = []
        self.left = np.ones((v.tile_height, v.tile_width), dtype=bool)  # tiles of the factory no robot brings things to yet

    @property
    def area(self) -> int:
        return self.width * self.height

    def spots(self) -> Iterator[tuple[int, int, int]]:
        """(tiles served anew, x, y) of every free place that joins the network, the best first."""
        h, w = self.free.shape
        if h < SIDE or w < SIDE:
            return
        taken = np.pad(np.cumsum(np.cumsum(~self.free, axis=0), axis=1), ((1, 0), (1, 0)))
        clear = taken[SIDE:, SIDE:] - taken[:-SIDE, SIDE:] - taken[SIDE:, :-SIDE] + taken[:-SIDE, :-SIDE] == 0
        ys, xs = np.nonzero(clear)
        if self.ports:
            near = np.zeros(len(xs), dtype=bool)
            for px, py in self.ports:
                near |= (abs(xs - px) <= 2 * LOGISTIC) & (abs(ys - py) <= 2 * LOGISTIC)
            ys, xs = ys[near], xs[near]
        lh, lw = self.left.shape
        total = np.pad(np.cumsum(np.cumsum(self.left, axis=0), axis=1), ((1, 0), (1, 0)))
        x0, x1 = np.clip(xs + 2 - LOGISTIC, 0, lw), np.clip(xs + 2 + LOGISTIC, 0, lw)
        y0, y1 = np.clip(ys + 2 - LOGISTIC, 0, lh), np.clip(ys + 2 + LOGISTIC, 0, lh)
        gain = total[y1, x1] - total[y0, x1] - total[y1, x0] + total[y0, x0]
        # Among equal ones the place nearest the middle: a small factory is then served evenly on all sides
        off = abs(xs + 2 - lw / 2) + abs(ys + 2 - lh / 2)
        for k in np.lexsort((off, -gain)):
            yield int(gain[k]), int(xs[k]), int(ys[k])

    def _powered(self, x: int, y: int) -> bool:
        for p in self.poles:
            m = (pole_reach(p)[0] - p.width) // 2
            if p.x - m < x + SIDE and x < p.x2 + m and p.y - m < y + SIDE and y < p.y2 + m:
                return True
        return False

    def _pole_for(self, x: int, y: int) -> PlacedEntity | None:
        """A new pole that reaches this place and is reached by a wire from the poles there are."""
        size, m = self.pole.width, (self.pole.supply_area_size - self.pole.width) // 2
        best: tuple[float, int, int] | None = None
        for py in range(max(0, y - m - size + 1), min(self.height - size, y + SIDE + m - 1) + 1):
            for px in range(max(0, x - m - size + 1), min(self.width - size, x + SIDE + m - 1) + 1):
                if px < x + SIDE and x < px + size and py < y + SIDE and y < py + size:
                    continue
                if not self.free[py : py + size, px : px + size].all():
                    continue
                d = min(
                    (math.hypot(px + size / 2 - p.x - p.width / 2, py + size / 2 - p.y - p.height / 2) for p in self.poles
                     if math.hypot(px + size / 2 - p.x - p.width / 2, py + size / 2 - p.y - p.height / 2) <= min(self.pole.wire_reach, pole_reach(p)[1])),
                    default=None,
                )
                if d is not None and (best is None or (d, py, px) < best):
                    best = d, py, px
        if best is None:
            return None
        return PlacedEntity(name=self.pole.name, x=best[2], y=best[1], width=size, height=size, role="pole")

    def place(self) -> bool:
        """One more roboport where it serves most; False when none is worth it."""
        least = (WORTH if self.served < ENOUGH or self.built < 1.0 else EXTRA) * min(self.left.size, (2 * LOGISTIC) ** 2)
        for gain, x, y in self.spots():
            if gain < least:
                return False
            pole = None if self._powered(x, y) else self._pole_for(x, y)
            if pole is None and not self._powered(x, y):
                continue
            if pole is not None:
                self.poles.append(pole)
                self.free[pole.y : pole.y2, pole.x : pole.x2] = False
            self.ports.append((x, y))
            self.free[y : y + SIDE, x : x + SIDE] = False
            self.left[max(0, y + 2 - LOGISTIC) : max(0, y + 2 + LOGISTIC), max(0, x + 2 - LOGISTIC) : max(0, x + 2 + LOGISTIC)] = False
            return True
        return False

    def fill(self) -> _Ground:
        while self.left.any() and self.place():
            pass
        return self

    @property
    def served(self) -> float:
        return 1.0 - float(self.left.mean())

    @property
    def built(self) -> float:
        """The part of the factory where construction robots work. All roboports are in one network: every new one joins it."""
        return share_served(self.ports, self.v.tile_width, self.v.tile_height, BUILDS)

    @property
    def rank(self) -> tuple[float, float, int, float]:
        """Lower is better: robots build everywhere, bring things to most of it, and the factory grows little."""
        return 1.0 - self.built, max(0.0, ENOUGH - self.served), self.area, -self.served


def _open_sides(v: BlueprintVariant, cfg: StudioConfig) -> tuple[bool, bool, list[Tile]]:
    """May the factory grow to the right and downwards, and which exits lead through a strip on the right?

    A factory with its ends on its own edge grows only where none of them is, or where a belt shows the way out by itself:
    of a plain pipe in the middle of the ground nobody (nor the test in the game) could say which side is its end."""
    into, out = _detect_io_ports(v, cfg)
    if "bare" not in v.strategy_tag.split("|"):
        return True, True, [(p["x"], p["y"]) for p in out]
    plain = {(e.x, e.y) for e in v.entities if e.name == "pipe"}
    ends = []
    for p, leaves in [*((p, False) for p in into), *((p, True) for p in out)]:
        dx, dy = _way(v, p, leaves)
        ends.append(((dx, dy) if leaves else (-dx, -dy), (p["x"], p["y"])))
    on_right = [t for side, t in ends if side == (1, 0)]
    right = all(t not in plain and 0 < t[1] < v.tile_height - 1 for t in on_right)
    return right, (0, 1) not in {side for side, _ in ends}, on_right


def add_roboports(v: BlueprintVariant, cfg: StudioConfig) -> BlueprintVariant:
    """A copy of `v` with roboports in one powered network; `v` itself when it has some, no poles, or no place fits.

    What was measured is taken off: a factory that changed has to be measured again."""
    if v.tile_width <= 0 or v.tile_height <= 0 or has_roboports(v) or not any(e.name in ALL_POLES for e in v.entities):
        return v
    plain = v
    # Lamps can stand anywhere: they come after the roboports (`with_extras`)
    lamps = sum(e.name == LAMP_NAME for e in v.entities)
    v = v.model_copy(update={
        "entities": [e for e in v.entities if e.name != LAMP_NAME],
        "occupied_tiles": v.occupied_tiles - lamps, "power_mw": round(v.power_mw - lamps * LAMP_POWER_KW / 1000.0, 3),
    })
    allowed = poles_for(cfg.pole_type)
    pole = next(p for p in ("medium-electric-pole", "small-electric-pole", "substation") if p in allowed)
    best = _Ground(v, 0, 0, pole, []).fill()
    if best.built < 1.0 or best.served < ENOUGH:
        right, below, exits = _open_sides(v, cfg)
        best = min([best] + [
            _Ground(v, SIDE * r, SIDE * b, pole, exits).fill()
            for r, b in ((0, 1), (1, 0), (1, 1)) if (not r or right) and (not b or below)
        ], key=lambda g: g.rank)
        if not best.ports:
            return plain
    ports = [PlacedEntity(name=ROBOPORT, x=x, y=y, width=SIDE, height=SIDE, role="roboport") for x, y in best.ports]
    poles = best.poles[sum(e.name in ALL_POLES for e in v.entities) :]
    return v.model_copy(update={
        "entities": [*v.entities, *ports, *poles],
        "tile_width": best.width, "tile_height": best.height, "roboport_strip": best.width * best.height - v.tile_width * v.tile_height,
        "occupied_tiles": v.occupied_tiles + sum(e.width * e.height for e in (*ports, *poles)),
        "power_mw": round(v.power_mw + len(ports) * POWER_KW / 1000.0, 3),
        "real_items_per_sec": None, "simulated_items_per_sec": None,
    })


def with_extras(v: BlueprintVariant, cfg: StudioConfig) -> BlueprintVariant:
    """What the player asked to be added to a finished layout: roboports first, because they need the most room, then lamps."""
    if cfg.add_roboports and big_enough(v):
        v = add_roboports(v, cfg)
    if cfg.add_lamps and not any(e.name == LAMP_NAME for e in v.entities):
        v = add_lamps(v)
    if storms.on_fulgora(cfg):  # last: the rods guard what was just added too
        v = storms.with_rods(v)
    return v
