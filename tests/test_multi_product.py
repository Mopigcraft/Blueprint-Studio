"""Tests for multi-product production lines (models, planner, scoring, cells/puzzle, exporter, API)."""

from __future__ import annotations

import os
from pathlib import Path

from fastapi.testclient import TestClient
import pytest
from pydantic import ValidationError

from bp_studio import judge
from bp_studio.apart import Apart, feed_each_other, lines_of, smaller_or_apart
from bp_studio.lane_entries import own_entries, shared_entries
from bp_studio.assemble import Assembler, CellLayout, factory_variant
from bp_studio.bus import ways_along_bus
from bp_studio.cells import CellSearch
from bp_studio.module_search import whole_patterns
from bp_studio.search_state import ContinuousSimJob, SimRequest
from bp_studio.sections import Joiner, Section, _piece
from bp_studio.sessions import StudioSessionManager, settle
from bp_studio.exporter import export_blueprint_string, panel_texts, to_draftsman_blueprint
from bp_studio.layout import validate_factory_physical
from bp_studio.models import (
    BeaconStrategy,
    BlueprintVariant,
    MachinePreferences,
    ModulePreset,
    PlacedEntity,
    MoreProduct,
    ProductResult,
    StudioConfig,
    SupplyChoices,
)
from bp_studio.multi import (
    all_reach,
    check_backup_static,
    exits_side_by_side,
    make_product_rates,
    note_products,
    worst_share,
)
from bp_studio.oracle import _detect_io_ports
from bp_studio.planner import inspect_recipe_supply, solve_production_dag
from bp_studio.scoring import score_variant
from bp_studio.server import app


def _mid_cfg(recipe: str, rate: float, more: list[MoreProduct] | None = None) -> StudioConfig:
    return StudioConfig(
        target_recipe=recipe,
        target_items_per_sec=rate,
        more_products=more or [],
        machines=MachinePreferences(
            electronics="assembling-machine-3",
            metallurgy="assembling-machine-3",
            assembling="assembling-machine-3",
        ),
        module_preset=ModulePreset.NONE,
        beacon_strategy=BeaconStrategy.NONE,
        belt_tier="fast-transport-belt",
        inserter_tier="fast-inserter",
        cpu_workers=2,
    )


def test_more_products_defaults_empty() -> None:
    cfg = StudioConfig()
    assert cfg.more_products == []


def test_more_products_accepts_up_to_two_extra() -> None:
    cfg = StudioConfig(
        target_recipe="iron-gear-wheel",
        target_items_per_sec=5.0,
        more_products=[
            MoreProduct(recipe="transport-belt", items_per_sec=3.0),
            {"recipe": "inserter", "items_per_sec": 2.0},  # type: ignore[list-item]
        ],
    )
    assert len(cfg.more_products) == 2
    assert cfg.more_products[0].recipe == "transport-belt"
    assert cfg.more_products[0].items_per_sec == 3.0
    assert cfg.more_products[1].recipe == "inserter"
    assert cfg.more_products[1].items_per_sec == 2.0


def test_more_products_rejects_more_than_two() -> None:
    with pytest.raises(ValidationError):
        StudioConfig(
            target_recipe="iron-gear-wheel",
            target_items_per_sec=5.0,
            more_products=[
                MoreProduct(recipe="transport-belt", items_per_sec=1.0),
                MoreProduct(recipe="inserter", items_per_sec=1.0),
                MoreProduct(recipe="electronic-circuit", items_per_sec=1.0),
            ],
        )


def test_more_products_rejects_duplicate_with_target_or_each_other() -> None:
    with pytest.raises(ValidationError):
        StudioConfig(
            target_recipe="electronic-circuit",
            target_items_per_sec=5.0,
            more_products=[MoreProduct(recipe="electronic-circuit", items_per_sec=2.0)],
        )
    with pytest.raises(ValidationError):
        StudioConfig(
            target_recipe="electronic-circuit",
            target_items_per_sec=5.0,
            more_products=[
                MoreProduct(recipe="advanced-circuit", items_per_sec=2.0),
                MoreProduct(recipe="advanced-circuit", items_per_sec=1.0),
            ],
        )


