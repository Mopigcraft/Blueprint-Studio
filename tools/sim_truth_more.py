"""Measures in Factorio what `sim_truth.py` left out: cells that make a fluid, and whole factories from saved results.
The saves are only read. Every layout is measured as it is and once more with a fault made on purpose.

    python tools/sim_truth_more.py fluids <folder of cells>    -> benchmarks/sim/fluids.json.gz
    python tools/sim_truth_more.py whole <folder of saves>     -> benchmarks/sim/whole.json.gz
    --again: only builds the descriptions for the simulator anew, the measured numbers stay
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import gzip
import hashlib
import json
import re
from pathlib import Path
import random
import time

from sim_truth import MEASURE, faulty, stage_of

from bp_studio import oracle
from bp_studio.catalog import get_recipe, research_of
from bp_studio.cell_store import layout_hash
from bp_studio.models import BlueprintVariant, StudioConfig
from bp_studio.simulator import Unsupported, spec_of

FOLDER = Path(__file__).resolve().parents[1] / "benchmarks" / "sim"


def load(name: str) -> list[dict]:
    f = FOLDER / f"{name}.json.gz"
    return json.loads(gzip.decompress(f.read_bytes())) if f.exists() else []


def save(name: str, rows: list[dict]) -> None:
    (FOLDER / f"{name}.json.gz").write_bytes(gzip.compress(json.dumps(rows).encode(), mtime=0))


def machines(v: BlueprintVariant) -> list[str]:
    return [e.recipe for e in v.entities if e.recipe]


def pipe_gone(v: BlueprintVariant, rng: random.Random) -> tuple[str, BlueprintVariant] | None:
    """A layout with a hole in its pipes."""
    pipes = [i for i, e in enumerate(v.entities) if e.name == "pipe" and not e.icon_name]
    if not pipes:
        return None
    ents = list(v.entities)
    del ents[rng.choice(pipes)]
    return "pipe_gone", v.model_copy(update={"entities": ents})


def cells(folder: Path) -> list[tuple[str, BlueprintVariant, StudioConfig]]:
    out = []
    for f in sorted(folder.glob("*.json")):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
            v = BlueprintVariant.model_validate(data["layouts"][0])
        except (ValueError, KeyError, IndexError):
            continue
        if data.get("real") is None or not any(k == "fluid" for r in machines(v) for _, _, k in get_recipe(r).results):
            continue
        belts = [e.name for e in v.entities if e.name in oracle.BELT_NAMES]
        tier = max(belts, key=lambda n: oracle.BELTS[n].items_per_sec, default="turbo-transport-belt")
        out.append((f.stem, v, StudioConfig(target_recipe=v.stages[-1].recipe_name, target_items_per_sec=min(240.0, max(0.001, v.items_per_sec)), belt_tier=tier, research=stage_of(v))))
    return out


def saves(folder: Path) -> list[tuple[str, BlueprintVariant, StudioConfig]]:
    out = []
    for f in sorted(folder.glob("*.json")):
        data = json.loads(f.read_text(encoding="utf-8"))
        try:
            out.append((f.stem, BlueprintVariant.model_validate(data["layout"]), StudioConfig.model_validate(data["settings"]["config"])))
        except (ValueError, KeyError) as e:
            print("not read:", f.stem, type(e).__name__)
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=("fluids", "whole"))
    ap.add_argument("folder", type=Path)
    ap.add_argument("--games", type=int, default=2)
    ap.add_argument("--batch", type=int, default=400, help="machines in one game")
    ap.add_argument("--largest", type=int, default=400, help="machines in one factory")
    ap.add_argument("--again", action="store_true")
    a = ap.parse_args()
    old = {r["id"]: r for r in load(a.what)}
    rng = random.Random(11)
    jobs, seen = [], set()
    for name, v, cfg in cells(a.folder) if a.what == "fluids" else saves(a.folder):
        if layout_hash(v) in seen or len(machines(v)) > a.largest:
            continue
        seen.add(layout_hash(v))
        bad = pipe_gone(v, rng) if a.what == "fluids" and rng.random() < 0.5 else faulty(v, rng)
        for how, w in [("as made", v)] + ([bad] if bad else []):
            warm = 72_000 if len(machines(v)) > 18 else 28_800
            try:
                spec = spec_of(w, cfg, research_of(cfg), warm, MEASURE)
            except (Unsupported, KeyError) as e:
                print("refused:", name, how, repr(e))
                continue
            held = int(hashlib.sha1(layout_hash(v).encode()).hexdigest(), 16) % 3 == 0  # a layout and its faulty twin stay together
            jobs.append({"id": layout_hash(w), "from": re.sub(r"^[\d-]+_\d{6}_", "", name), "how": how, "stage": str(research_of(cfg)), "belt": cfg.belt_tier, "held": held, "plan": v.items_per_sec, "recipe": cfg.target_recipe,
                         "cfg": cfg, "v": w.model_copy(update={"variant_id": layout_hash(w)}), "spec": spec})
    todo = [j for j in jobs if j["id"] not in old]
    print(len(jobs), "layouts,", len(todo), "to measure,", sum(len(machines(j["v"])) for j in todo), "machines", flush=True)
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for j in sorted(todo, key=lambda j: len(machines(j["v"]))):
        groups[(j["stage"], j["belt"], j["spec"]["warmup"])].append(j)
    batches: list[list[dict]] = []
    for js in groups.values():
        n = 10**9
        for j in js:
            k = len(machines(j["v"]))
            if n + k > a.batch or len(batches[-1]) >= 30:
                batches.append([])
                n = 0
            batches[-1].append(j)
            n += k

    def measure(batch: list[dict]) -> None:
        t = time.perf_counter()
        rep = oracle._verify_once([j["v"] for j in batch], batch[0]["cfg"], MEASURE, 1500.0, batch[0]["spec"]["warmup"], None, False, {j["id"]: j["cfg"] for j in batch})
        if not rep["ok"]:
            print("failed:", rep["error"][-300:], flush=True)
            return
        by = {r["variant_id"]: r for r in rep["results"]}
        for j in batch:
            r = by[j["id"]]
            old[j["id"]] = {"made": r["produced_in_window"] / r["measure_seconds"], "real": r["real_items_per_sec"], "failed": r["failed_placements"], "blocked": r["blocked"],
                            "machines": [{k: m.get(k) for k in ("x", "y", "recipe", "working_pct", "samples")} for m in r["machines"]]}
        print(len(batch), "layouts", sum(len(machines(j["v"])) for j in batch), "machines", batch[0]["stage"], batch[0]["belt"], f"{time.perf_counter() - t:.0f}s", flush=True)
        write()

    keep = ("made", "real", "failed", "blocked", "machines")

    def write() -> None:
        save(a.what, [{**{k: x for k, x in j.items() if k not in ("cfg", "v")}, **{k: old[j["id"]][k] for k in keep}} for j in jobs if j["id"] in old])

    if not a.again:
        with ThreadPoolExecutor(a.games) as pool:
            list(pool.map(measure, sorted(batches, key=lambda b: sum(len(machines(j["v"])) for j in b))))
    write()
    rows = load(a.what)
    print("saved", len(rows), "held", sum(r["held"] for r in rows), "below 97% of plan", sum(r["real"] < 0.97 * r["plan"] for r in rows), "with failed placements", sum(r["failed"] > 0 for r in rows))


if __name__ == "__main__":
    main()
