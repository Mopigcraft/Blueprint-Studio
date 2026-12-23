"""Compares the simulator with Factorio on rows with things that spoil (tools/sim_truth_spoil.py), before and after a standstill.

    python tools/sim_check_spoil.py [--held] [--worst 12]

`--held` looks at the layouts set aside; use it once the rules are final, never to tune them.
"""

from __future__ import annotations

import argparse
import time

from sim_truth_more import load
from sim_truth_spoil import MEASURE, WARMUP

from bp_studio.catalog import research_of
from bp_studio.models import BlueprintVariant, StudioConfig
from bp_studio.oracle import reaches_rate
from bp_studio.simulator import after_of, rate_of, run, spec_of, verdict


def final(plan: float, before: float, after: float) -> float:
    """The rate that counts, as `oracle._count_standstill` has it."""
    return before if not before or reaches_rate(after, min(plan, before)) else after


def described(r: dict) -> dict:
    """The layout of a recorded row as the simulator reads it."""
    cfg = StudioConfig.model_validate(r["cfg"])
    return spec_of(BlueprintVariant.model_validate(r["layout"]), cfg, research_of(cfg), WARMUP, MEASURE)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--held", action="store_true")
    ap.add_argument("--worst", type=int, default=12)
    a = ap.parse_args()
    rows = [r for r in load("spoil") if r["held"] == a.held and not r["failed"]]
    specs = [described(r) for r in rows]
    t = time.perf_counter()
    out = run(specs, 10)
    print(len(rows), "layouts", f"{time.perf_counter() - t:.1f}s")
    seen = []
    for r, s, o in zip(rows, specs, out):
        # rows without any arm for spoilage are not tested for a standstill by the program itself, but the game did it here
        after = after_of(s, o)
        before = rate_of({**s}, {**o, "after": None})
        seen.append((r, before, before if after is None else after, final(r["plan"], r["real"], r["after"]), rate_of(s, o), after is None))
    for how in ["", *sorted({r["how"] for r in rows})]:
        pick = [x for x in seen if x[0]["how"] == how or not how]
        n = len(pick)
        off = sorted(abs(x[1] - x[0]["real"]) / max(x[0]["real"], 1e-3) for x in pick)
        told = [(verdict(x[4], x[0]["plan"]), reaches_rate(x[3], x[0]["plan"])) for x in pick]
        print(f"{how or 'all':19} n {n:3} before: median {off[n // 2]:.1%} within 3% {sum(e <= 0.03 for e in off)} within 10% {sum(e <= 0.1 for e in off)}"
              f" | after: within 10% {sum(abs(x[2] - x[0]['after']) <= 0.1 * max(x[0]['after'], x[0]['plan'] * 0.1) for x in pick)}"
              f" | works in the game {sum(g for _, g in told)}, yes {sum(v == 'yes' for v, _ in told)} (wrong {sum(t == ('yes', False) for t in told)}),"
              f" no {sum(v == 'no' for v, _ in told)} (wrong {sum(t == ('no', True) for t in told)}), close {sum(v == 'close' for v, _ in told)}")
    for r, b, af, real, sim, _ in seen:
        if (v := verdict(sim, r["plan"])) != "close" and (v == "yes") != reaches_rate(real, r["plan"]):
            print(f"  WRONG {r['id']} {r['recipe'][:24]:24} {r['how']:18} plan {r['plan']:.2f} game {r['real']:.2f} -> {r['after']:.2f} sim {b:.2f} -> {af:.2f}")
    seen.sort(key=lambda x: -abs(x[4] - x[3]) / x[0]["plan"])
    for r, b, af, _, _, none in seen[: a.worst]:
        print(f"{r['id']} {r['recipe'][:24]:24} {r['how']:18} plan {r['plan']:.2f} game {r['real']:.2f} -> {r['after']:.2f} sim {b:.2f} -> {af:.2f}{' (not tested)' if none else ''} fouled {r['fouled']} waste {r['waste']}")


if __name__ == "__main__":
    main()
