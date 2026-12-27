"""Mistakes found by reading the code (a review by other models), each shown by a script before it was fixed."""
from __future__ import annotations

import math
import socket
import threading
from types import SimpleNamespace
from typing import Any

import pytest
from test_modules import _module
from test_own_signals import gears

from bp_studio import aquilo, book, bus, cells, chains, chests, chunking, compact, fluid_pieces, helper, judge, mall, mall_blocks, oracle, own
from bp_studio.catalog import get_fluidbox_ports
from bp_studio.graph import production_graph
from bp_studio.lamps import add_lamps
from bp_studio.layout import synthesize_stage_row
from bp_studio.models import (
    BeaconStrategy, BlueprintVariant, Direction21, MachinePreferences, ModulePreset, PlacedEntity, QualityTier, StageReport, StudioConfig, SupplyChoices,
)
from bp_studio.oracle import _detect_io_ports
from bp_studio.planner import solve_production_dag
from bp_studio.rivals import encode
from bp_studio.roboports import with_extras


def _at(name: str, x: int, y: int, w: int = 1, **more: Any) -> dict[str, Any]:
    return {"name": name, "position": {"x": x + w / 2, "y": y + w / 2}, **more}


def _read(things: list[dict[str, Any]]) -> Any:
    return own.read(encode({"blueprint": {"item": "blueprint", "version": 2 << 48, "entities": [{"entity_number": i + 1, **e} for i, e in enumerate(things)]}}))


def _asks(item: str, **more: Any) -> dict[str, Any]:
    return {"request_filters": {"sections": [{"index": 1, "filters": [{"index": 1, "name": item, "count": 100}], **more}]}}


def test_a_line_of_exits_never_needs_a_tunnel_that_is_too_long() -> None:
    cfg, module = _module()
    much = module.model_copy(update={"items_per_sec": 29.0, "raw_inputs_per_sec": {k: 1.0 for k in module.raw_inputs_per_sec}})
    with pytest.raises(bus._No):
        bus._build(much, copies=7, cfg=cfg, sides=1, tight=False)


@pytest.mark.parametrize("pole", ["small-electric-pole", "substation"])
def test_poles_of_pumps_stand_inside(pole: str) -> None:
    cfg, module = _module()
    m = module.model_copy(update={"raw_inputs_per_sec": {"sulfuric-acid": 0.1, "copper-plate": 1.0, "iron-plate": 1.0}})
    try:
        v = bus._build(m, copies=25, cfg=cfg.model_copy(update={"pole_type": pole}), sides=1, tight=False)
    except bus._No:
        return  # no room for a pole: no layout, instead of one that sticks out
    assert not [e for e in v.entities if e.x < 0 or e.y < 0 or e.x2 > v.tile_width or e.y2 > v.tile_height]


@pytest.mark.parametrize("item, others, fluid", [("battery", ("iron-plate", "copper-plate", "sulfuric-acid"), False), ("sulfuric-acid", ("iron-plate", "sulfur", "water"), True)])
def test_the_exit_of_a_bus_is_named_not_the_belt_next_to_it(item: str, others: tuple[str, str, str], fluid: bool) -> None:
    cfg = StudioConfig(target_recipe=item, target_items_per_sec=10.0)
    east = Direction21.EAST
    belt = {"name": "turbo-transport-belt", "direction": east}
    out = {"name": "pipe", "role": "pipe", "fluid_name": item, "icon_type": "fluid"} if fluid else {**belt, "role": "out_belt", "icon_type": "item"}
    entities = [
        PlacedEntity(**belt, x=0, y=0, role="in_belt", icon_name=others[0], icon_type="item", flow_per_sec=40.0),
        PlacedEntity(**belt, x=0, y=3 if fluid else 4, role="in_belt", icon_name=others[1], icon_type="item", flow_per_sec=40.0),
        PlacedEntity(name="pipe", x=0, y=6 if fluid else 8, role="pipe", fluid_name=others[2], icon_name=others[2], icon_type="fluid", flow_per_sec=20.0),
        PlacedEntity(name="medium-electric-pole", x=2, y=4, role="pole"),
        PlacedEntity(**out, x=4, y=4, icon_name=item, flow_per_sec=10.0),
    ]
    stage = StageReport(
        stage_index=1, item_name=item, recipe_name=item, machine_name="chemical-plant", required_per_sec=10.0, actual_per_sec=10.0, exact_machines=1.0,
        machine_count=1, utilization_pct=100.0, effective_productivity=1.0, power_mw=0.1, stage_width=5, stage_height=9,
    )
    v = BlueprintVariant(
        variant_id="m", path_name="m", path_tagline="m", strategy_tag="auto|cells|med|s4", entities=entities, tile_width=5, tile_height=9, occupied_tiles=5,
        items_per_sec=10.0, power_mw=0.1, beacons_avg=0.0, max_belt_load_pct=70.0, stages=[stage],
        raw_inputs_per_sec={others[0]: 40.0, others[1]: 40.0, others[2]: 20.0},
    )
    whole = bus._build(v, 4, cfg, sides=2)
    exits = _detect_io_ports(whole, cfg)[1]
    assert [(p["x"], p["kind"]) for p in exits] == [(whole.tile_width - 1, "fluid" if fluid else "item")]


