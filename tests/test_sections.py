"""Very big factories from one part per product, and belts that are mixed by splitters."""

from __future__ import annotations

from bp_studio.assemble import Assembler, CellLayout, _paired, balancer, mixer, share_lanes
from bp_studio.catalog import BELTS
from bp_studio.flow import check_flow
from bp_studio.models import Direction21, PlacedEntity, StudioConfig
from bp_studio.pieces import Piece, Port, tiles_of
from bp_studio.sections import plan_sections

TURBO = "turbo-transport-belt"


def _big(recipe: str, rate: float) -> StudioConfig:
    cfg = StudioConfig(target_recipe=recipe, target_items_per_sec=rate, module_preset="midgame_tier2", belt_tier="express-transport-belt")  # type: ignore[arg-type]
    cfg.machines.electronics = "assembling-machine-3"
    return cfg


def test_every_product_gets_a_part_but_cable_is_made_where_it_is_used() -> None:
    parts = plan_sections(_big("processing-unit", 15.0))
    assert [p.item for p in parts] == ["electronic-circuit", "advanced-circuit", "processing-unit"]
    assert "copper-cable" in {s.item_name for s in parts[0].dag.stages}
    assert set(parts[2].dag.raw_inputs_per_sec) == {"electronic-circuit", "advanced-circuit", "sulfuric-acid"}


def test_small_factories_are_not_divided() -> None:
    assert plan_sections(_big("processing-unit", 2.0)) == []
    assert plan_sections(_big("electronic-circuit", 60.0)) == []  # one product only


def test_mixer_is_whole_and_lets_everything_through() -> None:
    for into, out in ((7, 10), (15, 9), (2, 2), (3, 5)):
        p = mixer("iron-plate", into, out, TURBO)
        tiles = [t for e in p.entities for t in tiles_of(e)]
        assert len(tiles) == len(set(tiles)) == p.width * p.height
        assert len({q.tile for q in p.inputs}) == into and len({q.tile for q in p.outputs}) == out
        assert all(0 <= q.tile[1] < p.height for q in (*p.inputs, *p.outputs))
        share, problems = check_flow(p.entities, {"iron-plate": [q.tile for q in p.inputs]}, allow_side_entry=True)
        assert share >= 0.99 and not problems  # was "is not None", true for any answer (review 2026-12-19, point 13)


def test_balancer_fills_both_lanes() -> None:
    """An inserter fills one lane only. Behind the balancer both carry the same."""
    p = balancer("iron-gear-wheel", TURBO)
    maker = PlacedEntity(name="assembling-machine-3", x=-3, y=-4, width=3, height=3, recipe="iron-gear-wheel", role="primary")
    arm = PlacedEntity(name="inserter", x=-2, y=-1, direction=Direction21.NORTH, role="inserter")
    belts = [PlacedEntity(name=TURBO, x=x, y=0, direction=Direction21.EAST, role="in_belt") for x in (-2, -1)]
    made: dict[tuple[int, int, int], dict[str, float]] = {}
    check_flow([maker, arm, *belts, *p.entities], {}, True, made=made)

    def lanes(x: int, y: int) -> list[float]:
        return [round(made.get((x, y, lane), {}).get("iron-gear-wheel", 0.0), 3) for lane in (0, 1)]

    assert sorted(lanes(-1, 0)) == [0.0, 1.0]
    assert lanes(*p.outputs[0].tile) == [0.5, 0.5]


def test_raw_material_comes_in_on_as_few_belts_as_carry_it() -> None:
    """Five cells of 0.6 belts each need three full belts, not five half-empty ones."""
    belt = BELTS[TURBO].items_per_sec
    body = [PlacedEntity(name=TURBO, x=0, y=0, direction=Direction21.EAST, role="in_belt")]
    cell = CellLayout("x", 5, Piece(body, 1, 1, [Port("iron-plate", "item", (0, 0), 4, True)], [Port("x", "item", (0, 0), 4, True)]), 1.0, {"iron-plate": 0.6 * belt}, 1.0)
    cfg = StudioConfig(belt_tier=TURBO)
    entries = [n for n in Assembler([cell], cfg, mixers=True).nets if not n.sources]
    assert len(entries) == 4  # three would have to be fuller than planned for
    plain = Assembler([cell], cfg)
    assert sum(not n.sources for n in plain.nets) == 5
    assert len({n["group"] for n in plain.spec["nets"] if not n["sources"]}) == 1  # they are to come in side by side


