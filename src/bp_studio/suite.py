"""Fixed tests measured in Factorio with every version: no other people's layouts, only numbers that can be checked.

    python -m bp_studio.suite run [--only plastic batteries] [--seconds 300] [--seeds 2] [--parts 2] [--threads 4] [--again]
                                                                               -> benchmarks/suite/versions/<version>.json
    python -m bp_studio.suite report [versionA [versionB]]                     the results, two versions side by side
    python -m bp_studio.suite floor                                            the floor of every task

For every task (`benchmarks/suite/tasks.json`, one line each; `kind` says what is done, `KINDS` below):
- area of the best layout that reached the rate in the game,
- its floor: the area of the machines alone, as the plan needs them; no layout can be smaller, so area / floor
  says how much room belts, inserters, poles and beacons take (1.0 would be machines touching with nothing else),
- rate measured in the game against the plan, power.

One run says little (the same task has given 420 and 513 tiles), so every task is run with several seeds. Each run of a
task and seed is saved on its own as soon as it ends: a run that was interrupted goes on where it stopped.
Every run is its own process. BP_SUITE_QUEUE (empty by default) is a command put in front of that process, for a
computer that other work shares, e.g. BP_SUITE_QUEUE="python C:/somewhere/queue.py": the wait is not search time.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import shlex
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from bp_studio import __version__, progress
from bp_studio.paths import HOME

FOLDER = HOME / "benchmarks" / "suite"
TASKS = Path(__file__).resolve().parents[2] / "benchmarks" / "suite" / "tasks.json"
FIRST_SEED = 1_000
SEED_STEP = 100  # seed k of the task at place i: 1000 + i + 100 k, so the first one is what older versions used
CORES_LEFT = 4  # the first logical cores stay with the rest of the computer (`cpu_limit`)
UNIT_TIMEOUT = 1_800.0  # beyond the search itself: a run that hangs must not hold the whole suite


def tasks() -> list[dict[str, Any]]:
    return json.loads(TASKS.read_text(encoding="utf-8"))["tasks"]


def config(task: dict[str, Any]) -> dict[str, Any]:
    """The settings of the app for one task."""
    from bp_studio.models import MachinePreferences

    return {
        "target_recipe": task["target_recipe"],
        "target_items_per_sec": task["target_items_per_sec"],
        "supply": {"planet_preset": task.get("planet_preset", "exact"), "external_items": task["external_items"]},
        "machines": MachinePreferences(**task.get("machines", {})).model_dump(),
        "module_preset": task["module_preset"],
        "beacon_strategy": task["beacon_strategy"],
        "belt_tier": task["belt_tier"],
        "inserter_tier": task["inserter_tier"],
        "quality": "normal",
        "research": "auto",
    }


# ---------------------------------------------------------------- the kinds of tasks
# A kind has a floor (no game) and a run. A run returns `planned`, `real` (in `unit`), `area`, `reached`, or a
# `status` of "stopped"/"gone" when there is nothing worth keeping.


def _rows_only(task: dict[str, Any]) -> bool:
    """Furnaces that burn fuel: rows with one shape, nothing to search for."""
    return task.get("machines", {}).get("furnace") in ("stone-furnace", "steel-furnace")


def steady(task: dict[str, Any]) -> bool:
    """The seed changes nothing here, so one run says it all."""
    from bp_studio.loops import is_loop

    return task.get("kind") in ("mall", "own") or _rows_only(task) or is_loop(task.get("target_recipe", ""))


def _search_floor(task: dict[str, Any]) -> dict[str, Any]:
    from bp_studio.models import StudioConfig
    from bp_studio.planner import solve_production_dag
    from bp_studio.smelting import rows_for

    if _rows_only(task):
        v = rows_for(StudioConfig(**config(task)))
        assert v is not None
        machines = [e for e in v.entities if e.name == task["machines"]["furnace"]]
        return {"floor": sum(e.width * e.height for e in machines), "plan_machines": len(machines)}
    dag = solve_production_dag(StudioConfig(**config(task)))
    machines = sum(s.machine_count for s in dag.stages)
    area = sum(s.machine_count * s.machine.width * s.machine.height for s in dag.stages)
    return {"floor": area, "plan_machines": machines}


def _search_run(task: dict[str, Any], seed: int, seconds: float, threads: int) -> dict[str, Any]:
    from bp_studio.ranking import solve_fresh

    out = solve_fresh(config(task) | {"cpu_workers": threads}, seed, seconds)
    return {**out, "planned": task["target_items_per_sec"], "unit": "/s"}


def _mall_request(task: dict[str, Any], seconds: float) -> Any:
    from bp_studio.mall import MallProduct, MallRequest

    spec = dict(task["mall"])
    names = spec.pop("products")
    return MallRequest(products=[MallProduct(recipe=n) for n in names], search_sec=min(60.0, seconds), **spec)


def _mall_floor(task: dict[str, Any]) -> dict[str, Any]:
    from bp_studio.mall import build

    built = build(_mall_request(task, 0.0))
    return {"floor": 9 * len(built["machines"]), "plan_machines": len(built["machines"])}


def _mall_run(task: dict[str, Any], seed: int, seconds: float, threads: int) -> dict[str, Any]:
    """The rate of a mall is its chests: how many the game saw full, of those planned. `seed` changes nothing here."""
    from bp_studio.mall import build, verify

    req = _mall_request(task, seconds)
    built = build(req)
    if not built.get("ok"):
        return {"status": "done", "error": str(built.get("error")), "reached": False}
    res = verify(built, req.fill_minutes)
    products = sum(1 for p in task["mall"]["products"] if p not in built["problems"])
    full = res.get("full_count")
    return {
        "status": "done", "error": res.get("error") or "", "area": built["area"], "width": built["width"], "height": built["height"],
        "machines": len(built["machines"]), "planned": products, "real": full or 0, "unit": " chests", "measured": full is not None,
        "reached": bool(res.get("ok")) and full == products, "all_full_min": res.get("all_full_min"),
        "plan_full_min": built.get("fill_minutes"), "problems": built["problems"], "bp": built["whole"],
    }


def _own_text(task: dict[str, Any]) -> str:
    return (TASKS.parent / task["file"]).read_text(encoding="utf-8").strip()


def _own_floor(task: dict[str, Any]) -> dict[str, Any]:
    from bp_studio import own
    from bp_studio.catalog import MACHINES

    machines = [e for e in own.read(_own_text(task)).entities if e.name in MACHINES]
    return {"floor": sum(e.width * e.height for e in machines), "plan_machines": len(machines)}


def _own_run(task: dict[str, Any], seed: int, seconds: float, threads: int) -> dict[str, Any]:
    """Make the blueprint smaller the way the page does. Planned is what the game measures of it as it was, real what
    the game measures of the smaller one. `seed` changes nothing here."""
    from bp_studio import own
    from bp_studio.oracle import reaches_rate
    from bp_studio.own_job import OwnJob, OwnRequest, in_game

    text = _own_text(task)
    req = OwnRequest(text=text, goal="smaller", seconds=max(5, min(300, round(seconds))))
    job = OwnJob(req, "suite", lambda v, cfg: {"entities": []})
    job.run()
    if job.error or job.refused:
        return {"status": "done", "error": job.error or str(job.refused), "reached": False}
    before, after = job.before, job.after
    nothing_smaller = not after or bool(after.get("none"))
    if nothing_smaller:  # the original is then what the player keeps
        o = own.read(text)
        rates, why = in_game(o, [("before", own.encode({"blueprint": o.bp}), o.entities)])
        planned = real = rates.get("before")
        after = before
    else:
        planned, real, why = before["real"], after["real"], after.get("game_error")
    return {
        "status": "done", "error": why or ("nothing smaller was found" if nothing_smaller else ""), "area": after["area"],
        "width": after["width"], "height": after["height"], "area_before": before["area"], "planned": planned, "real": real, "unit": "/s",
        "estimated": after["rate"], "power_mw": after.get("power_mw"), "measured": real is not None,
        "reached": bool(planned) and real is not None and reaches_rate(real, planned), "bp": after.get("blueprint") or text,
    }


KINDS = {"search": (_search_floor, _search_run), "mall": (_mall_floor, _mall_run), "own": (_own_floor, _own_run)}


def floor(task: dict[str, Any]) -> dict[str, Any]:
    """Area of the machines alone, as many as the plan needs for the rate."""
    return KINDS[task.get("kind", "search")][0](task)


# ---------------------------------------------------------------- the results


def version_file(version: str = __version__) -> Path:
    return FOLDER / "versions" / f"{version}.json"


def load(path: Path) -> dict[str, Any]:
    """A version file: one entry of `cases` per task and seed (files of before 1.4 had one per task)."""
    if not path.is_file():
        return {"version": path.stem, "cases": []}
    return json.loads(path.read_text(encoding="utf-8"))


@contextmanager
def _locked(path: Path) -> Iterator[None]:
    """One writer at a time, also between processes. The system drops the lock of a process that dies."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path.with_name(path.name + ".lock"), "a+b") as f:
        if os.name == "nt":
            import msvcrt

            while True:
                f.seek(0)
                try:
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    time.sleep(0.05)
        else:
            import fcntl

            fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            if os.name == "nt":
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)


