"""Puzzle assembly: rotation, strips with a shared belt, and whole factories with inputs on the left wall."""

from __future__ import annotations

import pytest

from bp_studio.assemble import Assembler, CellLayout, Unbuildable, _share_out
from bp_studio.layout import validate_factory_physical
from bp_studio.models import BeaconStrategy, StudioConfig
from bp_studio.pieces import Piece, rotate, tiles_of
from bp_studio.planner import DagSolution, solve_production_dag
from bp_studio.strips import strip_pieces


def _strip(recipe: str, rate: float, **supply: object) -> tuple[StudioConfig, DagSolution, Piece]:
    base = StudioConfig()
    cfg = StudioConfig(
        target_recipe=recipe, target_items_per_sec=rate, beacon_strategy=BeaconStrategy.NONE,
        supply=base.supply.model_copy(update=supply),
    )
    dag = solve_production_dag(cfg, beacon_strategy_override=BeaconStrategy.NONE)
    return cfg, dag, strip_pieces(dag.stages[-1], cfg, BeaconStrategy.NONE)[0]


def test_four_turns_give_the_same_piece() -> None:
    _, _, p = _strip("flying-robot-frame", 0.2, planet_preset="direct_only")
    q = rotate(p)
    assert (q.width, q.height) == (p.height, p.width) and [(o.direction - i.direction) % 16 for i, o in zip(p.inputs, q.inputs)] == [4] * len(p.inputs)
    for _ in range(3):
        q = rotate(q)
    assert q.rows == p.rows and q.inputs == p.inputs and q.outputs == p.outputs
    assert sorted(t for e in q.entities for t in tiles_of(e)) == sorted(t for e in p.entities for t in tiles_of(e))


def test_fourth_solid_ingredient_has_its_own_entry() -> None:
    _, dag, p = _strip("flying-robot-frame", 0.2, planet_preset="direct_only")
    assert {q.item for q in p.inputs} == set(dag.raw_inputs_per_sec)
    assert len({q.tile for q in p.inputs}) == 4


def test_factory_is_wired_with_inputs_on_the_left_wall() -> None:
    cfg, dag, frames = _strip("flying-robot-frame", 0.2, planet_preset="direct_only")
    _, battery_dag, batteries = _strip("battery", dag.raw_inputs_per_sec["battery"], planet_preset="direct_only")
    cells = [
        CellLayout("battery", 1, batteries, dag.raw_inputs_per_sec["battery"], battery_dag.raw_inputs_per_sec, 1.0),
        CellLayout("flying-robot-frame", 1, frames, 0.2, dag.raw_inputs_per_sec, 0.2),
    ]
    found = Assembler(cells, cfg).solve(20.0, workers=4, seed=3, enough=1)
    assert found
    f = found[0]
    assert f.flow_share == 1.0 and not f.flow_problems
    assert validate_factory_physical(f.entities)[0]
    signs = [e for e in f.entities if e.role == "signpost"]
    raw = {*dag.raw_inputs_per_sec, *battery_dag.raw_inputs_per_sec} - {"battery"}
    assert {e.icon_name for e in signs if e.x == 0} == raw
    assert [e.icon_name for e in signs if e.x > f.width - 3] == ["flying-robot-frame"]


def test_second_stage_never_makes_a_factory_bigger() -> None:
    cfg, dag, frames = _strip("flying-robot-frame", 0.2, planet_preset="direct_only")
    _, battery_dag, batteries = _strip("battery", dag.raw_inputs_per_sec["battery"], planet_preset="direct_only")
    puzzle = Assembler([
        CellLayout("battery", 1, batteries, dag.raw_inputs_per_sec["battery"], battery_dag.raw_inputs_per_sec, 1.0),
        CellLayout("flying-robot-frame", 1, frames, 0.2, dag.raw_inputs_per_sec, 0.2),
    ], cfg)
    start = puzzle.solve(20.0, workers=4, seed=3, enough=1)[0]
    better = puzzle.solve(3.0, workers=4, seed=4, start=start, tighten=True)
    assert all(f.cost <= start.cost and not f.flow_problems and validate_factory_physical(f.entities)[0] for f in better)
    assert sum(puzzle.tries.values()) > 0


