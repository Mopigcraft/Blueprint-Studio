"""3-product oil refinery (`advanced-oil-processing`): unit, simulator, and real Factorio 2.1 game tests."""

from __future__ import annotations

import pytest

from bp_studio import catalog, flow, simulator
from bp_studio.auditor import audit_variant
from bp_studio.catalog import research_of
from bp_studio.models import BeaconStrategy, ModulePreset, StudioConfig
from bp_studio.module_search import whole_patterns
from bp_studio.oracle import oracle_available, reaches_rate, verify_variants_in_factorio

needs_simulator = pytest.mark.skipif(not simulator.SIM_BIN.is_file(), reason="the simulator is not built")


def test_advanced_oil_processing_is_unlocked():
    r = catalog.get_recipe("advanced-oil-processing")
    assert r.problem == ""
    assert r.top_only is True
    assert [n for n, _, _ in r.results] == ["heavy-oil", "light-oil", "petroleum-gas"]


@pytest.mark.parametrize("rate,preset,beacons", [
    (50.0, ModulePreset.NONE, BeaconStrategy.NONE),
    (50.0, ModulePreset.MAX_PROD_SPEED_BEACONS, BeaconStrategy.AUTO),
    (200.0, ModulePreset.NONE, BeaconStrategy.NONE),
    (200.0, ModulePreset.MAX_PROD_SPEED_BEACONS, BeaconStrategy.AUTO),
])
def test_refinery_layouts_pass_flow_audit_and_no_mixing(rate: float, preset: ModulePreset, beacons: BeaconStrategy):
    cfg = StudioConfig(
        target_recipe="advanced-oil-processing",
        target_items_per_sec=rate,
        module_preset=preset,
        beacon_strategy=beacons,
    )
    variants = whole_patterns(cfg)
    assert variants, f"No refinery layout generated for rate={rate}, preset={preset}, beacons={beacons}"
    if beacons != BeaconStrategy.NONE:
        assert any(any(e.name == "beacon" for e in v.entities) for v in variants)
    for v in variants:
        ins, outs = simulator.ports_of(v, cfg)
        raw_entries: dict[str, list[tuple[int, int]]] = {}
        for p in ins:
            raw_entries.setdefault(p["name"], []).append((p["x"], p["y"]))
        share, problems = flow.check_flow(v.entities, raw_entries)
        assert share == 1.0 and not problems, f"flow problems: share={share}, problems={problems}"
        audit = audit_variant(v, cfg)
        assert audit.passed, f"audit failed: {audit.issues}"
        # Pipe networks: 5 distinct fluid nets per row (water, crude-oil, heavy-oil, light-oil, petroleum-gas)
        nets, uses = simulator.pipe_nets(v, ins, outs)
        by_net: dict[int, set[str]] = {}
        for (_i, _side, fluid), ks in uses.items():
            for k in ks:
                by_net.setdefault(k, set()).add(fluid)
        assert all(len(fluids) == 1 for fluids in by_net.values()), f"Fluid mixing detected: {by_net}"


@pytest.mark.parametrize("pole", ["small-electric-pole", "medium-electric-pole", "substation", "auto_substation"])
def test_refinery_supports_all_pole_types(pole: str):
    cfg = StudioConfig(
        target_recipe="advanced-oil-processing",
        target_items_per_sec=50.0,
        module_preset=ModulePreset.NONE,
        beacon_strategy=BeaconStrategy.NONE,
        pole_type=pole,
    )
    variants = whole_patterns(cfg)
    assert variants
    assert audit_variant(variants[0], cfg).passed


@needs_simulator
@pytest.mark.parametrize("rate,preset,beacons", [
    (50.0, ModulePreset.NONE, BeaconStrategy.NONE),
    (50.0, ModulePreset.MAX_PROD_SPEED_BEACONS, BeaconStrategy.AUTO),
    (200.0, ModulePreset.NONE, BeaconStrategy.NONE),
    (200.0, ModulePreset.MAX_PROD_SPEED_BEACONS, BeaconStrategy.AUTO),
])
def test_refinery_reaches_rate_in_simulator(rate: float, preset: ModulePreset, beacons: BeaconStrategy):
    cfg = StudioConfig(
        target_recipe="advanced-oil-processing",
        target_items_per_sec=rate,
        module_preset=preset,
        beacon_strategy=beacons,
    )
    variants = whole_patterns(cfg)
    assert variants
    for v in variants:
        spec = simulator.spec_of(v, cfg, research_of(cfg), 1800, 7200)
        rep = simulator.run([spec])[0]
        got = simulator.rate_of(spec, rep)
        assert reaches_rate(got, rate), f"planned={rate}, got={got}, beacons={any(e.name == 'beacon' for e in v.entities)}"


@pytest.mark.game
@pytest.mark.skipif(not oracle_available(), reason="Factorio 2.1 not installed")
@pytest.mark.parametrize("rate,preset,beacons,want_beacons", [
    (50.0, ModulePreset.NONE, BeaconStrategy.NONE, False),
    (50.0, ModulePreset.MAX_PROD_SPEED_BEACONS, BeaconStrategy.AUTO, True),
    (200.0, ModulePreset.NONE, BeaconStrategy.NONE, False),
    (200.0, ModulePreset.MAX_PROD_SPEED_BEACONS, BeaconStrategy.AUTO, True),
])
def test_refinery_in_real_factorio(rate: float, preset: ModulePreset, beacons: BeaconStrategy, want_beacons: bool):
    """Real Factorio 2.1 measurement: >= 97% of planned rate, zero fluid mixing, zero byproduct stalls."""
    cfg = StudioConfig(
        target_recipe="advanced-oil-processing",
        target_items_per_sec=rate,
        module_preset=preset,
        beacon_strategy=beacons,
    )
    variants = whole_patterns(cfg)
    chosen = next(v for v in variants if any(e.name == "beacon" for e in v.entities) == want_beacons)
    rep = verify_variants_in_factorio([chosen], cfg, measure_ticks=3600)
    assert not rep.get("error"), rep
    res = rep["results"][0]
    real = res["real_items_per_sec"]
    print(f"  [Factorio] rate={rate}/s beacons={want_beacons} size={chosen.tile_width}x{chosen.tile_height} -> measured={real:.2f}/s ({real / rate * 100:.1f}%)")
    assert reaches_rate(real, rate), f"Factorio measured {real}/s vs planned {rate}/s (ratio={real / rate:.3f})"