def save(path: Path, case: dict[str, Any]) -> None:
    """Put one run into the version file, over an earlier run of the same task and seed, keeping all the others."""
    from bp_studio.ranking import _write

    order = [t["id"] for t in tasks()]
    with _locked(path):
        out = load(path)
        runs = {(c["id"], c.get("seed")): c for c in out.get("cases") or []}
        runs[case["id"], case["seed"]] = case
        out.update(version=__version__, date=datetime.now(timezone.utc).strftime("%Y-%m-%d"),
                   machine=f"{platform.processor() or platform.machine()}, {os.cpu_count()} threads",
                   cases=sorted(runs.values(), key=lambda c: (order.index(c["id"]) if c["id"] in order else len(order), c.get("seed") or 0)))
        _write(path, json.dumps(out, ensure_ascii=False, indent=1))


def pending(path: Path, only: list[str] | None, seeds: int, seconds: float, again: bool = False) -> list[tuple[str, int]]:
    """(task id, seed) still to measure. A run counts when it was of the same task and the same search time."""
    have = {(c["id"], c.get("seed")): c for c in load(path).get("cases") or []}
    out = []
    for k in range(seeds):
        for i, task in enumerate(tasks()):
            if only and task["id"] not in only or k and steady(task):
                continue
            seed = FIRST_SEED + i + SEED_STEP * k
            old = have.get((task["id"], seed))
            if again or old is None or old.get("task") != task or old.get("limit_sec", seconds) != seconds:
                out.append((task["id"], seed))
    return out


