"""Kept cells: every layout has a name of its own, writing is safe, and an engine that changed finds nothing from before."""

from __future__ import annotations

import os
from pathlib import Path
import threading
import time

import pytest

from bp_studio import cell_store, long_rows
from bp_studio.cell_store import CellStore, engine_tag, layout_hash
from bp_studio.long_rows import LongRows, proven_rows
from bp_studio.models import BeaconStrategy, BlueprintVariant, Direction21, PlacedEntity, StudioConfig

NONE, COMPACT = BeaconStrategy.NONE, BeaconStrategy.COMPACT
CFG = StudioConfig(target_recipe="iron-gear-wheel", target_items_per_sec=1.0, beacon_strategy=NONE)


@pytest.fixture(autouse=True)
def _toy_layouts_work(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cell_store, "works_with_one_lane", lambda v, cfg: True)  # these are not real cells


def _layout(direction: Direction21 = Direction21.EAST, recipe: str = "iron-gear-wheel", modules: dict[str, int] | None = None) -> BlueprintVariant:
    machine = PlacedEntity(name="assembling-machine-3", x=0, y=0, width=3, height=3, recipe=recipe, modules=modules or {}, role="primary")
    belt = PlacedEntity(name="transport-belt", x=3, y=1, direction=direction, role="out_belt")
    return BlueprintVariant(
        variant_id="v", path_name="p", path_tagline="", strategy_tag="t", entities=[machine, belt], tile_width=4, tile_height=3, occupied_tiles=12,
        items_per_sec=1.0, power_mw=0.0, beacons_avg=0.0, max_belt_load_pct=0.0,
    )


def test_two_layouts_of_the_same_size_have_names_of_their_own() -> None:
    base = _layout()
    # The same width, height and number of things, as in the old key: only the content tells them apart
    other = [_layout(Direction21.WEST), _layout(recipe="copper-cable"), _layout(modules={"speed-module": 4})]
    assert len({layout_hash(base), *map(layout_hash, other)}) == 4
    assert layout_hash(base) == layout_hash(_layout())
    shuffled = base.model_copy(update={"entities": list(reversed(base.entities))})
    assert layout_hash(shuffled) == layout_hash(base)  # the order of the list says nothing


def test_the_store_keeps_them_apart_and_by_the_real_beacon_strategy(tmp_path: Path) -> None:
    store = CellStore(tmp_path)
    a, b = _layout(), _layout(Direction21.WEST)
    store.save(CFG, COMPACT, [a], 1.5, layout_hash(a))
    store.save(CFG, COMPACT, [b], 0.5, layout_hash(b))
    got_a, got_b = store.load(CFG, COMPACT, layout_hash(a)), store.load(CFG, COMPACT, layout_hash(b))
    assert got_a is not None and got_b is not None and (got_a[1], got_b[1]) == (1.5, 0.5)
    assert store.load(CFG, NONE, layout_hash(a)) is None  # rows without beacons are another thing
    assert store.load(CFG, COMPACT) is None  # and so is a cell with no name
    assert store.load(CFG.model_copy(update={"target_items_per_sec": 2.0}), COMPACT, layout_hash(a)) is None  # the real rate is part of the key


def test_rows_are_stored_with_their_real_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[float, BeaconStrategy, str]] = []

    class Spy(CellStore):
        def save(self, cfg, beacons, layouts, real, tag=""):  # type: ignore[no-untyped-def]
            seen.append((cfg.target_items_per_sec, beacons, tag))
            super().save(cfg, beacons, layouts, real, tag)

    def fast(v: BlueprintVariant, c: StudioConfig, stop: object = None, spare: float = 1.0) -> float:
        return c.target_items_per_sec * 1.1

    monkeypatch.setattr(long_rows, "CellStore", lambda folder: Spy(tmp_path))
    monkeypatch.setattr(long_rows, "_measure", fast)  # rows are stored only when this is the measure
    cfg = StudioConfig(target_recipe="electronic-circuit", target_items_per_sec=20.0, module_preset="midgame_tier2", beacon_strategy=COMPACT)  # type: ignore[arg-type]
    cfg.machines.electronics = "assembling-machine-3"
    stage = LongRows(cfg, 2).stages[0]
    found = proven_rows(stage, cfg, False, fast)
    assert found and seen
    for rate, beacons, tag in seen:
        assert beacons in (NONE, COMPACT) and len(tag) == 16  # never the invented "auto"
        assert rate <= 240.0  # the rate is a real one, not a number made up to tell layouts apart
    assert {r.beacons for r in found} <= {NONE, COMPACT}
    assert {(r.config.target_items_per_sec, r.beacons, layout_hash(r.layout)) for r in found} <= set(seen)


