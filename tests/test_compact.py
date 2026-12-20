"""Pulling a layout together must not change what is connected to what."""

from bp_studio.compact import belt_lines, compact, size_of, surfaced
from bp_studio.models import Direction21, PlacedEntity

N, E, S, W = Direction21.NORTH, Direction21.EAST, Direction21.SOUTH, Direction21.WEST


def belt(x: int, y: int, d: Direction21 = E) -> PlacedEntity:
    return PlacedEntity(name="fast-transport-belt", x=x, y=y, direction=d, role="in_belt")


def machine(x: int, y: int) -> PlacedEntity:
    return PlacedEntity(name="assembling-machine-3", x=x, y=y, width=3, height=3, recipe="iron-gear-wheel", role="primary")


def arm(x: int, y: int, d: Direction21) -> PlacedEntity:
    return PlacedEntity(name="fast-inserter", x=x, y=y, direction=d, role="inserter")


def loose() -> list[PlacedEntity]:
    """A machine puts gears on a belt from above, one below takes them off further down."""
    return [*(belt(x, 4) for x in range(30)), machine(5, 0), arm(6, 3, N), arm(22, 5, N), machine(21, 6)]


def test_straight_belts_get_shorter() -> None:
    small = compact(loose(), 4, 2, 2)
    assert size_of(small)[0] < size_of(loose())[0] / 2
    row = sorted(e.x for e in small if e.role == "in_belt")
    assert row == list(range(len(row)))  # still one belt from wall to wall


def test_who_takes_stays_behind_who_puts() -> None:
    above, below = (next(e.x for e in compact(loose(), 4, 2, 2) if e.role == "inserter" and (e.y < 4) == up) for up in (True, False))
    assert above < below


def test_panel_stays_at_its_entry() -> None:
    pipe = {"role": "pipe", "fluid_name": "lava"}
    things = [
        PlacedEntity(name="display-panel", x=0, y=8, role="signpost", icon_name="lava", icon_type="fluid"),
        PlacedEntity(name="pipe-to-ground", x=0, y=9, direction=W, **pipe),
        PlacedEntity(name="pipe-to-ground", x=8, y=9, direction=E, **pipe),
        PlacedEntity(name="pipe", x=9, y=9, **pipe),
    ]
    small = compact([*things, belt(0, 0), belt(1, 0)], 4, 2, 2)
    panel, entry = next(e for e in small if e.role == "signpost"), next(e for e in small if e.direction == W)
    assert (panel.x, panel.y + 1) == (entry.x, entry.y) and entry.x == 0
    assert size_of(small)[0] < 12


def test_a_dead_end_never_touches_another_belt() -> None:
    """Iron that ends at its machine must not run onto the belt that starts behind it."""
    things = [*(belt(x, 4) for x in range(8)), *(belt(x, 4) for x in range(14, 20)), machine(5, 0), arm(7, 3, S), machine(13, 5 + 1), arm(14, 5, N)]
    small = compact(things, 4, 2, 3)
    assert size_of(small)[0] < size_of(things)[0]
    assert belt_lines(small) == belt_lines(things)


def test_lines_notice_a_new_contact() -> None:
    apart = [belt(0, 0), belt(1, 0), belt(3, 0)]
    joined = [belt(0, 0), belt(1, 0), belt(2, 0)]
    assert belt_lines(apart) != belt_lines(joined)


def tunnel(x: int, y: int, io: str, d: Direction21 = E) -> PlacedEntity:
    return PlacedEntity(name="fast-underground-belt", x=x, y=y, direction=d, io_type=io, role="in_belt")  # type: ignore[arg-type]


def names(entities: list[PlacedEntity]) -> set[str]:
    return {e.name for e in surfaced(entities)}


def test_a_tunnel_under_nothing_becomes_a_belt() -> None:
    line = [belt(0, 0), tunnel(1, 0, "input"), tunnel(5, 0, "output"), belt(6, 0)]
    plain = surfaced(line)
    assert sorted((e.x, e.name) for e in plain) == [(x, "fast-transport-belt") for x in range(7)]
    assert belt_lines(plain) == belt_lines(line)


def test_a_tunnel_stays_where_it_is_needed() -> None:
    line = [belt(0, 2), tunnel(1, 2, "input"), tunnel(5, 2, "output"), belt(6, 2)]
    assert "fast-underground-belt" in names([*line, belt(3, 2, S)])  # something lies above it
    assert "fast-underground-belt" in names([*line, belt(3, 1, S)])  # a belt ends here and would spill onto it
    assert "fast-underground-belt" in names([*line, belt(1, 1, S)])  # the entrance takes only one lane of this belt


def test_pipes_surface_only_where_fluids_stay_apart() -> None:
    def pipe(x: int, y: int, fluid: str) -> PlacedEntity:
        return PlacedEntity(name="pipe", x=x, y=y, role="pipe", fluid_name=fluid)

    def ground(x: int, d: Direction21) -> PlacedEntity:
        return PlacedEntity(name="pipe-to-ground", x=x, y=1, direction=d, role="pipe", fluid_name="water")

    line = [pipe(0, 1, "water"), ground(1, W), ground(5, E), pipe(6, 1, "water")]
    assert names(line) == {"pipe"}
    assert "pipe-to-ground" in names([*line, pipe(3, 0, "steam")])
