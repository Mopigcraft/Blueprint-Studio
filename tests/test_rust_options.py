"""Options that the Rust engine must follow like the Python one: belt tiers, pole type, long inserters."""

from __future__ import annotations

import json
import math
import subprocess
from typing import Any

import pytest

from bp_studio.models import BeaconStrategy, StudioConfig
from bp_studio.patterns import pattern_pieces
from bp_studio.planner import solve_production_dag
from bp_studio.vlsi_bridge import RUST_BIN, _build_problem_spec

YELLOW = {"transport-belt", "underground-belt", "splitter"}


def _run(cfg: StudioConfig, drop: tuple[str, ...] = (), budget_ms: int = 3000, **over: Any) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    strat = BeaconStrategy.COMPACT
    dag = solve_production_dag(cfg, beacon_strategy_override=strat)
    spec = _build_problem_spec(cfg, dag, strat, "balanced", budget_ms, 4, 7)
    spec.update(stream=True, max_workers=4, stagnation_window_ms=0)
    spec.update(over)
    for k in drop:
        del spec[k]
    proc = subprocess.run([str(RUST_BIN)], input=json.dumps(spec) + "\n", text=True, capture_output=True, timeout=40, check=True)
    return spec, json.loads(proc.stdout.strip().splitlines()[-1])["solutions"]


def test_yellow_factory_gets_no_weaving_and_no_red_tunnels() -> None:
    cfg = StudioConfig(target_recipe="advanced-circuit", target_items_per_sec=3.0, belt_tier="transport-belt", allow_belt_weaving=True)
    spec, sols = _run(cfg)
    assert spec["allow_belt_weaving"] is False  # yellow is the slowest belt: no other tier to weave with
    assert sols
    for sol in sols:
        belts = {e["name"] for e in sol["entities"] if "belt" in e["name"] or "splitter" in e["name"]}
        assert belts <= YELLOW, belts


def test_alt_belt_is_never_the_faster_one() -> None:
    for tier, alt in (("fast-transport-belt", 15.0), ("express-transport-belt", 30.0), ("turbo-transport-belt", 45.0)):
        cfg = StudioConfig(target_recipe="advanced-circuit", target_items_per_sec=3.0, belt_tier=tier)
        dag = solve_production_dag(cfg, beacon_strategy_override=BeaconStrategy.COMPACT)
        spec = _build_problem_spec(cfg, dag, BeaconStrategy.COMPACT, "balanced", 1000, 1, 1)
        assert spec["belt_alt_capacity"] == alt < spec["belt_capacity"]
        assert spec["allow_belt_weaving"] is True


def test_woven_belts_follow_the_alt_capacity() -> None:
    cfg = StudioConfig(target_recipe="advanced-circuit", target_items_per_sec=8.0, belt_tier="turbo-transport-belt")
    spec, sols = _run(cfg)
    assert spec["belt_alt_capacity"] == 45.0 and spec["belt_alt_ug_name"] == "express-underground-belt"
    # With an alt belt that carries nothing, no net may be given a tunnel of it
    for _ in range(3):
        _, none = _run(cfg, belt_alt_capacity=0.0)
        assert not any(e["name"] == "express-underground-belt" for sol in none for e in sol["entities"])
    if not any(e["name"] == "express-underground-belt" for sol in sols for e in sol["entities"]):
        pytest.skip("this search did not weave, so there is nothing to compare")


def test_small_poles_power_every_machine_with_one_grid() -> None:
    cfg = StudioConfig(target_recipe="advanced-circuit", target_items_per_sec=8.0, pole_type="small-electric-pole")
    _, sols = _run(cfg, budget_ms=8000)  # 3 s found nothing on a busy computer
    assert sols
    for sol in sols:
        ents = sol["entities"]
        poles = [e for e in ents if e["role"] == "pole"]
        assert poles and {p["name"] for p in poles} == {"small-electric-pole"}
        for e in ents:
            if e["role"] in ("primary", "inserter", "beacon"):
                # supply area 5x5 around a 1x1 pole: 2 tiles on every side
                assert any(p["x"] - 2 < e["x"] + e["width"] and p["x"] + 3 > e["x"] and p["y"] - 2 < e["y"] + e["height"] and p["y"] + 3 > e["y"] for p in poles), e
        # wire reach 7.5, centre to centre: everything must be one grid
        seen, todo = {0}, [0]
        while todo:
            a = poles[todo.pop()]
            for j, b in enumerate(poles):
                if j not in seen and math.hypot(a["x"] - b["x"], a["y"] - b["y"]) <= 7.5 + 1e-6:
                    seen.add(j)
                    todo.append(j)
        assert len(seen) == len(poles)


def test_long_inserters_off_means_none_in_either_engine() -> None:
    cfg = StudioConfig(target_recipe="advanced-circuit", target_items_per_sec=8.0, allow_long_inserters=False)
    spec, sols = _run(cfg, budget_ms=12000)  # a hard case: 3 s found nothing on GitHub's slower machines
    assert spec["allow_long_inserters"] is False
    assert sols
    for sol in sols:
        assert not [e for e in sol["entities"] if e["name"] == "long-handed-inserter"]
    # Patterns with a far belt are skipped
    dag = solve_production_dag(StudioConfig(target_recipe="electronic-circuit", target_items_per_sec=6.0, allow_long_inserters=True))
    cfg_on = StudioConfig(target_recipe="electronic-circuit", target_items_per_sec=6.0, allow_long_inserters=True)
    cfg_off = cfg_on.model_copy(update={"allow_long_inserters": False})
    on = pattern_pieces(dag.stages, cfg_on)
    off = pattern_pieces(dag.stages, cfg_off)
    assert any(e.name == "long-handed-inserter" for p in on for e in p.entities)
    assert len(off) < len(on)
    assert all(e.name != "long-handed-inserter" for p in off for e in p.entities)


def test_old_specs_without_the_new_fields_still_run() -> None:
    cfg = StudioConfig(target_recipe="advanced-circuit", target_items_per_sec=3.0)
    _, sols = _run(cfg, drop=("beacon_efficiency", "belt_alt_capacity", "allow_long_inserters"))
    assert sols
