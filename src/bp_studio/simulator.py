"""What the simulator (`rust_sim`) needs to know about a layout: machines with their real speed, arms, belts, entries and exits.

The simulator knows only how things move; every number of the game (speeds, recipes, hands) comes from here, so a new
version of Factorio changes data, not the program. Pipes that touch are one tank (as in the game since 2.0): what flows
in is there for everyone at once. A storage tank is a wide pipe. A pump joins the two sides it stands between, as long
as everything that pours in can reach everything that drinks by the way the pumps point; else the layout is refused.
Power is taken as always there.
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
from collections.abc import Callable
from typing import Any

from bp_studio import own_machines
from bp_studio.beacons import reaches
from bp_studio.catalog import SILO, STAYS, rocket_parts_required, silo_times, BEACON_EFF, BELTS, BURNERS, COAL_PER_SEC, FUEL_ITEM, MACHINES, PIPE_TUNNEL_REACH, QUALITY_MULT, Research, fuel_per_sec, get_fluidbox_ports, get_recipe, left_per_craft, loop_items, port_fluids, scaled_module_effects, spoil_ticks, stack_in, PUMP_PER_SEC, pipe_openings
from bp_studio.models import BlueprintVariant, PlacedEntity, QualityTier, StudioConfig
from bp_studio.multi import is_multi, orders_of, planned_rates, worst_share
from bp_studio.flow import VEC
from bp_studio.oracle import ARRIVES, RECOVERY_TICKS, STANDSTILL_TICKS, _detect_io_ports, _from_the_left, _item_products, _way, reaches_rate
from bp_studio.chance import one_throw
from bp_studio.planner import WASTE
from bp_studio.paths import SIMULATOR
from bp_studio.procs import Stopped, run_stoppable
from bp_studio.sim_gates import Gates, gates_of

_other = os.environ.get("BP_STUDIO_SIMULATOR")
SIM_BIN = Path(_other) if _other and _other != "0" else SIMULATOR  # "0": see `judge`
KINDS = {**{b.belt_name: "belt" for b in BELTS.values()}, **{b.underground_name: "under" for b in BELTS.values()}, **{b.splitter_name: "splitter" for b in BELTS.values()}}


# In the browser there is no other program: the page sets this to a function, request text -> answer text, that runs the
# same simulator as WebAssembly on its pool of workers (`web.install`, web/bridge.js)
IN_PAGE: Callable[[str], str] | None = None


class Unsupported(ValueError):
    """The simulator does not know something in this layout."""


class Pumps(Unsupported):
    """What a pump does here cannot be answered. `code` lets the page say why in the reader's language."""

    def __init__(self, code: str, text: str) -> None:
        super().__init__(text)
        self.code = code


def _raw(name: str) -> dict[str, Any]:
    from draftsman.data import entities

    return entities.raw[name]


