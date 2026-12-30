"""The player's own blueprint: what it makes, what holds it back, and the same thing on less ground.

A blueprint string is read into the layout the rest of the program knows. Where things come in and go out is found by
the rules of the test in the game (`rival_control.lua`), so both answer for the same thing. Only places and belts are
changed later: machines, modules and inserters stay the player's own. Entries keep their tile, an exit keeps its line
and may move back along it.
"""

from __future__ import annotations

import copy
from collections import Counter, defaultdict
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
import math
import time
from typing import Any

from ortools.sat.python import cp_model

from bp_studio import chests, compact, heat, own_machines, own_params, signals, simulator
from bp_studio.catalog import ALL_POLES as POLES, BELTS, BURNERS, MACHINES, READ_ONLY, RECIPES, RESEARCH, SILO, STAYS, Research, get_fluidbox_ports, get_recipe, loop_items, pipe_openings, pole_reach, research_of, silo_rate
from bp_studio.planner import WASTE
from bp_studio.exporter import pole_wires
from bp_studio.flow import UNDERGROUND_SPAN
from bp_studio.models import BlueprintVariant, Direction21, PlacedEntity, QualityTier, StudioConfig
from bp_studio.pieces import tiles_of
from bp_studio.procs import Stopped
from bp_studio import rival_measure
from bp_studio.rivals import FURNACES, NEEDS_MORE, OLD_RECIPES, RENAMED, Rival, _is_fluid, _modules, _size, analyse, blueprints, bounds, decode, encode, today, slots_of

Tile = tuple[int, int]
STEP = compact.STEP
TIERS = list(BELTS.values())
SPEED = {n: b.items_per_sec for b in TIERS for n in (b.belt_name, b.underground_name, b.splitter_name)}
SPLITTERS = {b.splitter_name for b in TIERS}
KNOWN_ARMS = {"inserter", "long-handed-inserter", "fast-inserter", "bulk-inserter", "stack-inserter"}
SIGNS = {"constant-combinator", "display-panel"}
SCENERY = {"small-lamp", "stone-wall", "gate", "programmable-speaker", "heat-pipe", "radar"}
PIPED = ("pipe", "tank", "pump")  # roles of what carries a fluid
CHESTS = {"wooden-chest", "iron-chest", "steel-chest"}
MOST = 5_000  # things in a blueprint; 2000 are counted in about a minute
WARMUP, WINDOW = 14_400, 7_200
LONG = 43_200  # run-up of a blueprint that takes long to fill its belts and machines (`_settle`)
TRY = (3_600, 7_200)  # window and run-up while loads are tried
MOST_ENTRIES = 16  # belts that loads are tried on
STEP_UP = 0.004  # a load has to be this much better to be taken
SAME = 0.99  # a changed layout has to give this share of what the original gives


class Refused(ValueError):
    """This blueprint cannot be handled. `code` and `args` let the page say why in the reader's language."""

    def __init__(self, code: str, **args: Any) -> None:
        super().__init__(f"{code} {args}" if args else code)
        self.code, self.args_ = code, args


def _cannot(exc: simulator.Unsupported) -> Refused:
    return Refused(exc.code) if isinstance(exc, simulator.Pumps) else Refused("not_simulated", why=str(exc))


class OwnEntity(PlacedEntity):
    source: int = -1  # its place in the blueprint of the player
    port: str = ""  # "in" or "out": here things come in or leave
    uid: int = -1  # during one try of `reroute`: an end of a stretch of belt that is laid again
    open: bool = False  # ... and this belt gets its next one later
    mirror: bool = False  # a machine flipped left to right (moves its openings for fluids)
    splitter: dict[str, Any] | None = None  # priorities and filter of a splitter, for the simulator
    kept: bool = False  # wired or switched by a signal: it is never exchanged for another belt
    links: tuple[tuple[str, int, str], ...] = ()  # its wires, see `signals`
    needs_power: bool = False  # a thing without a role of its own that wants electricity
    module_list: list[tuple[str, QualityTier, int]] | None = None  # modules with their own quality
    level: int = 0  # of a pole of better quality, for its reach


@dataclass
class Port:
    x: int
    y: int
    way: int  # direction of flow, 0 to 3
    kind: str  # item or fluid
    lanes: list[str]  # what lies on the left and the right lane; a fluid has one name
    how: str = "auto"
    want: list[str] = field(default_factory=list)


@dataclass
class Own:
    bp: dict[str, Any]
    rival: Rival
    entities: list[OwnEntity]
    width: int
    height: int
    cfg: StudioConfig
    entries: list[Port] = field(default_factory=list)
    exits: list[Port] = field(default_factory=list)
    notes: list[dict[str, Any]] = field(default_factory=list)
    products: list[str] = field(default_factory=list)  # everything that leaves; `rival.product`, the main one, is first
    before: dict[str, float] = field(default_factory=dict)  # product -> what it gives as the player made it (`ask`)
    feed_quality: str = "normal"  # of the things that come in: the recipes of the machines are set to it
    any_quality: bool = False  # something in it is of better quality: the game counts every quality of the products
    chosen: bool = False  # the player said which product is the main one
    warmup: int = WARMUP  # ticks before counting starts
    fixed: dict[Tile, list[str]] = field(default_factory=dict)  # start of a belt -> its two lanes, as the player says
    free: set[int] = field(default_factory=set)  # things no pole reaches: counted as if they had power
    nets: list[set[int]] = field(default_factory=list)  # poles joined by wires, as the player made them (`powered`)
    chests: dict[int, chests.Chest] = field(default_factory=dict)  # place in the blueprint -> what the chest does
    research: str = "space"  # "space" (matches rival_measure), "auto" (from blueprint belts/inserters), or a key in RESEARCH

    @property
    def area(self) -> int:
        return self.width * self.height


# -- reading --
# What a blueprint string that was changed by hand or cut apart raises somewhere in the reading
BROKEN = (KeyError, TypeError, ValueError, AttributeError, IndexError, OverflowError, RecursionError)


@contextmanager
def _reading() -> Iterator[None]:
    """A string the program cannot make sense of is refused in plain words, not with the error of Python."""
    try:
        yield
    except Refused:
        raise
    except BROKEN as exc:
        raise Refused("broken") from exc


def choices(text: str) -> list[tuple[str, dict[str, Any]]]:
    """Every blueprint in the string with its name; a book has many."""
    try:
        data = decode(text)
    except Exception as exc:
        raise Refused("not_a_blueprint") from exc
    with _reading():
        found = [(name, bp) for name, bp in blueprints(data) if bp.get("entities")]
    if not found:
        raise Refused("empty")
    return found


def read(text: str, number: int = 0, product: str = "", answers: dict[str, str] | None = None, entries: dict[str, list[str]] | None = None,
         research: str = "space") -> Own:
    """`product`: the one to treat as the main one, when the blueprint makes several."""
    found = choices(text)
    if not 0 <= number < len(found):
        raise Refused("empty")
    packs = [n for v in (entries or {}).values() for n in v if n in own_machines.PACKS]
    with _reading():
        own = read_one(found[number][1], found[number][0], product, answers, packs)
        own.chosen = bool(product)
        own.research = research
        if entries:
            own.fixed = {(int(k.split(",")[0]), int(k.split(",")[1])): [*v, "", ""][:2] for k, v in entries.items()}
        own.entries, own.exits = ports(own)
        _mark(own)
    return own


def _products(rival: Rival) -> list[str]:
    """What is made and not used inside, the one with the most machines behind it first."""
    results, ingredients = own_machines.results, own_machines.ingredients
    made = {n for r in rival.recipes for n, _, _ in results(r)}
    used = {n for r in rival.recipes for n, _, _ in ingredients(r)}
    finals = [n for n in made - used if not _is_fluid(n)] or list(made - used)

    def work(name: str) -> int:
        need, done = [name], set()
        while need:
            item = need.pop()
            for r in rival.recipes:
                if r not in done and any(n == item for n, _, _ in results(r)):
                    done.add(r)
                    need += [n for n, _, _ in ingredients(r)]
        return sum(rival.recipes[r] for r in done)

    by_product = {n for n in finals if not any(results(r)[:1] and results(r)[0][0] == n for r in rival.recipes)}
    return sorted(finals, key=lambda n: (n in by_product, -work(n), n))


def _refuse(bp: dict[str, Any], names: Counter[str]) -> None:
    trains = [n for n in names if "rail" in n or "wagon" in n or n in ("locomotive", "train-stop")]
    if trains:
        raise Refused("trains")
    # a pump that a condition or the robot network switches: what it lets through cannot be known
    if any(e["name"] == "pump" and e.get("control_behavior") for e in bp["entities"]):
        raise Refused("signals")
    known = set(MACHINES) | set(BURNERS) | set(READ_ONLY) | set(POLES) | set(SPEED) | KNOWN_ARMS | SIGNS | SCENERY | signals.STANDS | signals.SIGNALS | {"pipe", "pipe-to-ground", "pump", "storage-tank", "beacon", chests.ROBOPORT} | chests.ALL
    if odd := sorted(n for n in names if n not in known or n in NEEDS_MORE - chests.LOGISTIC - {chests.ROBOPORT} - own_machines.LABS - {SILO}):
        raise Refused("unknown_things", names=odd[:3])


LEVELS = {"normal": 0, "uncommon": 1, "rare": 2, "epic": 3, "legendary": 5}


def _unknown_items(entities: list[dict[str, Any]]) -> list[str]:
    """Items that filters name and the game does not have (mods). The game leaves out the whole splitter, arm or chest
    with such a filter (measured in 2.1), so nothing that is counted with it would be true."""
    from draftsman.data import items

    named = []
    for e in entities:
        if not str(e.get("name")).endswith(("inserter", "splitter", "chest")):  # a pump names a fluid
            continue
        asked = e.get("request_filters") or []
        if isinstance(asked, dict):
            asked = [f for section in asked.get("sections") or [] for f in section.get("filters") or []]
        for f in [e.get("filter"), *(e.get("filters") or []), *asked]:
            if isinstance(f, dict) and f.get("type", "item") != "item":
                continue
            name = f.get("name") if isinstance(f, dict) else f
            if name and name not in items.raw:
                named.append(name)
    return sorted(set(named))


def _module_list(e: dict[str, Any]) -> list[tuple[str, QualityTier, int]]:
    """Modules of one entity with their quality (1.1 wrote {name: count}, all normal)."""
    items = e.get("items")
    if not isinstance(items, list):
        return [(n, QualityTier.NORMAL, c) for n, c in _modules(e).items()]
    out, left = [], slots_of(e.get("name", ""))
    for plan in items:
        which = plan.get("id") or {}
        if "module" in which.get("name", ""):
            count = sum(int(stack.get("count", 1)) for stack in (plan.get("items") or {}).get("in_inventory") or [{}])
            if left is not None:
                count = min(max(count, 0), left)
                left -= count
            if count:
                out.append((which["name"], QualityTier(which.get("quality", "normal")), count))
    return out


def _quality(bp: dict[str, Any]) -> str:
    """The quality the recipes are set to. Several in one blueprint would need belts fed with several: refused. So are
    quality modules in a machine whose product another machine takes: the better pieces stay on the belt or in the
    machine for good, which the count does not see."""
    machines = [e for e in bp["entities"] if own_machines.is_recipe(e.get("recipe"))]
    set_to = {e.get("recipe_quality", "normal") for e in machines}
    if len(set_to) > 1 or set_to - set(LEVELS):
        raise Refused("quality")
    used = {n for e in machines for n, _, k in get_recipe(e["recipe"]).ingredients if k == "item"}
    for e in machines:
        if any(name.startswith("quality-module") for name, _, _ in _module_list(e)) and any(n in used for n, _, _ in get_recipe(e["recipe"]).results):
            raise Refused("quality")
    return set_to.pop() if set_to else "normal"


