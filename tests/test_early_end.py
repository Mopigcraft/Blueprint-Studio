"""What cannot be chosen any more is not measured, and a stage with nothing left to do ends. The game is never started."""

from __future__ import annotations

from collections.abc import Callable
import json
from pathlib import Path
from typing import Any

import pytest

from bp_studio import judge, module_search, oracle, sessions
from bp_studio.models import BlueprintVariant, PlacedEntity, StudioConfig

CFG = StudioConfig(target_recipe="iron-gear-wheel", target_items_per_sec=10.0)


def _layout(name: str, area: int = 30, rate: float = 10.0, machines: int = 2) -> BlueprintVariant:
    es = [PlacedEntity(name="assembling-machine-3", x=3 * k, y=0, width=3, height=3, recipe="iron-gear-wheel") for k in range(machines)]
    return BlueprintVariant(
        variant_id=name, path_name=name, path_tagline="t", strategy_tag="auto|cells|med|s4", tile_width=area, tile_height=1, power_mw=1.0,
        beacons_avg=0.0, max_belt_load_pct=50.0, entities=es, items_per_sec=rate, occupied_tiles=area,
    )


def test_enough_is_measured_once_nothing_unmeasured_can_come_first() -> None:
    enough = oracle.best_known(["small", "middle", "large"], lambda _, rate: rate >= 9.7)
    assert not enough({})
    assert not enough({"middle": 10.0})  # the smaller one may still hold
    assert enough({"small": 10.0})
    assert enough({"small": 3.0, "middle": 10.0})  # the large one cannot win any more
    assert not enough({"small": 3.0, "large": 10.0})
    assert not enough({"small": 3.0, "middle": 3.0, "large": 3.0})


def _launches(monkeypatch: pytest.MonkeyPatch, *answers: list[tuple[str, float]]) -> list[list[str]]:
    """The game is replaced: every launch gives the next answer, all of them measured after a short run-up."""
    asked: list[list[str]] = []

    def once(variants: list[BlueprintVariant], *args: Any, **kw: Any) -> dict[str, Any]:
        results = [{"variant_id": i, "real_items_per_sec": r, "warm_ticks": 3_600} for i, r in answers[len(asked)]]
        asked.append([v.variant_id for v in variants])
        return {"ok": True, "elapsed_sec": 1.0, "results": results, "error": None}

    monkeypatch.setattr(oracle, "_verify_once", once)
    return asked


