"""What the plan says about quality modules, machines, supplies and the audit (2026-12-24)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from bp_studio import simulator
from bp_studio.auditor import audit_variant
from bp_studio.catalog import get_recipe
from bp_studio.models import BeaconStrategy, ModulePreset, StudioConfig, SupplyChoices
from bp_studio.oracle import _build_control_lua, has_quality_modules, oracle_available, verify_variants_in_factorio
from bp_studio.planner import inspect_recipe_supply, settled, solve_production_dag
from bp_studio.rows_engine import _build_variant_from_params
from bp_studio.server import app


def _variant(cfg: StudioConfig):
    v, _ = _build_variant_from_params(
        cfg=cfg, beacon_strategy=BeaconStrategy.NONE, pack_mode="compact_strip", use_substation=True, beacon_stride=4,
        beacon_offset=0, machine_gap=0, path_name="Test", path_tagline="Test", variant_id="test",
    )
    assert v is not None
    return v


def _quality(recipe: str, rate: float = 1.0) -> StudioConfig:
    return StudioConfig(target_recipe=recipe, target_items_per_sec=rate, module_preset=ModulePreset.QUALITY_GRIND)


def test_quality_modules_stay_in_the_last_stage() -> None:
    cfg = settled(_quality("advanced-circuit"))
    modules = {s.recipe.name: s.machine_module for s in solve_production_dag(cfg).stages}
    assert modules.pop("advanced-circuit") == "quality-module-3"
    assert modules and not any("quality" in m for m in modules.values())
    # An earlier stage planned on its own (a part of the factory) keeps them out as well
    part = cfg.model_copy(update={"target_recipe": "copper-cable"})
    assert not any("quality" in s.machine_module for s in solve_production_dag(part).stages)


@pytest.mark.parametrize("recipe", ["basic-oil-processing", "sulfuric-acid"])
def test_no_quality_module_where_it_cannot_do_anything(recipe: str) -> None:
    assert not any("quality" in s.machine_module for s in solve_production_dag(_quality(recipe, 10.0)).stages)


def test_the_test_ground_unlocks_quality_only_for_quality_modules() -> None:
    cfg = _quality("iron-gear-wheel", 5.0)
    assert has_quality_modules([_variant(cfg)])
    assert not has_quality_modules([_variant(StudioConfig(target_recipe="iron-gear-wheel", target_items_per_sec=5.0))])
    from bp_studio.catalog import research_of

    assert "unlock_quality" in _build_control_lua(10, 10, research_of(cfg), quality=True)
    assert "local QUALITY = false" in _build_control_lua(10, 10, research_of(cfg))


@pytest.mark.skipif(not oracle_available(), reason="Factorio is not installed")
def test_quality_modules_work_in_factorio() -> None:
    cfg = settled(_quality("iron-gear-wheel", 5.0))
    v = _variant(cfg)
    result = verify_variants_in_factorio([v], cfg, measure_ticks=3600)["results"][0]
    assert result["better_quality_per_sec"] > 0  # the modules do their work
    assert result["real_items_per_sec"] >= v.items_per_sec * 0.95


def test_assembler_1_is_offered_and_a_swapped_machine_is_told() -> None:
    with TestClient(app) as client:
        catalog = client.get("/api/catalog").json()
        assert "assembling-machine-1" in [m["id"] for m in catalog["machine_options"]["electronics"]]
        ask = lambda recipe, machine: client.post(
            "/api/supply-preview", json={"recipe": recipe, "supply": {}, "machines": {"electronics": machine}}).json()
        assert ask("electronic-circuit", "assembling-machine-1")["machine_swaps"] == []
        swaps = ask("electromagnetic-science-pack", "assembling-machine-2")["machine_swaps"]
    assert {(s["wanted"], s["used"]) for s in swaps} == {("assembling-machine-2", "electromagnetic-plant")}


def test_what_is_delivered_is_not_listed_as_made_on_site() -> None:
    preview = inspect_recipe_supply("chemical-science-pack", SupplyChoices())
    assert "sulfur" in preview["preview_external_inputs"]
    assert "sulfur" not in [i["name"] for i in preview["intermediates"]]


def test_the_nutrients_that_are_burnt_are_on_the_supply_list() -> None:
    assert "nutrients" in inspect_recipe_supply("bioflux", SupplyChoices())["preview_external_inputs"]


def test_productivity_adds_nothing_to_the_fluid_that_comes_back() -> None:
    cfg = StudioConfig(target_recipe="cryogenic-science-pack", target_items_per_sec=1.0)
    dag = solve_production_dag(cfg)
    last = dag.stages[-1]
    assert last.effective_productivity > 1.5
    crafts = 1.0 / last.effective_productivity  # one pack a craft before the bonus
    assert dag.byproducts_per_sec["fluoroketone-hot"] == pytest.approx(3.0 * crafts, rel=0.01)


def test_no_advice_to_remove_a_machine_that_is_needed() -> None:
    cfg = StudioConfig(target_recipe="electronic-circuit", target_items_per_sec=5.0)
    v = _variant(cfg)
    stage = next(s for s in v.stages if s.machine_count >= 2) if any(s.machine_count >= 2 for s in v.stages) else v.stages[0]
    # The plan counted beacons that are not there, so it says the machines have little to do
    need = sum(1 for e in v.entities if e.recipe == stage.recipe_name)
    stage.machine_count, stage.utilization_pct = need, 20.0
    stage.required_per_sec = v.items_per_sec * stage.required_per_sec / cfg.target_items_per_sec
    assert need >= 2
    assert not [f for f in audit_variant(v, cfg).findings if f.say and f.say.code == "util_low" and f.say.args["recipe"] == stage.recipe_name]


@pytest.mark.skipif(not simulator.SIM_BIN.exists(), reason="simulator not built")
def test_the_simulator_gives_no_bonus_on_a_fluid_that_only_goes_through():
    """Cryogenic science gives 3 of hot fluid back a craft; with +100% that stays 3. A second machine uses it one by one."""
    assert get_recipe("cryogenic-science-pack").catalyst == (("fluoroketone-hot", 3.0),)

    def used(back: dict) -> float:
        box = {"w": 3, "h": 3, "y": 0, "energy": 1.0, "needs": [], "makes": []}
        first = {**box, "x": 0, "speed": 1.0, "prod": 1.0, "drinks": [], "pours": [[[0], 3.0]], "gives": 0.0, **back}
        second = {**box, "x": 10, "speed": 20.0, "prod": 0.0, "drinks": [[[0], 1.0]], "pours": [[[1], 1.0]], "gives": 1.0}
        nets = [{"volume": 100, "source": False, "sink": False}, {"volume": 100, "source": False, "sink": True}]
        spec = {"product": "x", "kind": "fluid", "plan": 3.0, "byproducts": {}, "warmup": 600, "measure": 3600, "stacks": {},
                "machines": [first, second], "arms": [], "belts": [], "nets": nets, "feeds": [], "exits": []}
        return simulator.run([spec])[0]["made"]

    assert used({"back": [3.0]}) == pytest.approx(3.0, rel=0.02)
    assert used({}) == pytest.approx(6.0, rel=0.02)


def test_the_older_engine_joins_a_refinery_at_the_openings_the_recipe_names():
    """Basic oil processing takes crude oil by the second inlet and gives gas by the third outlet. The engine took the
    first ones: sulfur made from crude oil gave 0/s in the game."""
    from bp_studio.vlsi_bridge import _build_problem_spec

    cfg = StudioConfig(target_recipe="sulfur", target_items_per_sec=2, supply=SupplyChoices(planet_preset="exact"))
    spec = _build_problem_spec(cfg, solve_production_dag(settled(cfg)), BeaconStrategy.NONE, "area", 1000, 1, 1)
    nets = {n["item_name"]: n for n in spec["nets"]}
    assert set(nets["crude-oil"]["dst_fluid_port_idx"].values()) == {1}
    assert set(nets["petroleum-gas"]["src_fluid_port_idx"].values()) == {2}
    assert set(nets["petroleum-gas"]["dst_fluid_port_idx"].values()) == {1}
