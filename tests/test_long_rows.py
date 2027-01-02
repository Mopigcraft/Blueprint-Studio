"""Long rows: only rows that keep up in the game are used, and no belt of them is planned for more than a lane carries."""

from __future__ import annotations

from pathlib import Path
import time

import pytest

from bp_studio import simulator
from bp_studio.catalog import BELTS
from bp_studio.flow import check_fluids
from bp_studio.layout import validate_factory_physical
from bp_studio.long_rows import MAX_IN_ROW, LongRows, proven_rows
from bp_studio.models import BeaconStrategy, BlueprintVariant, StudioConfig
from bp_studio.search_state import ContinuousSimJob, SimRequest
from bp_studio.sessions import NO_LONG_ROWS, StudioSessionManager

CFG = StudioConfig(target_recipe="electronic-circuit", target_items_per_sec=20.0, module_preset="midgame_tier2", beacon_strategy=BeaconStrategy.NONE)  # type: ignore[arg-type]
CFG.machines.electronics = "assembling-machine-3"


def _works(v: BlueprintVariant, cfg: StudioConfig) -> float:
    return cfg.target_items_per_sec * 1.1


def test_rows_respect_the_belts() -> None:
    rows = LongRows(CFG, 2, _works)
    lane = BELTS[CFG.belt_tier].items_per_sec / 2
    for stage in rows.stages:
        found = proven_rows(stage, CFG, stage is rows.stages[-1], _works)
        assert found and len({r.copies for r in found}) == len(found)
        for r in found:
            assert r.machines <= MAX_IN_ROW + 2
            assert all(rate <= lane for rate in r.dag.raw_inputs_per_sec.values()) or len(r.dag.raw_inputs_per_sec) == 1


def test_rows_become_one_factory() -> None:
    rows = LongRows(CFG, 4, _works)
    assert rows.choose(), rows.why
    (v, *_) = rows.solve(6.0)
    assert validate_factory_physical(v.entities)[0] and check_fluids(v.entities) == []
    assert v.flow_problems == [] and v.items_per_sec >= CFG.target_items_per_sec
    assert {c.item_name for c in v.cells} == {"copper-cable", "electronic-circuit"}


def test_slow_rows_are_not_used() -> None:
    rows = LongRows(CFG, 2, lambda v, cfg: cfg.target_items_per_sec * 0.9)
    assert not rows.choose() and "copper-cable" in rows.why


def test_stop_ends_it_at_once() -> None:
    asked = []

    def counted(*args, **more):
        asked.append(1)
        return _works(*args, **more)

    assert not LongRows(CFG, 2, counted, stop=lambda: True).choose() and not asked


def test_combinations_come_smallest_first_and_one_at_a_time() -> None:
    from itertools import islice, product
    from random import Random
    from types import SimpleNamespace

    from bp_studio.long_rows import _smallest_first

    rnd = Random(1)
    ways = [[SimpleNamespace(space=rnd.randint(1, 90)) for _ in range(rnd.randint(1, 4))] for _ in range(5)]
    got = [sum(r.space for r in c) for c in _smallest_first(ways)]  # type: ignore[arg-type]
    assert got == sorted(sum(r.space for r in c) for c in product(*ways))
    many = [[SimpleNamespace(space=i * k) for i in range(1, 5)] for k in range(1, 15)]  # 268 million
    assert len(list(islice(_smallest_first(many), 3))) == 3  # type: ignore[arg-type]


def test_a_short_search_goes_on_until_every_product_has_rows() -> None:
    """Logistic science 20/s in two minutes: the first six rows of transport belts were too slow, the seventh was not tried."""
    asked: list[str] = []

    def late(v: BlueprintVariant, cfg: StudioConfig) -> float:
        asked.append(v.variant_id)
        return cfg.target_items_per_sec * (1.1 if len(asked) > 5 else 0.5)

    stage = LongRows(CFG, 2, _works).stages[-1]
    good = proven_rows(stage, CFG, True, late, tries=3)
    assert good and len(asked) == 8  # two tests of four: the first good row was the sixth


