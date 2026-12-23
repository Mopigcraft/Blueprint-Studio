"""Compares the simulator with what Factorio measured (benchmarks/sim/truth.json).

    python tools/sim_check.py [--held] [--worst 12] [--rule grab=2 ...]

`--held` looks at the layouts set aside; use it once the rules are final, never to tune them.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import time

from bp_studio.oracle import reaches_rate
from bp_studio.simulator import rate_of, run

TRUTH = Path(__file__).resolve().parents[1] / "benchmarks" / "sim" / "truth.json"


def judge(rows: list[dict], out: list[dict]) -> dict:
    """`passed`: layouts the simulator says reach the plan; `wrong_yes`: of those, the ones that do not in the game."""
    err = [abs(o["rate"] - r["real"]) / max(r["real"], 1e-3) for r, o in zip(rows, out)]
    yes = [(r, o) for r, o in zip(rows, out) if reaches_rate(o["rate"], r["plan"])]
    game = [reaches_rate(r["real"], r["plan"]) for r in rows]
    s = sorted(err)
    return {
        "n": len(rows), "works_in_game": sum(game), "within_1%": sum(e <= 0.01 for e in err), "within_3%": sum(e <= 0.03 for e in err), "within_10%": sum(e <= 0.1 for e in err),
        "median_error": round(s[len(s) // 2], 4), "passed": len(yes), "wrong_yes": sum(not reaches_rate(r["real"], r["plan"]) for r, _ in yes),
        "wrong_no": sum(g and not reaches_rate(o["rate"], r["plan"]) for g, r, o in zip(game, rows, out)),
    }


def simulate(rows: list[dict], rules: dict[str, float]) -> list[dict]:
    out = run([r["spec"] for r in rows], 8, rules)
    for r, o in zip(rows, out):
        o["rate"] = rate_of(r["spec"], o)
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--held", action="store_true")
    ap.add_argument("--worst", type=int, default=12)
    ap.add_argument("--rule", nargs="*", default=[])
    a = ap.parse_args()
    rows = [r for r in json.loads(TRUTH.read_text(encoding="utf-8")) if r["held"] == a.held and not r["failed"]]
    t = time.perf_counter()
    out = simulate(rows, {k: float(x) if k == "tile" else int(x) for k, x in (r.split("=") for r in a.rule)})
    sec = time.perf_counter() - t
    print(judge(rows, out), f"{sec:.1f}s")
    for how in sorted({r["how"] for r in rows}):
        pick = [(r, o) for r, o in zip(rows, out) if r["how"] == how]
        print(f"  {how:9}", judge([r for r, _ in pick], [o for _, o in pick]))
    bad_speed = sum(abs(m["speed"] - s["speed"]) > 0.01 * s["speed"] or abs(m["prod"] - s["prod"]) > 0.005 for r in rows for m, s in zip(r["machines"], r["spec"]["machines"]))
    print("machines with another speed or productivity than in the game:", bad_speed)
    for r, o in sorted(zip(rows, out), key=lambda p: -abs(p[1]["rate"] - p[0]["real"]) / max(p[0]["real"], 1e-3))[: a.worst]:
        arms = sorted({(x["hand"], round(x["turn"], 3)) for x in r["spec"]["arms"]})
        print(f"{r['id']} {r['recipe'][:26]:26} {r['how']:8} {r['stage']:5} plan {r['plan']:.3f} game {r['real']:.3f} sim {o['rate']:.3f} machines {len(r['machines'])} arms {arms}")


if __name__ == "__main__":
    main()
