"""More from the player's own layout: everything stays on its place, but belts, arms, machines, modules and beacons
may get better, each kind only when it is allowed.

The search starts with everything allowed at its best, tries the ways that differ (which modules, with or without
beacons), and then takes back every change that gives nothing. Every step is counted by the simulator.

`allowed`: {"belts": best belt name or "", "arms": best arm name or "", "machines": best machine name or "",
"modules": best module tier 0-3, "beacons": bool, "swap_productivity": bool}.
"""

from __future__ import annotations

import math
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from bp_studio import own as own_
from bp_studio import own_machines, simulator
from bp_studio.beacons import reaches
from bp_studio.catalog import BEACON_POWER_KW, INSERTERS, MACHINES, READ_ONLY, ALL_POLES as POLES, fuel_per_sec, get_fluidbox_ports, get_recipe, pole_reach, BEACON_EFF
from bp_studio.models import QualityTier
from bp_studio.planner import BEACON_POWER_MULT
from bp_studio.procs import Stopped
from bp_studio.rivals import _size

ARMS = ["inserter", "fast-inserter", "bulk-inserter", "stack-inserter"]  # same reach, each better than the one before
ASSEMBLERS = ["assembling-machine-1", "assembling-machine-2", "assembling-machine-3"]  # same size
MODULE_NAMES = {"speed": ["speed-module", "speed-module-2", "speed-module-3"],
                "prod": ["productivity-module", "productivity-module-2", "productivity-module-3"]}
BEACON_SLOTS = 2
BETTER = 1.005  # a change has to give this much more to be taken for that alone
SAME = 0.995  # a change is taken back when the factory keeps this share without it
WORTH = 1.01  # less than this much more is not offered at all
# The simulator is too fast where stack inserters meet belts that arms take from: stacks that are picked up again, or
# two things on the belt a stack inserter takes from (docs/symulator.md: up to 40%). Where the layout we found has
# that, what is promised is counted once more with slower arms.
CAREFUL = 0.8
Key = tuple[str, int]  # (kind, number of the thing or of the belt line or of the new beacon)


def _entity_data(name: str) -> dict[str, Any]:
    from draftsman.data import entities

    return entities.raw[name]


def _takes(machine: str, recipe: str) -> bool:
    """Can this machine make this recipe, asked of the game's data."""
    return bool(set(get_recipe(recipe).categories) & set(_entity_data(machine).get("crafting_categories") or []))


def _same_openings(a: own_.OwnEntity, name: str) -> bool:
    """The pipes of the player have to meet the machine where they met the old one."""
    r = get_recipe(a.recipe or "")
    for side, parts in (("input", r.ingredients), ("output", r.results)):
        if any(k == "fluid" for _, _, k in parts):
            args = (a.x, a.y, a.direction.value, side, a.mirror)
            if get_fluidbox_ports(a.name, *args) != get_fluidbox_ports(name, *args):
                return False
    return True


def _quality_modules_in(o: own_.Own, e: own_.OwnEntity) -> bool:
    """Modules of a quality above normal: left exactly as they are."""
    if e.source < 0:
        return False
    items = o.bp["entities"][e.source].get("items")
    return isinstance(items, list) and any((p.get("id") or {}).get("quality", "normal") != "normal" for p in items)


def _old(o: own_.Own) -> bool:
    return int(o.bp.get("version") or 0) < (2 << 48)


# -- what could change --
def _top(order: list[str], name: str) -> int:
    return order.index(name) if name in order else -1


def _arm_names(o: own_.Own, allowed: dict[str, Any]) -> dict[int, str]:
    top = _top(ARMS, allowed.get("arms") or "")
    if _old(o):
        top = min(top, ARMS.index("bulk-inserter"))  # a 1.1 blueprint has no word for the stack inserter
    return {i: ARMS[top] for i, e in enumerate(o.entities) if e.name in ARMS and ARMS.index(e.name) < top}


def _machine_names(o: own_.Own, allowed: dict[str, Any]) -> dict[int, str]:
    top = _top(ASSEMBLERS, allowed.get("machines") or "")
    out = {}
    for i, e in enumerate(o.entities):
        if e.name not in ASSEMBLERS or not e.recipe:
            continue
        for name in reversed(ASSEMBLERS[ASSEMBLERS.index(e.name) + 1:top + 1]):
            if _takes(name, e.recipe) and _same_openings(e, name):
                out[i] = name
                break
    return out


