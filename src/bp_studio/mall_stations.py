"""Things the blocks of the mall cannot make, each as a small station of its own (docs/mall-zalozenia.md, 3d).

One station: the right machine, requester chests with an inserter each on its west side (robots bring the ingredients), a
product chest limited by slots on its east side and, for a fluid, a pipe down to the bottom of the station with a display
panel beside it: that tile is where the player's pipe joins. The stations stand in a row east of the last block and are
added to the finished layout of the blocks, which stays as it was. Where several stations of one planet take the same
fluid, pipes under the row join them: one pipe from the south feeds them all (the page of one station stays as it is).

West to east, a machine W tiles wide:  requester chest | inserter | machine | inserter | product chest
"""

from __future__ import annotations

from collections import Counter
import math
from typing import Any

from bp_studio.catalog import INSERTERS, MACHINES, RECIPES, get_fluidbox_ports
from bp_studio.mall import (
    EAST,
    INSERTER_PER_SEC,
    NORTH,
    SOUTH,
    TEXT,
    WEST,
    MallProduct,
    MallRequest,
    Placed,
    _nice,
    _poles,
    _stack,
    fluid_of,
)
from bp_studio import storms, words
from bp_studio.models import PlacedEntity

ASSEMBLER = ""  # the player's assembler (it must take fluids: 2 or 3)
# recipe -> the machine of its station
STATIONS: dict[str, str] = {
    "turbo-transport-belt": "foundry", "turbo-underground-belt": "foundry", "turbo-splitter": "foundry",
    "concrete": ASSEMBLER, "refined-concrete": ASSEMBLER,
    "lightning-collector": "electromagnetic-plant", "teslagun": "electromagnetic-plant",
    "tesla-ammo": "electromagnetic-plant", "tesla-turret": "electromagnetic-plant",
    "railgun": "cryogenic-plant", "railgun-turret": "cryogenic-plant", "foundation": ASSEMBLER, "ice-platform": ASSEMBLER,
    "big-mining-drill": "foundry", "flamethrower-ammo": "chemical-plant",
    "fusion-reactor": "cryogenic-plant", "fusion-generator": "cryogenic-plant",
}
GAP = 2  # free columns between the last block and the first station
PLANET_GAP = 6  # free columns before the things of another planet: they are built there, not here
BETWEEN = 1  # free columns between two stations


def machine_of(recipe: str, req: MallRequest) -> str:
    return STATIONS[recipe] or req.machine


def planet_of(recipe: str) -> str | None:
    """The one planet where the game lets this station work, None when it may stand on more of them (Nauvis among them)."""
    from draftsman.data import entities, recipes

    from bp_studio.planner import PLANETS

    asks = [c for p in (recipes.raw.get(recipe, {}), entities.raw.get(STATIONS[recipe], {})) for c in p.get("surface_conditions") or []]
    fits = [p for p, has in PLANETS.items() if all(c.get("min", -math.inf) <= has[c["property"]] <= c.get("max", math.inf) for c in asks)]
    return fits[0] if len(fits) == 1 and fits[0] != "nauvis" else None


def possible(recipe: str, req: MallRequest) -> bool:
    """The machine of the station can make it: with assembler 1 there is no station for what takes a fluid."""
    return bool(set(RECIPES[recipe].categories) & set(MACHINES[machine_of(recipe, req)].categories))


def stations(req: MallRequest) -> list[MallProduct]:
    """Products of the list that stand as stations (the blocks only: the long strip has none)."""
    if req.layout != "blocks":
        return []
    mine = [p for p in req.products if p.recipe in STATIONS and possible(p.recipe, req)]
    away = list(dict.fromkeys(w for p in mine if (w := planet_of(p.recipe))))
    return sorted(mine, key=lambda p: away.index(w) + 1 if (w := planet_of(p.recipe)) else 0)  # one planet after another


# ---------------------------------------------------------------- what one station does


