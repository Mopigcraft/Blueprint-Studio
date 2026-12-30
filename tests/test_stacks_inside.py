"""What a large factory makes for itself travels in stacks where one belt of single pieces would not carry it."""

from __future__ import annotations

from dataclasses import replace
import json

import pytest

from bp_studio import judge, simulator
from bp_studio.assemble import Assembler, CellLayout, Unbuildable, factory_variant, in_stacks, joint, lays_stacks, thick_items
from bp_studio.catalog import research_of, stack_in, stack_made
from bp_studio.cells import CellSearch, CellSpec, _fed, _strip_layouts, cell_config, own_pieces
from bp_studio.flow import check_flow
from bp_studio.models import BeaconStrategy, BlueprintVariant, Direction21, PlacedEntity, StudioConfig
from bp_studio.modules import pull
from bp_studio.oracle import oracle_available, verify_variants_in_factorio
from bp_studio.planner import solve_production_dag

NONE = BeaconStrategy.NONE


def _circuits(rate: float, **more: object) -> StudioConfig:
    return StudioConfig(target_recipe="electronic-circuit", target_items_per_sec=rate, supply={"planet_preset": "exact", "external_items": ["iron-plate", "copper-plate"]},
                        belt_tier="transport-belt", inserter_tier="stack-inserter", module_preset="none", beacon_strategy="none", **more)


def test_only_what_overflows_a_belt_goes_in_stacks() -> None:
    assert CellSearch(_circuits(2.0), 1).cfg.stacked == []  # 6 cables a second fit on a yellow belt: nothing changes for small orders
    assert CellSearch(_circuits(6.0), 1).cfg.stacked == ["copper-cable"]
    assert CellSearch(_circuits(6.0).model_copy(update={"inserter_tier": "bulk-inserter"}), 1).cfg.stacked == []


def test_both_ends_of_the_belt_know_of_the_stacks() -> None:
    whole = _circuits(6.0).model_copy(update={"stacked": ["copper-cable"]})
    cable = cell_config(whole, CellSpec("copper-cable", "copper-cable", frozenset(), 18.0, 1, NONE))
    circuit = cell_config(whole, CellSpec("electronic-circuit", "electronic-circuit", frozenset({"copper-cable"}), 6.0, 1, NONE))
    assert stack_in(cable, "copper-cable") == stack_in(circuit, "copper-cable") == stack_made(whole) == 4
    assert stack_in(circuit, "iron-plate") == 1
    small = cell_config(_circuits(2.0), CellSpec("copper-cable", "copper-cable", frozenset(), 6.0, 1, NONE))
    assert small.stacked == [] and small.loose == []  # the same settings as before, so kept cells stay valid


def _factory(makers: int, users: int) -> tuple[StudioConfig, list[CellLayout], list]:
    """Cells of circuits, 16 a second each, and of cable, all of it in stacks on turbo belts."""
    whole = _circuits(16.0 * users).model_copy(update={"stacked": ["copper-cable"], "belt_tier": "turbo-transport-belt"})
    cells, dags = [], []
    for item, rate, n, shipped in (("copper-cable", 32.0 * users / makers, makers, frozenset()), ("electronic-circuit", 16.0, users, frozenset({"copper-cable"}))):
        own = cell_config(whole, CellSpec(item, item, shipped, rate * n, n, NONE))
        dag = solve_production_dag(own, beacon_strategy_override=NONE)
        fine = [p for p in own_pieces(dag, own) if lays_stacks(in_stacks(p.entities, item), item) and (item != "copper-cable" or len(p.outputs) == 1)]
        fed = [(p, v) for p in fine if (v := _fed(p, dag, own))]
        one = next(p for (p, _), r in zip(fed, judge.rates([v for _, v in fed], own, 3600)) if r and r >= rate)  # as the search does
        piece = replace(one, entities=in_stacks(one.entities, item) if item == "copper-cable" else one.entities)
        cells.append(CellLayout(item, n, piece, rate, dag.raw_inputs_per_sec, rate))
        dags.append(dag)
    return whole, cells, dags


