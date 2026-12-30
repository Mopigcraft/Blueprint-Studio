"""A search keeps to its share of the cores, and the process gets all of them back when the last search ends."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import psutil
import pytest

from bp_studio import cpu_limit
from bp_studio.cpu_limit import USABLE, cores_for, limit_cores, release_cores
from bp_studio.models import StudioConfig
from bp_studio.sessions import SimRequest, StudioSessionManager

needs_cores = pytest.mark.skipif(len(USABLE) < 2, reason="the cores of this process cannot be chosen")


@pytest.fixture(autouse=True)
def alone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Other programs that search while the tests run must not decide what these tests see."""
    monkeypatch.setattr(cpu_limit, "TAKEN", tmp_path / "cores")
    monkeypatch.setattr(cpu_limit, "_mine", [])
    return tmp_path / "cores"


def test_two_programs_do_not_sit_on_the_same_cores(alone: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Seen on 2026-12-29: every search took cores 4-7, so four of them shared four threads while fourteen were idle."""
    monkeypatch.setattr(cpu_limit, "USABLE", list(range(20)))
    other = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE)
    try:
        assert cpu_limit._take(4) == [4, 5, 6, 7]
        alone.joinpath(f"{other.pid}.json").write_text(json.dumps({"at": time.time(), "cores": [8, 9, 10, 11]}))
        assert cpu_limit._take(6) == [4, 5, 6, 7, 12, 13]  # keeps its own, takes free ones, leaves the first four alone
        assert cpu_limit._take(16) == list(range(4, 20))  # all of them wanted: shared, and still not the first four
        cpu_limit._give_back()
        assert not alone.joinpath(f"{os.getpid()}.json").exists()
        assert cpu_limit._take(4) == [4, 5, 6, 7]
    finally:
        other.communicate(b"\n")
    cpu_limit._give_back()
    alone.joinpath(f"{other.pid}.json").write_text(json.dumps({"at": time.time() - 9, "cores": [4, 5, 6, 7]}))
    assert cpu_limit._take(4) == [4, 5, 6, 7]  # that program has ended


def test_the_first_cores_stay_free_for_the_rest_of_the_computer() -> None:
    twenty = list(range(20))  # 0-11 fast (two threads a core), 12-19 slow
    assert cores_for(10, twenty) == list(range(4, 14))
    assert cores_for(2, twenty) == [4, 5]
    assert cores_for(16, twenty) == list(range(4, 20))
    assert cores_for(20, twenty) == [*range(4, 20), 0, 1, 2, 3]  # only more than is left goes back to the first ones
    assert cores_for(99, twenty) == cores_for(20, twenty) and cores_for(0, twenty) == [4]


def test_small_machines_keep_a_share_free_and_always_work() -> None:
    assert cores_for(3, list(range(8))) == [2, 3, 4]
    assert cores_for(8, list(range(8))) == [2, 3, 4, 5, 6, 7, 0, 1]
    assert cores_for(2, list(range(4))) == [1, 2]
    assert cores_for(1, [0, 1]) == [0] and cores_for(2, [0, 1]) == [0, 1]
    assert cores_for(1, [0]) == [0] and cores_for(5, [0]) == [0]
    assert cores_for(2, [6, 7, 9]) == [6, 7] and cores_for(4, []) == []
    assert cores_for(4, [5, 6, 7, 8, 9]) == [6, 7, 8, 9]  # a computer that is given some cores only


@needs_cores
def test_all_cores_come_back_when_the_last_of_several_searches_ends() -> None:
    me = psutil.Process()
    try:
        limit_cores(1, "a")
        assert sorted(me.cpu_affinity()) == cores_for(1)
        limit_cores(3, "b")  # the search that wants more decides
        assert sorted(me.cpu_affinity()) == cores_for(3)
        release_cores("b")
        assert sorted(me.cpu_affinity()) == cores_for(1)
        release_cores("a")
        assert sorted(me.cpu_affinity()) == USABLE
        release_cores("a")  # twice does no harm
        assert sorted(me.cpu_affinity()) == USABLE
    finally:
        me.cpu_affinity(USABLE)
        cpu_limit._wanted.clear()


@needs_cores
def test_a_search_gives_its_cores_back() -> None:
    me = psutil.Process()
    manager = StudioSessionManager()
    cfg = StudioConfig(target_recipe="iron-gear-wheel", target_items_per_sec=2.0, cpu_workers=1)
    sim_id = manager.start_simulation(SimRequest(config=cfg, max_time_sec=5.0, stagnation_window_sec=1.0, auto_verify_oracle=False, save_result=False))
    sim = manager.get_sim(sim_id)
    assert sim is not None
    for _ in range(200):
        if sim.status not in ("running", "verifying"):
            break
        time.sleep(0.25)
    assert sim.status in ("converged", "stopped"), sim.status
    time.sleep(0.3)  # the thread ends a moment after the status changes
    assert sorted(me.cpu_affinity()) == USABLE
    assert not cpu_limit._wanted
