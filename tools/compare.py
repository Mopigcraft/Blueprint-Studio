"""Two copies of the program side by side: is the new one better? One round for everything, more rounds only where they differ.

    python tools/compare.py <folder of the older copy> out.jsonl [ids] [--rounds 3] [--full] [--pairs 2] [--seconds 60] [--workers 4]
    python tools/compare.py <folder of the older copy> out.jsonl --own [ids]     own blueprints made smaller (`own.smaller`)

Without `--own` the ids are tasks of benchmarks/suite and every result was measured in Factorio; `extra` counts belts beyond what
is needed. With `--own` they are people's blueprints (benchmarks/suite/own.json) and the rate comes from the simulator.
Both copies work on the same thing at the same time with the same seed, so they see the same load.
What came out the same in the first round is not repeated: a rare difference there can be missed, so before a release use `--full`.
Results are added to the file one line at a time; a stopped run goes on where it was.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import importlib.util
import inspect
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from typing import Any, Callable

HERE = Path(__file__).resolve().parent.parent
PEOPLE = HERE / "benchmarks/ranking/people.json"
SAME_RATE = 0.99  # a rate that falls less than this is within what a measurement can tell

Run = dict[str, Any]


def differ(before: Run, after: Run) -> bool:
    """Is it worth another round? Also when one of them failed: that may have been chance."""
    if before.get("area") is None or after.get("area") is None:
        return True
    if any(before.get(k) != after.get(k) for k in ("area", "reached", "extra")):
        return True
    return "rate" in before and abs(after["rate"] - before["rate"]) > (1 - SAME_RATE) * before["rate"]


def next_round(ids: list[str], rows: list[Run], seed: int, full: bool) -> list[str]:
    """What still has to run with this seed."""
    done = {r["id"] for r in rows if r["seed"] == seed}
    apart = {r["id"] for r in rows if r["seed"] == 0 and differ(r["before"], r["after"])}
    return [i for i in ids if i not in done and (seed == 0 or full or i in apart)]


def summary(ids: list[str], rows: list[Run], rounds: int) -> str:
    mean = lambda xs: sum(xs) / len(xs)  # noqa: E731
    lines, changes, failed = [], [], []
    for i in ids:
        mine = sorted((r for r in rows if r["id"] == i), key=lambda r: r["seed"])
        both = [r for r in mine if r["before"].get("area") and r["after"].get("area")]
        bad = [way for way in ("before", "after") if any(not r[way].get("area") or r[way].get("reached") is False for r in mine)]
        if bad:
            failed.append(f"{i} ({', '.join(bad)})")
        if not both:
            continue
        change = mean([r["after"]["area"] for r in both]) / mean([r["before"]["area"] for r in both]) - 1
        changes.append(change)
        lines.append(f"{i:28} {[r['before']['area'] for r in both]} -> {[r['after']['area'] for r in both]}  {change:+.1%}")
    smaller, larger = sum(c < -0.0005 for c in changes), sum(c > 0.0005 for c in changes)
    lines.append(f"{smaller} smaller, {len(changes) - smaller - larger} the same, {larger} larger; area {mean(changes):+.1%} on average" if changes else "nothing to compare")
    lines.append(f"{2 * len(rows)} runs instead of {2 * rounds * len(ids)}")
    if failed:
        lines.append("no layout, or not at the rate: " + ", ".join(failed))
    return "\n".join(lines)


def search(config: dict[str, Any], seed: int, seconds: float) -> Run:
    """The first layout of the list, which is what the user sees; `smallest`: the smallest one that reached its rate."""
    from bp_studio.models import StudioConfig
    from bp_studio.oracle import reaches_rate
    from bp_studio.sessions import SESSION_MANAGER, SimRequest

    if importlib.util.find_spec("bp_studio.feeds") is None:  # the older copy cannot count belts: count with this one
        spec = importlib.util.spec_from_file_location("bp_studio.feeds", HERE / "src/bp_studio/feeds.py")
        feeds = importlib.util.module_from_spec(spec)
        sys.modules["bp_studio.feeds"] = feeds
        spec.loader.exec_module(feeds)
    from bp_studio.feeds import extra_belts

    cfg = StudioConfig(**config)
    with tempfile.TemporaryDirectory(prefix="bp-compare-", ignore_cleanup_errors=True) as work:
        key = SESSION_MANAGER.start_simulation(SimRequest(config=cfg, max_time_sec=seconds, save_result=False, warm_start=False, seed=1000 + seed, cells_dir=work))
        while (sim := SESSION_MANAGER.get_sim(key)).status in ("running", "verifying"):
            time.sleep(0.5)
    with sim.lock:
        shown = list(sim.variants)
    good = lambda v: v.real_items_per_sec is not None and reaches_rate(v.real_items_per_sec, cfg.target_items_per_sec)  # noqa: E731
    out: Run = {"status": sim.status, "error": sim.error or "", "log": [str(x) for x in list(sim.event_log)[-25:]]}
    if shown:
        v = shown[0]
        out |= {"name": v.variant_id, "area": v.area, "size": f"{v.tile_width}x{v.tile_height}", "real": v.real_items_per_sec, "reached": good(v),
                "extra": extra_belts(v), "smallest": min((x.area for x in shown if good(x)), default=None)}
    return out


def seeded(fn: Callable[..., Any], more: int) -> Callable[..., Any]:
    """The same function with another seed, wherever `seed` stands in its arguments (the two copies may differ in that)."""
    sig = inspect.signature(fn)

    def run(*a: Any, **k: Any) -> Any:
        given = sig.bind(*a, **k)
        given.arguments["seed"] = given.arguments.get("seed", 0) + more
        return fn(*given.args, **given.kwargs)

    return run


def shrink(text: str, seed: int, seconds: float, workers: int) -> Run:
    from bp_studio import own

    if seed:
        own._Pinned.squeeze = seeded(own._Pinned.squeeze, 1009 * seed)
        for name in ("reroute", "shift"):
            if importlib.util.find_spec(f"bp_studio.{name}") is not None:
                part = importlib.import_module(f"bp_studio.{name}")
                part.search = seeded(part.search, 7919 * seed)
    mine = own.read(text)
    answer = own.ask(mine, threads=workers)
    entities, _, rate = own.smaller(mine, answer.rate, seconds, workers)
    w, h = own.box(entities)
    return {"was": mine.area, "area": w * h, "size": f"{w}x{h}", "rate": round(rate, 3), "reached": rate >= answer.rate * SAME_RATE,
            "bp": own.write(mine, entities)}


def one() -> None:
    a = json.loads(sys.stdin.read())
    t0 = time.perf_counter()
    r = shrink(a["bp"], a["seed"], a["seconds"], a["workers"]) if "bp" in a else search(a["config"], a["seed"], a["seconds"])
    print("RESULT " + json.dumps({**r, "seconds": round(time.perf_counter() - t0, 1)}))


def pair(older: Path, job: dict[str, Any]) -> dict[str, Run]:
    runs = {}
    for way, folder in (("before", older), ("after", HERE)):
        p = subprocess.Popen([sys.executable, __file__, "--one"], cwd=folder, env=os.environ | {"PYTHONPATH": str(folder / "src")},
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
        runs[way] = p
    out: dict[str, Run] = {}
    with ThreadPoolExecutor(2) as pool:  # both at once: neither waits for the other to be read
        said = {way: pool.submit(p.communicate, json.dumps(job)) for way, p in runs.items()}
        for way, s in said.items():
            text, err = s.result()
            out[way] = next((json.loads(x[7:]) for x in text.splitlines() if x.startswith("RESULT ")), {"error": err[-1500:]})
    return out


def main() -> None:
    if sys.argv[1:] == ["--one"]:
        return one()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("older", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("ids", nargs="*")
    ap.add_argument("--own", action="store_true", help="own blueprints instead of the tasks")
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--full", action="store_true", help="every round for everything")
    ap.add_argument("--pairs", type=int, default=2, help="how many at a time; each is two searches")
    ap.add_argument("--seconds", type=float, default=60.0)
    ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args()
    older = a.older.resolve()
    if not (older / "src/bp_studio").is_dir():
        ap.error(f"{older} is not a copy of the program")
    if a.own:
        people = {x["id"][-8:]: x["bp"] for x in json.loads(PEOPLE.read_text(encoding="utf-8"))}
        ids = a.ids or json.loads((HERE / "benchmarks/suite/own.json").read_text(encoding="utf-8"))["ids"]
        jobs = {i: {"bp": people[i]} for i in ids}
    else:
        from bp_studio import suite

        tasks = {t["id"]: t for t in suite.tasks() if "kind" not in t}  # malls and own blueprints have measurements of their own
        ids = a.ids or list(tasks)
        jobs = {i: {"config": {**suite.config(tasks[i]), "cpu_workers": a.workers}} for i in ids}  # the older copy may not know the task
    rows = [json.loads(x) for x in a.out.read_text(encoding="utf-8").splitlines()] if a.out.is_file() else []
    for seed in range(a.rounds):
        todo = next_round(ids, rows, seed, a.full)
        print(f"round {seed + 1}: {len(todo)} of {len(ids)}", flush=True)
        with ThreadPoolExecutor(a.pairs) as pool:
            for i, got in zip(todo, pool.map(lambda i: pair(older, {**jobs[i], "seed": seed, "seconds": a.seconds, "workers": a.workers}), todo)):
                rows.append({"id": i, "seed": seed, **got})
                with a.out.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(rows[-1]) + "\n")
                for way in ("before", "after"):
                    print(f"{i:28} {way:7}", {k: got[way].get(k) for k in ("area", "size", "real", "rate", "reached", "extra", "seconds") if k in got[way]}, got[way].get("error") or "", flush=True)
    print(summary(ids, [r for r in rows if r["id"] in ids and r["seed"] < a.rounds], a.rounds))


if __name__ == "__main__":
    main()