def test_more_products_rate_bounds() -> None:
    with pytest.raises(ValidationError):
        MoreProduct(recipe="advanced-circuit", items_per_sec=0.0)
    with pytest.raises(ValidationError):
        MoreProduct(recipe="advanced-circuit", items_per_sec=-1.0)
    with pytest.raises(ValidationError):
        MoreProduct(recipe="advanced-circuit", items_per_sec=241.0)
    ok = MoreProduct(recipe="advanced-circuit", items_per_sec=240.0)
    assert ok.items_per_sec == 240.0


def test_variant_products_defaults_empty_and_roundtrips() -> None:
    base = dict(
        variant_id="v1",
        path_name="p",
        path_tagline="t",
        strategy_tag="auto|cells|med|s4",
        entities=[],
        tile_width=10,
        tile_height=10,
        occupied_tiles=20,
        items_per_sec=5.0,
        power_mw=1.0,
        beacons_avg=0.0,
        max_belt_load_pct=50.0,
    )
    single = BlueprintVariant(**base)
    assert single.products == []

    multi = BlueprintVariant(
        **base,
        products=[
            ProductResult(recipe="electronic-circuit", item="electronic-circuit", planned=5.0, measured=5.0, simulated=None),
            ProductResult(recipe="advanced-circuit", item="advanced-circuit", planned=2.0, measured=2.0, simulated=None),
        ],
    )
    dumped = multi.model_dump()
    assert dumped["products"] == [
        {"recipe": "electronic-circuit", "item": "electronic-circuit", "planned": 5.0, "measured": 5.0, "simulated": None},
        {"recipe": "advanced-circuit", "item": "advanced-circuit", "planned": 2.0, "measured": 2.0, "simulated": None},
    ]
    assert BlueprintVariant.model_validate(dumped).products == multi.products


# ---- Multi-root planner tests ----


def test_planner_shared_intermediate_two_science_packs() -> None:
    cfg_red = _mid_cfg("automation-science-pack", 2.0)
    cfg_grn = _mid_cfg("logistic-science-pack", 2.0)
    cfg_both = _mid_cfg("automation-science-pack", 2.0, [MoreProduct(recipe="logistic-science-pack", items_per_sec=2.0)])

    d_red = solve_production_dag(cfg_red)
    d_grn = solve_production_dag(cfg_grn)
    d_both = solve_production_dag(cfg_both)

    # iron-gear-wheel appears ONCE with summed demand of both science packs
    gears = [s for s in d_both.stages if s.item_name == "iron-gear-wheel"]
    assert len(gears) == 1
    red_g = next(s.required_per_sec for s in d_red.stages if s.item_name == "iron-gear-wheel")
    grn_g = next(s.required_per_sec for s in d_grn.stages if s.item_name == "iron-gear-wheel")
    assert gears[0].required_per_sec == pytest.approx(red_g + grn_g, rel=1e-4)

    # Raw inputs equal exact sum of separate factories
    for raw_item in ("iron-plate", "copper-plate"):
        expected = d_red.raw_inputs_per_sec.get(raw_item, 0.0) + d_grn.raw_inputs_per_sec.get(raw_item, 0.0)
        assert d_both.raw_inputs_per_sec[raw_item] == pytest.approx(expected, rel=1e-3)
    assert d_both.targets == {"automation-science-pack": 2.0, "logistic-science-pack": 2.0}