def _modules_for(old: dict[str, int], slots: int, prod_ok: bool, kind: str, tier: int, swap: bool) -> dict[str, int]:
    """What goes into the slots. `kind`: "speed" or "prod"; a module of the player only gets better, never worse."""
    if not slots or not tier:
        return dict(old)
    if kind == "prod" and not prod_ok:
        kind = "speed"
    new = MODULE_NAMES[kind][tier - 1]
    have: list[str] = [n for n, c in old.items() for _ in range(c)]
    out: list[str] = []
    for n in have:
        family = "speed" if n.startswith("speed") else "prod" if n.startswith("productivity") else ""
        if not family:  # efficiency gives no more of anything; a quality module is what the player wants
            out.append(n if n.startswith("quality") else new)
        elif family == "prod" and kind == "speed" and swap:
            out.append(new)
        elif family == "speed" and kind == "prod":
            out.append(new)
        else:
            better = MODULE_NAMES[family][tier - 1]
            out.append(better if MODULE_NAMES[family].index(n) < tier - 1 else n)
    out += [new] * (slots - len(out))
    return dict(Counter(out))


def _machine_modules(o: own_.Own, names: dict[int, str], kinds: dict[str, str], tier: int, swap: bool) -> dict[int, dict[str, int]]:
    out = {}
    for i, e in enumerate(o.entities):
        if not e.recipe or e.name not in MACHINES or _quality_modules_in(o, e):
            continue
        kind = kinds.get(e.recipe, "")
        if not kind:
            continue
        name = names.get(i, e.name)
        prod_ok = get_recipe(e.recipe).allow_productivity and "productivity" in (_entity_data(name).get("allowed_effects") or [])
        new = _modules_for(e.modules, MACHINES[name].module_slots, prod_ok, kind, tier, swap)
        if new != dict(e.modules):
            out[i] = new
    return out


def _beacon_modules(o: own_.Own, tier: int) -> dict[int, dict[str, int]]:
    out = {}
    for i, e in enumerate(o.entities):
        if e.name != "beacon" or not tier or _quality_modules_in(o, e):
            continue
        new = _modules_for(e.modules, BEACON_SLOTS, False, "speed", tier, True)
        if new != dict(e.modules):
            out[i] = new
    return out


def _way_out(o: own_.Own) -> set[tuple[int, int]]:
    """The free ground between the entries and exits and the edge: it has to stay free."""
    taken = {t for e in o.entities for t in own_.tiles_of(e)}
    keep: set[tuple[int, int]] = set()
    for p, back in [(p, -1) for p in o.entries] + [(p, 1) for p in o.exits]:
        ways = [p.way] if back > 0 else [p.way, (p.way + 1) % 4, (p.way + 3) % 4]
        for w in ways:
            dx, dy = own_.STEP[w][0] * back, own_.STEP[w][1] * back
            x, y, line = p.x, p.y, []
            while True:
                x, y = x + dx, y + dy
                if not (0 <= x < o.width and 0 <= y < o.height):
                    keep.update(line)
                    break
                if (x, y) in taken:
                    break
                line.append((x, y))
    return keep


@dataclass
class _Beacon:
    beacon: own_.OwnEntity
    poles: list[own_.OwnEntity] = field(default_factory=list)  # added so that it has power


def _new(name: str, x: int, y: int, role: str, modules: dict[str, int] | None = None) -> own_.OwnEntity:
    w, h = _size(name, 0)
    return own_.OwnEntity(name=name, x=x, y=y, width=int(w), height=int(h), role=role, modules=modules or {}, source=-1)


def _area(pole: own_.OwnEntity) -> tuple[int, int, int, int]:
    m = (pole_reach(pole)[0] - pole.width) // 2
    return pole.x - m, pole.y - m, pole.x2 + m, pole.y2 + m


def _covers(pole: own_.OwnEntity, e: own_.OwnEntity) -> bool:
    x0, y0, x1, y1 = _area(pole)
    return e.x < x1 and e.x2 > x0 and e.y < y1 and e.y2 > y0


def _wired(a: own_.OwnEntity, b: own_.OwnEntity) -> bool:
    d = math.hypot(a.x + a.width / 2 - b.x - b.width / 2, a.y + a.height / 2 - b.y - b.height / 2)
    return d <= min(pole_reach(a)[1], pole_reach(b)[1])