def test_a_block_that_makes_a_fluid_shows_the_icon_of_a_fluid() -> None:
    b = {"number": 1, "item": "molten-iron", "kind": "fluid", "copies": 1, "width": 6, "height": 9}
    assert "[fluid=molten-iron]" in book.block_label(b)


def test_only_machines_with_pipes_have_openings() -> None:
    assert get_fluidbox_ports("electric-furnace", 0, 0, 0, "input") == []
    assert get_fluidbox_ports("chemical-plant", 0, 0, 0, "input")


def test_cells_without_beacons_have_none_when_the_choice_is_automatic() -> None:
    cfg = StudioConfig(target_recipe="iron-gear-wheel", target_items_per_sec=30.0, beacon_strategy=BeaconStrategy.AUTO)
    found = cells._strip_layouts(cfg, BeaconStrategy.NONE)
    assert found and not [e for v in found for e in v.entities if e.role == "beacon"]


def test_threads_that_measure_cells_know_that_the_game_is_off() -> None:
    told: list[bool] = []
    cfg = StudioConfig(target_recipe="iron-gear-wheel", target_items_per_sec=10.0)

    def measure(v: Any, c: Any) -> float:
        told.append(judge.is_simulator_only())
        return 10.0

    with judge.simulator_only(True):
        search = cells.CellSearch(cfg, lay_out=lambda c, b: [], measure=measure)
        plan = search._plan(cells.CellSpec("iron-gear-wheel", "iron-gear-wheel", frozenset(), 10.0, 1, cfg.beacon_strategy))
        assert plan is not None
        e = PlacedEntity(name="assembling-machine-3", x=0, y=0, width=3, height=3, recipe="iron-gear-wheel")
        plan.layouts = [BlueprintVariant(
            variant_id="v", path_name="t", path_tagline="t", strategy_tag="t", tile_width=3, tile_height=3, power_mw=1.0, beacons_avg=0.0,
            max_belt_load_pct=50.0, entities=[e], items_per_sec=10.0, occupied_tiles=9,
        )]
        search._all_work_in_game([plan])
    assert told == [True]


def test_a_machine_faster_than_a_belt_gets_belts_of_its_own() -> None:
    cfg = StudioConfig(target_recipe="fluid-wagon", target_items_per_sec=6.0, belt_tier="transport-belt", module_preset=ModulePreset.MAX_SPEED)
    search = cells.CellSearch(cfg, lay_out=lambda c, b: [])
    assert search._best_cell("iron-gear-wheel", frozenset(search.inner_items)) is not None


