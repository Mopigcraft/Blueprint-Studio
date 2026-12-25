"""Does every product work? One search for each recipe the page offers, measured in Factorio.

    python tools/recipe_review.py out.jsonl [recipes] [--preset nauvis_main_bus] [--seconds 25] [--again 100] [--games 3] [--workers 5]
    python tools/recipe_review.py out.jsonl --short     one product of every kind (benchmarks/suite/short_review.json), after a bigger change

The 12 fixed tasks tell whether layouts get smaller; this tells whether a product can be made at all. The rate is picked from
the plan, so that the factory has a few machines. What fails in the short search gets one longer search (`--again`).
Results are added to the file one line at a time; recipes that are already there are left out, so a stopped run goes on.
Ends with an error when something does not work.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

SHORT = Path(__file__).resolve().parent.parent / "benchmarks/suite/short_review.json"
RATES = [0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 4, 8, 15, 30, 60, 120, 240]


def config(recipe: str, preset: str, workers: int, rate: float | None = None):
    """The settings of a new player; without a rate the highest one that keeps the factory small."""
    from bp_studio.models import StudioConfig
    from bp_studio.planner import solve_production_dag

    best = None
    for each in RATES if rate is None else [rate]:
        cfg = StudioConfig(target_recipe=recipe, target_items_per_sec=each, supply={"planet_preset": preset},
                           module_preset="midgame_tier2", cpu_workers=workers)
        dag = solve_production_dag(cfg)
        machines = sum(s.machine_count for s in dag.stages)
        if best is not None and (dag.stages[-1].machine_count > 3 or machines > 14):
            break
        best = cfg, dag
    return best


def one(recipe: str, preset: str, seconds: float, workers: int, rate: float | None = None) -> dict:
    from bp_studio.exporter import export_blueprint_string
    from bp_studio.oracle import reaches_rate
    from bp_studio.sessions import SESSION_MANAGER, SimRequest

    cfg, dag = config(recipe, preset, workers, rate)
    t0 = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="bp-review-", ignore_cleanup_errors=True) as work:
        key = SESSION_MANAGER.start_simulation(SimRequest(config=cfg, max_time_sec=seconds, save_result=False, warm_start=False, seed=1000, cells_dir=work))
        while (sim := SESSION_MANAGER.get_sim(key)).status in ("running", "verifying"):
            time.sleep(0.5)
    with sim.lock:
        shown = list(sim.variants)
    rate = cfg.target_items_per_sec
    good = [v for v in shown if v.real_items_per_sec is not None and reaches_rate(v.real_items_per_sec, rate)]
    first = shown[0] if shown else None
    return {
        "recipe": recipe, "preset": preset, "rate": rate, "searched": seconds, "seconds": round(time.perf_counter() - t0, 1),
        "status": sim.status, "error": sim.error or "", "reached": bool(good), "first_reached": first in good if first else False,
        "stages": [(s.recipe.name, s.machine.name, s.machine_count) for s in dag.stages], "inputs": dag.raw_inputs_per_sec,
        "byproducts": dag.byproducts_per_sec,
        "layouts": [(v.variant_id, v.area, f"{v.tile_width}x{v.tile_height}", v.simulated_items_per_sec, v.real_items_per_sec) for v in shown],
        "bp": export_blueprint_string(first, cfg) if first else "", "log": [str(x) for x in list(sim.event_log)[-40:]],
    }


def verdict(r: dict) -> str:
    if r.get("reached"):
        return "ok" if r["first_reached"] else "ok, but not the first layout"
    if not r.get("layouts"):
        return "no layout"
    real = [x[4] for x in r["layouts"] if x[4] is not None]
    return "not measured" if not real else "0/s" if max(real) <= 0 else "too slow"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out", type=Path)
    ap.add_argument("recipes", nargs="*")
    ap.add_argument("--preset", default="nauvis_main_bus")
    ap.add_argument("--seconds", type=float, default=25)
    ap.add_argument("--again", type=float, default=100)
    ap.add_argument("--games", type=int, default=3)
    ap.add_argument("--workers", type=int, default=5)
    ap.add_argument("--rate", type=float, help="items a second, for all of them")
    ap.add_argument("--short", action="store_true", help="the short review")
    ap.add_argument("--one", action="store_true", help=argparse.SUPPRESS)
    a = ap.parse_args()
    if a.one:
        print("RESULT " + json.dumps(one(a.recipes[0], a.preset, a.seconds, a.workers, a.rate)))
        return
    from bp_studio.catalog import RECIPES
    from bp_studio.models import SupplyChoices
    from bp_studio.planner import planet_conflict

    if a.short:
        cases = [(c["recipe"], c["preset"], c["rate"]) for c in json.loads(SHORT.read_text(encoding="utf-8"))["cases"] if not a.recipes or c["recipe"] in a.recipes]
    else:
        names = a.recipes or [n for n, r in sorted(RECIPES.items()) if not r.problem]
        names = [n for n in names if planet_conflict(n, SupplyChoices(planet_preset=a.preset)) is None]  # the page warns about these
        cases = [(n, a.preset, a.rate) for n in names]
    old = [json.loads(x) for x in a.out.read_text(encoding="utf-8").splitlines()] if a.out.is_file() else []
    done = {(x["recipe"], x["preset"]) for x in old}
    bad = [f"{x['recipe']} ({x['preset']})" for x in old if not x["verdict"].startswith("ok") and (x["recipe"], x["preset"]) in {c[:2] for c in cases}]
    cases = [c for c in cases if c[:2] not in done]
    print(len(cases), "recipes to do", flush=True)

    def run(case: tuple[str, str, float | None]) -> dict:
        name, preset, rate = case
        r: dict = {}
        for seconds in (a.seconds, a.again):
            cmd = [sys.executable, __file__, str(a.out), name, "--one", "--preset", preset, "--seconds", str(seconds), "--workers", str(a.workers),
                   *(["--rate", str(rate)] if rate else [])]
            try:
                p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", env=os.environ, timeout=900)
                r = next((json.loads(x[7:]) for x in p.stdout.splitlines() if x.startswith("RESULT ")),
                         {"recipe": name, "preset": preset, "error": p.stderr[-1500:]})
            except subprocess.TimeoutExpired:
                r = {"recipe": name, "preset": preset, "error": "no end after 15 minutes"}
            if r.get("reached") or not a.again:
                break
        return r

    with ThreadPoolExecutor(a.games) as pool:
        for i, r in enumerate(pool.map(run, cases), 1):
            r["verdict"] = verdict(r)
            with a.out.open("a", encoding="utf-8") as f:
                f.write(json.dumps(r) + "\n")
            if not r["verdict"].startswith("ok"):
                bad.append(f"{r['recipe']} ({r['preset']})")
            top = r["layouts"][0] if r.get("layouts") else None
            print(f"{i:3} {r['recipe']:36} {r['verdict']:12} plan {r.get('rate')} {top} {r['error'][-160:]!r}", flush=True)
    print(f"{len(bad)} do not work: " + ", ".join(bad) if bad else "everything works")
    sys.exit(bool(bad))


if __name__ == "__main__":
    main()
