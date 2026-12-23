"""What the simulator (`rust_sim`) needs to know about a layout: machines with their real speed, arms, belts, entries and exits.

The simulator knows only how things move; every number of the game (speeds, recipes, hands) comes from here, so a new
version of Factorio changes data, not the program. Pipes that touch are one tank (as in the game since 2.0): what flows
in is there for everyone at once. Pumps are refused (`Unsupported`), power is taken as always there.
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
from collections.abc import Callable
from typing import Any

from bp_studio.beacons import reaches
from bp_studio.catalog import BEACON_EFF, BELTS, FUEL_ITEM, MACHINES, PIPE_TUNNEL_REACH, Research, fuel_per_sec, get_fluidbox_ports, get_recipe, port_fluid, scaled_module_effects, spoil_ticks
from bp_studio.models import BlueprintVariant, StudioConfig
from bp_studio.flow import VEC
from bp_studio.oracle import ARRIVES, RECOVERY_TICKS, STANDSTILL_TICKS, _detect_io_ports, _from_the_left, _item_products, _way, reaches_rate
from bp_studio.planner import WASTE
from bp_studio.paths import SIMULATOR
from bp_studio.procs import Stopped, run_stoppable

_other = os.environ.get("BP_STUDIO_SIMULATOR")
SIM_BIN = Path(_other) if _other and _other != "0" else SIMULATOR  # "0": see `judge`
KINDS = {**{b.belt_name: "belt" for b in BELTS.values()}, **{b.underground_name: "under" for b in BELTS.values()}, **{b.splitter_name: "splitter" for b in BELTS.values()}}


# In the browser there is no other program: the page sets this to a function, request text -> answer text, that runs the
# same simulator as WebAssembly on its pool of workers (`web.install`, web/bridge.js)
IN_PAGE: Callable[[str], str] | None = None


class Unsupported(ValueError):
    """The simulator does not know something in this layout."""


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


def machine_effects(v: BlueprintVariant) -> list[tuple[float, float]]:
    """(crafting speed, productivity) of every machine, with its modules and the beacons that reach it."""
    beacons = [e for e in v.entities if e.name == "beacon"]
    out = []
    for m in (e for e in v.entities if e.recipe):
        spec = MACHINES[m.name]
        speed, prod = 0.0, spec.base_productivity
        for name, n in m.modules.items():
            s, p, _ = scaled_module_effects(name, m.quality)
            speed, prod = speed + s * n, prod + p * n
        near = [b for b in beacons if reaches(b, m)]
        if near:
            total = sum(scaled_module_effects(name, b.quality)[0] * n * BEACON_EFF[b.quality] for b in near for name, n in b.modules.items())
            speed += total / math.sqrt(len(near))
        out.append((spec.crafting_speed * max(0.2, 1.0 + speed), min(3.0, prod)))
    return out


def burns(v: BlueprintVariant) -> list[float]:
    """Nutrients every machine burns in a tick of work, with its modules and the beacons that reach it; 0 for electric ones."""
    beacons = [e for e in v.entities if e.name == "beacon"]
    out = []
    for m in (e for e in v.entities if e.recipe):
        kw = MACHINES[m.name].power_kw
        if fuel_per_sec(m.name, kw):
            power = 1.0 + sum(scaled_module_effects(name, m.quality)[2] * n for name, n in m.modules.items())
            near = [b for b in beacons if reaches(b, m)]
            power += sum(scaled_module_effects(name, b.quality)[2] * n * BEACON_EFF[b.quality] for b in near for name, n in b.modules.items()) / math.sqrt(max(1, len(near)))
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


def _openings(recipe: str, side: str) -> dict[str, int]:
    """Fluids whose place on the machine is set by the recipe -> its number, from 0."""
    from draftsman.data import recipes

    parts = recipes.raw.get(recipe, {}).get("ingredients" if side == "input" else "results") or []
    return {p["name"]: p["fluidbox_index"] - 1 for p in parts if isinstance(p, dict) and p.get("fluidbox_index")}


def pipe_nets(v: BlueprintVariant, ins: list[dict[str, Any]], outs: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[tuple[int, str, str], list[int]]]:
    """The pipe networks, and which of them every machine drinks from and pours into: (its number, side, fluid) -> networks."""
    if any(e.name in ("pump", "storage-tank") for e in v.entities):
        raise Unsupported("pumps and tanks")
    pipes = {(e.x, e.y): e for e in v.entities if e.name in ("pipe", "pipe-to-ground")}
    parent: dict[tuple[int, ...], tuple[int, ...]] = {}

    def root(t: tuple[int, ...]) -> tuple[int, ...]:
        parent.setdefault(t, t)
        while parent[t] != t:
            parent[t] = parent[parent[t]]
            t = parent[t]
        return t

    def opens(t: tuple[int, int], d: int) -> bool:
        return t in pipes and (pipes[t].name == "pipe" or pipes[t].direction.value == d)

    for t, e in pipes.items():
        root(t)
        for d, (dx, dy) in VEC.items():
            n = (t[0] + dx, t[1] + dy)
            if opens(t, d) and opens(n, (d + 8) % 16):
                parent[root(t)] = root(n)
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
        r = get_recipe(m.recipe)
        for side, parts in (("input", r.ingredients), ("output", r.results)):
            fluids = [n for n, _, kind in parts if kind == "fluid"]
            # The recipe may name the opening of a fluid. Else a single fluid uses all of them (measured), more take turns
            named = _openings(m.recipe, side) if fluids else {}
            free = [k for k in range(9) if k not in named.values()]
            loose = [n for n in fluids if n not in named]
            owner = {k: n for n, k in named.items() if n in fluids} | {k: f for n, k in enumerate(free) if loose and (f := port_fluid(n, loose, side) if not named or len(fluids) == 1 else (loose[n] if n < len(loose) else None))}
            for k, (x, y, d) in enumerate(get_fluidbox_ports(m.name, m.x, m.y, m.direction.value, side) if fluids else []):
                if k in owner:
                    ports[((x - VEC[d][0], y - VEC[d][1]), d)] = (i, side, owner[k])
    for (t, d) in ports:
        n, back = (t[0] + VEC[d][0], t[1] + VEC[d][1]), (d + 8) % 16
        if opens(n, back):
            parent[root((*t, d))] = root(n)
        elif (n, back) in ports:
            parent[root((*t, d))] = root((*n, back))
    number: dict[tuple[int, ...], int] = {}
    nets: list[dict[str, Any]] = []
    boxes: list[list[int]] = []
    for t in pipes:
        k = number.setdefault(root(t), len(nets))
        if k == len(nets):
            nets.append({"volume": 0, "source": False, "sink": False})
            boxes.append([*t, *t])
        nets[k]["volume"] += 100
        b = boxes[k]
        boxes[k] = [min(b[0], t[0]), min(b[1], t[1]), max(b[2], t[0]), max(b[3], t[1])]
    for ends, what in ((ins, "source"), (outs, "sink")):
        for p in ends:
            if p["kind"] == "fluid" and (p["x"], p["y"]) in pipes:
                nets[number[root((p["x"], p["y"]))]][what] = True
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
    return nets, uses


def spec_of(v: BlueprintVariant, cfg: StudioConfig, research: Research, warmup: int, measure: int) -> dict[str, Any]:
    ins, outs = ports_of(v, cfg)
    machines, arms, belts = [], [], []
    effects, fuel = iter(machine_effects(v)), iter(burns(v))
    nets, uses = pipe_nets(v, ins, outs)
    target, _, kind = get_recipe(cfg.target_recipe).results[0]
    for e in v.entities:
        if e.recipe:
            speed, prod = next(effects)
            r = get_recipe(e.recipe)
            i = len(machines)
            machines.append({
                "x": e.x, "y": e.y, "w": e.width, "h": e.height, "speed": speed, "energy": r.energy_required, "prod": prod,
                "needs": [[n, a] for n, a, k in r.ingredients if k == "item"], "makes": [[n, a] for n, a, k in r.results if k == "item"],
                "drinks": [[uses.get((i, "input", n), []), a] for n, a, k in r.ingredients if k == "fluid"], "pours": [[uses.get((i, "output", n), []), a] for n, a, k in r.results if k == "fluid"],
                "gives": sum(a for n, a, _ in r.results if n == target),
            })
            if each := next(fuel):
                machines[-1]["fuel"] = {"item": FUEL_ITEM, "each": each}
        elif e.name.endswith("inserter"):
            raw = _raw(e.name)
            bulk = bool(raw.get("bulk"))
            hand = 1 + (raw.get("stack_size_bonus") or 0) + (research.bulk if bulk else research.stack)
            arms.append({
                "x": e.x, "y": e.y, "dir": e.direction.value // 4, "reach": round(abs(raw["pickup_position"][1])), "turn": raw["rotation_speed"], "stretch": raw["extension_speed"],
                "hand": hand, "stack": 1 + research.belt_stack if e.name == "stack-inserter" else 1, "full": bool(raw.get("wait_for_full_hand")),
                **({"filters": e.filters} if e.filters else {}),
            })
        elif e.name in KINDS:
            belts.append({
                "x": e.x, "y": e.y, "w": e.width, "h": e.height, "dir": e.direction.value // 4, "kind": KINDS[e.name],
                "enter": e.io_type != "output", "speed": round(_raw(e.name)["speed"] * 256), "span": _raw(e.name).get("max_distance", 0), "name": e.name,
            })
    bare = "bare" in v.strategy_tag.split("|")
    life = lives({n for m in machines for n, _ in m["needs"] + m["makes"]} | {p["name"] for p in ins if p["kind"] == "item"})
    # the same test for things that spoil as in the game: does it work again after a standstill?
    still = {"life": life, "standstill": STANDSTILL_TICKS, "recovery": RECOVERY_TICKS} if life else {}
    return {**still,
        "machines": machines, "stacks": stacks_of(machines), "arms": arms, "belts": belts, "nets": nets,
        "feeds": [{"x": p["x"], "y": p["y"], "item": p["name"], "lane": p.get("lane", 0)} for p in ins if p["kind"] == "item"],
        "exits": [{"x": p["x"], "y": p["y"], "way": _way(v, p, True) if bare else (1, 0), **({"main": p["name"] == target} if life else {})} for p in outs if p["kind"] == "item"],
        "product": target, "kind": kind, "plan": v.items_per_sec,
        "byproducts": {n: x for n, x in v.byproducts_per_sec.items() if n in _item_products(v, target, kind) and n not in (target, WASTE)}, "warmup": warmup, "measure": measure,
    }


def rate_of(spec: dict[str, Any], out: dict[str, Any]) -> float:
    """What the factory really gives, as `oracle._delivered_rate` counts it: made is not enough, it has to arrive. A layout
    that does not come back after a standstill counts with the rate it has then (`oracle._count_standstill`)."""
    before = _arrived(spec, out)
    after = after_of(spec, out)
    return before if after is None or not before or reaches_rate(after, min(spec["plan"], before)) else after


def after_of(spec: dict[str, Any], out: dict[str, Any]) -> float | None:
    """The rate after a standstill, None without that test."""
    a = out.get("after")
    return None if a is None else min(a["made"], a["outs"].get(spec["product"], 0.0) / ARRIVES)


def _arrived(spec: dict[str, Any], out: dict[str, Any]) -> float:
    made = out["made"]
    if spec.get("kind", "item") == "item" and out["outs"].get(spec["product"], 0.0) < made * ARRIVES:
        made = out["outs"].get(spec["product"], 0.0)
    share = made / spec["plan"] if spec.get("plan") else 0.0
    blocked = any(out["outs"].get(n, 0.0) < x * share * 0.5 for n, x in spec.get("byproducts", {}).items())
    return 0.0 if blocked else made


def run(specs: list[dict[str, Any]], threads: int = 8, rules: dict[str, float] | None = None, stop: Callable[[], bool] | None = None) -> list[dict[str, Any]]:
    text = json.dumps({"threads": threads, "rules": rules or {}, "jobs": specs})
    if IN_PAGE is not None:
        return _run_in_page(text, stop)
    done = run_stoppable([str(SIM_BIN)], 600.0, stop, text)
    if done is None:
        raise Stopped("stopped")
    if done.returncode:
        raise RuntimeError(done.stderr[-2000:])
    return json.loads(done.stdout)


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
