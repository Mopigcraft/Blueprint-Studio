"""Compares the simulator with Factorio on what `sim_truth_more.py` measured: `fluids` or `whole`.

    python tools/sim_check_more.py fluids|whole [--held] [--worst 15] [--rule tile=0.6 ...]

`--held` looks at the layouts set aside; use it once the rules are final, never to tune them.
"""

from __future__ import annotations

import argparse
import time

from sim_check import judge, simulate
from sim_truth_more import load

from bp_studio.oracle import reaches_rate
from bp_studio.simulator import verdict


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=("fluids", "whole"))
    ap.add_argument("--held", action="store_true")
    ap.add_argument("--worst", type=int, default=15)
    ap.add_argument("--rule", nargs="*", default=[])
    a = ap.parse_args()
    rows = [r for r in load(a.what) if r["held"] == a.held and not r["failed"]]
    t = time.perf_counter()
    out = simulate(rows, {k: float(x) if k == "tile" else int(x) for k, x in (r.split("=") for r in a.rule)})
    print(judge(rows, out), f"{time.perf_counter() - t:.1f}s")
    for how in sorted({r["how"] for r in rows}):
        pick = [(r, o) for r, o in zip(rows, out) if r["how"] == how]
        print(f"  {how:9}", judge([r for r, _ in pick], [o for _, o in pick]))
    told = [(verdict(o["rate"], r["plan"]), reaches_rate(r["real"], r["plan"])) for r, o in zip(rows, out)]
    print("verdict:", {v: f"{sum(t[0] == v for t in told)}, in the game {sum(t == (v, True) for t in told)} work" for v in ("yes", "close", "no")})
    for r, o in zip(rows, out):
        if reaches_rate(o["rate"], r["plan"]) != reaches_rate(r["real"], r["plan"]):
            print(f"  WRONG {r['id']} {r['from'][:44]:44} {r['how']:9} plan {r['plan']:.3f} game {r['real']:.3f} sim {o['rate']:.3f}")
    for r, o in sorted(zip(rows, out), key=lambda p: -abs(p[1]["rate"] - p[0]["real"]) / max(p[0]["real"], 1e-3))[: a.worst]:
        print(f"{r['id']} {r['from'][:44]:44} {r['how']:9} plan {r['plan']:.3f} game {r['real']:.3f} (made {r['made']:.3f}) sim {o['rate']:.3f} (made {o['made']:.3f}) machines {len(r['machines'])} blocked {r['blocked']}")


if __name__ == "__main__":
    main()
