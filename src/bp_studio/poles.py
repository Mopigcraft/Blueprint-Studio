"""Poles in free tiles: the shortest way from one group to another, and a whole layout fed from nothing."""

from __future__ import annotations

from collections.abc import Callable, Iterable
import math
from typing import Any

from bp_studio.models import PlacedEntity

POLE = "medium-electric-pole"
WIRE = 9.0  # its longest wire


def pole_way(free: Iterable[tuple[int, int]], poles: list[tuple[int, int]], good: Callable[[tuple[int, int]], bool], wire: float = WIRE) -> list[tuple[int, int]]:
    """The fewest poles, each in reach of the one before, from those that stand to a tile that is `good`; none if there is no such way."""
    came: dict[tuple[int, int], tuple[int, int] | None] = dict.fromkeys(poles)
    left, row = set(free), list(poles)
    while row:
        following = []
        for t in row:
            for n in sorted(n for n in left if math.dist(t, n) <= wire):
                came[n] = t
                left.discard(n)
                following.append(n)
        for n in following:
            if good(n):
                way, at = [], n
                while at is not None and at not in poles:
                    way.append(at)
                    at = came[at]
                return way[::-1]
        row = following
    return []


def feed_with_poles(s: Any, users: list[PlacedEntity]) -> None:
    """Poles in the free tiles: the fewest greedy ones that feed all `users`, each in reach of another."""
    x0, x1 = min(e.x for e in s.things), max(e.x2 for e in s.things)
    y0, y1 = min(e.y for e in s.things), max(e.y2 for e in s.things)
    free = [(x, y) for x in range(x0, x1) for y in range(y0, y1) if (x, y) not in s.at]
    feeds: dict[tuple[int, int], set[int]] = {t: set() for t in free}
    for i, e in enumerate(users):
        for x in range(e.x - 3, e.x2 + 3):
            for y in range(e.y - 3, e.y2 + 3):
                if (x, y) in feeds:
                    feeds[x, y].add(i)
    left, poles = set(range(len(users))), []
    reach = int(WIRE)
    steps = [(dx, dy) for dx in range(-reach, reach + 1) for dy in range(-reach, reach + 1) if math.hypot(dx, dy) <= WIRE]
    wired: set[tuple[int, int]] = set()  # tiles in reach of a pole
    while left:
        near = [t for t in free if t in wired] if poles else free
        best = max(near, key=lambda t: len(feeds[t] & left), default=None)
        way = [best] if best and feeds[best] & left else pole_way(free, poles, lambda t: bool(feeds[t] & left))
        if not way:
            raise AssertionError("no place for poles")
        for t in way:
            poles.append(t)
            wired.update((t[0] + dx, t[1] + dy) for dx, dy in steps)
            left -= feeds[t]
            free.remove(t)
    for x, y in poles:
        s.put(POLE, x, y, role="pole")