def test_a_belt_counts_by_its_fuller_lane() -> None:
    cfg, cells, _ = _factory(4, 3)
    assert thick_items(cells, cfg) == {"copper-cable": 2.0}  # four times as much, but what joins from the side fills one lane
    cells[0].rate = 11.0  # 44 a second in single pieces fit on the belt: nothing depends on the stacks
    assert thick_items(cells, cfg) == {}


def test_makers_get_a_lane_each() -> None:
    piece = joint("copper-cable", "transport-belt")
    assert (piece.width, piece.height, len(piece.inputs), len(piece.outputs)) == (1, 3, 2, 1)
    cfg, cells, _ = _factory(4, 3)  # 96 a second
    names = sorted(n.name for n in Assembler(cells, cfg).nets if n.name.startswith("copper-cable"))
    assert names == ["copper-cable#0", "copper-cable#1", "copper-cable#2"]
    for c in cells:  # 288 a second is more than a belt of stacks holds
        c.rate, c.needs = 3 * c.rate, {i: 3 * r for i, r in c.needs.items()}
    with pytest.raises(Unbuildable):
        Assembler(cells, cfg)


def test_a_ring_of_belts_does_not_hold_up_the_search() -> None:
    """A cell of quality modules had cable going round on a belt without a splitter: the search stood still for good."""
    ring = [PlacedEntity(name="transport-belt", x=x, y=y, direction=d, role="belt") for x, y, d in ((0, 0, Direction21.EAST), (1, 0, Direction21.SOUTH), (1, 1, Direction21.WEST), (0, 1, Direction21.NORTH))]
    maker = PlacedEntity(name="assembling-machine-3", x=0, y=-4, width=3, height=3, role="primary", recipe="copper-cable")
    arm = PlacedEntity(name="stack-inserter", x=0, y=-1, direction=Direction21.NORTH, role="inserter")
    made: dict = {}
    check_flow([*ring, maker, arm], {}, True, made=made)
    assert {spot[:2] for spot in made} == {(0, 0), (1, 0), (1, 1), (0, 1)}


def _built() -> tuple[StudioConfig, BlueprintVariant]:
    cfg, cells, dags = _factory(4, 3)
    found = Assembler(cells, cfg).solve(15.0, workers=4, seed=1, enough=1)
    assert found
    return cfg, factory_variant(found[0], cells, dags, cfg, "test")


def test_a_factory_with_stacks_inside_makes_its_plan_in_the_simulator() -> None:
    cfg, v = _built()
    spec = simulator.spec_of(v, cfg, research_of(cfg), 14400, 3600)
    assert simulator.rate_of(spec, simulator.run([spec])[0]) >= 46.5


@pytest.mark.skipif(not oracle_available(), reason="Factorio is not installed")
def test_a_factory_with_stacks_inside_makes_its_plan_in_the_game() -> None:
    cfg, v = _built()
    got = verify_variants_in_factorio([v], cfg, measure_ticks=3600, warmup=14400)
    assert got["results"][0]["real_items_per_sec"] >= 46.5


def test_the_same_layout_is_simulated_once(monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = _circuits(2.0)
    v = _strip_layouts(cfg, NONE)[0]
    monkeypatch.setattr(judge, "_SEEN", {})
    runs, real = [], simulator.run
    monkeypatch.setattr(simulator, "run", lambda specs, *a, **k: runs.append(len(specs)) or real(specs, *a, **k))
    first = judge.rates([v], cfg, 1200, 1200)
    assert first and judge.rates([v], cfg, 1200, 1200) == first and runs == [1]
    judge.rates([v], cfg, 1200, 2400)  # another question
    assert runs == [1, 1]


def test_modules_pulled_in_programs_come_out_the_same(monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = _circuits(2.0)
    vs = [v.model_copy(update={"variant_id": str(i)}) for i, v in enumerate(_strip_layouts(cfg, NONE)[:2])]
    here = pull(vs, cfg, 6.0, 2)
    monkeypatch.setattr("bp_studio.modules.WORTH_PROGRAMS", 0)
    apart = pull(vs, cfg, 6.0, 2)
    assert [json.dumps([e.model_dump(mode="json") for e in v.entities]) for v in here] == [json.dumps([e.model_dump(mode="json") for e in v.entities]) for v in apart]