def solids(recipe: str) -> list[tuple[str, float]]:
    return [(n, a) for n, a, kind in RECIPES[recipe].ingredients if kind == "item"]


def pieces_per_craft(recipe: str, machine: str) -> float:
    return RECIPES[recipe].results[0][1] * (1.0 + MACHINES[machine].base_productivity)


def crafts_to_fill(p: MallProduct, machine: str) -> int:
    item = RECIPES[p.recipe].results[0][0]
    return math.ceil(p.slots * _stack(item) / pieces_per_craft(p.recipe, machine) - 1e-9)


def chest_shares(recipe: str, rows: int) -> list[dict[str, float]]:
    """The requester chests of a station, at most `rows`: each a dict of ingredient -> the share of it that chest carries.

    More ingredients than rows: the two that need the fewest items share a chest. Free rows: another chest for the
    ingredient that has the most items per inserter (40 tungsten plates a craft against one belt)."""
    groups = [{n: a} for n, a in solids(recipe)]
    while len(groups) > rows:
        groups.sort(key=lambda g: sum(g.values()))
        groups[:2] = [{**groups[0], **groups[1]}]
    count = [1] * len(groups)
    while sum(count) < rows and groups:
        k = max(range(len(groups)), key=lambda i: sum(groups[i].values()) / count[i])
        count[k] += 1
    total = dict(solids(recipe))
    return [{n: a / total[n] / count[k] for n, a in g.items()} for k, g in enumerate(groups) for _ in range(count[k])]


def _takes(req: MallRequest) -> float:
    """Items per second through one inserter, as `run_minutes` takes it."""
    return INSERTER_PER_SEC * INSERTERS[req.inserter].items_per_sec_belt / INSERTERS["inserter"].items_per_sec_belt


