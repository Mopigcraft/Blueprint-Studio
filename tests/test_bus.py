"""Big factories along a main bus: every ingredient comes in once on the left, the product leaves once on the right."""

from __future__ import annotations

import pytest
from test_modules import _module

from bp_studio.bus import MAX_PIPE, _build, _No, _route, along_bus, entries_of, ways_along_bus
from bp_studio.catalog import BELTS
from bp_studio.flow import check_flow, check_fluids
from bp_studio.layout import validate_factory_physical
from bp_studio.models import Direction21, PlacedEntity
from bp_studio.modules import tidied
from bp_studio.oracle import _detect_io_ports, verify_variants_in_factorio


@pytest.mark.parametrize("copies", [2, 5, 8])
def test_every_ingredient_comes_in_once(copies: int) -> None:
    cfg, module = _module()
    v = along_bus(module, copies, cfg)
    assert v is not None and v.copies == copies
    assert validate_factory_physical(v.entities)[0] and check_fluids(v.entities) == []
    into, out = _detect_io_ports(v, cfg)
    assert entries_of(v) == len(into) == len(module.raw_inputs_per_sec)
    assert all(p["x"] == 0 for p in into) and len(out) == 1
    entries: dict[str, list[tuple[int, int]]] = {}
    for p in into:
        if p["kind"] == "item":
            entries.setdefault(p["name"], []).append((p["x"], p["y"]))
    assert check_flow(v.entities, entries, allow_side_entry=True) == (1.0, [])


def test_a_big_factory_is_longer_than_high() -> None:
    cfg, module = _module()
    v = along_bus(module, 24, cfg)
    assert v is not None and v.tile_width > v.tile_height


def test_long_pipes_get_pumps() -> None:
    cfg, module = _module()
    v = along_bus(module, 60, cfg)
    assert v is not None and v.tile_width > MAX_PIPE
    assert any(e.name == "pump" for e in v.entities)


def test_the_bus_brings_everything_in_factorio() -> None:
    cfg, module = _module()
    v = along_bus(module, 5, cfg)
    assert v is not None
    goal = module.items_per_sec * 5
    rep = verify_variants_in_factorio([v], cfg.model_copy(update={"target_items_per_sec": goal}), measure_ticks=7200, warmup=36_000)
    assert rep["results"] and rep["results"][0]["real_items_per_sec"] >= goal * 0.97


def test_lines_pass_each_other_on_the_surface_and_below() -> None:
    way = _route({5, 6, 9}, {12}, 0, 15, 11)
    assert way is not None
    assert not {5, 6, 9} & {x for step in way for x in step}
    assert (12, 12) in way
    assert _route({5}, {4}, 0, 8, 11) is None  # a cut right before a blocked tile leaves no room to dive


def test_a_byproduct_gets_its_own_way_out() -> None:
    cfg, module = _module()
    right = module.tile_width - 1
    row = next(y for y in range(1, module.tile_height - 1) if not any(e.x + e.width > right and e.y - 1 <= y <= e.y2 for e in module.entities))
    more = [
        PlacedEntity(name="turbo-transport-belt", x=right, y=row, direction=Direction21.EAST, role="out_belt"),
        PlacedEntity(name="display-panel", x=right, y=row - 1, role="signpost", icon_name="stone"),
    ]
    module = module.model_copy(update={"entities": [*module.entities, *more], "byproducts_per_sec": {"stone": 4.0}})
    v = along_bus(module, 6, cfg)
    assert v is not None and validate_factory_physical(v.entities)[0]
    _, out = _detect_io_ports(v, cfg)
    assert sorted({p["name"] for p in out}) == ["battery", "stone"]


@pytest.mark.parametrize("copies", [2, 5, 6])
def test_heavy_ingredients_come_in_on_the_left_too(copies: int) -> None:
    """A belt that one module uses up gets a line of its own; nothing enters from the top and no belt carries too much."""
    cfg, module = _module()
    limit = BELTS[cfg.belt_tier].items_per_sec
    for load in (0.6, 0.95):
        heavy = module.model_copy(update={"raw_inputs_per_sec": {k: limit * load for k in module.raw_inputs_per_sec}})
        fluids = {p["name"] for p in _detect_io_ports(module, cfg)[0] if p["kind"] == "fluid"}
        v = along_bus(heavy, copies, cfg)
        assert v is not None and validate_factory_physical(v.entities)[0] and check_fluids(v.entities) == []
        into, _ = _detect_io_ports(v, cfg)
        assert all(p["x"] == 0 for p in into if p["kind"] == "item")
        assert len(into) == len(fluids) + copies * (len(heavy.raw_inputs_per_sec) - len(fluids))
        signs = [e for e in v.entities if e.role == "signpost" and e.icon_name in heavy.raw_inputs_per_sec and e.icon_name not in fluids]
        assert max(e.flow_per_sec or 0 for e in signs) <= limit
        entries: dict[str, list[tuple[int, int]]] = {}
        for p in into:
            if p["kind"] == "item":
                entries.setdefault(p["name"], []).append((p["x"], p["y"]))
        assert check_flow(v.entities, entries, allow_side_entry=True) == (1.0, [])
    too_much = module.model_copy(update={"raw_inputs_per_sec": {k: limit * 1.05 for k in module.raw_inputs_per_sec}})
    assert along_bus(too_much, copies, cfg) is None


