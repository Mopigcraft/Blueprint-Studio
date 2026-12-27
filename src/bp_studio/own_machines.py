"""Machines that only the player's own blueprint is read with: recyclers, labs and crushers, and what is special about
them and about recipes that get back what they take in (Kovarex).

The search for layouts of our own never sees them: they are not among `catalog.MACHINES` or `catalog.RECIPES`. A lab has
no recipe in the game, so it gets one here: a pack of every kind makes one "science", and its rate is the packs of each
kind it uses a second. A recycler's recipe is not written in a blueprint either; it follows from what is brought to it.
It puts its products down by itself, without an inserter.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
import math
from collections import Counter
from typing import Any

from bp_studio.catalog import BURNERS, MACHINES, READ_ONLY, READ_RECIPES, RECIPES, SILO, SILO_CYCLE, MachineSpec, RecipeSpec, get_recipe
from bp_studio.pieces import tiles_of

SCIENCE = "science"  # the pseudo product of labs: neither an item nor a fluid
RECYCLER = "recycler"
LABS = {"lab", "biolab"}
SILO_WINDOW = 10 * max(SILO_CYCLE.values())  # ticks: rockets leave one by one, so a silo is watched longer
UNIT_SECONDS = 60.0  # one unit of most researches; only shorter early ones differ
# the usual order of research: what is taken when nothing says which packs are used
PACKS = ("automation-science-pack", "logistic-science-pack", "military-science-pack", "chemical-science-pack",
         "production-science-pack", "utility-science-pack", "space-science-pack", "metallurgic-science-pack",
         "agricultural-science-pack", "electromagnetic-science-pack", "cryogenic-science-pack", "promethium-science-pack")
STEPS = ((0, -1), (1, 0), (0, 1), (-1, 0))
DROP = (-0.35, -2.3)  # from the middle of a recycler that faces north: where it puts its products (game data)

# Recycling recipes where the game's data as it comes with draftsman differs from the game itself (asked of Factorio 2.1,
# `prototypes.recipe`): item -> (seconds, what comes back)
FIXED: dict[str, tuple[float, dict[str, float]]] = {
    "advanced-circuit": (0.375, {"electronic-circuit": 0.5, "plastic-bar": 0.5, "copper-cable": 1}),
    "battery-mk2-equipment": (0.625, {"battery-equipment": 2.5, "processing-unit": 3.75, "low-density-structure": 1.25}),
    "beacon": (0.9375, {"electronic-circuit": 5, "advanced-circuit": 5, "steel-plate": 2.5, "copper-cable": 2.5}),
    "bioflux": (0.09375, {"bioflux": 0.25}),
    "biter-egg": (0.125, {"biter-egg": 0.25}),
    "boiler": (0.03125, {"stone-furnace": 0.25, "pipe": 1}),
    "capture-robot-rocket": (0.625, {"flying-robot-frame": 0.25, "steel-plate": 0.5, "bioflux": 5, "processing-unit": 0.5}),
    "cargo-bay": (0.625, {"steel-plate": 5, "low-density-structure": 5, "processing-unit": 1.25}),
    "chemical-science-pack": (0.75, {"chemical-science-pack": 0.25}),
    "explosive-uranium-cannon-shell": (0.75, {"explosive-cannon-shell": 0.25, "uranium-238": 0.25}),
    "explosives": (0.125, {"explosives": 0.25}),
    "fluid-wagon": (0.09375, {"iron-gear-wheel": 2.5, "steel-plate": 4, "pipe": 2, "storage-tank": 0.25}),
    "lithium": (0.25, {"lithium": 0.25}),
    "military-science-pack": (0.3125, {"military-science-pack": 0.25}),
    "pentapod-egg": (0.46875, {"pentapod-egg": 0.25}),
    "plastic-bar": (0.03125, {"plastic-bar": 0.25}),
    "production-science-pack": (0.4375, {"production-science-pack": 0.25}),
    "programmable-speaker": (0.125, {"iron-plate": 0.75, "iron-stick": 1, "copper-cable": 1.25, "electronic-circuit": 1}),
    "promethium-science-pack": (0.03125, {"promethium-science-pack": 0.25}),
    "pumpjack": (0.3125, {"steel-plate": 1.25, "iron-gear-wheel": 2.5, "electronic-circuit": 1.25, "pipe": 2.5}),
    "rail-signal": (0.03125, {"electronic-circuit": 0.25, "iron-plate": 1.25}),
    "small-electric-pole": (0.015625, {"wood": 0.125, "copper-cable": 0.25}),
    "space-platform-starter-pack": (3.75, {"space-platform-foundation": 15, "steel-plate": 5, "processing-unit": 5}),
    "space-science-pack": (0.1875, {"space-science-pack": 0.25}),
    "speed-module-3": (3.75, {"speed-module-2": 1, "advanced-circuit": 1.25, "processing-unit": 1.25, "tungsten-carbide": 0.25}),
    "spidertron": (0.625, {"exoskeleton-equipment": 1, "fission-reactor-equipment": 0.5, "rocket-turret": 0.25, "radar": 0.5, "raw-fish": 0.25}),
    "stone-furnace": (0.03125, {"stone": 1.25}),
    "sulfur": (0.03125, {"sulfur": 0.25}),
    "superconductor": (0.15625, {"superconductor": 0.25}),
    "uranium-fuel-cell": (0.0625, {"uranium-fuel-cell": 0.25}),
    "utility-science-pack": (0.4375, {"utility-science-pack": 0.25}),
}


def _load() -> None:
    from draftsman.data import entities, recipes

    for name in (RECYCLER, "lab", "biolab", "crusher"):
        raw = entities.raw[name]
        (x0, y0), (x1, y1) = raw["collision_box"]
        # a lab: its speed in packs used, a biolab uses half a pack for one unit of research
        speed = raw.get("crafting_speed") or raw["researching_speed"] * raw.get("science_pack_drain_rate_percent", 100) / 100
        READ_ONLY[name] = MachineSpec(name, name.replace("-", " ").title(), math.ceil(x1 - x0), math.ceil(y1 - y0), float(speed),
                                      int(raw.get("module_slots") or 0), tuple(raw.get("crafting_categories") or ()),
                                      power_kw=float(str(raw["energy_usage"]).rstrip("kW")))
    for name, raw in recipes.raw.items():
        if not name.endswith("-recycling") or raw.get("parameter") or name in RECIPES:
            continue
        results = []
        for r in raw.get("results") or []:
            share = r.get("shared_probability")
            chance = float(r.get("independent_probability", r.get("probability", 1.0)))
            if share:
                chance *= float(share.get("max", 1.0)) - float(share.get("min", 0.0))
            results.append((r["name"], float(r.get("amount", 1)) * chance + float(r.get("extra_count_fraction", 0.0)), r.get("type", "item")))
        energy = float(raw.get("energy_required", 0.5))
        if fixed := FIXED.get(name[: -len("-recycling")]):
            energy, results = fixed[0], [(n, a, "item") for n, a in fixed[1].items()]
        parts = tuple((p["name"], float(p.get("amount", 1)), p.get("type", "item")) for p in raw.get("ingredients") or [])
        if parts and results:
            READ_RECIPES[name] = RecipeSpec(name=name, display_name=name.replace("-", " ").title(), group="Recycling",
                                            energy_required=energy, ingredients=parts,
                                            results=tuple(results), categories=("recycling",), allow_productivity=False)


_load()


def is_recipe(name: str | None) -> bool:
    return name in RECIPES or name in READ_RECIPES


def research(packs: Iterable[str]) -> str:
    """The name of the recipe of a lab that uses these packs."""
    used = sorted(set(packs), key=PACKS.index)
    name = "research:" + "+".join(used)
    if name not in READ_RECIPES:
        READ_RECIPES[name] = RecipeSpec(name=name, display_name="Research", group="Research", energy_required=UNIT_SECONDS,
                                        ingredients=tuple((p, 1.0, "item") for p in used), results=((SCIENCE, 1.0, "research"),),
                                        categories=("research",), allow_productivity=False)
    return name


# -- recipes that give back what they take --
def _back(r: RecipeSpec) -> dict[str, float]:
    """Item -> how much of it a craft takes and gives again."""
    takes = {n: a for n, a, k in r.ingredients if k == "item"}
    gives = {n: a for n, a, k in r.results if k == "item"}
    return {n: min(a, gives[n]) for n, a in takes.items() if n in gives and r.categories != ("recycling",)}


def results(recipe: str) -> list[tuple[str, float, str]]:
    """What a craft really adds: Kovarex gives one U-235, not 41."""
    r = get_recipe(recipe)
    back = _back(r)
    return [(n, a - back.get(n, 0.0), k) for n, a, k in r.results if a - back.get(n, 0.0) > 1e-9]


def ingredients(recipe: str) -> list[tuple[str, float, str]]:
    """What a craft really uses up: what it takes and gives again does not come from outside."""
    r = get_recipe(recipe)
    back = _back(r)
    return [(n, a - back.get(n, 0.0), k) for n, a, k in r.ingredients if a - back.get(n, 0.0) > 1e-9]


def start_stock(recipe: str | None) -> dict[str, int]:
    """What a machine needs once, to start a loop: only for what it gives back and also adds to (else it is just mixed
    in from outside)."""
    if not recipe or recipe in READ_RECIPES:
        return {}
    r = get_recipe(recipe)
    used = {n for n, _, _ in ingredients(recipe)}
    takes = {n: a for n, a, _ in r.ingredients}
    return {n: int(takes[n]) for n in _back(r) if n not in used}


# -- where a recycler puts its products --
def drop_point(x: int, y: int, direction: int, mirror: bool) -> tuple[float, float]:
    """`direction` in quarters; x, y: the corner of the recycler."""
    w, h = (2, 4) if direction % 2 == 0 else (4, 2)
    dx, dy = DROP
    if mirror:
        dx = -dx
    for _ in range(direction % 4):
        dx, dy = -dy, dx
    return x + w / 2 + dx, y + h / 2 + dy


def spouts(entities: list[Any]) -> list[tuple[int, tuple[int, int]]]:
    """(number of the recycler, the tile it puts things on)."""
    out = []
    for i, e in enumerate(entities):
        if e.name == RECYCLER and e.recipe:
            px, py = drop_point(e.x, e.y, e.direction.value // 4, e.mirror)
            out.append((i, (math.floor(px), math.floor(py))))
    return out


# -- what a silo, a recycler and a lab are given --
def silo_recipes(raw: list[dict[str, Any]]) -> dict[int, str]:
    """A blueprint need not say what a silo makes: it is always rocket parts."""
    return {i: "rocket-part" for i, e in enumerate(raw) if e["name"] == SILO}


def assign(raw: list[dict[str, Any]], es: list[Any], nxt: dict[int, list[int]], packs: Iterable[str]) -> tuple[dict[int, str], bool, str]:
    """Recipes of labs and recyclers: number of the entity -> recipe. `es`: the things with their places, in the order of
    `raw`; `nxt`: what every belt hands things to. Also: whether it had to guess, and a refusal code for a recycler
    that gets several things (empty when there is none)."""
    got = {i: research(packs) for i, e in enumerate(es) if e.name in LABS}
    recyclers = [i for i, e in enumerate(es) if e.name == RECYCLER]
    if not recyclers:
        return got, False, ""
    at = {t: i for i, e in enumerate(es) for t in tiles_of(e)}
    ahead: dict[int, set[int]] = defaultdict(set)  # thing -> what it hands things to
    for i, js in nxt.items():
        ahead[i].update(js)
    filters: dict[int, set[str]] = defaultdict(set)  # recycler -> what the arms into it let through
    arm_only: dict[int, set[str]] = {}
    for i, e in enumerate(es):
        if not e.name.endswith("inserter"):
            continue
        reach = 2 if e.name == "long-handed-inserter" else 1
        dx, dy = STEPS[e.direction.value // 4]
        a, b = at.get((e.x + dx * reach, e.y + dy * reach)), at.get((e.x - dx * reach, e.y - dy * reach))
        if a is None or b is None:
            continue
        ahead[a].add(i)  # through the arm: what its filter stops does not go on
        ahead[i].add(b)
        names = {f["name"] for f in raw[i].get("filters") or [] if isinstance(f, dict) and f.get("name")}
        if names and raw[i].get("filter_mode") != "blacklist":
            arm_only[i] = names
            if es[b].name == RECYCLER:
                filters[b] |= names
    for i in recyclers:
        px, py = drop_point(es[i].x, es[i].y, es[i].direction.value // 4, bool(raw[i].get("mirror")))
        if (j := at.get((math.floor(px), math.floor(py)))) is not None:
            ahead[i].add(j)
    lies: dict[int, set[str]] = defaultdict(set)  # thing -> what it gives on
    todo: list[int] = []
    for i, e in enumerate(es):
        if (recipe := raw[i].get("recipe")) in RECIPES:
            lies[i] |= {n for n, _, k in get_recipe(recipe).results if k == "item"}
        asked = raw[i].get("request_filters")  # what robots bring to a chest
        for section in asked.get("sections") or [] if isinstance(asked, dict) else [{"filters": asked or []}]:
            lies[i] |= {f["name"] for f in section.get("filters") or [] if f.get("name")}
        if lies[i]:
            todo.append(i)
    takes: dict[int, set[str]] = defaultdict(set)  # recycler -> what arrives

    def spread() -> None:
        while todo:
            i = todo.pop()
            on = lies[i] & arm_only[i] if i in arm_only else lies[i]
            for j in ahead[i]:
                if es[j].name == RECYCLER:
                    new = (on & filters[j] if filters[j] else on) - takes[j]
                    takes[j] |= new
                    if new:
                        for n in new:
                            if f"{n}-recycling" in READ_RECIPES:
                                lies[j] |= {r for r, _, _ in READ_RECIPES[f"{n}-recycling"].results}
                        todo.append(j)
                elif raw[j].get("recipe") not in RECIPES and not on <= lies[j]:
                    lies[j] |= on
                    todo.append(j)

    spread()

    def brought(i: int, names: set[str]) -> None:
        """Nothing upstream says it: these come from outside."""
        takes[i] |= names
        for n in names:
            if f"{n}-recycling" in READ_RECIPES:
                lies[i] |= {r for r, _, _ in READ_RECIPES[f"{n}-recycling"].results}
        todo.append(i)

    guessed = False
    for i in recyclers:  # the filters of its arms say what
        if not takes[i] and filters[i]:
            brought(i, set(filters[i]))
            spread()
    for i in recyclers:  # nothing says it: scrap, what recyclers are mostly built for
        if not takes[i]:
            brought(i, {"scrap"})
            guessed = True
            spread()
    for i in recyclers:
        names = {n for n in takes[i] if f"{n}-recycling" in READ_RECIPES}
        if len(names) != 1:
            return got, guessed, "recycler_mixed"
        got[i] = f"{names.pop()}-recycling"
    return got, guessed, ""


# -- the simulator --
def extend(spec: dict[str, Any], entities: list[Any], lit: set[int], product: str, belt_stack: int) -> None:
    """What `simulator.spec_of` cannot know: recyclers put things down themselves, labs hand packs on, a loop starts
    with something in the machines. Changes `spec`."""
    machines = [e for e in entities if e.recipe]
    # the count is of the main product, also when no recipe names it first (U-238)
    spec["product"] = product
    for m, e in zip(spec["machines"], machines):
        r = get_recipe(e.recipe)
        m["gives"] = sum(a for n, a, _ in results(e.recipe) if n == product)
        if back := _back(r):
            m["kept"] = [back.get(n, 0.0) for n, _ in m["makes"]]
        if e.name in LABS:
            m["shares"] = True
            m["prod"] = 0.0  # more research from the same packs, not more packs
        if stock := start_stock(e.recipe):
            m["start"] = [stock.get(n, 0) for n, _ in m["needs"]]
    belts = {(x, y): b for b in spec["belts"] for x in range(b["x"], b["x"] + b["w"]) for y in range(b["y"], b["y"] + b["h"])}
    for i, tile in spouts(entities):
        e = entities[i]
        if id(e) not in lit:
            continue
        sx, sy = STEPS[e.direction.value // 4]
        arm = {"x": tile[0] - sx, "y": tile[1] - sy, "dir": (e.direction.value // 4 + 2) % 4, "reach": 1, "turn": 1.0, "stretch": 10.0,
               "hand": belt_stack, "stack": belt_stack, "full": False}
        if belt := belts.get(tile):
            px, py = drop_point(e.x, e.y, e.direction.value // 4, e.mirror)
            bx, by = STEPS[belt["dir"]]
            arm["lane"] = 0 if (px - tile[0] - 0.5) * by - (py - tile[1] - 0.5) * bx > 0 else 1
        spec["arms"].append(arm)


# -- the words in a written blueprint --
def fill_note(entities: list[Any]) -> str:
    """Whoever pastes a loop has to read that it stands still until it was filled by hand."""
    lines = Counter((e.name, n, k) for e in entities for n, k in start_stock(e.recipe).items())
    return "".join(f"\nThis blueprint feeds itself: put {k} {item} into every {machine} by hand, once ({k * count} in all)."
                   for (machine, item, k), count in lines.items())


# -- the test in the game --
def for_game(entities: list[Any]) -> dict[str, Any]:
    """What `rival_control.lua` needs on top: the packs of the labs, what a loop starts with."""
    out: dict[str, Any] = {}
    x0, y0 = min(e.x for e in entities), min(e.y for e in entities)
    packs = {n for e in entities if e.name in LABS and e.recipe for n, _, _ in get_recipe(e.recipe).ingredients}
    if packs:
        out["packs"] = sorted(packs, key=PACKS.index)
    if stock := [{"x": e.x - x0, "y": e.y - y0, "name": n, "count": k} for e in entities for n, k in start_stock(e.recipe).items()]:
        out["stock"] = stock
    return out


def machine_spec(name: str) -> MachineSpec:
    return MACHINES.get(name) or BURNERS.get(name) or READ_ONLY[name]
