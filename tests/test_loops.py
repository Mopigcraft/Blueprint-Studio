"""Kovarex enrichment: a recipe that takes 40 uranium-235 and gives 41 (`loops.py`)."""

import pytest

from bp_studio.catalog import get_recipe, left_per_craft, loop_items, made_per_craft, research_of
from bp_studio.flow import check_flow
from bp_studio.exporter import first_fill_note
from bp_studio.loops import FILL, fill_note, first_fill, is_loop, self_feeding
from bp_studio.models import BeaconStrategy, StudioConfig
from bp_studio.module_search import whole_patterns
from bp_studio.modules import module_config, tidied
from bp_studio.oracle import oracle_available, verify_variants_in_factorio
from bp_studio.planner import inspect_recipe_supply, solve_production_dag
from bp_studio.simulator import SIM_BIN, run, spec_of

KOVAREX = "kovarex-enrichment-process"
simulated = pytest.mark.skipif(not SIM_BIN.is_file(), reason="the simulator is not built")


def _cfg(rate: float, modules: str = "none", beacons: str = "none", **more) -> StudioConfig:
    return StudioConfig(target_recipe=KOVAREX, target_items_per_sec=rate, module_preset=modules, beacon_strategy=beacons, **more)


def test_only_what_is_over_counts():
    r = get_recipe(KOVAREX)
    assert set(loop_items(r)) == {"uranium-235", "uranium-238"}
    assert left_per_craft(r, "uranium-235", 1.0) == 1 and left_per_craft(r, "uranium-238", 1.0) == -3
    # productivity works on the one new piece, not on the 41 that come out
    assert left_per_craft(r, "uranium-235", 1.2) == pytest.approx(1.2) and made_per_craft(r, "uranium-235", 1.2) == pytest.approx(41.2)
    assert not is_loop("uranium-processing") and loop_items(get_recipe("iron-gear-wheel")) == ()


def test_the_plan_counts_net():
    dag = solve_production_dag(_cfg(0.1))
    assert dag.stages[0].machine_count == 6
    assert dag.raw_inputs_per_sec == {"uranium-238": pytest.approx(0.3)} and dag.byproducts_per_sec == {}
    assert "uranium-235" not in str(inspect_recipe_supply(KOVAREX).get("raw_inputs", ""))


@pytest.mark.parametrize("rate,modules,beacons", [(0.0166, "none", "none"), (0.1, "none", "none"), (0.3, "max_prod_speed_beacons", "auto")])
def test_the_block_is_whole(rate, modules, beacons):
    v = whole_patterns(_cfg(rate, modules, beacons))[0]
    taken = [(x, y) for e in v.entities for x in range(e.x, e.x2) for y in range(e.y, e.y2)]
    assert len(taken) == len(set(taken)) and not v.flow_problems
    machines = sum(1 for e in v.entities if e.recipe)
    assert fill_note(v.entities) == {"uranium-235": 40 * FILL * machines}
    assert first_fill(get_recipe(KOVAREX)) == {"uranium-235": 40 * FILL}


def test_without_a_first_fill_or_without_the_way_back_nothing_runs():
    v = whole_patterns(_cfg(0.1))[0]
    fresh = {"uranium-238": [next((e.x, e.y) for e in v.entities if e.icon_name == "uranium-238")]}
    assert check_flow(v.entities, fresh, True)[0] == 1.0
    empty = [e.model_copy(update={"start": {}}) for e in v.entities]
    assert check_flow(empty, fresh, True)[0] == 0.0
    cut = [e for e in v.entities if not (e.start and not e.recipe)]  # the loop's belt taken out
    assert check_flow(cut, fresh, True)[0] < 1.0


@simulated
@pytest.mark.parametrize("rate,modules,beacons,belt,arm", [
    (0.1, "none", "none", "turbo-transport-belt", "stack-inserter"), (0.1, "none", "none", "transport-belt", "inserter"),
    (0.3, "max_prod_speed_beacons", "auto", "turbo-transport-belt", "stack-inserter"), (0.5, "none", "none", "turbo-transport-belt", "stack-inserter"),
])
def test_no_more_leaves_than_is_made(rate, modules, beacons, belt, arm):
    """All centrifuges end a craft together. That wave ran over the loop into the exit: 0.15/s left of 0.1/s made, and
    after some hours the block stood still. Two hours after the last piece was laid on the loop nothing of that may show."""
    cfg = _cfg(rate, modules, beacons, belt_tier=belt, inserter_tier=arm)
    v = whole_patterns(cfg)[0]
    out = run([spec_of(v, cfg, research_of(cfg), 400_000, 108_000)])[0]
    assert min(out["working"]) > 0.98 and set(out["outs"]) == {"uranium-235"}
    assert out["made"] >= rate * 0.97 and out["outs"]["uranium-235"] == pytest.approx(out["made"], rel=0.03)


