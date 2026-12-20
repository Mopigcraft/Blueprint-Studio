"""Tuning of the puzzle engine on kept tasks: the same work, the same time and seed, other settings.

The tasks are the puzzles that real searches gave the engine (`ranking curve --dump`). A setting is worth keeping when
its layouts are smaller than those of the defaults on all of them, not on one. Settings reach the engine through the
`BP_TUNE` environment variable (see `rust_vlsi/src/tune.rs`); nothing in the program changes until a value is written
into the code.

    python -m bp_studio.tuning base  FOLDER            # the defaults, twice: how much the same run differs
    python -m bp_studio.tuning try   FOLDER pf_step=8  # one setting against the defaults
    python -m bp_studio.tuning study FOLDER --trials 40
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import statistics
import subprocess
import tempfile
from typing import Any

from bp_studio.vlsi_bridge import RUST_BIN

OUT = Path(__file__).resolve().parents[2] / "benchmarks" / "tuning"
FAILED = 1.25  # a task without any layout counts as this much worse than the defaults

# name: (low, high, kind) for the study; the defaults are those written in the engine
SPACE: dict[str, tuple[float, float, str]] = {
    "pf_step": (0, 40, "int"), "pf_margin": (1, 6, "int"),
    "sc_iter": (1000, 8000, "log"), "sc_hot": (0.01, 0.2, "log"), "sc_cool": (0.0005, 0.01, "log"),
    "re_all": (0.02, 0.4, "float"), "re_loose": (1, 8, "int"), "re_fallback": (0.0, 0.6, "float"), "hurry": (1.0, 2.0, "float"),
    "ps_idle": (500, 8000, "log"), "ps_slack": (1.01, 1.1, "float"), "ps_accept": (0.002, 0.04, "log"),
    "ps_first_tries": (4, 24, "int"), "ps_change_tries": (1, 6, "int"),
    "tt_idle": (300, 5000, "log"), "tt_accept": (0.002, 0.04, "log"), "tt_slack": (1.01, 1.1, "float"),
}
DEFAULTS: dict[str, float] = {
    "pf_step": 0, "pf_margin": 3, "sc_iter": 4000, "sc_hot": 0.05, "sc_cool": 0.002, "re_all": 0.1, "re_loose": 4, "re_fallback": 0.2,
    "hurry": 1.3, "ps_idle": 3000, "ps_slack": 1.04, "ps_accept": 0.012, "ps_first_tries": 12, "ps_change_tries": 3,
    "tt_idle": 1500, "tt_accept": 0.012, "tt_slack": 1.04,
}


def tasks(folder: Path) -> list[tuple[str, dict[str, Any]]]:
    """Of every product the biggest puzzle of the first stage (most pieces, then the longest time; most are single cells
    wired once) and the first of the second stage, which starts from a finished layout."""
    out = []
    for product in sorted(p for p in folder.iterdir() if p.is_dir()):
        specs = [(f, json.loads(f.read_text(encoding="utf-8"))) for f in sorted(product.glob("*.json"))]
        first = sorted((x for x in specs if "tighten" not in x[0].name), key=lambda x: (-len(x[1]["pieces"]), -x[1]["time_limit_ms"]))[:1]
        second = [x for x in specs if "tighten" in x[0].name][:1]
        out += [(f"{product.name}/{'second' if 'tighten' in f.name else 'first'}", spec) for f, spec in first + second]
    return out


def run(engine: Path, spec: dict[str, Any], tune: dict[str, float], seconds: float, workers: int, seed: int) -> float | None:
    """The best score the engine reaches on one task, or None when it finds no layout."""
    task = {**spec, "time_limit_ms": round(seconds * 1000), "workers": workers, "seed": seed}
    env = {**os.environ, "BP_TUNE": ",".join(f"{k}={v}" for k, v in tune.items())}
    done = subprocess.run([str(engine)], input=json.dumps(task) + "\n", capture_output=True, text=True, env=env, timeout=seconds + 60)
    if done.returncode:
        raise RuntimeError(done.stderr[-400:])
    found = json.loads(done.stdout)["found"]
    return min((f["score"] for f in found), default=None)


class Bench:
    """Runs every task with a setting; the result is the mean ratio to the defaults (below 1 = smaller layouts)."""

    def __init__(self, folder: Path, seconds: float, workers: int, parallel: int, seeds: tuple[int, ...]) -> None:
        self.work = Path(tempfile.mkdtemp(prefix="bp-tune-"))
        self.engine = self.work / "factorio-vlsi.exe"  # a frozen copy: the engine may be rebuilt meanwhile
        shutil.copy2(RUST_BIN, self.engine)
        self.tasks, self.seconds, self.workers, self.parallel, self.seeds = tasks(folder), seconds, workers, parallel, seeds
        self.base: dict[tuple[str, int], float | None] = {}

    def scores(self, tune: dict[str, float]) -> dict[tuple[str, int], float | None]:
        jobs = [(name, spec, seed) for name, spec in self.tasks for seed in self.seeds]
        with ThreadPoolExecutor(self.parallel) as pool:
            got = pool.map(lambda j: run(self.engine, j[1], tune, self.seconds, self.workers, j[2]), jobs)
            return {(name, seed): s for (name, _, seed), s in zip(jobs, got)}

    def ratio(self, tune: dict[str, float]) -> tuple[float, dict[str, float]]:
        if not self.base:
            self.base = self.scores({})
        mine = self.scores(tune)
        per: dict[str, list[float]] = {}
        for key, s in mine.items():
            b = self.base[key]
            r = 1.0 if s is None and b is None else FAILED if s is None else 1 / FAILED if b is None else s / b
            per.setdefault(key[0], []).append(r)
        each = {name: statistics.mean(v) for name, v in per.items()}
        return statistics.mean(each.values()), each


def parse(pairs: list[str]) -> dict[str, float]:
    return {k: float(v) for k, v in (p.split("=", 1) for p in pairs)}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", choices=("base", "try", "study"))
    ap.add_argument("folder", type=Path)
    ap.add_argument("settings", nargs="*", help="try: name=value ...")
    ap.add_argument("--seconds", type=float, default=10.0, help="engine time per task")
    ap.add_argument("--workers", type=int, default=4, help="engine threads per task")
    ap.add_argument("--parallel", type=int, default=1, help="tasks at the same time")
    ap.add_argument("--seeds", type=int, default=2)
    ap.add_argument("--trials", type=int, default=40)
    a = ap.parse_args()
    bench = Bench(a.folder, a.seconds, a.workers, a.parallel, tuple(range(7, 7 + a.seeds)))
    OUT.mkdir(parents=True, exist_ok=True)
    try:
        if a.what == "base":  # the defaults against themselves: the noise every other number has to beat
            r, each = bench.ratio({})
            print(f"defaults again: {r:.4f}", {k: round(v, 3) for k, v in each.items()}, flush=True)
        elif a.what == "try":
            r, each = bench.ratio(parse(a.settings))
            print(f"{' '.join(a.settings)}: {r:.4f}", {k: round(v, 3) for k, v in each.items()}, flush=True)
        else:
            import optuna

            def objective(trial: optuna.Trial) -> float:
                tune = {}
                for name, (lo, hi, kind) in SPACE.items():
                    if kind == "int":
                        tune[name] = trial.suggest_int(name, int(lo), int(hi))
                    else:
                        tune[name] = trial.suggest_float(name, lo, hi, log=kind == "log")
                r, each = bench.ratio(tune)
                trial.set_user_attr("each", each)
                print(f"trial {trial.number}: {r:.4f}", flush=True)
                return r

            study = optuna.create_study(direction="minimize", sampler=optuna.samplers.TPESampler(seed=1))
            study.enqueue_trial(DEFAULTS)  # the defaults are one of the trials, so a winner has to beat them in the same light
            study.optimize(objective, n_trials=a.trials)
            rows = [{"number": t.number, "ratio": t.value, "params": t.params, "each": t.user_attrs.get("each")} for t in study.trials]
            (OUT / "study.json").write_text(json.dumps({"seconds": a.seconds, "workers": a.workers, "seeds": a.seeds,
                                                        "tasks": [n for n, _ in bench.tasks], "trials": rows}, indent=1), encoding="utf-8")
            print("best", study.best_value, study.best_params, flush=True)
    finally:
        shutil.rmtree(bench.work, ignore_errors=True)


if __name__ == "__main__":
    main()
