"""Rocket silos: the plan, the shapes, the simulator and one row in the game (docs/silos.md)."""

from __future__ import annotations

import pytest

from bp_studio import simulator
from bp_studio.catalog import RECIPES, SILO, research_of, silo_rate
from bp_studio.cells import CellSearch
from bp_studio.exporter import export_blueprint_string
from bp_studio.models import ModulePreset, PlacedEntity, QualityTier, StudioConfig, SupplyChoices
from bp_studio.module_search import whole_patterns
from bp_studio.oracle import _detect_io_ports, oracle_available, reaches_rate, verify_variants_in_factorio
from bp_studio.planner import solve_production_dag
from bp_studio.silo import silo_pieces


def _cfg(rate: float, preset: ModulePreset = ModulePreset.NONE, **more) -> StudioConfig:  # noqa: ANN003
    return StudioConfig(target_recipe="rocket-part", target_items_per_sec=rate, module_preset=preset,
                        supply=SupplyChoices(planet_preset="direct_only"), **more)


def _silos(v) -> int:  # noqa: ANN001
    return sum(e.name == SILO for e in v.entities)


def test_launches_limit_a_fast_silo() -> None:
    normal = QualityTier.NORMAL
    assert silo_rate(1 / 3, normal) == pytest.approx(1 / 3)  # slow: the next parts are made while the rocket leaves
    assert silo_rate(5.0, normal) == pytest.approx(50 * 60 / 1617)
    assert 50 / 2260 * 60 <= silo_rate(1.4, normal) < 1.4


def test_the_plan_makes_parts_in_silos() -> None:
    assert RECIPES["rocket-part"].listed and not RECIPES["rocket-part"].problem
    dag = solve_production_dag(_cfg(3.0, ModulePreset.MAX_PROD_SPEED_BEACONS))
    stage = dag.stages[-1]
    assert stage.machine.name == SILO and stage.machine_module == "productivity-module-3"
    assert stage.output_per_sec_each <= 50 * 60 / 1617 + 1e-6 and stage.item_out_per_sec_each == 0
    # four modules of productivity: 1.4 parts for one of each thing
    assert dag.raw_inputs_per_sec["rocket-fuel"] == pytest.approx(3.0 / stage.effective_productivity, abs=1e-3)


@pytest.mark.parametrize("rate,preset,silos", [(0.3, ModulePreset.NONE, 1), (0.6, ModulePreset.NONE, 2), (1.6, ModulePreset.MAX_PROD_SPEED_BEACONS, 1)])
def test_shapes_have_no_way_out(rate: float, preset: ModulePreset, silos: int) -> None:
    cfg = _cfg(rate, preset)
    found = whole_patterns(cfg)
    assert found and min(map(_silos, found)) == silos
    for v in found:
        assert not v.flow_problems and v.items_per_sec == pytest.approx(rate, abs=1e-3)
        assert not any(e.role == "out_belt" for e in v.entities)
        assert export_blueprint_string(v, cfg).startswith("0")


def test_many_silos_stand_in_rows() -> None:
    cfg = _cfg(8.0, belt_tier="transport-belt", inserter_tier="fast-inserter")  # 8/s of each: more than a lane
    (piece, *_) = silo_pieces(solve_production_dag(cfg).stages, cfg)
    assert sum(e.name == SILO for e in piece.entities) >= 24 and piece.height > 20 and not piece.outputs


CASES = [(0.6, ModulePreset.NONE, {}), (1.6, ModulePreset.MAX_PROD_SPEED_BEACONS, {}), (3.0, ModulePreset.MAX_PROD_SPEED_BEACONS, {})]


@pytest.mark.skipif(not simulator.SIM_BIN.is_file(), reason="build rust_sim first")
@pytest.mark.parametrize("rate,preset,more", CASES)
def test_the_simulator_reaches_the_plan(rate: float, preset: ModulePreset, more: dict) -> None:
    cfg = _cfg(rate, preset, **more)
    v = whole_patterns(cfg)[0]
    spec = simulator.spec_of(v, cfg, research_of(cfg), 14_400, 16_170)
    (out,) = simulator.run([spec])
    assert reaches_rate(simulator.rate_of(spec, out), rate)


@pytest.mark.skipif(not oracle_available(), reason="needs Factorio")
def test_silos_make_the_planned_parts_in_factorio() -> None:
    cfg = _cfg(1.6, ModulePreset.MAX_PROD_SPEED_BEACONS)
    found = whole_patterns(cfg)[:2]
    for i, v in enumerate(found):
        v.variant_id = f"silo{i}"
    report = verify_variants_in_factorio(found, cfg, timeout_sec=600)
    assert report["ok"], report["error"]
    for v, r in zip(found, report["results"]):
        assert not r["failed_placements"] and reaches_rate(r["real_items_per_sec"], 1.6), (v.tile_width, v.tile_height, r)


def test_belts_on_the_east_edge_are_not_exits_of_a_silo_factory() -> None:
    """Parts made inside: a joined factory has belts of its own at its east edge. The test in the game put loaders on
    them, which took the ingredients away, and counted 0 parts a second because nothing arrived."""
    cfg = _cfg(0.2)
    v = whole_patterns(cfg)[0]
    east = v.tile_width + 2
    v.entities.append(PlacedEntity(name="transport-belt", x=east, y=0, role="out_belt"))
    assert not _detect_io_ports(v, cfg)[1]


def test_no_cell_is_planned_for_a_silo_with_ingredients_made_next_to_it() -> None:
    """Such a cell never gets a layout; tried all the same, it used up the time of a quick search."""
    cfg = StudioConfig(target_recipe="rocket-part", target_items_per_sec=1.0)
    search = CellSearch(cfg, lay_out=lambda *_: [])
    inner = frozenset(search.inner_items)
    assert search._split(inner)[1] and not search._split(inner - {"rocket-fuel"})[1]
