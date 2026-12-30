"""Rows of machines of any size, for one recipe or two with a hand-over (rows.py)."""

from functools import lru_cache

import pytest

from bp_studio.assemble import CellLayout, bare_factory, factory_variant
from bp_studio.beacons import _output, machine_config, reaches, share
from bp_studio.catalog import BELTS, RECIPES, inserter_speed, research_of
from bp_studio.cell_store import works_with_one_lane
from bp_studio.cells import _space, _strip_layouts, own_pieces
from bp_studio.flow import check_flow, check_fluids
from bp_studio.models import BeaconStrategy, MachinePreferences, ModulePreset, StudioConfig, SupplyChoices
from bp_studio.module_search import _carries
from bp_studio.patterns import pattern_pieces
from bp_studio.pieces import make_piece
from bp_studio.planner import solve_production_dag
from bp_studio.rows import MIXED_EASY, Face, _bands, _designs, _faces, _height, _Sizer, _wet, row_pieces
from bp_studio.strips import strip_pieces

AM3 = MachinePreferences(electronics="assembling-machine-3", metallurgy="assembling-machine-3")
NO_BEACONS = {"beacon_strategy": BeaconStrategy.NONE}
KINDS = {"default": {}, "none": NO_BEACONS, "plain": {"machines": AM3, "module_preset": ModulePreset.NONE, **NO_BEACONS}}

# recipe, rate, machine size: one recipe whose own ingredients come in, no fluid
SOLID = [
    ("inserter", 1, 3), ("iron-gear-wheel", 10, 3),
    ("electronic-circuit", 10, 4), ("medium-electric-pole", 1, 4),
    ("fast-transport-belt", 10, 5), ("splitter", 5, 5),
]  # fmt: skip
# one fluid from outside, with 0 to 2 and with 3 or 4 solid ingredients
FLUID = [("casting-iron", 20, 5), ("battery", 1, 3), ("express-splitter", 1, 5), ("refined-concrete", 1, 3), ("supercapacitor", 1, 4)]
# electronic circuits from the main bus: cables are handed over
TWO = [(1, "plain"), (5, "plain"), (1, "default"), (5, "default")]
CASES = (
    [(name, rate, "direct", kind) for name, rate, _ in SOLID for kind in ("default", "none")]
    + [(name, rate, "direct", "default") for name, rate, _ in FLUID]
    + [("casting-iron", 20, "direct", "none"), ("battery", 1, "direct", "none")]
    + [("electronic-circuit", rate, "bus", kind) for rate, kind in TWO]
)


def _config(name: str, rate: float, supply: str = "direct", **more) -> StudioConfig:
    own = SupplyChoices(planet_preset="exact", external_items=[i for i, _, _ in RECIPES[name].ingredients])
    return StudioConfig(target_recipe=name, target_items_per_sec=rate, supply=own if supply == "direct" else SupplyChoices(), **more)


@lru_cache(maxsize=None)
def _made(name: str, rate: float, supply: str = "direct", kind: str = "default", joined: bool = False) -> tuple:
    cfg = _config(name, rate, supply, **KINDS[kind])
    dag = solve_production_dag(cfg)
    return row_pieces(dag.stages, cfg, joined=joined), dag, cfg


def _fed_everywhere(piece) -> None:
    """With both lanes of the belts from outside and with each one alone."""
    entries: dict = {}
    for q in piece.inputs:
        if q.kind == "item":
            entries.setdefault(q.item, []).append(q.tile)
    for lanes in ((0, 1), (0,), (1,)):
        fed, problems = check_flow(piece.entities, entries, True, lanes)
        assert fed == 1.0 and not problems, (lanes, problems)


def _whole(piece, dag, cfg):
    """The piece as a factory in one part, as the search measures it."""
    rate = cfg.target_items_per_sec
    cell = CellLayout(dag.stages[-1].item_name, 1, piece, rate, dag.raw_inputs_per_sec, rate, dag.byproducts_per_sec)
    f = bare_factory(cell, piece, BELTS[cfg.belt_tier].belt_name)
    assert f is not None
    return factory_variant(f, [cell], [dag], cfg, "check")


