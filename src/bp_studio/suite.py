"""Fixed tests measured in Factorio with every version: no other people's layouts, only numbers that can be checked.

    python -m bp_studio.suite run [--only plastic batteries] [--seconds 300]   -> benchmarks/suite/versions/<version>.json
    python -m bp_studio.suite floor                                            -> the floor of every task

For every task (`benchmarks/suite/tasks.json`):
- area of the best layout that reached the rate in the game,
- its floor: the area of the machines alone, as the plan needs them; no layout can be smaller, so area / floor
  says how much room belts, inserters, poles and beacons take (1.0 would be machines touching with nothing else),
- rate measured in the game against the plan, power.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from bp_studio import __version__
from bp_studio.paths import HOME

FOLDER = HOME / "benchmarks" / "suite"
TASKS = Path(__file__).resolve().parents[2] / "benchmarks" / "suite" / "tasks.json"


def tasks() -> list[dict[str, Any]]:
    return json.loads(TASKS.read_text(encoding="utf-8"))["tasks"]


def config(task: dict[str, Any]) -> dict[str, Any]:
    """The settings of the app for one task."""
    from bp_studio.models import MachinePreferences

    return {
        "target_recipe": task["target_recipe"],
        "target_items_per_sec": task["target_items_per_sec"],
        "supply": {"planet_preset": "exact", "external_items": task["external_items"]},
        "machines": MachinePreferences(**task.get("machines", {})).model_dump(),
        "module_preset": task["module_preset"],
        "beacon_strategy": task["beacon_strategy"],
        "belt_tier": task["belt_tier"],
        "inserter_tier": task["inserter_tier"],
        "quality": "normal",
        "research": "auto",
    }


def floor(task: dict[str, Any]) -> dict[str, Any]:
    """Area of the machines alone, as many as the plan needs for the rate."""
    from bp_studio.models import StudioConfig
    from bp_studio.planner import solve_production_dag

    dag = solve_production_dag(StudioConfig(**config(task)))
    machines = sum(s.machine_count for s in dag.stages)
    area = sum(s.machine_count * s.machine.width * s.machine.height for s in dag.stages)
    return {"floor": area, "plan_machines": machines}


def version_file(version: str = __version__) -> Path:
    return FOLDER / "versions" / f"{version}.json"


def run(only: list[str] | None = None, max_time_sec: float = 300.0) -> dict[str, Any]:
    """Every task with this version; tasks not asked for keep their earlier result."""
    from bp_studio.ranking import _write, solve_fresh

    path = version_file()
    out = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {"version": __version__, "cases": []}
    cases = {c["id"]: c for c in out.get("cases") or []}
    order = [t["id"] for t in tasks()]
    for i, task in enumerate(tasks()):
        if only and task["id"] not in only:
            continue
        result = solve_fresh(config(task), 1_000 + i, max_time_sec)
        if result.get("status") == "stopped":
            print(task["id"], "stopped by another search; the earlier result stays", flush=True)
            break
        case = {"id": task["id"], "task": task, "seed": 1_000 + i, **floor(task), **result}
        if case.get("area"):
            case["times_floor"] = round(case["area"] / max(1, case["floor"]), 2)
        cases[task["id"]] = case
        print(task["id"], {k: case.get(k) for k in ("area", "floor", "times_floor", "real", "estimated", "reached", "seconds")}, flush=True)
        out.update(version=__version__, date=datetime.now(timezone.utc).strftime("%Y-%m-%d"),
                   machine=f"{platform.processor() or platform.machine()}, {os.cpu_count()} threads",
                   cases=[cases[k] for k in order if k in cases])
        path.parent.mkdir(parents=True, exist_ok=True)
        _write(path, json.dumps(out, ensure_ascii=False, indent=1))
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", choices=("run", "floor"))
    ap.add_argument("--only", nargs="*", help="only these task ids")
    ap.add_argument("--seconds", type=float, default=300.0, help="longest search per task")
    a = ap.parse_args()
    if a.what == "floor":
        for t in tasks():
            if not a.only or t["id"] in a.only:
                print(t["id"], floor(t))
    else:
        run(a.only, a.seconds)


if __name__ == "__main__":
    main()
