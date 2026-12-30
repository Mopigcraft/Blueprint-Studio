"""What the program says it is busy with, for the page of the tests."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from bp_studio import server


def test_a_running_search_is_told_with_its_threads_and_a_finished_one_is_not(monkeypatch: pytest.MonkeyPatch) -> None:
    def search(status: str) -> SimpleNamespace:
        cfg = SimpleNamespace(target_recipe="plastic-bar", target_items_per_sec=5.0, cpu_workers=7)
        return SimpleNamespace(status=status, req=SimpleNamespace(config=cfg, max_time_sec=120.0), _step="cells", copies=2, best_area=300, started_at=0.0)

    monkeypatch.setattr(server.SESSION_MANAGER, "_sims", {"a": search("converged"), "b": search("running")})
    monkeypatch.setitem(server._MALL_JOB, "job", None)
    monkeypatch.setitem(server._OWN_JOB, "job", None)
    (job,) = server.api_jobs()
    assert (job["kind"], job["item"], job["threads"], job["step"], job["limit"]) == ("line", "plastic-bar", 7, "cells", 120.0)