def _well_placed(piece) -> None:
    used: set = set()
    for e in piece.entities:
        for x in range(e.x, e.x2):
            for y in range(e.y, e.y2):
                assert (x, y) not in used, ("two things on one tile", x, y, e.name)
                assert 0 <= x < piece.width and 0 <= y < piece.height, ("outside", x, y, e.name)
                used.add((x, y))


def _sizes(pieces) -> set:
    return {(e.width, e.height) for p in pieces for e in p.entities if e.role == "primary"}


def _shape(piece) -> tuple:
    """Without the poles: their solver takes two threads and may put them elsewhere on the next call."""
    return piece.width, piece.height, tuple(sorted((e.name, e.x, e.y, e.direction.value) for e in piece.entities if e.role != "pole"))


@pytest.mark.parametrize("kind", ["default", "none"])
@pytest.mark.parametrize(("name", "rate", "size"), SOLID)
def test_one_recipe_on_every_machine_size(name, rate, size, kind):
    pieces, dag, _cfg = _made(name, rate, "direct", kind)
    assert len(dag.stages) == 1 and not dag.stages[0].fluid_inputs_each
    assert pieces
    assert _sizes(pieces) == {(size, size)}
    for p in pieces:
        _well_placed(p)


@pytest.mark.parametrize(("name", "rate", "size"), [("iron-gear-wheel", 10, 3), ("electronic-circuit", 10, 4), ("casting-iron", 20, 5)])
def test_beacons_are_there_only_when_asked(name, rate, size):
    """One case for every machine size. 5x5 takes a fluid: the item recipes of the foundry tried here keep no beacon."""
    for kind, wanted in (("default", True), ("none", False)):
        pieces, _dag, _cfg = _made(name, rate, "direct", kind)
        assert _sizes(pieces) == {(size, size)}
        assert any(e.role == "beacon" for p in pieces for e in p.entities) == wanted


@pytest.mark.parametrize(("name", "rate", "supply", "kind"), CASES)
def test_every_piece_is_fed_and_fast_enough(name, rate, supply, kind):
    pieces, dag, cfg = _made(name, rate, supply, kind)
    assert pieces
    for p in pieces:
        _well_placed(p)
        assert check_fluids(p.entities) == []
        assert share(p.entities, dag.stages, cfg) >= 1.0
        _fed_everywhere(p)
        assert works_with_one_lane(_whole(p, dag, cfg), cfg)
        assert _carries(p, dag, cfg)


@pytest.mark.parametrize(("name", "rate", "supply", "kind"), CASES)
def test_pieces_with_joined_entries(name, rate, supply, kind):
    """As the puzzle takes them: two things on one belt come in from both sides of an extra first tile."""
    pieces, dag, cfg = _made(name, rate, supply, kind, joined=True)
    assert pieces
    for p in pieces:
        _well_placed(p)
        assert check_fluids(p.entities) == []
        assert share(p.entities, dag.stages, cfg) >= 1.0
        _fed_everywhere(p)


@pytest.mark.parametrize(("name", "rate", "size"), FLUID)
def test_one_fluid_from_outside(name, rate, size):
    pieces, dag, _cfg = _made(name, rate)
    fluid = dag.stages[0].fluid_inputs_each[0][0]
    assert pieces
    assert _sizes(pieces) == {(size, size)}
    for p in pieces:
        assert any(e.role == "pipe" for e in p.entities)
        assert {q.item for q in p.inputs if q.kind == "fluid"} == {fluid}
        assert {q.item for q in p.inputs if q.kind == "item"} == {i for i, _ in dag.stages[0].item_inputs_each}


@pytest.mark.parametrize(("rate", "kind"), TWO)
def test_two_recipes_hand_over(rate, kind):
    """Cables go from arm to machine, so no belt brings or takes them."""
    pieces, dag, _cfg = _made("electronic-circuit", rate, "bus", kind)
    assert [s.recipe.name for s in dag.stages] == ["copper-cable", "electronic-circuit"]
    assert pieces
    for p in pieces:
        assert {e.recipe for e in p.entities if e.role == "primary"} == {"copper-cable", "electronic-circuit"}
        assert {q.item for q in p.outputs} == {"electronic-circuit"}
        assert {q.item for q in p.inputs} == {"copper-plate", "iron-plate"}


