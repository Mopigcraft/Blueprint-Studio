"""Scrap recycling on Fulgora (`scrap.py`): the block itself, and in the real game."""

from __future__ import annotations

import math

import pytest

from bp_studio import scrap, scrap_test
from bp_studio.oracle import oracle_available
from bp_studio.rivals import decode
from bp_studio.start_base import BaseError, BaseRequest, blueprint_of, scrap_block

in_game = pytest.mark.skipif(not oracle_available(), reason="Factorio is not installed")


@pytest.mark.parametrize("rate", [5, 12.5, 25, 45, 60])
def test_the_block_is_whole(rate: float) -> None:
    b = scrap_block(rate, list(scrap.OUTPUTS))
    v = b.variant
    assert [(p["way"], p["name"]) for p in b.ports][:2] == [("in", "scrap"), ("out", "holmium-ore")]
    assert {p["name"] for p in b.ports if p["way"] == "out"} == set(scrap.OUTPUTS)
    rods = [e for e in v.entities if e.name == scrap.ROD]
    assert all(any(math.hypot(e.x + e.width / 2 - r.x - 0.5, e.y + e.height / 2 - r.y - 0.5) <= scrap.ROD_REACH for r in rods) for e in v.entities)
    splitters = [e.splitter for e in v.entities if e.splitter and "filter" in e.splitter]
    assert {s["filter"] for s in splitters} == set(scrap.ODDS) | {r for _, gives in scrap.APART.values() for r in gives}
    assert len(decode(blueprint_of(b))["blueprint"]["entities"]) == len(v.entities)


def test_holmium_always_leaves_and_is_never_destroyed() -> None:
    b = scrap_block(25, [])
    assert b.notes["outputs"] == ["holmium-ore"]
    holmium = [e for e in b.variant.entities if (e.splitter or {}).get("filter") == "holmium-ore"]
    assert len(holmium) == 1  # the one that takes it out; no station of destruction has its name


@pytest.mark.parametrize("rate", [18.5, 37, 52, 60])
def test_poles_reach_every_machine(rate: float) -> None:
    """Five pairs side by side once left the middle ones out of reach, and the block was not built at all."""
    for outputs in ([], ["ice", "steel-plate"], ["processing-unit"], list(scrap.OUTPUTS)):
        entities = scrap.build(rate, outputs)[1].entities
        poles = [e for e in entities if e.name == scrap.POLE]
        assert all(any(e.x - 4 < p.x < e.x2 + 3 and e.y - 4 < p.y < e.y2 + 3 for p in poles) for e in entities if e.name in (scrap.RECYCLER, scrap.ARM))


def test_what_nothing_else_gives_is_destroyed_first() -> None:
    """What comes back from the recyclers lies on one lane of the main belt: at 60 a second that lane was full."""
    entities = scrap.build(60, [])[1].entities
    at = {e.splitter["filter"]: e.x for e in entities if e.splitter and "filter" in e.splitter}
    assert max(at[n] for n in ("iron-gear-wheel", "solid-fuel", "ice", "stone")) < min(at[n] for n in scrap.APART)


def test_what_cannot_be_built_is_told_in_words() -> None:
    for wrong in ({"per_sec": 4}, {"per_sec": 61}, {"per_sec": 20, "outputs": ["iron-plate"]}):
        with pytest.raises(BaseError):
            BaseRequest(kind="scrap", **wrong).build()


@in_game
def test_scrap_recycling_in_the_game() -> None:
    """Every chosen belt left full in turn, then holmium: the rest keeps coming, and afterwards all does."""
    b = scrap_block(25, ["iron-gear-wheel"])
    outputs = b.notes["outputs"]
    r = scrap_test.measure_scrap(b.variant, b.ports, blueprint_of(b), 25, outputs, scrap_test.jam_run(outputs, minutes=4))
    assert r["ok"], r["error"]
    assert r["passed"], [(p["name"], p["problems"]) for p in r["phases"]] + r["failed"]


@in_game
def test_a_block_at_full_speed_is_soon_back_after_a_full_holmium_belt() -> None:
    """At 60 a second it used to stay at 70% for more than twenty minutes."""
    b = scrap_block(60, [])
    r = scrap_test.measure_scrap(b.variant, b.ports, blueprint_of(b), 60, ["holmium-ore"], scrap_test.jam_run(["holmium-ore"], minutes=6))
    assert r["ok"], r["error"]
    assert r["phases"][-1]["share"] >= scrap_test.ENOUGH, r["phases"][-1]


@in_game
def test_a_block_that_cannot_destroy_ice_is_caught() -> None:
    b = scrap_block(25, [])
    split = next(e for e in b.variant.entities if (e.splitter or {}).get("filter") == "ice")
    b.variant.entities = [e for e in b.variant.entities if not (e.name == scrap.ARM and (e.x, e.y) == (split.x + 1, scrap.M + 4))]
    r = scrap_test.measure_scrap(b.variant, b.ports, blueprint_of(b), 25, ["holmium-ore"], scrap_test.long_run(5))
    assert r["ok"], r["error"]
    assert not r["passed"]
    assert any("scrap" in p for p in r["phases"][0]["problems"])