def test_planner_root_also_ingredient_both_orders_agree() -> None:
    cfg_ec_ac = _mid_cfg("electronic-circuit", 10.0, [MoreProduct(recipe="advanced-circuit", items_per_sec=2.0)])
    cfg_ac_ec = _mid_cfg("advanced-circuit", 2.0, [MoreProduct(recipe="electronic-circuit", items_per_sec=10.0)])

    d1 = solve_production_dag(cfg_ec_ac)
    d2 = solve_production_dag(cfg_ac_ec)

    # electronic-circuit is made ONCE at 10.0 (exit) + 4.0 (for 2/s advanced-circuit) = 14.0/s
    s1 = {s.item_name: s.required_per_sec for s in d1.stages}
    s2 = {s.item_name: s.required_per_sec for s in d2.stages}
    assert s1["advanced-circuit"] == pytest.approx(2.0)
    assert s1["electronic-circuit"] == pytest.approx(14.0)
    assert s1["copper-cable"] == pytest.approx(14.0 * 3.0 + 2.0 * 4.0)  # 42 + 8 = 50/s
    assert s1 == pytest.approx(s2)
    assert d1.raw_inputs_per_sec == pytest.approx(d2.raw_inputs_per_sec)


def test_planner_triple_gears_belt_inserter() -> None:
    cfg = _mid_cfg(
        "iron-gear-wheel",
        5.0,
        [
            MoreProduct(recipe="transport-belt", items_per_sec=3.0),
            MoreProduct(recipe="inserter", items_per_sec=2.0),
        ],
    )
    d = solve_production_dag(cfg)
    by_item = {s.item_name: s for s in d.stages}
    # transport-belt makes 2 belts per 1 gear -> 3 belts/s needs 1.5 gears/s
    # inserter makes 1 per 1 gear -> 2 inserters/s needs 2.0 gears/s
    # plus 5.0/s external gear exit -> 8.5/s total gears!
    assert by_item["iron-gear-wheel"].required_per_sec == pytest.approx(8.5)
    assert by_item["electronic-circuit"].required_per_sec == pytest.approx(2.0)
    assert by_item["copper-cable"].required_per_sec == pytest.approx(6.0)
    # Iron: 8.5*2 (gears) + 1.5 (belt) + 2.0 (inserter) + 2.0 (ec) = 22.5/s
    assert d.raw_inputs_per_sec["iron-plate"] == pytest.approx(22.5)
    assert d.raw_inputs_per_sec["copper-plate"] == pytest.approx(3.0)


def test_planner_refuses_incompatible_combinations() -> None:
    # Same output item from two recipes
    with pytest.raises(ValueError, match="same|both make"):
        solve_production_dag(
            StudioConfig(
                target_recipe="iron-plate",
                target_items_per_sec=5.0,
                more_products=[MoreProduct(recipe="casting-iron", items_per_sec=5.0)],
            )
        )
    # Perishable product combined with another
    with pytest.raises(ValueError, match="cannot be combined|spoils|Perishable"):
        solve_production_dag(
            StudioConfig(
                target_recipe="electronic-circuit",
                target_items_per_sec=5.0,
                more_products=[MoreProduct(recipe="agricultural-science-pack", items_per_sec=1.0)],
            )
        )
    # Self-feeding loop combined with another
    with pytest.raises(ValueError, match="feeds itself|cannot be combined"):
        solve_production_dag(
            StudioConfig(
                target_recipe="electronic-circuit",
                target_items_per_sec=5.0,
                more_products=[MoreProduct(recipe="kovarex-enrichment-process", items_per_sec=1.0)],
            )
        )
    # Incompatible planets (Vulcanus-only + Fulgora-only)
    with pytest.raises(ValueError, match="same planet"):
        solve_production_dag(
            StudioConfig(
                target_recipe="metallurgic-science-pack",
                target_items_per_sec=1.0,
                more_products=[MoreProduct(recipe="electromagnetic-science-pack", items_per_sec=1.0)],
            )
        )


