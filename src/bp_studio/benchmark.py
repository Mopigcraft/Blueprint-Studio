"""Benchmark real in-game results, so a change to the engine is kept only if Factorio agrees.

    python -m bp_studio.benchmark --save benchmarks/v3.4.json
    python -m bp_studio.benchmark --compare benchmarks/v3.4.json

Each recipe is solved from several random seeds and the winners run in headless Factorio until production is steady.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from statistics import mean
from typing import Any

from bp_studio.models import BeaconStrategy, BlueprintVariant, StudioConfig
from bp_studio.oracle import verify_variants_in_factorio
from bp_studio.rows_engine import _worker_explore_path
from bp_studio.vlsi_bridge import stream_rust_vlsi

CASES = [("electronic-circuit", 16.0), ("advanced-circuit", 8.0), ("processing-unit", 2.0), ("chemical-science-pack", 2.0)]


def solve(cfg: StudioConfig, seed: int, seconds: float, workers: int) -> BlueprintVariant | None:
    """Best layout for one seed, from the engine the app would use."""
    best: list[BlueprintVariant] = []

    def on_tick(_msg: dict[str, Any], variants: list[BlueprintVariant] | None) -> None:
        if variants:
            best[:] = variants[:1]

    stream_rust_vlsi(
        cfg, BeaconStrategy.COMPACT, "optimize_space", 0, 2.0, int(seconds * 1000), workers, seed, lambda: False, on_tick,
        max_workers=workers,
    )
    if best:
        return best[0]
    res = _worker_explore_path(cfg.model_dump(), "compact", "compact_strip", False, "bench", "", seconds, seed, 1, "optimize_space")
    return BlueprintVariant.model_validate(res["best"]) if res["best"] else None


def run_case(recipe: str, target: float, seeds: int, seconds: float, workers: int) -> dict[str, Any]:
    cfg = StudioConfig(target_recipe=recipe, target_items_per_sec=target)
    variants = []
    for seed in range(1, seeds + 1):
        v = solve(cfg, seed, seconds, workers)
        if v is not None:
            v.variant_id = f"seed{seed}"
            variants.append(v)
    report = verify_variants_in_factorio(variants, cfg, timeout_sec=580.0)
    if not report["ok"]:
        raise RuntimeError(report["error"])
    runs = []
    for v, r in zip(variants, report["results"]):
        real = r["real_items_per_sec"]
        runs.append(
            {
                "area": v.area,
                "estimated": v.items_per_sec,
                "real": real,
                "target_met": real >= target * 0.97,
                "density": min(real, target) / v.area * 100.0,
                "failed_placements": r["failed_placements"],
                "starved": [
                    {"recipe": m["recipe"], "working_pct": round(m["working_pct"]), "short": list(m["short"])}
                    for m in r["machines"]
                    if m["short"] and m["working_pct"] < 90
                ],
            }
        )
    return {
        "recipe": recipe,
        "target": target,
        "solved": len(runs),
        "target_met": sum(r["target_met"] for r in runs),
        "mean_real": mean(r["real"] for r in runs) if runs else 0.0,
        "worst_real": min((r["real"] for r in runs), default=0.0),
        "mean_density": mean(r["density"] for r in runs) if runs else 0.0,
        "runs": runs,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seeds", type=int, default=6)
    ap.add_argument("--seconds", type=float, default=5.0)
    ap.add_argument("--workers", type=int, default=12)
    ap.add_argument("--recipe", help="run only this recipe")
    ap.add_argument("--save", type=Path)
    ap.add_argument("--compare", type=Path)
    a = ap.parse_args()
    old = {c["recipe"]: c for c in json.loads(a.compare.read_text(encoding="utf-8"))} if a.compare else {}

    results = []
    print(f"{'recipe':24}{'target':>7}{'met':>7}{'mean':>8}{'worst':>8}{'/100t':>8}   before: met, mean, /100t")
    for recipe, target in CASES:
        if a.recipe and recipe != a.recipe:
            continue
        c = run_case(recipe, target, a.seeds, a.seconds, a.workers)
        results.append(c)
        o = old.get(recipe)
        before = f"   {o['target_met']}/{o['solved']}, {o['mean_real']:.2f}, {o['mean_density']:.3f}" if o else ""
        met = f"{c['target_met']}/{c['solved']}"
        print(f"{recipe:24}{target:7.1f}{met:>7}{c['mean_real']:8.2f}{c['worst_real']:8.2f}{c['mean_density']:8.3f}{before}", flush=True)
    if a.save:
        a.save.parent.mkdir(parents=True, exist_ok=True)
        a.save.write_text(json.dumps(results, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