def test_a_chain_keeps_the_modules_of_its_machines() -> None:
    cfg = StudioConfig(
        target_recipe="chemical-science-pack", target_items_per_sec=0.2, beacon_strategy=BeaconStrategy.NONE, module_preset=ModulePreset.QUALITY_GRIND,
        supply=SupplyChoices(external_items=["advanced-circuit"]),
        machines=MachinePreferences(assembling="assembling-machine-2", metallurgy="assembling-machine-2", electronics="assembling-machine-2"),
    )
    pieces = chains.chain_pieces(solve_production_dag(cfg).stages, cfg)
    assert pieces and all(e.modules for e in pieces[0].entities if e.role == "primary")


def test_modules_written_by_1_1_are_counted() -> None:
    assert chunking.count_things([_at("assembling-machine-3", 0, 0, 3, items={"speed-module-3": 4})])[1] == {"speed-module-3": 4}


def test_requests_that_are_switched_off_ask_for_nothing() -> None:
    off = _asks("iron-plate")
    off["request_filters"]["enabled"] = False
    assert chests.requests(_asks("iron-plate")) == {"iron-plate": 100}
    assert chests.requests(_asks("iron-plate", active=False)) == chests.requests(off) == {}


def test_what_goes_from_chest_to_chest_is_made_inside() -> None:
    o = _read([
        _at("requester-chest", 1, 0, **_asks("copper-plate")), _at("inserter", 1, 1, direction=0), _at("assembling-machine-1", 0, 2, 3, recipe="copper-cable"),
        _at("inserter", 1, 5, direction=0), _at("steel-chest", 1, 6), _at("inserter", 1, 7, direction=0), _at("passive-provider-chest", 1, 8),
        _at("requester-chest", 5, 0, **_asks("copper-cable")), _at("inserter", 5, 1, direction=0), _at("assembling-machine-3", 5, 2, 3, recipe="electronic-circuit"),
        _at("requester-chest", 9, 3, **_asks("iron-plate")), _at("inserter", 8, 3, direction=4), _at("inserter", 6, 5, direction=0), _at("steel-chest", 6, 6),
    ])
    assert o.chests[6].offers == ["copper-cable"]
    assert o.chests[7].wants == {"copper-cable": 100} and not o.chests[7].holds


def test_a_chest_at_a_furnace_brings_coal_too() -> None:
    o = _read([
        _at("wooden-chest", 0, 0), _at("inserter", 0, 1, direction=0), _at("stone-furnace", 0, 2, 2),
        _at("inserter", 0, 4, direction=0), _at("wooden-chest", 0, 5), _at("small-electric-pole", 2, 1),
    ])
    assert set(o.chests[0].holds) == {"iron-ore", "coal"}


@pytest.mark.parametrize("mark", [{"port": "in"}, {"kept": True, "source": 42}])
def test_a_marked_pipe_is_not_squeezed_out(mark: dict[str, Any]) -> None:
    es = [own.OwnEntity(name="pipe", x=x, y=0, role="pipe", **(mark if x == 1 else {})) for x in range(3)]
    after = compact._entities(own._Pinned(compact._nodes(es), False).squeeze(1.0, seed=0))
    assert [e for e in after if all(getattr(e, k) == v for k, v in mark.items())]


@pytest.mark.parametrize("item, rate, preset", [("ammonia-rocket-fuel", 5.0, ModulePreset.MAX_SPEED), ("cryogenic-science-pack", 45.0, ModulePreset.MAX_SPEED)])
def test_rows_on_aquilo_count_whole_machines_on_a_belt(item: str, rate: float, preset: ModulePreset) -> None:
    v = aquilo.rows_for(StudioConfig(target_recipe=item, target_items_per_sec=rate, belt_tier="express-transport-belt", quality=QualityTier.LEGENDARY, module_preset=preset))
    if v is not None:
        solids = [r / len(v.heat_inputs) for n, r in v.raw_inputs_per_sec.items() if n in ("ice", "lithium-plate", "solid-fuel")]
        assert max(solids) <= (45.0 if len(solids) == 1 else 22.5)