# ---------------------------------------------------------------- running


def _pin(slot: int, threads: int) -> None:
    """The cores of one part. Before anything of the program is loaded: `cpu_limit` then shares out only these, and two
    parts do not end up on the same ones. Games and engines started from here inherit them."""
    import psutil

    me = psutil.Process()
    if not hasattr(me, "cpu_affinity"):
        return
    usable = sorted(me.cpu_affinity())
    start = CORES_LEFT + slot * threads
    if start + threads <= len(usable):
        me.cpu_affinity(usable[start:start + threads])


def one(task_id: str, seed: int, seconds: float, threads: int, slot: int) -> None:
    """One run of one task, saved when it ends. Runs in its own process."""
    _pin(slot, threads)
    task = next(t for t in tasks() if t["id"] == task_id)
    t0 = time.perf_counter()
    result = KINDS[task.get("kind", "search")][1](task, seed, seconds, threads)
    if result.get("status") in ("stopped", "gone"):
        raise SystemExit(f"{task_id} seed {seed}: {result['status']}, nothing saved")
    case = {"id": task_id, "task": task, **floor(task), **result, "seed": seed, "limit_sec": seconds, "threads": threads,
            "seconds": round(time.perf_counter() - t0, 1)}
    if case.get("area"):
        case["times_floor"] = round(case["area"] / max(1, case["floor"]), 2)
    save(version_file(), case)
    print(task_id, seed, {k: case.get(k) for k in ("area", "floor", "planned", "real", "reached", "seconds")}, flush=True)