def _beacon_places(o: own_.Own, tier: int) -> list[_Beacon]:
    """Beacons on free ground inside the outline, one after the other where the machines gain the most."""
    machines = [e for e in o.entities if e.recipe and _entity_data(e.name).get("effect_receiver", {}).get("uses_beacon_effects", True)]
    if not machines:
        return []
    name = "beacon"
    size = int(_size(name, 0)[0])
    taken = {t for e in o.entities for t in own_.tiles_of(e)} | _way_out(o)
    module = MODULE_NAMES["speed"][tier - 1]
    lit = own_.powered(o, list(o.entities))
    poles = [e for e in o.entities if e.name in POLES and id(e) in lit]
    if not poles:
        return []
    kinds = Counter(e.name for e in poles if e.width == 1)
    pole_name = kinds.most_common(1)[0][0] if kinds else ""
    n = Counter()
    for b in (e for e in o.entities if e.name == "beacon"):
        n.update(id(m) for m in machines if reaches(b, m))
    spots = []
    for y in range(o.height - size + 1):
        for x in range(o.width - size + 1):
            if any((x + a, y + b) in taken for a in range(size) for b in range(size)):
                continue
            e = _new(name, x, y, "beacon", {module: BEACON_SLOTS})
            near = [id(m) for m in machines if reaches(e, m)]
            if near:
                spots.append((e, near))
    out: list[_Beacon] = []
    used: set[tuple[int, int]] = set()
    while spots:
        spots = [(e, near) for e, near in spots if not used & set(own_.tiles_of(e))]
        if not spots:
            break
        gain = lambda near: sum(math.sqrt(n[m] + 1) - math.sqrt(n[m]) for m in near)
        e, near = max(spots, key=lambda s: (round(gain(s[1]), 6), any(_covers(p, s[0]) for p in poles), -s[0].y, -s[0].x))
        spots.remove(next(s for s in spots if s[0] is e))
        mine = set(own_.tiles_of(e))
        need: list[own_.OwnEntity] = []
        if not any(_covers(p, e) for p in poles):
            if not pole_name:
                continue
            m = (POLES[pole_name].supply_area_size - 1) // 2
            for y in range(e.y - m, e.y2 + m):
                for x in range(e.x - m, e.x2 + m):
                    if need or not (0 <= x < o.width and 0 <= y < o.height) or (x, y) in taken | used | mine:
                        continue
                    pole = _new(pole_name, x, y, "pole")
                    if _covers(pole, e) and any(_wired(pole, p) for p in poles):
                        need = [pole]
            if not need:
                continue
        out.append(_Beacon(e, need))
        poles += need
        used |= mine | {(p.x, p.y) for p in need}
        n.update(near)
    return out


@dataclass
class _Ground:
    """Everything that could change, by kind."""

    o: own_.Own
    belts: dict[int, dict[int, str]]  # line -> thing -> faster name
    arms: dict[int, str]
    machines: dict[int, str]
    places: list[_Beacon]
    beacon_modules: dict[int, dict[str, int]]
    tier: int
    swap: bool


def _ground(o: own_.Own, allowed: dict[str, Any]) -> _Ground:
    tier = max(0, min(3, int(allowed.get("modules") or 0)))
    belts: dict[int, dict[int, str]] = {}
    tiers = [b.belt_name for b in own_.TIERS]
    if (top := allowed.get("belts") or "") in tiers:
        # line by line: one line whose tunnels would pair anew with a longer reach does not keep the others slow
        lines = own_._lines(o.entities)
        now = list(o.entities)
        for k, line in enumerate(lines):
            for t in range(tiers.index(top), 0, -1):
                raised = own_._raised(now, line, t)
                if change := {i: raised[i].name for i in line if raised[i].name != now[i].name}:
                    if not own_._tunnels_same(o.entities, raised):
                        continue
                    belts[k], now = change, raised
                break
    places = _beacon_places(o, tier) if allowed.get("beacons") and tier else []
    return _Ground(o, belts, _arm_names(o, allowed), _machine_names(o, allowed), places, _beacon_modules(o, tier), tier, bool(allowed.get("swap_productivity")))