def test_scoring_uses_worst_share_for_multi_product() -> None:
    base = dict(
        variant_id="m1",
        path_name="m1",
        path_tagline="",
        strategy_tag="auto|cells|med|s4",
        entities=[],
        tile_width=20,
        tile_height=20,
        occupied_tiles=200,
        items_per_sec=10.0,
        power_mw=1.0,
        beacons_avg=0.0,
        max_belt_load_pct=50.0,
    )
    v_ok = BlueprintVariant(
        **base,
        products=[
            ProductResult(recipe="electronic-circuit", item="electronic-circuit", planned=10.0, measured=10.0),
            ProductResult(recipe="advanced-circuit", item="advanced-circuit", planned=2.0, measured=2.0),
        ],
    )
    v_half = BlueprintVariant(
        **base,
        products=[
            ProductResult(recipe="electronic-circuit", item="electronic-circuit", planned=10.0, measured=10.0),
            ProductResult(recipe="advanced-circuit", item="advanced-circuit", planned=2.0, measured=1.0),
        ],
    )
    score_variant(v_ok, "optimize_space", 12.0)
    score_variant(v_half, "optimize_space", 12.0)
    assert v_ok.score_breakdown is not None and v_half.score_breakdown is not None
    assert v_ok.score_breakdown.counted_per_sec == pytest.approx(12.0)
    # Worst share is 1.0/2.0 = 0.5 -> counted useful rate = 12.0 * 0.5 = 6.0 -> huge shortfall penalty
    assert v_half.score_breakdown.counted_per_sec == pytest.approx(6.0)
    assert v_half.score > v_ok.score * 5.0