def test_busy_item_is_dealt_to_several_belts() -> None:
    ins = [(20.0, (i, 0)) for i in range(4)]
    groups = _share_out([], ins, 2, 45.0)
    assert len(groups) == 2 and all(len(sinks) == 2 for _, sinks in groups)
    with pytest.raises(Unbuildable):
        _share_out([], [(100.0, (0, 0))], 3, 45.0)


def test_a_product_that_leaves_on_too_many_belts_is_refused_in_words() -> None:
    from bp_studio.models import Direction21, PlacedEntity
    from bp_studio.pieces import Port

    east = Direction21.EAST
    piece = Piece([PlacedEntity(name="turbo-transport-belt", x=0, y=0, direction=east, role="out_belt")], 1, 1, [], [Port("iron-gear-wheel", "item", (0, 0), east.value, False)])
    with pytest.raises(Unbuildable):  # was a ValueError, which ended the whole search
        Assembler([CellLayout("iron-gear-wheel", 1, piece, 70.0, {}, 70.0)], StudioConfig(target_recipe="iron-gear-wheel", target_items_per_sec=70.0), mixers=True)


def test_every_chamber_burns_for_its_own_recipe() -> None:
    from bp_studio.assemble import _fuel_needed
    from bp_studio.models import PlacedEntity, QualityTier

    def chamber(recipe: str, x: int, **more: object) -> PlacedEntity:
        return PlacedEntity(name="biochamber", x=x, y=0, width=3, height=3, role="primary", recipe=recipe, **more)

    flux = chamber("bioflux", 0)
    alone = _fuel_needed([flux], {"bioflux": 1.0})
    both = _fuel_needed([flux, chamber("yumako-processing", 5)], {"bioflux": 1.0, "yumako-processing": 1.0})
    assert both > alone > 0  # mash made next to it lowered the need
    assert _fuel_needed([chamber("bioflux", 0, quality=QualityTier.LEGENDARY)], {"bioflux": 0.5}) == pytest.approx(_fuel_needed([flux], {"bioflux": 0.5}) / 2.5)


def test_puzzle_passes_other_cell_layouts_to_assembler() -> None:
    """`others` previously landed in `CellLayout.uneven`, so turned and alternative layouts never reached the solver."""
    from bp_studio.cells import CellPlan, CellSpec, SplitResult, _fed
    from bp_studio.module_search import _Puzzle
    from bp_studio.patterns import pattern_pieces, turned_pieces

    cfg = StudioConfig(target_recipe="electronic-circuit", target_items_per_sec=4.0, beacon_strategy=BeaconStrategy.NONE)
    cfg.machines.electronics = "assembling-machine-3"
    dag = solve_production_dag(cfg, beacon_strategy_override=BeaconStrategy.NONE)
    main = _fed(pattern_pieces(dag.stages, cfg)[0], dag, cfg)
    alts = [v for p in turned_pieces(dag.stages, cfg)[:2] if (v := _fed(p, dag, cfg)) is not None]
    assert main is not None and alts
    spec = CellSpec("electronic-circuit", "electronic-circuit", frozenset(), 4.0, 1, BeaconStrategy.NONE)
    plan = CellPlan(spec, dag, sum(s.machine_count for s in dag.stages), 27, layouts=[main], config=cfg)
    puzzle = _Puzzle(SplitResult([plan]), cfg, {id(plan): alts})
    assert puzzle.cells[0].uneven == set()
    assert len(puzzle.cells[0].others) >= 1
    assert len(puzzle.solver.turns[id(puzzle.cells[0])]) > 4
