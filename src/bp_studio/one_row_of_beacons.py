"""Two rows of beacons side by side made into one that serves the machines on both sides.

Cells bring their own beacons, so where two cells meet there are often two rows with nothing between them. A beacon
reaches three tiles both ways: one row is enough when the machines of the other one stand that close. One of the rows is
taken out, its machines are pulled up to the row that stays (`compact._Axis` with a few more constraints), and the
layout counts only when no recipe can make less than it needs. Beacons that speed up nothing that is short go too.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
import time

from bp_studio.beacons import SPARE, machine_config, reaches, stage_output
from bp_studio.compact import BEACON_REACH, _Axis, _entities, _nodes, _sound, _turned, belt_lines
from bp_studio.models import PlacedEntity, StudioConfig
from bp_studio.planner import StagePlan

BETWEEN = 8  # tiles between two rows that may still become one


def _rows(beacons: list[PlacedEntity], across: bool) -> list[list[PlacedEntity]]:
    """Beacons that stand in one line, without a gap wider than a beacon. `across`: lines that run down."""
    lines: dict[int, list[PlacedEntity]] = defaultdict(list)
    for b in beacons:
        lines[b.x if across else b.y].append(b)
    along = (lambda b: b.y) if across else (lambda b: b.x)
    rows = []
    for line in lines.values():
        line.sort(key=along)
        row = [line[0]]
        for b in line[1:]:
            if along(b) - along(row[-1]) > 6:
                rows.append(row)
                row = []
            row.append(b)
        rows.append(row)
    return rows


def _pairs(entities: list[PlacedEntity], across: bool) -> list[tuple[list[PlacedEntity], list[PlacedEntity]]]:
    """(row to take out, row that stays), the longest first."""
    rows = _rows([e for e in entities if e.role == "beacon"], across)
    at, along = ((lambda b: b.x), (lambda b: b.y)) if across else ((lambda b: b.y), (lambda b: b.x))
    found = []
    for a in rows:
        for b in rows:
            gap = abs(at(a[0]) - at(b[0])) - a[0].width
            if a is b or not 0 <= gap <= BETWEEN:
                continue
            facing = sum(any(abs(along(p) - along(q)) < 3 for q in b) for p in a)
            if 2 * facing >= len(a):
                found.append((len(a), -gap, a, b))
    return [(a, b) for *_, a, b in sorted(found, key=lambda f: f[:2], reverse=True)]


def _without(entities: list[PlacedEntity], gone: list[PlacedEntity], stays: list[PlacedEntity], across: bool) -> list[PlacedEntity] | None:
    """The layout without one row, its machines within reach of the other row. None when that cannot be."""
    out = {id(e) for e in gone}
    left = [e for e in entities if id(e) not in out]
    nodes = _nodes(left) if across else _turned(_nodes(left))
    axis = _Axis(nodes, across)
    keep = {id(e) for e in stays}
    beacons = [k for k, n in enumerate(nodes) if id(n.e) in keep]
    for i, n in enumerate(nodes):
        if not n.e.recipe or not any(reaches(b, n.e) for b in gone):
            continue
        for k in beacons:
            q = nodes[k]
            if n.y < q.y + q.h + BEACON_REACH and n.y + n.h > q.y - BEACON_REACH:
                axis.least(i, k, -(q.w + BEACON_REACH - 1))
                axis.least(k, i, -(BEACON_REACH + n.w - 1))
    got = axis.solve(1.0, 1, 1)
    return _entities(got if across else _turned(got)) if got else None


class _Made:
    """What every recipe makes with the beacons that are left, and how much of it is not needed."""

    def __init__(self, entities: list[PlacedEntity], stages: list[StagePlan], cfg: StudioConfig) -> None:
        self.config, self.of = machine_config(cfg), {s.recipe.name: s for s in stages}
        self.made = self._count(entities)
        self.least = {r: min(m, self.of[r].required_per_sec * SPARE) for r, m in self.made.items()}

    def _count(self, entities: list[PlacedEntity]) -> dict[str, float]:
        beacons = [e for e in entities if e.role == "beacon"]
        made: dict[str, float] = defaultdict(float)
        for m in entities:
            if m.role == "primary" and m.recipe in self.of:
                made[m.recipe] += stage_output(self.of[m.recipe], self.config, sum(reaches(b, m) for b in beacons))
        return made

    def enough(self, entities: list[PlacedEntity]) -> bool:
        now = self._count(entities)
        return all(now[r] >= least - 1e-6 for r, least in self.least.items())

    def thinned(self, entities: list[PlacedEntity]) -> list[PlacedEntity]:
        """Without the beacons that only speed up recipes that make more than enough. Those that reach the fewest go first."""
        machines = [m for m in entities if m.recipe]
        beacons = [e for e in entities if e.role == "beacon"]
        near = {id(b): [m for m in machines if reaches(b, m)] for b in beacons}
        count = {id(m): sum(reaches(b, m) for b in beacons) for m in machines}
        made, gone = self._count(entities), set()
        for b in sorted(beacons, key=lambda b: len(near[id(b)])):
            if any(m.recipe not in self.of for m in near[id(b)]):
                continue  # nothing is known about such a machine
            less: dict[str, float] = defaultdict(float)
            for m in near[id(b)]:
                s, n = self.of[m.recipe], count[id(m)]
                less[m.recipe] += stage_output(s, self.config, n) - stage_output(s, self.config, n - 1)
            if all(made[r] - d >= self.least[r] - 1e-6 for r, d in less.items()):
                gone.add(id(b))
                for r, d in less.items():
                    made[r] -= d
                for m in near[id(b)]:
                    count[id(m)] -= 1
        return [e for e in entities if id(e) not in gone]


def merged_rows(
    entities: list[PlacedEntity], stages: list[StagePlan], cfg: StudioConfig, ok: Callable[[list[PlacedEntity]], bool] = lambda _: True,
    seconds: float = 4.0, stop: Callable[[], bool] = lambda: False,
) -> list[PlacedEntity]:
    """The same factory with as few double rows of beacons as can be; `entities` itself when there is nothing to gain."""
    if not any(e.role == "beacon" for e in entities):
        return entities
    end = time.perf_counter() + seconds
    lines, made = belt_lines(entities), _Made(entities, stages, cfg)
    failed: set[tuple[int, ...]] = set()  # pairs that cannot be: other rows going does not change that often
    best, again = entities, True
    while again:
        again = False
        for across in (True, False):
            for gone, stays in _pairs(best, across):
                key = (across, len(gone), len(stays), gone[0].x - stays[0].x, gone[0].y - stays[0].y, gone[0].x, gone[0].y)
                if key in failed:
                    continue
                if stop() or time.perf_counter() > end:
                    break
                new = _without(best, gone, stays, across)
                if new and made.enough(new) and _sound(new) and belt_lines(new) == lines and ok(new):
                    best, again = new, True
                    break
                failed.add(key)
            if again:
                break
    less = made.thinned(best)
    return less if len(less) < len(best) and ok(less) else best
