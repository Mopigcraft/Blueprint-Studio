"""The pole the player picks is the pole in the blueprint; what was measured is what a factory says it makes."""

from types import SimpleNamespace

import pytest

from bp_studio import judge
from bp_studio.assemble import Assembler, CellLayout, Unbuildable, _link_poles
from bp_studio.bus import link_poles
from bp_studio.exporter import panel_texts, to_draftsman_blueprint
from bp_studio.fluid_pieces import fluid_pieces
from bp_studio.layout import synthesize_stage_row
from bp_studio.models import BlueprintVariant, PlacedEntity, StudioConfig
from bp_studio.patterns import pattern_pieces
from bp_studio.planner import solve_production_dag
from bp_studio.scoring import score_variant
from bp_studio.search_state import ContinuousSimJob, SimRequest
from bp_studio.sessions import StudioSessionManager, settle
from bp_studio.vlsi_bridge import run_rust_vlsi, vlsi_engine_available

SMALL, MEDIUM = "small-electric-pole", "medium-electric-pole"


def _cfg(pole: str, recipe: str = "electronic-circuit", rate: float = 1.0) -> StudioConfig:
    early = {"assembling": "assembling-machine-2", "electronics": "assembling-machine-2", "metallurgy": "assembling-machine-2"}
    return StudioConfig(target_recipe=recipe, target_items_per_sec=rate, pole_type=pole, module_preset="none", machines=early,
                        belt_tier="transport-belt", inserter_tier="fast-inserter")


def _poles(entities: list[PlacedEntity]) -> set[str]:
    return {e.name for e in entities if e.role == "pole"}


def _variant(name: str, pole: str = MEDIUM, x: int = 0, real: float | None = None) -> BlueprintVariant:
    machine = PlacedEntity(name="assembling-machine-2", x=x, y=0, width=3, height=3, recipe="iron-gear-wheel", role="primary")
    entities = [machine, PlacedEntity(name=pole, x=x + 3, y=1, role="pole"),
                PlacedEntity(name="display-panel", x=x + 4, y=1, role="signpost", icon_name="iron-gear-wheel", flow_per_sec=5.0)]
    return BlueprintVariant(variant_id=name, path_name="p", path_tagline="", strategy_tag="t|rows", entities=entities, tile_width=x + 5,
                            tile_height=3, occupied_tiles=11, items_per_sec=5.0, real_items_per_sec=real, power_mw=0.1, beacons_avg=0.0,
                            max_belt_load_pct=0.0)


def test_rows_people_build_stand_on_the_chosen_pole() -> None:
    cfg = _cfg(SMALL)
    pieces = pattern_pieces(solve_production_dag(cfg).stages, cfg)
    assert pieces
    for p in pieces:
        assert _poles(p.entities) == {SMALL}
        assert judge.powered(SimpleNamespace(entities=p.entities))
    # Substations do not fit into the gaps of these rows: they drop out instead of taking another pole
    cfg = _cfg("substation")
    assert not pattern_pieces(solve_production_dag(cfg).stages, cfg)


def test_plant_and_row_pieces_stand_on_the_chosen_pole() -> None:
    cfg = _cfg(SMALL, "plastic-bar", 1.0)
    for p in fluid_pieces(solve_production_dag(cfg).stages, cfg):
        assert _poles(p.entities) == {SMALL} and judge.powered(SimpleNamespace(entities=p.entities))
    cfg = _cfg(SMALL, "iron-gear-wheel", 10.0)
    row = synthesize_stage_row(solve_production_dag(cfg).stages[0], cfg, use_cpsat=False)
    assert row is not None and _poles(row.entities) == {SMALL}


@pytest.mark.parametrize("join", [_link_poles, link_poles])
def test_small_poles_are_joined_with_small_poles(join) -> None:  # type: ignore[no-untyped-def]
    entities = [PlacedEntity(name=SMALL, x=x, y=1, role="pole") for x in (1, 18)]
    assert join(entities, 20, 4)
    assert _poles(entities) == {SMALL} and len(entities) > 2


@pytest.mark.parametrize("join", [_link_poles, link_poles])
def test_substations_are_joined_with_substations(join) -> None:  # type: ignore[no-untyped-def]
    entities = [PlacedEntity(name="substation", x=x, y=0, width=2, height=2, role="pole") for x in (1, 40)]
    assert join(entities, 44, 4, choice="substation")
    assert _poles(entities) == {"substation"} and all(e.width == 2 for e in entities)


def test_a_piece_on_another_pole_is_not_built_with() -> None:
    cfg = _cfg(MEDIUM)
    dag = solve_production_dag(cfg)
    piece = pattern_pieces(dag.stages, cfg)[0]
    cell = CellLayout("electronic-circuit", 1, piece, 1.0, dag.raw_inputs_per_sec, 1.0, dag.byproducts_per_sec)
    with pytest.raises(Unbuildable):
        Assembler([cell], _cfg(SMALL))