def ports_of(v: BlueprintVariant, cfg: StudioConfig) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Entries and exits, the same ones the test in Factorio feeds and empties (`oracle._verify_once`)."""
    ins, outs = _detect_io_ports(v, cfg)
    ins = [{**p, "west": _from_the_left(v, p)} for p in ins]
    tiles: dict[tuple[int, int], int] = {}
    for p in ins:
        if p["kind"] == "item":
            tiles[(p["x"], p["y"])] = tiles.get((p["x"], p["y"]), 0) + 1
    seen: dict[tuple[int, int], int] = {}
    for p in ins:
        t = (p["x"], p["y"])
        if p["kind"] == "item" and tiles[t] == 2 and "lane" not in p:
            seen[t] = seen.get(t, 0) + 1
            p["lane"] = seen[t]
    return ins, outs


def splitter_rules(rules: dict[str, Any], direction: int) -> dict[str, Any]:
    """The priorities and the filter of a splitter, as they stand in a blueprint, for the simulator. `direction` in quarters:
    left of a splitter that goes north or east is the tile further west or north, the first one there."""
    side = {"left": 0, "right": 1} if direction in (0, 1) else {"left": 1, "right": 0}
    out = {key: side[rules[name]] for key, name in (("prio_in", "input_priority"), ("prio_out", "output_priority")) if rules.get(name) in side}
    if f := rules.get("filter"):
        f = f if isinstance(f, dict) else {"name": f}
        # not measured in the game: a filter without a side, and one for a quality
        if "prio_out" not in out or f.get("quality", "normal") != "normal" or f.get("comparator", "=") != "=" or not f.get("name"):
            raise Unsupported("splitter filter")
        out["filter"] = f["name"]
    return out


def modules_of(e: PlacedEntity) -> list[tuple[str, QualityTier, int]]:
    """(module, its quality, how many). In our layouts they have the quality of what they sit in; a blueprint of a
    player says it for every module (`module_list`)."""
    own = getattr(e, "module_list", None)
    return [(n, e.quality, c) for n, c in e.modules.items()] if own is None else own


def module_effects(name: str, quality: QualityTier) -> tuple[float, float, float]:
    if name == "quality-module":  # not one the program ever uses itself; a player's machine is slowed by it
        return (-0.05, 0.0, 0.0)
    return scaled_module_effects(name, quality)


def machine_effects(v: BlueprintVariant) -> list[tuple[float, float]]:
    """(crafting speed, productivity) of every machine, with its modules and the beacons that reach it."""
    beacons = [e for e in v.entities if e.name == "beacon"]
    out = []
    for m in (e for e in v.entities if e.recipe):
        spec = own_machines.machine_spec(m.name)
        speed, prod = 0.0, spec.base_productivity
        for name, quality, n in modules_of(m):
            s, p, _ = module_effects(name, quality)
            speed, prod = speed + s * n, prod + p * n
        near = [b for b in beacons if reaches(b, m)]
        if near:
            total = sum(module_effects(name, quality)[0] * n * BEACON_EFF[b.quality] for b in near for name, quality, n in modules_of(b))
            speed += total / math.sqrt(len(near))
        if m.name in own_machines.LABS:  # no bonus of a lab changes how many packs it uses
            prod = 0.0
        out.append((spec.crafting_speed * QUALITY_MULT[m.quality] * max(0.2, 1.0 + speed), min(3.0, prod)))
    return out


def burns(v: BlueprintVariant) -> list[float]:
    """Nutrients every machine burns in a tick of work, with its modules and the beacons that reach it; 0 for electric ones."""
    beacons = [e for e in v.entities if e.name == "beacon"]
    out = []
    for m in (e for e in v.entities if e.recipe):
        if m.name in BURNERS:  # a furnace that burns coal; it has no modules and no beacon reaches its speed
            out.append(COAL_PER_SEC / 60.0)
            continue
        kw = own_machines.machine_spec(m.name).power_kw
        if fuel_per_sec(m.name, kw):
            power = 1.0 + sum(module_effects(name, quality)[2] * n for name, quality, n in modules_of(m))
            near = [b for b in beacons if reaches(b, m)]
            power += sum(module_effects(name, quality)[2] * n * BEACON_EFF[b.quality] for b in near for name, quality, n in modules_of(b)) / math.sqrt(max(1, len(near)))
            kw *= max(0.2, power)
        out.append(fuel_per_sec(m.name, kw) / 60.0)
    return out


def stacks_of(machines: list[dict[str, Any]]) -> dict[str, int]:
    """The size of a stack of everything these machines make: they work on until the next craft would not fit."""
    from draftsman.data import items

    return {n: int(items.raw[n].get("stack_size") or 1) for m in machines for n, _ in m["makes"] if n in items.raw}


def lives(names: set[str]) -> dict[str, int]:
    """How many ticks the perishable ones of these items last. Only what turns into spoilage is known, not eggs that hatch."""
    from draftsman.data import items

    out = {n: t for n in names if (t := spoil_ticks(n))}
    if odd := [n for n in out if items.raw[n].get("spoil_result") != WASTE]:
        raise Unsupported(f"spoils into something else: {', '.join(sorted(odd))}")
    return out


LONGEST_PIPELINE = 320  # tiles, utility-constants.lua: a longer one carries nothing


def pipe_nets(v: BlueprintVariant, ins: list[dict[str, Any]], outs: list[dict[str, Any]],
              gates: list[dict[str, Any]] | None = None) -> tuple[list[dict[str, Any]], dict[tuple[int, str, str], list[int]]]:
    """The pipe networks, and which of them every machine drinks from and pours into: (its number, side, fluid) -> networks.
    `gates`: filled with the pumps that wait for a wire (`sim_gates.py`); without the list they are refused."""
    pipes = {(e.x, e.y): e for e in v.entities if e.name in ("pipe", "pipe-to-ground")}
    parent: dict[tuple[int, ...], tuple[int, ...]] = {}

    def root(t: tuple[int, ...]) -> tuple[int, ...]:
        parent.setdefault(t, t)
        while parent[t] != t:
            parent[t] = parent[parent[t]]
            t = parent[t]
        return t

    # Tanks and pumps: an opening -> what it belongs to. A tank is one thing, a pump has a side in and a side out
    joint: dict[tuple[tuple[int, int], int], tuple[int, int, int]] = {}
    stands: dict[tuple[int, int], tuple[int, int, int]] = {}  # tile of a tank or a pump -> the same
    pumps = [e for e in v.entities if e.name == "pump"]
    for e in v.entities:
        if e.name == "storage-tank":
            stands.update({(a, b): (e.x, e.y, -1) for a in range(e.x, e.x2) for b in range(e.y, e.y2)})
            joint.update({((a, b), d): (e.x, e.y, -1) for a, b, d in pipe_openings(e.name, e.x, e.y, e.direction.value)})
        elif e.name == "pump":
            for side, (a, b, d) in zip((-2, -3), pipe_openings(e.name, e.x, e.y, e.direction.value)):
                joint[(a, b), d] = stands[a, b] = (e.x, e.y, side)

    def opens(t: tuple[int, int], d: int) -> tuple[int, ...] | None:
        if t in pipes:
            return t if pipes[t].name == "pipe" or pipes[t].direction.value == d else None
        return joint.get((t, d))

    def meet(t: tuple[int, int], d: int, mine: tuple[int, ...]) -> bool:
        other = opens((t[0] + VEC[d][0], t[1] + VEC[d][1]), (d + 8) % 16)
        if other is not None:
            parent[root(mine)] = root(other)
        return other is not None

    for (t, d), mine in joint.items():
        meet(t, d, mine)
    for t, e in pipes.items():
        root(t)
        for d in VEC:
            if opens(t, d):
                meet(t, d, t)
        if e.name == "pipe-to-ground":
            d = e.direction.value
            dx, dy = VEC[d]
            for k in range(1, PIPE_TUNNEL_REACH + 1):
                other = pipes.get((t[0] - dx * k, t[1] - dy * k))
                if other is None or other.name == "pipe" or other.direction.value % 8 != d % 8:
                    continue
                if other.direction.value != d:
                    parent[root(t)] = root((other.x, other.y))
                break
    ports: dict[tuple[tuple[int, int], int], tuple[int, str, str]] = {}
    for i, m in enumerate(e for e in v.entities if e.recipe):
        for side in ("input", "output"):
            owner = port_fluids(m.recipe, side)
            for k, (x, y, d) in enumerate(get_fluidbox_ports(m.name, m.x, m.y, m.direction.value, side, getattr(m, "mirror", False)) if owner else []):
                if k in owner:
                    ports[((x - VEC[d][0], y - VEC[d][1]), d)] = (i, side, owner[k])
    for (t, d) in ports:
        n, back = (t[0] + VEC[d][0], t[1] + VEC[d][1]), (d + 8) % 16
        if not meet(t, d, (*t, d)) and (n, back) in ports:
            parent[root((*t, d))] = root((*n, back))
    number: dict[tuple[int, ...], int] = {}
    nets: list[dict[str, Any]] = []
    boxes: list[list[int]] = []
    tiles = [(t, t) for t in pipes] + [(t, mine) for t, mine in stands.items()]
    for t, mine in tiles:
        k = number.setdefault(root(mine), len(nets))
        if k == len(nets):
            nets.append({"volume": 0, "source": False, "sink": False})
            boxes.append([*t, *t])
        nets[k]["volume"] += 100 if t in pipes or mine[2] != -1 else 12  # a tank counts as about one pipe
        b = boxes[k]
        boxes[k] = [min(b[0], t[0]), min(b[1], t[1]), max(b[2], t[0]), max(b[3], t[1])]
    for ends, what in ((ins, "source"), (outs, "sink")):
        for p in ends:
            t = (p["x"], p["y"])
            if p["kind"] == "fluid" and (t in pipes or t in stands):
                nets[number[root(t if t in pipes else stands[t])]][what] = True
    uses: dict[tuple[int, str, str], list[int]] = {}
    for (t, d), who in ports.items():
        r0 = root((*t, d))
        if r0 not in number:
            number[r0] = len(nets)
            nets.append({"volume": 100, "source": False, "sink": False})
            boxes.append([*t, *t])
        k = number[r0]
        if max(boxes[k][2] - boxes[k][0], boxes[k][3] - boxes[k][1]) < LONGEST_PIPELINE and k not in uses.setdefault(who, []):
            uses[who].append(k)
    if not pumps:
        return nets, uses
    edges = []  # pump: the pipes behind it, the pipes in front of it, the pump
    wired = [e for e in pumps if e.condition]
    if wired and (gates is None or len(wired) < len(pumps)):
        raise Unsupported("a pump that waits for a wire")
    for e in pumps:
        ends = []
        for side in (-3, -2):
            mine = root((e.x, e.y, side))
            if mine not in number:  # joined to a machine only
                number[mine] = len(nets)
                nets.append({"volume": 100, "source": False, "sink": False})
            ends.append(number[mine])
        edges.append((*ends, e))
    if not wired:
        return _pumped(v, nets, uses, edges)
    front = {b for _, b, _ in edges}
    if any(k in front for ks in uses.values() for k in ks):  # measured only with the exit behind the pump
        raise Unsupported("a pump that waits for a wire")
    try:
        gates.extend(gates_of(v.entities, nets, [(e, a, b) for a, b, e in edges], lambda t: number[root((t.x, t.y, -1))]))
    except Gates as no:
        raise Unsupported(str(no)) from None
    return nets, uses


def _pumped(v: BlueprintVariant, nets: list[dict[str, Any]], uses: dict[tuple[int, str, str], list[int]],
            edges: list[tuple[int, int, Any]]) -> tuple[list[dict[str, Any]], dict[tuple[int, str, str], list[int]]]:
    """Both sides of every pump as one network. That is what the game does in the long run when everything that pours in
    reaches everything that drinks by the way the pumps point; anything else is refused."""
    # a pump set to another fluid than the one on its pipes lets nothing through
    names: dict[int, set[str]] = {}
    for (_, _, name), ks in uses.items():
        for k in ks:
            names.setdefault(k, set()).add(name)
    edges = [(a, b, e) for a, b, e in edges if not e.filters or not (there := names.get(a, set()) | names.get(b, set())) or e.filters[0] in there]
    group = list(range(len(nets)))

    def root(i: int) -> int:
        while group[i] != i:
            group[i] = group[group[i]]
            i = group[i]
        return i

    for a, b, _ in edges:
        group[root(a)] = root(b)

    def reach(start: int) -> set[int]:
        seen, todo = {start}, [start]
        while todo:
            k = todo.pop()
            for a, b, _ in edges:
                if a == k and b not in seen:
                    seen.add(b)
                    todo.append(b)
        return seen

    pumped = {root(a) for a, _, _ in edges}
    pours = [k for (_, side, _), ks in uses.items() if side == "output" for k in ks] + [k for k, n in enumerate(nets) if n["source"]]
    drinks = [k for (_, side, _), ks in uses.items() if side == "input" for k in ks] + [k for k, n in enumerate(nets) if n["sink"]]
    reached = {s: reach(s) for s in set(pours) if root(s) in pumped}
    for s, got in reached.items():
        if any(root(t) == root(s) and t not in got for t in drinks):
            raise Pumps("pump_way", "a pump points so that not every machine gets the fluid")
    # a pump moves so much and no more: what drinks behind it, with nothing pouring in there, comes all through the pumps
    machines = [e for e in v.entities if e.recipe]
    effects = machine_effects(v)
    need: dict[tuple[int, str], float] = {}
    for (i, side, name), ks in uses.items():
        behind = [k for k in ks if root(k) in pumped and k not in pours and any(k in got for got in reached.values())]
        if side == "input" and behind and not any(k in pours for k in ks):
            r = get_recipe(machines[i].recipe)
            amount = sum(a for n, a, _ in r.ingredients if n == name)
            need[root(behind[0]), name] = need.get((root(behind[0]), name), 0.0) + amount * effects[i][0] / r.energy_required
    for (g, _), rate in need.items():
        if rate > PUMP_PER_SEC * sum(QUALITY_MULT[e.quality] for a, b, e in edges if root(a) == g and a in pours):
            raise Pumps("pump_slow", "a pump too slow for the machines behind it")
    number: dict[int, int] = {}
    out: list[dict[str, Any]] = []
    for k, n in enumerate(nets):
        g = number.setdefault(root(k), len(out))
        if g == len(out):
            out.append({"volume": 0, "source": False, "sink": False})
        out[g] = {"volume": out[g]["volume"] + n["volume"], "source": out[g]["source"] or n["source"], "sink": out[g]["sink"] or n["sink"]}
    return out, {who: list(dict.fromkeys(number[root(k)] for k in ks)) for who, ks in uses.items()}


def spec_of(v: BlueprintVariant, cfg: StudioConfig, research: Research, warmup: int, measure: int,
            ports: tuple[list[dict[str, Any]], list[dict[str, Any]]] | None = None) -> dict[str, Any]:
    """`ports`: entries and exits when they are known already (a blueprint of the player has no panels of ours)."""
    ins, outs = ports or ports_of(v, cfg)
    machines, arms, belts = [], [], []
    effects, fuel = iter(machine_effects(v)), iter(burns(v))
    gates: list[dict[str, Any]] = []
    nets, uses = pipe_nets(v, ins, outs, gates)
    target, _, kind = get_recipe(cfg.target_recipe).results[0]
    if is_multi(cfg):
        for o in orders_of(cfg):
            if get_recipe(o.recipe).results[0][2] == "fluid":
                raise Unsupported("multi-product fluid")
    for e in v.entities:
        if e.recipe:
            speed, prod = next(effects)
            r = get_recipe(e.recipe)
            i = len(machines)
            machines.append({
                "x": e.x, "y": e.y, "w": e.width, "h": e.height, "speed": speed, "energy": r.energy_required, "prod": prod,
                "needs": [[n, a] for n, a, k in r.ingredients if k == "item"], "makes": [[n, a] for n, a, k in r.results if k == "item"],
                "drinks": [[uses.get((i, "input", n), []), a] for n, a, k in r.ingredients if k == "fluid"], "pours": [[uses.get((i, "output", n), []), a] for n, a, k in r.results if k == "fluid"],
                "gives": left_per_craft(r, target, 1.0) if any(n == target for n, _, _ in r.results) else 0,
                **({"start": [e.start.get(n, 0) for n, _, k in r.ingredients if k == "item"]} if e.start else {}),
                **({"kept": [dict(r.catalyst).get(n, 0.0) for n, _, k in r.results if k == "item"]} if r.catalyst else {}),
                **({"back": [dict(r.catalyst).get(n, 0.0) for n, _, k in r.results if k == "fluid"]} if r.catalyst else {}),
            })
            if e.name == SILO:
                machines[-1]["rocket"] = [rocket_parts_required(), *silo_times(e.quality)]
            if each := next(fuel):
                machines[-1]["fuel"] = {"item": "coal" if e.name in BURNERS else FUEL_ITEM, "each": each}
        elif e.name.endswith("inserter"):
            raw = _raw(e.name)
            bulk = bool(raw.get("bulk"))
            hand = 1 + (raw.get("stack_size_bonus") or 0) + (research.bulk if bulk else research.stack)
            quick = QUALITY_MULT[e.quality]  # a better inserter only turns and stretches faster
            arms.append({
                "x": e.x, "y": e.y, "dir": e.direction.value // 4, "reach": round(abs(raw["pickup_position"][1])), "turn": raw["rotation_speed"] * quick, "stretch": raw["extension_speed"] * quick,
                "hand": hand, "stack": 1 + research.belt_stack if e.name == "stack-inserter" else 1, "full": bool(raw.get("wait_for_full_hand")),
                **({"filters": e.filters} if e.filters else {}),
            })
        elif e.name in KINDS:
            belts.append({
                "x": e.x, "y": e.y, "w": e.width, "h": e.height, "dir": e.direction.value // 4, "kind": KINDS[e.name],
                "enter": e.io_type != "output", "speed": round(_raw(e.name)["speed"] * 256), "span": _raw(e.name).get("max_distance", 0), "name": e.name,
                # only a blueprint of a player has these: an entity that carries them says so in `splitter`
                **splitter_rules(getattr(e, "splitter", None) or {}, e.direction.value // 4),
            })
    bare = "bare" in v.strategy_tag.split("|")
    one = one_throw(cfg.target_recipe)
    life = lives({n for m in machines for n, _ in m["needs"] + m["makes"]} | {p["name"] for p in ins if p["kind"] == "item"})
    # the same test for things that spoil as in the game: does it work again after a standstill?
    still = {"life": life, "standstill": STANDSTILL_TICKS, "recovery": RECOVERY_TICKS} if life else {}
    return {**still, **({"throw": one} if one else {}), **({"gates": gates} if gates else {}),
        "machines": machines, "stacks": stacks_of(machines), "arms": arms, "belts": belts, "nets": nets,
        "feeds": [{"x": p["x"], "y": p["y"], "item": p["name"], "lane": p.get("lane", 0), "stack": stack_in(cfg, p["name"])} for p in ins if p["kind"] == "item"]
        + [{"x": e.x, "y": e.y, "item": n, "lane": lane, "until": warmup // 2} for e in v.entities if e.start and not e.recipe and e.name != "storage-tank" for n in e.start for lane in (1, 2)],
        "exits": [{"x": p["x"], "y": p["y"], "way": p["way"] if "way" in p else _way(v, p, True) if bare else (1, 0), **({"main": p["name"] == target} if life else {}), **({"takes": p["takes"]} if p.get("takes") else {})} for p in outs if p["kind"] == "item"],
        "product": target, "kind": kind, "plan": v.items_per_sec,
        "byproducts": {n: x for n, x in v.byproducts_per_sec.items() if n in _item_products(v, target, kind) and n not in (target, WASTE)}, "warmup": warmup, "measure": measure,
    }


def product_rates_of(v: BlueprintVariant, cfg: StudioConfig, out: dict[str, Any]) -> dict[str, float]:
    """Per-product output rates from the simulator for a multi-product layout."""
    from bp_studio.planner import _short

    planned = planned_rates(cfg)
    got = {item: _short(float(out["outs"].get(item, 0.0))) for item in planned}
    share = worst_share(got, planned)
    blocked = any(out["outs"].get(n, 0.0) < x * share * 0.5 for n, x in v.byproducts_per_sec.items() if n != WASTE and n not in planned)
    return {item: 0.0 for item in planned} if blocked else got


def rate_of(spec: dict[str, Any], out: dict[str, Any]) -> float:
    """What the factory really gives, as `oracle._delivered_rate` counts it: made is not enough, it has to arrive. A layout
    that does not come back after a standstill counts with the rate it has then (`oracle._count_standstill`)."""
    before = _arrived(spec, out)
    after = after_of(spec, out)
    return before if after is None or not before or reaches_rate(after, min(spec["plan"], before)) else after


def after_of(spec: dict[str, Any], out: dict[str, Any]) -> float | None:
    """The rate after a standstill, None without that test."""
    a = out.get("after")
    if a is None or spec.get("kind", "item") == "fluid":
        return None if a is None else a["made"]
    return a["made"] if spec["product"] in STAYS else min(a["made"], a["outs"].get(spec["product"], 0.0) / ARRIVES)


def _arrived(spec: dict[str, Any], out: dict[str, Any]) -> float:
    made = out["made"]
    if one := spec.get("throw"):  # rare product: what arrived is judged by all products of the throw (`chance.py`)
        arrived = sum(out["outs"].get(n, 0.0) for n in one[0]) * one[1]
        if arrived < made * ARRIVES:
            made = arrived
    elif spec.get("kind", "item") == "item" and spec.get("product") not in STAYS and out["outs"].get(spec["product"], 0.0) < made * ARRIVES:
        made = out["outs"].get(spec["product"], 0.0)
    share = made / spec["plan"] if spec.get("plan") else 0.0
    blocked = any(out["outs"].get(n, 0.0) < x * share * 0.5 for n, x in spec.get("byproducts", {}).items())
    return 0.0 if blocked else made


def run(specs: list[dict[str, Any]], threads: int = 8, rules: dict[str, float] | None = None, stop: Callable[[], bool] | None = None) -> list[dict[str, Any]]:
    text = json.dumps({"threads": threads, "rules": rules or {}, "jobs": specs})
    if IN_PAGE is not None:
        out = _run_in_page(text, stop)
    else:
        done = run_stoppable([str(SIM_BIN)], 600.0, stop, text)
        if done is None:
            raise Stopped("stopped")
        if done.returncode:
            raise RuntimeError(done.stderr[-2000:])
        out = json.loads(done.stdout)
    # One layout with something unknown in it is refused like one `spec_of` cannot describe; in a batch it keeps "error"
    if len(out) == 1 and "error" in out[0]:
        raise Unsupported(out[0]["error"])
    return out


def _run_in_page(text: str, stop: Callable[[], bool] | None) -> list[dict[str, Any]]:
    """The reports from the page. A layout the simulator failed on has {"error": ...} in its place."""
    if stop is not None and stop():
        raise Stopped("stopped")
    out = json.loads(IN_PAGE(text))  # type: ignore[misc]
    if (isinstance(out, dict) and out.get("stopped")) or (stop is not None and stop()):
        raise Stopped("stopped")
    if isinstance(out, dict):
        raise RuntimeError(str(out.get("error")))
    return out


def verdict(rate: float, plan: float) -> str:
    """"yes", "no", or "close": so near the limit of 97% that only the game can tell (all wrong answers were there)."""
    if plan <= 0 or rate <= 0:
        return "no"
    part = rate / plan
    return "yes" if part >= 0.98 else "close" if part >= 0.95 else "no"