def test_threads_saving_the_same_cell_do_not_lose_it_or_leave_files(tmp_path: Path) -> None:
    store = CellStore(tmp_path)
    layout = _layout()
    errors: list[BaseException] = []

    def save() -> None:
        try:
            for _ in range(30):
                store.save(CFG, NONE, [layout], 0.9)
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=save) for _ in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not errors
    known = store.load(CFG, NONE)
    assert known is not None and known[1] == 0.9
    assert sorted(p.suffix for p in tmp_path.iterdir()) == [".json"]  # no .part is left


def test_a_failed_write_leaves_no_part_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(self: Path, *_a: object, **_k: object) -> None:
        raise OSError("disk full")

    store = CellStore(tmp_path)
    monkeypatch.setattr(Path, "replace", broken)
    store.save(CFG, NONE, [_layout()], 0.9)  # only a shortcut, so it says nothing
    assert list(tmp_path.glob("*.part")) == [] and store.load(CFG, NONE) is None


def test_the_engine_decides_which_cells_are_found(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    program = tmp_path / "engine.exe"
    monkeypatch.setattr(cell_store, "RUST_BIN", program)
    store = CellStore(tmp_path / "cells")
    try:
        program.write_bytes(b"one")
        engine_tag.cache_clear()
        first = engine_tag()
        assert engine_tag() == first  # computed once
        store.save(CFG, NONE, [_layout()], 1.0)
        assert store.load(CFG, NONE) is not None
        program.write_bytes(b"two")  # the Rust program was rebuilt: nothing of the older one may come back
        engine_tag.cache_clear()
        assert engine_tag() != first and store.load(CFG, NONE) is None
        monkeypatch.setattr(cell_store, "VERSION", cell_store.VERSION + 1)  # the manual number still counts
        engine_tag.cache_clear()
        assert engine_tag() != first
        bumped = engine_tag()
        monkeypatch.setattr(cell_store, "SHAPING", ("patterns", "cells"))  # and so do the sources
        engine_tag.cache_clear()
        assert engine_tag() != bumped
    finally:
        engine_tag.cache_clear()


def test_files_of_an_older_engine_go_after_thirty_days_and_nothing_else(tmp_path: Path) -> None:
    folder = tmp_path / "cells"
    folder.mkdir()
    store = CellStore(folder)
    store.save(CFG, NONE, [_layout()], 1.0)
    now = time.time()
    old, young = folder / "battery-v1eaaaaaaaa-0123456789abcdef.json", folder / "battery-v1ebbbbbbbb-0123456789abcdef.json"
    legacy, part, stranger = folder / "battery-0123456789abcdef.json", folder / "x.json.1.2.part", folder / "notes.json"
    for f in (old, young, legacy, part, stranger):
        f.write_text("{}")
    for f in (old, legacy, part, stranger):
        os.utime(f, (now - 31 * 86400, now - 31 * 86400))
    os.utime(young, (now - 5 * 86400, now - 5 * 86400))
    outside = tmp_path / "outside-0123456789abcdef.json"
    outside.write_text("{}")
    os.utime(outside, (now - 99 * 86400, now - 99 * 86400))
    CellStore(folder).save(CFG, NONE, [_layout()], 1.0)  # the first save of a store tidies up
    left = {p.name for p in folder.iterdir()}
    assert left == {young.name, stranger.name, next(p.name for p in folder.glob(f"*-{engine_tag()}-*.json"))}
    assert outside.exists()  # only the folder of the store is touched


def test_a_kept_layout_that_needs_both_lanes_is_not_handed_out(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The toy layouts of this file pass the one-lane check by a stand-in; here it says no, as for a real cell that needs both."""
    store = CellStore(tmp_path)
    store.save(CFG, NONE, [_layout()], 1.0)
    monkeypatch.setattr(cell_store, "works_with_one_lane", lambda v, cfg: False)
    assert store.load(CFG, NONE) == ([], None)
