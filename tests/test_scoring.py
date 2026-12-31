"""Ranking rules shared by the Rust and Python engines."""

from __future__ import annotations

import json
import subprocess
import time

import pytest
from fastapi.testclient import TestClient

from bp_studio.catalog import BEACON_EFF, compute_beacon_effects
from bp_studio.models import BeaconStrategy, QualityTier, StudioConfig
from bp_studio.planner import solve_production_dag
from bp_studio.scoring import compute_score, effective_rate
from bp_studio.server import app
from bp_studio.rows_engine import _worker_explore_path
from bp_studio.search_state import _thin_history
from bp_studio.vlsi_bridge import RUST_BIN, _build_problem_spec, _solution_to_variant


def _score(objective: str = "balanced", width: int = 30, ips: float = 8.0, power: float = 50.0):
    return compute_score(
        objective=objective, area=width * 20, width=width, height=20, transport_tiles=100,
        power_mw=power, items_per_sec=ips, target=8.0,
    )


@pytest.mark.parametrize("objective", ["balanced", "optimize_space", "minimize_power"])
def test_overproduction_earns_nothing(objective: str) -> None:
    assert _score(objective, ips=12.0).score == pytest.approx(_score(objective, ips=8.0).score)
    assert _score(objective, width=32, ips=12.0).score > _score(objective, width=30, ips=8.0).score


def test_max_output_goal_still_rewards_extra_output() -> None:
    assert _score("max_output_beacons", width=32, ips=12.0).score < _score("max_output_beacons").score


def test_meeting_the_target_beats_a_smaller_layout_that_misses_it() -> None:
    assert _score(width=30, ips=8.0).score < _score(width=20, ips=7.0).score


def test_breakdown_terms_add_up_to_the_score() -> None:
    b = _score(ips=6.0)
    assert sum(t.tiles for t in b.terms) == pytest.approx(b.total_tiles)
    assert b.total_tiles / b.counted_per_sec == pytest.approx(b.score)


def test_weakest_stage_limits_the_output() -> None:
    # Final stage could make 11/s, but an upstream stage sustains only 90% of the 8/s target.
    assert effective_rate(11.0, 8.0, [0.9, 1.375]) == pytest.approx(7.2)


def _beacons_around(e: dict, beacons: list[dict]) -> int:
    """Beacons whose 9x9 aura touches the machine, counted as the engines do."""
    return sum(1 for b in beacons if b["x"] - 3 < e["x"] + e["width"] and b["x"] + 6 > e["x"] and b["y"] - 3 < e["y"] + e["height"] and b["y"] + 6 > e["y"])


def _python_rates(sol: dict, spec: dict, cfg: StudioConfig) -> tuple[float, float]:
    """Output per second and power in MW of a Rust layout, worked out again from the catalog (not from the Rust formulas)."""
    beacons = [e for e in sol["entities"] if e["role"] == "beacon"]
    machines = iter(spec["machines"])
    last = max(m["stage_idx"] for m in spec["machines"])
    prod: dict[int, float] = {}
    need: dict[int, float] = {}
    power = 0.48 * len(beacons) + 0.05 * sum(1 for e in sol["entities"] if e["role"] == "inserter")
    for e in sol["entities"]:
        if e["role"] != "primary":
            continue
        m = next(machines)
        b_spd, b_pwr = compute_beacon_effects(_beacons_around(e, beacons), spec["beacon_module"], cfg.quality)
        speed = m["base_speed"] * max(0.2, 1 + m["module_speed_bonus"] + b_spd)
        prod[m["stage_idx"]] = prod.get(m["stage_idx"], 0.0) + speed / m["energy_required"] * m["result_amount"] * m["eff_prod"]
        need[m["stage_idx"]] = max(need.get(m["stage_idx"], 0.0), m["stage_required_ips"])
        power += m["power_kw"] * max(0.2, 1 + m["module_power_bonus"] + b_pwr) / 1000
    ips = min(prod[last], *(cfg.target_items_per_sec * prod[k] / need[k] for k in prod if need[k] > 1e-6))
    return ips, power


