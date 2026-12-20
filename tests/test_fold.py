"""Rows a factory can do without are taken out."""

from bp_studio.compact import belt_lines
from bp_studio.fold import unfolded
from bp_studio.models import Direction21, PlacedEntity

N, E, S, W = Direction21.NORTH, Direction21.EAST, Direction21.SOUTH, Direction21.WEST


def belt(x: int, y: int, way: Direction21) -> PlacedEntity:
    return PlacedEntity(name="turbo-transport-belt", x=x, y=y, direction=way, role="in_belt")


def hand(x: int, y: int, way: Direction21) -> PlacedEntity:
    return PlacedEntity(name="fast-inserter", x=x, y=y, direction=way, role="inserter")


def chest_row(y: int) -> PlacedEntity:
    return PlacedEntity(name="assembling-machine-3", x=1, y=y, width=3, height=3, recipe="iron-gear-wheel", role="primary")


def no_ports(_: list[PlacedEntity]) -> list[tuple[tuple[int, int], str]]:
    return []


def there_and_back() -> list[PlacedEntity]:
    """A belt runs to the right below, turns and comes back above. A machine on each side takes from its own half."""
    back = [belt(x, 4, W) for x in range(1, 6)]
    out = [belt(x, 5, E) for x in range(5)] + [belt(5, 5, N)]
    return [chest_row(0), hand(2, 3, S), *back, *out, hand(2, 6, N), chest_row(7)]


def test_belt_back_beside_itself_goes() -> None:
    before = there_and_back()
    after = unfolded(before, lambda es: any(e.x == 0 and e.direction == E for e in es), no_ports)  # the entry has to stay
    assert max(e.y2 for e in after) == max(e.y2 for e in before) - 1
    assert sum("belt" in e.name for e in after) < sum("belt" in e.name for e in before) - 4
    assert [line[1:] for line in belt_lines(after)] == [line[1:] for line in belt_lines(before)]
    ends = [e for e in after if "belt" in e.name]
    assert all(e.direction == E for e in ends)  # the turn became a plain end


def test_row_stays_when_something_would_break() -> None:
    before = there_and_back()
    assert unfolded(before, lambda _: False, no_ports) is before


def test_two_different_belts_stay_apart() -> None:
    things = [chest_row(0), hand(2, 3, S), *(belt(x, 4, E) for x in range(6)), *(belt(x, 5, E) for x in range(6)), hand(2, 6, N), chest_row(7)]
    assert max(e.y2 for e in unfolded(things, lambda _: True, no_ports)) == 10


def test_the_way_to_the_exit_stays() -> None:
    """A product runs to the left, turns and comes back one row further up: the column with the turn has to stay."""
    things = [
        *(belt(x, 1, W) for x in range(2, 6)), belt(1, 1, N), *(belt(x, 0, E) for x in range(1, 8)), hand(4, 2, S), chest_row(3).model_copy(update={"x": 3}),
    ]

    def ports(entities: list[PlacedEntity]) -> list[tuple[tuple[int, int], str]]:
        return [((max(e.x for e in entities), min(e.y for e in entities)), "iron-gear-wheel")]

    after = unfolded(things, lambda _: True, ports)
    assert [line[1:] for line in belt_lines(after, ports(after))] == [line[1:] for line in belt_lines(things, ports(things))]
