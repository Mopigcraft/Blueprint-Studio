"""Splitting a factory into cells (layout and in-game measurement are faked, so these tests are fast)."""

from __future__ import annotations

import pytest

from bp_studio.cells import MAX_CELL_MACHINES, MAX_PATTERN_MACHINES, CellSearch, _worth_waiting
from bp_studio.models import BeaconStrategy, BlueprintVariant, StudioConfig
from bp_studio.planner import solve_production_dag

CFG = StudioConfig(target_recipe="flying-robot-frame", target_items_per_sec=0.5, beacon_strategy=BeaconStrategy.NONE)


def _layout(width: int, rate: float) -> BlueprintVariant:
    return BlueprintVariant.model_construct(variant_id=f"w{width}", tile_width=width, tile_height=10, occupied_tiles=width * 10, items_per_sec=rate)


def test_a_much_cheaper_split_is_worth_waiting_for() -> None:
    assert _worth_waiting(700.0, 1000.0) > 1.0
    assert _worth_waiting(950.0, 1000.0) == 1.0


def _fake_layouts(cfg: StudioConfig, beacons: BeaconStrategy) -> list[BlueprintVariant]:
    machines = sum(s.machine_count for s in solve_production_dag(cfg, beacon_strategy_override=beacons).stages)
    return [_layout(10 + machines * 2, cfg.target_items_per_sec), _layout(12 + machines * 2, cfg.target_items_per_sec)]


def test_cells_together_make_every_item_at_the_needed_rate() -> None:
    result = CellSearch(CFG, lay_out=_fake_layouts, measure=lambda v, c: c.target_items_per_sec).run()
    assert result is not None
    needed = {s.item_name: s.required_per_sec for s in solve_production_dag(CFG, BeaconStrategy.NONE).stages}
    made = dict.fromkeys(needed, 0.0)
    for c in result.cells:
        assert c.machines <= {1: 99, 2: MAX_PATTERN_MACHINES}.get(len(c.dag.stages), MAX_CELL_MACHINES)  # rows may be longer
        for s in c.dag.stages:
            made[s.item_name] += s.required_per_sec * c.spec.copies
    # Cells that feed others make a little more than needed
    assert all(needed[i] * 0.99 <= made[i] <= needed[i] * 1.1 for i in needed)
    # Whatever arrives from another cell must be made by one
    produced = {c.spec.item for c in result.cells}
    assert all(c.spec.shipped <= produced for c in result.cells)


def test_layout_that_fails_in_the_game_is_replaced() -> None:
    # The smallest layout of every cell makes nothing in the game
    def measure(v: BlueprintVariant, cfg: StudioConfig) -> float:
        smallest = _fake_layouts(cfg, BeaconStrategy.NONE)[0].tile_width
        return 0.0 if v.tile_width == smallest else cfg.target_items_per_sec

    result = CellSearch(CFG, lay_out=_fake_layouts, measure=measure).run()
    assert result is not None
    assert all(len(c.layouts or []) == 1 and c.real_per_sec for c in result.cells)


def test_no_split_when_nothing_can_be_laid_out() -> None:
    assert CellSearch(CFG, lay_out=lambda cfg, beacons: []).run() is None


def test_cells_that_got_nothing_once_are_laid_out_again() -> None:
    """In 4.7.1 green circuits had no split after 9 of 120 seconds: every cell had come back empty once, by bad luck."""
    tries: dict[str, int] = {}

    def unlucky_first(cfg: StudioConfig, beacons: BeaconStrategy) -> list[BlueprintVariant]:
        key = cfg.model_dump_json() + beacons.value
        tries[key] = tries.get(key, 0) + 1
        return [] if tries[key] == 1 else _fake_layouts(cfg, beacons)

    result = CellSearch(CFG, lay_out=unlucky_first, measure=lambda v, c: c.target_items_per_sec).run()
    assert result is not None
    assert max(tries.values()) == 2  # once more, not again and again


def test_measured_rate_tolerates_chance_but_not_a_real_shortfall() -> None:
    from bp_studio.oracle import reaches_rate

    assert reaches_rate(0.396, 0.4)
    assert not reaches_rate(0.3, 0.4)
    assert not reaches_rate(0.0, 0.01)


def test_one_stuck_cell_does_not_stop_the_search(monkeypatch: pytest.MonkeyPatch) -> None:
    import subprocess

    from bp_studio import cells

    def stuck(*_a, **_k):
        raise subprocess.TimeoutExpired("vlsi", 1)

    monkeypatch.setattr(cells, "run_rust_vlsi", stuck)
    cfg = StudioConfig(target_recipe="electronic-circuit", target_items_per_sec=2.0)
    search = cells.CellSearch(cfg)
    search._lay_out_with_rust(cfg, cells.BeaconStrategy.NONE)
    assert search.timeouts == 1


@pytest.mark.parametrize("end", ["stopped", "stuck", "nothing", "found"])
def test_only_a_cell_the_engine_finished_is_kept(monkeypatch: pytest.MonkeyPatch, tmp_path, end: str) -> None:
    """After Stop the plain row was kept on disk, and every later search took it without asking the engine."""
    import subprocess

    from bp_studio import cells

    tries = []

    def engine(cfg, beacons, *_a, **_k):
        tries.append(_a[3])
        if end == "stuck":
            raise subprocess.TimeoutExpired("vlsi", 1)
        return ([v.model_copy() for v in _strip(cfg, beacons)] if end == "found" else []), {}

    def _strip(cfg, beacons):
        return cells._strip_layouts(cfg, beacons)

    monkeypatch.setattr(cells, "run_rust_vlsi", engine)
    cfg = StudioConfig(target_recipe="electronic-circuit", target_items_per_sec=2.0)
    search = cells.CellSearch(cfg, stop=lambda: end == "stopped", folder=tmp_path)
    layouts = search._lay_out_with_rust(cfg, cells.BeaconStrategy.NONE)
    assert layouts and (cells._cell_key(cfg, cells.BeaconStrategy.NONE) in search._unlucky) == (end != "found")
    assert len(tries) == (2 if end == "nothing" else 1) and len(set(tries)) == len(tries)  # once more, with other luck
    spec = cells.CellSpec("electronic-circuit", "electronic-circuit", frozenset(), 2.0, 1, cells.BeaconStrategy.NONE)
    search._keep(cells.CellPlan(spec, cells.solve_production_dag(cfg), 3, 27, config=cfg, layouts=layouts))
    assert len(list(tmp_path.glob("*.json"))) == (1 if end == "found" else 0)


def test_a_layout_does_not_come_back_under_other_settings() -> None:
    from bp_studio.search_state import _config_fingerprint as mark

    cfg = StudioConfig(target_recipe="electronic-circuit", target_items_per_sec=8.0)
    same = cfg.model_copy(update={"cpu_workers": 3, "time_limit_sec": 7.0})
    assert mark(cfg, "o") == mark(same, "o")
    for change in ({"beacon_strategy": cells_none()}, {"allow_long_inserters": False}, {"allow_direct_insertion": False}, {"target_items_per_sec": 8.0004}):
        assert mark(cfg, "o") != mark(cfg.model_copy(update=change), "o"), change


def cells_none():
    from bp_studio.models import BeaconStrategy

    return BeaconStrategy.NONE
