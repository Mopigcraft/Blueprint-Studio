"""Uranium processing: two products by two belts, and a rate that is counted from the throws, not from the rare product."""

import pytest

from bp_studio import judge
from bp_studio.cells import _fed, has_ports
from bp_studio.chance import one_throw
from bp_studio.flow import check_flow
from bp_studio.models import StudioConfig
from bp_studio.oracle import oracle_available, reaches_rate, verify_variants_in_factorio
from bp_studio.patterns import pattern_pieces
from bp_studio.planner import solve_production_dag

RECIPE = "uranium-processing"
MODULES = [("none", "none"), ("max_prod_speed_beacons", "none"), ("max_prod_speed_beacons", "compact")]


def _config(rate: float, preset: str = "none", beacons: str = "none", **more) -> StudioConfig:
    return StudioConfig(target_recipe=RECIPE, target_items_per_sec=rate, module_preset=preset, beacon_strategy=beacons, **more)


def test_only_a_shared_throw_is_counted_apart():
    assert one_throw(RECIPE) == (["uranium-235", "uranium-238"], pytest.approx(0.007))
    assert one_throw("iron-plate") is None and one_throw("yumako-processing") is None and one_throw("jellynut-processing") is None


def test_a_short_rate_does_not_pass_for_a_rare_product():
    assert reaches_rate(0.003, 0.005)  # as for every other recipe: chance in a test of ten minutes
    assert not reaches_rate(0.003, 0.005, RECIPE) and not reaches_rate(0.0048, 0.005, RECIPE)
    assert reaches_rate(0.00486, 0.005, RECIPE)
    assert reaches_rate(0.003, 0.005, "iron-plate")


@pytest.mark.parametrize("preset,beacons", MODULES)
@pytest.mark.parametrize("rate", [0.0005, 0.005, 0.01, 0.03])
def test_two_products_leave_by_two_belts(rate, preset, beacons):
    cfg = _config(rate, preset, beacons)
    dag = solve_production_dag(cfg)
    piece = pattern_pieces(dag.stages, cfg, tight=True)[0]
    machines = sum(1 for e in piece.entities if e.recipe)
    out: dict = {}
    for q in piece.outputs:
        out.setdefault(q.item, []).append(q.tile)
    assert set(out) == {"uranium-235", "uranium-238"} and not set(out["uranium-235"]) & set(out["uranium-238"])
    splitters = [e for e in piece.entities if e.name.endswith("splitter")]
    assert len(splitters) == len(out["uranium-235"]) and all(e.splitter["filter"] == "uranium-235" for e in splitters)
    assert piece.width * piece.height <= 40 + 40 * machines
    entries: dict = {}
    for q in piece.inputs:
        entries.setdefault(q.item, []).append(q.tile)
    for item, tiles in out.items():
        routes: dict = {"exits": tiles}
        share, problems = check_flow(piece.entities, entries, True, routes=routes)
        assert share == 1.0, problems
        # what gets to these exits is this product only, and it gets there from every machine
        assert {name for name, by in routes["by_item"].items() if any(exit_ for _, exit_ in by.values())} == {item}
        assert len(routes["by_item"][item]) == machines and all(exit_ for _, exit_ in routes["by_item"][item].values())


@pytest.mark.parametrize("preset,beacons", MODULES)
def test_it_can_be_fed(preset, beacons):
    cfg = _config(0.01, preset, beacons)
    dag = solve_production_dag(cfg)
    v = _fed(pattern_pieces(dag.stages, cfg)[0], dag, cfg)
    assert v is not None and has_ports(v, cfg, dag) and v.items_per_sec == pytest.approx(0.01)


@pytest.mark.skipif(not judge.available(), reason="no simulator")
def test_the_simulator_counts_the_throws():
    cfg = _config(0.005)
    dag = solve_production_dag(cfg)
    v = _fed(pattern_pieces(dag.stages, cfg)[0], dag, cfg)
    rate = judge.rates([v], cfg, 36_000)[0]
    assert rate is not None and rate >= 0.97 * 0.005


@pytest.mark.game
@pytest.mark.skipif(not oracle_available(), reason="no Factorio")
@pytest.mark.parametrize("rate,preset,beacons", [
    (0.005, "none", "none"), (0.01, "none", "none"), (0.03, "none", "none"), (0.01, "max_prod_speed_beacons", "compact"),
    (0.03, "max_prod_speed_beacons", "compact"),
])
def test_in_the_game(rate, preset, beacons):
    cfg = _config(rate, preset, beacons)
    dag = solve_production_dag(cfg)
    v = _fed(pattern_pieces(dag.stages, cfg, tight=True)[0], dag, cfg)
    report = verify_variants_in_factorio([v], cfg, measure_ticks=36_000)
    assert report["ok"], report["error"]
    r = report["results"][0]
    assert not r["failed_placements"] and not r["blocked"], r
    assert r["real_items_per_sec"] >= 0.97 * rate, r
    # both came out, each at its own exit (about 0.7% of the items are the rare one)
    out = r["delivered"]
    assert out["uranium-238"] > 100 and 0 < out["uranium-235"] < 0.03 * out["uranium-238"], out
