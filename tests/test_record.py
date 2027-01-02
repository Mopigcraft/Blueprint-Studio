"""The list a search shows keeps what is known to work."""
import time

import pytest

from bp_studio import judge
from bp_studio.models import BlueprintVariant, StudioConfig
from bp_studio.module_search import ModuleSearch
from bp_studio.search_state import ContinuousSimJob, SimRequest
from bp_studio.sessions import SESSION_MANAGER


def _layout(name: str, side: int, score: float, real: float | None = None) -> BlueprintVariant:
    return BlueprintVariant.model_construct(
        variant_id=name, path_name=name, entities=[], tile_width=side, tile_height=side, items_per_sec=1.0, power_mw=0.0, score=score,
        score_breakdown=None, real_items_per_sec=real, simulated_items_per_sec=real, products=[], strategy_tag="none|vlsi_2d", flow_problems=[],
    )


@pytest.mark.parametrize("no_game", [False, True])  # with Factorio, and with the simulator alone
def test_a_layout_that_held_in_the_game_stays_on_the_list_when_smaller_untested_ones_come(monkeypatch, no_game):
    monkeypatch.setattr(judge, "alone", lambda: no_game)
    sim = ContinuousSimJob("s", SimRequest(config=StudioConfig(target_recipe="rocket-part", target_items_per_sec=1.0)))
    found = {f"small{i}": _layout(f"small{i}", 10 + i, i) for i in range(4)}
    found["held"] = _layout("held", 20, 100.0, real=1.8)
    found["slow"] = _layout("slow", 9, -1.0, real=0.1)
    with sim.lock:
        ModuleSearch._record(sim, found, True, 0.0)
    assert "held" in [v.variant_id for v in sim.variants]
    assert len(sim.variants) == 4
    assert sim.variants[0].variant_id == "small0"  # the order is still by score: only the last place is given up


def test_the_block_engine_leaves_the_silo_alone():
    """It knows nothing of a silo: both layouts it made for one stood still in the game (0.0/s, 180 and 165 tiles)."""
    cfg = StudioConfig(target_recipe="rocket-part", target_items_per_sec=1.0, cpu_workers=2)
    key = SESSION_MANAGER.start_simulation(SimRequest(config=cfg, max_time_sec=12, save_result=False, warm_start=False, simulator_only=True, seed=1))
    while (sim := SESSION_MANAGER.get_sim(key)).status in ("running", "verifying"):
        time.sleep(0.2)
    assert sim.variants
    assert [v.path_name for v in sim.variants if v.algorithm == "block"] == []
