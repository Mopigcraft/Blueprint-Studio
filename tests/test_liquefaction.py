"""Coal liquefaction: a refinery takes 25 heavy oil and gives 90 (`liquefaction.py`)."""

import time

import pytest

from bp_studio.catalog import get_recipe, left_per_craft, loop_items
from bp_studio.exporter import first_fill_note, to_draftsman_blueprint
from bp_studio.liquefaction import KEEP, MOST, first_fill
from bp_studio.loops import self_feeding
from bp_studio.models import StudioConfig
from bp_studio.module_search import whole_patterns
from bp_studio.modules import stack, tidied
from bp_studio.oracle import oracle_available, verify_variants_in_factorio
from bp_studio.planner import inspect_recipe_supply, solve_production_dag
from bp_studio.judge import available
from bp_studio.simulator import Unsupported, rate_of, run, spec_of
from bp_studio.catalog import research_of

COAL = "coal-liquefaction"


def _cfg(rate: float, modules: str = "none", **more) -> StudioConfig:
    return StudioConfig(target_recipe=COAL, target_items_per_sec=rate, module_preset=modules, beacon_strategy="none", **more)


def test_the_plan_counts_net_and_takes_coal_and_steam():
    r = get_recipe(COAL)
    assert r.problem == "" and loop_items(r) == ("heavy-oil",)
    assert left_per_craft(r, "heavy-oil", 1.0) == 65 and left_per_craft(r, "heavy-oil", 1.3) == pytest.approx(25 + 65 * 1.3 - 25)
    dag = solve_production_dag(_cfg(60))
    assert [s.recipe.name for s in dag.stages] == [COAL] and dag.stages[0].machine_count == 5
    assert set(dag.raw_inputs_per_sec) == {"coal", "steam"} and set(dag.byproducts_per_sec) == {"light-oil", "petroleum-gas"}
    assert "heavy-oil" not in inspect_recipe_supply(COAL).get("raw_inputs", [])
    # nobody else gets heavy oil from it unasked: it would have to be filled by hand
    assert "coal-liquefaction" not in [s.recipe.name for s in solve_production_dag(StudioConfig(target_recipe="lubricant")).stages]


@pytest.mark.parametrize("rate,modules", [(13, "none"), (60, "none"), (200, "midgame_tier2")])
def test_the_row_is_whole(rate, modules):
    v = whole_patterns(_cfg(rate, modules))[0]
    taken = [(x, y) for e in v.entities for x in range(e.x, e.x2) for y in range(e.y, e.y2)]
    assert len(taken) == len(set(taken)) and not v.flow_problems
    n = sum(1 for e in v.entities if e.recipe)
    assert [e.start for e in v.entities if e.start] == [{"heavy-oil": first_fill(n)}]
    said = self_feeding(v)
    assert said["total"] == first_fill(n) and said["item"] == "heavy-oil" and "feeds itself" in first_fill_note(v)
    assert tidied(v, _cfg(rate, modules)) is v


def test_the_refineries_get_their_modules():
    v = whole_patterns(_cfg(60, "midgame_tier2"))[0]
    assert all(sum(e.modules.values()) == 3 for e in v.entities if e.recipe)


def test_two_rows_have_two_tanks_to_fill():
    v = whole_patterns(_cfg(26))[0]
    two = stack(v, 2)
    assert self_feeding(two)["machines"] == 2 and self_feeding(two)["total"] == 2 * self_feeding(v)["total"]


def test_the_blueprint_has_the_wire():
    cfg = _cfg(26)
    bp = to_draftsman_blueprint(whole_patterns(cfg)[0], cfg)
    out = bp.to_dict()["blueprint"]
    pump = next(e for e in out["entities"] if e["name"] == "pump")
    assert pump["control_behavior"]["circuit_enabled"] and pump["control_behavior"]["circuit_condition"]["constant"] == KEEP
    tank = next(e["entity_number"] for e in out["entities"] if e["name"] == "storage-tank")
    red = [w for w in out["wires"] if w[1] in (1, 2)]
    assert len(red) == 1 and {red[0][0], red[0][2]} == {tank, pump["entity_number"]}


def _simulated(v, cfg) -> float:
    spec = spec_of(v, cfg, research_of(cfg), 14_400, 18_000)
    return rate_of(spec, run([spec])[0])


def _filled(v, amount: int):
    return v.model_copy(update={"entities": [e.model_copy(update={"start": {"heavy-oil": amount}}) if e.start else e for e in v.entities]})


@pytest.mark.skipif(not available(), reason="the simulator is not built")
@pytest.mark.parametrize("rate,count", [(13, 1), (60, 5), (240, 21)])
def test_the_simulator_needs_one_craft_for_every_refinery(rate, count):
    """The same edges as in the game: with 25 heavy oil for each the row runs, with a barrel less it never starts."""
    cfg = _cfg(rate)
    v = whole_patterns(cfg)[0]
    assert sum(1 for e in v.entities if e.recipe) == count
    assert _simulated(v, cfg) >= rate
    assert _simulated(_filled(v, 25 * count), cfg) >= rate
    assert _simulated(_filled(v, 25 * count - 5), cfg) == 0
    assert _simulated(_filled(v, 0), cfg) == 0


def test_a_level_the_tank_cannot_hold_is_left_to_the_game():
    cfg = _cfg(26)
    v = whole_patterns(cfg)[0]
    high = v.model_copy(update={"entities": [e.model_copy(update={"condition": {**e.condition, "above": 26_000}}) if e.condition else e for e in v.entities]})
    with pytest.raises(Unsupported):
        spec_of(high, cfg, research_of(cfg), 3600, 3600)


def test_too_much_for_one_row_gives_nothing():
    assert whole_patterns(_cfg(240, belt_tier="transport-belt", inserter_tier="fast-inserter")) == []
    assert MOST * 65 / 5 > 240  # the highest rate that can be asked for fits one row of the fastest belt


@pytest.mark.skipif(not oracle_available(), reason="Factorio is not installed")
def test_coal_liquefaction_in_the_game():
    """One fill: the rate is there, long after the tank and the pipes would be full if nothing left. No fill: nothing.
    The sink on the exit takes all it can get, which without the wire would leave the refineries with nothing."""
    cfg = _cfg(60)
    v = whole_patterns(cfg)[0]
    empty = v.model_copy(update={"variant_id": "empty", "entities": [e.model_copy(update={"start": {}}) for e in v.entities]})
    rep = verify_variants_in_factorio([v, empty], cfg, measure_ticks=18_000, warmup=36_000)
    got = {r["variant_id"]: r["real_items_per_sec"] for r in rep["results"]}
    assert rep["ok"] and got[v.variant_id] >= 0.97 * 60 and got["empty"] == 0

def test_plain_arms_are_too_slow_and_the_player_is_told_which_ones_help():
    """It said "long-handed inserters", which do not help here."""
    from bp_studio.sessions import SESSION_MANAGER, SimRequest

    cfg = _cfg(60, inserter_tier="inserter")
    assert not whole_patterns(cfg) and whole_patterns(_cfg(60, inserter_tier="fast-inserter"))
    sim_id = SESSION_MANAGER.start_simulation(SimRequest(config=cfg, max_time_sec=10, save_result=False, warm_start=False))
    sim = SESSION_MANAGER.get_sim(sim_id)
    for _ in range(200):
        if sim.status not in ("running", "verifying"):
            break
        time.sleep(0.1)
    assert sim.error.startswith("This block needs fast inserters")
