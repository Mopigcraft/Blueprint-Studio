"""Measures in Factorio rows with things that spoil: as made and with a fault made on purpose, before and after a standstill.

    python tools/sim_truth_spoil.py                -> benchmarks/sim/spoil.json.gz (goes on where it stopped)

The layouts are kept with the numbers, so the descriptions for the simulator are made from them anew each time.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import hashlib
import random
import threading
import time

from sim_truth import faulty
from sim_truth_more import load, save

from bp_studio import oracle
from bp_studio.catalog import RECIPES
from bp_studio.cell_store import layout_hash
from bp_studio.cells import _strip_layouts
from bp_studio.models import BeaconStrategy, BlueprintVariant, StudioConfig, SupplyChoices

RATES = {
    "agricultural-tower": (0.5, 1, 2), "bioflux": (2, 4, 8, 14), "bioplastic": (6, 12, 20), "capture-robot-rocket": (0.5, 1, 2), "carbon-fiber": (1.5, 3, 5),
    "efficiency-module-3": (0.25, 0.6, 1), "jellynut-processing": (12, 25, 40), "nutrients-from-bioflux": (20, 35, 55), "stack-inserter": (0.5, 1, 2),
    "yumako-processing": (8, 16, 28),
}
WARMUP, MEASURE, STANDSTILL = 14_400, 6_000, 7_200
_lock = threading.Lock()


def broken(v: BlueprintVariant, rng: random.Random) -> list[tuple[str, BlueprintVariant]]:
    """The same row with a fault: arms for spoilage missing, no filter on an arm for the product, or a fault of any row."""
    waste = [i for i, e in enumerate(v.entities) if "spoilage" in e.filters]
    picky = [i for i, e in enumerate(v.entities) if e.filters and "spoilage" not in e.filters]
    if not waste:
        return [bad] if (bad := faulty(v, rng)) else []
    ways = {"one_waste_arm_gone": lambda e: e.pop(rng.choice(waste)), "no_waste_arms": lambda e: [e.pop(i) for i in reversed(waste)]}
    if picky:
        ways["no_filter"] = lambda e: [e.__setitem__(i, e[i].model_copy(update={"filters": []})) for i in picky]
    how = rng.choice(sorted(ways))
    ents = list(v.entities)
    ways[how](ents)
    out = [(how, v.model_copy(update={"entities": ents}))]
    return out + ([bad] if rng.random() < 0.4 and (bad := faulty(v, rng)) else [])


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--games", type=int, default=3)
    ap.add_argument("--batch", type=int, default=16)
    a = ap.parse_args()
    rows = {r["id"]: r for r in load("spoil")}
    rng = random.Random(5)
    jobs: dict[str, dict] = {}
    for recipe, rates in RATES.items():
        for rate in rates:
            cfg = StudioConfig(target_recipe=recipe, target_items_per_sec=rate, supply=SupplyChoices(planet_preset="exact", external_items=[i for i, _, _ in RECIPES[recipe].ingredients]))
            for b in (BeaconStrategy.COMPACT, BeaconStrategy.NONE, BeaconStrategy.SANDWICH):
                for v in sorted(_strip_layouts(cfg, b), key=lambda v: v.area)[:3]:
                    held = int(hashlib.sha1(layout_hash(v).encode()).hexdigest(), 16) % 3 == 0  # a layout and its faulty twins stay together
                    for how, w in [("as made", v), *broken(v, rng)]:
                        h = layout_hash(w) + hashlib.sha1(str([e.filters for e in w.entities]).encode()).hexdigest()[:4]
                        jobs.setdefault(h, {"id": h, "how": how, "recipe": recipe, "rate": rate, "held": held, "plan": v.items_per_sec, "cfg": cfg, "v": w.model_copy(update={"variant_id": h})})
    todo = [j for j in jobs.values() if j["id"] not in rows]
    print(len(jobs), "layouts,", len(todo), "to measure, set aside:", sum(j["held"] for j in jobs.values()), flush=True)
    batches = [todo[k : k + a.batch] for k in range(0, len(todo), a.batch)]

    def measure(batch: list[dict]) -> None:
        t = time.perf_counter()
        rep = oracle._verify_once([j["v"] for j in batch], batch[0]["cfg"], MEASURE, 1500.0, WARMUP, None, False, {j["id"]: j["cfg"] for j in batch}, STANDSTILL)
        if not rep["ok"]:
            print("failed:", rep["error"][-300:], flush=True)
            return
        by = {r["variant_id"]: r for r in rep["results"]}
        with _lock:
            for j in batch:
                r = by[j["id"]]
                rows[j["id"]] = {
                    **{k: x for k, x in j.items() if k not in ("cfg", "v")}, "cfg": j["cfg"].model_dump(mode="json", exclude_defaults=True),
                    "layout": j["v"].model_dump(mode="json", exclude_defaults=True), "real": r["real_items_per_sec"], "after": r["after_standstill_per_sec"],
                    "fouled": r["spoilage_in_product"], "waste": r["spoilage_out"], "failed": r["failed_placements"],
                    "machines": [{k: m.get(k) for k in ("x", "y", "working_pct", "samples")} for m in r["machines"]],
                }
            save("spoil", list(rows.values()))
        print(len(batch), "layouts", f"{time.perf_counter() - t:.0f}s", flush=True)

    with ThreadPoolExecutor(a.games) as pool:
        list(pool.map(measure, batches))
    count = defaultdict(lambda: [0, 0, 0])
    for r in rows.values():
        c = count[r["how"]]
        c[0] += 1
        c[1] += r["real"] >= 0.97 * r["plan"]
        c[2] += r["after"] >= 0.97 * r["plan"]
    print("how: layouts, reach the plan, also after the standstill:", dict(count))


if __name__ == "__main__":
    main()
