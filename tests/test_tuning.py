"""Settings of the engine that can be measured without a new build."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from bp_studio.assemble import Assembler, CellLayout
from bp_studio.layout import validate_factory_physical
from bp_studio.tuning import DEFAULTS, SPACE, parse, tasks
from tests.test_assemble import _strip


def test_tuning_takes_the_biggest_first_puzzle_and_one_of_the_second_stage(tmp_path: Path) -> None:
    folder = tmp_path / "plastic-bar"
    folder.mkdir()
    for name, pieces, ms in (("1", 1, 2000), ("2", 3, 500), ("3", 3, 1000), ("4-tighten", 3, 2000), ("5-tighten", 3, 2000)):
        (folder / f"{name}.json").write_text(json.dumps({"pieces": [0] * pieces, "time_limit_ms": ms}), encoding="utf-8")
    got = tasks(tmp_path)
    assert [n for n, _ in got] == ["plastic-bar/first", "plastic-bar/second"]
    assert got[0][1]["time_limit_ms"] == 1000 and len(got[0][1]["pieces"]) == 3
    assert parse(["pf_step=8", "hurry=1.5"]) == {"pf_step": 8.0, "hurry": 1.5}
    assert set(DEFAULTS) == set(SPACE)


def test_congestion_costs_still_give_working_factories(monkeypatch: pytest.MonkeyPatch) -> None:
    """With PathFinder costs on, the puzzle is wired as before: every belt connected, nothing overlapping."""
    monkeypatch.setenv("BP_TUNE", "pf_step=12,pf_margin=4")
    cfg, dag, frames = _strip("flying-robot-frame", 0.2, planet_preset="direct_only")
    _, battery_dag, batteries = _strip("battery", dag.raw_inputs_per_sec["battery"], planet_preset="direct_only")
    cells = [
        CellLayout("battery", 1, batteries, dag.raw_inputs_per_sec["battery"], battery_dag.raw_inputs_per_sec, 1.0),
        CellLayout("flying-robot-frame", 1, frames, 0.2, dag.raw_inputs_per_sec, 0.2),
    ]
    found = Assembler(cells, cfg).solve(20.0, workers=4, seed=3, enough=1)
    assert found
    assert found[0].flow_share == 1.0 and not found[0].flow_problems
    assert validate_factory_physical(found[0].entities)[0]