def test_a_larger_layout_that_fell_short_is_not_measured_again_once_a_smaller_one_holds(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = _launches(monkeypatch, [("small", 10.0), ("large", 6.0)])
    enough = oracle.best_known(["small", "large"], lambda _, rate: rate >= 9.7)
    rep = oracle.verify_variants_in_factorio([_layout("small"), _layout("large", 60)], CFG, enough=enough)
    assert asked == [["small", "large"]]
    assert [r["variant_id"] for r in rep["results"]] == ["small"]  # what the short run saw of the other is not its rate


def test_a_smaller_layout_that_fell_short_is_measured_again(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = _launches(monkeypatch, [("small", 6.0), ("large", 10.0)], [("small", 9.9)])
    enough = oracle.best_known(["small", "large"], lambda _, rate: rate >= 9.7)
    rep = oracle.verify_variants_in_factorio([_layout("small"), _layout("large", 60)], CFG, enough=enough)
    assert asked == [["small", "large"], ["small"]]
    assert {r["variant_id"]: r["real_items_per_sec"] for r in rep["results"]} == {"small": 9.9, "large": 10.0}


def test_a_layout_the_second_run_did_not_get_to_has_no_rate(monkeypatch: pytest.MonkeyPatch) -> None:
    _launches(monkeypatch, [("small", 6.0), ("large", 7.0)], [("small", 9.9)])
    enough = oracle.best_known(["small", "large"], lambda _, rate: rate >= 9.7)
    rep = oracle.verify_variants_in_factorio([_layout("small"), _layout("large", 60)], CFG, enough=enough)
    assert [r["variant_id"] for r in rep["results"]] == ["small"]


@pytest.mark.parametrize("enough_after", [1, 0])
def test_the_game_is_closed_as_soon_as_enough_is_measured(monkeypatch: pytest.MonkeyPatch, enough_after: int) -> None:
    """The game writes what is done so far; `done` of `run_game` reads it and says when to close."""
    closed: list[bool] = []

    def run_game(cmd: list[str], sandbox: Path, ticks: int, timeout: float, done: Callable[[], bool]) -> None:
        assert "local PARTIAL = true" in (sandbox / "scenarios" / "bp_oracle" / "control.lua").read_text(encoding="utf-8")
        out = sandbox / "script-output"
        out.mkdir()
        assert not done()  # nothing is written yet
        (out / "oracle_partial.json").write_text('[{"variant_id": "sm', encoding="utf-8")
        assert not done()  # half written
        row = {"variant_id": "small", "produced_in_window": 600, "real_items_per_sec": 10.0, "delivered": {"iron-gear-wheel": 600}, "warm_ticks": 3_600}
        (out / "oracle_partial.json").write_text(json.dumps([row]), encoding="utf-8")
        closed.append(done())
        if not closed[-1]:
            (out / "oracle_result.json").write_text(json.dumps([row, {**row, "variant_id": "large"}]), encoding="utf-8")

    monkeypatch.setattr(oracle, "run_game", run_game)
    monkeypatch.setattr(oracle, "find_factorio_exe", lambda: Path("factorio.exe"))
    order = ["small", "large"] if enough_after else ["large", "small"]
    rep = oracle.verify_variants_in_factorio([_layout("small"), _layout("large", 60)], CFG, enough=oracle.best_known(order, lambda _, r: r >= 9.7))
    assert closed == [bool(enough_after)] and rep["ok"]
    assert [r["variant_id"] for r in rep["results"]] == (["small"] if enough_after else ["small", "large"])


def test_the_last_test_stops_at_a_layout_already_known_to_hold() -> None:
    first, proven, behind = _layout("first"), _layout("proven"), _layout("behind")
    proven.real_items_per_sec = 10.0
    todo, enough = sessions.still_open([first, proven, behind], CFG)
    assert todo == [first]
    assert enough({"first": 2.0}) is False and enough({"first": 10.0})
    missed = _layout("missed")
    missed.real_items_per_sec = 2.0
    assert sessions.still_open([missed, behind], CFG)[0] == [behind]  # one that missed rules nothing out


@pytest.mark.parametrize("copies", [1, 4])
def test_puzzles_are_done_when_no_smaller_module_is_left(monkeypatch: pytest.MonkeyPatch, copies: int) -> None:
    monkeypatch.setattr(judge, "oracle_available", lambda: True)
    sim = sessions.ContinuousSimJob("t", sessions.SimRequest(config=CFG))
    sim.copies = copies
    share = CFG.target_items_per_sec / copies
    found = []
    for name, area in (("large", 90), ("small", 30), ("middle", 60)):
        v = _layout(name, area)
        sim.module_of[name] = _layout(name, area, share)
        found.append(v)
    pair = min(2, copies)
    enough = module_search.ModuleSearch._no_smaller_left(sim, found, pair)
    full = share * pair  # what a stack of `pair` modules makes
    assert not enough({"large": full, "middle": full})
    assert enough({"small": full})
    assert enough({"small": 0.1, "middle": full})
    if copies > 1:  # a slower module could be taken with one more of it, but it does not settle anything
        assert not enough({"small": 0.9 * full})


@pytest.mark.parametrize(("window", "pace", "pieces", "want"), [
    (5.0, 1.0, 4, (20.0, 12.0, 4)),  # the usual search of a whole puzzle, as before
    (5.0, 0.2, 4, (5.0, 4.0, 4)),  # a short limit shortens the second stage too, down to two turns
    (5.0, 1.0, 1, (5.0, 4.0, 1)),  # one cell: little to move
    (15.0, 1.0, 1, (20.0, 12.0, 4)),  # the player asked for a thorough search: nothing is cut
    (40.0, 0.2, 4, (40.0, 12.0, 4)),
    (0.0, 1.0, 1, (20.0, 12.0, 4)),  # until Stop or the time limit
])
def test_how_long_a_stage_waits_for_a_gain(window: float, pace: float, pieces: int, want: tuple[float, float, int]) -> None:
    got = module_search.patience_for(window, pace, pieces)
    assert (got.puzzle, got.tighten, got.fresh) == want


@pytest.mark.skipif(not oracle.oracle_available(), reason="needs Factorio")
def test_in_the_game_a_slow_layout_is_not_waited_for_once_the_first_one_holds() -> None:
    cfg = StudioConfig(target_recipe="iron-gear-wheel", target_items_per_sec=5.0)
    good = module_search.whole_patterns(cfg)[0].model_copy(update={"variant_id": "good"})
    slow = good.model_copy(update={"variant_id": "slow", "items_per_sec": good.items_per_sec * 3})  # it never reaches this
    enough = oracle.best_known(["good", "slow"], lambda i, rate: oracle.reaches_rate(rate, 5.0))
    rep = oracle.verify_variants_in_factorio([good, slow], cfg, measure_ticks=3_600, warmup=72_000, enough=enough)
    assert rep["ok"], rep["error"]
    assert [r["variant_id"] for r in rep["results"]] == ["good"] and oracle.reaches_rate(rep["results"][0]["real_items_per_sec"], 5.0)
    assert rep["results"][0]["warm_ticks"] < 72_000