def _graph(recipe: str) -> tuple[dict[str, Any], dict[str, float]]:
    d = solve_production_dag(StudioConfig(target_recipe=recipe, target_items_per_sec=2.0))
    stages = [SimpleNamespace(
        item_name=s.item_name, machine_name=s.machine.name, recipe_name=s.recipe.name, required_per_sec=s.required_per_sec,
        machine_count=s.machine_count, utilization_pct=1, effective_productivity=s.effective_productivity,
    ) for s in d.stages]
    return production_graph(SimpleNamespace(stages=stages, raw_inputs_per_sec=d.raw_inputs_per_sec, byproducts_per_sec=d.byproducts_per_sec)), d.raw_inputs_per_sec  # type: ignore[arg-type]


@pytest.mark.parametrize("recipe", ["bioplastic", "metallic-asteroid-reprocessing", "fish-breeding"])
def test_the_diagram_shows_everything_that_comes_in(recipe: str) -> None:
    graph, raw = _graph(recipe)
    assert {n["item"] for n in graph["nodes"] if n["kind"] == "input"} == set(raw)
    assert all(e["from"] != e["to"] for e in graph["edges"])


def test_lamps_are_counted_once_next_to_roboports() -> None:
    es = [PlacedEntity(name="substation", x=x, y=8, width=2, height=2, role="pole") for x in (8, 24)]
    es += [PlacedEntity(name="assembling-machine-3", x=x, y=2, width=3, height=3, recipe="iron-gear-wheel", role="primary") for x in (2, 10, 18, 26)]
    v = BlueprintVariant.model_construct(
        entities=es, tile_width=34, tile_height=18, occupied_tiles=44, power_mw=10.0, real_items_per_sec=None, simulated_items_per_sec=None, variant_id="x")
    cfg = StudioConfig(add_lamps=True, add_roboports=True)
    twice, once = with_extras(add_lamps(v), cfg), with_extras(v, cfg)
    assert (twice.power_mw, twice.occupied_tiles) == (once.power_mw, once.occupied_tiles)


def test_a_row_with_poles_in_its_way_out_makes_no_more_than_a_lane() -> None:
    cfg = StudioConfig(
        target_recipe="copper-cable", target_items_per_sec=12.0, pole_type="medium-electric-pole", belt_tier="transport-belt",
        inserter_tier="fast-inserter", module_preset=ModulePreset.NONE, beacon_strategy=BeaconStrategy.NONE)
    stage = solve_production_dag(cfg).stages[-1]
    row = synthesize_stage_row(stage, cfg, beacon_mode="none")
    assert row is not None and row.actual_per_sec <= 7.5 * stage.parallel_rows


def test_plants_of_a_fluid_get_their_modules() -> None:
    cfg = StudioConfig(target_recipe="sulfuric-acid", target_items_per_sec=30, module_preset=ModulePreset.NAUVIS_TIER1)
    piece = fluid_pieces.fluid_pieces(solve_production_dag(cfg).stages, cfg)[0]
    assert all(e.modules for e in piece.entities if e.role == "primary")


def test_squeezing_keeps_a_pump_at_its_pole() -> None:
    thing = own.OwnEntity
    es = [
        thing(name="small-electric-pole", x=5, y=0, role="pole"), thing(name="pump", x=5, y=1, width=2, height=1, direction=Direction21.EAST, role="pump", source=1),
        thing(name="stone-wall", x=0, y=5, role="scenery", port="in"), thing(name="stone-wall", x=19, y=5, role="scenery", port="in"),
    ]
    for seed in range(1, 12):
        after = {e.name: e.x for e in compact._entities(own._Pinned(compact._nodes(es), False).squeeze(1.0, seed=seed, shake=True))}
        assert -4 < after["pump"] - after["small-electric-pole"] < 3


def test_the_helper_tells_a_foreign_program_from_its_own(monkeypatch: pytest.MonkeyPatch) -> None:
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen()

    def answer() -> None:
        c, _ = server.accept()
        c.recv(1000)
        c.sendall(b"HELLO, no HTTP here\r\n")
        c.close()

    threading.Thread(target=answer, daemon=True).start()
    monkeypatch.setattr(helper, "PORT", server.getsockname()[1])
    assert helper._ours() is None
    server.close()


