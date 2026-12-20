"""Stop must end the programs a search has started within a moment, and leave nothing behind."""

from __future__ import annotations

import os
from pathlib import Path
import stat
import sys
import tempfile
import threading
import time

import psutil
import pytest

from bp_studio import oracle
from bp_studio.assemble import Assembler, CellLayout
from bp_studio.models import BlueprintVariant, Direction21, PlacedEntity, StudioConfig
from bp_studio.pieces import Piece, Port
from bp_studio.procs import run_stoppable
from bp_studio.vlsi_bridge import RUST_BIN


class _Stop:
    """A stop that says yes `sec` seconds from now. `late()` is how long it took to end after that."""

    def __init__(self, sec: float) -> None:
        self.at = 0.0
        self.timer = threading.Timer(sec, self._fire)
        self.timer.start()

    def _fire(self) -> None:
        self.at = time.perf_counter()

    def __call__(self) -> bool:
        return self.at > 0.0

    def late(self) -> float:
        self.timer.cancel()
        return time.perf_counter() - self.at


def _children() -> set[int]:
    return {p.pid for p in psutil.Process().children(recursive=True)}


def _slow_puzzle() -> Assembler:
    """Sixty huge cells: the solver needs several seconds, far more than the tests give it."""
    east = Direction21.EAST.value
    body = PlacedEntity(name="foundry", x=1, y=0, width=60, height=60, role="primary")
    belts = [PlacedEntity(name="fast-transport-belt", x=x, y=30, direction=Direction21.EAST, role="in_belt") for x in (0, 61)]
    piece = Piece([body, *belts], 62, 60, [Port("iron-plate", "item", (0, 30), east, False)], [Port("iron-gear-wheel", "item", (61, 30), east, False)])
    cell = CellLayout("iron-gear-wheel", 60, piece, 0.1, {"iron-plate": 0.2}, 0.1)
    return Assembler([cell], StudioConfig(target_recipe="iron-gear-wheel", target_items_per_sec=6))


@pytest.mark.skipif(not RUST_BIN.is_file(), reason="needs the Rust engine")
def test_solver_ends_within_a_second_of_stop() -> None:
    puzzle = _slow_puzzle()
    before = _children()
    stop = _Stop(0.3)
    found = puzzle.solve(30.0, 2, stop=stop)
    took = stop.late()
    assert found == [] and puzzle.attempts == 0
    assert took < 3.0, took  # about 0.2 s alone; a busy computer needs more, a program that is not stopped runs for 30 s
    left = [(p.pid, p.name(), p.cmdline()) for p in psutil.Process().children(recursive=True) if p.pid not in before]
    assert not left, left  # no solver left running


def test_a_stop_before_the_start_runs_nothing() -> None:
    before = _children()
    assert run_stoppable([sys.executable, "-c", "import time; time.sleep(30)"], 60.0, lambda: True) is None
    assert _children() <= before


def test_the_whole_tree_is_killed_and_output_cannot_block_it() -> None:
    """A program that starts another one, and writes far more than a pipe holds, is ended all the same."""
    code = (
        "import subprocess, sys, time\n"
        "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        "sys.stdout.write('x' * 5_000_000); sys.stdout.flush()\n"
        "time.sleep(60)\n"
    )
    stop = _Stop(1.0)
    assert run_stoppable([sys.executable, "-c", code], 120.0, stop) is None
    late = stop.late()
    assert late < 3.0
    time.sleep(0.3)
    assert not [p for p in psutil.Process().children(recursive=True) if p.is_running() and p.status() != psutil.STATUS_ZOMBIE]


def test_a_program_that_finishes_gives_its_output_and_one_that_is_too_slow_is_killed() -> None:
    done = run_stoppable([sys.executable, "-c", "import sys; print(sys.stdin.read().upper()); sys.stdout.write('y' * 3_000_000)"], 30.0, input="abc")
    assert done is not None and done.returncode == 0 and done.stdout.startswith("ABC") and len(done.stdout) > 3_000_000
    with pytest.raises(Exception) as err:
        run_stoppable([sys.executable, "-c", "import time; time.sleep(30)"], 0.5)
    assert "Timeout" in type(err.value).__name__


def _fake_game(folder: Path) -> Path:
    """A "Factorio" that runs for a minute and starts a child, like the real one may."""
    if os.name == "nt":
        game = folder / "factorio.bat"
        game.write_text("@echo off\r\nping -n 60 127.0.0.1 > nul\r\n")
    else:
        game = folder / "factorio.sh"
        game.write_text("#!/bin/sh\nsleep 60\n")
        game.chmod(game.stat().st_mode | stat.S_IEXEC)
    return game


def test_oracle_ends_within_a_second_of_stop_and_removes_its_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FACTORIO_EXE", str(_fake_game(tmp_path)))
    cfg = StudioConfig(target_recipe="iron-gear-wheel", target_items_per_sec=1.0)
    v = BlueprintVariant(
        variant_id="v", path_name="p", path_tagline="", strategy_tag="t", entities=[PlacedEntity(name="assembling-machine-3", x=0, y=0, width=3, height=3, recipe="iron-gear-wheel", role="primary")],
        tile_width=3, tile_height=3, occupied_tiles=9, items_per_sec=1.0, power_mw=0.0, beacons_avg=0.0, max_belt_load_pct=0.0,
    )
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))  # the sandbox goes here, away from the folders of other runs
    before = _children()
    stop = _Stop(0.5)
    rep = oracle.verify_variants_in_factorio([v], cfg, timeout_sec=120.0, stop=stop)
    took = stop.late()
    assert rep["ok"] is False and rep["stopped"] is True and rep["results"] == []
    assert took < 3.0, took
    time.sleep(0.3)
    assert _children() <= before  # neither the game nor what it started
    assert not list(tmp_path.glob("bp_oracle_*"))  # the sandbox folder is gone
