"""Faults found by the review of 4.6.1 (docs/przeglad-antigravity/raport.md). Every one of them has a test here."""

from __future__ import annotations

import time
import warnings

from draftsman.blueprintable import Blueprint
import pytest
from test_modules import _module

from bp_studio import joining, sessions
from bp_studio.assemble import Assembler, CellLayout, narrow_inputs
from bp_studio.bus import _build, _taken, along_bus, narrow_entries, ways_along_bus
from bp_studio.catalog import RESEARCH, inserter_speed, research_of
from bp_studio.cells import _connectable, has_ports
from bp_studio.exporter import export_blueprint_string
from bp_studio.models import BlueprintVariant, Direction21, PlacedEntity, StudioConfig, SupplyChoices
from bp_studio.oracle import _build_control_lua, _detect_io_ports, _from_the_left, verify_variants_in_factorio
from bp_studio.pieces import make_piece
from bp_studio.planner import choose_inserter, solve_production_dag

E, N, S, W = Direction21.EAST, Direction21.NORTH, Direction21.SOUTH, Direction21.WEST
RED = "fast-transport-belt"
GEARS = StudioConfig(
    target_recipe="iron-gear-wheel", target_items_per_sec=2.5, belt_tier=RED, inserter_tier="bulk-inserter", supply=SupplyChoices(planet_preset="direct_only")
)


def belt(x: int, y: int, way: Direction21, role: str = "in_belt") -> PlacedEntity:
    return PlacedEntity(name=RED, x=x, y=y, direction=way, role=role)


def panel(x: int, y: int, item: str, flow: float | None = None, kind: str = "item") -> PlacedEntity:
    return PlacedEntity(name="display-panel", x=x, y=y, role="signpost", icon_name=item, icon_type=kind, flow_per_sec=flow)  # type: ignore[arg-type]


def gears(side: bool) -> BlueprintVariant:
    """One machine that needs 5 plates per second. `side`: its belt runs into a tunnel from the side, so only one lane passes."""
    if side:
        way = [
            belt(0, 1, E), belt(1, 1, E), PlacedEntity(name="fast-underground-belt", x=2, y=1, direction=S, role="in_belt", io_type="input"),
            PlacedEntity(name="fast-underground-belt", x=2, y=3, direction=S, role="in_belt", io_type="output"),
        ]
    else:
        way = [belt(0, 1, E), belt(1, 1, E), belt(2, 1, S), belt(2, 2, S), belt(2, 3, S)]
    things = [
        *way, *(belt(x, 4, E) for x in range(2, 5)), panel(0, 0, "iron-plate"), panel(6, 9, "iron-gear-wheel"),
        PlacedEntity(name="bulk-inserter", x=4, y=5, direction=N, role="inserter"), PlacedEntity(name="bulk-inserter", x=4, y=9, direction=N, role="inserter"),
        PlacedEntity(name="assembling-machine-3", x=3, y=6, width=3, height=3, recipe="iron-gear-wheel", role="primary"),
        PlacedEntity(name="medium-electric-pole", x=6, y=7, role="pole"), *(belt(x, 10, E, "out_belt") for x in range(4, 7)),
    ]
    return BlueprintVariant(
        variant_id=f"gears{side}", path_name="", path_tagline="", strategy_tag="a|cells|b", entities=things, tile_width=7, tile_height=11, occupied_tiles=40,
        items_per_sec=2.5, power_mw=0.4, beacons_avg=0, max_belt_load_pct=17, raw_inputs_per_sec={"iron-plate": 5.0},
    )


def entries(v: BlueprintVariant, cfg: StudioConfig, item: str) -> int:
    return sum(p["name"] == item for p in _detect_io_ports(v, cfg)[0])


# 1
def test_exported_pumps_keep_their_direction() -> None:
    cfg, module = _module()
    v = along_bus(module, 60, cfg)
    assert v is not None
    with warnings.catch_warnings():
        warnings.simplefilter("error")  # a pump that lies on its pole is a warning of Draftsman
        text = export_blueprint_string(v, cfg)
    pumps = [e for e in Blueprint.from_string(text).entities if e.name == "pump"]
    assert pumps and all(p.direction.value == E.value for p in pumps)