def _plan(g: _Ground, way: dict[str, Any]) -> dict[Key, Any]:
    """The changes of one way: {"belts": bool, "arms": best arm or "", "machines": bool, "kinds": recipe -> "speed",
    "prod" or "", "beacons": bool}."""
    plan: dict[Key, Any] = {}
    if way["belts"]:
        plan.update({("belt", k): v for k, v in g.belts.items()})
    top = _top(ARMS, way["arms"])
    for i, name in g.arms.items():
        name = ARMS[min(ARMS.index(name), top)] if top >= 0 else ""
        if name and ARMS.index(name) > ARMS.index(g.o.entities[i].name):
            plan["arm", i] = name
    if way["machines"]:
        plan.update({("machine", i): v for i, v in g.machines.items()})
    names = g.machines if way["machines"] else {}
    plan.update({("modules", i): v for i, v in _machine_modules(g.o, names, way["kinds"], g.tier, g.swap).items()})
    if way["beacons"]:
        plan.update({("modules", i): v for i, v in g.beacon_modules.items()})
        plan.update({("beacon", k): place for k, place in enumerate(g.places)})
    return plan


def _apply(g: _Ground, plan: dict[Key, Any]) -> list[own_.OwnEntity]:
    entities = list(g.o.entities)
    updates: dict[int, dict[str, Any]] = {}
    for (kind, i), v in plan.items():
        if kind == "belt":
            for j, name in v.items():
                updates.setdefault(j, {})["name"] = name
        elif kind in ("arm", "machine"):
            updates.setdefault(i, {})["name"] = v
        elif kind == "modules":
            updates.setdefault(i, {})["modules"] = v
    for i, u in updates.items():
        e = entities[i]
        if "modules" in u:  # no more than the slots of the machine that stands there
            name = u.get("name", e.name)
            slots = BEACON_SLOTS if name == "beacon" else MACHINES[name].module_slots
            u["modules"] = dict(Counter([n for n, c in u["modules"].items() for _ in range(c)][:slots]))
            u["module_list"] = [(n, QualityTier.NORMAL, c) for n, c in u["modules"].items()]  # ours are of normal quality
        entities[i] = e.model_copy(update=u)
    poles: dict[tuple[int, int], own_.OwnEntity] = {}
    beacons = []
    for (kind, _), v in plan.items():
        if kind == "beacon":
            beacons.append(v.beacon)
            poles.update({(p.x, p.y): p for p in v.poles})
    if beacons:
        _chain_poles(g, beacons, poles)
    return entities + beacons + [poles[t] for t in sorted(poles)]


def _chain_poles(g: _Ground, beacons: list[own_.OwnEntity], poles: dict[tuple[int, int], own_.OwnEntity]) -> None:
    """A beacon may get its power from a new pole, and a new pole may hang on another one, both asked for by a beacon
    that is not here: those poles come along."""
    lit = own_.powered(g.o, list(g.o.entities))
    fixed = [e for e in g.o.entities if e.name in POLES and id(e) in lit]
    spare = {(p.x, p.y): p for place in g.places for p in place.poles}
    for b in beacons:
        if not any(_covers(p, b) for p in [*fixed, *poles.values()]):
            poles.update(next(({t: p} for t, p in spare.items() if _covers(p, b)), {}))
    while True:
        joined, rest = list(fixed), list(poles.values())
        while more_ := [p for p in rest if any(_wired(p, q) for q in joined)]:
            joined += more_
            rest = [p for p in rest if p not in more_]
        extra = next((q for t, q in spare.items() if t not in poles and any(_wired(q, p) for p in joined) and any(_wired(q, p) for p in rest)), None)
        if not rest or extra is None:
            return
        poles[extra.x, extra.y] = extra


# -- counting --
class _Counter:
    """Rates of many layouts at once. Ends with `Stopped` when the player stops."""

    def __init__(self, g: _Ground, threads: int, stop: Callable[[], bool] | None) -> None:
        self.g, self.threads, self.stop = g, max(1, threads), stop
        self.seen: dict[tuple, float] = {}

    @staticmethod
    def key(plan: dict[Key, Any]) -> tuple:
        return tuple(sorted((k, str(v) if k[0] != "beacon" else "") for k, v in plan.items()))

    def __call__(self, plans: list[dict[Key, Any]]) -> list[float]:
        keys = [self.key(p) for p in plans]
        todo = {k: p for k, p in zip(keys, plans) if k not in self.seen}
        specs, names, layouts = [], [], []
        for k, p in todo.items():
            es = _apply(self.g, p)
            try:
                spec = own_._spec(self.g.o, es, self.g.o.entries, self.g.o.exits)
                specs.append(spec)
                names.append(k)
                layouts.append(es)
            except simulator.Unsupported:
                self.seen[k] = 0.0
        if specs:
            if self.stop and self.stop():
                raise Stopped("stopped")
            for k, es, r in zip(names, layouts, own_._tries(specs, self.threads, self.stop)):
                self.seen[k] = own_.delivered(self.g.o, r, "", es) if own_.kept(self.g.o, r, es) else 0.0
        return [self.seen[k] for k in keys]