def _rows(width: int) -> list[int]:
    """Rows of the west side that get an inserter: the middle one stays free for a pole."""
    return [r for r in range(width) if r != width // 2]


def crafts_per_sec(p: MallProduct, req: MallRequest) -> float:
    """What the station really does: the machine, or the inserter that is the slowest."""
    machine = machine_of(p.recipe, req)
    r = RECIPES[p.recipe]
    speed = MACHINES[machine].crafting_speed / r.energy_required
    takes = _takes(req)
    amounts = dict(solids(p.recipe))
    for share in chest_shares(p.recipe, len(_rows(MACHINES[machine].width))):
        speed = min(speed, takes / sum(amounts[n] * s for n, s in share.items()))
    return min(speed, takes / pieces_per_craft(p.recipe, machine))


def minutes(p: MallProduct, req: MallRequest) -> float:
    """Minutes until the chest of the station is full."""
    return crafts_to_fill(p, machine_of(p.recipe, req)) / crafts_per_sec(p, req) / 60.0


def bring(req: MallRequest) -> Counter[tuple[str, str]]:
    """(item or fluid, "chest" or "pipe") -> per second while every station works."""
    out: Counter[tuple[str, str]] = Counter()
    for p in stations(req):
        rate = crafts_per_sec(p, req)
        for n, a, kind in RECIPES[p.recipe].ingredients:
            out[(n, "pipe" if kind != "item" else "chest")] += a * rate
    return out


def by_robots(req: MallRequest) -> list[dict[str, Any]]:
    used: dict[str, list[str]] = {}
    for p in stations(req):
        for n, _a in solids(p.recipe):
            used.setdefault(n, []).append(p.recipe)
    return [{"item": n, "why": "station", "used": len(v), "for": sorted(v)} for n, v in sorted(used.items())]


# ---------------------------------------------------------------- one station


def _south_port(machine: str) -> tuple[int, int]:
    """(direction of the machine, x inside it) with a fluid inlet on its south side."""
    size = MACHINES[machine].width
    for direction in (0, 8, 4, 12):
        for x, y, way in sorted(get_fluidbox_ports(machine, 0, 0, direction, "input"), key=lambda t: abs(t[0] - size // 2)):
            if y == size and way == 8:
                return direction, x
    raise ValueError(f"{machine} has no fluid inlet that looks south")


def _requests(recipe: str, share: dict[str, float], crafts: int) -> list[dict[str, Any]]:
    """Ingredients for `crafts` crafts, never more than the chest of the station still needs: a fusion reactor must not
    ask the robots for ten reactors' worth of quantum processors."""
    amounts = dict(solids(recipe))
    return [{"index": k + 1, "name": n, "quality": "normal", "comparator": "=", "count": max(1, math.ceil(amounts[n] * s * crafts))}
            for k, (n, s) in enumerate(share.items())]


def build_station(p: MallProduct, req: MallRequest) -> dict[str, Any]:
    """Entities of one station with its top left corner at 0,0, its machine record, fluid port and free tiles."""
    machine = machine_of(p.recipe, req)
    size = MACHINES[machine].width
    fluid = fluid_of(p.recipe)
    direction, port = _south_port(machine) if fluid else (0, 0)
    ents: list[Placed] = []
    taken: set[tuple[int, int]] = set()

    def put(name: str, x: int, y: int, d: int | None = None, extra: dict[str, Any] | None = None) -> None:
        taken.add((x, y))
        ents.append(Placed(name, x + 0.5, y + 0.5, d, extra or {}))

    ents.append(Placed(machine, 2 + size / 2, size / 2, direction, {"recipe": p.recipe}))
    taken |= {(2 + dx, dy) for dx in range(size) for dy in range(size)}
    total = crafts_to_fill(p, machine)
    buffer = min(total, max(2, math.ceil(crafts_per_sec(p, req) * 30.0)))  # half a minute of work in the chests
    for row, share in zip(_rows(size), chest_shares(p.recipe, len(_rows(size)))):
        put("requester-chest", 0, row, None,
            {"request_filters": {"sections": [{"index": 1, "filters": _requests(p.recipe, share, buffer)}]}})
        put(req.inserter, 1, row, WEST)
    put(req.inserter, size + 2, 0, WEST)
    put(req.chest, size + 3, 0, None, {"bar": p.slots})
    height = size
    where = None
    if fluid:
        x = 2 + port
        height = size + 1
        put("pipe", x, size)
        put("display-panel", x - 1, size, None, {
            "icon": {"type": "fluid", "name": fluid},
            "text": TEXT[words.norm(req.lang)]["panel"].format(f=_nice(fluid, req.lang).capitalize()),
            "always_show": True,
        })
        where = [x, size]
    free = [(x, y) for y in range(height) for x in (1, size + 2) if (x, y) not in taken]
    free += [(x, size) for x in range(size + 4) if fluid and (x, size) not in taken]
    _poles(ents, req.pole, free)
    taken |= {(int(e.x), int(e.y)) for e in ents if e.name == req.pole}
    item = RECIPES[p.recipe].results[0][0]
    record = {"recipe": p.recipe, "x": 2, "y": 0, "row": 0, "head": False, "helper": False, "item": "", "capacity": total,
              "chest": [size + 3, 0], "holds": p.slots * _stack(item), "machine": machine, "size": size,
              "per_craft": pieces_per_craft(p.recipe, machine)}
    return {"entities": ents, "machine": record, "width": size + 4, "height": height, "port": where, "fluid": fluid,
            "free": [t for t in free if t not in taken]}


# ---------------------------------------------------------------- one inlet for each fluid


def _one_inlet(wet: list[dict[str, Any]], top: int, mark: int) -> tuple[list[Placed], list[dict[str, Any]], int] | None:
    """Pipes under the stations of one planet, so that each fluid comes in at one place: one row for each fluid that more
    than one station takes, and a pipe down to the south edge under the rows of the other fluids. `wet`: the ports, west
    to east; `top`: rows the stations fill; `mark`: the page number of these pipes. None when no fluid is taken twice."""
    users: dict[str, list[dict[str, Any]]] = {}
    for s in wet:
        users.setdefault(s["name"], []).append(s)
    shared = [n for n, v in users.items() if len(v) > 1]
    if not shared:
        return None
    # a free row under the lowest station, then every other row: pipes side by side would join
    rows = {n: top + 1 + 2 * k for k, n in enumerate(shared)}
    span = {n: (users[n][0]["x"], users[n][-1]["x"]) for n in shared}
    bottom = max(rows.values()) + (len(users) > 1)
    parts: dict[tuple[int, int], tuple[str, int | None]] = {}
    inlets = []
    for name, group in users.items():
        for s in group:
            x, end = s["x"], rows[name] if name in rows and s is not group[0] else bottom
            crossed = {h for n, h in rows.items() if n != name and h <= end and span[n][0] - 1 <= x <= span[n][1] + 1}
            y = s["y"] + 1
            while y <= end:
                if y + 1 in crossed:  # under the rows of other fluids
                    last = y + 1
                    while last + 2 in crossed:
                        last += 2
                    parts[x, y], parts[x, last + 1] = ("pipe-to-ground", NORTH), ("pipe-to-ground", SOUTH)
                    y = last + 2
                    continue
                parts[x, y] = ("pipe", None)
                y += 1
        first = group[0]
        inlets.append({"x": first["x"], "y": bottom, "name": name, "edge": "joined" if len(group) > 1 else "station",
                       "for": first["recipe"], **({"stations": [s["recipe"] for s in group]} if len(group) > 1 else {})})
    for name, y in rows.items():
        for x in range(span[name][0], span[name][1] + 1):
            parts.setdefault((x, y), ("pipe", None))
    ents = [Placed(n, x + 0.5, y + 0.5, d, {}, mark) for (x, y), (n, d) in parts.items()]
    ents += [Placed("display-panel", u["x"] - 0.5, bottom + 0.5, None, users[u["name"]][0]["sign"].extra, mark) for u in inlets]
    return ents, inlets, bottom + 1


# ---------------------------------------------------------------- the row


def empty_layout() -> dict[str, Any]:
    """The layout of a mall with no blocks: a list of station things only."""
    return {"entities": [], "machines": [], "entries": {}, "quiet": {}, "width": 0, "height": 0, "bus": [], "pieces": [],
            "notes": [], "units": [], "src": {}, "slower": 1.0, "fluids": [], "fill_first_min": 0.0}


def _guard(ents: list[Placed], fluids: list[dict[str, Any]]) -> None:
    """Lightning rods for what stands on Fulgora (`storms.py`), in free tiles of that page: below it if need be, never
    beside it, where the other pages are."""
    from bp_studio.mall_blocks import MACHINES

    things, column = [], {}
    for e in ents:
        side = MACHINES[e.name].width if e.name in MACHINES else 2 if e.name == "substation" else 1
        x, y = int(math.floor(e.x - side / 2 + 1e-6)), int(math.floor(e.y - side / 2 + 1e-6))
        things.append(PlacedEntity(name=e.name, x=x, y=y, width=side, height=side))
    for e, t in zip(ents, things):
        column.update({x: e.col for x in range(t.x, t.x2)})
    taken = {(x, y) for t in things for x in range(t.x, t.x2) for y in range(t.y, t.y2)}
    taken |= {(t.x + dx, t.y + dy) for t in things if t.name == "display-panel" for dx in (-1, 0, 1) for dy in (-1, 0, 1)}
    taken |= {(f["x"], f["y"] + k) for f in fluids for k in range(1, 9)}  # the way of the player's pipe to an inlet
    x0, x1 = min(t.x for t in things), max(t.x2 for t in things)
    y0, y1 = min(t.y for t in things), max(t.y2 for t in things)
    spots = storms.rod_places(things, taken, [(x0, y0, x1, y1 + more) for more in (0, 2, 4, 8)])
    for x, y in spots or []:
        ents.append(Placed(storms.ROD, x + 0.5, y + 0.5, 0, {}, column.get(x, ents[0].col)))


def append(req: MallRequest, lay: dict[str, Any]) -> dict[str, Any]:
    """The layout of the blocks with the stations east of it, each one more piece of the book. The blocks are not
    touched: every new entity stands east of them, and a pole that joins the two power networks stands there too. What
    only another planet allows comes last, planet by planet, each with a power network of its own."""
    from bp_studio.mall_blocks import _join_power

    wanted = stations(req)
    if not wanted:
        return lay
    ents = list(lay["entities"])
    machines, pieces, fluids = list(lay["machines"]), list(lay["pieces"]), list(lay["fluids"])
    free: list[tuple[int, int, int]] = []
    x = lay["width"] + GAP if lay["width"] else 0
    if lay["width"]:  # a pole in the gap belongs to no page of the book: each page has its own power
        free += [(lay["width"] + dx, y, -1) for dx in range(GAP) for y in range(5)]
    height, planet = lay["height"], None
    done: list[Placed] = []  # the groups before this one, each joined into one power network
    wet: list[dict[str, Any]] = []  # the ports of the group being laid out
    signs: dict[int, Placed] = {}  # panels of stations whose port is fed by a joined pipe: on their own page only
    top, group = 0, 0

    def close() -> None:
        """Join the pipes of the group that ends here; it gets one inlet for each fluid."""
        nonlocal height, group, top
        mark = -2 - group  # not -1: the poles of the gap have it, and the test in the game takes these pipes with their stations only
        if joined := _one_inlet(wet, top, mark):
            gone = {(s["x"] - 1, s["y"]) for s in wet}
            for e in [e for e in ents if e.name == "display-panel" and (int(e.x), int(e.y)) in gone]:
                signs[e.col] = e
                ents.remove(e)
            ents.extend(joined[0])
            fluids.extend(joined[1])
            height = max(height, joined[2])
            for s in wet:
                pieces[s["k"]]["joined"] = mark
        else:
            fluids.extend({"x": s["x"], "y": s["y"], "name": s["name"], "edge": "station", "for": s["recipe"]} for s in wet)
        wet.clear()
        top, group = 0, group + 1

    for p in wanted:
        s = build_station(p, req)
        k = len(pieces)
        if planet_of(p.recipe) != planet:
            if wet:
                close()
            top = 0
            _join_power(ents, free, req.pole)
            if planet == "fulgora":
                _guard(ents, fluids)
            planet = planet_of(p.recipe)
            done, ents, free = done + ents, [], []
            x += PLANET_GAP - BETWEEN if pieces else 0
        ents += [Placed(e.name, e.x + x, e.y, e.direction, e.extra, k) for e in s["entities"]]
        m = s["machine"]
        machines.append({**m, "x": m["x"] + x, "col": k, "chest": [m["chest"][0] + x, m["chest"][1]]})
        port = None
        if s["port"]:
            port = {"x": s["port"][0] + x, "y": s["port"][1], "name": s["fluid"]}
            sign = next(e for e in ents[-len(s["entities"]):] if e.name == "display-panel")
            wet.append({**port, "recipe": p.recipe, "k": k, "sign": sign})
        top = max(top, s["height"])
        free += [(fx + x, fy, k) for fx, fy in s["free"]]
        pieces.append({"from": x, "width": s["width"], "heads": False, "station": p.recipe, **({"planet": planet} if planet else {}),
                       **({"port": port} if port else {})})
        height = max(height, s["height"])
        x += s["width"] + BETWEEN
    close()
    _join_power(ents, free, req.pole)
    if planet == "fulgora":
        _guard(ents, fluids)
    return {**lay, "entities": done + ents, "machines": machines, "pieces": pieces, "fluids": fluids, "signs": signs, "width": x - BETWEEN, "height": height}