def test_supply_preview_api_with_more_products() -> None:
    client = TestClient(app)
    resp = client.post(
        "/api/supply-preview",
        json={
            "recipe": "electronic-circuit",
            "more_products": [{"recipe": "advanced-circuit", "items_per_sec": 2.0}],
            "supply": {"planet_preset": "nauvis_main_bus"},
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert "plastic-bar" in data["preview_external_inputs"]
    assert "iron-plate" in data["preview_external_inputs"]
    assert "copper-plate" in data["preview_external_inputs"]
    assert "advanced-circuit" in data["preview_stages"]
    assert "electronic-circuit" in data["preview_stages"]
    assert data["lineages"]["plastic"] is True

    # Duplicate recipe rejected with 400
    bad = client.post(
        "/api/supply-preview",
        json={"recipe": "electronic-circuit", "more_products": [{"recipe": "electronic-circuit", "items_per_sec": 2.0}]},
    )
    assert bad.status_code == 400


def test_multi_product_puzzle_and_exporter_end_to_end(tmp_path: Path) -> None:
    """Assemble a 2-product factory (EC + AC), verify side-by-side right exits, static backup check, and export."""
    cfg = _mid_cfg("electronic-circuit", 5.0, [MoreProduct(recipe="advanced-circuit", items_per_sec=1.0)])
    with judge.simulator_only():  # a cell the simulator does not know would start Factorio
        search = CellSearch(cfg, seconds_per_cell=1.5, seed=1, stop=lambda: False, folder=tmp_path / "cells")
    split = search.run(max_seconds=20.0)
    assert split is not None
    chosen = [c for c in split.cells if c.layout]
    cells = [
        CellLayout(c.spec.item, c.spec.copies, c.piece, c.spec.rate / c.spec.copies, c.dag.raw_inputs_per_sec, c.layout.items_per_sec, c.dag.byproducts_per_sec)
        for c in chosen
        if c.layout
    ]
    dags = [c.dag for c in chosen]
    found = Assembler(cells, cfg).solve(4.0, workers=2, seed=1) or Assembler(cells, cfg).solve(30.0, workers=2, seed=1)  # a busy computer needs longer
    assert found, "Expected at least one assembled multi-product factory"
    v = factory_variant(found[0], cells, dags, cfg, "Multi test")

    # Contract checks
    assert len(v.products) == 2
    assert [p.recipe for p in v.products] == ["electronic-circuit", "advanced-circuit"]
    assert v.items_per_sec == pytest.approx(v.products[0].planned)
    ok_ex, why = exits_side_by_side(v, cfg)
    assert ok_ex, why
    assert check_backup_static(v, cfg) == []

    # Export check: 2 icons, panel texts for both products, valid blueprint string
    bp = to_draftsman_blueprint(v, cfg)
    assert len(bp.icons) == 2
    assert export_blueprint_string(v, cfg).startswith("0")
    texts = panel_texts(v)
    assert len(texts) >= 2

    # Note products updates measured while keeping real_items_per_sec on first product
    note_products(v, {"electronic-circuit": 5.0, "advanced-circuit": 1.0}, alone=False)
    assert v.real_items_per_sec == 5.0
    assert v.products[0].measured == 5.0
    assert v.products[1].measured == 1.0
    assert all_reach({"electronic-circuit": 5.0, "advanced-circuit": 1.0}, cfg)


def test_lines_of_their_own_join_with_exits_side_by_side() -> None:
    """Two finished one-product layouts wired into one blueprint. A ready piece says what leaves it on the belt itself
    (no room for a panel): kept inside the joined factory, that read as one more exit, far from the right edge."""
    orders = [("electronic-circuit", 10.0), ("automation-science-pack", 2.0)]
    whole = _mid_cfg(orders[0][0], orders[0][1], [MoreProduct(recipe=orders[1][0], items_per_sec=orders[1][1])])
    sections = []
    for recipe, rate in orders:
        cfg = _mid_cfg(recipe, rate)
        pieces = whole_patterns(cfg)
        assert pieces, f"no ready piece for {recipe}"
        sections.append(Section(recipe, cfg, solve_production_dag(cfg), layout=pieces[0], real=rate))
    found = Joiner(sections, whole, 2, 0.95, unlabel=True).solve(6.0)
    assert found
    v = found[0]
    ok, why = exits_side_by_side(v, whole)
    assert ok, why
    assert check_backup_static(v, whole) == []
    assert [p.recipe for p in v.products] == [r for r, _ in orders]
    assert [p["name"] for p in _detect_io_ports(v, whole)[1]].count("electronic-circuit") == 1


def test_of_two_ways_that_reach_every_rate_the_better_score_is_first(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(judge, "alone", lambda: False)  # what counts here is what the game measured
    """The common factory and the lines of their own were listed in the order they were found, the worse one first."""
    cfg = _mid_cfg("electronic-circuit", 5.0, [MoreProduct(recipe="advanced-circuit", items_per_sec=1.0)])

    def made(name: str, side: int) -> BlueprintVariant:
        return BlueprintVariant(
            variant_id=name, path_name=name, path_tagline="", strategy_tag="", entities=[PlacedEntity(name="substation", x=0, y=0, width=2, height=2, role="pole")], tile_width=side, tile_height=side,
            occupied_tiles=0, items_per_sec=5.0, real_items_per_sec=5.0, power_mw=1.0, beacons_avg=0.0, max_belt_load_pct=0.0,
            products=[ProductResult(recipe=r, item=r, planned=q, measured=q) for r, q in (("electronic-circuit", 5.0), ("advanced-circuit", 1.0))],
        )

    sim = ContinuousSimJob("order", SimRequest(config=cfg))
    sim.variants = [made("big", 20), made("small", 10)]
    settle(sim, cfg)
    assert [v.variant_id for v in sim.variants] == ["small", "big"]


def test_beside_joined_lines_only_a_smaller_layout_that_keeps_its_rates_is_shown() -> None:
    def made(name: str, side: int) -> BlueprintVariant:
        return BlueprintVariant(
            variant_id=name, path_name=name, path_tagline="", strategy_tag="", entities=[], tile_width=side, tile_height=side,
            occupied_tiles=0, items_per_sec=1.0, power_mw=1.0, beacons_avg=0.0, max_belt_load_pct=0.0,
        )

    lines, small, big, slow = made("Separate lines", 20), made("small", 10), made("big", 30), made("slow", 5)
    shown = smaller_or_apart([(True, small), (True, lines), (True, big), (False, slow)])
    assert [v.variant_id for v in shown] == ["small", "Separate lines"]
    # without joined lines that keep their rates nothing is taken away
    assert smaller_or_apart([(True, big), (False, lines), (False, slow)]) == [big, lines, slow]


@pytest.mark.parametrize("recipe,back", [("fish-breeding", "raw-fish"), ("metallic-asteroid-reprocessing", "metallic-asteroid-chunk")])
def test_one_product_that_takes_what_it_makes_still_gets_it_from_outside(recipe: str, back: str) -> None:
    """Counting every product as made inside had taken it off the list of what to bring."""
    assert back in solve_production_dag(StudioConfig(target_recipe=recipe, target_items_per_sec=1.0)).raw_inputs_per_sec


def test_a_layout_that_misses_one_rate_is_refused_and_says_which(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(judge, "alone", lambda: False)  # what counts here is what the game measured
    cfg = _mid_cfg("electronic-circuit", 5.0, [MoreProduct(recipe="advanced-circuit", items_per_sec=1.0)])
    made = BlueprintVariant(
        variant_id="short", path_name="short", path_tagline="", strategy_tag="",
        entities=[PlacedEntity(name="substation", x=0, y=0, width=2, height=2, role="pole")], tile_width=10, tile_height=10,
        occupied_tiles=0, items_per_sec=5.0, real_items_per_sec=5.0, power_mw=1.0, beacons_avg=0.0, max_belt_load_pct=0.0,
        products=[ProductResult(recipe=r, item=r, planned=q, measured=got) for r, q, got in (("electronic-circuit", 5.0, 5.0), ("advanced-circuit", 1.0, 0.4))],
    )
    sim = ContinuousSimJob("order", SimRequest(config=cfg))
    sim.variants = [made]
    settle(sim, cfg)
    assert sim.variants == [] and "advanced-circuit 0.4/1.0/s" in sim.short


def test_a_line_that_feeds_another_is_searched_for_more(monkeypatch: pytest.MonkeyPatch) -> None:
    """Joined, the sulfur line also feeds the acid line: planned for its own 2/s it left one of them short."""
    cfg = _mid_cfg("sulfur", 2.0, [MoreProduct(recipe="sulfuric-acid", items_per_sec=30.0)])
    asked: dict[str, float] = {}

    def own_line(self: Apart, sim: ContinuousSimJob, one: StudioConfig, name: str, seconds: float) -> None:
        asked[one.target_recipe] = one.target_items_per_sec

    monkeypatch.setattr(Apart, "_own_line", own_line)
    taken = solve_production_dag(_mid_cfg("sulfuric-acid", 30.0)).raw_inputs_per_sec["sulfur"]
    Apart()._run_apart(ContinuousSimJob("order", SimRequest(config=cfg)), cfg, {}, lambda v, n: v)
    assert asked["sulfur"] == pytest.approx(2.0 + taken)


def test_lines_get_inputs_of_their_own_when_asked_to() -> None:
    """Two lines that take the same plate: one belt for both, or one for each, when the common one cannot be wired."""
    cells = []
    for recipe, rate in (("electronic-circuit", 10.0), ("automation-science-pack", 2.0)):
        one = _mid_cfg(recipe, rate)
        dag = solve_production_dag(one)
        cells.append(CellLayout(dag.stages[-1].item_name, 1, _piece(whole_patterns(one)[0], one, True), rate, dag.raw_inputs_per_sec, rate))
    whole = _mid_cfg("electronic-circuit", 10.0, [MoreProduct(recipe="automation-science-pack", items_per_sec=2.0)])
    irons = [sum(n.name.startswith("iron-plate") for n in Assembler(cells, whole, mixers=True, own_inputs=own).nets) for own in (False, True)]
    assert irons == [1, 2]


def test_a_layout_with_two_ingredients_on_one_entry_belt_is_not_wired_from_outside() -> None:
    """The acid block brings its plate and its sulfur on one belt: wired from two lines that fails, another layout does."""
    acid = StudioConfig(target_recipe="sulfuric-acid", target_items_per_sec=30.0, belt_tier="fast-transport-belt", module_preset=ModulePreset.NONE)
    assert [shared_entries(v, acid) for v in whole_patterns(acid)] == [True, False, False]


def test_no_time_for_more_machines_is_said_and_not_a_fault(monkeypatch: pytest.MonkeyPatch) -> None:
    """A wrong number format ended the whole order with an error, although there were layouts to show."""
    cfg = _mid_cfg("electronic-circuit", 5.0, [MoreProduct(recipe="advanced-circuit", items_per_sec=1.0)])
    made = BlueprintVariant(
        variant_id="slow", path_name="slow", path_tagline="", strategy_tag="", entities=[], tile_width=5, tile_height=5, occupied_tiles=0,
        items_per_sec=5.0, simulated_items_per_sec=2.0, power_mw=1.0, beacons_avg=0.0, max_belt_load_pct=0.0,
        products=[ProductResult(recipe=r, item=r, planned=q, simulated=q / 2) for r, q in (("electronic-circuit", 5.0), ("advanced-circuit", 1.0))],
    )
    monkeypatch.setattr(judge, "alone", lambda: True)
    sim = ContinuousSimJob("order", SimRequest(config=cfg, max_time_sec=5.0))
    sim.started_at -= 60.0  # all of the time is gone
    sim.variants = [made]
    StudioSessionManager()._more_machines(sim, cfg)
    assert "no time left" in sim.event_log[-1] and "50%" in sim.event_log[-1]


def test_a_part_that_makes_steam_is_not_held_to_the_limit_of_an_order():
    """Vulcanus: water for rocket fuel comes from thousands of steam per second, made by a part of the factory (28.12.2026)."""
    from bp_studio.multi import orders_of, target_items

    part = StudioConfig(target_recipe="rocket-fuel", target_items_per_sec=1.0).model_copy(
        update={"target_recipe": "acid-neutralisation", "target_items_per_sec": 4687.6}
    )
    assert [o.items_per_sec for o in orders_of(part)] == [4687.6]
    assert target_items(part) == ["steam"]
    with pytest.raises(ValidationError):  # what the user types still is
        MoreProduct(recipe="rocket-fuel", items_per_sec=241.0)


@pytest.mark.parametrize("place", ["nauvis_main_bus", "nauvis_molten_bus", "nauvis_raw_ores"])
def test_oil_comes_by_pipe_on_nauvis_unless_coal_is_asked_for(place: str):
    """30.12.2026: rocket fuel on Nauvis was made from coal, calcite and acid, also with "gas pipe" chosen."""
    from bp_studio.planner import solve_production_dag

    def plan(oil: str, *more: MoreProduct) -> tuple[set[str], set[str]]:
        cfg = StudioConfig(target_recipe="rocket-fuel", target_items_per_sec=1.0, more_products=list(more),
                           supply=SupplyChoices(planet_preset=place, oil_source=oil))
        dag = solve_production_dag(cfg)
        return {s.recipe.name for s in dag.stages}, set(dag.raw_inputs_per_sec)

    for oil in ("auto", "gas_pipe"):
        assert plan(oil) == ({"rocket-fuel", "solid-fuel-from-light-oil"}, {"light-oil"})
        made, outside = plan(oil, MoreProduct(recipe="lubricant", items_per_sec=5.0))
        assert "simple-coal-liquefaction" not in made and outside == {"light-oil", "heavy-oil"}
    made, outside = plan("vulcanus_coal_liquefaction")
    assert "simple-coal-liquefaction" in made and "light-oil" not in outside


def test_a_belt_with_one_ingredient_on_each_lane_becomes_two_belts() -> None:
    """Layouts for low density structures take copper and plastic on one belt, so no order with them could be joined."""
    cfg = StudioConfig(target_recipe="low-density-structure", target_items_per_sec=1.0, belt_tier="turbo-transport-belt", module_preset=ModulePreset.NONE, supply={"planet_preset": "nauvis_main_bus"})
    shared = next(v for v in whole_patterns(cfg) if shared_entries(v, cfg))
    own = own_entries(shared, cfg)
    assert own is not None and not shared_entries(own, cfg) and not own.flow_problems
    assert validate_factory_physical(own.entities)[0]
    if judge.available():
        assert judge.rates([own], cfg, 7200, 3600)[0] == pytest.approx(1.0, rel=0.03)


def _one_lane_science() -> tuple[StudioConfig, BlueprintVariant]:
    """Red science whose copper keeps to one lane, for the gears made inside ride on the other one."""
    cfg = StudioConfig(target_recipe="automation-science-pack", target_items_per_sec=2.0, module_preset=ModulePreset.MIDGAME_TIER2, inserter_tier="bulk-inserter", cpu_workers=2)
    for v in whole_patterns(cfg):
        if any("lane" in p for p in _detect_io_ports(v, cfg)[0]) and len({(p["x"], p["y"]) for p in _detect_io_ports(v, cfg)[0]}) == 2:
            return cfg, v
    pytest.fail("no layout with copper on one lane")


@pytest.mark.skipif(not judge.available(), reason="needs the simulator")
def test_copper_for_one_lane_does_not_fill_the_lane_of_the_gears() -> None:
    """The user's three sciences: joined, copper took both lanes, no gear got on the belt and red science stood at 0/s.
    The same with two copies along a common bus."""
    cfg, v = _one_lane_science()
    own = own_entries(v, cfg)
    assert own is not None and not shared_entries(own, cfg) and validate_factory_physical(own.entities)[0]
    green = cfg.model_copy(update={"target_recipe": "electronic-circuit", "target_items_per_sec": 5.0})
    whole = cfg.model_copy(update={"more_products": [MoreProduct(recipe="electronic-circuit", items_per_sec=5.0)]})
    plain = next(x for x in whole_patterns(green) if not shared_entries(x, green))
    sections = [Section(c.target_recipe, c, solve_production_dag(c), layout=x, real=c.target_items_per_sec) for c, x in ((cfg, v), (green, plain))]
    found = Joiner(sections, whole, 2, 0.95, unlabel=True).solve(6.0)
    assert found
    got = judge.product_rates(found[:1], whole, 14400, 14400)[0]
    assert got is not None and got["automation-science-pack"] >= 1.94 and got["electronic-circuit"] >= 4.85
    two = cfg.model_copy(update={"target_items_per_sec": 4.0})
    bus = ways_along_bus(v, 2, two)
    assert bus and (judge.rates(bus[:1], two, 14400, 14400)[0] or 0.0) >= 3.88


def test_an_exit_is_not_walled_in_by_the_new_belts() -> None:
    acid = StudioConfig(target_recipe="sulfuric-acid", target_items_per_sec=30.0, belt_tier="fast-transport-belt", module_preset=ModulePreset.NONE)
    assert own_entries(next(v for v in whole_patterns(acid) if shared_entries(v, acid)), acid) is None


def test_products_that_go_into_each_other_get_a_block_each() -> None:
    """Green circuits for red and blue ones come from one block, with everything the others take on top of its own rate."""
    cfg = StudioConfig(
        target_recipe="processing-unit", target_items_per_sec=0.5, supply={"planet_preset": "nauvis_main_bus"},
        more_products=[MoreProduct(recipe="electronic-circuit", items_per_sec=5.0), MoreProduct(recipe="advanced-circuit", items_per_sec=1.0)],
    )
    assert feed_each_other(cfg)
    blue, green, red = lines_of(cfg, blocks=True)
    assert {"electronic-circuit", "advanced-circuit"} <= set(solve_production_dag(blue).raw_inputs_per_sec)
    assert [s.item_name for s in solve_production_dag(red).stages if s.item_name == "electronic-circuit"] == []
    takes = sum(solve_production_dag(c).raw_inputs_per_sec["electronic-circuit"] for c in (blue, red))
    assert green.target_items_per_sec >= 5.0 + takes - 0.01  # what the red ones make for the blue ones counts too
    assert red.target_items_per_sec >= 1.0 + solve_production_dag(blue).raw_inputs_per_sec["advanced-circuit"] - 0.01


def test_products_with_nothing_in_common_are_not_blocks() -> None:
    cfg = StudioConfig(target_recipe="iron-gear-wheel", target_items_per_sec=2.0, more_products=[MoreProduct(recipe="copper-cable", items_per_sec=2.0)])
    assert not feed_each_other(cfg)
    assert [c.target_items_per_sec for c in lines_of(cfg, blocks=False)] == [2.0, 2.0]