def _bent(e: dict[str, Any], name: str, d: int) -> bool:
    """An arm set (by a mod or a script) to take from or give to another tile than usual."""
    reach = 2 if name == "long-handed-inserter" else 1
    dx, dy = STEP[d // 4]
    for key, way in (("pickup_position", reach), ("drop_position", -reach)):
        at = e.get(key)
        if at is None:
            continue
        x, y = (at["x"], at["y"]) if isinstance(at, dict) else at
        if (round(x), round(y)) != (dx * way, dy * way):
            return True
    return False


def _smelted(bp: dict[str, Any], old: bool) -> tuple[dict[int, str], str]:
    """What every furnace makes, which a blueprint does not say: number of the entity -> recipe. Worked out from what
    its arms take from and give to; with nothing to go by it is iron, and the second value says so (the item taken)."""
    from bp_studio.rivals import _size as size

    raw = bp["entities"]
    names = [_name(e, old) for e in raw]
    furnaces = [i for i, n in enumerate(names) if n in FURNACES]
    if not furnaces:
        return {}, ""
    x0, y0, _, _ = bounds(bp)
    at: dict[Tile, int] = {}
    es = []
    for i, e in enumerate(raw):
        d = int(e.get("direction") or 0) * (2 if old else 1)
        w, h = size(names[i], d)
        x, y = round(e["position"]["x"] - w / 2 - x0), round(e["position"]["y"] - h / 2 - y0)
        es.append(OwnEntity(name=names[i], x=x, y=y, width=int(w), height=int(h), direction=Direction21(d % 16),
                            io_type=(e.get("type") or "input") if names[i] in UNDERGROUND_SPAN else None))
        at.update(dict.fromkeys(tiles_of(es[-1]), i))
    nxt, _ = _chain(es)
    root = {i: i for i in nxt}

    def find(i: int) -> int:
        while root[i] != i:
            i = root[i]
        return i

    for i, js in nxt.items():
        for j in js:
            root[find(i)] = find(j)
    node = lambda i: ("belt", find(i)) if i in root else ("thing", i)  # one stretch of belt carries the same
    gives: dict[object, set[object]] = defaultdict(set)  # who hands things to whom
    takes: dict[object, set[object]] = defaultdict(set)
    picked: dict[int, list[str]] = defaultdict(list)  # furnace -> what the filters of its arms let in
    for i, e in enumerate(es):
        if e.name not in KNOWN_ARMS:
            continue
        reach = 2 if e.name == "long-handed-inserter" else 1
        dx, dy = STEP[e.direction.value // 4]
        a, b = at.get((e.x + dx * reach, e.y + dy * reach)), at.get((e.x - dx * reach, e.y - dy * reach))
        if a is not None and b is not None:
            gives[node(a)].add(node(b))
            takes[node(b)].add(node(a))
            if names[b] in FURNACES and raw[i].get("filter_mode") != "blacklist":
                picked[b] += [f["name"] for f in raw[i].get("filters") or [] if isinstance(f, dict) and f.get("name")]
    smelt = {r: RECIPES[r] for r in ("iron-plate", "copper-plate", "steel-plate", "stone-brick")}
    made_from = {r.ingredients[0][0]: n for n, r in smelt.items()}

    def walk(start: object, ways: dict[object, set[object]]) -> list[int]:
        """Things reached over belts and arms, the nearest first; not past a machine."""
        seen, queue, out = {start}, [start], []
        while queue:
            for n in sorted(ways.get(queue.pop(0), ()), key=str):
                if n not in seen:
                    seen.add(n)
                    if n[0] == "thing" and (raw[n[1]].get("recipe") or names[n[1]] in FURNACES):
                        out.append(n[1])
                    else:
                        queue.append(n)
                        if n[0] == "thing":
                            out.append(n[1])
        return out

    signed: dict[object, list[str]] = defaultdict(list)  # belt -> what a sign beside it names
    for i, e in enumerate(es):
        if e.name in SIGNS:
            control = raw[i].get("control_behavior") or {}
            found = list(control.get("filters") or [])
            for section in (control.get("sections") or {}).get("sections") or []:
                found += section.get("filters") or []
            for f in found:
                name = (f.get("signal") or {}).get("name") or f.get("name")
                for dx, dy in STEP:
                    if name and (j := at.get((e.x + dx, e.y + dy))) is not None and j in root:
                        signed[node(j)].append(name)
    got: dict[int, str] = {}
    before = {i: walk(("thing", i), takes) for i in furnaces}
    after = {i: walk(("thing", i), gives) for i in furnaces}
    for i in furnaces:
        # what the machines and signs around want says most
        fed = [j for j in before[i] if names[j] in FURNACES and j != i]
        wanted = [n for j in after[i] if raw[j].get("recipe") in RECIPES for n, _, k in get_recipe(raw[j]["recipe"]).ingredients if k == "item" and n in smelt]
        said = []
        seen, queue = set(), [("thing", i)]
        while queue:
            for n in takes.get(queue.pop(), ()):
                if n not in seen:
                    seen.add(n)
                    said += signed.get(n, [])
                    if n[0] == "belt":
                        queue.append(n)
        from_signs = [made_from[n] for n in said if n in made_from]
        came = [n for j in before[i] if raw[j].get("recipe") in RECIPES for n, _, _ in get_recipe(raw[j]["recipe"]).results]
        if only := [made_from[n] for n in picked[i] if n in made_from]:
            got[i] = only[0]
        elif wanted:
            got[i] = Counter(wanted).most_common(1)[0][0]
        elif from_signs:
            got[i] = from_signs[0]
        elif any(n in made_from for n in came):
            got[i] = next(made_from[n] for n in came if n in made_from)
        if fed and not (i in got and got[i] == "steel-plate"):
            # a furnace behind a furnace: plates become steel
            got[i] = "steel-plate"
    for i in furnaces:
        for j in before[i]:
            if names[j] in FURNACES and j != i and got.get(i) == "steel-plate":
                got[j] = "iron-plate"
    # furnaces that share a belt do the same
    shared: dict[object, list[int]] = defaultdict(list)
    for i in furnaces:
        for n in takes.get(("thing", i), ()):
            shared[n].append(i)
    for group in shared.values():
        known = Counter(got[i] for i in group if i in got)
        if known:
            for i in group:
                got.setdefault(i, known.most_common(1)[0][0])
    open_ = [i for i in furnaces if i not in got and takes.get(("thing", i))]
    for i in open_:
        got[i] = "iron-plate"
    return {i: got[i] for i in got}, "iron-ore" if open_ else ""


def read_one(bp: dict[str, Any], label: str = "", product: str = "", answers: dict[str, str] | None = None, packs: list[str] | None = None) -> Own:
    """`packs`: the science packs the labs use, when the player has said it."""
    if any(e.get("recipe") in OLD_RECIPES for e in bp["entities"]):
        # written back with today's names: the game drops a machine whose recipe it does not know
        bp = {**bp, "entities": [{**e, "recipe": OLD_RECIPES[e["recipe"]]} if e.get("recipe") in OLD_RECIPES else e for e in bp["entities"]]}
    old = int(bp.get("version") or 0) < (2 << 48)
    raw = bp["entities"]
    names = Counter(_name(e, old) for e in raw)
    if len(raw) > MOST:
        raise Refused("too_big", most=MOST)
    _refuse(bp, names)
    # asked only when the rest can be handled
    ask = own_params.asked(bp)
    if any((answers or {}).get(a["id"]) not in a["options"] for a in ask):
        raise Refused("parameters", ask=ask)
    bp = own_params.fill(bp, answers or {})
    now = today(bp)
    smelted, guessed = _smelted(now, old)
    assigned, scrap, mixed = _read_only(now, old, packs or own_machines.PACKS)
    if mixed:
        raise Refused(mixed)
    smelted |= assigned
    smelted |= own_machines.silo_recipes(now["entities"])
    whole = now
    if smelted:  # read as if the blueprint said it; what is written back stays the player's own
        whole = {**now, "entities": [{**e, "recipe": smelted[i]} if i in smelted else e for i, e in enumerate(now["entities"])]}
    raw = now["entities"]
    if unknown := _unknown_items(raw):
        raise Refused("unknown_things", names=unknown)
    rival = analyse(whole, label)
    if any(names[n] for n in BURNERS):
        rival.inputs = sorted({*rival.inputs, "coal"})
    if rival.problem.startswith("unknown recipe"):
        raise Refused("unknown_recipe", name=rival.problem.removeprefix("unknown recipe "))
    if not rival.recipes:
        raise Refused("no_machines")
    feed_quality = _quality(whole)
    products = _products(rival)
    # Kovarex is counted: the note "loop_start" says what goes in by hand. Other loops start with a fluid, not counted yet
    if any(r != "kovarex-enrichment-process" and r in RECIPES and loop_items(RECIPES[r]) for r in rival.recipes):
        raise Refused("feeds_itself")
    if not products:  # everything that is made is used again inside
        raise Refused("many_products")
    if product in products:
        products = [product, *(n for n in products if n != product)]
    rival.product = products[0]
    recipe = _main_recipe(rival)
    wires, kept, switched, set_by_signal = signals.read(bp, [_name(e, old) for e in raw], old, KNOWN_ARMS, set(SPEED), set(MACHINES) | set(READ_ONLY))
    if set_by_signal:
        raise Refused("signals")
    left, top, _, _ = bounds(bp)
    # things that stand and that an arm gives to or takes from stay with the arm
    reached = {(round(e["position"]["x"] - 0.5 + dx * way), round(e["position"]["y"] - 0.5 + dy * way))
               for e in raw if e["name"].endswith("inserter") for dx, dy in [STEP[int(e.get("direction") or 0) * (2 if old else 1) // 4 % 4]] for way in (-2, -1, 1, 2)}
    out: list[OwnEntity] = []
    notes: list[dict[str, Any]] = []
    for i, e in enumerate(raw):
        name = _name(e, old)
        d = int(e.get("direction") or 0) * (2 if old else 1)
        if d % 4:
            raise Refused("unknown_things", names=[name])
        w, h = _size(name, d)
        x, y = e["position"]["x"] - w / 2 - left, e["position"]["y"] - h / 2 - top
        if abs(x - round(x)) > 0.01 or abs(y - round(y)) > 0.01:
            raise Refused("off_grid")
        furnace = name in FURNACES
        machine = name in MACHINES or name in READ_ONLY
        recipe_of = smelted.get(i) if furnace or name == SILO or name in READ_ONLY and name != "crusher" else e.get("recipe") if machine else None
        if (machine or furnace) and not recipe_of:
            notes.append({"code": "idle_machine", "args": {"x": round(x), "y": round(y)}})
        role = (
            "primary" if machine or name in BURNERS else "inserter" if name in KNOWN_ARMS else "in_belt" if name in SPEED else "pole" if name in POLES
            else "beacon" if name == "beacon" else "pipe" if name in ("pipe", "pipe-to-ground") else "tank" if name == "storage-tank" else "pump" if name == "pump" else "signpost" if name in SIGNS
            else "chest" if name in chests.ALL else "roboport" if name == chests.ROBOPORT else "scenery"
        )
        if name in signals.STANDS and any((int(e["position"]["x"] - w / 2) + a, int(e["position"]["y"] - h / 2) + b) in reached for a in range(int(w)) for b in range(int(h))):
            role = "stands"
        if name in KNOWN_ARMS and _bent(e, name, d):
            raise Refused("custom_arms")
        filters = [f["name"] for f in e.get("filters") or [] if isinstance(f, dict) and f.get("name")] if name in KNOWN_ARMS else []
        if name == "pump" and (only := e.get("fluid_filter") or e.get("filter")):
            filters = [only["name"] if isinstance(only, dict) else only]
        if name in KNOWN_ARMS and e.get("filter_mode") == "blacklist" and filters:  # everything else that is about; what is written back stays the player's own
            barred = {f["name"] for f in e["filters"] if isinstance(f, dict) and f.get("name") and f.get("quality", "normal") == feed_quality}
            about = {n for r in rival.recipes for part in (get_recipe(r).ingredients, get_recipe(r).results) for n, _, k in part if k == "item"} | {"coal"}
            filters = sorted(about - barred) if barred else []
        out.append(OwnEntity(
            name=name, x=round(x), y=round(y), width=int(w), height=int(h), direction=Direction21(d % 16), recipe=recipe_of,
            modules=dict(_modules(e)) if machine or name == "beacon" else {}, io_type=(e.get("type") or "input") if name in UNDERGROUND_SPAN else None,  # the game leaves "input" out
            role=role, filters=filters, source=i, mirror=machine and bool(e.get("mirror")),
            splitter={k: e[k] for k in ("input_priority", "output_priority", "filter") if k in e} if name in SPLITTERS else None,
            kept=i in kept, links=tuple(wires.get(i, ())), needs_power=role in ("scenery", "signpost", "stands") and signals.needs_power(name),
            quality=QualityTier(e.get("quality", "normal")), level=LEVELS[e.get("quality", "normal")] if name in POLES else 0,
            module_list=_module_list(e) if machine or name == "beacon" else None,
        ))
    if len({t for e in out for t in tiles_of(e)}) != sum(e.width * e.height for e in out):
        raise Refused("overlap")
    if guessed:
        notes.append({"code": "furnace_guess", "args": {"name": guessed}})
    if bp.get("tiles"):
        notes.append({"code": "tiles", "args": {}})
    if switched:
        notes.append({"code": "signals_ignored", "args": {"count": switched}})
    if scrap:
        notes.append({"code": "recycler_guess", "args": {"name": "scrap"}})
    own = Own(bp, rival, out, max(e.x2 for e in out), max(e.y2 for e in out), _config(out, recipe), notes=notes, products=products,
              feed_quality=feed_quality)
    own.any_quality = feed_quality != "normal" or any(
        e.quality != QualityTier.NORMAL or any(q != QualityTier.NORMAL or n.startswith("quality-module") for n, q, _ in e.module_list or []) for e in out
    )
    if packs is None or not packs:  # nothing says which packs the labs use: two on every belt that reaches them
        if any(e.name in own_machines.LABS for e in out):
            said = _said_packs(own)
            if not said:
                count = max(2, min(len(own_machines.PACKS), 2 * sum(bool(set(order) & set(own_machines.PACKS)) for _, order, _ in _starts(own))))
                said, guess = list(own_machines.PACKS[:count]), True
            else:
                guess = False
            found = read_one(bp, label, product, answers, said)
            if guess:
                found.notes.append({"code": "lab_packs_guess", "args": {"names": said}})
            return found
    for recipe_name in rival.recipes:
        if stock := own_machines.start_stock(recipe_name):
            for name, k in stock.items():
                notes.append({"code": "loop_start", "args": {"name": name, "count": k * rival.recipes[recipe_name]}})
    nxt, at = _chain(out)
    own.chests, codes = chests.classify(raw, out, nxt, at, list(rival.recipes), rival.product)
    if feed_quality != "normal" and any(c.holds for c in own.chests.values()):  # what robots bring is counted as normal
        raise Refused("quality")
    notes.extend({"code": c, "args": {}} for c in sorted(codes))
    # a chest that no arm touches stands there like a lamp
    idle = {t for e in out if e.role == "inserter" for t in chests.arm_ends(e)}
    own.entities = out = [e.model_copy(update={"role": "scenery"}) if e.role == "chest" and (e.x, e.y) not in idle else e for e in out]
    own.entries, own.exits = ports(own)
    _mark(own)
    for p in own.entries:
        if p.how == "inside":
            notes.append({"code": "fluid_inside", "args": {"name": p.lanes[0], "x": p.x, "y": p.y}})
    lit = powered(own, own.entities)
    if dark := sum(1 for e in own.entities if e.role in ("primary", "inserter", "beacon", "roboport", "pump") and id(e) not in lit and e.name not in BURNERS):
        notes.append({"code": "dark", "args": {"count": dark}})
    if not any(e.name in POLES for e in own.entities):
        notes.append({"code": "no_poles", "args": {}})
    elif bare := sum(1 for e in own.entities if e.role in ("primary", "inserter", "beacon", "roboport", "pump") and e.source in own.free and e.name not in BURNERS):
        notes.append({"code": "no_pole_near", "args": {"count": bare}})
    if len(own.nets) > 1:
        notes.append({"code": "pole_groups", "args": {"count": len(own.nets)}})
    if cold := heat.cold_note(own.rival.recipes, own.entities):
        notes.append(cold)
    return own


def _read_only(bp: dict[str, Any], old: bool, packs: Any) -> tuple[dict[int, str], bool, str]:
    """`own_machines.assign` for a blueprint as it was written."""
    names = [_name(e, old) for e in bp["entities"]]
    if not any(n in own_machines.LABS or n == own_machines.RECYCLER for n in names):
        return {}, False, ""
    x0, y0, _, _ = bounds(bp)
    es = []
    for name, e in zip(names, bp["entities"]):
        d = int(e.get("direction") or 0) * (2 if old else 1)
        w, h = _size(name, d)
        es.append(OwnEntity(name=name, x=round(e["position"]["x"] - w / 2 - x0), y=round(e["position"]["y"] - h / 2 - y0), width=int(w), height=int(h),
                            direction=Direction21(d % 16), io_type=e.get("type") if name in UNDERGROUND_SPAN else None))
    return own_machines.assign(bp["entities"], es, _chain(es)[0], packs)


def _said_packs(own: Own) -> list[str]:
    """The packs that signs, filters of arms, chests or machines inside name."""
    said = {n for r in own.rival.recipes for n, _, _ in own_machines.results(r)}
    said |= {n for names in _signs(own).values() for n in names}
    said |= {n for e in own.entities if e.role == "inserter" for n in e.filters}
    for e in own.bp["entities"]:
        asked = e.get("request_filters")
        for section in asked.get("sections") or [] if isinstance(asked, dict) else [{"filters": asked or []}]:
            said |= {f.get("name") for f in section.get("filters") or []}
    return [n for n in own_machines.PACKS if n in said]


def _name(e: dict[str, Any], old: bool) -> str:
    """The name of today."""
    return chests.RENAMED.get(e["name"]) or (RENAMED.get(e["name"], e["name"]) if old else e["name"])


def _config(entities: list[OwnEntity], recipe: str) -> StudioConfig:
    belts = [b.belt_name for b in TIERS if any(e.name in (b.belt_name, b.underground_name, b.splitter_name) for e in entities)]
    arms = [a for a in ("inserter", "fast-inserter", "bulk-inserter", "stack-inserter") if any(e.name == a for e in entities)]
    return StudioConfig(
        target_recipe=recipe,
        **({"belt_tier": belts[-1]} if belts else {}),
        **({"inserter_tier": arms[-1]} if arms else {}),
    )


# -- where things come in and leave --
def _chain(entities: list[OwnEntity]) -> tuple[dict[int, list[int]], dict[Tile, int]]:
    """Belt -> the belts it hands its things to."""
    at = {t: i for i, e in enumerate(entities) for t in tiles_of(e)}
    nxt: dict[int, list[int]] = {}
    for i, e in enumerate(entities):
        if e.name not in SPEED:
            continue
        d = e.direction.value // 4
        dx, dy = STEP[d]
        if e.name in UNDERGROUND_SPAN and e.io_type == "input":
            nxt[i] = []
            for k in range(1, UNDERGROUND_SPAN[e.name] + 1):
                j = at.get((e.x + dx * k, e.y + dy * k))
                if j is not None and entities[j].name == e.name and entities[j].direction == e.direction:
                    if entities[j].io_type == "output":
                        nxt[i] = [j]
                    break
            continue
        ahead = []
        for x, y in tiles_of(e):
            j = at.get((x + dx, y + dy))
            if j is None or j == i or entities[j].name not in SPEED:
                continue
            o = entities[j].direction.value // 4
            if o == (d + 2) % 4 or (entities[j].name in SPLITTERS and o != d) or (entities[j].name in UNDERGROUND_SPAN and entities[j].io_type == "output" and o == d):
                continue
            ahead.append(j)
        nxt[i] = list(dict.fromkeys(ahead))
    return nxt, at


def _open_way(own: Own, at: dict[Tile, int], x: int, y: int, dx: int, dy: int) -> bool:
    """Is there nothing but signs from this tile to the edge? A tunnel exit comes from under what stands there, and an
    arm that takes from outside the blueprint (a wagon, a chest that is not in it) also brings things in."""
    start = own.entities[at[x, y]]
    under = UNDERGROUND_SPAN[start.name] if start.name in UNDERGROUND_SPAN and start.io_type == "output" else 0
    while True:
        x, y, under = x + dx, y + dy, under - 1
        if not (0 <= x < own.width and 0 <= y < own.height):
            return True
        if (x, y) in at and own.entities[at[x, y]].name not in SIGNS and under < 0:
            e = own.entities[at[x, y]]
            if e.role != "inserter":
                return False
            (fx, fy), to = chests.arm_ends(e)
            return to == (start.x, start.y) and (fx, fy) not in at and not (0 <= fx < own.width and 0 <= fy < own.height)


def _signs(own: Own) -> dict[int, list[str]]:
    """What the signs of the player say (constant combinators and display panels)."""
    out = {}
    for i, e in enumerate(own.entities):
        if e.name not in SIGNS:
            continue
        raw = own.bp["entities"][e.source]
        control = raw.get("control_behavior") or {}
        found = [f for f in control.get("filters") or []]
        for section in (control.get("sections") or {}).get("sections") or []:
            found += section.get("filters") or []
        names = [(f.get("signal") or {}).get("name") or f.get("name") for f in found] + [(raw.get("icon") or {}).get("name")]
        out[i] = [n for n in names if n]
    return out


def _beyond(es: list[OwnEntity], at: dict[Tile, int], i: int, seen: frozenset[int] = frozenset()) -> list[int]:
    """This thing, or for a chest what arms put to that they take out of it."""
    if es[i].name not in chests.ALL:
        return [i]
    out = []
    for e in es:
        if e.role == "inserter":
            a, b = (at.get(t) for t in chests.arm_ends(e))
            if a == i and b is not None and b not in seen:
                out += _beyond(es, at, b, seen | {i})
    return out


def _starts(own: Own, reach: dict[Tile, set[tuple[int, str]]] | None = None) -> list[tuple[Port, list[str], bool]]:
    """Every belt that could be fed from outside, with the items that are wanted along it (also past arms that move
    things from one belt to another) and whether something inside puts items on it before anything takes them. `reach` is filled with start -> (machine, item)."""
    es = own.entities
    nxt, at = _chain(es)
    fed = {j for js in nxt.values() for j in js}
    outside = {n for n in own.rival.inputs if not _is_fluid(n)}
    users: dict[int, list[tuple[int, list[str]]]] = defaultdict(list)  # belt -> machines that arms feed from it, and the filters of the arm
    onward: dict[int, list[int]] = defaultdict(list)  # belt -> belts that arms move its things to
    dropped: set[int] = set()  # belts that a machine puts things on
    for e in es:
        if e.role != "inserter":
            continue
        a, b = (at.get(t) for t in chests.arm_ends(e))
        if a is not None and es[a].name in SPEED and b is not None:
            for k in _beyond(es, at, b):  # past a chest, to what arms take from it to
                if es[k].recipe:
                    users[a].append((k, e.filters))
                elif es[k].name in SPEED:
                    onward[a].append(k)
        if b is not None and es[b].name in SPEED and a is not None and (es[a].recipe or es[a].name in chests.ALL):
            dropped.add(b)
    dropped |= {j for _, t in own_machines.spouts(es) if (j := at.get(t)) is not None and es[j].name in SPEED}
    out = []
    for i in nxt:
        e = es[i]
        if i in fed:
            continue
        d = e.direction.value // 4
        ways = [d] + ([(d + 1) % 4, (d + 3) % 4] if e.name in {b.belt_name for b in TIERS} else [])
        if not any(_open_way(own, at, x, y, -STEP[w][0], -STEP[w][1]) for w in ways for x, y in tiles_of(e)):
            continue
        want: Counter[str] = Counter()
        seen, queue, taken, inner = {i}, [i], False, False
        while queue:
            k = queue.pop(0)
            inner = inner or k in dropped and not taken
            for u, only in users[k]:
                m = es[u]
                taken = True
                if reach is not None:
                    reach.setdefault((e.x, e.y), set()).update((u, n) for n, _, kind in get_recipe(m.recipe or "").ingredients if kind == "item" and n in outside and (not only or n in only))
                want.update(n for n, _, kind in get_recipe(m.recipe or "").ingredients if kind == "item" and n in outside)
                if m.name in BURNERS:
                    want["coal"] += 1
            for j in nxt[k] + onward[k]:
                if j not in seen:
                    seen.add(j)
                    queue.append(j)
        if want:
            order = [n for n, _ in sorted(want.items(), key=lambda w: (-w[1], w[0]))]
            out.append((Port(e.x, e.y, d, "item", ["", ""], "auto", [f"{n}:{want[n]}" for n in order]), order, inner))
    return out


def ports(own: Own) -> tuple[list[Port], list[Port]]:
    es = own.entities
    nxt, at = _chain(es)
    outside = {n for n in own.rival.inputs if not _is_fluid(n)}
    signs = _signs(own)
    entries, exits = [], []
    for p, order, inner in _starts(own):
        e = es[at[p.x, p.y]]
        if (p.x, p.y) in own.fixed:
            if any(own.fixed[p.x, p.y]):
                entries.append(Port(p.x, p.y, p.way, "item", own.fixed[p.x, p.y], "player", p.want))
            continue
        if e.name in UNDERGROUND_SPAN and e.io_type == "output":
            continue  # a tunnel without its entrance: only tried when the machines wait (`_feed_them`)
        # A sign says what comes in when it lies along a side of the first tile; one that only touches a corner is
        # about the belt next to it. A second sign behind the first one names the other lane
        near: list[int] = []
        for x, y in tiles_of(e):
            for a, b in STEP:
                k = 1
                while (s := at.get((x + a * k, y + b * k))) in signs:
                    near.append(s)
                    k += 1
        said = list(dict.fromkeys(n for s in near for n in signs[s] if n in outside))[:2]
        if not said and inner:
            continue
        lanes = [said[0], said[-1]] if said else [order[0], order[1] if len(order) > 1 else order[0]]
        entries.append(Port(p.x, p.y, p.way, "item", lanes, "sign" if said else "auto", p.want))
    dropped: dict[int, set[str]] = defaultdict(set)
    for i, tile in own_machines.spouts(es):
        if (j := at.get(tile)) is not None and es[j].name in SPEED:
            dropped[j] |= {n for n, _, k in own_machines.results(es[i].recipe) if k == "item"}
    for e in es:
        if e.role != "inserter":
            continue
        reach = 2 if e.name == "long-handed-inserter" else 1
        dx, dy = STEP[e.direction.value // 4]
        a, b = at.get((e.x + dx * reach, e.y + dy * reach)), at.get((e.x - dx * reach, e.y - dy * reach))
        if b is not None and es[b].name in SPEED:
            if a is not None and es[a].name in chests.ALL:  # what was put in comes out again, and what the chest holds
                c = own.chests[es[a].source]
                dropped[b] |= set(c.gets) | set(c.holds) | set(c.wants) or {""}
            else:
                dropped[b] |= {n for n, _, k in own_machines.results(es[a].recipe) if k == "item"} if a is not None and es[a].recipe else {""}
    # Whatever is made and not used inside leaves where its belt ends
    used = {n for r in own.rival.recipes for n, _, _ in own_machines.ingredients(r)}
    leaving: dict[int, set[str]] = defaultdict(set)
    for i, made in dropped.items():
        out = {n for n in made if n and n not in used}
        seen, queue = {i}, [i]
        while queue and out:
            k = queue.pop()
            leaving[k] |= out
            for j in nxt[k]:
                if j not in seen:
                    seen.add(j)
                    queue.append(j)
    # where an arm moves it into a chest, the belt does not let it out: it goes on from the chest
    boxed = set()
    for e in es:
        if e.role == "inserter":
            a, b = (at.get(t) for t in chests.arm_ends(e))
            if a is not None and b is not None and es[b].name in chests.ALL:
                boxed.add(a)
    for i, made in leaving.items():
        e = es[i]
        if i not in boxed and not nxt[i] and not (e.name in UNDERGROUND_SPAN and e.io_type == "input"):
            exits.append(Port(e.x, e.y, e.direction.value // 4, "item", sorted(made)))
    fluid_in, fluid_out = _fluid_ports(own)
    return entries + fluid_in, exits + fluid_out


def _fluid_ports(own: Own) -> tuple[list[Port], list[Port]]:
    """One end at the edge for every pipe system with a fluid from outside, or one that leaves."""
    es = own.entities
    pipes = {(e.x, e.y): e for e in es if e.name in ("pipe", "pipe-to-ground")}
    wide = [o for e in es if e.role in ("tank", "pump") for o in pipe_openings(e.name, e.x, e.y, e.direction.value)]
    if not pipes and not wide:
        return [], []
    made = {n for r in own.rival.recipes for n, _, k in own_machines.results(r) if k == "fluid"}
    used = {n for r in own.rival.recipes for n, _, k in own_machines.ingredients(r) if k == "fluid"}
    ends = []
    for (x, y), e in pipes.items():
        for d in range(4) if e.name == "pipe" else [e.direction.value // 4]:
            dx, dy = STEP[d]
            if not (0 <= x + dx < own.width and 0 <= y + dy < own.height):
                ends.append((x, y, d))
    for x, y, d in wide:
        dx, dy = STEP[d // 4]
        if not (0 <= x + dx < own.width and 0 <= y + dy < own.height):
            ends.append((x, y, d // 4))
    # `pipe_nets` tells which system each machine uses; an end belongs to the system that it marks as a source
    v = variant(own, _piped(own, es))
    try:
        found, uses = simulator.pipe_nets(v, [], [])
    except simulator.Unsupported as exc:
        raise _cannot(exc) from exc
    fluid_of: dict[int, tuple[str, str]] = {}
    for (_, side, name), nets in uses.items():
        for n in nets:
            if side == "input" and name in used - made:
                fluid_of[n] = ("in", name)
            elif side == "output" and name in made - used:
                fluid_of[n] = ("out", name)
    taken: set[int] = set()
    why: list[simulator.Unsupported] = []

    def system(x: int, y: int, side: str = "in") -> int | None:
        """The system of a tile; None also when fluid cannot go the way from there (a pump points the other way)."""
        end = [{"kind": "fluid", "x": x, "y": y}]
        try:
            nets, _ = simulator.pipe_nets(v, end if side == "in" else [], end if side == "out" else [])
        except simulator.Unsupported as exc:
            why.append(exc)
            return None
        return next((k for k in range(len(nets)) if nets[k]["source" if side == "in" else "sink"]), None)

    got: dict[str, list[Port]] = {"in": [], "out": []}
    for x, y, d in sorted(ends, key=lambda t: (t[1], t[0])):
        n = system(x, y)
        if n is None or n in taken or n not in fluid_of or (fluid_of[n][0] == "out" and system(x, y, "out") is None):
            continue
        taken.add(n)
        side, name = fluid_of[n]
        got[side].append(Port(x, y, (d + 2) % 4 if side == "in" else d, "fluid", [name]))
    # A system that a machine takes from and that does not reach the edge: the pipe ends somewhere inside, where the
    # player is meant to join it (from below the ground, or by hand)
    # ... and the same for one that machines pour into: a blueprint with several fluid products often ends them inside
    wanted = set(fluid_of) - taken
    if wanted:
        joined = {t: sum((t[0] + dx, t[1] + dy) in pipes for dx, dy in STEP) for t in pipes}
        for x, y in sorted(pipes, key=lambda t: (joined[t], min(t[0], t[1], own.width - 1 - t[0], own.height - 1 - t[1]), t[1], t[0])):
            n = system(x, y)
            if n in wanted:
                wanted.discard(n)
                side, name = fluid_of[n]
                taken.add(n)
                got[side].append(Port(x, y, 2, "fluid", [name], "inside"))
    # Said when a pump leaves a machine with no way at all to get one of its fluids
    if why and any(side == "input" and name in used - made and not set(nets) & taken for (_, side, name), nets in uses.items()):
        raise _cannot(why[0])
    return got["in"], got["out"]


def _mark(own: Own) -> None:
    where = {(p.x, p.y): s for s, ps in (("in", own.entries), ("out", own.exits)) for p in ps}
    own.entities = [e.model_copy(update={"port": where.get((e.x, e.y), "") if e.name in SPEED or e.role == "pipe" else
                                         next((where[t] for t in tiles_of(e) if t in where), "") if e.role in ("tank", "pump") else ""}) for e in own.entities]


def _piped(own: Own, entities: list[OwnEntity]) -> list[OwnEntity]:
    """What fluid can go through: a pump without power lets nothing pass."""
    if not any(e.role == "pump" for e in entities):
        return entities
    lit = powered(own, entities)
    return [e for e in entities if e.role != "pump" or id(e) in lit]


def _joined(own: Own, entities: list[OwnEntity]) -> frozenset | None:
    """Which openings of which machines share a system, to compare two layouts of the same things."""
    try:
        _, uses = simulator.pipe_nets(variant(own, _piped(own, entities)), [], [])
    except simulator.Unsupported:
        return None
    machines = [e.source for e in entities if e.recipe]
    systems: dict[int, set] = defaultdict(set)
    for (i, side, name), nets in uses.items():
        for n in nets:
            systems[n].add((machines[i], side, name))
    return frozenset(frozenset(s) for s in systems.values())


# -- what it makes --
def most_possible(own: Own) -> dict[str, tuple[int, float]]:
    """Recipe -> machines, and how much of its first product they make a second when nothing holds them back."""
    v = variant(own, own.entities)
    out: dict[str, tuple[int, float]] = {}
    for m, (speed, prod) in zip((e for e in v.entities if e.recipe), simulator.machine_effects(v)):
        r = get_recipe(m.recipe or "")
        n, had = out.get(m.recipe or "", (0, 0.0))
        rate = speed / r.energy_required * own_machines.results(m.recipe)[0][1] * (1 + prod)
        if m.name == SILO:  # its launches take time
            rate = silo_rate(rate, m.quality)
        out[m.recipe or ""] = n + 1, had + rate
    return out


def _main_recipe(rival: Rival) -> str:
    """The recipe the simulator counts `made` for: one that has the main product first, when there is one."""
    makes = [r for r in rival.recipes if any(n == rival.product for n, _, _ in own_machines.results(r))]
    return next((r for r in makes if own_machines.results(r)[0][0] == rival.product), makes[0])


def variant(own: Own, entities: list[OwnEntity]) -> BlueprintVariant:
    return BlueprintVariant(
        variant_id="own", path_name=own.rival.label, path_tagline="", strategy_tag="own|bare|own", entities=list(entities),
        tile_width=max(e.x2 for e in entities), tile_height=max(e.y2 for e in entities), occupied_tiles=sum(e.width * e.height for e in entities),
        items_per_sec=1.0, power_mw=0.0, beacons_avg=0.0, max_belt_load_pct=0.0,
    )


def _spec(own: Own, entities: list[OwnEntity], entries: list[Port], exits: list[Port], window: int = 0, warmup: int = 0,
          research: Research | None = None) -> dict[str, Any]:
    if not window:  # slow machines need a longer look: whole crafts are counted
        slow = max(get_recipe(e.recipe).energy_required / own_machines.machine_spec(e.name).crafting_speed for e in entities if e.recipe)
        window = max(WINDOW, min(28_800, int(slow * 60 * 20)))
        if any(e.name == SILO for e in entities):
            window = max(window, own_machines.SILO_WINDOW)
    wide = {(e.x, e.y): tiles_of(e) for e in entities if e.name in SPLITTERS}  # a splitter at the edge is two belts
    ins = [
        {"x": x, "y": y, "kind": p.kind, "name": n, **({"lane": k + 1} if p.kind == "item" and p.lanes[0] != p.lanes[-1] else {})}
        for p in entries for x, y in wide.get((p.x, p.y), [(p.x, p.y)])
        for k, n in (enumerate(p.lanes) if p.lanes[0] != p.lanes[-1] else [(0, p.lanes[0])]) if n
    ]
    # as in the game (`rival_measure.waste`): the product and what nothing inside uses are taken away, the rest stays on the belt
    takes = sorted({*rival_measure.waste(own.rival), own.rival.product, WASTE})
    outs = [{"x": x, "y": y, "kind": p.kind, "name": n, "way": STEP[p.way], "takes": takes} for p in exits for n in p.lanes[:1] for x, y in wide.get((p.x, p.y), [(p.x, p.y)])]
    lit = powered(own, entities)
    res = research or (research_of(own.cfg) if own.research == "auto" else RESEARCH.get(own.research, RESEARCH["space"]))
    # a beacon without power gives nothing
    spec = simulator.spec_of(variant(own, [e for e in _piped(own, entities) if e.name != "beacon" or id(e) in lit]), own.cfg, res, warmup or own.warmup, window, ports=(ins, outs))
    limits = [own.bp["entities"][e.source].get("override_stack_size") for e in entities if e.role == "inserter"]
    for arm, most in zip(spec["arms"], limits):
        if isinstance(most, (int, float)) and most >= 1:  # anything else is no limit
            arm["hand"] = min(arm["hand"], int(most))
    # Without power a machine stands and an arm hangs still
    spec["arms"] = [arm for arm, e in zip(spec["arms"], (e for e in entities if e.role == "inserter")) if id(e) in lit]
    for m, e in zip(spec["machines"], (e for e in entities if e.recipe)):
        if id(e) not in lit:
            if e.name not in BURNERS:
                m["speed"] = 1e-6
    own_machines.extend(spec, entities, lit, own.rival.product, 1 + res.belt_stack)
    spec["trace"] = True
    spec["recipes"] = [e.recipe for e in entities if e.recipe]
    docks = chests.docks(entities)
    if own.chests or docks:
        spec["chests"] = [{"x": x, "y": y, "slots": 1, "away": True} for x, y in docks] + [
            {"x": e.x, "y": e.y, "slots": c.slots, "holds": list(c.holds.items()), "wants": list(c.wants.items()), "offers": c.offers, "away": c.away, "keep": c.keep}
            for e in entities if (c := own.chests.get(e.source))
        ]
        held = {n for c in own.chests.values() for n in [*c.holds, *c.wants, *c.offers, *c.keep, *c.out]} | {n for m in spec["machines"] for n, _ in m["needs"] + m["makes"]}
        spec["stacks"] = {**spec["stacks"], **{n: chests.stack_of(n) for n in held}}
    return spec


def powered(own: Own, entities: list[OwnEntity]) -> set[int]:
    """`id` of everything that has power. The player joins every group of poles to the rest of the factory, and a
    blueprint without a pole is put where there is power. A group that a change cut in two keeps one part."""
    return _power(own, entities)[0]


def power_at(own: Own, entities: list[OwnEntity]) -> list[Tile]:
    """A pole of every group that gets power, for the test in the game."""
    return _power(own, entities)[1]


def _is_on(own: Own, entities: list[OwnEntity], switch: OwnEntity) -> bool:
    """A power switch lets power through, or signals decide about it. A wire is written at one of its ends only, and
    copper wires are no signals."""
    return bool(own.bp["entities"][switch.source].get("switch_state", True)) or any(
        c not in signals.COPPER and switch.source in (e.source, other) for e in entities for c, other, _ in e.links)


def _power(own: Own, entities: list[OwnEntity]) -> tuple[set[int], list[Tile]]:
    poles = [i for i, e in enumerate(entities) if e.name in POLES]
    wires = pole_wires(list(entities))
    if any(e.name == signals.SWITCH for e in entities):  # the copper wires are the player's: through the switch too, unless it is off
        on = {i for i, e in enumerate(entities) if e.name == signals.SWITCH and _is_on(own, entities, e)}
        poles += sorted(on)
        by = {e.source: i for i, e in enumerate(entities) if e.kept}
        wires = [(i, by[other]) for i, e in enumerate(entities) for c, other, _ in e.links if c in signals.COPPER and i in poles and by[other] in poles]
    elif own.bp.get("wires") and entities is own.entities:  # as the player wired them
        place = {int(e.get("entity_number") or 0): i for i, e in enumerate(own.bp["entities"])}
        wires = [(place[a], place[b]) for a, _, b, _ in own.bp["wires"] if a in place and b in place and place[a] in poles and place[b] in poles]
    elif entities is own.entities and any(e.get("neighbours") for e in own.bp["entities"]):  # 1.1 wrote them on the poles
        place = {int(e.get("entity_number") or 0): i for i, e in enumerate(own.bp["entities"])}
        wires = [(place[a], place[b]) for a in place for b in own.bp["entities"][place[a]].get("neighbours") or [] if b in place and place[a] in poles and place[b] in poles]
    group = {i: i for i in poles}

    def root(i: int) -> int:
        while group[i] != i:
            i = group[i]
        return i

    for a, b in wires:
        group[root(a)] = root(b)
    size = Counter(root(i) for i in poles)
    if not size:
        own.free = {e.source for e in entities if e.source >= 0} if entities is own.entities else own.free
        return {id(e) for e in entities}, []
    off = any(e.name == signals.SWITCH and not _is_on(own, entities, e) for e in entities)
    if off:  # what lies behind a switch that is off stays dark
        main = {size.most_common(1)[0][0]}
    elif entities is own.entities or not own.nets:
        main = set(size)
        if entities is own.entities:
            own.nets = [{entities[i].source for i in poles if root(i) == r} for r in sorted(size)]
    else:
        main = {found.most_common(1)[0][0] for net in own.nets if (found := Counter(root(i) for i in poles if entities[i].source in net))}
    areas, every = [], []
    for i in poles:
        if entities[i].name in POLES:
            q = entities[i]
            m = (pole_reach(q)[0] - q.width) // 2
            every.append((q.x - m, q.y - m, q.x2 + m, q.y2 + m))
            if root(i) in main:
                areas.append(every[-1])
    if entities is own.entities:
        own.free = {e.source for e in entities if e.source >= 0 and not any(e.x < x1 and e.x2 > x0 and e.y < y1 and e.y2 > y0 for x0, y0, x1, y1 in every)}
    first = {r: next(entities[i] for i in poles if root(i) == r and entities[i].name in POLES) for r in sorted(main) if any(root(i) == r and entities[i].name in POLES for i in poles)}
    return {id(e) for e in entities if e.source in own.free or any(e.x < x1 and e.x2 > x0 and e.y < y1 and e.y2 > y0 for x0, y0, x1, y1 in areas)}, [(e.x, e.y) for e in first.values()]


@dataclass
class Answer:
    rate: float
    most: float  # what the machines of the product could do
    stages: list[dict[str, Any]]
    limit: dict[str, Any]  # what holds it back, as a code
    needs: list[dict[str, Any]]  # what flows in at every entry
    report: dict[str, Any]
    products: list[dict[str, Any]] = field(default_factory=list)  # everything that leaves and how much, the main one first


def ask(own: Own, stop: Callable[[], bool] | None = None, threads: int = 8) -> Answer:
    """What the blueprint makes a second. Also settles what lies on the entry belts when the first guess starves machines."""
    if not own.entries and not _starts(own) and not any(c.holds for c in own.chests.values()):
        raise Refused("no_entry")
    labs = own_machines.SCIENCE in own.products  # what labs make stays in them
    if not own.exits and not labs and own.rival.product not in STAYS and not any(c.away for c in own.chests.values()) and not chests.docks(own.entities):
        raise Refused("no_exit")
    try:
        report = _tries([_spec(own, own.entities, own.entries, own.exits)], threads, stop)[0]
        most = _most_of(own)
        if searched := min(report["working"], default=1.0) < 0.8 or any(made_of(own, report, n) < most[n] * 0.95 for n in own.products):
            own.entries = _feed_them(own, most, threads, stop)
            _mark(own)
            report = _tries([_spec(own, own.entities, own.entries, own.exits)], threads, stop)[0]
        if report.get("error"):  # no way to load the belts that it can work out
            raise Refused("not_simulated", why=report["error"])
        report = _keep_exits_clear(own, _settle(own, report, threads, stop), threads, stop)
    except simulator.Unsupported as exc:
        raise _cannot(exc) from exc
    # When most Kovarex centrifuges wait for uranium-235, the count hangs on how big the first fill was, which a
    # blueprint does not say (our own block needs twice the least and most of an hour): no rate is certain
    loops = [working < 0.5 and "uranium-235" in lacks for e, working, lacks in zip([e for e in own.entities if e.recipe], report["working"], report.get("lacks") or [])
             if e.recipe == "kovarex-enrichment-process"]
    if 2 * sum(loops) > len(loops):
        raise Refused("feeds_itself")
    answer = _answer(own, report)
    others = max(answer.products, key=lambda p: p["rate"], default={"name": "", "rate": 0.0})
    if answer.rate <= 0 < others["rate"] and not own.chosen:  # a mall that lacks something for one of its things
        own.notes.append({"code": "main_stands", "args": {"name": own.rival.product}})
        own.rival.product, own.products = others["name"], [others["name"], *(n for n in own.products if n != others["name"])]
        own.cfg = own.cfg.model_copy(update={"target_recipe": _main_recipe(own.rival)})
        answer = _answer(own, _tries([_spec(own, own.entities, own.entries, own.exits)], threads, stop)[0])
    own.before = {p["name"]: p["rate"] for p in answer.products}
    if searched and answer.rate < answer.most * 0.5:
        own.notes.append({"code": "entries_guessed", "args": {}})
    return answer


def _settle(own: Own, report: dict[str, Any], threads: int, stop: Callable[[], bool] | None) -> dict[str, Any]:
    """A factory of many steps may still be filling after the usual run-up. When a longer one says something else, the
    blueprint keeps that for everything counted later, and the game gets as long too. The same for a chest that gets
    what robots carry off together with what stays: what stays piles up until nothing else gets in."""
    piles = any(c.away and c.keep and set(c.gets) - set(c.keep) for c in own.chests.values())
    if own.warmup != WARMUP or min(report["working"], default=1.0) > 0.98 and not piles:
        return report
    later = _tries([_spec(own, own.entities, own.entries, own.exits, warmup=LONG)], threads, stop)[0]
    if later.get("error") or all(abs(delivered(own, later, n) - delivered(own, report, n)) <= 0.02 * delivered(own, report, n) for n in own.products):
        return report
    own.warmup = LONG
    return later


def _most_of(own: Own) -> dict[str, float]:
    """Product -> how much of it the machines could make."""
    out = dict.fromkeys(own.products, 0.0)
    for r, (_, n) in most_possible(own).items():
        results = own_machines.results(r)
        for name, amount, _ in results:
            if name in out:
                out[name] += n * amount / results[0][1]
    return out


def made_of(own: Own, report: dict[str, Any], name: str) -> float:
    """How much of a product the machines finished a second."""
    if name == own.rival.product:
        return report["made"]
    machines = [e for e in own.entities if e.recipe]  # a changed layout keeps them, in their order or not
    crafts = report.get("crafts") or []
    total = sum(c * sum(a for n, a, _ in own_machines.results(r) if n == name) for c, r in zip(crafts, report.get("recipes") or [m.recipe for m in machines]))
    return total / report.get("seconds", 1.0)


def _value(own: Own, report: dict[str, Any], most: dict[str, float]) -> float:
    """How well fed: the share of the most that is made, plus the share of the time the machines work. Both count, so
    that an item is also taken in when what it is made into still waits for another one."""
    share = sum(made_of(own, report, n) / max(most[n], 1e-9) for n in own.products) / len(own.products)
    return round(share + sum(report["working"]) / max(1, len(report["working"])), 4)


def _all_at_once(own: Own, starts: list[Port], guess: dict[Tile, Port], most: int) -> list[Port | None]:
    """Loads of all belts together, so that as many machines as can be have everything they need: a machine that waits
    for three things shows no gain when one belt is loaded anew. `most`: different items on one belt."""
    reach: dict[Tile, set[tuple[int, str]]] = {}
    _starts(own, reach)
    m = cp_model.CpModel()
    on: dict[tuple[int, str], Any] = {}  # belt, item: it lies there
    ways: dict[tuple[int, str], list[Any]] = defaultdict(list)  # machine, item: the belts that can bring it
    liked = []  # people fill every belt, with one thing where they can: the one that most machines along it want
    for i, p in enumerate(starts):
        there = reach.get((p.x, p.y), set())
        for n in sorted({n for _, n in there}):
            on[i, n] = m.new_bool_var("")
        for u, n in sorted(there):
            ways[u, n].append(on[i, n])
        here = {n: v for (j, n), v in on.items() if j == i}
        m.add(sum(here.values()) <= most)
        if here:
            used = m.new_bool_var("")
            m.add(used <= sum(here.values()))
            liked.append(20 * used)
            users = Counter(n for _, n in there)
            liked += [(round(5 * users[n] / max(users.values())) - 14) * v for n, v in here.items()]
    fed = {k: m.new_bool_var("") for k in ways}
    whole = {u: m.new_bool_var("") for u, _ in ways}
    for k, v in ways.items():
        m.add(sum(v) >= fed[k])
        m.add(whole[k[0]] <= fed[k])
    known = [v for (i, n), v in on.items() if (p := guess.get((starts[i].x, starts[i].y))) and n in p.lanes]
    m.maximize(1000 * sum(whole.values()) + 100 * sum(fed.values()) + 3 * sum(known) + sum(liked))
    s = cp_model.CpSolver()
    s.parameters.max_time_in_seconds, s.parameters.num_workers, s.parameters.random_seed = 2.0, 4, 1
    if s.solve(m) not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return [None] * len(starts)
    out: list[Port | None] = []
    for i, p in enumerate(starts):
        names = [n for (j, n), v in on.items() if j == i and s.value(v)]
        out.append(Port(p.x, p.y, p.way, p.kind, [names[0], names[-1]], "auto", p.want) if names else None)
    return out


def ways_in(own: Own) -> list[dict[str, Any]]:
    """Every belt that something can come in on, what is taken to lie on its lanes, and what may lie there."""
    lanes = {(p.x, p.y): p.lanes for p in own.entries if p.kind == "item"}
    every = sorted(n for n in own.rival.inputs if not _is_fluid(n))
    if any(e.name in own_machines.LABS for e in own.entities):
        every += [n for n in own_machines.PACKS if n not in every]
    return [{"x": p.x, "y": p.y, "lanes": (now := lanes.get((p.x, p.y), ["", ""])) and [now[0], now[-1]], "want": [*order, *(n for n in every if n not in order)]} for p, order, _ in _starts(own)]


def _feed_them(own: Own, most: dict[str, float], threads: int, stop: Callable[[], bool] | None) -> list[Port]:
    """The machines wait: what else could lie on which belt? Every belt that can be reached from outside is tried
    with every load of the items wanted along it, one belt after the other, and a load stays when more is made.
    A belt with a sign gets only what the sign says, unless the machines still wait after that."""
    guess = {(p.x, p.y): p for p in own.entries if p.kind == "item" and p.how != "player"}
    fluids = [p for p in own.entries if p.kind != "item" or p.how == "player"]  # these stay as they are
    starts = [p for p, _, _ in _starts(own) if (p.x, p.y) not in own.fixed][:MOST_ENTRIES]
    if not starts:
        return own.entries
    together = [_all_at_once(own, starts, guess, most) for most in (2, 1)]
    # the lane that is left free takes what machines put on the belt
    together += [[p and Port(p.x, p.y, p.way, p.kind, [p.lanes[0], ""][::turn], "auto", p.want) for p in together[1]] for turn in (1, -1)]
    extra: dict[Tile, list[str]] = defaultdict(list)
    for p in together[0]:
        if p:
            extra[p.x, p.y] += p.lanes

    def choices(p: Port, signs_hold: bool) -> list[Port | None]:  # None: nothing comes in here
        was = guess.get((p.x, p.y))
        said = was is not None and was.how == "sign"
        names = [n for n in (was.lanes if was else []) if n]
        if not (said and signs_hold):
            names += [w.rsplit(":", 1)[0] for w in p.want]
        names = list(dict.fromkeys(names))[:4]
        names += [n for n in extra.get((p.x, p.y), []) if n not in names]
        loads = [[a, b] for a in [*names, ""] for b in [*names, ""] if a or b]
        return [None] + [Port(p.x, p.y, p.way, p.kind, x, "sign" if said else "auto", p.want) for x in loads]

    def reports(many: list[list[Port | None]]) -> list[dict[str, Any]]:
        return _tries([_spec(own, own.entities, [p for p in w if p] + fluids, own.exits, *TRY) for w in many], threads, stop)

    first = [guess.get((p.x, p.y)) for p in starts]
    # Where to begin: the guess as it is, or everything fed with what is wanted most
    full = [first[i] or Port(p.x, p.y, p.way, p.kind, _most_wanted(p), "auto", p.want) for i, p in enumerate(starts)]
    # ... or with one lane of every belt left free, for what the machines put on it: when nothing works with two belts
    # loaded wrongly, loading one belt anew shows no gain
    halves = [[Port(p.x, p.y, p.way, p.kind, [(first[i] or full[i]).lanes[0], ""][::turn], "auto", p.want) for i, p in enumerate(starts)] for turn in (1, -1)]
    starting = [first, full, *halves, *together]
    got = [_value(own, r, most) for r in reports(starting)]
    k = max(range(len(got)), key=lambda k: (got[k] > got[0] + STEP_UP, got[k]))
    now, have = starting[k], got[k]
    for signs_hold in (True, False):
        options = [choices(p, signs_hold) for p in starts]
        for _ in range(3):
            changed = False
            for i in range(len(starts)):
                if stop and stop():
                    break
                ways = [[*now[:i], c, *now[i + 1:]] for c in options[i] if c != now[i]]
                if not ways:
                    continue
                got = [_value(own, r, most) for r in reports(ways)]
                # on a tie, a sign of the player and then what was guessed first are kept
                k = max(range(len(ways)), key=lambda k: (got[k], _fits(ways[k][i], guess.get((starts[i].x, starts[i].y)))))
                if got[k] > have + STEP_UP:
                    now, have, changed = ways[k], got[k], True
            if not changed:
                break
        working = reports([now])[0]["working"]
        if min(working, default=1.0) >= 0.8 or not any(p.how == "sign" for p in guess.values()):
            break
    # Two changes at once: leave one belt empty and load another anew. One belt may bring what stops everything, and then
    # neither change shows a gain alone
    if len(starts) <= 6 and min(reports([now])[0]["working"], default=1.0) < 0.8:
        options = [choices(p, False) for p in starts]
        ways = [[None if k == i else c if k == j else now[k] for k in range(len(starts))]
                for i in range(len(starts)) if now[i] is not None for j in range(len(starts)) if j != i for c in options[j] if c != now[j]]
        if ways and not (stop and stop()):
            got = [_value(own, r, most) for r in reports(ways)]
            k = max(range(len(ways)), key=lambda k: got[k])
            if got[k] > have + STEP_UP:
                now, have = ways[k], got[k]
    # A belt that was fed only to have something to begin with, and adds nothing, is left empty
    for i, p in enumerate(starts):
        if now[i] is not None and (p.x, p.y) not in guess:
            without = [*now[:i], None, *now[i + 1:]]
            got = _value(own, reports([without])[0], most)
            if got > have - STEP_UP:
                now, have = without, got
    return [p for p in now if p] + fluids


def _keep_exits_clear(own: Own, report: dict[str, Any], threads: int, stop: Callable[[], bool] | None) -> dict[str, Any]:
    """An entry belt that goes on to an exit can carry what nobody takes to the end. There it stands, as in the game.
    With both lanes loaded it then leaves no room for the product, so one lane is fed (or the other one, when only one
    is): the one that leaves the lane of the product clean. Which lane that is shows when the end takes everything."""
    nxt, at = _chain(own.entities)
    ends = {at[p.x, p.y] for p in own.exits if p.kind == "item"}

    def blocked(r: dict[str, Any]) -> bool:
        flow = {(x, y): (a, b) for x, y, a, b, *_ in r["flow"]}
        lanes = [sum(v) for v in zip(*(flow.get((p.x, p.y), (0.0, 0.0)) for p in own.exits if p.kind == "item"))]
        made = sum(made_of(own, r, n) for n in own.products if not _is_fluid(n))
        return bool(lanes) and sum(lanes) > made * 1.05 and not any(0 < v <= made * 1.05 for v in lanes)

    def loose(entries: list[list[Port]]) -> list[dict[str, Any]]:
        specs = [_spec(own, own.entities, w, own.exits) for w in entries]
        for spec in specs:
            for out in spec["exits"]:
                out.pop("takes", None)
        return _tries(specs, threads, stop)

    free, changed = loose([own.entries])[0], False
    for i, p in enumerate(own.entries):
        if p.kind != "item" or p.how == "player" or not blocked(free):
            continue
        seen, queue = {at[p.x, p.y]}, [at[p.x, p.y]]
        while queue:
            for j in nxt[queue.pop()]:
                if j not in seen:
                    seen.add(j)
                    queue.append(j)
        if not seen & ends:
            continue
        ways = [[*own.entries[:i], Port(p.x, p.y, p.way, p.kind, lanes, p.how, p.want), *own.entries[i + 1:]]
                for lanes in ([p.lanes[0], ""], ["", p.lanes[-1]], ["", p.lanes[0]], [p.lanes[-1], ""]) if any(lanes) and lanes != p.lanes]
        for way, r in zip(ways, loose(ways)):
            if all(made_of(own, r, n) >= made_of(own, free, n) * 0.99 for n in own.products) and not blocked(r):
                own.entries, free, changed = way, r, True
                break
    return _tries([_spec(own, own.entities, own.entries, own.exits)], threads, stop)[0] if changed else report


def _most_wanted(p: Port) -> list[str]:
    names = [w.rsplit(":", 1)[0] for w in p.want]
    return [names[0], names[min(1, len(names) - 1)]]


def _fits(port: Port | None, guess: Port | None) -> int:
    if port is None or guess is None:
        return int(port is guess)
    return 2 * (guess.how == "sign" and set(port.lanes) - {""} <= set(guess.lanes)) + (port.lanes == guess.lanes)


def _tries(specs: list[dict[str, Any]], threads: int, stop: Callable[[], bool] | None) -> list[dict[str, Any]]:
    """Reports for layouts that are only tried. One the simulator refuses keeps its numbers in a batch and carries
    `error` (alone it raises): it must not count as working."""
    try:
        got = simulator.run(specs, threads, stop=stop)
    except simulator.Unsupported as exc:
        if len(specs) > 1:
            raise
        got = [{"error": str(exc)}]
    # crafts are counted by machine: their recipes and the length of the window say what that is of each product
    return [{**r, "made": 0.0, "outs": {}, "working": [0.0], "flow": [], "crafts": []} if r.get("error")
            else {**r, "recipes": spec.get("recipes"), "seconds": spec.get("measure", 60) / 60} for r, spec in zip(got, specs)]


def delivered(own: Own, report: dict[str, Any], name: str = "", entities: list[OwnEntity] | None = None) -> float:
    """What leaves the factory a second. What is made and stays in a machine nobody empties does not count, as in the
    game (`simulator.rate_of` judges our own layouts the same way)."""
    name = name or own.rival.product
    made = made_of(own, report, name)
    # ... and what a loop adds stays in it until the loop is full: what its machines add is what it gives in the long run
    if _is_fluid(name) or name == own_machines.SCIENCE or name in STAYS or any(name in own_machines.start_stock(r) for r in own.rival.recipes):
        return made
    out = report["outs"].get(name, 0.0)
    # with a machine nobody empties, what is made is not what arrives: in a short look its stack is not full yet
    held = any(n == name for e in _not_emptied(entities or own.entities) for n, _, _ in own_machines.results(e.recipe))
    return out if out < made * simulator.ARRIVES or held else made


def kept(own: Own, report: dict[str, Any], entities: list[OwnEntity] | None = None) -> bool:
    """Does every product other than the main one still come out?"""
    return all(delivered(own, report, n, entities) >= own.before.get(n, 0.0) * SAME for n in own.products[1:])


def _not_emptied(entities: list[OwnEntity]) -> list[OwnEntity]:
    """Machines that make things and have no arm that takes from them."""
    taken = set()
    for e in entities:
        if e.role == "inserter":
            reach = 2 if e.name == "long-handed-inserter" else 1
            dx, dy = STEP[e.direction.value // 4]
            taken.add((e.x + dx * reach, e.y + dy * reach))
    return [e for e in entities if e.recipe and not taken & set(tiles_of(e)) and e.name != own_machines.RECYCLER
            and any(k == "item" and n not in STAYS for n, _, k in get_recipe(e.recipe).results)]


def _answer(own: Own, report: dict[str, Any], entities: list[OwnEntity] | None = None) -> Answer:
    entities = entities or own.entities
    most = most_possible(own)
    machines = [e for e in entities if e.recipe]
    share: dict[str, list[float]] = defaultdict(list)
    for m, w in zip(machines, report["working"]):
        share[m.recipe or ""].append(w)
    stages = [
        {"recipe": r, "machine": own.rival.machines[r], "machines": n, "most": round(x, 3), "working": round(sum(share[r]) / n, 3)}
        for r, (n, x) in most.items()
    ]
    flow = {(x, y): (a, b) for x, y, a, b, *_ in report["flow"]}
    needs = []
    for p in own.entries:
        if p.kind == "fluid":
            needs.append({"x": p.x, "y": p.y, "kind": "fluid", "names": p.lanes, "rate": None, "full": 0.0})
            continue
        e = next(e for e in entities if (p.x, p.y) in tiles_of(e))
        lanes = [sum(v) for v in zip(*(flow.get(t, (0.0, 0.0)) for t in tiles_of(e)))]
        half = SPEED[e.name] / 2 * len(tiles_of(e))
        needs.append({"x": p.x, "y": p.y, "kind": "item", "names": p.lanes, "rate": round(sum(lanes), 2), "full": round(max((v / half for v, n in zip(lanes, p.lanes) if n), default=0.0), 3)})
    if own.chests:  # what arms take out of the chests that are filled from outside
        lit = powered(own, entities)
        arms = [e for e in entities if e.role == "inserter" and id(e) in lit]
        for e in entities:
            if (c := own.chests.get(e.source)) and c.holds:
                took = sum(m for a, m in zip(arms, report.get("moved") or []) if chests.arm_ends(a)[0] == (e.x, e.y))
                needs.append({"x": e.x, "y": e.y, "kind": "chest", "names": list(c.holds), "rate": round(took, 2), "full": 0.0})
    rate = delivered(own, report, "", entities)
    final = [s for s in stages if any(n == own.rival.product for n, _, _ in own_machines.results(s["recipe"]))]
    best = max(stages, key=lambda s: s["working"])
    full = [n for n in needs if n["full"] >= 0.97]
    short = rate < sum(s["most"] for s in final) * 0.97
    lit = powered(own, entities)
    dark = sum(1 for e in entities if e.role in ("primary", "inserter", "pump") and id(e) not in lit and e.name not in BURNERS)
    stuck = _not_emptied(entities)
    # What is broken comes before what is merely slow
    if short and dark:
        limit = {"code": "no_power", "args": {"count": dark}}
    elif short and stuck:
        m = stuck[0]
        limit = {"code": "not_emptied", "args": {"recipe": m.recipe, "count": len(stuck), "x": m.x, "y": m.y}}
    elif rate <= 0:
        # what comes from outside and does not get there, and the machines that stand for it
        waits = Counter((m.recipe, n) for m, w, names in zip(machines, report["working"], report.get("lacks") or []) if w < 0.02 for n in names if n in own.rival.inputs)
        limit = {"code": "stands", "args": {}}
        if waits:
            recipe = waits.most_common(1)[0][0][0]
            limit = {"code": "lacks", "args": {"recipe": recipe, "names": sorted(n for r, n in waits if r == recipe)}}
    elif all(s["working"] >= 0.97 for s in final) or best["working"] >= 0.97:
        s = next((s for s in final if s["working"] >= 0.97), best)
        limit = {"code": "machines", "args": {"recipe": s["recipe"], "count": s["machines"]}}
    elif full:
        limit = {"code": "entry_belt", "args": {"names": list(dict.fromkeys(n for f in full for n in f["names"] if n))}}
    else:
        limit = {"code": "arms_or_belts", "args": {"recipe": min(final, key=lambda s: s["working"])["recipe"]}}
    report = {**report, "recipes": [m.recipe for m in machines], "seconds": report.get("seconds") or 1.0}
    products = [{"name": n, "rate": round(delivered(own, report, n, entities), 3)} for n in own.products]
    return Answer(round(rate, 3), round(sum(s["most"] for s in final), 3), stages, limit, needs, report, products)


# -- on less ground --
class _Pinned(compact._Axis):
    """The axis of `compact` for a layout whose entries stay where they are."""

    def _dead_end(self, i: int) -> None:
        if not getattr(self.nodes[i].e, "open", False):
            super()._dead_end(i)

    def squeeze(self, seconds: float, seed: int, shake: bool = False, most: int | None = None,
                pairs: list[tuple[int, int]] | None = None) -> list[compact._Node] | None:
        """`most`: any layout at most this wide will do. `pairs`: ends (`uid`) that should stay near each other."""
        import random

        m = cp_model.CpModel()
        x = {i: m.new_int_var(0, self.width, "") for i in range(len(self.nodes)) if i not in self.plain}
        low, high = m.new_int_var(0, self.width, ""), m.new_int_var(0, self.width, "")
        for i, v in x.items():
            n = self.nodes[i]
            m.add(v + n.w <= high)
            m.add(v >= low)
            m.add_hint(v, n.x)
            port = getattr(n.e, "port", "")
            if port == "in" or (port == "out" and (n.d not in (1, 3) or n.e.role in PIPED)):
                m.add(v == n.x)
        for (i, j), gap in self.low.items():
            if i in x and j in x:
                m.add(x[j] - x[i] >= gap)
        length = sum(x[b] - x[a] for a, b, *_ in self.runs)
        rng = random.Random(seed)
        if most is not None:
            m.add(high - low <= most)
        apart = []
        where = {n.e.uid: x[i] for i, n in enumerate(self.nodes) if i in x and getattr(n.e, "uid", -1) >= 0}
        for a, b in pairs or []:
            if a in where and b in where:
                far = m.new_int_var(0, self.width, "")
                m.add(far >= where[a] - where[b])
                m.add(far >= where[b] - where[a])
                apart.append(far)
        m.minimize((10_000 * (high - low) if most is None else rng.choice((5, 40, 200)) * sum(apart)) + (sum(rng.randint(-20, 20) * v for v in x.values()) if shake else length))
        s = cp_model.CpSolver()
        s.parameters.max_time_in_seconds, s.parameters.random_seed = seconds, seed
        # On models this small, more workers and the presolve take several times longer than the answer
        s.parameters.num_workers, s.parameters.cp_model_presolve = 1, False
        if s.solve(m) not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            return None
        out = [compact._Node(n.e, s.value(x[i]), n.y, n.w, n.h, n.d, n.ports) for i, n in enumerate(self.nodes) if i in x]
        for a, b, row, like, d, pipe in self.runs:
            name = "pipe" if pipe else compact.BELT_OF[like.name]
            plain = like.model_copy(update={"name": name, "width": 1, "height": 1, "io_type": None, "port": "", "uid": -1, "open": False, "kept": False, "links": ()})
            out += [compact._Node(plain, t, row, 1, 1, d) for t in range(s.value(x[a]) + self.nodes[a].w, s.value(x[b]))]
        return out


def box(entities: list[OwnEntity]) -> tuple[int, int]:
    return max(e.x2 for e in entities) - min(e.x for e in entities), max(e.y2 for e in entities) - min(e.y for e in entities)


def _cost(entities: list[OwnEntity]) -> tuple[int, int]:
    w, h = box(entities)
    return w * h, len(entities)


def _exits_after(own: Own, entities: list[OwnEntity]) -> list[Port] | None:
    """The exits of a changed layout: still on their lines, with a free way out."""
    ends = [e for e in entities if e.port == "out"]
    changed = Own(own.bp, own.rival, entities, own.width, own.height, own.cfg)
    at = {t: i for i, e in enumerate(entities) for t in tiles_of(e)}
    was = {t: i for i, e in enumerate(own.entities) for t in tiles_of(e)}
    out = []
    for p in own.exits:
        flat = p.way in (1, 3)
        old = own.entities[was[p.x, p.y]]
        if old.role in ("tank", "pump"):  # stays where it is, so its opening does too
            e = next((e for e in ends if (e.source, e.x, e.y) == (old.source, old.x, old.y)), None)
            if e is not None:
                out.append(Port(p.x, p.y, p.way, p.kind, p.lanes))
                continue
        else:
            e = next((e for e in ends if e.direction.value // 4 == p.way and (e.y == p.y if flat else e.x == p.x) or e.role == "pipe" and (e.x, e.y) == (p.x, p.y)), None)
        if e is None:
            return None
        dx, dy = STEP[p.way]
        if _open_way(own, was, p.x, p.y, dx, dy) and not _open_way(changed, at, e.x, e.y, dx, dy):
            return None
        out.append(Port(e.x, e.y, p.way, p.kind, p.lanes))
    return out


def _entries_open(own: Own, entities: list[OwnEntity]) -> bool:
    at = {t: i for i, e in enumerate(entities) for t in tiles_of(e)}
    was = {t: i for i, e in enumerate(own.entities) for t in tiles_of(e)}
    changed = Own(own.bp, own.rival, entities, own.width, own.height, own.cfg)
    for p in own.entries:
        for w in (p.way, (p.way + 1) % 4, (p.way + 3) % 4):
            dx, dy = -STEP[w][0], -STEP[w][1]
            if _open_way(own, was, p.x, p.y, dx, dy) and not _open_way(changed, at, p.x, p.y, dx, dy):
                return False
    return True


def smaller(own: Own, rate: float, seconds: float = 20.0, workers: int = 8, stop: Callable[[], bool] = lambda: False,
            tell: Callable[[list[OwnEntity]], None] = lambda _: None) -> tuple[list[OwnEntity], list[Port], float]:
    """The same things on less ground, at the same rate. Every better layout goes through the simulator before it is taken."""
    end = time.perf_counter() + seconds
    lines = compact.belt_lines(own.entities)
    had = powered(own, own.entities)
    lit = {e.source for e in own.entities if (e.needs_power or e.role == "pump") and id(e) in had}
    wide = any(e.role in ("tank", "pump") for e in own.entities)
    joined = _joined(own, own.entities) if wide else None

    def pull(now: list[OwnEntity], across: bool, seed: int, shake: bool = False) -> list[OwnEntity] | None:
        left = end - time.perf_counter()
        if left <= 0 or stop():
            return None
        nodes = compact._nodes(now)
        got = _Pinned(nodes if across else compact._turned(nodes), False).squeeze(max(0.3, min(left, seconds / 4)), seed, shake)
        if got is None:
            return None
        new = compact._entities(got if across else compact._turned(got))
        return new if compact._sound(new) and compact.belt_lines(new) == lines else None

    def works(new: list[OwnEntity]) -> tuple[list[Port], float] | None:
        exits = _exits_after(own, new)
        if exits is None or not _entries_open(own, new) or not signals.holds(own.entities, new) or not chests.ties_kept(own.entities, new) or (wide and _joined(own, new) != joined):
            return None
        if lit:
            now_lit = powered(own, new)
            if lit - {e.source for e in new if id(e) in now_lit}:
                return None
        try:
            report = _tries([_spec(own, new, own.entries, exits)], workers, stop)[0]
        except Stopped:  # the player has seen the best one so far: it is what they get
            return None
        got = delivered(own, report, "", new)
        return (exits, got) if got >= rate * SAME and kept(own, report, new) else None

    best, exits, got = own.entities, own.exits, rate
    now, idle, turn = own.entities, 0, 0
    while idle < 6 and time.perf_counter() < end and not stop():
        turn += 1
        if turn > 1:
            for across in (turn % 2 == 0, turn % 2 == 1):
                now = pull(now, across, turn, True) or now
        for _ in range(4):
            size = _cost(now)
            for across in (turn % 2 == 1, turn % 2 == 0):
                now = pull(now, across, turn) or now
            if _cost(now) >= size:
                break
        if _cost(now) < _cost(best) and (ok := works(now)):
            best, (exits, got), idle = now, ok, 0
            tell(best)
        else:
            idle, now = idle + 1, best
    # What is left goes to taking out what stands in the way, one tile at a time
    from bp_studio import shift

    if time.perf_counter() < end and not stop():
        new, proof = shift.search(own, best, works, end - time.perf_counter(), 1, stop, tell)
        if proof:
            best, (exits, got) = new, proof
    return best, exits, got


# -- more from the same ground --
def _lines(entities: list[OwnEntity]) -> list[list[int]]:
    """Belts that hand things to each other, as groups."""
    nxt, _ = _chain(entities)
    group = {i: i for i in nxt}

    def root(i: int) -> int:
        while group[i] != i:
            i = group[i]
        return i

    for i, js in nxt.items():
        for j in js:
            group[root(i)] = root(j)
    out: dict[int, list[int]] = defaultdict(list)
    for i in nxt:
        out[root(i)].append(i)
    return list(out.values())


def _raised(entities: list[OwnEntity], line: list[int], tier: int) -> list[OwnEntity]:
    """These belts one or more tiers faster; never slower than they are."""
    new = list(entities)
    for i in line:
        e = new[i]
        now = next(k for k, b in enumerate(TIERS) if e.name in (b.belt_name, b.underground_name, b.splitter_name))
        b = TIERS[max(now, tier)]
        name = b.underground_name if e.name in UNDERGROUND_SPAN else b.splitter_name if e.name in SPLITTERS else b.belt_name
        new[i] = e.model_copy(update={"name": name})
    return new


def _tunnels_same(before: list[OwnEntity], after: list[OwnEntity]) -> bool:
    return _chain(before)[0] == _chain(after)[0]


def belts_changed(before: list[OwnEntity], after: list[OwnEntity]) -> int:
    return sum(a.name != b.name for a, b in zip(before, after))


def faster(own: Own, rate: float, top: int = len(TIERS) - 1, threads: int = 8, stop: Callable[[], bool] = lambda: False) -> tuple[list[OwnEntity], float]:
    """Faster belts where they help, everything on its place. The slowest tier that gives the most, on as few lines as possible."""
    lines = _lines(own.entities)

    def rates(many: list[list[OwnEntity]]) -> list[float]:
        try:
            return [delivered(own, x, "", es) if kept(own, x, es) else 0.0 for es, x in zip(many, _tries([_spec(own, es, own.entries, own.exits) for es in many], threads, stop))]
        except Stopped:
            return [0.0] * len(many)

    every = [i for line in lines for i in line]
    options = [es for t in range(1, top + 1) if _tunnels_same(own.entities, es := _raised(own.entities, every, t))]
    if not options:
        return own.entities, rate
    got = rates(options)
    most = max(got)
    if most < rate * 1.02:
        return own.entities, rate
    k = next(k for k, x in enumerate(got) if x >= most * 0.995)
    best, have = options[k], got[k]
    least = most * 0.995  # one measure for all the lines, or a small loss at every line adds up
    for line in sorted(lines, key=len, reverse=True):  # back to the player's belts wherever nothing is lost
        if stop():
            break
        back = list(best)
        for i in line:
            back[i] = own.entities[i]
        if back != best and _tunnels_same(own.entities, back) and (x := rates([back])[0]) >= least:
            best, have = back, x
    return best, have


# -- back into a string --
def _write_modules(r: dict[str, Any], e: OwnEntity, old: bool) -> None:
    """The modules of `e` in place of the ones in `r`; whatever else is asked for (fuel) stays."""
    if old:
        items = {k: v for k, v in (r.get("items") or {}).items() if "module" not in k} | {m: c for m, c in e.modules.items() if c}
    else:
        items = [p for p in r.get("items") or [] if "module" not in (p.get("id") or {}).get("name", "")]
        inventory, slot = 1 if e.name == "beacon" else 4, 0  # defines.inventory: beacon_modules, crafter_modules
        for m, c in e.modules.items():
            if c:
                items.append({"id": {"name": m}, "items": {"in_inventory": [{"inventory": inventory, "stack": slot + k} for k in range(c)]}})
                slot += c
    r.pop("items", None)
    if items:
        r["items"] = items


def same_when_read(entities: list[OwnEntity], text: str) -> bool:
    """Does the string really say this layout? Asked before a player gets it."""
    def key(es: list[OwnEntity]) -> list[tuple]:
        x, y = min(e.x for e in es), min(e.y for e in es)
        return sorted((e.x - x, e.y - y, e.name, e.direction.value, e.io_type or "", e.recipe or "", e.quality.value, e.mirror,
                       tuple(sorted((n, c) for n, c in e.modules.items() if c))) for e in es)

    got = read(text).entities
    return key(got) == key(entities) and signals.pairs(got) == signals.pairs(entities)


def write(own: Own, entities: list[OwnEntity], label: str = "") -> str:
    """The changed layout as a blueprint, with every setting the player made on the things in it."""
    old = int(own.bp.get("version") or 0) < (2 << 48)
    raw = []
    marked = {e.source for e in own.entities if e.kept}
    # old entity number -> new one, of everything that may have a wire
    number = {own.bp["entities"][e.source].get("entity_number"): n for n, e in enumerate(entities, 1) if e.kept}
    copper = any(e.name == signals.SWITCH for e in entities)
    for n, e in enumerate(entities, 1):
        if e.source < 0:  # put there by us: a beacon or a pole
            r = {"name": e.name, "entity_number": n, "position": {"x": e.x + e.width / 2, "y": e.y + e.height / 2}}
            _write_modules(r, e, old)
            raw.append(r)
            continue
        r = copy.deepcopy(own.bp["entities"][e.source])
        kept = _name(r, old)
        if e.name != kept:
            name = e.name
            if old and name == "bulk-inserter":  # what 1.1 called it
                name = "stack-filter-inserter" if r["name"] == "filter-inserter" else "stack-inserter"
            r["name"] = name
            r.pop("type", None)
            if "splitter" not in e.name:  # a faster splitter is still set the way the player set it
                for key in ("input_priority", "output_priority", "filter"):
                    r.pop(key, None)
        if (e.name in MACHINES or e.name == "beacon") and dict(_modules(r)) != {m: c for m, c in e.modules.items() if c}:
            _write_modules(r, e, old)
        if e.io_type:  # also when a copy of one end of a tunnel became the other end
            r["type"] = e.io_type
        r["entity_number"] = n
        r["position"] = {"x": e.x + e.width / 2, "y": e.y + e.height / 2}
        if old and e.kept:
            signals.rewrite(r, number, copper)
        else:
            r.pop("connections", None)
        if not (old and copper and e.kept):
            r.pop("neighbours", None)
        if e.source in marked and not e.kept:  # a plain belt made from a wired one: nothing switches it
            r.pop("control_behavior", None)
        d = e.direction.value // (2 if old else 1)
        r.pop("direction", None)
        if d:
            r["direction"] = d
        raw.append(r)
    wires = [] if copper else pole_wires(list(entities))
    bp = {k: v for k, v in own.bp.items() if k not in ("entities", "wires", "tiles", "snap-to-grid", "absolute-snapping", "position-relative-to-grid")}
    if old:
        for a, b in wires:
            raw[a].setdefault("neighbours", []).append(b + 1)
            raw[b].setdefault("neighbours", []).append(a + 1)
    else:
        bp["wires"] = [[a + 1, 5, b + 1, 5] for a, b in wires]
        bp["wires"] += [[number[a], ca, number[b], cb] for a, ca, b, cb in own.bp.get("wires") or []
                        if a in number and b in number and (copper or ca < 5 and cb < 5)]
    bp["entities"] = raw
    if (note := own_machines.fill_note(entities)) and note.strip() not in bp.get("description", ""):
        bp["description"] = (bp.get("description", "") + note).strip()
    if label:
        bp["label"] = label
    return encode({"blueprint": bp})
