"""The same searches with the simulator and with the game alone, side by side, each from an empty memory.

    python tools/sim_search_check.py [task ids of benchmarks/suite] [--seconds 60] [--workers 4] [--out file.json]

Every result shown was measured in Factorio in both ways. `games`: how often Factorio was started, `game_sec`: for how long.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time


def one(task_id: str, seconds: float, workers: int) -> None:
    from bp_studio import oracle, suite
    from bp_studio.ranking import solve_fresh

    games: list[float] = []
    real = oracle.run_stoppable

    def counted(*a, **k):  # noqa: ANN002, ANN003, ANN202
        t0 = time.perf_counter()
        try:
            return real(*a, **k)
        finally:
            games.append(time.perf_counter() - t0)

    oracle.run_stoppable = counted
    task = next(t for t in suite.tasks() if t["id"] == task_id)
    r = solve_fresh({**suite.config(task), "cpu_workers": workers}, 1000, seconds)
    keep = {k: r.get(k) for k in ("status", "error", "area", "real", "reached", "measured", "machines", "seconds", "log")}
    print("RESULT " + json.dumps({"games": len(games), "game_sec": round(sum(games)), **keep}))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("tasks", nargs="*")
    ap.add_argument("--seconds", type=float, default=60.0)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--one", action="store_true", help=argparse.SUPPRESS)
    a = ap.parse_args()
    if a.one:
        return one(a.tasks[0], a.seconds, a.workers)
    from bp_studio import progress, suite

    rows = {}
    ids = a.tasks or [t["id"] for t in suite.tasks()]
    watched = progress.Run("check", "Search with the simulator and with the game alone",
                           [{"id": f"{t} {way}", "name": t, "group": way, "guess": a.seconds + 60} for t in ids for way in ("simulator", "game")], 2)
    for t in ids:
        runs = {}
        for way in ("simulator", "game"):
            watched.begin(f"{t} {way}")
            env = {k: v for k, v in os.environ.items() if k != "BP_STUDIO_SIMULATOR"} | ({"BP_STUDIO_SIMULATOR": "0"} if way == "game" else {})
            runs[way] = subprocess.Popen([sys.executable, __file__, t, "--one", "--seconds", str(a.seconds), "--workers", str(a.workers)],
                                         env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        rows[t] = {}
        for way, p in runs.items():
            out, err = p.communicate()
            got = next((json.loads(line[7:]) for line in out.splitlines() if line.startswith("RESULT ")), {"error": err[-1500:]})
            rows[t][way] = got
            watched.end(f"{t} {way}", "passed" if got.get("reached") else "failed", error=got.get("error") or "", area=got.get("area"), real=got.get("real"))
            print(f"{t:24} {way:10}", {k: got.get(k) for k in ("area", "real", "reached", "seconds", "games", "game_sec")}, got.get("error") or "", flush=True)
        if a.out:
            a.out.write_text(json.dumps(rows, indent=1), encoding="utf-8")
    watched.finish()


if __name__ == "__main__":
    main()