def test_two_cells_share_a_belt_with_two_ingredients() -> None:
    def belt(x: int, y: int, way: Direction21) -> PlacedEntity:
        return PlacedEntity(name=TURBO, x=x, y=y, direction=way, role="in_belt")

    body = [belt(0, 0, Direction21.SOUTH), belt(0, 1, Direction21.EAST), belt(0, 2, Direction21.NORTH), belt(1, 1, Direction21.EAST)]
    piece = Piece(body, 2, 3, [Port("a", "item", (0, 0), 8, False), Port("b", "item", (0, 2), 0, False)], [Port("x", "item", (1, 1), 4, False)])
    less, pairs = _paired(piece)
    assert pairs == [("a", "b")] and [q.item for q in less.inputs] == ["a|b"] and (less.width, less.height) == (2, 1)
    cfg = StudioConfig(belt_tier=TURBO)
    assert share_lanes([CellLayout("x", 1, piece, 1.0, {"a": 2.0, "b": 3.0}, 1.0)], cfg) is None
    cells = share_lanes([CellLayout("x", 3, piece, 1.0, {"a": 2.0, "b": 3.0}, 1.0)], cfg)
    assert cells is not None
    junction, users = cells
    assert (junction.item, junction.copies, junction.needs) == ("a|b", 1, {"a": 6.0, "b": 9.0}) and users.needs == {"a|b": 5.0}
    assert len(Assembler(cells, cfg).nets) == 4  # a, b, both together, x


def _pair_piece(items: tuple[str, str], product: str) -> Piece:
    def belt(x: int, y: int, way: Direction21) -> PlacedEntity:
        return PlacedEntity(name=TURBO, x=x, y=y, direction=way, role="in_belt")

    body = [belt(0, 0, Direction21.SOUTH), belt(0, 1, Direction21.EAST), belt(0, 2, Direction21.NORTH), belt(1, 1, Direction21.EAST)]
    return Piece(body, 2, 3, [Port(items[0], "item", (0, 0), 8, False), Port(items[1], "item", (0, 2), 0, False)], [Port(product, "item", (1, 1), 4, False)])


def test_a_shared_belt_is_as_full_as_its_fuller_lane() -> None:
    """40/s and 4/s: together less than a turbo belt, but one lane carries 30. All users hung on one belt and got 3/4."""
    cfg = StudioConfig(belt_tier=TURBO)
    cells = share_lanes([CellLayout("x", 4, _pair_piece(("a", "b"), "x"), 1.0, {"a": 10.0, "b": 1.0}, 1.0)], cfg)
    assert cells is not None and cells[0].copies == 2 and cells[0].needs == {"a": 20.0, "b": 2.0}
    assert sum(len(n["sinks"]) == 2 and len(n["sources"]) == 1 for n in Assembler(cells, cfg).spec["nets"]) == 2


def test_a_cell_that_stays_out_does_not_count_for_the_shared_belt() -> None:
    cfg = StudioConfig(belt_tier=TURBO)
    one, other = CellLayout("x", 1, _pair_piece(("a", "b"), "x"), 1.0, {"a": 2.0, "b": 3.0}, 1.0), CellLayout("y", 1, _pair_piece(("a", "c"), "y"), 1.0, {"a": 2.0, "c": 3.0}, 1.0)
    assert share_lanes([one, other], cfg) is None
    cells = share_lanes([one, one, other], cfg)
    assert cells is not None and cells[0].needs == {"a": 4.0, "b": 6.0} and [c.item for c in cells] == ["a|b", "x", "x", "y"]
