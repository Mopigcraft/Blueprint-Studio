"""Ready shapes come first and are tested beside the search, which ends when it is clearly behind them (1.6). No game is started."""

from __future__ import annotations

from collections import Counter
from pathlib import Path
import time
from typing import Any

import pytest

from bp_studio import judge, simulator
from bp_studio.models import BlueprintVariant, PlacedEntity, StudioConfig
from bp_studio.search_state import GIVE_UP_SEC, ContinuousSimJob, SimRequest
from bp_studio.sessions import StudioSessionManager

CFG = StudioConfig(target_recipe="iron-gear-wheel", target_items_per_sec=10.0)


def _layout(name: str, score: float) -> BlueprintVariant:
    return BlueprintVariant(
        variant_id=name, path_name=name, path_tagline="t", strategy_tag="auto|cells|med|s4", tile_width=int(score), tile_height=1, power_mw=1.0,
        beacons_avg=0.0, max_belt_load_pct=50.0, entities=[PlacedEntity(name="assembling-machine-3", x=0, y=0, width=3, height=3, recipe="iron-gear-wheel")],
        items_per_sec=10.0, occupied_tiles=9, score=score,
    )


def _search(found: float, ago: float, **req: Any) -> ContinuousSimJob:
    sim = ContinuousSimJob("s", SimRequest(config=CFG, **req))
    sim.shape = _layout("shape", 100)
    sim.note_found(_layout("found", found))
    sim.found_from = time.perf_counter() - ago
    return sim


def test_a_search_far_behind_the_ready_shape_ends() -> None:
    assert _search(105, GIVE_UP_SEC + 1).beaten()
    assert not _search(104, GIVE_UP_SEC + 1).beaten()  # close enough to win yet
    assert not _search(200, GIVE_UP_SEC - 2).beaten()  # it has only begun
    sim = _search(200, GIVE_UP_SEC + 1)
    sim.shape = None  # the shape was not tested yet, or is too slow
    assert not sim.beaten()


def test_a_search_goes_on_when_asked_to() -> None:
    for req in ({"search_all": True}, {"stagnation_window_sec": 0}, {"modules": "tower"}, {"objective": "minimize_power"}):
        sim = _search(200, GIVE_UP_SEC + 1, **req)
        assert not sim.beaten() and not sim.given_up, req


def test_rows_the_simulator_is_not_sure_of_share_one_game(monkeypatch: pytest.MonkeyPatch) -> None:
    games: list[dict[str, float]] = []

    def game(variants: list[BlueprintVariant], cfg: StudioConfig, own: dict[str, StudioConfig], **kw: Any) -> dict[str, Any]:
        games.append({v.variant_id: own[v.variant_id].target_items_per_sec for v in variants})
        return {"ok": True, "results": [{"variant_id": v.variant_id, "real_items_per_sec": own[v.variant_id].target_items_per_sec} for v in variants]}

    known = iter([None, 50.0, 10.0, 1.0])  # not known, clearly enough, too close to tell, clearly too slow
    monkeypatch.setattr(judge, "available", lambda: True)
    monkeypatch.setattr(judge, "alone", lambda: False)
    monkeypatch.setattr(judge, "rates", lambda *a, **k: [next(known)])
    monkeypatch.setattr(judge, "verify_variants_in_factorio", game)
    plans = [CFG.model_copy(update={"target_items_per_sec": r}) for r in (4.0, 10.0, 10.0, 10.0)]
    count: Counter[str] = Counter()
    got = judge.measure_rows([(_layout("same name", 9), c, c.target_items_per_sec) for c in plans], None, 600, count)
    assert got == [4.0, 50.0, 10.0, 1.0] and games == [{"row 0": 4.0, "row 2": 10.0}] and count == {"simulator": 2, "game": 1}


@pytest.mark.skipif(not simulator.SIM_BIN.is_file(), reason="the simulator is not built")
def test_a_tested_layout_is_there_within_seconds(tmp_path: Path) -> None:
    cfg = StudioConfig(target_recipe="electronic-circuit", target_items_per_sec=2.0, cpu_workers=2)
    manager = StudioSessionManager()
    sim = manager.get_sim(manager.start_simulation(SimRequest(config=cfg, max_time_sec=30, simulator_only=True, save_result=False, warm_start=False, seed=1, cells_dir=str(tmp_path))))
    assert sim is not None
    while sim.status in ("running", "verifying"):
        time.sleep(0.05)
    assert sim.status == "converged", sim.error
    first = next(t for t in sim.tests if t["ok"])
    whole = [p for p in sim.history if p.get("step") == "whole"]
    assert whole and first["t"] < 15  # the search itself goes on for longer
    assert sim.shape is not None and sim.shape.real_items_per_sec is None and sim.shape.simulated_items_per_sec
    assert sim.variants[0].score <= sim.shape.score + 1e-9
