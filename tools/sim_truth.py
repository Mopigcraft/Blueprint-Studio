"""Measures cells in Factorio as the truth for the simulator: good ones as they are, and the same ones with a fault made on
purpose, so that there are layouts that do not work too. One in three is set aside (`held`) and is not looked at while the
rules are being tuned.

    python tools/sim_truth.py <folder of cells> [--most 300] [--batch 30]   -> benchmarks/sim/truth.json
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import random
import time

from bp_studio import oracle
from bp_studio.catalog import RESEARCH
from bp_studio.cell_store import layout_hash
from bp_studio.models import BlueprintVariant, StudioConfig
from bp_studio.simulator import Unsupported, spec_of

OUT = Path(__file__).resolve().parents[1] / "benchmarks" / "sim" / "truth.json"
WARMUP, MEASURE = 28_800, 14_400
SLOWER = {"stack-inserter": "fast-inserter", "bulk-inserter": "inserter", "fast-inserter": "inserter"}


def stage_of(v: BlueprintVariant) -> str:
    names = {e.name for e in v.entities}
    if "stack-inserter" in names:
        return "space"
    if "bulk-inserter" in names:
        return "blue" if names & {"express-transport-belt", "turbo-transport-belt"} else "green"
    return "early"


def faulty(v: BlueprintVariant, rng: random.Random) -> tuple[str, BlueprintVariant] | None:
    arms = [i for i, e in enumerate(v.entities) if e.role == "inserter"]
    if not arms:
        return None
    how = rng.choice(("gone", "slow", "slow", "slow_all"))
    ents = list(v.entities)
    if how == "gone":
        del ents[rng.choice(arms)]
    else:
        can = [i for i in arms if ents[i].name in SLOWER]
        if not can:
            return None
        for i in can if how == "slow_all" else rng.sample(can, max(1, len(can) // 3)):
            ents[i] = ents[i].model_copy(update={"name": SLOWER[ents[i].name]})
    return how, v.model_copy(update={"entities": ents})


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("folder", type=Path)
    ap.add_argument("--most", type=int, default=300)
    ap.add_argument("--batch", type=int, default=30)
    ap.add_argument("--games", type=int, default=3)
    a = ap.parse_args()
    rng = random.Random(7)
    seen: set[str] = set()
    per: dict[str, list[BlueprintVariant]] = defaultdict(list)
    for f in sorted(a.folder.glob("*.json")):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
            if data.get("real") is None:
                continue
            v = BlueprintVariant.model_validate(data["layouts"][0])
        except (ValueError, KeyError, IndexError):
            continue
        if (h := layout_hash(v)) not in seen:
            seen.add(h)
            per[v.stages[-1].recipe_name].append(v)
    # Every product gets its turn, so that circuits do not crowd out the rest
    for vs in per.values():
        rng.shuffle(vs)
    order = [v for k in range(max(map(len, per.values()))) for vs in per.values() for v in vs[k : k + 1]]
    jobs, skipped = [], 0
    for v in order:
        for how, w in [("as made", v)] + ([bad] if (bad := faulty(v, rng)) else []):
            belts = [e.name for e in w.entities if e.name in oracle.BELT_NAMES]
            stage = stage_of(w if how == "as made" else v)
            tier = max(belts, key=lambda n: oracle.BELTS[n].items_per_sec, default="turbo-transport-belt")
            cfg = StudioConfig(target_recipe=v.stages[-1].recipe_name, target_items_per_sec=min(240.0, max(0.001, v.items_per_sec)), belt_tier=tier, research=stage)
            try:
                spec = spec_of(w, cfg, RESEARCH[stage], WARMUP, MEASURE)
            except (Unsupported, KeyError):
                skipped += 1
                continue
            name = f"{layout_hash(w)}"
            held = int(hashlib.sha1(layout_hash(v).encode()).hexdigest(), 16) % 3 == 0  # a cell and its faulty twin stay together
            jobs.append({"id": name, "how": how, "stage": stage, "belt": tier, "held": held, "plan": v.items_per_sec, "recipe": cfg.target_recipe, "cfg": cfg, "v": w.model_copy(update={"variant_id": name}), "spec": spec})
        if len(jobs) >= a.most:
            break
    print(len(jobs), "layouts,", skipped, "refused", flush=True)
    groups: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for j in jobs:
        groups[(j["stage"], j["belt"])].append(j)

    # More about every machine: what it really is, so that wrong numbers are told apart from wrong rules
    plain = oracle._build_control_lua
    oracle._build_control_lua = lambda *k: plain(*k).replace(
        "x = rec.x, y = rec.y, recipe = rec.recipe,",
        "x = rec.x, y = rec.y, recipe = rec.recipe, speed = rec.ent.crafting_speed, prod = rec.ent.productivity_bonus, done = rec.ent.products_finished,",
    )

    def measure(batch: list[dict]) -> None:
        t = time.perf_counter()
        rep = oracle._verify_once([j["v"] for j in batch], batch[0]["cfg"], MEASURE, 600.0, WARMUP, None, False, {j["id"]: j["cfg"] for j in batch})
        if not rep["ok"]:
            print("failed:", rep["error"][-300:], flush=True)
            return
        by = {r["variant_id"]: r for r in rep["results"]}
        for j in batch:
            r = by[j["id"]]
            j["made"] = r["produced_in_window"] / r["measure_seconds"]
            j["real"], j["failed"] = r["real_items_per_sec"], r["failed_placements"]
            j["machines"] = [{k: m.get(k) for k in ("x", "y", "recipe", "speed", "prod", "done", "working_pct", "samples")} for m in r["machines"]]
        print(len(batch), batch[0]["stage"], batch[0]["belt"], f"{time.perf_counter() - t:.0f}s", flush=True)

    batches = [js[i : i + a.batch] for js in groups.values() for i in range(0, len(js), a.batch)]
    with ThreadPoolExecutor(a.games) as pool:
        list(pool.map(measure, batches))
    rows = [{k: x for k, x in j.items() if k not in ("cfg", "v")} for j in jobs if "real" in j]
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(rows), encoding="utf-8")
    print("saved", len(rows), "held", sum(r["held"] for r in rows), "below 97% of plan", sum(r["real"] < 0.97 * r["plan"] for r in rows))


if __name__ == "__main__":
    main()