def test_a_side_with_two_belts_has_no_beacons():
    """A beacon reaches over the arms and one belt, not over two."""
    belts = (("iron-plate",), ("copper-plate",), ("electronic-circuit",), ())
    ways = list(_faces(belts, (), (True, True)))
    assert any(b.beacon for _, b in ways)
    assert not any(a.beacon for a, _ in ways)
    assert Face(("a",), ("b",)).bands == ["far", "near", "arms"]
    for name, rate, supply in (("inserter", 1, "direct"), ("electronic-circuit", 5, "bus"), ("supercapacitor", 1, "direct")):
        cfg = _config(name, rate, supply)
        designs = _designs(solve_production_dag(cfg).stages, cfg, False)
        assert designs
        assert not any(f.beacon and f.far for _, d in designs for f in d.faces)


@pytest.mark.parametrize(("name", "rate"), [("iron-gear-wheel", 10), ("electronic-circuit", 10), ("casting-iron", 20)])
def test_no_beacons_in_any_design_when_switched_off(name, rate):
    cfg = _config(name, rate, **NO_BEACONS)
    designs = _designs(solve_production_dag(cfg).stages, cfg, False)
    assert designs and not any(f.beacon for _, d in designs for f in d.faces)


@pytest.mark.parametrize(("rate", "kind"), [(14, "plain"), (28, "default")])
def test_belts_can_carry_what_is_needed(rate, kind):
    """A yellow belt takes 15 a second: more needs more belts, not a fuller one."""
    cfg = _config("iron-gear-wheel", rate, belt_tier="transport-belt", **KINDS[kind])
    dag = solve_production_dag(cfg)
    pieces = row_pieces(dag.stages, cfg)
    assert pieces
    belt = BELTS["transport-belt"].items_per_sec
    for p in pieces:
        assert _carries(p, dag, cfg)
        for item, need in (("iron-plate", dag.raw_inputs_per_sec["iron-plate"]), ("iron-gear-wheel", rate)):
            tiles = {q.tile for q in [*p.inputs, *p.outputs] if q.item == item}
            assert len(tiles) * belt >= need * 0.98, (item, need, len(tiles))


def test_nothing_is_offered_when_no_belts_can_carry_it():
    cfg = _config("iron-gear-wheel", 60, belt_tier="transport-belt")
    assert row_pieces(solve_production_dag(cfg).stages, cfg) == []


@pytest.mark.parametrize(
    ("name", "supply", "why"),
    [
        ("sulfuric-acid", "direct", "fluid product"),
        ("uranium-processing", "direct", "byproduct"),
        ("sulfur", "direct", "two fluids"),
        ("advanced-circuit", "bus", "three recipes"),
    ],
)
def test_shapes_that_are_not_rows_give_nothing(name, supply, why):
    cfg = _config(name, 1, supply)
    stages = solve_production_dag(cfg).stages
    assert {
        "fluid product": stages[-1].recipe.results[0][2] == "fluid",
        "byproduct": len(stages[-1].recipe.results) > 1,
        "two fluids": len(stages[-1].fluid_inputs_each) > 1,
        "three recipes": len(stages) > 2,
    }[why]
    assert row_pieces(stages, cfg) == []
    assert row_pieces(stages, cfg, joined=True) == []