@pytest.mark.parametrize("pole", ["medium-electric-pole", "small-electric-pole"])
def test_a_strip_of_two_rows_finds_room_for_its_poles(pole: str) -> None:
    names = ["active-provider-chest", "pumpjack", "offshore-pump", "electric-mining-drill", "assembling-machine-1", "storage-chest", "tank"]
    out = mall.build(mall.MallRequest(products=[mall.MallProduct(recipe=n) for n in names], layout="strip", pole=pole, rows=2))
    assert out["ok"] and not out["problems"]


def test_a_part_the_player_wants_in_a_chest_is_not_made() -> None:
    names = ["iron-chest", "medium-electric-pole", "big-electric-pole", "rail", "train-stop", "programmable-speaker"]
    others = dict.fromkeys(["iron-plate", "steel-plate", "copper-plate", "stone", "electronic-circuit", "stone-brick"], "belt")
    req = mall.MallRequest(products=[mall.MallProduct(recipe=n) for n in names], sources={"iron-stick": "chest", "copper-cable": "made", **others})
    assert mall_blocks._outer_parts(req, mall_blocks.sources(req)) == []
    free = req.model_copy(update={"sources": {k: v for k, v in req.sources.items() if k != "iron-stick"}})
    assert mall_blocks._outer_parts(free, {**mall_blocks.sources(req)}) == ["iron-stick"]


@pytest.mark.parametrize("first", [False, True])
def test_a_switch_that_is_off_stays_off_wherever_it_is_written(first: bool) -> None:
    bp = dict(own.read(gears()).bp)
    switch = {"entity_number": 30, "name": "power-switch", "position": {"x": 8, "y": 2}, "switch_state": False}
    bp["entities"] = [switch, *bp["entities"]] if first else [*bp["entities"], switch]
    bp["wires"] = [[14, 1, 15, 1], [13, 5, 16, 5], [13, 5, 30, 5], [30, 6, 17, 5]]
    o = own.read(encode({"blueprint": bp}))
    assert len(own.powered(o, o.entities)) < len(o.entities)


def test_a_big_factory_that_measured_early_is_measured_again(monkeypatch: pytest.MonkeyPatch) -> None:
    machines = [PlacedEntity(name="assembling-machine-3", x=3 * k, y=0, width=3, height=3, recipe="iron-gear-wheel") for k in range(30)]
    v = BlueprintVariant(
        variant_id="v", path_name="t", path_tagline="t", strategy_tag="t", tile_width=90, tile_height=3, power_mw=1.0, beacons_avg=0.0,
        max_belt_load_pct=50.0, entities=machines, items_per_sec=10.0, occupied_tiles=270)
    runs: list[bool] = []

    def once(variants: Any, *args: Any) -> dict[str, Any]:
        runs.append(True)
        return {"ok": True, "elapsed_sec": 1.0, "results": [{"variant_id": "v", "real_items_per_sec": 5.0 * len(runs), "warm_ticks": 30_000 if len(runs) == 1 else None}]}

    monkeypatch.setattr(oracle, "_verify_once", once)
    found = oracle.verify_variants_in_factorio([v], StudioConfig(target_recipe="iron-gear-wheel", target_items_per_sec=10.0))
    assert len(runs) == 2 and found["results"][0]["real_items_per_sec"] == 10.0


def test_an_arm_with_a_filter_passes_only_that_to_the_belt_behind_it() -> None:
    from bp_studio import own, own_machines
    from bp_studio.models import Direction21

    n, e = Direction21(0), Direction21(4)

    def thing(name: str, x: int, y: int, d: Direction21 = n, w: int = 1, h: int = 1) -> own.OwnEntity:
        return own.OwnEntity(name=name, x=x, y=y, width=w, height=h, direction=d)

    es = [thing("recycler", 0, 1, w=2, h=4), *[thing("transport-belt", x, 0, e) for x in range(3)], thing("inserter", 2, 1),
          *[thing("transport-belt", x, 2, e) for x in (2, 3, 4)], thing("inserter", 4, 3), thing("recycler", 4, 4, Direction21(8), w=2, h=4)]
    raw: list[dict] = [{"name": x.name} for x in es]
    raw[4]["filters"] = [{"index": 1, "name": "iron-gear-wheel"}]
    nxt, _ = own._chain(es)
    assert own_machines.assign(raw, es, nxt, []) == ({0: "scrap-recycling", 9: "iron-gear-wheel-recycling"}, True, "")