def run(only: list[str] | None = None, max_time_sec: float = 300.0, seeds: int = 2, parts: int = 2, threads: int = 4,
        again: bool = False) -> dict[str, Any]:
    """Every task not measured yet with this version and these settings, `parts` of them at once."""
    path = version_file()
    queue: list[str] = [w.strip('"') for w in shlex.split(os.environ.get("BP_SUITE_QUEUE", ""), posix=False)]
    todo = pending(path, only, seeds, max_time_sec, again)
    print(f"{len(todo)} runs to do, {parts} at once, {threads} threads each", flush=True)
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(filter(None, [str(Path(__file__).resolve().parents[1]), os.environ.get("PYTHONPATH", "")]))}
    slots = list(range(parts))
    lock = threading.Lock()
    failed: list[str] = []
    named = {t["id"]: t for t in tasks()}
    known: dict[str, float] = {c["id"]: c["seconds"] for f in sorted(path.parent.glob("*.json")) for c in load(f).get("cases") or [] if c.get("seconds")}
    watched = progress.Run("suite", f"Suite {__version__}", [
        {"id": f"{t} {seed}", "name": t, "group": t, "guess": known.get(t, max_time_sec + 60), "asked": named[t]} for t, seed in todo], parts, version=__version__)

    def unit(job: tuple[str, int]) -> None:
        with lock:
            slot = slots.pop()
        item, why = f"{job[0]} {job[1]}", ""
        watched.begin(item)
        try:
            cmd = [*queue, sys.executable, "-m", "bp_studio.suite", "one", "--only", job[0], "--seed", str(job[1]),
                   "--seconds", str(max_time_sec), "--threads", str(threads), "--slot", str(slot)]
            # no timeout while a queue is in front: its wait has no bound
            with tempfile.TemporaryFile() as err:
                code = subprocess.run(cmd, env=env, stderr=err, timeout=None if queue else max_time_sec + UNIT_TIMEOUT).returncode
                if code:
                    err.seek(0)
                    failed.append(f"{job[0]} seed {job[1]}")
                    why = err.read().decode(errors="replace")[-2000:]
                    print(f"{job[0]} seed {job[1]} failed:\n{why}", flush=True)
        except subprocess.TimeoutExpired:
            failed.append(f"{job[0]} seed {job[1]}")
            why = f"no end after {max_time_sec + UNIT_TIMEOUT:.0f} s"
            print(f"{job[0]} seed {job[1]}: {why}", flush=True)
        finally:
            case = {} if why else next((c for c in load(path)["cases"] if (c["id"], c.get("seed")) == job), {})
            watched.end(item, "passed" if case.get("reached") else "failed", error=why or case.get("error") or "",
                        **{k: case.get(k) for k in ("area", "width", "height", "floor", "planned", "real", "unit", "power_mw", "bp")})
            with lock:
                slots.append(slot)

    t0 = time.perf_counter()
    with watched, ThreadPoolExecutor(max_workers=parts) as pool:
        list(pool.map(unit, todo))
    print(f"done in {(time.perf_counter() - t0) / 60:.1f} min" + (f"; failed (run again to retry): {', '.join(failed)}" if failed else ""), flush=True)
    return load(path)


# ---------------------------------------------------------------- report


def summary(cases: list[dict[str, Any]]) -> dict[str, Any]:
    """The runs of one task: how many reached the rate, and the spread of area and rate between them."""
    good = [c for c in cases if c.get("reached") and c.get("area")]
    areas = sorted(c["area"] for c in good)
    reals = sorted(c["real"] for c in cases if c.get("real") is not None)
    return {"runs": len(cases), "reached": len(good), "areas": areas, "reals": reals,
            "planned": next((c.get("planned", c.get("task", {}).get("target_items_per_sec")) for c in cases), None),
            "unit": next((c.get("unit", "/s") for c in cases), "/s")}


