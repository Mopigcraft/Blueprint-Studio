"""The mall around stationary cargo wagons (1.6): each 2x6 cargo wagon on 3 straight rails is a shared 40-slot filtered
chest for the machines standing on both sides (and, when four or fewer raw items ride the bus, also at the north end).

Every slot of the wagon carries an explicit item filter and unused slots are locked with the red bar, so no single
ingredient or intermediate can crowd out another. Every inserter loading from a bus belt into a wagon is filtered to one
item (in Factorio 2.1 every inserter supports filters), preventing hand-locks when one lane's slots fill up. Finished
products go into their own limited output chests on the outside; a product that is also an ingredient of another product
in the same wagon puts into both its own chest and its filtered wagon slot.

Hard limits enforced by the planner:
1. Distinct items in a wagon <= WAGON_SLOTS (40 for normal quality in Factorio 2.1); every item gets at least 1 slot,
   heavier consumers get more, the rest is barred.
2. Machine space around a 2x6 wagon: up to 8 machines (4 two-way + 4 one-way) with a south bus only (<= 4 bus items),
   or up to 6 machines (4 two-way + 2 one-way) with both south and north buses (5..8 bus items). When an order exceeds
   either limit, it is split across multiple wagons keeping shared intermediates and upgrade chains together.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
import math
from typing import Any

from bp_studio import words
from bp_studio.catalog import BELTS, INSERTERS, MACHINES, POLES, RECIPES
from bp_studio.mall import (
    EAST,
    NORTH,
    PRESETS,
    SOUTH,
    WEST,
    BusBelt,
    MallProduct,
    MallRequest,
    Placed,
    Unit,
    _crafts_per_sec,
    _design_rate,
    _maker,
    _nice,
    _poles,
    _requests,
    _stack,
    problems,
    sources,
)
from bp_studio.mall_blocks import THEMES

def _cargo_wagon_slots() -> int:
    try:
        from draftsman.data import entities

        return int(entities.raw["cargo-wagon"].get("inventory_size", 40))
    except (ImportError, KeyError, TypeError, ValueError):
        return 40


WAGON_SLOTS = _cargo_wagon_slots()  # 40 for normal quality in Factorio 2.1
WAGON_WIDTH = 14  # even width so every wagon's 3 straight rails stay aligned on the 2x2 rail grid
MAX_BUS_BELTS_SIDE = 2  # 2 belts south (4 items) + up to 2 belts north (4 items) = 8 raw bus items
MAX_BUS_ITEMS = MAX_BUS_BELTS_SIDE * 4
MAX_TWO_WAY = 4  # W0, W1, E0, E1 each have 2-3 tiles adjacent to the 2x6 wagon

TEXT = words.section("mall_wagon", {
    "pl": {
        "empty": "Na liście nie ma żadnego produktu.",
        "none": "Nie da się zrobić żadnego produktu z listy w mallu pociągowym: ",
        "unknown": "nieznana receptura",
        "fluid": "wymaga płynu — mall pociągowy nie obsługuje jeszcze płynów",
        "machine": "wymaga innej maszyny",
        "too_many_items": "Produkt {p} wymaga {n} różnych przedmiotów w jednym wagonie, a wagon ma najwyżej {m} slotów.",
        "too_many_machines": "Produkt {p} z półproduktami wymaga {n} maszyn przy jednym wagonie (limit: {m}).",
        "wagon": "Wagon",
        "slots_line": "Sloty w wagonie ({u}/{m}): {items}",
    },
    "en": {
        "empty": "The list has no products.",
        "none": "No product on the list can be made in a wagon mall: ",
        "unknown": "unknown recipe",
        "fluid": "needs a fluid — the wagon mall does not support fluids yet",
        "machine": "needs another machine",
        "too_many_items": "{p} needs {n} different items in one wagon, and a wagon holds at most {m} slots.",
        "too_many_machines": "{p} with its intermediates needs {n} machines around one wagon (limit: {m}).",
        "wagon": "Wagon",
        "slots_line": "Wagon slots ({u}/{m}): {items}",
    },
})


def _theme(recipe: str) -> int:
    for k, name in enumerate(THEMES):
        if recipe in PRESETS.get(name, []):
            return k
    return len(THEMES)


def _check_products(req: MallRequest) -> list[MallProduct]:
    bad = problems(req)
    prods = [p for p in req.products if p.recipe not in bad]
    if prods:
        return prods
    t = TEXT[words.norm(req.lang)]
    if not bad:
        raise ValueError(t["empty"])
    raise ValueError(t["none"] + ", ".join(f"{_nice(n, req.lang)} ({t[why]})" for n, why in bad.items()))


def _effective_sources(req: MallRequest, prods: list[MallProduct]) -> tuple[dict[str, str], set[str]]:
    """Item -> 'belt' | 'made' | 'chest' for wagon mall, plus the set of listed product recipes.

    Unlike `mall_blocks`, a product of the list marked 'made' (own_product, e.g. inserter for fast-inserter or
    assembler 1 for assembler 2) stays 'made' here: when both stand at the same wagon, the product goes straight into
    the wagon's filtered slot as well as its own chest.
    """
    src = sources(req, as_chosen=True)
    listed = {p.recipe for p in prods}
    # Ensure ingredients of every 'made' item (including chained products whose own ingredients are needed) are known
    queue = [i for i, s in src.items() if s == "made"]
    seen: set[str] = set()
    while queue:
        item = queue.pop()
        if item in seen:
            continue
        seen.add(item)
        rec = _maker(item, req.machine)
        if rec is None:
            src[item] = "belt"
            continue
        for n, _a, k in RECIPES[rec].ingredients:
            if k != "item":
                continue
            if n not in src:
                src[n] = "made" if _maker(n, req.machine) and n in listed else "belt"
                if src[n] == "made":
                    queue.append(n)
    return src, listed


def _item_closure(recipe: str, src: dict[str, str], listed: set[str], group_prods: set[str], machine: str) -> tuple[set[str], set[str], set[str]]:
    """For one product inside `group_prods`, return (helpers_needed, belt_items, chest_items) recursively."""
    helpers: set[str] = set()
    belt_items: set[str] = set()
    chest_items: set[str] = set()
    visiting: set[str] = {recipe}

    def walk(rec_name: str) -> None:
        r = RECIPES[rec_name]
        for n, _a, k in r.ingredients:
            if k != "item":
                continue
            s = src.get(n, "belt")
            if s == "made":
                if n in group_prods:
                    # Made by another product machine in the SAME wagon -> shared via wagon slot!
                    continue
                mk = _maker(n, machine)
                if mk is not None and mk not in visiting:
                    helpers.add(mk)
                    visiting.add(mk)
                    walk(mk)
                else:
                    chest_items.add(n)
            elif s == "belt":
                belt_items.add(n)
            else:
                chest_items.add(n)

    walk(recipe)
    return helpers, belt_items, chest_items


@dataclass
class WagonSpec:
    """Logical contents of one wagon before physical placement."""

    products: list[MallProduct]
    helpers: list[str]  # recipe names of helper machines (output only to wagon)
    product_to_wagon: set[str]  # product recipes that ALSO output into a filtered slot of this wagon
    belt_items: set[str]  # raw/bus items loaded into this wagon from belts
    asks_by_recipe: dict[str, frozenset[str]]  # recipe -> requester-chest items (beside that machine, not in wagon)
    slots: list[dict[str, Any]] = field(default_factory=list)  # [{item, slots, role}]
    used_slots: int = 0
    max_slots: int = WAGON_SLOTS

    @property
    def total_machines(self) -> int:
        return len(self.products) + len(self.helpers)

    @property
    def two_way_count(self) -> int:
        return len(self.helpers) + len(self.product_to_wagon)

    @property
    def wagon_items(self) -> set[str]:
        part_items = {RECIPES[h].results[0][0] for h in self.helpers}
        prod_items = {RECIPES[p].results[0][0] for p in self.product_to_wagon}
        return self.belt_items | part_items | prod_items


def _evaluate_group(
    prods: list[MallProduct],
    src: dict[str, str],
    listed: set[str],
    machine: str,
    belt_allowed: set[str],
) -> WagonSpec:
    """Compute helpers, shared wagon items, and requester items for a group of products placed around one wagon."""
    group_recipes = {p.recipe for p in prods}
    helpers: set[str] = set()
    belt_items: set[str] = set()
    asks_by_recipe: dict[str, set[str]] = {}
    product_to_wagon: set[str] = set()

    def direct_asks(rec_name: str) -> set[str]:
        out: set[str] = set()
        for n, _a, k in RECIPES[rec_name].ingredients:
            if k != "item":
                continue
            s = src.get(n, "belt")
            if s == "chest" or (s == "belt" and n not in belt_allowed):
                out.add(n)
            elif s == "made" and n not in group_recipes and _maker(n, machine) is None:
                out.add(n)
        return out

    # Collect all helpers and belt items needed by this wagon's products
    for p in prods:
        h, b, _c = _item_closure(p.recipe, src, listed, group_recipes, machine)
        helpers |= h
        belt_items |= b & belt_allowed
        asks_by_recipe[p.recipe] = direct_asks(p.recipe)
    # Any product in this group whose output is used by another machine (product or helper) in this same wagon
    # must also drop its output into the wagon!
    all_recs = list(group_recipes | helpers)
    for rec in all_recs:
        for n, _a, k in RECIPES[rec].ingredients:
            if k != "item":
                continue
            if n in group_recipes and src.get(n) == "made" and n != rec:
                product_to_wagon.add(n)
        if rec in helpers:
            asks_by_recipe[rec] = direct_asks(rec)

    return WagonSpec(
        products=list(prods),
        helpers=sorted(helpers),
        product_to_wagon=product_to_wagon,
        belt_items=belt_items,
        asks_by_recipe={k: frozenset(v) for k, v in asks_by_recipe.items() if v},
    )


def allocate_slots(spec: WagonSpec, req: MallRequest, max_slots: int = WAGON_SLOTS) -> tuple[list[dict[str, Any]], int]:
    """Assign filtered slots to every item in `spec.wagon_items`.

    Hard guarantee: every item gets at least 1 slot, sum(slots) <= max_slots, and faster / heavier items get extra
    slots (up to 4) while unused slots stay barred so the wagon does not hoard thousands of idle items.
    """
    items = sorted(spec.wagon_items)
    if len(items) > max_slots:
        t = TEXT[words.norm(req.lang)]
        names = ", ".join(_nice(p.recipe, req.lang) for p in spec.products[:2])
        raise ValueError(t["too_many_items"].format(p=names, n=len(items), m=max_slots))
    if not items:
        return [], 0

    # Estimate total demand (pieces until all product chests fill) and peak rate (items/s) per wagon item
    total_crafts: Counter[str] = Counter()
    peak_rate: Counter[str] = Counter()

    def add_demand(rec_name: str, crafts: float, cps: float, seen: frozenset[str] = frozenset()) -> None:
        if rec_name in seen:
            return
        total_crafts[rec_name] += crafts
        peak_rate[rec_name] += cps
        r = RECIPES[rec_name]
        for n, a, k in r.ingredients:
            if k != "item":
                continue
            if n in spec.helpers or n in spec.product_to_wagon:
                mr = RECIPES[n]
                out_qty = mr.results[0][1]
                add_demand(n, crafts * a / out_qty, cps * a / out_qty, seen | {rec_name})

    for p in spec.products:
        r = RECIPES[p.recipe]
        crafts = math.ceil(p.slots * _stack(r.results[0][0]) / r.results[0][1])
        add_demand(p.recipe, crafts, _design_rate(p, req))

    item_total: Counter[str] = Counter()
    item_rate: Counter[str] = Counter()
    item_batch: Counter[str] = Counter()
    for rec_name, crafts in total_crafts.items():
        cps = peak_rate[rec_name]
        for n, a, k in RECIPES[rec_name].ingredients:
            if k == "item" and n in spec.wagon_items:
                item_total[n] += crafts * a
                item_rate[n] += cps * a
                item_batch[n] = max(item_batch[n], a)

    # Role classification: raw bus material > intermediate helper > product-as-ingredient
    helper_outputs = {RECIPES[h].results[0][0] for h in spec.helpers}

    def role_of(item: str) -> str:
        if item in spec.belt_items:
            return "raw"
        if item in helper_outputs:
            return "part"
        return "product"

    # Base: 1 slot per item; grant bonus slots for heavy total volume, fast consumption, or large single-craft batch
    counts: dict[str, int] = {}
    for item in items:
        stk = max(1, _stack(item))
        stacks_needed = item_total[item] / stk
        rate = item_rate[item]
        batch_share = item_batch[item] / stk
        want = 1
        if stacks_needed >= 2.0 or rate >= 1.5 or batch_share >= 0.25:
            want = 2
        if stacks_needed >= 6.0 or rate >= 4.0 or batch_share >= 0.5:
            want = 3
        if stacks_needed >= 14.0 or rate >= 8.0:
            want = 4
        # Products-as-ingredients (e.g. inserters, assembler 1) stay compact (at most 2 slots) to avoid hoarding
        if role_of(item) == "product":
            want = min(want, 2)
        counts[item] = want

    # Enforce hard total <= max_slots by trimming bonus slots from least-demanded items first
    while sum(counts.values()) > max_slots:
        cand = [i for i in items if counts[i] > 1]
        if not cand:
            break
        drop = min(cand, key=lambda i: (item_total[i] / max(1, _stack(i)), item_rate[i], i))
        counts[drop] -= 1

    role_order = {"raw": 0, "part": 1, "product": 2}
    ordered = sorted(items, key=lambda i: (role_order[role_of(i)], -counts[i], -item_total[i], i))
    slots = [{"item": i, "slots": counts[i], "role": role_of(i)} for i in ordered]
    return slots, sum(counts.values())


def _assign_bus(belt_counts: Counter[str], belt_items_all: set[str]) -> tuple[list[BusBelt], list[BusBelt], list[str]]:
    """Assign up to 8 raw items onto 2 south belts (S0, S1) and up to 2 north belts (N0, N1).

    The top 4 most-used items ride the south bus; items 5..8 ride the north bus. Anything beyond 8 moves to requester
    chests (returned as `overflow`).
    """
    ranked = sorted(belt_items_all, key=lambda i: (-belt_counts[i], i))
    kept = ranked[:MAX_BUS_ITEMS]
    overflow = sorted(ranked[MAX_BUS_ITEMS:])
    south_items = kept[:4]
    north_items = kept[4:8]

    def make_belts(items: list[str]) -> list[BusBelt]:
        out: list[BusBelt] = []
        for k in range(0, len(items), 2):
            a = items[k]
            b = items[k + 1] if k + 1 < len(items) else ""
            out.append(BusBelt((a, b), (False, False)))
        return out

    return make_belts(south_items), make_belts(north_items), overflow


def plan_wagons(req: MallRequest, max_slots: int = WAGON_SLOTS) -> dict[str, Any]:
    """Partition products into wagons under hard slot & space limits, keeping shared intermediates & tiers together."""
    prods = _check_products(req)
    src, listed = _effective_sources(req, prods)

    # First pass: determine all belt items needed across the entire list so we know bus size (south-only vs south+north)
    all_belt_counts: Counter[str] = Counter()
    all_belt_items: set[str] = set()
    for p in prods:
        _h, b, _c = _item_closure(p.recipe, src, listed, set(), req.machine)
        for item in b:
            all_belt_items.add(item)
            all_belt_counts[item] += 1

    bus_south, bus_north, overflow = _assign_bus(all_belt_counts, all_belt_items)
    belt_allowed = {i for b in bus_south + bus_north for i in b.lanes if i}

    # With south bus only (<= 4 bus items), the north end of each wagon holds 2 more product machines (N_L, N_R): max 8.
    # With north bus too (5..8 bus items), machines stand on west and east sides only: max 6.
    max_machines = 6 if bus_north else 8
    max_two_way = MAX_TWO_WAY

    # If a single product with its recursive 'made' helpers exceeds one wagon's limits, check & explain clearly
    t = TEXT[words.norm(req.lang)]
    for p in prods:
        spec = _evaluate_group([p], src, listed, req.machine, belt_allowed)
        # If a single product needs > max_two_way helpers because user left many deep parts on 'made', try demoting
        # deepest non-user-forced helpers to requester chests before failing
        while spec.two_way_count > max_two_way or spec.total_machines > max_machines:
            demotable = [h for h in spec.helpers if h not in req.sources]
            if not demotable:
                break
            src[demotable[-1]] = "chest"
            spec = _evaluate_group([p], src, listed, req.machine, belt_allowed)
        if len(spec.wagon_items) > max_slots:
            raise ValueError(t["too_many_items"].format(p=_nice(p.recipe, req.lang), n=len(spec.wagon_items), m=max_slots))
        if spec.total_machines > max_machines or spec.two_way_count > max_two_way:
            raise ValueError(t["too_many_machines"].format(p=_nice(p.recipe, req.lang), n=spec.total_machines, m=max_machines))

    def fits(group: list[MallProduct]) -> WagonSpec | None:
        spec = _evaluate_group(group, src, listed, req.machine, belt_allowed)
        if len(spec.wagon_items) > max_slots or spec.total_machines > max_machines or spec.two_way_count > max_two_way:
            return None
        return spec

    # Group products into upgrade / dependency clusters first (e.g. inserter -> fast-inserter -> bulk-inserter,
    # transport-belt -> underground-belt / splitter / fast-transport-belt, assembler 1 -> 2 -> 3)
    by_rec = {p.recipe: p for p in prods}
    parent: dict[str, str] = {p.recipe: p.recipe for p in prods}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    for p in prods:
        for n, _a, k in RECIPES[p.recipe].ingredients:
            if k == "item" and n in by_rec and src.get(n) == "made":
                union(n, p.recipe)

    comp_map: dict[str, list[MallProduct]] = {}
    for p in prods:
        comp_map.setdefault(find(p.recipe), []).append(p)

    # Order products inside each component: dependencies first (so tier 1 -> tier 2 -> tier 3 stays ordered)
    def topo_order(group: list[MallProduct]) -> list[MallProduct]:
        recs = {p.recipe for p in group}
        out: list[MallProduct] = []
        done: set[str] = set()
        left = list(group)
        while left:
            ready = [p for p in left if not any(n in recs and n not in done and n != p.recipe for n, _a, k in RECIPES[p.recipe].ingredients if k == "item")]
            pick = (ready or left)[0]
            out.append(pick)
            done.add(pick.recipe)
            left.remove(pick)
        return out

    # Break any component larger than 1 wagon into chunks that fit, keeping chains adjacent
    chunks: list[list[MallProduct]] = []
    for comp in sorted(comp_map.values(), key=lambda c: (min(_theme(p.recipe) for p in c), -len(c), c[0].recipe)):
        ordered = topo_order(comp)
        if fits(ordered) is not None:
            chunks.append(ordered)
            continue
        cur: list[MallProduct] = []
        for p in ordered:
            if cur and fits(cur + [p]) is None:
                chunks.append(cur)
                cur = [p]
            else:
                cur.append(p)
        if cur:
            chunks.append(cur)

    # Sort chunks: multi-product chains first, then by theme and shared helpers so related items land together
    chunks.sort(key=lambda ch: (len(ch) == 1, min(_theme(p.recipe) for p in ch), ch[0].recipe))

    wagons: list[list[MallProduct]] = []
    specs: list[WagonSpec] = []

    for ch in chunks:
        best_idx = -1
        best_score = -1e9
        ch_spec = _evaluate_group(ch, src, listed, req.machine, belt_allowed)
        ch_made = set(ch_spec.helpers) | ch_spec.product_to_wagon
        ch_themes = {_theme(p.recipe) for p in ch}
        for k, (w_prods, w_spec) in enumerate(zip(wagons, specs)):
            merged = fits(w_prods + ch)
            if merged is None:
                continue
            w_made = set(w_spec.helpers) | w_spec.product_to_wagon
            w_themes = {_theme(p.recipe) for p in w_prods}
            # Reward avoiding duplicate helpers and sharing bus items / themes; penalize adding new helpers
            saved_helpers = (len(w_spec.helpers) + len(ch_spec.helpers)) - len(merged.helpers)
            shared_made = len(w_made & ch_made)
            shared_belt = len(w_spec.belt_items & ch_spec.belt_items)
            same_theme = 1 if (w_themes & ch_themes) else 0
            # Also reward direct product->product links across the merge
            links = len(merged.product_to_wagon) - len(w_spec.product_to_wagon) - len(ch_spec.product_to_wagon)
            score = saved_helpers * 20.0 + links * 15.0 + shared_made * 8.0 + same_theme * 4.0 + shared_belt * 2.0 - merged.total_machines * 0.1
            if score > best_score:
                best_score, best_idx = score, k
        if best_idx >= 0:
            wagons[best_idx] = wagons[best_idx] + ch
            specs[best_idx] = _evaluate_group(wagons[best_idx], src, listed, req.machine, belt_allowed)
        else:
            wagons.append(list(ch))
            specs.append(ch_spec)

    # Consolidation pass: merge any two under-filled wagons that fit together cleanly
    merged_any = True
    while merged_any and len(wagons) > 1:
        merged_any = False
        best_pair: tuple[float, int, int, WagonSpec] | None = None
        for i in range(len(wagons)):
            for j in range(i + 1, len(wagons)):
                m = fits(wagons[i] + wagons[j])
                if m is None:
                    continue
                saved = (specs[i].total_machines + specs[j].total_machines) - m.total_machines
                shared = len(specs[i].wagon_items & specs[j].wagon_items)
                sc = saved * 15.0 + shared * 3.0
                if best_pair is None or sc > best_pair[0]:
                    best_pair = (sc, i, j, m)
        if best_pair is not None:
            _sc, i, j, m = best_pair
            wagons[i] = wagons[i] + wagons[j]
            specs[i] = m
            del wagons[j]
            del specs[j]
            merged_any = True

    # Recompute exact bus items actually used by the final wagons (so no unused belt lingers)
    used_belt_counts: Counter[str] = Counter()
    used_belt_items: set[str] = set()
    for sp in specs:
        for item in sp.belt_items:
            used_belt_items.add(item)
            used_belt_counts[item] += 1
    bus_south, bus_north, overflow2 = _assign_bus(used_belt_counts, used_belt_items)
    overflow = sorted(set(overflow) | set(overflow2))

    # Allocate filtered slots for every wagon
    for sp in specs:
        sp.slots, sp.used_slots = allocate_slots(sp, req, max_slots=max_slots)
        sp.max_slots = max_slots
        _second_helpers(sp, req, bus_south + bus_north, max_machines)

    return {
        "specs": specs,
        "bus_south": bus_south,
        "bus_north": bus_north,
        "overflow": overflow,
        "src": src,
        "max_machines": max_machines,
        "max_slots": max_slots,
    }


# ---------------------------------------------------------------- physical layout


@dataclass
class _SlotPos:
    """One machine mounting slot around a 2x6 vertical wagon at local x=6..7, y=wy..wy+5."""

    name: str
    side: str  # "west", "east", "north"
    mx: int  # west tile of 3x3 machine
    my: int  # top tile of 3x3 machine (relative to wy)
    wagon_tiles: tuple[tuple[int, int], ...]  # inserter tiles adjacent to wagon, relative to (0, wy)
    out_ins: tuple[int, int]  # output inserter tile (relative to (0, wy))
    out_chest: tuple[int, int]  # output chest tile
    req_ins: tuple[int, int]  # requester inserter tile
    req_chest: tuple[int, int]  # requester chest tile


# Machine slots around a 2x6 vertical wagon at local x=6..7, y=wy..wy+5 (width 14: x=0..13):
#   x=0     west chests (output + requester)
#   x=1     west outer inserters
#   x=2..4  west machines (W0, W1, W2)
#   x=5     west wagon inserters & poles
#   x=6..7  straight rails & cargo wagon (y=wy..wy+5)
#   x=8     east wagon inserters & poles
#   x=9..11 east machines (E0, E1, E2)
#   x=12    east outer inserters
#   x=13    east chests (output + requester)
TWO_WAY_SLOTS = (
    _SlotPos("W1", "west", 2, 2, ((5, 2), (5, 4), (5, 3)), (1, 3), (0, 3), (1, 2), (0, 2)),
    _SlotPos("E1", "east", 9, 2, ((8, 2), (8, 4), (8, 3)), (12, 3), (13, 3), (12, 2), (13, 2)),
    _SlotPos("W0", "west", 2, -1, ((5, 0), (5, 1)), (1, 0), (0, 0), (1, -1), (0, -1)),
    _SlotPos("E0", "east", 9, -1, ((8, 0), (8, 1)), (12, 0), (13, 0), (12, -1), (13, -1)),
)
ONE_WAY_SIDE_SLOTS = (
    _SlotPos("W2", "west", 2, 5, ((5, 5),), (1, 6), (0, 6), (1, 5), (0, 5)),
    _SlotPos("E2", "east", 9, 5, ((8, 5),), (12, 6), (13, 6), (12, 5), (13, 5)),
)
ONE_WAY_NORTH_SLOTS = (
    _SlotPos("N_L", "north", 4, -4, ((6, -1),), (5, -5), (5, -6), (4, -5), (4, -6)),
    _SlotPos("N_R", "north", 7, -4, ((7, -1),), (8, -5), (8, -6), (9, -5), (9, -6)),
)


def _filter_extra(item: str) -> dict[str, Any]:
    return {"use_filters": True, "filters": [{"index": 1, "name": item, "quality": "normal", "comparator": "="}]}


def _build_one_wagon(
    k: int,
    spec: WagonSpec,
    bus_south: list[BusBelt],
    bus_north: list[BusBelt],
    wy: int,
    req: MallRequest,
    unit_key0: int,
) -> tuple[list[Placed], list[dict[str, Any]], list[Unit], list[tuple[int, int]]]:
    """Place rails, cargo wagon, machines, inserters, chests, bus belts and poles for wagon `k` at local x=0..13."""
    ents: list[Placed] = []
    occ: dict[tuple[int, int], str] = {}
    ins_name = req.inserter
    long_ins = "long-handed-inserter"

    def put(name: str, x: int, y: int, d: int | None = None, extra: dict[str, Any] | None = None) -> None:
        if (x, y) in occ:
            raise ValueError(f"wagon {k + 1}: {name} overlaps {occ[(x, y)]} at {x},{y}")
        occ[(x, y)] = name
        ents.append(Placed(name, x + 0.5, y + 0.5, d, dict(extra or {}), k))

    # 1. Three straight rails FIRST (Factorio requires rails to exist before reviving the cargo-wagon ghost!)
    # Nothing at all where every part comes from requester chests: the machines stand as they would around a wagon
    for ry in (wy + 1, wy + 3, wy + 5) if spec.slots else ():
        ents.append(Placed("straight-rail", 7.0, float(ry), NORTH, {}, k))
        for dx in (6, 7):
            for dy in (ry - 1, ry):
                occ[(dx, dy)] = "straight-rail"

    # 2. Cargo wagon centered on the middle rail, with explicit filters + red bar locking unused slots
    filters: list[dict[str, Any]] = []
    idx = 1
    for entry in spec.slots:
        for _ in range(entry["slots"]):
            filters.append({"index": idx, "name": entry["item"]})
            idx += 1
    wagon_extra: dict[str, Any] = {
        "orientation": 0,
        "enable_logistics_while_moving": False,
        "inventory": {"bar": spec.used_slots, "filters": filters},
    }
    if spec.slots:
        ents.append(Placed("cargo-wagon", 7.0, float(wy + 3), None, wagon_extra, k))

    # 3. Assign machines to physical slots: two-way machines (helpers + product-as-ingredient) into TWO_WAY_SLOTS first,
    #    pure products into remaining slots (side slots before north slots so unused north rows can be trimmed!)
    two_way_jobs: list[tuple[str, str, MallProduct | None]] = []
    # Put fastest/busiest helpers (like gears, cables) first so they get W1/E1 (3 wagon tiles -> room for 2nd IN inserter)
    for h in sorted(spec.helpers, key=lambda r: (RECIPES[r].energy_required, r)):
        two_way_jobs.append(("helper", h, None))
    for p in spec.products:
        if p.recipe in spec.product_to_wagon:
            two_way_jobs.append(("product_wagon", p.recipe, p))
    one_way_jobs: list[tuple[str, str, MallProduct | None]] = [
        ("product", p.recipe, p) for p in spec.products if p.recipe not in spec.product_to_wagon
    ]

    avail_two = list(TWO_WAY_SLOTS)
    avail_one = list(ONE_WAY_SIDE_SLOTS) + ([] if bus_north else list(ONE_WAY_NORTH_SLOTS))
    assignments: list[tuple[_SlotPos, str, str, MallProduct | None]] = []
    for job in two_way_jobs:
        assignments.append((avail_two.pop(0), *job))
    # Remaining two-way slots can also hold pure products (keeps everything on the sides before using north end)
    pool_one = avail_two + avail_one
    for job in one_way_jobs:
        assignments.append((pool_one.pop(0), *job))

    machines: list[dict[str, Any]] = []
    units: list[Unit] = []
    ukey = unit_key0

    for slot, kind, recipe, prod in assignments:
        x0, y0 = slot.mx, wy + slot.my
        ents.append(Placed(req.machine, x0 + 1.5, y0 + 1.5, None, {"recipe": recipe}, k))
        for dx in range(3):
            for dy in range(3):
                occ[(x0 + dx, y0 + dy)] = req.machine

        # Inserter directions relative to wagon
        if slot.side == "west":
            d_from_wagon, d_to_wagon = EAST, WEST
            d_to_chest, d_from_req = EAST, WEST
        elif slot.side == "east":
            d_from_wagon, d_to_wagon = WEST, EAST
            d_to_chest, d_from_req = WEST, EAST
        else:  # north
            d_from_wagon, d_to_wagon = SOUTH, NORTH
            d_to_chest, d_from_req = SOUTH, NORTH

        wtiles = [(tx, wy + ty) for tx, ty in slot.wagon_tiles]
        asks = spec.asks_by_recipe.get(recipe, frozenset())
        ings = [n for n, _a, kd in RECIPES[recipe].ingredients if kd == "item"]
        needs_wagon_in = any(n not in asks for n in ings)

        # Place wagon IN inserter (if machine takes anything from the wagon)
        if needs_wagon_in:
            ix, iy = wtiles[0]
            put(ins_name, ix, iy, d_from_wagon)

        # Place wagon OUT inserter (for helpers and products-that-are-also-ingredients)
        if kind in ("helper", "product_wagon"):
            ox_i, oy_i = wtiles[1]
            put(ins_name, ox_i, oy_i, d_to_wagon)
            # Fast single-ingredient helpers (gears, cables, sticks) on a 3-tile slot get a 2nd IN inserter for speed
            # when poles reach across (medium poles); small poles need that middle tile free to power W1/E1's column.
            if kind == "helper" and len(wtiles) >= 3 and RECIPES[recipe].energy_required <= 0.5 and needs_wagon_in and POLES[req.pole].supply_area_size >= 7:
                put(ins_name, wtiles[2][0], wtiles[2][1], d_from_wagon)

        # Output chest for products (both pure products and products-as-ingredients!)
        chest_at: list[int] | None = None
        holds = 0
        capacity = 0
        if prod is not None:
            r = RECIPES[recipe]
            holds = prod.slots * _stack(r.results[0][0])
            capacity = math.ceil(holds / r.results[0][1])
            put(ins_name, slot.out_ins[0], wy + slot.out_ins[1], d_to_chest)
            cx, cy = slot.out_chest[0], wy + slot.out_chest[1]
            put(req.chest, cx, cy, None, {"bar": prod.slots})
            chest_at = [cx, cy]

        # Requester chest for rare items (stands beside the machine, takes 0 wagon slots!)
        if asks:
            put(ins_name, slot.req_ins[0], wy + slot.req_ins[1], d_from_req)
            put(
                "requester-chest",
                slot.req_chest[0],
                wy + slot.req_chest[1],
                None,
                {"request_filters": {"sections": [{"index": 1, "filters": _requests(recipe, asks)}]}},
            )

        lanes = frozenset(n for n in ings if n in spec.belt_items)
        u = Unit(
            key=ukey,
            recipe=recipe,
            kind="helper" if kind == "helper" else "product",
            lanes=lanes,
            asks=asks,
            product=prod,
            item=RECIPES[recipe].results[0][0] if kind == "helper" else "",
            capacity=capacity,
        )
        units.append(u)
        machines.append({
            "key": ukey,
            "takes": [],
            "puts": None,
            "recipe": recipe,
            "x": x0,
            "y": y0,
            "col": k,
            "row": 0 if slot.side == "west" else 1 if slot.side == "east" else 2,
            "head": False,
            "helper": kind == "helper",
            "item": u.item,
            "capacity": capacity,
            "chest": chest_at,
            "holds": holds,
        })
        ukey += 1

    # 4. Bus belts running EAST across x=0..13 and filtered long-handed loading inserters into wagon
    #    South belts: S0 at wy+8 (loaded from y=wy+6), S1 at wy+9 (loaded from y=wy+7), dir=SOUTH (picks south, drops north)
    #    North belts: N0 at wy-3 (loaded from y=wy-1), N1 at wy-4 (loaded from y=wy-2), dir=NORTH (picks north, drops south)
    bus_rows: list[tuple[BusBelt, int, int, int]] = []
    for bi, b in enumerate(bus_south):
        bus_rows.append((b, wy + 8 + bi, wy + 6 + bi, SOUTH))
    for bi, b in enumerate(bus_north):
        bus_rows.append((b, wy - 3 - bi, wy - 1 - bi, NORTH))

    for b, by, iy, d in bus_rows:
        for x in range(WAGON_WIDTH):
            put(req.belt, x, by, EAST)
        needed_here = [item for item in b.lanes if item and item in spec.belt_items]
        if len(needed_here) == 2:
            put(long_ins, 6, iy, d, _filter_extra(needed_here[0]))
            put(long_ins, 7, iy, d, _filter_extra(needed_here[1]))
        elif len(needed_here) == 1:
            # One item needed from this belt: give it BOTH loading inserters (double loading throughput, still filtered!)
            put(long_ins, 6, iy, d, _filter_extra(needed_here[0]))
            put(long_ins, 7, iy, d, _filter_extra(needed_here[0]))

    # 5. Electric poles on free tiles (avoiding bus rows)
    bus_ys = {by for _b, by, _iy, _d in bus_rows}
    min_y = min(y for _x, y in occ)
    max_y = max(y for _x, y in occ)
    free = [(x, y) for x in range(WAGON_WIDTH) for y in range(min_y, max_y + 1) if (x, y) not in occ and y not in bus_ys]
    _poles(ents, req.pole, free)
    for e in ents:
        if e.name == req.pole:
            e.col = k
    taken_poles = {(int(e.x), int(e.y)) for e in ents if e.name == req.pole}
    spare_free = [t for t in free if t not in taken_poles]
    return ents, machines, units, spare_free


def _second_helpers(spec: WagonSpec, req: MallRequest, bus_all: list[BusBelt], max_machines: int) -> None:
    """One machine makes all gears of a wagon and holds up the rest: a second one where a place is left and it saves time."""
    now = _fill_minutes(req, [spec], bus_all)
    while spec.two_way_count < MAX_TWO_WAY and spec.total_machines < max_machines:
        first = list(spec.helpers)
        tried = []
        for h in dict.fromkeys(first):
            spec.helpers = sorted([*first, h])
            tried.append((_fill_minutes(req, [spec], bus_all), h))
        spec.helpers = first
        if not tried or min(tried)[0] > now * WORTH_A_MACHINE:
            return
        now, best = min(tried)
        spec.helpers = sorted([*first, best])


WORTH_A_MACHINE = 0.9  # of the time without it
LONG_PER_SEC = 3.5  # a long arm with the hand of 3 that the first research gives
STEP_SEC = 2.0
LONGEST_MIN = 240.0


def _arm_per_sec(req: MallRequest) -> float:
    return max(2.4, INSERTERS[req.inserter].items_per_sec_belt * 2.8)


def _helper_arms(recipe: str, req: MallRequest) -> int:
    """Arms that feed a helper beside the wagon: quick ones have two where the poles reach past the middle tile."""
    return 2 if RECIPES[recipe].energy_required <= 0.5 and POLES[req.pole].supply_area_size >= 7 else 1


def _fill_minutes(req: MallRequest, specs: list[WagonSpec], bus_all: list[BusBelt]) -> float:
    """Minutes until the last product chest is full: the stock of every wagon followed in steps of two seconds.

    A sum of separate limits was wrong by a third both ways: machines share the stock of the wagon, products that are parts
    of others fill two places at once, and a wagon further down the belts gets what those before it leave."""
    lane = BELTS[req.belt].items_per_sec / 2.0
    arm = _arm_per_sec(req)
    lanes = Counter(i for b in bus_all for i in b.lanes if i)

    @dataclass
    class Maker:
        makes: str
        gives: float
        takes: list[tuple[str, float]]  # from the wagon, a craft
        most: float  # crafts a second when nothing is missing
        chest: float  # pieces its own chest still takes
        shares: bool  # it also puts them into the wagon

    wagons: list[tuple[dict[str, float], dict[str, float], list[Maker], dict[str, int]]] = []
    for sp in specs:
        room = {e["item"]: float(e["slots"] * _stack(e["item"])) for e in sp.slots}
        makers: list[Maker] = []
        for recipe, prod in [*((h, None) for h in sp.helpers), *((p.recipe, p) for p in sp.products)]:
            r = RECIPES[recipe]
            item, gives = r.results[0][0], float(r.results[0][1])
            asks = sp.asks_by_recipe.get(recipe, frozenset())
            takes = [(n, float(a)) for n, a, kd in r.ingredients if kd == "item" and n not in asks]
            asked = sum(a for n, a, kd in r.ingredients if kd == "item" and n in asks)
            shares = prod is None or recipe in sp.product_to_wagon
            most = min(_crafts_per_sec(recipe, req.machine), arm * (2 if shares and prod else 1) / gives)
            if takes:
                most = min(most, arm * (1 if prod else _helper_arms(recipe, req)) / sum(a for _n, a in takes))
            if asked:
                most = min(most, arm / asked)
            makers.append(Maker(item, gives, takes, most, float(prod.slots * _stack(item)) if prod else 0.0, shares))
        arms: dict[str, int] = {}
        for b in bus_all:
            here = [i for i in b.lanes if i and i in sp.belt_items]
            for i in here:
                arms[i] = arms.get(i, 0) + (2 if len(here) == 1 else 1)
        wagons.append((dict.fromkeys(room, 0.0), room, makers, arms))

    now = 0.0
    while now < LONGEST_MIN * 60 and any(m.chest > 1e-6 for _s, _r, makers, _a in wagons for m in makers):
        now += STEP_SEC
        left = {i: n * lane * STEP_SEC for i, n in lanes.items()}
        for stock, room, makers, arms in wagons:
            for i, n in arms.items():
                got = min(n * LONG_PER_SEC * STEP_SEC, left.get(i, 0.0), room.get(i, 0.0) - stock.get(i, 0.0))
                if got > 0:
                    stock[i] += got
                    left[i] -= got
            wants: list[float] = []
            asked_of: Counter[str] = Counter()
            for m in makers:
                space = m.chest + (room[m.makes] - stock[m.makes] if m.shares else 0.0)
                crafts = max(0.0, min(m.most * STEP_SEC, space / m.gives))
                wants.append(crafts)
                for n, a in m.takes:
                    asked_of[n] += crafts * a
            for m, crafts in zip(makers, wants):  # too little for all: each gets the same part of what it wants
                part = min((min(1.0, stock.get(n, 0.0) / asked_of[n]) for n, _a in m.takes if asked_of[n] > 0), default=1.0)
                m.most_now = crafts * part  # type: ignore[attr-defined]
            for m in makers:
                crafts = m.most_now  # type: ignore[attr-defined]
                for n, a in m.takes:
                    stock[n] = max(0.0, stock[n] - crafts * a)
                pieces = crafts * m.gives
                if m.shares:
                    into = min(pieces if m.chest <= 0 else pieces / 2, room[m.makes] - stock[m.makes])
                    into = max(into, pieces - m.chest)
                    stock[m.makes] += into
                    pieces -= into
                m.chest = max(0.0, m.chest - pieces)
    return round(max(now / 60.0, 0.5), 1)


def lay_out(req: MallRequest, max_slots: int = WAGON_SLOTS) -> dict[str, Any]:
    """Full wagon mall layout in the same structure as `mall_blocks.lay_out`."""
    from bp_studio.mall_blocks import _join_power

    planned = plan_wagons(req, max_slots=max_slots)
    specs: list[WagonSpec] = planned["specs"]
    bus_south: list[BusBelt] = planned["bus_south"]
    bus_north: list[BusBelt] = planned["bus_north"]
    overflow: list[str] = planned["overflow"]
    src: dict[str, str] = planned["src"]

    # Choose even wy so every rail center (x, y) is odd and no entity has negative y before trimming
    wy = 6 if not bus_north else 4

    ents: list[Placed] = []
    machines: list[dict[str, Any]] = []
    units: list[Unit] = []
    free_all: list[tuple[int, int, int]] = []
    pieces: list[dict[str, Any]] = []
    wagons_info: list[dict[str, Any]] = []

    for k, sp in enumerate(specs):
        ox = k * WAGON_WIDTH
        w_ents, w_machines, w_units, w_free = _build_one_wagon(k, sp, bus_south, bus_north, wy, req, len(units))
        for e in w_ents:
            ents.append(Placed(e.name, e.x + ox, e.y, e.direction, e.extra, k))
        for m in w_machines:
            machines.append({
                **m,
                "x": m["x"] + ox,
                "chest": [m["chest"][0] + ox, m["chest"][1]] if m["chest"] else None,
            })
        units.extend(w_units)
        free_all.extend((fx + ox, fy, k) for fx, fy in w_free)
        w_summary = {
            "index": k + 1,
            "products": [p.recipe for p in sp.products],
            "helpers": list(sp.helpers),
            "product_to_wagon": sorted(sp.product_to_wagon),
            "distinct": len(sp.slots),
            "used_slots": sp.used_slots,
            "max_slots": sp.max_slots,
            "slots": sp.slots,
            "machines": sp.total_machines,
            "max_machines": planned["max_machines"],
        }
        wagons_info.append(w_summary)
        pieces.append({"from": ox, "width": WAGON_WIDTH, "heads": False, "wagon": w_summary})

    # Join all wagons into one connected electric network, and emit all straight-rails before any cargo-wagon
    _join_power(ents, free_all, req.pole)
    ents = [e for e in ents if e.name == "straight-rail"] + [e for e in ents if e.name != "straight-rail"]

    # Bus rows (north belts top-to-bottom, then south belts top-to-bottom)
    bus_raw: list[tuple[int, BusBelt]] = []
    for bi, b in enumerate(bus_north):
        bus_raw.append((wy - 3 - bi, b))
    for bi, b in enumerate(bus_south):
        bus_raw.append((wy + 8 + bi, b))
    bus_raw.sort(key=lambda pair: pair[0])

    entries: dict[str, list[str]] = {}
    bus: list[dict[str, Any]] = []
    for row, b in bus_raw:
        entries[f"0,{row}"] = list(b.lanes)
        bus.append({"lanes": list(b.lanes), "made": [False, False], "row": row, "from": 0})

    # Trim empty rows at top; compute exact bounding box (taking 2x2 rails and 3x3 machines into account)
    def entity_y_bounds(e: Placed) -> tuple[int, int]:
        if e.name in MACHINES:
            return int(math.floor(e.y - 1.5 + 1e-6)), int(math.floor(e.y + 1.5 - 1e-6))
        if e.name == "straight-rail":
            return int(math.floor(e.y - 1.0 + 1e-6)), int(math.floor(e.y + 1.0 - 1e-6))
        if e.name == "cargo-wagon":
            return int(math.floor(e.y - 3.0 + 1e-6)), int(math.floor(e.y + 3.0 - 1e-6))
        return int(math.floor(e.y)), int(math.floor(e.y))

    top = min(entity_y_bounds(e)[0] for e in ents)
    bottom = max(entity_y_bounds(e)[1] for e in ents)
    if top:
        ents = [Placed(e.name, e.x, e.y - top, e.direction, e.extra, e.col) for e in ents]
        machines = [{**m, "y": m["y"] - top, "chest": [m["chest"][0], m["chest"][1] - top] if m["chest"] else None} for m in machines]
        entries = {f"{k.split(',')[0]},{int(k.split(',')[1]) - top}": v for k, v in entries.items()}
        bus = [{**b, "row": b["row"] - top} for b in bus]

    width = len(specs) * WAGON_WIDTH
    height = bottom - top + 1
    est_min = _fill_minutes(req, specs, bus_south + bus_north)

    return {
        "entities": ents,
        "machines": machines,
        "entries": entries,
        "quiet": {},
        "width": width,
        "height": height,
        "bus": bus,
        "pieces": pieces,
        "wagons": wagons_info,
        "notes": overflow,
        "units": units,
        "src": src,
        "slower": 1.0,
        "fluids": [],
        "cut": top,
        "fill_first_min": 0.5,
        "fill_minutes": est_min,
        "max_slots": max_slots,
    }