# 2
def test_modules_that_use_one_lane_do_not_share_more_than_half_a_belt() -> None:
    assert narrow_entries(gears(False), GEARS) == set()
    assert narrow_entries(gears(True), GEARS) == {(0, 1)}
    wide, narrow = along_bus(gears(False), 4, GEARS), along_bus(gears(True), 4, GEARS)  # 20/s: a whole red belt carries 30, a lane 15
    assert wide and narrow
    assert entries(wide, GEARS, "iron-plate") == 1 and entries(narrow, GEARS, "iron-plate") == 2
    rep = verify_variants_in_factorio([narrow], GEARS.model_copy(update={"target_items_per_sec": 10.0}), measure_ticks=7200)
    assert rep["results"][0]["real_items_per_sec"] >= 9.7


def test_free_modules_know_about_lanes_too() -> None:
    v = gears(True)
    cell = CellLayout("iron-gear-wheel", 4, make_piece(v, GEARS), 2.5, {"iron-plate": 5.0}, 2.5)
    assert sum("iron-plate" in n.name for n in Assembler([cell], GEARS).nets) == 1
    cell.narrow = narrow_inputs(cell.piece)
    assert sum("iron-plate" in n.name for n in Assembler([cell], GEARS).nets) == 2


# 3
def test_a_cell_without_an_exit_is_refused() -> None:
    v = gears(False)
    dag = solve_production_dag(GEARS)
    assert has_ports(v, GEARS, dag)
    closed = v.model_copy(update={"entities": [e for e in v.entities if e.role != "out_belt" and (e.x, e.y) != (6, 9)]})
    assert not has_ports(closed, GEARS, dag)
    assert not _connectable(closed, GEARS, dag, 2)


# 5
def test_a_product_that_cannot_leave_is_no_production() -> None:
    """The last belt leads past the exit: machines work until it is full, and the test has to see that nothing comes out."""
    v = gears(False)
    blind = v.model_copy(update={"variant_id": "blind", "entities": [e.model_copy(update={"direction": S}) if (e.x, e.y) == (6, 10) else e for e in v.entities]})
    rep = verify_variants_in_factorio([v, blind], GEARS, measure_ticks=3600, warmup=600)
    good, bad = (next(r for r in rep["results"] if r["variant_id"] == n)["real_items_per_sec"] for n in (v.variant_id, "blind"))
    assert good >= 2.4 and bad < 2.4


def test_a_byproduct_without_exit_stops_the_factory() -> None:
    from bp_studio.oracle import _delivered_rate

    v = gears(False).model_copy(update={"byproducts_per_sec": {"stone": 4.0}})
    made = {"real_items_per_sec": 2.5, "delivered": {"iron-gear-wheel": 150, "stone": 0}}
    assert _delivered_rate(made, v, "iron-gear-wheel", 60.0) == (0.0, ["stone"])
    assert _delivered_rate({**made, "delivered": {"iron-gear-wheel": 150, "stone": 240}}, v, "iron-gear-wheel", 60.0) == (2.5, [])
    assert _delivered_rate({**made, "delivered": {"iron-gear-wheel": 60, "stone": 240}}, v, "iron-gear-wheel", 60.0)[0] == 1.0


# 6
def test_entries_in_the_corner() -> None:
    def west(e: PlacedEntity, x: int = 0, y: int = 0) -> bool:
        return _from_the_left(gears(False).model_copy(update={"entities": [e]}), {"x": x, "y": y})

    assert west(PlacedEntity(name="pipe-to-ground", x=0, y=0, direction=W, role="pipe"))
    assert west(belt(0, 0, E)) and not west(belt(0, 0, S))
    assert west(belt(0, 3, E), 0, 3) and not west(belt(4, 0, S), 4, 0)
    v = gears(False)  # the same module without its free top row: its entry is in the corner, marked on the belt itself
    up = [e.model_copy(update={"y": e.y - 1, **({"icon_name": "iron-plate"} if (e.x, e.y) == (0, 1) else {})}) for e in v.entities if e.y > 0]
    corner = v.model_copy(update={"variant_id": "corner", "entities": up, "tile_height": 10})
    rep = verify_variants_in_factorio([corner], GEARS, measure_ticks=3600)
    assert rep["results"][0]["real_items_per_sec"] >= 2.4


# 7
def test_several_lines_of_one_product_lie_next_to_each_other() -> None:
    v = gears(False).model_copy(update={"items_per_sec": 6.0, "raw_inputs_per_sec": {"iron-plate": 12.0}})  # a lane of 15 takes two modules
    for sides in (1, 2):
        wide, tight = _build(v, 8, GEARS, sides), _build(v, 8, GEARS, sides, tight=True)
        assert len(_detect_io_ports(wide, GEARS)[1]) == len(_detect_io_ports(tight, GEARS)[1]) > 1
        assert tight.area < wide.area
    ways = ways_along_bus(v, 8, GEARS)
    assert len(ways) == 4 and ways == sorted(ways, key=lambda b: b.area)


