"""Crushers for a space platform (`crushers.py`): the block itself, and on a platform in the real game."""

from __future__ import annotations

import pytest

from bp_studio import crushers, crushers_test
from bp_studio.oracle import oracle_available
from bp_studio.rivals import decode
from bp_studio.start_base import blueprint_of

in_game = pytest.mark.skipif(not oracle_available(), reason="Factorio is not installed")


@pytest.mark.parametrize("kind", list(crushers.KINDS))
@pytest.mark.parametrize("rate", [0.5, 6.4, 22.5])
def test_the_block_is_whole(kind: str, rate: float) -> None:
    b = crushers.build(kind, rate)
    v = b.variant
    assert b.counts["crusher"] == crushers.plan(kind, rate).crushers
    assert [p["way"] for p in b.ports] == ["in", "out"]
    assert len(decode(blueprint_of(b))["blueprint"]["entities"]) == len(v.entities)
    assert min(e.x for e in v.entities) >= 0 and min(e.y for e in v.entities) >= 0


def test_product_and_returned_chunks_never_share_a_belt() -> None:
    """On one belt a full output would hold the chunks too, and the ring of belts could lock."""
    arms = [e for e in crushers.build("metallic", 10).variant.entities if e.filters]
    assert {(e.name, e.filters[0]) for e in arms} == {("bulk-inserter", "iron-ore"), ("long-handed-inserter", "metallic-asteroid-chunk")}


def test_what_cannot_be_built_is_told_in_words() -> None:
    for kind, rate in (("stone", 5), ("oxide", 0.1), ("oxide", 30)):
        with pytest.raises(crushers.CrusherError):
            crushers.build(kind, rate)


@in_game
@pytest.mark.parametrize("kind,rate", [("metallic", 14.0), ("oxide", 7.0)])
def test_crushers_in_the_game(kind: str, rate: float) -> None:
    r = crushers_test.measure_crushers(crushers.build(kind, rate))
    assert r["ok"], r["error"]
    assert r["passed"], (r["phases"], r["failed"])


def test_returned_chunks_side_load_onto_the_lane_the_arms_take_first() -> None:
    """Merged by a splitter they stayed on the other lane, and the row stood still within minutes."""
    entities = crushers.build("oxide", 7).variant.entities
    at = {(e.x, e.y): e for e in entities}
    assert not any(e.splitter for e in entities)
    assert at[(1, 0)].direction == crushers.SOUTH and at[(1, 2)].direction == crushers.NORTH
    assert at[(1, 1)].direction == crushers.EAST and (0, 1) not in at  # nothing behind: both feeders side-load
