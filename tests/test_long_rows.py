"""Long rows: only rows that keep up in the game are used, and no belt of them is planned for more than a lane carries."""

from __future__ import annotations

from bp_studio.catalog import BELTS
from bp_studio.flow import check_fluids
from bp_studio.layout import validate_factory_physical
from bp_studio.long_rows import MAX_IN_ROW, LongRows, proven_rows
from bp_studio.models import BeaconStrategy, BlueprintVariant, StudioConfig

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
