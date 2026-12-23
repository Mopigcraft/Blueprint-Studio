"""The layout the app shows first, in two copies of the program side by side: area, rate in the game, belts beyond what is needed.

    python tools/belts_check.py <folder of the older copy> [task ids] [--seconds 60] [--workers 4] [--out file.json]

`area` is the first layout of the list (what the user sees), `smallest` the smallest one that reached its rate.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent.parent


def one(task_id: str, seconds: float, workers: int) -> None:
    from bp_studio import suite
    from bp_studio.models import StudioConfig
    from bp_studio.oracle import reaches_rate
    from bp_studio.sessions import SESSION_MANAGER, SimRequest

    if importlib.util.find_spec("bp_studio.feeds") is None:  # the older copy cannot count belts: count with this one
        spec = importlib.util.spec_from_file_location("bp_studio.feeds", HERE / "src/bp_studio/feeds.py")
        feeds = importlib.util.module_from_spec(spec)
        sys.modules["bp_studio.feeds"] = feeds
        spec.loader.exec_module(feeds)
    from bp_studio.feeds import extra_belts

    task = next(t for t in suite.tasks() if t["id"] == task_id)
    cfg = StudioConfig(**{**suite.config(task), "cpu_workers": workers})
    t0 = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="bp-belts-", ignore_cleanup_errors=True) as work:
        key = SESSION_MANAGER.start_simulation(SimRequest(config=cfg, max_time_sec=seconds, save_result=False, warm_start=False, seed=1000, cells_dir=work))
        while (sim := SESSION_MANAGER.get_sim(key)).status in ("running", "verifying"):
            time.sleep(1)
    with sim.lock:
        shown = list(sim.variants)
    good = lambda v: v.real_items_per_sec is not None and reaches_rate(v.real_items_per_sec, cfg.target_items_per_sec)  # noqa: E731
    out = {"status": sim.status, "error": sim.error or "", "seconds": round(time.perf_counter() - t0, 1), "log": [str(x) for x in list(sim.event_log)[-25:]]}
    if shown:
        v = shown[0]
        out |= {"id": v.variant_id, "area": v.area, "size": f"{v.tile_width}x{v.tile_height}", "real": v.real_items_per_sec, "reached": good(v),
                "extra": extra_belts(v), "smallest": min((x.area for x in shown if good(x)), default=None),
                "list": [(x.variant_id, x.area, x.real_items_per_sec, extra_belts(x)) for x in shown]}
    print("RESULT " + json.dumps(out))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("older")
    ap.add_argument("tasks", nargs="*")
    ap.add_argument("--seconds", type=float, default=60.0)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--one", action="store_true", help=argparse.SUPPRESS)
    a = ap.parse_args()
    if a.one:
        return one(a.tasks[0], a.seconds, a.workers)
    from bp_studio import suite

    rows: dict[str, dict] = {}
    for t in a.tasks or [t["id"] for t in suite.tasks()]:
        runs = {
            way: subprocess.Popen(
                [sys.executable, __file__, a.older, t, "--one", "--seconds", str(a.seconds), "--workers", str(a.workers)],
                cwd=folder, env=os.environ | {"PYTHONPATH": str(Path(folder) / "src")}, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            for way, folder in (("before", a.older), ("after", str(HERE)))
        }
        rows[t] = {}
        for way, p in runs.items():
            out, err = p.communicate()
            got = next((json.loads(x[7:]) for x in out.splitlines() if x.startswith("RESULT ")), {"error": err[-1500:]})
            rows[t][way] = got
            print(f"{t:24} {way:7}", {k: got.get(k) for k in ("area", "size", "real", "reached", "extra", "smallest", "seconds")}, got.get("error") or "", flush=True)
        if a.out:
            a.out.write_text(json.dumps(rows, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
