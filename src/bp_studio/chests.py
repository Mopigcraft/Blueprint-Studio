"""Chests and roboports in a player's blueprint (`own`): who fills a chest, who empties it, and what robots must still reach.

Robots are taken as fast enough. A chest that arms fill and robots empty is an exit, a chest that robots fill is an entry
that always holds what it asks for, and a thing made inside that goes from chest to chest is only as much as was made.
A wooden, iron or steel chest is a buffer between two arms; with only one side of arms the player empties or fills it.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from bp_studio import own_machines
from bp_studio.catalog import BURNERS, FUEL_ITEM, MACHINES, RECIPES, fuel_per_sec, get_recipe
from bp_studio.pieces import tiles_of

# Names of 1.1; the game renames them on import
RENAMED = {f"logistic-chest-{n}": f"{n}-chest" for n in ("passive-provider", "active-provider", "storage", "buffer", "requester")}
PLAIN = {"wooden-chest", "iron-chest", "steel-chest"}
PROVIDERS = {"passive-provider-chest", "active-provider-chest"}
REQUESTS = {"requester-chest", "buffer-chest"}
STORAGE = "storage-chest"
LOGISTIC = PROVIDERS | REQUESTS | {STORAGE}
ALL = PLAIN | LOGISTIC
ROBOPORT = "roboport"
AREA = 25  # half the side of the square a roboport serves
STEP = ((0, -1), (1, 0), (0, 1), (-1, 0))


@dataclass
class Chest:
    name: str
    slots: int
    holds: dict[str, int] = field(default_factory=dict)  # always there, from outside
    wants: dict[str, int] = field(default_factory=dict)  # asked for, made inside: robots carry it from the chests that offer it
    offers: list[str] = field(default_factory=list)
    away: bool = False  # robots (or the player) carry off what is not in `keep`
    keep: list[str] = field(default_factory=list)
    out: list[str] = field(default_factory=list)  # what leaves here, for the mark on the page
    gets: list[str] = field(default_factory=list)  # what is made inside and arms put in


def requests(raw: dict[str, Any]) -> dict[str, int]:
    """What a chest asks robots for: 1.1 writes a list, 2.0 sections of filters."""
    found = raw.get("request_filters") or []
    if isinstance(found, dict):
        if found.get("enabled") is False:
            return {}
        found = [f for s in found.get("sections") or [] if s.get("active") is not False for f in s.get("filters") or []]
    out: dict[str, int] = {}
    for f in found:
        if f.get("name") and int(f.get("count") or 0) > 0 and f.get("quality", "normal") == "normal":
            out[f["name"]] = out.get(f["name"], 0) + int(f["count"])
    return out


def has_quality(raw: list[dict[str, Any]]) -> bool:
    return any(e.get("quality", "normal") != "normal" for e in raw) or any(
        (plan.get("id") or {}).get("quality", "normal") != "normal" for e in raw if isinstance(e.get("items"), list) for plan in e["items"]
    )


def arm_ends(e: Any) -> tuple[tuple[int, int], tuple[int, int]]:
    """The tile an arm takes from and the one it puts to."""
    reach = 2 if e.name == "long-handed-inserter" else 1
    dx, dy = STEP[e.direction.value // 4]
    return (e.x + dx * reach, e.y + dy * reach), (e.x - dx * reach, e.y - dy * reach)


def slots_of(name: str) -> int:
    from draftsman.data import entities

    return int((entities.raw.get(name) or {}).get("inventory_size") or 48)


def stack_of(item: str) -> int:
    from draftsman.data import items

    return int((items.raw.get(item) or {}).get("stack_size") or 50)


def _items(recipe: str, part: str) -> list[str]:
    return [n for n, _, kind in getattr(get_recipe(recipe), part) if kind == "item"]


def classify(raw: list[dict[str, Any]], es: list[Any], nxt: dict[int, list[int]], at: dict[tuple[int, int], int],
             recipes: list[str], product: str) -> tuple[dict[int, Chest], set[str]]:
    """Source in the blueprint -> what the chest does, and codes of notes. `nxt`, `at`: the belts as `own._chain` sees them."""
    boxes = {i: e for i, e in enumerate(es) if e.name in ALL}
    if not boxes:
        return {}, set()
    made = {n for r in recipes for n in _items(r, "results")}
    used = {n for r in recipes for n in _items(r, "ingredients")}
    fill: dict[int, list[int]] = defaultdict(list)  # chest -> what arms take from to fill it
    take: dict[int, list[int]] = defaultdict(list)  # chest -> what arms put to that they take from it
    belt_to: dict[int, list[int]] = defaultdict(list)  # belt -> what arms move its things to
    drops: list[tuple[int, int]] = []  # arm from a machine or a chest onto a belt
    for e in es:
        if e.role != "inserter":
            continue
        a, b = (at.get(t) for t in arm_ends(e))
        if b in boxes and a is not None:
            fill[b].append(a)
        if a in boxes and b is not None:
            take[a].append(b)
        if a is None or b is None:
            continue
        if a in nxt:
            belt_to[a].append(b)
        elif b in nxt:
            drops.append((a, b))

    for i, tile in own_machines.spouts(es):  # a recycler puts things down by itself
        if (j := at.get(tile)) in boxes:
            fill[j].append(i)
        elif j in nxt:
            drops.append((i, j))

    def wanted(i: int, seen: set[int]) -> set[str]:
        """What is used of the things that get to this tile."""
        if i in seen:
            return set()
        seen.add(i)
        e = es[i]
        if e.recipe:
            fuel = {FUEL_ITEM} if e.name in MACHINES and fuel_per_sec(e.name, MACHINES[e.name].power_kw) else {"coal"} if e.name in BURNERS else set()
            return set(_items(e.recipe, "ingredients")) | fuel
        out: set[str] = set()
        for j in take.get(i, []) if i in boxes else nxt.get(i, []) + belt_to.get(i, []):
            out |= wanted(j, seen)
        return out

    # what lies on which belt of the things made inside, and so what arms put into each chest
    onbelt: dict[int, set[str]] = defaultdict(set)

    def content(i: int, seen: frozenset[int] = frozenset()) -> set[str]:
        e = es[i]
        if i in boxes:  # from chest to chest, however many stand in a row
            return set() if i in seen else {n for f in fill.get(i, []) for n in content(f, seen | {i})}
        return set(_items(e.recipe, "results")) if e.recipe else onbelt.get(i, set())

    for _ in range(2):  # a second time for what went through a chest
        for a, b in drops:
            things = content(a)
            queue = [b]
            while queue:
                k = queue.pop()
                if not things <= onbelt[k]:
                    onbelt[k] |= things
                    queue += nxt.get(k, [])

    out: dict[int, Chest] = {}
    notes: set[str] = set()
    asked: dict[int, dict[str, int]] = {}
    for i, e in boxes.items():
        r = raw[e.source]
        slots = max(0, min(int(r["bar"]) if r.get("bar") is not None else slots_of(e.name), slots_of(e.name)))
        c = out[e.source] = Chest(e.name, slots)
        feeds, takers = fill.get(i), take.get(i)
        need: set[str] = set()
        for j in takers or []:
            need |= wanted(j, {i})
        put = c.gets = sorted({n for f in feeds or [] for n in content(f)})
        req = requests(r) if e.name in REQUESTS else {}
        if req and (takers or not feeds):
            asked[i] = req
        elif takers and not feeds:
            asked[i] = {n: stack_of(n) for n in sorted((need - made) or need)}
            if e.name != STORAGE and e.name not in REQUESTS:
                notes.add("hand_filled")
        elif feeds and (e.name in LOGISTIC - {"buffer-chest"} or not takers):
            c.away = True
            c.out = sorted(put, key=lambda n: (n != product, n))
            c.keep = sorted(need if e.name in LOGISTIC else used - {product})
        if feeds and e.name in PROVIDERS | {STORAGE, "buffer-chest"} and i not in asked:
            c.offers = [n for n in put if n in made]
        if e.name in LOGISTIC and (feeds or takers or req):
            notes.add("robots")
    offered = {n for c in out.values() for n in c.offers}
    requested: set[str] = set()
    for i, req in asked.items():
        c = out[es[i].source]
        for n, k in req.items():
            (c.wants if n in offered else c.holds)[n] = k
        requested |= set(c.wants)
    for c in out.values():
        if c.away:
            # what another chest asks for stays until robots have carried it there; of the product the rest leaves
            c.keep = sorted(set(c.keep) | {n for n in c.offers if n in requested and n != product})
    return out, notes


# -- roboports --
def docks(es: list[Any]) -> list[tuple[int, int]]:
    """Tiles of roboports that arms put robots or repair packs into: what goes in there is delivered."""
    tiles = {t for e in es if e.name == ROBOPORT for t in tiles_of(e)}
    return sorted({to for e in es if e.role == "inserter" for to in [arm_ends(e)[1]] if to in tiles})


def _centre(e: Any) -> tuple[float, float]:
    return e.x + e.width / 2, e.y + e.height / 2


def _within(a: Any, b: Any, far: float) -> bool:
    (ax, ay), (bx, by) = _centre(a), _centre(b)
    return abs(ax - bx) <= far and abs(ay - by) <= far


def robot_ties(es: list[Any]) -> tuple[set[tuple[int, int]], set[int]]:
    """Pairs of roboports that are joined, and logistic chests that stand in the area of one (by their place in the blueprint)."""
    ports = [e for e in es if e.name == ROBOPORT]
    pairs = {(a.source, b.source) for k, a in enumerate(ports) for b in ports[k + 1:] if _within(a, b, 2 * AREA)}
    covered = {c.source for c in es if c.name in LOGISTIC and any(_within(c, p, AREA - 0.5) for p in ports)}
    return {(min(p), max(p)) for p in pairs}, covered


def ties_kept(before: list[Any], after: list[Any]) -> bool:
    if not any(e.name == ROBOPORT for e in before):
        return True
    pairs, covered = robot_ties(before)
    now_pairs, now_covered = robot_ties(after)
    return pairs <= now_pairs and covered <= now_covered
