"""The simulator answers first, Factorio gets what is too close to tell. The game is never started here."""
from __future__ import annotations

from collections import Counter
from types import SimpleNamespace

import pytest

from bp_studio import judge
from bp_studio.models import BlueprintVariant, Direction21, PlacedEntity, StudioConfig

CFG = StudioConfig(target_recipe="electronic-circuit", target_items_per_sec=10.0)


def _layout(name: str = "a", *entities: PlacedEntity) -> BlueprintVariant:
    return SimpleNamespace(variant_id=name, entities=list(entities))  # type: ignore[return-value]


def _thing(name: str, x: int, y: int, size: int = 1, recipe: str | None = None) -> PlacedEntity:
    return PlacedEntity(name=name, x=x, y=y, width=size, height=size, direction=Direction21.NORTH, recipe=recipe, role="pole" if "pole" in name else "machine")


@pytest.fixture(autouse=True)
def with_a_game(monkeypatch: pytest.MonkeyPatch) -> None:
    """These tests say what happens with a game, also on a computer without one; the ones without set it themselves."""
    monkeypatch.setattr(judge, "oracle_available", lambda: True)


@pytest.fixture
def game(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    asked: list[str] = []

    def measured(variants, cfg, **kw):  # noqa: ANN001, ANN003, ANN202
        asked.extend(v.variant_id for v in variants)
        return {"ok": True, "results": [{"variant_id": v.variant_id, "real_items_per_sec": 9.9} for v in variants]}

    monkeypatch.setattr(judge, "verify_variants_in_factorio", measured)
    monkeypatch.setattr(judge, "available", lambda: True)
    return asked


@pytest.mark.parametrize("simulated, real, by", [(10.0, 10.0, "simulator"), (5.0, 5.0, "simulator"), (9.65, 9.9, "game"), (None, 9.9, "game")])
def test_the_game_is_asked_only_when_the_simulator_cannot_tell(monkeypatch, game, simulated, real, by) -> None:  # noqa: ANN001
    monkeypatch.setattr(judge, "rates", lambda *a, **k: [simulated])
    count: Counter[str] = Counter()
    assert judge.measure_cell(_layout(), CFG, None, 3600, 9.7, count) == real
    assert count == {by: 1} and bool(game) == (by == "game")


def test_a_row_with_a_higher_limit_is_close_somewhere_else(monkeypatch, game) -> None:  # noqa: ANN001
    """Long rows have to make 2% more than their share: what is clear for a cell is too close for them."""
    monkeypatch.setattr(judge, "rates", lambda *a, **k: [10.2])
    judge.measure_cell(_layout(), CFG, None, 3600, 9.7)
    assert not game
    judge.measure_cell(_layout(), CFG, None, 3600, 10.2)
    assert game


def test_slow_factories_are_left_out_but_never_all(monkeypatch, game) -> None:  # noqa: ANN001
    made = {"a": 5.0, "b": 9.6, "c": 10.0}
    monkeypatch.setattr(judge, "rates", lambda vs, *a, **k: [made[v.variant_id] for v in vs])
    names = lambda vs: [v.variant_id for v in judge.worth_testing([_layout(n) for n in vs], CFG, 10.0, 3600, 240_000)]  # noqa: E731
    assert names("abc") == ["b", "c"]
    assert names("a") == ["a"]  # the game has the last word


def test_a_long_run_up_can_save_a_layout(monkeypatch, game) -> None:  # noqa: ANN001
    monkeypatch.setattr(judge, "rates", lambda vs, cfg, ticks, warmup, *a: [10.0 if warmup > judge.WARMUP else 5.0 for _ in vs])
    assert judge.too_slow([_layout()], CFG, 10.0, 3600, 240_000) == {}


def test_without_power_the_simulator_does_not_answer() -> None:
    machine = _thing("assembling-machine-3", 0, 0, 3, "electronic-circuit")
    assert judge.powered(_layout("a", machine, _thing("medium-electric-pole", 3, 0)))
    assert not judge.powered(_layout("a", machine))
    assert not judge.powered(_layout("a", machine, _thing("medium-electric-pole", 12, 0)))
    assert not judge.powered(_layout("a", machine, _thing("medium-electric-pole", 3, 0), _thing("medium-electric-pole", 20, 0)))


def test_turned_off_everything_goes_to_the_game(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BP_STUDIO_SIMULATOR", "0")
    assert not judge.available()
    assert judge.too_slow([_layout()], CFG, 10.0, 3600, 240_000) == {}


@pytest.mark.skipif(not judge.simulator.SIM_BIN.is_file(), reason="build rust_sim first")
def test_a_kept_cell_runs_through_the_real_simulator(monkeypatch, game) -> None:  # noqa: ANN001
    """Rows of green circuits, from the layout to the answer: enough for their plan, not for twice as much."""
    from bp_studio.cells import _strip_layouts
    from bp_studio.models import BeaconStrategy

    cfg = CFG.model_copy(update={"target_items_per_sec": 4.0, "supply": CFG.supply.model_copy(update={"external_items": ["copper-plate", "iron-plate"]})})
    v = _strip_layouts(cfg, BeaconStrategy.NONE)[0]
    count: Counter[str] = Counter()
    assert judge.measure_cell(v, cfg, None, 7200, 4.0 * judge.LIMIT, count) >= 4.0 * judge.LIMIT
    assert v.variant_id in judge.too_slow([v], cfg, 8.0, 3600, judge.WARMUP)
    assert count == {"simulator": 1} and not game
