"""Measure blueprints made by people in a headless Factorio, the way our own layouts are measured (oracle.py).

Same game, same research bonuses, the same endless supply: belts that come in from the edge are filled with what the
machines along them use, fluids go straight into the machines and the product is taken away. The guess which item goes
on which belt comes back with the result, so it can be corrected by hand and measured again.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
import tempfile
import time
from typing import Any
from collections.abc import Callable

from bp_studio import own_machines
from bp_studio.oracle import _to_lua_value, find_factorio_exe
from bp_studio import game_clock
from bp_studio.game_clock import run_game
from bp_studio.procs import remove_dir
from bp_studio.rivals import Rival, _is_fluid

LUA = Path(__file__).with_name("rival_control.lua")


def conditions(rival: Rival) -> list[dict[str, Any]]:
    """Pressure, gravity and the like that every machine and recipe of the layout accepts (as in oracle.surface_for)."""
    from draftsman.data import entities, recipes

    nauvis = {"pressure": 1000.0, "magnetic-field": 90.0, "gravity": 10.0}
    limits: dict[str, tuple[float, float]] = {}
    for proto in [recipes.raw.get(r, {}) for r in rival.recipes] + [entities.raw.get(m, {}) for m in set(rival.machines.values())]:
        for c in proto.get("surface_conditions") or []:
            low, high = limits.get(c["property"], (-math.inf, math.inf))
            limits[c["property"]] = max(low, c.get("min", -math.inf)), min(high, c.get("max", math.inf))
    return [{"property": n, "value": min(max(nauvis.get(n, 0.0), lo), hi)} for n, (lo, hi) in sorted(limits.items())]


def waste(rival: Rival) -> list[str]:
    """Products nobody inside uses, besides the main one: they are taken away so nothing clogs."""
    used = {n for r in rival.recipes for n, _a, _k in own_machines.ingredients(r)}
    made = {n for r in rival.recipes for n, _a, _k in own_machines.results(r)}
    return sorted(made - used - {rival.product})


def payload(rival_id: str, bp_string: str, rival: Rival, overrides: dict[str, list[str]] | None = None) -> dict[str, Any]:
    return {
        "id": rival_id,
        "bp": bp_string,
        "target": rival.product,
        "kind": "fluid" if _is_fluid(rival.product) else "item",
        "external": [n for n in rival.inputs if not _is_fluid(n)],
        "waste": waste(rival),
        "width": rival.width,
        "height": rival.height,
        "conditions": conditions(rival),
        "overrides": overrides or {},
    }


def _settled(f: Path) -> bool:
    """The game has finished writing the result."""
    try:
        json.loads(f.read_text(encoding="utf-8"))
        return True
    except (OSError, ValueError):
        return False


def _lab_mod(folder: Path, labs: list[tuple[int, list[str]]]) -> None:
    folder.mkdir(parents=True)
    info = {"name": "bp-lab", "version": "1.0.0", "title": "bp-lab", "author": "bp", "factorio_version": "2.1", "dependencies": ["space-age"]}
    (folder / "info.json").write_text(json.dumps(info), encoding="utf-8")
    techs = [{"type": "technology", "name": f"bp-lab{k}", "icon": "__base__/graphics/icons/lab.png",
              "unit": {"count": 1_000_000, "time": int(own_machines.UNIT_SECONDS), "ingredients": [[p, 1] for p in packs]}} for k, packs in labs]
    (folder / "data.lua").write_text("data:extend(" + _to_lua_value(techs) + ")\n", encoding="utf-8")


def measure(items: list[dict[str, Any]], warmup: int | None = None, measure_ticks: int = 7_200, timeout_sec: float = 900.0,
            fill_every: int = 60, stop_when_full: bool = False, stop: Callable[[], bool] | None = None) -> dict[str, Any]:
    """Run the payloads in one Factorio. Rate per second, the surface they stood on, and the guessed feeds."""
    exe = find_factorio_exe()
    if exe is None:
        return {"ok": False, "error": "Factorio.exe not found on this machine.", "results": []}
    if not items:
        return {"ok": True, "error": None, "results": []}
    t0 = time.perf_counter()
    # Big layouts need longer before belts and buffers are full
    warmup = warmup or (14_400 if max(i["width"] * i["height"] for i in items) <= 1_500 else 43_200)
    sandbox = Path(tempfile.mkdtemp(prefix="bp_rivals_"))
    try:
        mods = sandbox / "mods"
        mods.mkdir(parents=True)
        mod_list = {"mods": [{"name": n, "enabled": True} for n in ("base", "elevated-rails", "quality", "space-age")]}
        labs = [(k, i["packs"]) for k, i in enumerate(items, 1) if i.get("packs")]
        if labs:  # a research for every layout with labs: a mod is the only place technologies come from
            _lab_mod(mods / "bp-lab", labs)
            mod_list["mods"].append({"name": "bp-lab", "enabled": True})
        (mods / "mod-list.json").write_text(json.dumps(mod_list), encoding="utf-8")
        scen = sandbox / "scenarios" / "bp_rivals"
        scen.mkdir(parents=True)
        (scen / "rivals_data.lua").write_text("return " + _to_lua_value(items) + "\n", encoding="utf-8")
        (scen / "rivals_settings.lua").write_text(
            f"return {{warmup = {warmup}, measure = {measure_ticks}, fill_every = {fill_every}, stop_when_full = {'true' if stop_when_full else 'false'}}}\n",
            encoding="utf-8")
        (scen / "control.lua").write_text(LUA.read_text(encoding="utf-8") + game_clock.LUA, encoding="utf-8")
        cfg = sandbox / "config.ini"
        cfg.write_text(
            "[path]\nread-data=__PATH__executable__\\..\\..\\data\n" f"write-data={str(sandbox).replace(chr(92), '/')}\n",
            encoding="utf-8",
        )
        cmd = [str(exe), "--config", str(cfg), "--mod-directory", str(mods), "--disable-audio",
               "--test-scenario", "bp_rivals", "--test-ticks", str(warmup + measure_ticks + 5)]
        # Stoppable and always read: a killed search leaves no Factorio behind, and much output cannot block it
        out = sandbox / "script-output" / "rival_result.json"
        # A mall ends early once every chest is full: the game is closed as soon as the result is written
        def enough() -> bool:
            return bool(stop and stop()) or (stop_when_full and out.is_file() and _settled(out))

        proc = run_game(cmd, sandbox, warmup + measure_ticks, timeout_sec, enough)
        if proc is None and not (out.is_file() and _settled(out)):
            return {"ok": False, "error": "stopped", "results": []}
        if not out.is_file():
            tail = ((proc.stderr or proc.stdout or "") if proc else "")[-1500:]
            return {"ok": False, "error": f"Factorio gave no result (exit {proc.returncode if proc else '?'}): {tail}", "results": []}
        results = json.loads(out.read_text(encoding="utf-8"))
        for r in results:
            r["rate"] = round(float(r.get("rate") or 0.0), 3)
            r["area"] = int(r.get("width") or 0) * int(r.get("height") or 0)
            for key in ("feeds", "machines", "failed_names", "unfed"):
                if not isinstance(r.get(key), list):
                    r[key] = []  # an empty Lua table comes back as {}
        return {"ok": True, "error": None, "results": results, "elapsed_sec": round(time.perf_counter() - t0, 1)}
    finally:
        remove_dir(sandbox)


def lane_choices(feeds: list[dict[str, Any]], limit: int = 40) -> list[dict[str, list[str]]]:
    """Other ways to load the entry belts, when the first guess left machines waiting.

    Every entry gets one or two of the three items most wanted along it. Only ways that bring every wanted item
    somewhere are kept, most wanted first.
    """
    from itertools import combinations, product

    options = []
    needed: set[str] = set()
    for f in feeds:
        want = [w.rsplit(":", 1) for w in f.get("want") or []]
        top = [(n, int(c)) for n, c in want[:3]]
        if f.get("how") == "sign":
            # The author marked this belt: keep the item, try it on one lane or both
            marked = [n for n in dict.fromkeys(f["lanes"]) if n]
            opts = [(tuple(f["lanes"]), 100)] + [(lanes, 99) for a in marked for lanes in ((a, ""), ("", a))]
            needed.update(marked)
            options.append(opts)
            continue
        needed.update(n for n, _ in top)
        # The order of the two lanes matters where a belt joins another from the side: only one of its lanes goes on
        # One lane only, too: in some layouts a machine puts its product onto the other lane of the entry belt
        opts = [((a, a), ca) for a, ca in top] + [(lanes, ca - 0.5) for a, ca in top for lanes in ((a, ""), ("", a))] + [
            (lanes, ca + cb) for (a, ca), (b, cb) in combinations(top, 2) for lanes in ((a, b), (b, a))
        ]
        options.append(opts or [(tuple(f["lanes"]), 0)])
    ways = []
    for seen, pick in enumerate(product(*options)):
        if len(ways) > 5_000 or seen > 200_000:  # with many belts and no way that fits, all of them would take hours
            break
        if needed <= {n for lanes, _ in pick for n in lanes if n}:
            ways.append((sum(s for _, s in pick), pick))
    ways.sort(key=lambda w: -w[0])
    return [{f"{f['x']},{f['y']}": list(lanes) for f, (lanes, _) in zip(feeds, pick)} for _, pick in ways[:limit]]


def waiting(result: dict[str, Any]) -> bool:
    """Machines that mostly wait for something from outside: the belts may carry the wrong things."""
    return any(m.get("working_pct", 100) < 80 and m.get("short") for m in result.get("machines") or [])


def measure_best(items: list[dict[str, Any]], **kw: Any) -> dict[str, Any]:
    """Measure, then try other belt loads for those that came out starved, and keep the best of each."""
    first = measure(items, **kw)
    if not first["ok"]:
        return first
    best = {r["id"]: r for r in first["results"]}
    again: list[dict[str, Any]] = []
    for item in items:
        r = best.get(item["id"])
        if r and not item.get("overrides") and waiting(r) and r.get("feeds"):
            for i, way in enumerate(lane_choices(r["feeds"])):
                again.append({**item, "id": f"{item['id']}#{i}", "overrides": way})
    if again:
        second = measure(again, **kw)
        for r in second.get("results") or []:
            base = r["id"].split("#")[0]
            if r["rate"] > best[base]["rate"]:
                best[base] = {**r, "id": base}
    return {**first, "results": [best[i["id"]] for i in items if i["id"] in best]}
