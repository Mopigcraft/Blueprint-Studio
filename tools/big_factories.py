"""Large factories of many steps: how big, how soon, and what takes the ground. Numbers of `docs/duze-fabryki.md`.

    python tools/big_factories.py out.jsonl speed-module-3@1 processing-unit@8 [--seeds 1,2] [--modules row] [--game] [--limit 120] [--workers 8]

Without `--game` the simulator judges alone. The layouts found are kept next to `out.jsonl` for a test in Factorio later.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import tempfile
import time


def ground(v) -> dict[str, float]:
    """Share of the area under machines, beacons, belts, pipes and the rest; what is left is empty."""
    kinds = {"primary": "machines", "beacon": "beacons", "in_belt": "belts", "out_belt": "belts", "belt": "belts", "pipe": "pipes"}
    out: dict[str, float] = {}
    for e in v.entities:
        k = kinds.get(e.role) or ("belts" if "belt" in e.name or "splitter" in e.name else "inserters" if e.name.endswith("inserter") else "other")
        out[k] = out.get(k, 0) + e.width * e.height
    out["empty"] = v.area - sum(out.values())
    return {k: round(x / v.area, 3) for k, x in sorted(out.items())}


def run(recipe: str, rate: float, seed: int, a: argparse.Namespace) -> dict:
    from bp_studio.models import StudioConfig
    from bp_studio.sessions import SESSION_MANAGER, SimRequest
    from bp_studio.feeds import extra_belts

    cfg = StudioConfig(target_recipe=recipe, target_items_per_sec=rate, cpu_workers=a.workers, **json.loads(a.config))
    req = SimRequest(config=cfg, max_time_sec=a.limit, modules=a.modules, seed=seed, warm_start=False, save_result=False, simulator_only=not a.game)
    began = time.perf_counter()
    sid = SESSION_MANAGER.start_simulation(req)
    sim = SESSION_MANAGER.get_sim(sid)
    assert sim is not None
    first = None
    while sim.status in ("running", "verifying"):
        time.sleep(0.25)
        if first is None and sim.variants:
            first = round(time.perf_counter() - began, 1), sim.variants[0].area
    took = round(time.perf_counter() - began, 1)
    best = sim.variants[0] if sim.variants else None
    row = {"task": f"{recipe}@{rate:g}", "seed": seed, "modules": a.modules, "game": a.game, "first": first, "took": took, "error": sim.error, "log": sim.event_log}
    if best is not None:
        row |= {"area": best.area, "size": [best.tile_width, best.tile_height], "by": best.path_name, "copies": best.copies, "sim": best.simulated_items_per_sec, "real": best.real_items_per_sec,
                "extra": extra_belts(best), "ground": ground(best), "ways": sim.ways, "steps": {s["name"]: s["seconds"] for s in sim.step_report() if s["seconds"]}}
        keep = Path(a.out).with_suffix("")
        keep.mkdir(exist_ok=True)
        (keep / f"{recipe}@{rate:g} {seed} {a.modules}.json").write_text(json.dumps({"config": cfg.model_dump(mode="json"), "variant": best.model_dump(mode="json")}), encoding="utf-8")
    return row


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("out")
    p.add_argument("tasks", nargs="+")
    p.add_argument("--seeds", default="1")
    p.add_argument("--modules", default="row")
    p.add_argument("--game", action="store_true")
    p.add_argument("--limit", type=float, default=120)
    p.add_argument("--workers", type=int, default=8)
    p.add_argument("--config", default="{}", help="more settings, as JSON")
    a = p.parse_args()
    for seed in map(int, a.seeds.split(",")):
        for t in a.tasks:
            # cells and rows of one run may not help the next: every run begins with nothing
            with tempfile.TemporaryDirectory(prefix="big-", ignore_cleanup_errors=True) as tmp:
                os.environ |= {"BP_STUDIO_SAVES": f"{tmp}/saves", "BP_STUDIO_SETTINGS": f"{tmp}/settings.json", "BP_STUDIO_CELLS": f"{tmp}/cells"}
                recipe, rate = t.split("@")
                row = run(recipe, float(rate), seed, a)
            with open(a.out, "a", encoding="utf-8") as f:
                f.write(json.dumps(row) + "\n")
            print({k: v for k, v in row.items() if k != "log"}, flush=True)
            if row["error"] or a.modules != "row":
                print("\n".join(row["log"][-12:]), flush=True)


if __name__ == "__main__":
    main()