# 8 and 12
def test_inserters_are_as_fast_as_the_game_stage_allows() -> None:
    late = StudioConfig(target_recipe="iron-gear-wheel", target_items_per_sec=1.0)
    early = late.model_copy(update={"belt_tier": "transport-belt", "inserter_tier": "fast-inserter"})
    assert research_of(late) is RESEARCH["space"] and research_of(early) is RESEARCH["early"] and research_of(GEARS) is RESEARCH["green"]
    assert research_of(GEARS.model_copy(update={"belt_tier": "express-transport-belt"})) is RESEARCH["blue"]
    assert inserter_speed("long-handed-inserter", late) > 3 and inserter_speed("long-handed-inserter", early) < 1.3
    assert choose_inserter(5.0, late)[:2] == ("fast-inserter", 1) and choose_inserter(5.0, early)[:2] == ("fast-inserter", 2)
    assert "belt_stack_size_bonus = 3" in _build_control_lua(1, 1, research_of(late))
    assert "inserter_stack_size_bonus = 0" in _build_control_lua(1, 1, research_of(early))


# 11
def test_free_placing_gets_the_share_of_one_module(monkeypatch: pytest.MonkeyPatch) -> None:
    cfg, module = _module()
    goals: list[float] = []

    def arrange(_: object, __: object, one: StudioConfig, *___: object, **____: object) -> None:
        goals.append(one.target_items_per_sec)

    monkeypatch.setattr(joining, "arrange", arrange)
    monkeypatch.setattr(joining, "ways_along_bus", lambda *_: [])
    sim = sessions.ContinuousSimJob("t", sessions.SimRequest(config=cfg.model_copy(update={"target_items_per_sec": 12.0})))
    sim.copies = 4  # planned; Factorio showed that three are enough
    sessions.StudioSessionManager()._share_inputs(sim, module, 3, module)
    assert goals and set(goals) == {4.0}


# 17
def test_two_entries_of_one_item_keep_their_own_amounts() -> None:
    v = gears(False)
    into = [{"x": 0, "y": 1, "name": "iron-plate", "flow": 50.0}, {"x": 0, "y": 3, "name": "iron-plate", "flow": 6.0}]
    v = v.model_copy(update={"raw_inputs_per_sec": {"iron-plate": 56.0}})
    assert [round(_taken(v, into, i), 3) for i in (0, 1)] == [50.0, 6.0]
    assert _taken(v, [{**p, "flow": 0.0} for p in into], 0) == 28.0


# idea 10
def test_only_big_cells_try_beacons_on_both_sides() -> None:
    from bp_studio.cells import TWO_SIDED_FROM, CellSearch
    from bp_studio.models import BeaconStrategy

    def tried(rate: float) -> set[BeaconStrategy]:
        cfg = GEARS.model_copy(update={"target_items_per_sec": rate})
        search = CellSearch(cfg, lay_out=lambda *_: [], measure=lambda *_: 0.0)
        seen: set[BeaconStrategy] = set()
        search._plan = lambda spec: seen.add(spec.beacons)  # type: ignore[method-assign, assignment, return-value]
        search._best_cell(search.target, frozenset())
        assert (search.stages[search.target].machine_count >= TWO_SIDED_FROM) == (BeaconStrategy.SANDWICH in seen)
        return seen

    assert BeaconStrategy.SANDWICH in tried(80.0) and BeaconStrategy.SANDWICH not in tried(5.0)