def test_one_lane_sets_how_big_a_block_can_be():
    """24 centrifuges with beacons want 67 uranium-235 a second, one lane of the fastest belt brings 30."""
    assert whole_patterns(_cfg(1.5, "max_prod_speed_beacons", "auto")) == []


@pytest.mark.skipif(not oracle_available(), reason="Factorio is not installed")
def test_kovarex_in_the_game():
    cfg = _cfg(0.1)
    rep = verify_variants_in_factorio(whole_patterns(cfg)[:1], cfg, measure_ticks=36_000, warmup=28_800)
    assert rep["ok"] and rep["results"][0]["real_items_per_sec"] >= 0.097


@simulated
def test_the_block_feeds_itself_after_one_fill():
    """No uranium-235 from anywhere but the first fill by hand: it still comes to its rate, and what leaves is new."""
    cfg = _cfg(0.1)
    v = whole_patterns(cfg)[0]
    for e in v.entities:
        if e.start and not e.recipe:
            e.start = {}  # the test's own help with filling the loop
    said = self_feeding(v)
    assert said and said["total"] == 480 and said["item"] == "uranium-235"
    out = run([spec_of(v, cfg, research_of(cfg), (said["minutes"] + 10) * 3600, 108_000)])[0]
    assert out["made"] >= 0.099 and out["outs"]["uranium-235"] == pytest.approx(0.1, rel=0.05)


def test_the_player_is_told():
    cfg = _cfg(0.1)
    v = whole_patterns(cfg)[0]
    assert "feeds itself" in first_fill_note(v) and "480 in all" in first_fill_note(v)
    plain = v.model_copy(update={"entities": [e.model_copy(update={"start": {}}) for e in v.entities]})
    assert self_feeding(plain) is None and first_fill_note(plain) == ""


@pytest.mark.parametrize("copies", [1, 8])
def test_nothing_tidies_the_loop_away(copies):
    """The bend that brings the wave down to one lane looked needless, was taken out, and the block gave nothing."""
    one = module_config(_cfg(0.1, "midgame_tier2", "auto", belt_tier="transport-belt", inserter_tier="inserter"), copies)
    v = (whole_patterns(one) or whole_patterns(one.model_copy(update={"beacon_strategy": BeaconStrategy.NONE})))[0]
    assert tidied(v, one) is v


@simulated
def test_the_check_after_the_search_waits_for_the_waves():
    """With 4 minutes of run-up a good block of 0.318/s measured 0.204/s, and the search made it 1.6 times as big."""
    from bp_studio import judge

    cfg = _cfg(0.15, belt_tier="transport-belt", inserter_tier="inserter")
    v = whole_patterns(cfg)[0]
    assert judge.rates([v], cfg, 3_600)[0] >= 0.15 * 0.97


@simulated
@pytest.mark.parametrize("rate", [0.0166, 0.035, 0.1])
def test_the_minutes_until_the_surplus_are_about_right(rate):
    cfg = _cfg(rate)
    v = whole_patterns(cfg)[0]
    said = self_feeding(v)["minutes"]
    for e in v.entities:
        if e.start and not e.recipe:
            e.start = {}
    out = run([spec_of(v, cfg, research_of(cfg), (said + 5) * 3600, 36_000)])[0]
    assert out["outs"].get("uranium-235", 0) >= rate * 0.8, said


def test_no_quality_modules_where_the_game_refuses_them():
    v = whole_patterns(_cfg(0.1, "quality_grind"))[0]
    assert {m for e in v.entities if e.recipe for m in e.modules} == {"productivity-module-3"}


@simulated
def test_an_own_blueprint_whose_loop_waits_is_refused_with_the_reason():
    """Our block needs a longer and bigger first fill than an own blueprint is counted with: any rate would be wrong."""
    from bp_studio import own
    from bp_studio.exporter import export_blueprint_string

    cfg = _cfg(0.1)
    o = own.read(export_blueprint_string(whole_patterns(cfg)[0], cfg))
    with pytest.raises(own.Refused) as why:
        own.ask(o)
    assert why.value.code == "feeds_itself"