def test_pipes_use_few_long_tunnels() -> None:
    way = _route(set(), set(), 0, 60, 10, True)
    assert way is not None
    tunnels = [b - a for a, b in way if a != b]
    assert len(tunnels) <= 6 and sorted(tunnels)[1] >= 8  # one is what is left over
    blocked = _route({20, 21}, {10, 30}, 0, 40, 10, True)
    assert blocked is not None and {(10, 10), (30, 30)} <= set(blocked)


def test_products_leave_where_their_lines_run() -> None:
    """With all modules on one side of the bus nothing climbs to the top of the right wall."""
    cfg, module = _module()
    v = _build(module, 4, cfg, sides=1)
    assert validate_factory_physical(v.entities)[0]
    _, (out,) = _detect_io_ports(v, cfg)
    assert out["x"] == v.tile_width - 1 and out["y"] == v.tile_height - 1
    assert next(e for e in v.entities if (e.x, e.y) == (out["x"], out["y"])).direction == Direction21.EAST


@pytest.mark.parametrize("copies", [2, 3, 4, 5, 9])
def test_the_smaller_side_of_the_bus_wins(copies: int) -> None:
    """Three modules around a bus leave a quarter empty, so all on one side has to be looked at as well."""
    cfg, module = _module()
    ways = ways_along_bus(module, copies, cfg)
    assert len(ways) == 2 and ways[0].area <= ways[1].area
    best = along_bus(module, copies, cfg)
    assert best is not None and best.area == ways[0].area


@pytest.mark.parametrize("sides", [1, 2])
@pytest.mark.parametrize("more", [1, 2])
def test_lines_of_products_lie_next_to_each_other(sides: int, more: int) -> None:
    cfg, module = _module()
    right = module.tile_width - 1
    taken = {(x, y) for e in module.entities for x in range(e.x, e.x2) for y in range(e.y, e.y2)}
    rows: list[int] = []
    for y in range(1, module.tile_height):
        if not {(right, y - 1), (right, y)} & taken and all(abs(y - r) > 2 for r in rows):
            rows.append(y)
    if len(rows) < more:
        pytest.skip("no room for more exits in this module")
    items = ["stone", "iron-ore"][:more]
    extra = []
    for item, y in zip(items, rows):
        extra.append(PlacedEntity(name="turbo-transport-belt", x=right, y=y, direction=Direction21.EAST, role="out_belt"))
        extra.append(PlacedEntity(name="display-panel", x=right, y=y - 1, role="signpost", icon_name=item))
    module = module.model_copy(update={"entities": [*module.entities, *extra], "byproducts_per_sec": dict.fromkeys(items, 2.0)})
    wide = _build(module, 6, cfg, sides)
    try:
        tight = _build(module, 6, cfg, sides, tight=True)
    except _No:
        pytest.skip("exits too close together for tunnels")
    assert tight.area < wide.area
    assert validate_factory_physical(tight.entities)[0]
    into, out = _detect_io_ports(tight, cfg)
    assert sorted(p["name"] for p in out) == sorted(["battery", *items]) and all(p["x"] == tight.tile_width - 1 for p in out)


@pytest.mark.parametrize("sides", [1, 2])
def test_entries_lie_next_to_each_other_under_their_panels(sides: int) -> None:
    """Tunnel, panel, tunnel in one row: no empty rows between the lines, and no fan of turns before the first module."""
    cfg, module = _module()
    v = tidied(_build(module, 4, cfg, sides), cfg)
    into, _ = _detect_io_ports(v, cfg)
    rows = sorted(p["y"] for p in into)
    assert {p["name"] for p in into} == set(module.raw_inputs_per_sec) and all(p["x"] == 0 for p in into)
    # Between a pipe and a belt a splitter of the branches may need one row, when modules stand on both sides
    assert rows[-1] - rows[0] + 1 <= len(rows) + sides - 1
    at = {(e.x, e.y): e for e in v.entities}
    for p in into:
        assert at[1, p["y"]].name == "display-panel" and at[1, p["y"]].icon_name == p["name"]
        assert at[2, p["y"]].name == at[0, p["y"]].name  # the other end of the tunnel
