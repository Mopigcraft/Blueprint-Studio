"""The space platform: every size stands without collisions, can be powered, throws away what it cannot use, and makes the planned science in the game."""

from __future__ import annotations

import base64
import json
import zlib

import pytest

from bp_studio.oracle import oracle_available
from bp_studio.platforms import SIZES, PlatformError, _front, blueprint_of, build_platform


def _data(string: str) -> dict:
    return json.loads(zlib.decompress(base64.b64decode(string[1:])))["blueprint"]


@pytest.mark.parametrize("spm", sorted(SIZES))
def test_platform_stands_without_poles(spm: int) -> None:
    """A platform is one electric network: a pole would only take foundation."""
    p = build_platform(spm)
    taken: set[tuple[int, int]] = set()
    for e in p.variant.entities:
        cells = {(x, y) for x in range(e.x, e.x2) for y in range(e.y, e.y2)}
        assert not cells & taken, e
        taken |= cells
    assert not [e for e in p.variant.entities if e.role == "pole"]


# what each size came to; more would be more rockets for the player
MOST_FOUNDATION = {45: 362, 75: 529}


@pytest.mark.parametrize("spm", sorted(SIZES))
def test_foundation_is_small_in_one_piece_and_under_everything(spm: int) -> None:
    p = build_platform(spm)
    floor = set(p.tiles)
    assert len(floor) == len(p.tiles) <= MOST_FOUNDATION[spm]
    hub = next(e for e in p.variant.entities if e.name == "space-platform-hub")
    starter = {(x, y) for x in range(hub.x - 1, hub.x + 9) for y in range(hub.y - 1, hub.y + 9)}
    assert starter <= floor and p.materials()["space-platform-foundation"] == len(floor) - len(starter)

    for e in p.variant.entities:
        for i in range(e.width):
            for j in range(e.height):
                front = e.name == "asteroid-collector" and _front(e, i, j)
                assert ((e.x + i, e.y + j) in floor) != front, (e.name, i, j)
        if e.name == "asteroid-collector":  # nothing but space in the front row and three rows before it
            dx, dy = {0: (0, -1), 8: (0, 1), 12: (-1, 0)}[e.direction.value]
            for x in range(e.x, e.x2):
                for y in range(e.y, e.y2):
                    if _front(e, x - e.x, y - e.y):
                        assert not {(x + dx * k, y + dy * k) for k in range(4)} & floor, e

    joined, todo = {p.tiles[0]}, [p.tiles[0]]
    for x, y in todo:
        for near in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
            if near in floor and near not in joined:
                joined.add(near)
                todo.append(near)
    assert joined == floor


@pytest.mark.parametrize("spm", sorted(SIZES))
def test_what_no_crusher_takes_is_thrown_into_space(spm: int) -> None:
    p = build_platform(spm)
    x, y = p.tail
    arm = next(e for e in p.variant.entities if e.role == "inserter" and (e.x, e.y) == (x + 1, y))
    assert (arm.x + 1, arm.y) not in set(p.tiles) and not any(e.x <= arm.x + 1 < e.x2 and e.y <= arm.y < e.y2 for e in p.variant.entities)


def test_the_hub_is_at_the_point_the_game_lays_a_blueprint_by() -> None:
    """With the hub anywhere else the whole drawing lands shifted on the platform (the game ignores where it is pasted)."""
    bp = _data(blueprint_of(build_platform(45)))
    hub = next(e for e in bp["entities"] if e["name"] == "space-platform-hub")
    assert hub["position"] == {"x": 0.0, "y": 0.0} and "snap-to-grid" not in bp
    assert len(bp["tiles"]) == len(build_platform(45).tiles)


def test_answer_says_what_to_send_and_what_cannot_be_built() -> None:
    p = build_platform(75)
    s = p.summary()
    assert s["materials"]["space-platform-foundation"] == len(p.tiles) - 100 and "space-platform-hub" not in s["materials"]
    assert s["rockets"] > s["materials"]["asteroid-collector"] / 10
    with pytest.raises(PlatformError):
        build_platform(60)


def test_page_and_assistant_get_the_same_platform() -> None:
    from fastapi.testclient import TestClient

    from bp_studio.server import app

    got = TestClient(app).post("/api/platform/build", json={"spm": 75}).json()
    assert got["blueprint"] == blueprint_of(build_platform(75)) and got["planned_per_min"] == 75 and got["view"]["entities"]
    assert len(got["tiles"]) == got["foundation"]
    assert TestClient(app).post("/api/platform/build", json={"spm": 7}).status_code == 400


@pytest.mark.game
@pytest.mark.skipif(not oracle_available(), reason="Factorio is not installed")
def test_platforms_make_the_planned_science_in_factorio() -> None:
    from bp_studio.platform_test import measure_platforms

    report = measure_platforms([build_platform(s) for s in sorted(SIZES)])
    assert report["ok"], report["error"]
    for r in report["results"]:
        assert r["passed"], r