def compare(a: dict[str, Any], b: dict[str, Any], steady: bool = False) -> str:
    """What the second version did to the area, judged against the spread of both."""
    if a["reached"] * b["runs"] != b["reached"] * a["runs"]:
        return "reached differs: " + ("better" if b["reached"] * a["runs"] > a["reached"] * b["runs"] else "worse")
    if not a["areas"] or not b["areas"]:
        return "nothing to compare"
    if not steady and min(a["reached"], b["reached"]) < 2:
        return "one run: says nothing"
    if steady and a["areas"][0] == b["areas"][0]:
        return "the same"
    if a["areas"][0] <= b["areas"][-1] and b["areas"][0] <= a["areas"][-1]:
        return "inside the spread"
    return "smaller" if b["areas"][-1] < a["areas"][0] else "larger"


def _range(values: list[float]) -> str:
    if not values:
        return "-"
    lo, hi = (f"{v:g}" for v in (round(values[0], 3), round(values[-1], 3)))
    return lo if lo == hi else f"{lo}-{hi}"


def report(files: list[Path]) -> str:
    """A table per task: one version, or two side by side with a verdict."""
    loaded = [load(f) for f in files]
    by_task = [{} for _ in loaded]  # type: list[dict[str, list[dict[str, Any]]]]
    for runs, data in zip(by_task, loaded):
        for c in data.get("cases") or []:
            runs.setdefault(c["id"], []).append(c)
    ids = [t["id"] for t in tasks()]
    ids += sorted({i for runs in by_task for i in runs} - set(ids))
    fixed = {t["id"] for t in tasks() if steady(t)}
    names = [str(d.get("version") or f.stem) for d, f in zip(loaded, files)]
    columns = ["task", "planned"] + [f"{what} {n}" for n in names for what in ("reached", "rate", "area")] + (["area: verdict"] if len(files) > 1 else [])
    rows = []
    for i in ids:
        got = [summary(runs.get(i, [])) for runs in by_task]
        if not any(s["runs"] for s in got):
            continue
        first = next(s for s in got if s["runs"])
        row = [i, f"{first['planned']:g}{first['unit']}" if first["planned"] is not None else "-"]
        for s in got:
            row += [f"{s['reached']}/{s['runs']}" if s["runs"] else "-", _range(s["reals"]), _range(s["areas"])]
        if len(files) > 1:
            row.append(compare(got[0], got[1], i in fixed) if got[0]["runs"] and got[1]["runs"] else "not in both")
        rows.append(row)
    lines = ["| " + " | ".join(columns) + " |", "|" + "---|" * len(columns)]
    lines += ["| " + " | ".join(str(v) for v in row) + " |" for row in rows]
    return "\n".join(lines + ["", "Area and rate: smallest-largest over the seeds; area only of runs that reached the rate."])


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", choices=("run", "report", "floor", "one"))
    ap.add_argument("versions", nargs="*", help="report: versions (or result files) to show")
    ap.add_argument("--only", nargs="*", help="only these task ids")
    ap.add_argument("--seconds", type=float, default=300.0, help="longest search per task")
    ap.add_argument("--seeds", type=int, default=2, help="runs per task")
    ap.add_argument("--parts", type=int, default=2, help="runs at once")
    ap.add_argument("--threads", type=int, default=4, help="threads of each part")
    ap.add_argument("--again", action="store_true", help="measure also what is measured already")
    ap.add_argument("--seed", type=int, help=argparse.SUPPRESS)
    ap.add_argument("--slot", type=int, default=0, help=argparse.SUPPRESS)
    a = ap.parse_args()
    if a.what == "floor":
        for t in tasks():
            if not a.only or t["id"] in a.only:
                print(t["id"], floor(t))
    elif a.what == "one":
        one(a.only[0], a.seed, a.seconds, a.threads, a.slot)
    elif a.what == "report":
        files = [Path(v) if v.endswith(".json") else version_file(v) for v in a.versions[:2]] or [version_file()]
        missing = [str(f) for f in files if not f.is_file()]
        if missing:
            raise SystemExit(f"no results: {', '.join(missing)}")
        print(report(files))
    else:
        run(a.only, a.seconds, a.seeds, a.parts, a.threads, a.again)


if __name__ == "__main__":
    main()
