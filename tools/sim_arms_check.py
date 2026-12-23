"""Single inserters: the simulator against what Factorio recorded (benchmarks/sim/arms.json). `--rule near=0.1` tries a rule."""

from __future__ import annotations

import argparse
import json

from sim_arms import OUT, tests

from bp_studio.catalog import RESEARCH
from bp_studio.simulator import KINDS, _raw, run

STEP = 100.0  # an endless chest: a machine that makes this many at once


def spec(t: dict, stage: str) -> dict:
    res = RESEARCH[stage]
    out: dict = {"machines": [], "arms": [], "belts": [], "feeds": [], "exits": [], "product": "iron-plate", "warmup": 1200, "measure": 7200}
    for e in t["entities"]:
        raw = _raw(e["name"])
        if e.get("role") == "arm":
            bulk = bool(raw.get("bulk"))
            out["arms"].append({"x": e["x"], "y": e["y"], "dir": e["direction"] // 4, "reach": round(abs(raw["pickup_position"][1])), "turn": raw["rotation_speed"], "stretch": raw["extension_speed"],
                                "hand": 1 + (raw.get("stack_size_bonus") or 0) + (res.bulk if bulk else res.stack), "stack": 1 + res.belt_stack if e["name"] == "stack-inserter" else 1, "full": bool(raw.get("wait_for_full_hand"))})
        elif e["name"] in KINDS:
            out["belts"].append({"x": e["x"], "y": e["y"], "w": 1, "h": 1, "dir": e["direction"] // 4, "kind": KINDS[e["name"]], "enter": True, "speed": round(raw["speed"] * 256), "span": 0, "name": e["name"]})
    belts = {(b["x"], b["y"]) for b in out["belts"]}
    kind = t["id"].split("|")[1]
    arm = out["arms"][0]
    r = arm["reach"]
    first = min(belts) if belts else None
    if kind in ("moving-chest", "standing-chest"):
        out["feeds"] = [{"x": first[0], "y": first[1], "item": "iron-plate", "lane": 0}]
        if kind == "moving-chest":
            last = max(belts)
            out["exits"] = [{"x": last[0], "y": last[1], "way": [1, 0]}]
    if kind == "head-chest":
        y = max(y for _, y in belts)
        out["feeds"] = [{"x": 6, "y": y, "item": "iron-plate", "lane": 0}]
    if kind.startswith("chest-"):
        out["machines"].append({"x": 6, "y": r, "w": 1, "h": 1, "speed": 1.0, "energy": 1 / 60, "prod": 0.0, "needs": [], "makes": [["iron-plate", STEP]]})
    if kind.endswith("-chest"):
        out["machines"].append({"x": 6, "y": -r, "w": 1, "h": 1, "speed": 1.0, "energy": 1 / 60 / 40, "prod": 0.0, "needs": [["iron-plate", 1]], "makes": []})
        out["product"] = "got"
    if kind == "chest-belt":
        last = max(belts)
        out["exits"] = [{"x": last[0], "y": last[1], "way": [1, 0]}]
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rule", nargs="*", default=[])
    ap.add_argument("--all", action="store_true")
    a = ap.parse_args()
    truth = json.loads(OUT.read_text(encoding="utf-8"))
    rules = {k: float(x) if k == "tile" else int(x) for k, x in (r.split("=") for r in a.rule)}
    rows = []
    for stage, got in truth.items():
        rates = {g["id"]: g["rate"] for g in got}
        ts = tests()
        for t, o in zip(ts, run([spec(t, stage) for t in ts], 8, rules)):
            rate = o["outs"].get("iron-plate", 0.0) if t["id"].split("|")[1] == "chest-belt" else o["crafts"][-1] / 120
            rows.append((rate / rates[t["id"]] - 1, stage, t["id"], rates[t["id"]], rate))
    err = sorted(abs(r[0]) for r in rows)
    print(f"median {err[len(err) // 2]:.3f}  90% {err[int(len(err) * 0.9)]:.3f}  mean {sum(err) / len(err):.3f}  within 3%: {sum(e <= 0.03 for e in err)}/{len(err)}")
    for kind in ("chest-chest", "chest-belt", "moving-chest", "standing-chest", "head-chest"):
        some = [r[0] for r in rows if r[2].split("|")[1] == kind]
        print(f"  {kind:15} mean {sum(some) / len(some):+.3f}  mean size {sum(map(abs, some)) / len(some):.3f}")
    if a.all:
        for e, stage, name, real, rate in sorted(rows, key=lambda r: -abs(r[0]))[:45]:
            print(f"{e:+.3f} {stage:5} {name:52} game {real:7.3f} sim {rate:7.3f}")


if __name__ == "__main__":
    main()