# 17, number 4
@pytest.mark.parametrize("smaller", ["parts", "modules"])
def test_a_factory_from_parts_is_compared_with_modules(monkeypatch: pytest.MonkeyPatch, smaller: str) -> None:
    from bp_studio.scoring import score_variant

    cfg = GEARS.model_copy(update={"target_items_per_sec": 60.0})

    def made(name: str, big: bool) -> BlueprintVariant:
        v = gears(False).model_copy(update={"variant_id": name, "tile_width": 60 if big else 30, "tile_height": 40, "items_per_sec": 60.0, "real_items_per_sec": 60.0})
        score_variant(v, "optimize_space", 60.0)
        return v

    def parts(self: object, sim: sessions.ContinuousSimJob, _: StudioConfig, late: bool = False, shown: object = None) -> bool:
        sim.from_parts = made("parts", smaller == "modules")
        return False

    def cells(self: object, sim: sessions.ContinuousSimJob, _: StudioConfig, best_map: dict[str, BlueprintVariant], __: object) -> bool:
        best_map["cells"] = made("modules", smaller == "parts")
        with sim.lock:
            sessions.StudioSessionManager._record(sim, best_map, True, 0.0)
        return True

    monkeypatch.setattr(sessions.StudioSessionManager, "_run_sections", parts)
    monkeypatch.setattr(sessions.StudioSessionManager, "_run_cells", cells)
    monkeypatch.setattr(sessions.StudioSessionManager, "_run_long_rows", lambda *_: None)
    monkeypatch.setattr(sessions, "whole_patterns", lambda _: [])  # only the two being compared
    sim = sessions.ContinuousSimJob("parts", sessions.SimRequest(config=cfg, save_result=False, warm_start=False, auto_verify_oracle=False, max_time_sec=300))
    sessions.StudioSessionManager()._run_continuous_sim(sim)
    assert not sim.error and [v.variant_id for v in sim.variants][0] == smaller and len(sim.variants) == 2


@pytest.mark.parametrize("fails", ["nothing", "rows", "puzzle"])
def test_long_rows_are_made_beside_the_puzzle(monkeypatch: pytest.MonkeyPatch, fails: str) -> None:
    """Both begin at once with half of the threads each, and what goes wrong in one does not hold up the other."""
    import threading
    from bp_studio.scoring import score_variant

    cfg = GEARS.model_copy(update={"target_items_per_sec": 60.0, "cpu_workers": 6})
    both, threads = threading.Barrier(2, timeout=20), {}

    def made(name: str, width: int) -> BlueprintVariant:
        v = gears(False).model_copy(update={"variant_id": name, "tile_width": width, "tile_height": 40, "items_per_sec": 60.0, "real_items_per_sec": 60.0})
        score_variant(v, "optimize_space", 60.0)
        return v

    def cells(self: object, sim: sessions.ContinuousSimJob, one: StudioConfig, best_map: dict[str, BlueprintVariant], __: object) -> bool:
        both.wait()
        threads["cells"] = (one.cpu_workers, sim.own_workers)
        if fails == "puzzle":
            raise RuntimeError("no puzzle")
        best_map["cells"] = made("modules", 60)
        with sim.lock:
            sessions.StudioSessionManager._record(sim, best_map, True, 0.0)
        return True

    def rows(self: object, sim: sessions.ContinuousSimJob, whole: StudioConfig, best_map: dict[str, BlueprintVariant], beside: threading.Event) -> None:
        threads["rows"] = whole.cpu_workers
        both.wait()
        if fails == "rows":
            raise RuntimeError("no rows")
        if fails == "puzzle":
            assert beside.wait(20)
            return
        time.sleep(0.3)
        best_map["long_rows"] = made("rows", 30)

    monkeypatch.setattr(sessions.StudioSessionManager, "_run_cells", cells)
    monkeypatch.setattr(sessions.StudioSessionManager, "_run_long_rows", rows)
    monkeypatch.setattr(sessions, "whole_patterns", lambda _: [])
    monkeypatch.setattr(sessions, "oracle_available", lambda: True)
    monkeypatch.setattr(sessions, "vlsi_engine_available", lambda: False)  # no block: only the two are compared
    monkeypatch.setattr(sessions, "choose_copies", lambda *_: 2)
    monkeypatch.setattr(sessions.judge, "alone", lambda: False)
    sim = sessions.ContinuousSimJob("both", sessions.SimRequest(config=cfg, save_result=False, warm_start=False, auto_verify_oracle=False, max_time_sec=60))
    sessions.StudioSessionManager()._run_continuous_sim(sim)
    assert threads.get("rows") == 3, (sim.error, sim.copies, sim.event_log)
    assert threads["cells"][0] == 3 and sim.lent_workers == 0
    state = {x["name"]: x for x in sim.step_report()}["rows"]
    assert state["state"] == "done" and (fails != "nothing" or 0.2 <= state["seconds"] < 5)
    if fails == "puzzle":
        assert sim.error == "no puzzle"
    else:
        assert not sim.error and [v.variant_id for v in sim.variants] == (["modules"] if fails == "rows" else ["rows", "modules"]), sim.event_log
