"""A player without display panels (`circuit-network` not researched) ordered blue science and got "no layout": the checks
found the entries of a layout by their panels, and there were none. Now every layout has them, and the blueprint leaves
them out (`test_poles.test_panels_that_are_switched_off_are_not_in_the_blueprint`)."""
from __future__ import annotations

from bp_studio.models import BeaconStrategy, StudioConfig
from bp_studio.planner import solve_production_dag
from bp_studio.vlsi_bridge import _build_problem_spec, run_rust_vlsi

CFG = StudioConfig(target_recipe="electronic-circuit", target_items_per_sec=1.0, module_preset="none",  # type: ignore[arg-type]
                   beacon_strategy=BeaconStrategy.NONE, add_io_signposts=False)


def test_the_engine_is_always_asked_for_them() -> None:
    assert _build_problem_spec(CFG, solve_production_dag(CFG), BeaconStrategy.NONE, "area", 1000, 2, 1)["add_io_signposts"] is True


def test_a_layout_of_the_engine_has_them() -> None:
    found, _stats = run_rust_vlsi(CFG, BeaconStrategy.NONE, time_limit_ms=3000, workers=2)
    assert found and all(any(e.role == "signpost" for e in v.entities) for v in found)
