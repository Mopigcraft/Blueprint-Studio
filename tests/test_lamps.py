"""Post-processing lamps (`lamps.py`): zero collisions, unchanged area, power coverage, and real Factorio test."""

from __future__ import annotations

import pytest

from bp_studio import flow
from bp_studio.auditor import audit_variant
from bp_studio.catalog import ALL_POLES, pole_reach
from bp_studio.lamps import LAMP_NAME, add_lamps
from bp_studio.models import BeaconStrategy, ModulePreset, StudioConfig
from bp_studio.module_search import whole_patterns
from bp_studio.oracle import oracle_available, reaches_rate, verify_variants_in_factorio


def _sample_variant():
    cfg = StudioConfig(
        target_recipe="advanced-oil-processing",
        target_items_per_sec=50.0,
        module_preset=ModulePreset.NONE,
        beacon_strategy=BeaconStrategy.NONE,
    )
    return whole_patterns(cfg)[0], cfg


def test_add_lamps_default_is_false():
    assert StudioConfig().add_lamps is False


def test_add_lamps_preserves_area_zero_collisions_and_full_power():
    base, cfg = _sample_variant()
    lit = add_lamps(base)

    # Bounding box and area must not change
    assert lit.tile_width == base.tile_width
    assert lit.tile_height == base.tile_height
    assert lit.area == base.area

    lamps = [e for e in lit.entities if e.name == LAMP_NAME]
    assert len(lamps) >= 1, "Expected at least one lamp placed in free powered tiles"

    # Zero collisions across all entities
    seen: set[tuple[int, int]] = set()
    for e in lit.entities:
        for x in range(e.x, e.x2):
            for y in range(e.y, e.y2):
                assert 0 <= x < lit.tile_width and 0 <= y < lit.tile_height
                assert (x, y) not in seen, f"Collision at {(x, y)} for {e.name}"
                seen.add((x, y))

    # Every lamp is covered by at least one existing power pole
    poles = [e for e in base.entities if e.name in ALL_POLES]
    assert poles
    for lamp in lamps:
        covered = False
        for p in poles:
            m = (pole_reach(p)[0] - p.width) // 2
            if p.x - m <= lamp.x < p.x2 + m and p.y - m <= lamp.y < p.y2 + m:
                covered = True
                break
        assert covered, f"Lamp at {(lamp.x, lamp.y)} is not covered by any pole"

    # Layout still passes audit
    audit = audit_variant(lit, cfg)
    assert audit.passed, audit.issues


def test_add_lamps_noop_without_poles():
    base, _ = _sample_variant()
    no_poles = base.model_copy(update={"entities": [e for e in base.entities if e.name not in ALL_POLES]})
    lit = add_lamps(no_poles)
    assert [e for e in lit.entities if e.name == LAMP_NAME] == []


@pytest.mark.game
@pytest.mark.skipif(not oracle_available(), reason="Factorio 2.1 not installed")
def test_layout_with_lamps_in_real_factorio():
    """Real Factorio 2.1 measurement of a layout with post-processed lamps: >= 97% of plan, zero collisions."""
    base, cfg = _sample_variant()
    lit = add_lamps(base)
    lamps = [e for e in lit.entities if e.name == LAMP_NAME]
    assert len(lamps) >= 1
    rep = verify_variants_in_factorio([lit], cfg, measure_ticks=3600)
    assert not rep.get("error"), rep
    res = rep["results"][0]
    real = res["real_items_per_sec"]
    print(f"  [Factorio lamps] plan={cfg.target_items_per_sec}/s lamps={len(lamps)} size={lit.tile_width}x{lit.tile_height} -> measured={real:.2f}/s ({real / cfg.target_items_per_sec * 100:.1f}%)")
    assert reaches_rate(real, cfg.target_items_per_sec)
