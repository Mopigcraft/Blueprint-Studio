"""An inserter close to where things come onto a belt: how much does it take? -> benchmarks/sim/near.json

The game test puts things on an entry with a loader. The inserter stands 0 to 3 tiles behind it, the belt ends 0 to 3 tiles further.

    python tools/sim_near.py          compares the simulator with what was recorded
    python tools/sim_near.py record   records in Factorio
"""
from __future__ import annotations

import json
import sys

import sim_arms
from sim_arms import ARMS, BELTS

from bp_studio.catalog import RESEARCH
from bp_studio.simulator import KINDS, _raw, run

OUT = sim_arms.OUT.with_name("near.json")


def tests() -> list[dict]:
    out = []
    for arm in ARMS:
        r = 2 if arm.startswith("long") else 1
        for belt, loader in BELTS.items():
            for d in range(4):
                for tail in (0, 1, 3):
                    ents = [{"name": arm, "x": 6, "y": 0, "direction": 8, "role": "arm"}, {"name": "steel-chest", "x": 6, "y": -r, "role": "sink"},
                            {"name": "infinity-chest", "x": 3 - d, "y": r, "fill": True}, {"name": loader, "x": 4 - d, "y": r, "sx": 0.5, "direction": 4, "type": "output"},
                            *[{"name": belt, "x": x, "y": r, "direction": 4} for x in range(6 - d, 7 + tail)]]
                    out.append({"id": f"{arm}|moving-chest|{belt}|{d}|{tail}", "entities": ents, "from": 6 - d, "to": 6 + tail, "r": r})
    return out


def spec(t: dict, stage: str) -> dict:
    res = RESEARCH[stage]
    arm, _, belt, *_ = t["id"].split("|")
    raw, rb = _raw(arm), _raw(belt)
    bulk = bool(raw.get("bulk"))
    return {
        "machines": [{"x": 6, "y": -t["r"], "w": 1, "h": 1, "speed": 1.0, "energy": 1 / 60, "prod": 0.0, "needs": [["iron-plate", 100]], "makes": []}],
        "arms": [{"x": 6, "y": 0, "dir": 2, "reach": t["r"], "turn": raw["rotation_speed"], "stretch": raw["extension_speed"],
                  "hand": 1 + (raw.get("stack_size_bonus") or 0) + (res.bulk if bulk else res.stack), "stack": 1, "full": bool(raw.get("wait_for_full_hand"))}],
        "belts": [{"x": x, "y": t["r"], "w": 1, "h": 1, "dir": 1, "kind": KINDS[belt], "enter": True, "speed": round(rb["speed"] * 256), "span": 0, "name": belt} for x in range(t["from"], t["to"] + 1)],
        "feeds": [{"x": t["from"], "y": t["r"], "item": "iron-plate", "lane": 0}], "exits": [], "product": "iron-plate", "warmup": 1200, "measure": 7200,
    }


def main() -> None:
    if sys.argv[1:] == ["record"]:
        sim_arms.tests = tests
        OUT.write_text(json.dumps({s: [{"id": r["id"], "rate": r["rate"]} for r in sim_arms.record(s)] for s in ("early", "space")}), encoding="utf-8")
    truth = json.loads(OUT.read_text(encoding="utf-8"))
    for stage, rows in truth.items():
        game = {r["id"]: r["rate"] for r in rows}
        ts = tests()
        sims = {t["id"]: o["moved"][0] for t, o in zip(ts, run([spec(t, stage) for t in ts]))}
        for arm in ARMS:
            for belt in BELTS:
                print(f"{stage:5} {arm[:12]:12} {belt[:8]:8}", "  ".join(" ".join(f"{sims[k]/max(game[k],.001):.2f}" for tail in (0, 1, 3) for k in [f"{arm}|moving-chest|{belt}|{d}|{tail}"]) for d in range(4)), f"  game {game[f'{arm}|moving-chest|{belt}|0|0']:.2f} {game[f'{arm}|moving-chest|{belt}|3|3']:.2f}")


if __name__ == "__main__":
    main()