def test_feed_lines_are_made_only_for_rows_that_are_tested(monkeypatch: pytest.MonkeyPatch) -> None:
    from bp_studio import long_rows

    made, fed = [], long_rows._fed
    monkeypatch.setattr(long_rows, "_fed", lambda *a: made.append(a) or fed(*a))
    stage = LongRows(CFG, 2, _works).stages[-1]
    assert len(proven_rows(stage, CFG, True, _works)) >= 1
    assert len(made) < len(long_rows._ideas(stage, CFG, True))


def test_one_product_without_rows_ends_the_search_for_the_others() -> None:
    from bp_studio import long_rows

    rows = LongRows(CFG, 2, lambda v, c: 0.0)
    assert not rows.choose() and rows.why.startswith("no rows for") and "," not in rows.why
    assert long_rows.AT_ONCE == 4

def _searched(cfg: StudioConfig, tmp_path: Path) -> ContinuousSimJob:
    req = SimRequest(config=cfg, max_time_sec=60, simulator_only=True, auto_verify_oracle=False, save_result=False, warm_start=False, modules="long_rows",
                     cells_dir=str(tmp_path / "cells"))
    manager = StudioSessionManager()
    sim = manager.get_sim(manager.start_simulation(req))
    assert sim is not None
    while sim.status in ("running", "verifying"):
        time.sleep(0.1)
    return sim


@pytest.mark.skipif(not simulator.SIM_BIN.is_file(), reason="the simulator is not built")
def test_only_long_rows_when_they_are_asked_for(tmp_path: Path) -> None:
    sim = _searched(CFG.model_copy(update={"target_items_per_sec": 10.0, "cpu_workers": 4}), tmp_path)
    assert sim.status == "converged", sim.error
    assert set(sim.ways) == {"rows"} and sim.algorithms["puzzle"].state == sim.algorithms["block"].state == "skipped"
    assert (sim.variants[0].simulated_items_per_sec or 0) >= 10.0


def test_where_long_rows_cannot_be_the_search_says_so(tmp_path: Path) -> None:
    sim = _searched(StudioConfig(target_recipe="agricultural-science-pack", target_items_per_sec=1.0, cpu_workers=2), tmp_path)
    assert sim.status == "error" and sim.error == NO_LONG_ROWS


def test_a_very_large_order_is_made_of_copies_of_a_row() -> None:
    """73 flamethrowers a second need more than 120 machines: puzzles of cells took 6035 tiles, copies of one row half of it."""
    from bp_studio import simulator
    from bp_studio.catalog import research_of
    from bp_studio.module_search import whole_patterns

    cfg = StudioConfig(target_recipe="flamethrower", target_items_per_sec=72.8, supply={"planet_preset": "exact", "external_items": ["iron-gear-wheel", "steel-plate"]})
    v = whole_patterns(cfg)[0]
    assert v.area < 3600
    spec = simulator.spec_of(v, cfg, research_of(cfg), 3600, 3600)
    assert simulator.rate_of(spec, simulator.run([spec])[0]) >= 72.8


def test_a_whole_number_of_machines_still_leaves_a_spare() -> None:
    """3 red circuits a second are exactly 24 assemblers 2: no row could make the 2% more that is asked of it, all were
    thrown away, and the factory became copies of a small cell (2100 tiles, with the rows 1692)."""
    from bp_studio.long_rows import SPARE, _ideas

    cfg = StudioConfig(target_recipe="advanced-circuit", target_items_per_sec=3.0, module_preset="none", beacon_strategy=BeaconStrategy.NONE)  # type: ignore[arg-type]
    cfg.machines.electronics = "assembling-machine-2"
    stage = LongRows(cfg, 2, _works).stages[-1]
    assert stage.exact_machines == pytest.approx(24.0)
    ideas = _ideas(stage, cfg, True)
    assert {i.copies for i in ideas} >= {2, 3}
    for i in ideas:
        machines = sum(e.role == "primary" for e in i.piece.entities)
        assert machines * 3.0 / 24.0 >= i.config.target_items_per_sec * SPARE - 1e-6