@pytest.mark.parametrize(("name", "rate", "supply"), [("inserter", 1, "direct"), ("electronic-circuit", 5, "bus"), ("battery", 5, "direct")])
def test_height_known_before_building(name, rate, supply):
    """The search sorts by `_height`, so it has to say what `_bands` will lay."""
    cfg = _config(name, rate, supply)
    stages = solve_production_dag(cfg).stages
    designs = _designs(stages, cfg, False)
    assert designs
    for _, d in designs[:: max(1, len(designs) // 300)]:
        assert _height(d.faces, d.meet, d.rows, tuple(s.machine.height for s in stages)) == _bands(d, stages)[0], d


@pytest.mark.parametrize(("name", "rate", "supply"), [("iron-gear-wheel", 10, "direct"), ("electronic-circuit", 5, "bus")])
def test_new_rows_stand_beside_the_older_shapes(name, rate, supply):
    cfg = _config(name, rate, supply, **KINDS["plain"])
    dag = solve_production_dag(cfg)
    offered = {_shape(p) for p in own_pieces(dag, cfg)}
    older = pattern_pieces(dag.stages, cfg, tight=True)[:4]
    if len(dag.stages) == 1:
        older += strip_pieces(dag.stages[0], cfg, cfg.beacon_strategy)[:3]
    new = row_pieces(dag.stages, cfg)
    assert older and new
    assert {_shape(p) for p in older} <= offered
    assert {_shape(p) for p in new} <= offered


def test_a_5x5_item_recipe_can_keep_its_beacons():
    """The foundry fits many rows without any; on turbo belts 30 fast belts a second also have a layout with them."""
    cfg = _config("fast-transport-belt", 30, belt_tier="turbo-transport-belt")
    dag = solve_production_dag(cfg)
    pieces = row_pieces(dag.stages, cfg)
    assert _sizes(pieces) == {(5, 5)}
    with_beacons = [p for p in pieces if any(e.role == "beacon" for e in p.entities)]
    assert with_beacons
    for p in with_beacons:
        _well_placed(p)
        assert share(p.entities, dag.stages, cfg) >= 1.0
        _fed_everywhere(p)
        assert works_with_one_lane(_whole(p, dag, cfg), cfg)


# --- what the game showed (2026-12-23): each of these made less than planned before the fix ---------------------------


def _one_row_arms(piece, recipe: str) -> list[list]:
    """The arms right before every machine of a recipe."""
    out = []
    for m in (e for e in piece.entities if e.role == "primary" and e.recipe == recipe):
        out.append([e for e in piece.entities if e.role == "inserter" and m.x <= e.x < m.x2 and e.y in (m.y - 1, m.y2)])
    return out


def test_cars_leave_one_at_a_time() -> None:
    """Cars do not stack in the hand: three machines with one long arm each made 3.75/s instead of 5."""
    cfg = _config("car", 5.0)
    stages = solve_production_dag(cfg).stages
    swings = {n: inserter_speed(n, cfg) / (research_of(cfg).stack + 1) for n in ("fast-inserter", "long-handed-inserter")}
    for p in row_pieces(stages, cfg):
        belts = {(e.x, e.y) for e in p.entities if e.role == "out_belt"}
        out = 0.0
        for arms in _one_row_arms(p, "car"):
            for a in arms:
                dx, dy = a.direction.dx_dy()
                reach = 2 if a.name == "long-handed-inserter" else 1
                if (a.x - dx * reach, a.y - dy * reach) in belts:
                    out += swings[a.name]
        assert out >= 5.0


@pytest.mark.parametrize(("name", "rate"), [("railgun", 1.0), ("fusion-generator", 1.0), ("big-electric-pole", 5.0)])
def test_arms_on_a_belt_with_two_things_have_room_to_spare(name: str, rate: float) -> None:
    """Arms that take two things from one belt carry 69 to 85% of what they carry with one: these made 78 to 87%."""
    cfg = _config(name, rate)
    sizer = _Sizer(solve_production_dag(cfg).stages, cfg)
    s = sizer.stages[0]
    two = tuple(i for i, _ in s.item_inputs_each[:2])
    for moved in (5.0, 20.0, 30.0):
        arm, count = sizer.arms(two, moved, False, 5)
        assert count * inserter_speed(arm, cfg) * MIXED_EASY >= moved * 0.95


def test_rows_that_lost_beacons_do_not_starve_the_others() -> None:
    """Beacons that are not needed go, so one row can be faster than the next: its arms have to carry more (flamethrowers: 90%)."""
    cfg = StudioConfig(target_recipe="flamethrower", target_items_per_sec=1.0)
    stages = solve_production_dag(cfg).stages
    config = machine_config(cfg)
    pieces = row_pieces(stages, cfg)
    assert pieces
    for p in pieces:
        beacons = [e for e in p.entities if e.role == "beacon"]
        guns = [e for e in p.entities if e.recipe == "flamethrower"]
        speed = {id(m): _output("flamethrower", "flamethrower", config, sum(reaches(b, m) for b in beacons)) for m in guns}
        busy = min(1.0, 1.0 / sum(speed.values()))
        gears = next(r for i, r, _ in RECIPES["flamethrower"].ingredients if i == "iron-gear-wheel")
        for m in guns:
            hands = [
                e for e in p.entities if e.role == "inserter" and m.x <= e.x < m.x2 and e.y in (m.y - 1, m.y2)
                and any(g.recipe == "iron-gear-wheel" and g.x <= e.x < g.x2 and e.y in (g.y - 1, g.y2) for g in p.entities)
            ]  # fmt: skip
            assert sum(inserter_speed(a.name, cfg) for a in hands) >= speed[id(m)] * busy * gears * 0.98


def test_pipes_of_a_row_upside_down_miss_its_arms() -> None:
    """The columns of a turned row count from the other end; arms and pipes stood on the same tiles and no battery cell was left."""
    cfg = _config("battery", 1.0)
    pieces = row_pieces(solve_production_dag(cfg).stages, cfg, joined=True)
    assert any(len([e for e in p.entities if e.role == "primary"]) >= 2 for p in pieces)


def test_no_empty_rows_where_beacons_were() -> None:
    cfg = _config("fast-transport-belt", 30.0).model_copy(update={"belt_tier": "turbo-transport-belt"})
    pieces = row_pieces(solve_production_dag(cfg).stages, cfg)
    assert pieces and all(all(p.rows) for p in pieces)


@pytest.mark.parametrize("name", ["cannon-shell", "explosive-cannon-shell", "rocket"])
def test_rows_that_share_a_pipe_are_all_joined_to_it(name: str) -> None:
    """Two rows took water from other columns of the pipe between them; a pole stood in the hole and one plant stayed dry (72%)."""
    cfg = StudioConfig(target_recipe=name, target_items_per_sec=1.0)
    pieces = row_pieces(solve_production_dag(cfg).stages, cfg)
    assert pieces
    for p in pieces:
        assert _wet(p)
        pipes = [e for e in p.entities if e.name == "pipe"]
        for y in {e.y for e in pipes}:  # a plain pipe has no holes on its way, only tunnels
            line = sorted(e.x for e in pipes if e.y == y)
            tunnels = {e.x for e in p.entities if e.name == "pipe-to-ground" and e.y == y}
            assert all(b == a + 1 or any(a < x < b for x in tunnels) for a, b in zip(line, line[1:]))


@pytest.mark.parametrize("name", ["laser-turret", "inserter", "roboport", "processing-unit", "express-splitter"])
@pytest.mark.parametrize("kind", ["default", "plain"])
def test_no_belt_ends_at_the_junction_of_another(name: str, kind: str) -> None:
    """The far belt ended right at the first tile of the near one, and batteries took the place of steel (57%)."""
    pieces, _, _ = _made(name, 1.0, kind=kind, joined=True)
    for p in pieces:
        belts = {(e.x, e.y): e for e in p.entities if e.role == "in_belt"}
        entries = {q.tile for q in p.inputs if q.kind == "item"}
        for (x, y), e in belts.items():
            dx, dy = e.direction.dx_dy()
            n = belts.get((x + dx, y + dy))
            if n is not None and n.direction != e.direction:  # only the first tiles of a junction turn into a belt
                assert (x, y) in entries, (x, y)


def test_a_helper_that_is_hardly_needed_still_gets_a_machine() -> None:
    """Next to nothing of the first product rounded down to no machine at all, and the search ended with a division by zero."""
    cfg = _config("electronic-circuit", 1e-7, "bus")
    pattern_pieces(solve_production_dag(cfg).stages, cfg, tight=True)


def test_a_cell_says_the_size_it_has_in_a_puzzle() -> None:
    """Rows said their size without the feed lines they keep (73 instead of 99), and pushed out cells that were really smaller."""
    items = ["electronic-circuit", "iron-plate"]
    cfg = StudioConfig(target_recipe="inserter", target_items_per_sec=1.03, supply=SupplyChoices(planet_preset="exact", external_items=items))
    cells = _strip_layouts(cfg, cfg.beacon_strategy)
    assert cells
    assert all(v.occupied_tiles == _space(make_piece(v, cfg)) for v in cells)


def _row_gaps(piece) -> set[int]:
    ms = [e for e in piece.entities if e.role == "primary"]
    gaps: set[int] = set()
    for y in {e.y for e in ms}:
        line = sorted((e for e in ms if e.y == y), key=lambda e: e.x)
        gaps.update(b.x - a.x2 for a, b in zip(line, line[1:]))
    return gaps


def test_solid_fuel_rows_need_no_gaps_between_machines() -> None:
    """Shifted beacons and underground pipes in pipe rows eliminate the 1-tile gaps that inflated 15x23=345."""
    cfg = StudioConfig(
        target_recipe="solid-fuel-from-petroleum-gas", target_items_per_sec=30.0,
        belt_tier="fast-transport-belt", inserter_tier="bulk-inserter",
        module_preset=ModulePreset.MIDGAME_TIER2, beacon_strategy=BeaconStrategy.AUTO,
    )
    dag = solve_production_dag(cfg)
    pieces = row_pieces(dag.stages, cfg)
    assert pieces
    compact_two_belt = [p for p in pieces if p.width * p.height <= 300 and _row_gaps(p) == {0} and len(p.outputs) <= 2]
    assert compact_two_belt
    for p in compact_two_belt:
        _well_placed(p)
        assert share(p.entities, dag.stages, cfg) >= 1.0
        _fed_everywhere(p)


@pytest.mark.parametrize(
    ("recipe", "rate", "belt", "preset", "max_area"),
    [
        ("battery", 15.0, "fast-transport-belt", ModulePreset.MIDGAME_TIER2, 600),
        ("explosives", 15.0, "fast-transport-belt", ModulePreset.MIDGAME_TIER2, 330),
        ("plastic-bar", 45.0, "express-transport-belt", ModulePreset.MAX_PROD_SPEED_BEACONS, 210),
    ],
)
def test_fluid_rows_with_beacons_pack_without_machine_gaps(recipe: str, rate: float, belt: str, preset: ModulePreset, max_area: int) -> None:
    """Underground pipes in fluid rows leave pole gaps so beacons behind pipes do not force gaps between plants."""
    cfg = StudioConfig(
        target_recipe=recipe, target_items_per_sec=rate, belt_tier=belt,
        inserter_tier="bulk-inserter", module_preset=preset, beacon_strategy=BeaconStrategy.AUTO,
    )
    dag = solve_production_dag(cfg)
    pieces = row_pieces(dag.stages, cfg)
    assert pieces
    best = pieces[0]
    assert best.width * best.height <= max_area
    assert _row_gaps(best) == {0}
    assert check_fluids(best.entities) == []
    assert share(best.entities, dag.stages, cfg) >= 1.0
    _fed_everywhere(best)
    assert works_with_one_lane(_whole(best, dag, cfg), cfg)


def test_strip_pieces_skips_overloaded_output_lane() -> None:
    """A single row drops onto one belt lane only: 45/s plastic on a blue belt (22.5/s per lane) must not be offered."""
    cfg = StudioConfig(
        target_recipe="plastic-bar", target_items_per_sec=45.0,
        belt_tier="express-transport-belt", inserter_tier="bulk-inserter",
        module_preset=ModulePreset.MAX_PROD_SPEED_BEACONS, beacon_strategy=BeaconStrategy.AUTO,
    )
    dag = solve_production_dag(cfg)
    assert strip_pieces(dag.stages[0], cfg, cfg.beacon_strategy) == []


def test_solid_fuel_without_gaps_in_factorio() -> None:
    """Real Factorio verification for the gap-free 13x23 solid fuel layout."""
    from bp_studio.oracle import oracle_available, reaches_rate, verify_variants_in_factorio

    if not oracle_available():
        pytest.skip("Factorio not installed")
    cfg = StudioConfig(
        target_recipe="solid-fuel-from-petroleum-gas", target_items_per_sec=30.0,
        belt_tier="fast-transport-belt", inserter_tier="bulk-inserter",
        module_preset=ModulePreset.MIDGAME_TIER2, beacon_strategy=BeaconStrategy.AUTO,
    )
    dag = solve_production_dag(cfg)
    piece = next(p for p in row_pieces(dag.stages, cfg) if _row_gaps(p) == {0} and len(p.outputs) <= 2 and p.width * p.height <= 300)
    v = _whole(piece, dag, cfg)
    rep = verify_variants_in_factorio([v], cfg, measure_ticks=14_400, warmup=72_000)
    assert rep["ok"] and rep["results"]
    assert reaches_rate(rep["results"][0]["real_items_per_sec"], 30.0, cfg.target_recipe)