def _stacks_in_doubt(o: own_.Own, entities: list[own_.OwnEntity]) -> bool:
    """Does an arm take stacks from a belt, or a stack inserter from a belt that carries two things?"""
    nxt, at = own_._chain(entities)
    on: dict[int, set[str]] = {}
    stacked: set[int] = set()

    def down(i: int) -> set[int]:
        seen, queue = {i}, [i]
        while queue:
            for j in nxt[queue.pop()]:
                if j not in seen:
                    seen.add(j)
                    queue.append(j)
        return seen

    def carry(i: int, items: set[str]) -> None:
        for k in down(i):
            on.setdefault(k, set()).update(items)

    for p in o.entries:
        if p.kind == "item" and (p.x, p.y) in at:
            carry(at[p.x, p.y], set(p.lanes) - {""})
    ends = []
    for e in entities:
        if e.role == "inserter":
            reach = 2 if e.name == "long-handed-inserter" else 1
            dx, dy = own_.STEP[e.direction.value // 4]
            ends.append((e, at.get((e.x + dx * reach, e.y + dy * reach)), at.get((e.x - dx * reach, e.y - dy * reach))))
    belt = lambda i: i is not None and entities[i].name in own_.SPEED
    for e, a, b in ends:  # what machines put on belts
        if a is not None and entities[a].recipe and belt(b):
            carry(b, {n for n, _, k in get_recipe(entities[a].recipe or "").results if k == "item"})
            if e.name == "stack-inserter":
                stacked |= down(b)
    for e, a, b in ends:  # and arms from one belt to another
        if belt(a) and belt(b):
            carry(b, on.get(a, set()))
            if e.name == "stack-inserter" or a in stacked:
                stacked |= down(b)
    return any(belt(a) and (a in stacked or e.name == "stack-inserter" and len(on.get(a, ())) > 1) for e, a, _ in ends)


def _promise(o: own_.Own, entities: list[own_.OwnEntity], plain: float, rate: float, threads: int,
             stop: Callable[[], bool] | None = None) -> float:
    """What the player is told the new layout makes."""
    if not _stacks_in_doubt(o, entities):
        return plain
    spec = own_._spec(o, entities, o.entries, o.exits)
    for arm in spec["arms"]:
        arm["turn"] *= CAREFUL
        arm["stretch"] *= CAREFUL
    try:
        careful = own_.delivered(o, own_._tries([spec], threads, stop)[0], "", entities)
    except Stopped:
        return plain
    return min(careful, plain) if careful > rate * WORTH else plain  # a small gain is not argued away


def _changes_count(plan: dict[Key, Any]) -> int:
    return sum(len(v) if k[0] == "belt" else 1 for k, v in plan.items())


def _groups(g: _Ground, plan: dict[Key, Any]) -> list[list[Key]]:
    """What is taken back together first: a whole kind, then a kind at one recipe."""
    at = {t: e for e in g.o.entities for t in own_.tiles_of(e)}
    machines = [e for e in g.o.entities if e.recipe]

    def recipe_of(key: Key) -> str:
        kind, i = key
        if kind == "belt":
            return ""
        if kind == "beacon":
            near = [m.recipe for m in machines if reaches(plan[key].beacon, m)]
            return Counter(near).most_common(1)[0][0] or "" if near else ""
        e = g.o.entities[i]
        if kind == "arm":
            reach = 1
            dx, dy = own_.STEP[e.direction.value // 4]
            for t in ((e.x + dx * reach, e.y + dy * reach), (e.x - dx * reach, e.y - dy * reach)):
                if t in at and at[t].recipe:
                    return at[t].recipe or ""
            return ""
        return e.recipe or ""

    kinds = ["beacon", "modules", "machine", "arm", "belt"]  # the dearest first
    out = []
    for kind in kinds:
        if keys := [k for k in plan if k[0] == kind]:
            out.append(keys)
    for kind in kinds:
        by: dict[str, list[Key]] = {}
        for k in plan:
            if k[0] == kind and kind != "belt":
                by.setdefault(recipe_of(k), []).append(k)
        if len(by) > 1:
            out += list(by.values())
    return out


def _prune(count: _Counter, plan: dict[Key, Any], best: float, end: float, stop: Callable[[], bool] | None,
           tell: Callable[[dict[Key, Any], float], None]) -> tuple[dict[Key, Any], float]:
    """Take back every change without which the factory gives the same."""
    have = best
    queue = _groups(count.g, plan)
    asked: set[frozenset[Key]] = set()
    while queue and time.perf_counter() < end and not (stop and stop()):
        batch = []
        while queue and len(batch) < count.threads:
            chunk = [k for k in queue.pop(0) if k in plan]
            if chunk and frozenset(chunk) not in asked:
                asked.add(frozenset(chunk))
                batch.append(chunk)
        if not batch:
            continue
        ways = [{k: v for k, v in plan.items() if k not in chunk} for chunk in batch]
        got = count(ways)
        best = max(best, *got)
        fine = [i for i, x in enumerate(got) if x >= best * SAME]
        if fine:
            take = max(fine, key=lambda i: (len(batch[i]), got[i]))
            plan, have = ways[take], got[take]
            for i, chunk in enumerate(batch):
                if i != take:
                    asked.discard(frozenset(chunk))
                    queue.insert(0, chunk)
            tell(plan, have)
        for i, chunk in enumerate(batch):
            if i not in fine and len(chunk) > 1:
                half = len(chunk) // 2
                queue += [chunk[:half], chunk[half:]]
    return plan, have


def _ways(g: _Ground, allowed: dict[str, Any]) -> list[dict[str, Any]]:
    """Where the search starts: everything at its best, in the ways that differ."""
    recipes = sorted({e.recipe for e in g.o.entities if e.recipe})
    final = {r for r in recipes if any(n == g.o.rival.product for n, _, _ in get_recipe(r).results)}
    base = {"belts": bool(g.belts), "arms": ARMS[max(map(ARMS.index, g.arms.values()), default=0)] if g.arms else "",
            "machines": bool(g.machines), "beacons": False}
    if g.tier:
        mixes = [{r: "speed" for r in recipes}, {r: "prod" for r in recipes},
                 {r: "prod" if r in final else "speed" for r in recipes}, {r: "speed" if r in final else "prod" for r in recipes}]
    else:
        mixes = []
    mixes = [m for i, m in enumerate(mixes) if m not in mixes[:i]] + [{r: "" for r in recipes}]
    out = [{**base, "kinds": m, "beacons": b} for b in ([True, False] if g.places or g.beacon_modules else [False]) for m in mixes]
    if base["arms"] == "stack-inserter":  # it waits for a full hand, which can cost
        out += [{**w, "arms": "bulk-inserter"} for w in out[: len(mixes)]]
    out.append({**base, "kinds": {r: "" for r in recipes}, "machines": False, "arms": ""})
    return out


def _steps(g: _Ground, way: dict[str, Any]) -> list[dict[str, Any]]:
    """Ways that differ from this one in one thing."""
    out = []
    for r in way["kinds"]:
        out += [{**way, "kinds": {**way["kinds"], r: k}} for k in ("speed", "prod", "") if k != way["kinds"][r] and g.tier]
    for key, has in (("belts", g.belts), ("machines", g.machines), ("beacons", g.places or g.beacon_modules)):
        if has:
            out.append({**way, key: not way[key]})
    if g.arms:
        best = max(map(ARMS.index, g.arms.values()))
        out += [{**way, "arms": a} for a in ["", *ARMS[1:best + 1]] if a != way["arms"]]
    return out


def more(o: own_.Own, rate: float, allowed: dict[str, Any], seconds: float = 30.0, threads: int = 8,
         stop: Callable[[], bool] | None = None,
         tell: Callable[[list[own_.OwnEntity], float], None] = lambda *_: None) -> tuple[list[own_.OwnEntity], float, list[dict[str, Any]]]:
    """(layout, what it makes a second, what was changed). The player's own layout when nothing gives more."""
    start = time.perf_counter()
    end = start + seconds
    g = _ground(o, allowed)
    count = _Counter(g, threads, stop)
    best, plan, way = rate, {}, None
    shown = rate

    def show(p: dict[Key, Any], x: float) -> None:
        nonlocal shown
        if x > rate * WORTH:
            shown = x
            tell(_apply(g, p), x)

    try:
        ways = _ways(g, allowed)
        plans = [_plan(g, w) for w in ways]
        got: list[float] = []
        for i in range(0, len(plans), count.threads):
            if got and time.perf_counter() > start + seconds * 0.5:
                break
            got += count(plans[i:i + count.threads])
            top = max(got)
            k = min((i for i, x in enumerate(got) if x >= top * SAME), key=lambda i: _changes_count(plans[i]))
            if got[k] > best * BETTER or not plan:
                best, plan, way = got[k], plans[k], ways[k]
                show(plan, best)
        # one thing at a time, while that gives more
        while way is not None and time.perf_counter() < start + seconds * 0.6 and not (stop and stop()):
            steps = _steps(g, way)
            plans = [_plan(g, w) for w in steps]
            found = False
            for i in range(0, len(plans), count.threads):
                if time.perf_counter() > start + seconds * 0.6:
                    break
                got = count(plans[i:i + count.threads])
                k = max(range(len(got)), key=got.__getitem__)
                if got[k] > best * BETTER:
                    best, plan, way, found = got[k], plans[i + k], steps[i + k], True
                    show(plan, best)
                    break
            if not found:
                break
        if best > rate * WORTH:
            plan, have = _prune(count, plan, best, end, stop, show)
        else:
            have = best
    except Stopped:
        have = count.seen.get(count.key(plan), rate)
    if not plan or have <= rate * WORTH:
        return o.entities, rate, []
    entities = _apply(g, plan)
    return entities, _promise(o, entities, have, rate, count.threads, stop), changes(o.entities, entities)


# -- for the page --
def changes(before: list[own_.OwnEntity], after: list[own_.OwnEntity]) -> list[dict[str, Any]]:
    """What was changed, as {kind, from, to, count}. Things the player had not: `from` is ""."""
    n: Counter[tuple[str, str, str]] = Counter()
    had = {e.source: e for e in before}
    for e in after:
        was = had.get(e.source) if e.source >= 0 else None
        if was is None:
            n["beacon" if e.name == "beacon" else "pole", "", e.name] += 1
        elif was.name != e.name:
            n["belt" if e.name in own_.SPEED else "arm" if e.name.endswith("inserter") else "machine", was.name, e.name] += 1
        old = Counter(was.modules if was else {})
        new = Counter(e.modules)
        gone, come = list((old - new).elements()), list((new - old).elements())
        for i, name in enumerate(come):
            n["module", gone[i] if i < len(gone) else "", name] += 1
        for name in gone[len(come):]:
            n["module", name, ""] += 1
    order = ["belt", "arm", "machine", "module", "beacon", "pole"]
    return [{"kind": k, "from": a, "to": b, "count": c} for (k, a, b), c in sorted(n.items(), key=lambda x: (order.index(x[0][0]), x[0]))]


def power_mw(entities: list[own_.OwnEntity]) -> float:
    """Electricity the layout draws when everything works, roughly: machines with their modules and beacons, beacons, arms."""
    beacons = [e for e in entities if e.name == "beacon"]
    total = 0.0
    for e in entities:
        if e.recipe and (e.name in MACHINES or e.name in READ_ONLY):
            kw = own_machines.machine_spec(e.name).power_kw
            if fuel_per_sec(e.name, kw):
                continue  # it burns food, not electricity
            extra = sum(simulator.module_effects(m, q)[2] * c for m, q, c in simulator.modules_of(e))
            near = [b for b in beacons if reaches(b, e)]
            if near:
                extra += sum(simulator.module_effects(m, q)[2] * c * BEACON_EFF[b.quality] for b in near for m, q, c in simulator.modules_of(b)) / math.sqrt(len(near))
            total += kw * max(0.2, 1.0 + extra)
        elif e.name == "beacon":
            total += BEACON_POWER_KW * BEACON_POWER_MULT[e.quality]
        elif e.name in INSERTERS:
            total += INSERTERS[e.name].power_kw
    return round(total / 1000.0, 2)