@pytest.mark.parametrize(
    ("objective", "quality"),
    [(o, "normal") for o in ("balanced", "optimize_space", "max_output_beacons", "minimize_power")]
    + [("balanced", q) for q in ("uncommon", "rare", "epic", "legendary")],
)
def test_rust_and_python_agree_on_score_and_winner(objective: str, quality: str) -> None:
    cfg = StudioConfig(target_recipe="advanced-circuit", target_items_per_sec=8.0, quality=quality)
    strat = BeaconStrategy.COMPACT
    dag = solve_production_dag(cfg, beacon_strategy_override=strat)
    # in so short a time some searches end with starved layouts only; on a slow computer all of them can, so the last ones get longer
    for seed, ms in ((7, 5000), (8, 5000), (9, 5000), (10, 5000), (11, 20000), (12, 20000)):
        if _agree(cfg, dag, strat, objective, seed, ms):
            return
    pytest.fail("no search gave a layout that works")


def _agree(cfg: StudioConfig, dag: object, strat: BeaconStrategy, objective: str, seed: int, ms: int) -> bool:
    quality = cfg.quality
    spec = _build_problem_spec(cfg, dag, strat, objective, ms, 4, seed)
    assert spec["beacon_efficiency"] == BEACON_EFF[QualityTier(quality)]
    # Streaming mode is what the UI uses.
    spec.update(stream=True, max_workers=4, stagnation_window_ms=0)
    proc = subprocess.run([str(RUST_BIN)], input=json.dumps(spec) + "\n", text=True, capture_output=True, timeout=60, check=True)
    last = json.loads(proc.stdout.strip().splitlines()[-1])
    sols = last["solutions"]
    variants = [_solution_to_variant(s, i, cfg, dag, strat, objective, seed, "t", 0, 0, 0) for i, s in enumerate(sols)]
    # Rust does not see a starved machine; the flow check in Python then has to rank the layout lower
    for sol, v in zip(sols, variants):
        if v.flow_problems:
            assert v.score > sol["score"]
    works = [(sol, v) for sol, v in zip(sols, variants) if not v.flow_problems]
    if not works:
        return False
    for sol, v in works:
        assert v.score == pytest.approx(sol["score"], rel=1e-9)
    assert [v.score for _, v in works] == sorted(v.score for _, v in works)
    if not variants[0].flow_problems:
        assert last["best_eff"] == pytest.approx(variants[0].score_breakdown.efficiency, abs=1e-3)
    # The numbers behind the score must follow the catalog for every quality of the beacons
    for sol in sols:
        ips, power = _python_rates(sol, spec, cfg)
        assert sol["actual_target_ips"] == pytest.approx(ips, abs=2e-3)
        assert sol["power_mw"] == pytest.approx(power, abs=0.02)
    return True


def test_python_engine_scores_the_final_layout() -> None:
    cfg = StudioConfig(target_recipe="electronic-circuit", target_items_per_sec=16.0)
    best = _worker_explore_path(cfg.model_dump(), "compact", "compact_strip", False, "p", "t", 0.5, 1)["best"]
    b = best["score_breakdown"]
    assert b["terms"][0]["tiles"] == best["tile_width"] * best["tile_height"]
    assert best["score"] == b["score"]


def test_thinned_history_keeps_the_beginning_and_improvements() -> None:
    hist: list[dict] = []
    for i in range(5000):
        hist.append({"t": i, "imp": i == 7})
        hist = _thin_history(hist)
    assert len(hist) <= 600
    assert hist[0]["t"] == 0 and hist[-1]["t"] == 4999
    assert any(p["t"] == 7 for p in hist)


def test_stop_takes_effect_quickly_while_cells_are_chosen() -> None:
    client = TestClient(app)
    cfg = {"target_recipe": "speed-module", "target_items_per_sec": 5.0, "cpu_workers": 4}
    sim_id = client.post("/api/sim/start", json={"config": cfg, "stagnation_window_sec": 0}).json()["sim_id"]
    time.sleep(3)
    st = client.get(f"/api/sim/{sim_id}").json()
    assert st["status"] == "running"
    assert next(a for a in st["algorithms"] if a["name"] == "puzzle")["state"] == "running"
    t0 = time.perf_counter()
    client.post(f"/api/sim/{sim_id}/stop")
    while client.get(f"/api/sim/{sim_id}").json()["status"] == "running":
        assert time.perf_counter() - t0 < 15
        time.sleep(0.05)
