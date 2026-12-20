"""Searches are kept in memory only while they matter, their state is safe to change from several threads, and Stop reaches everything."""

from __future__ import annotations

import threading
from typing import Any

from fastapi.testclient import TestClient
import pytest

from bp_studio import sessions
from bp_studio.models import StudioConfig
from bp_studio.server import app
from bp_studio.sessions import KEPT_SEARCHES, ContinuousSimJob, SimRequest, StudioSessionManager


def _request() -> SimRequest:
    return SimRequest(config=StudioConfig(target_recipe="iron-gear-wheel", target_items_per_sec=1.0))


def _manager_with_instant_searches(monkeypatch: pytest.MonkeyPatch, outcome: str = "converged") -> StudioSessionManager:
    manager = StudioSessionManager()

    def run(sim: ContinuousSimJob) -> None:
        sim.status = outcome  # type: ignore[assignment]
        with manager._lock:
            manager._forget_old_sims()

    monkeypatch.setattr(manager, "_run_continuous_sim", run)
    return manager


def test_memory_holds_only_the_newest_finished_searches(monkeypatch: pytest.MonkeyPatch) -> None:
    manager = _manager_with_instant_searches(monkeypatch)
    ids = []
    for _ in range(12):
        sim_id = manager.start_simulation(_request())
        ids.append(sim_id)
        for t in threading.enumerate():
            if t is not threading.current_thread() and t.daemon:
                t.join(0.5)  # the fake search ends at once
        assert len(manager._sims) <= KEPT_SEARCHES + 1  # the finished ones, and the one that was just started
    assert manager.get_sim(ids[-1]) is not None  # the page can still show the newest
    assert manager.get_sim(ids[0]) is None
    assert len(manager._sims) <= KEPT_SEARCHES


def test_a_running_search_is_never_forgotten(monkeypatch: pytest.MonkeyPatch) -> None:
    manager = StudioSessionManager()
    running = ContinuousSimJob("run", _request())
    manager._sims["run"] = running
    for n in range(10):
        done = ContinuousSimJob(f"done{n}", _request())
        done.status = "converged"
        manager._sims[done.sim_id] = done
    with manager._lock:
        manager._forget_old_sims()
    assert "run" in manager._sims
    assert [k for k in manager._sims if k != "run"] == [f"done{n}" for n in range(10 - KEPT_SEARCHES, 10)]  # the newest ones stay


def test_a_new_search_stops_the_older_one_and_its_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    manager = _manager_with_instant_searches(monkeypatch)
    old = ContinuousSimJob("old", _request())
    manager._sims["old"] = old
    sent: list[dict[str, Any]] = []
    old._cmd_sender = sent.append  # the line to the Rust engine of the older search
    manager.start_simulation(_request())
    assert old.stop_requested and sent == [{"cmd": "stop"}]


def test_the_state_methods_take_the_lock_themselves_and_are_safe_with_it_held() -> None:
    sim = ContinuousSimJob("t", _request())
    errors: list[BaseException] = []

    def work() -> None:
        try:
            for _ in range(300):
                sim.begin("block")
                sim.step("block", tries=1)
                sim.log("x")
                sim.end()
                sim.skip("rows", "n")
                sim.count_tools({"cells": 1}, [])
                sim.note_areas([])
                with sim.lock:  # the old way of calling them
                    sim.step("plan")
                    sim.keep("a", None)
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    def look() -> None:
        try:
            for _ in range(300):
                sim.algorithm_report()
                sim.step_report()
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=work) for _ in range(4)] + [threading.Thread(target=look) for _ in range(2)]
    [t.start() for t in threads]
    [t.join(30) for t in threads]
    assert not any(t.is_alive() for t in threads), "deadlock"
    assert not errors
    assert len(sim.event_log) <= 30


def test_workers_must_be_a_whole_number() -> None:
    client = TestClient(app)
    for bad in ("many", None, [], {}, 2.5, True):
        r = client.post("/api/sim/nothing/workers", json={"workers": bad})
        assert r.status_code == 422, (bad, r.status_code)
    assert client.post("/api/sim/nothing/workers", json={"workers": "3"}).status_code == 404  # fine, but there is no such search
    assert client.post("/api/sim/nothing/workers", json={"workers": 4}).status_code == 404
    assert client.post("/api/sim/nothing/workers", json={}).status_code == 404


def test_the_dead_round_engine_is_gone() -> None:
    client = TestClient(app)
    assert client.post("/api/rounds/start", json={}).status_code == 404
    assert not hasattr(sessions, "RoundRequest") and not hasattr(StudioSessionManager, "start_round")