def test_helpers_have_an_arm_at_a_very_small_rate() -> None:
    from bp_studio.models import ModulePreset, StudioConfig, SupplyChoices
    from bp_studio.module_search import whole_patterns

    cfg = StudioConfig(target_recipe="chemical-science-pack", target_items_per_sec=0.02,
                       supply=SupplyChoices(external_items=["advanced-circuit"]), module_preset=ModulePreset.NONE)
    assert whole_patterns(cfg)


def test_the_ranking_counts_the_productivity_built_into_a_machine() -> None:
    from bp_studio import ranking
    from bp_studio.rivals import encode

    bp = {"item": "blueprint", "version": 562949955518464, "entities": [
        {"entity_number": 1, "name": "electromagnetic-plant", "position": {"x": 2, "y": 2}, "recipe": "electronic-circuit"}]}
    person = {"category": "plain", "product": "electronic-circuit", "bp": encode({"blueprint": bp})}
    assert abs(ranking.nominal(person) - 6.0) < 1e-6


def test_belt_loads_that_never_fit_are_given_up() -> None:
    from bp_studio.rival_measure import lane_choices

    feeds = [{"x": k, "y": 0, "want": ["a:3", "b:2", "c:1"] if k == 0 else ["d:3", "e:2", "f:1"], "lanes": ["a", "b"]} for k in range(9)]
    assert lane_choices(feeds) == []


def test_a_row_of_boilers_is_no_longer_than_asked() -> None:
    from bp_studio.power_plants import PlantError, build_plant, steam_block_mw

    free, short = build_plant("steam", 100), build_plant("steam", 100, row=8)
    assert short.counts["boiler"] == free.counts["boiler"] and short.copies > free.copies and short.variant.tile_width < free.variant.tile_width
    assert max(p["per_sec"] for p in short.ports if p["name"] == "coal") <= 7.2 + 1e-9  # 16 boilers at full load
    # no wish makes a row longer than its belt feeds
    assert steam_block_mw("coal", "transport-belt", 90) == steam_block_mw("coal", "transport-belt") == 54
    try:
        build_plant("steam", 100, row=1)
    except PlantError:
        pass
    else:
        raise AssertionError("one boiler is no row")


def test_a_solver_out_of_time_gets_a_second_try() -> None:
    from types import SimpleNamespace

    from ortools.sat.python import cp_model

    from bp_studio.patterns import _solved

    tried: list[float] = []
    s = SimpleNamespace(parameters=SimpleNamespace(max_time_in_seconds=1.0))
    s.solve = lambda m: (tried.append(s.parameters.max_time_in_seconds), cp_model.UNKNOWN if len(tried) == 1 else cp_model.OPTIMAL)[1]
    assert _solved(s, None) and tried == [1.0, 8.0]
    s.solve = lambda m: (tried.append(0.0), cp_model.INFEASIBLE)[1]
    assert not _solved(s, None) and len(tried) == 3  # a real "no" is not asked twice


def test_groups_of_poles_are_joined_around_a_corner() -> None:
    """Pole by pole towards the other group ended in a blind alley, and a refinery with small poles was not offered, once in a while."""
    from bp_studio.poles import pole_way

    blind = [(x, 0) for x in range(1, 6)]  # comes close to the goal, but a wall ends it
    around = [(0, y) for y in range(1, 8)] + [(x, 7) for x in range(1, 13)] + [(12, y) for y in range(1, 7)]
    way = pole_way(blind + around, [(0, 0)], lambda t: math.dist(t, (12, 0)) <= 2, wire=2)
    assert way and all(math.dist(a, b) <= 2 for a, b in zip([(0, 0), *way], way))
    assert math.dist(way[-1], (12, 0)) <= 2
    assert pole_way(blind, [(0, 0)], lambda t: t == (12, 0), wire=2) == []
