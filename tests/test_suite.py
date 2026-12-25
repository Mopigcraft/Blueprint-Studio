"""The fixed measuring suite: resuming, results that parts cannot lose, the old tasks kept, the spread. No game."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from bp_studio import suite

SRC = Path(suite.__file__).resolve().parents[1]
# Versions since 1.3 are compared on these: a change here makes the old numbers useless
OLD_TASKS = "8c834521d1e55419"


@pytest.fixture
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(suite, "FOLDER", tmp_path)
    return tmp_path


def _case(task_id: str, seed: int, **more) -> dict:
    task = next(t for t in suite.tasks() if t["id"] == task_id)
    return {"id": task_id, "task": task, "seed": seed, "limit_sec": 60.0, "planned": 10, "unit": "/s", "area": 100, "real": 10.0, "reached": True} | more


def test_the_twelve_old_tasks_are_unchanged_and_every_kind_is_known() -> None:
    old = suite.tasks()[:12]
    assert [t["id"] for t in old][::11] == ["green-circuits-early", "red-circuits-space-age"]
    assert hashlib.sha256(json.dumps(old, sort_keys=True).encode()).hexdigest()[:16] == OLD_TASKS
    ids = [t["id"] for t in suite.tasks()]
    assert len(ids) == len(set(ids))
    assert {t.get("kind", "search") for t in suite.tasks()} == set(suite.KINDS)
    for t in suite.tasks():
        if "file" in t:
            assert (suite.TASKS.parent / t["file"]).is_file()


def test_the_first_seed_is_the_one_of_older_versions(folder: Path) -> None:
    todo = suite.pending(suite.version_file(), ["plastic"], 2, 60.0)
    assert todo == [("plastic", 1_004), ("plastic", 1_104)]


def test_what_is_measured_is_skipped(folder: Path) -> None:
    path = suite.version_file()
    suite.save(path, _case("plastic", 1_004))
    assert suite.pending(path, ["plastic"], 2, 60.0) == [("plastic", 1_104)]
    assert len(suite.pending(path, ["plastic"], 2, 60.0, again=True)) == 2
    assert len(suite.pending(path, ["plastic"], 2, 300.0)) == 2  # another search time is another measurement
    suite.save(path, _case("plastic", 1_104, task={"id": "plastic", "changed": True}))
    assert suite.pending(path, ["plastic"], 2, 60.0) == [("plastic", 1_104)]


def test_where_the_seed_changes_nothing_one_run_is_enough(folder: Path) -> None:
    names = ["mall-early", "own-red-circuits", "smelting-stone", "smelting-steel"]
    assert [t for t, _ in suite.pending(suite.version_file(), names, 2, 60.0)] == names
    one, two = suite.summary([_case("smelting-stone", 1)]), suite.summary([_case("smelting-stone", 1, area=50)])
    assert suite.compare(one, one, steady=True) == "the same" and suite.compare(one, two, steady=True) == "smaller"
    assert suite.floor(next(t for t in suite.tasks() if t["id"] == "smelting-stone")) == {"floor": 480, "plan_machines": 120}


def test_processes_that_save_at_once_lose_nothing(folder: Path) -> None:
    path = folder / "versions" / "x.json"
    code = ("import sys; from pathlib import Path; from bp_studio import suite\n"
            "for k in range(15): suite.save(Path(sys.argv[1]), {'id': 'plastic', 'seed': int(sys.argv[2]) * 100 + k})")
    env = {**os.environ, "PYTHONPATH": str(SRC)}
    running = [subprocess.Popen([sys.executable, "-c", code, str(path), str(n)], env=env) for n in range(4)]
    assert [p.wait(timeout=60) for p in running] == [0] * 4
    assert len(suite.load(path)["cases"]) == 60


def test_a_run_goes_through_the_queue_and_resumes(folder: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # stands in for the queue: instead of the command it gets, it saves a result; it fails once for one seed
    fake = tmp_path / "fake_queue.py"
    fake.write_text(
        "import sys; from pathlib import Path; from bp_studio import suite\n"
        "a = sys.argv; task, seed = a[a.index('--only') + 1], int(a[a.index('--seed') + 1])\n"
        "once = Path(__file__).with_name('failed')\n"
        "if seed == 1104 and not once.exists(): once.write_text(''); sys.exit(1)\n"
        "t = next(t for t in suite.tasks() if t['id'] == task)\n"
        f"suite.save(Path({str(folder / 'versions')!r}) / suite.version_file().name, "
        "{'id': task, 'seed': seed, 'task': t, 'limit_sec': float(a[a.index('--seconds') + 1]), 'slot': a[a.index('--slot') + 1]})\n",
        encoding="utf-8")
    monkeypatch.setenv("BP_SUITE_QUEUE", f'"{Path(sys.executable).as_posix()}" "{fake.as_posix()}"')
    monkeypatch.setenv("PYTHONPATH", str(SRC))
    first = suite.run(["plastic", "engines"], 60.0, seeds=2, parts=2)
    assert len(first["cases"]) == 3
    assert suite.pending(suite.version_file(), ["plastic", "engines"], 2, 60.0) == [("plastic", 1_104)]
    assert len(suite.run(["plastic", "engines"], 60.0, seeds=2, parts=2)["cases"]) == 4


def test_the_report_shows_the_spread_and_says_when_a_difference_is_inside_it(folder: Path) -> None:
    a, b = folder / "a.json", folder / "b.json"
    for path, areas in ((a, {"plastic": [420, 513], "engines": [200, 210]}), (b, {"plastic": [450, 470], "engines": [150, 160]})):
        for task, got in areas.items():
            for k, area in enumerate(got):
                suite.save(path, _case(task, 1_000 + k, area=area))
    text = suite.report([a, b])
    plastic, engines = (next(l for l in text.splitlines() if l.startswith(f"| {i} ")) for i in ("plastic", "engines"))
    assert "420-513" in plastic and "inside the spread" in plastic
    assert "200-210" in engines and "150-160" in engines and "smaller" in engines
    assert "one run" in suite.compare(suite.summary([_case("plastic", 1)]), suite.summary([_case("plastic", 1, area=50)]))


def test_a_result_file_of_an_older_version_is_read(folder: Path) -> None:
    old = folder / "4.0.0.json"
    old.write_text(json.dumps({"version": "4.0.0", "cases": [{"id": "plastic", "task": suite.tasks()[4], "seed": 1_004, "area": 300, "real": 20.0, "reached": True}]}),
                   encoding="utf-8")
    assert "| plastic | 20/s | 1/1 | 20 | 300 |" in suite.report([old])

def test_every_tunnel_of_the_own_blueprint_task_reaches_its_other_end():
    """The layout was loosened by columns, and that tore a red tunnel apart (9 tiles, it reaches 7): it made nothing."""
    from bp_studio import own

    es = own.read((suite.TASKS.parent / "own-red-circuits.txt").read_text(encoding="utf-8").strip()).entities
    onward, _ = own._chain(es)
    tunnels = [i for i, e in enumerate(es) if e.name in own.UNDERGROUND_SPAN and e.io_type == "input"]
    assert tunnels and all(onward[i] for i in tunnels)