@pytest.mark.skipif(not vlsi_engine_available(), reason="no engine")
@pytest.mark.parametrize("pole", [SMALL, MEDIUM])
def test_the_engine_places_the_chosen_pole_only(pole: str) -> None:
    found, _ = run_rust_vlsi(_cfg(pole), time_limit_ms=1500, workers=2, seed=3)
    assert found
    for v in found:
        assert _poles(v.entities) == {pole} and judge.powered(v)


def test_a_measured_factory_says_what_it_was_measured_at() -> None:
    cfg = _cfg(MEDIUM, "iron-gear-wheel", 5.0)
    planned, measured = _variant("a"), _variant("b", real=3.52)
    assert list(panel_texts(planned).values()) == ["5.0/s planned"]
    assert list(panel_texts(measured).values()) == ["3.5/s"]
    bp = to_draftsman_blueprint(measured, cfg)
    assert "3.5/s]" in bp.label and "3.52/s measured in Factorio (planned 5.00/s)" in bp.description
    assert "5.0/s planned]" in to_draftsman_blueprint(planned, cfg).label
    for v in (planned, measured):
        score_variant(v, "optimize_space", 5.0)
    assert measured.score > planned.score and measured.score_breakdown.counted_per_sec == 3.52
    assert next(t for t in measured.score_breakdown.terms if t.key == "shortfall").value > 0.25
    near = _variant("c", real=4.95)  # reaches it: the chance of the measurement does not reorder layouts
    score_variant(near, "optimize_space", 5.0)
    assert near.score == planned.score


def test_the_list_has_every_layout_once_and_the_slow_ones_last() -> None:
    cfg = _cfg(MEDIUM, "iron-gear-wheel", 5.0)
    sim = ContinuousSimJob("s", SimRequest(config=cfg))
    before, again = _variant("before", real=5.0), _variant("again")
    StudioSessionManager._record(sim, {"previous": before, "block": again, "other": _variant("x", x=2)}, True, 0.0)
    assert sorted(v.variant_id for v in sim.variants) == ["before", "x"]
    moved = _variant("moved")
    moved.entities[1].y = 2  # only the pole stands elsewhere
    StudioSessionManager._record(sim, {"previous": before, "block": moved}, True, 0.0)
    assert [v.variant_id for v in sim.variants] == ["before"]
    sim.variants = [_variant("slow", x=1, real=3.52), before, again]
    settle(sim, cfg)
    assert [v.variant_id for v in sim.variants] == ["before", "slow"]


def test_a_layout_on_another_pole_is_not_listed() -> None:
    cfg = _cfg(SMALL, "iron-gear-wheel", 5.0)
    sim = ContinuousSimJob("s", SimRequest(config=cfg))
    StudioSessionManager._record(sim, {"previous": _variant("medium"), "block": _variant("small", pole=SMALL)}, True, 0.0)
    assert [v.variant_id for v in sim.variants] == ["small"]


def test_a_search_with_no_layout_on_the_chosen_pole_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    from bp_studio import sessions

    manager = StudioSessionManager()
    monkeypatch.setattr(sessions, "vlsi_engine_available", lambda: False)
    monkeypatch.setattr(sessions, "whole_patterns", lambda cfg: [])
    monkeypatch.setattr(manager, "_run_cells", lambda *a: False)
    monkeypatch.setattr(manager, "_run_rows", lambda *a, **k: None)
    sim = ContinuousSimJob("s", SimRequest(config=_cfg(SMALL), auto_verify_oracle=False, save_result=False, modules="tower", share_inputs=False))
    manager._run_continuous_sim(sim)
    assert sim.status == "error" and "Small Electric Pole" in sim.error


def test_panels_that_are_switched_off_are_not_in_the_blueprint():
    """A player at the start of the game cannot build display panels yet. The layout keeps them for the game test."""
    from test_modules import _module

    from bp_studio.exporter import to_draftsman_blueprint

    cfg, v = _module()
    assert any(e.name == "display-panel" for e in v.entities)
    off = to_draftsman_blueprint(v, cfg.model_copy(update={"add_io_signposts": False}))
    on = to_draftsman_blueprint(v, cfg)
    assert not [e for e in off.entities if e.name == "display-panel"]
    assert len(off.entities) == sum(e.name != "display-panel" for e in on.entities)

    def wires(bp) -> list:  # type: ignore[no-untyped-def,type-arg]
        return sorted(sorted((str(w[0]().tile_position), str(w[2]().tile_position))) for w in bp.wires)

    assert wires(off) == wires(on)
