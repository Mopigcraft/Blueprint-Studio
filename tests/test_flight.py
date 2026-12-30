"""Bare hulls that fly a route in the game: what the ships of 1.6 are planned with."""
import pytest

from bp_studio.flight_test import Hull, fly
from bp_studio.oracle import oracle_available


def test_nothing_of_a_hull_stands_on_something_else() -> None:
    for hull in (Hull(20, 30, 2, front=6, side=3, rear=3), Hull(36, 30, 4, front=9, side=3, rear=4)):
        taken: set[tuple[int, int]] = {(x, y) for x in range(-4, 4) for y in range(-4, 4)}
        for t in hull.places():
            w, h = (4, 5) if t["name"] == "thruster" else (2, 2)
            tiles = {(round(t["x"] - w / 2) + i, round(t["y"] - h / 2) + j) for i in range(w) for j in range(h)}
            assert not tiles & taken, t
            assert all(-(hull.width // 2) <= x < hull.width - hull.width // 2 and -(hull.height // 2) <= y < hull.height - hull.height // 2 for x, y in tiles), t
            taken |= tiles


@pytest.mark.skipif(not oracle_available(), reason="Factorio is not installed")
def test_a_hull_flies_as_the_formulas_say_and_comes_through_in_the_game() -> None:
    """Nauvis to Fulgora, the busiest inner route: 89 seconds and 12 600 fuel (the formulas say 88.9 and 12 649)."""
    res = fly([Hull(20, 30, 2, front=6, side=3, rear=3)] * 3, trips=4)
    assert res["ok"], res["error"]
    for ship in res["ships"]:
        flights = [leg for leg in ship["legs"] if leg["kind"] == "flight"]
        assert ship["alive"] and not ship["failed"] and len(flights) == 4
        assert ship["tons"] == 160
        assert all(abs(leg["seconds"] - 89) < 1 and abs(leg["fuel"] - 12600) < 200 for leg in flights), flights
        assert sum(leg["dead"] for leg in ship["legs"]) <= 1  # luck: one building in many flights
