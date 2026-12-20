"""Take out rows and columns that are not needed: the rest moves together by one tile.

Pulling together (compact.py) never changes what is connected to what. Here a belt that runs back beside itself can go:
the inserters that used it reach the same belt one row further. It works for pipes, too. Everything else only comes closer,
so power, beacons and tunnels keep working; that the same things still use the same belts is checked every time.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable

from bp_studio.catalog import MACHINES, get_fluidbox_ports, get_recipe
from bp_studio.compact import BELT_OF, STEP, belt_lines
from bp_studio.flow import BELT_NAMES, UNDERGROUND_SPAN, check_fluids
from bp_studio.models import Direction21, PlacedEntity
from bp_studio.pieces import _Network, is_pipe, tiles_of

_TURNED = {0: 12, 12: 0, 4: 8, 8: 4}  # directions after x and y change places


def _turn(entities: list[PlacedEntity]) -> list[PlacedEntity]:
    """x and y change places. Machines keep their direction: they are turned back before anybody looks at it."""
    return [
        e.model_copy(update={"x": e.y, "y": e.x, "width": e.height, "height": e.width, **({} if e.recipe else {"direction": Direction21(_TURNED[e.direction.value])})})
        for e in entities
    ]


def _without_row(entities: list[PlacedEntity], y: int) -> list[PlacedEntity] | None:
    at = {t: e for e in entities for t in tiles_of(e)}
    gone = [e for e in entities if e.y <= y < e.y2]
    if not any(e.name in BELT_OF or e.name == "pipe" for e in gone):
        return None
    for e in gone:
        flat = e.direction.value in (4, 12)
        if not (e.name in BELT_NAMES or e.name == "pipe" or (e.name in UNDERGROUND_SPAN and flat)):
            return None
    left = {id(e) for e in gone}
    out = []
    for e in entities:
        if id(e) in left:
            continue
        new: dict[str, object] = {"y": e.y - 1} if e.y > y else {}
        if e.name in BELT_NAMES:
            dx, dy = STEP[e.direction.value // 4]
            into = at.get((e.x, e.y + dy)) if dy else None
            if into is not None and id(into) in left and into.direction.value in (4, 12):
                # It turned into the row that is gone: now it ends here, in the direction its own things come from
                behind = [d for d in (1, 3) if (b := at.get((e.x - STEP[d][0], e.y))) is not None and b.name in BELT_OF and b.direction.value == d * 4]
                if len(behind) != 1:
                    return None
                new["direction"] = Direction21(behind[0] * 4)
        out.append(e.model_copy(update=new) if new else e)
    return out


Ports = Callable[[list[PlacedEntity]], list[tuple[tuple[int, int], str]]]  # tile and item of every entry and exit


def _users(entities: list[PlacedEntity], ports: Ports) -> list[tuple]:  # type: ignore[type-arg]
    """Who uses which belt, for all belts that anybody uses."""
    return sorted(line[1:] for line in belt_lines(entities, ports(entities)) if len(line) > 1)


def _pipe_users(entities: list[PlacedEntity]) -> list[list[str]]:
    """What hangs on every connected line of pipes: openings of machines, entries and exits."""
    net = _Network(entities)
    group: dict[tuple[int, int], int] = {}
    for t, e in net.at.items():
        if not is_pipe(e) or t in group:
            continue
        number, todo = len(group), [t]
        while todo:
            q = todo.pop()
            if q not in group:
                group[q] = number
                todo += net.pipe_links(q)
    found: dict[int, list[str]] = defaultdict(list)
    wall = max(e.x2 for e in entities) - 1
    for t, g in group.items():
        if t[0] in (0, wall):
            found[g].append("left" if t[0] == 0 else "right")
    for e in entities:
        if e.recipe and e.name in MACHINES and any(x[2] == "fluid" for x in (*get_recipe(e.recipe).ingredients, *get_recipe(e.recipe).results)):
            for side in ("input", "output"):
                for x, y, _ in get_fluidbox_ports(e.name, e.x, e.y, e.direction.value, side):
                    found[group.get((x, y), -1)].append(f"{e.recipe} {side}")
    return sorted([str(g == -1), *sorted(set(users) - {"left", "right"}), *sorted(users)] for g, users in found.items())


def unfolded(entities: list[PlacedEntity], ok: Callable[[list[PlacedEntity]], bool], ports: Ports) -> list[PlacedEntity]:
    """The same factory without the rows and columns it can do without. `ok`: a last check before one goes."""
    users = _users(entities, ports)
    pipes = _pipe_users(entities)
    again = True
    while again:
        again = False
        for across in (False, True):
            now = _turn(entities) if across else entities
            y = max(e.y2 for e in now) - 1
            while y >= 0:
                new = _without_row(now, y)
                y -= 1
                if new is None:
                    continue
                tiles = [t for e in new for t in tiles_of(e)]
                if len(tiles) != len(set(tiles)):
                    continue
                plain = _turn(new) if across else new
                if _users(plain, ports) == users and _pipe_users(plain) == pipes and len(check_fluids(plain)) <= len(check_fluids(entities)) and ok(plain):
                    now, entities, again = new, plain, True
    return entities
