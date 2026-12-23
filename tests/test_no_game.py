"""Without a game (the browser, a computer without Factorio) the simulator judges alone, and says so apart from measurements."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from bp_studio import judge, simulator
from bp_studio.cells import CellSearch
from bp_studio.models import StudioConfig
from bp_studio.procs import Stopped

CFG = StudioConfig(target_recipe="electronic-circuit", target_items_per_sec=10.0)


def _variant(name: str, **more: object) -> SimpleNamespace:
    return SimpleNamespace(variant_id=name, entities=[], real_items_per_sec=None, simulated_items_per_sec=None, **more)


@pytest.fixture(autouse=True)
def no_game(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(judge, "oracle_available", lambda: False)
    monkeypatch.setattr(judge, "available", lambda: True)

    def game(*a, **k):  # noqa: ANN002, ANN003, ANN202
        raise AssertionError("there is no game to ask")

    monkeypatch.setattr(judge, "verify_variants_in_factorio", game)


@pytest.mark.parametrize("simulated", [10.0, 9.65, 5.0, None])
def test_a_cell_is_told_by_the_simulator_alone(monkeypatch, simulated) -> None:  # noqa: ANN001
    monkeypatch.setattr(judge, "rates", lambda *a, **k: [simulated])
    assert judge.measure_cell(_variant("a"), CFG, None, 3600, 9.7) == simulated


def test_without_a_game_a_rate_counts_only_from_98_percent_and_is_kept_apart() -> None:
    assert judge.alone() and judge.reaches(9.8, 10.0) and not judge.reaches(9.75, 10.0) and not judge.reaches(0.0, 0.0)
    v = _variant("a")
    judge.note(v, 9.9)
    assert v.simulated_items_per_sec == 9.9 and v.real_items_per_sec is None and judge.rate_of(v) == 9.9


def test_with_a_game_nothing_is_marked_as_simulated(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(judge, "oracle_available", lambda: True)
    assert not judge.alone()
    v = _variant("a")
    judge.note(v, 9.75)
    assert v.real_items_per_sec == 9.75 and v.simulated_items_per_sec is None and judge.reaches(9.75, 10.0)
    game = lambda: None  # noqa: E731
    assert judge.checker(game) is game


def test_the_report_of_the_simulator_leaves_out_what_it_does_not_know(monkeypatch: pytest.MonkeyPatch) -> None:
    made = {"a": 10.0, "b": None}
    monkeypatch.setattr(judge, "rates", lambda vs, *a, **k: [made[v.variant_id] for v in vs])
    report = judge.checker(judge.verify_variants_in_factorio)([_variant("a"), _variant("b")], CFG, measure_ticks=3600, timeout_sec=1.0)
    assert report["ok"] and report["results"] == [{"variant_id": "a", "real_items_per_sec": 10.0}]


def _cell(layouts: list) -> SimpleNamespace:
    return SimpleNamespace(spec=SimpleNamespace(rate=10.0, copies=1), config=CFG, layouts=layouts, real_per_sec=None)


def _search(rates: dict) -> CellSearch:
    search = CellSearch(CFG, lay_out=lambda *a: [], measure=lambda v, c: rates[v.variant_id])
    search._keep = lambda plan: None  # type: ignore[method-assign]
    return search


def test_a_close_cell_is_dropped_but_comes_back_when_there_is_nothing_else() -> None:
    a, b = _variant("close", occupied_tiles=10), _variant("unknown", occupied_tiles=20)
    search = _search({"close": 9.7, "unknown": None})
    cell = _cell([a, b])
    spec = cell.spec = type("Spec", (), {"rate": 10.0, "copies": 1})()  # a spec that can be a key
    search._plans[spec] = cell
    assert not search._all_work_in_game([cell]) and cell.layouts == [b]
    assert search._all_work_in_game([cell]) and cell.layouts == [b] and cell.real_per_sec is None  # unknown: stays, unchecked
    assert not search._take_close()  # there is another layout
    cell.layouts = []
    search._close[spec] = a, 9.7
    assert search._take_close() and cell.layouts == [a] and cell.real_per_sec == 9.7


def test_the_page_runs_the_simulator_for_the_program(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = []

    def page(text: str) -> str:
        seen.append(json.loads(text))
        return json.dumps([{"made": 1.0, "outs": {}}, {"error": "simulator: unreachable"}])

    monkeypatch.setattr(simulator, "IN_PAGE", page)
    assert simulator.run([{"x": 1}, {"x": 2}])[1]["error"]
    assert seen[0]["jobs"] == [{"x": 1}, {"x": 2}]
    monkeypatch.setattr(simulator, "IN_PAGE", lambda text: json.dumps({"stopped": True}))
    with pytest.raises(Stopped):
        simulator.run([{}])
    monkeypatch.setattr(simulator, "IN_PAGE", lambda text: json.dumps({"error": "no"}))
    with pytest.raises(RuntimeError):
        simulator.run([{}])
