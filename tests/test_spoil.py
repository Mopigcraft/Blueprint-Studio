"""Things that spoil (docs/psucie.md): what is offered, what the plan counts, and what a layout has to have."""

from __future__ import annotations

import pytest

from bp_studio import oracle
from bp_studio.assemble import BARE, CellLayout, bare_factory, factory_variant
from bp_studio.catalog import BELTS, RECIPES, spoil_ticks
from bp_studio.cells import _strip_layouts
from bp_studio.exporter import export_blueprint_string
from bp_studio.models import BeaconStrategy, BlueprintVariant, StudioConfig, SupplyChoices
from bp_studio.oracle import oracle_available, verify_variants_in_factorio
from bp_studio.planner import DagSolution, solve_production_dag
from bp_studio.rows import row_pieces
from bp_studio.simulator import Unsupported, after_of, lives, ports_of, run, spec_of
from bp_studio.catalog import research_of


def _config(recipe: str, rate: float) -> StudioConfig:
    supply = SupplyChoices(planet_preset="exact", external_items=[i for i, _, _ in RECIPES[recipe].ingredients])
    return StudioConfig(target_recipe=recipe, target_items_per_sec=rate, supply=supply)


def _built(recipe: str, rate: float) -> tuple[BlueprintVariant, StudioConfig, DagSolution]:
    """The smallest row of one recipe as a factory of its own."""
    cfg = _config(recipe, rate)
    dag = solve_production_dag(cfg)
    for piece in row_pieces(dag.stages, cfg):
        cell = CellLayout(dag.stages[-1].item_name, 1, piece, rate, dag.raw_inputs_per_sec, rate, dag.byproducts_per_sec)
        factory = bare_factory(cell, piece, BELTS[cfg.belt_tier].belt_name)
        if factory:
            v = factory_variant(factory, [cell], [dag], cfg, recipe)
            v.strategy_tag = f"auto|{BARE}|med|s4"
            return v, cfg, dag
    raise AssertionError(f"no row for {recipe}")


def test_what_is_offered() -> None:
    for name in ("stack-inserter", "efficiency-module-3", "agricultural-tower", "capture-robot-rocket", "yumako-processing",
                 "jellynut-processing", "bioflux", "nutrients-from-bioflux", "bioplastic", "carbon-fiber",
                 "nutrients-from-yumako-mash", "nutrients-from-spoilage", "nutrients-from-fish", "rocket-fuel-from-jelly", "biolubricant",
                 "biosulfur", "agricultural-science-pack", "burnt-spoilage", "artificial-yumako-soil", "artificial-jellynut-soil", "copper-bacteria", "iron-bacteria"):
        assert RECIPES[name].problem == "", name
    # eggs hatch when a factory waits; the cultivations feed themselves
    for name in ("productivity-module-3", "pentapod-egg", "biter-egg", "nutrients-from-biter-egg",
                 "copper-bacteria-cultivation", "iron-bacteria-cultivation", "spidertron", "biochamber"):
        assert RECIPES[name].problem, name


def test_a_recipe_made_of_something_perishable_does_not_make_it_itself() -> None:
    """Jelly, bioflux and carbon fiber arrive from outside: no factory makes them on its own."""
    dag = solve_production_dag(StudioConfig(target_recipe="stack-inserter", target_items_per_sec=0.5))
    assert {"jelly", "carbon-fiber"} <= set(dag.raw_inputs_per_sec)


def test_the_plan_counts_nutrients_and_an_exit_for_spoilage() -> None:
    dag = solve_production_dag(_config("carbon-fiber", 1.5))
    stage = dag.stages[-1]
    fuel = dict(stage.item_inputs_each)["nutrients"]
    assert fuel == pytest.approx(stage.power_kw_per_machine / 2000.0, rel=1e-3)  # 2 MJ in one
    assert dag.raw_inputs_per_sec["nutrients"] == pytest.approx(fuel * stage.exact_machines, rel=1e-2)
    assert "spoilage" in dag.byproducts_per_sec
    assert solve_production_dag(_config("agricultural-tower", 0.5)).byproducts_per_sec == {}  # spoilage is only an ingredient


@pytest.mark.parametrize(("recipe", "rate"), [("stack-inserter", 0.5), ("carbon-fiber", 1.5), ("nutrients-from-bioflux", 20.0), ("yumako-processing", 8.0)])
def test_every_perishable_has_a_way_out(recipe: str, rate: float) -> None:
    v, cfg, dag = _built(recipe, rate)
    arms = [e for e in v.entities if "spoilage" in e.filters]
    machines = sum(1 for e in v.entities if e.recipe)
    stage = dag.stages[-1]
    ends = sum(1 for i, _ in stage.item_inputs_each if spoil_ticks(i))
    assert len(arms) >= machines + 1 and ends
    assert any(e.icon_name == "spoilage" for e in v.entities)
    text = export_blueprint_string(v, cfg)
    from draftsman.blueprintable import Blueprint

    out = Blueprint.from_string(text)
    assert sum(1 for e in out.entities if getattr(e, "use_filters", False)) == sum(1 for e in v.entities if e.filters)
    spec = spec_of(v, cfg, research_of(cfg), 100, 100)
    assert spec["standstill"] and set(spec["life"]) == {i for i in (*dict(stage.item_inputs_each), stage.item_name) if spoil_ticks(i)}
    assert all("fuel" in m for m in spec["machines"]) == ("nutrients" in dict(stage.item_inputs_each))


def test_the_simulator_refuses_what_hatches() -> None:
    assert lives({"yumako-mash", "iron-plate"}) == {"yumako-mash": 10800}
    with pytest.raises(Unsupported):
        lives({"pentapod-egg"})


def test_seeds_come_only_sometimes() -> None:
    """The game's data names the chance in two ways (`independent_probability`, `shared_probability`)."""
    assert dict((n, a) for n, a, _ in RECIPES["yumako-processing"].results) == pytest.approx({"yumako-mash": 2.0, "yumako-seed": 0.02})
    assert dict((n, a) for n, a, _ in RECIPES["uranium-processing"].results) == pytest.approx({"uranium-235": 0.007, "uranium-238": 0.993})


@pytest.mark.skipif(not oracle_available(), reason="needs Factorio")
@pytest.mark.parametrize(("recipe", "rate"), [("carbon-fiber", 1.5), ("stack-inserter", 0.5)])
def test_a_spoiling_factory_runs_again_after_a_standstill(recipe: str, rate: float) -> None:
    v, cfg, _ = _built(recipe, rate)
    report = verify_variants_in_factorio([v], cfg, measure_ticks=7200, standstill=7200)
    assert report["ok"], report["error"]
    r = report["results"][0]
    assert not r["failed_placements"]
    assert r["real_items_per_sec"] >= rate * 0.95
    assert r["after_standstill_per_sec"] >= rate * 0.95


def test_nutrients_are_said_for_the_layout_not_for_the_plan() -> None:
    """A row without beacons has more chambers than a plan with beacons: they burn more, and the panel must say so."""
    v, _, dag = _built("carbon-fiber", 1.5)
    chambers = sum(1 for e in v.entities if e.recipe)
    assert v.raw_inputs_per_sec["nutrients"] > dag.raw_inputs_per_sec["nutrients"] * 2
    assert v.raw_inputs_per_sec["nutrients"] <= chambers * 1.06  # 2100 kW each at most, 2 MJ in one


@pytest.mark.parametrize(("after", "counted"), [(8.067, 8.133), (6.467, 6.467), (0.0, 0.0)])
def test_a_layout_that_does_not_come_back_counts_with_what_it_makes_afterwards(monkeypatch, after: float, counted: float) -> None:
    v, cfg, _ = _built("carbon-fiber", 1.5)
    v = v.model_copy(update={"items_per_sec": 8.0})
    asked = []

    def game(variants, cfg, measure_ticks, timeout_sec, warmup, stop, fast, own, standstill, pasted):
        asked.append(standstill)
        r = {"variant_id": variants[0].variant_id, "real_items_per_sec": 8.133, "after_standstill_per_sec": after, "passed": True}
        return {"ok": True, "elapsed_sec": 0.0, "results": [r], "error": None}

    monkeypatch.setattr(oracle, "_verify_once", game)
    rep = oracle.verify_variants_in_factorio([v], cfg)  # nobody asks for the standstill test: it comes by itself
    assert asked == [oracle.STANDSTILL_TICKS]
    assert rep["results"][0]["real_items_per_sec"] == counted
    assert len(oracle.game_notes(rep)) == (counted != 8.133)


@pytest.mark.parametrize(("recipe", "rate"), [("bioflux", 8.0), ("jellynut-processing", 12.0), ("nutrients-from-bioflux", 20.0), ("carbon-fiber", 5.0)])
def test_spoilage_can_always_leave_the_end_of_a_belt(recipe: str, rate: float) -> None:
    cfg = _config(recipe, rate)
    pieces = row_pieces(solve_production_dag(cfg).stages, cfg, joined=True)
    assert pieces
    for piece in pieces:
        at = {(e.x, e.y): e for e in piece.entities if "belt" in e.name}
        arms = [e for e in piece.entities if "inserter" in e.name]
        ends = [e for e in arms if e.filters == ["spoilage"] and e.direction.value == 12 and at.get((e.x - 1, e.y)) and at[e.x - 1, e.y].role == "in_belt"]
        assert ends
        for e in ends:
            # nothing fresh may stand between the last machine's arm and the arm that takes spoilage: they share a tile
            others = {(a.x, a.y + s * k) for a in arms if a.direction.value in (0, 8) for s in (1, -1) for k in ((2,) if "long" in a.name else (1,))}
            assert (e.x - 1, e.y) in others
        for (x, y), b in at.items():
            # a tunnel that runs south takes only the north lane from the west, and arms facing east fill the south one
            west = at.get((x - 1, y))
            if b.io_type == "input" and b.direction.value == 8 and west is not None:
                assert west.direction.value != 4


@pytest.mark.skipif(not oracle_available(), reason="needs Factorio")
@pytest.mark.parametrize(("recipe", "rate", "size"), [("bioflux", 8.0, (22, 19)), ("jellynut-processing", 12.0, (11, 17))])
def test_two_rows_come_back_after_a_standstill(recipe: str, rate: float, size: tuple[int, int]) -> None:
    """Found in review: one of eight machines starved (6.5/s instead of 8.2), then one of two (6.1 instead of 12.1)."""
    cfg = StudioConfig(target_recipe=recipe, target_items_per_sec=rate)
    v = next(v for v in _strip_layouts(cfg, BeaconStrategy.COMPACT) if (v.tile_width, v.tile_height) == size)
    r = verify_variants_in_factorio([v], cfg, measure_ticks=3600)["results"][0]
    assert "before_standstill_per_sec" not in r
    assert r["after_standstill_per_sec"] >= rate * 0.97


@pytest.mark.parametrize(("recipe", "rate"), [("nutrients-from-spoilage", 2.0), ("burnt-spoilage", 1.0), ("biosulfur", 2.0)])
def test_spoilage_as_an_ingredient_comes_in_on_a_belt_of_its_own(recipe: str, rate: float) -> None:
    """It comes in and it leaves: the belt that brings it is not the waste belt, and no arm takes it off its end."""
    v, cfg, _ = _built(recipe, rate)
    ins, outs = ports_of(v, cfg)
    come = {(p["x"], p["y"]) for p in ins if p["name"] == "spoilage"}
    leave = {(p["x"], p["y"]) for p in outs if p["name"] == "spoilage"}
    assert come and leave and not come & leave
    assert v.raw_inputs_per_sec["spoilage"] > 0.5
    belts = {(e.x, e.y): e for e in v.entities if "belt" in e.name}
    for x, y in come:
        row = [belts[c, y] for c in range(x, v.tile_width) if (c, y) in belts and belts[c, y].role == "in_belt"]
        assert not [a for a in v.entities if a.filters == ["spoilage"] and a.direction.value == 12 and (a.x - 1, a.y) == (row[-1].x, y)]


def test_a_fluid_product_leaves_by_a_pipe() -> None:
    v, cfg, _ = _built("biolubricant", 8.0)
    ins, outs = ports_of(v, cfg)
    assert [(p["name"], p["kind"]) for p in outs if p["kind"] == "fluid"] == [("lubricant", "fluid")]
    assert "lubricant" not in {p["name"] for p in ins}
    spec = spec_of(v, cfg, research_of(cfg), 3600, 3600)
    out = run([spec], 2)[0]
    assert after_of(spec, out) >= 8.0  # what spoils in a machine without an item product does not stand in its way


@pytest.mark.parametrize(("recipe", "ore"), [("copper-bacteria", "copper-ore"), ("iron-bacteria", "iron-ore")])
def test_the_product_arm_also_takes_what_bacteria_turn_into(recipe: str, ore: str) -> None:
    v, cfg, _ = _built(recipe, 0.5)
    assert [recipe, ore] in [e.filters for e in v.entities]
    with pytest.raises(Unsupported):  # only the game knows what turns into ore
        spec_of(v, cfg, research_of(cfg), 100, 100)


@pytest.mark.skipif(not oracle_available(), reason="needs Factorio")
@pytest.mark.parametrize(("recipe", "rate"), [
    ("nutrients-from-yumako-mash", 8.0), ("nutrients-from-spoilage", 2.0), ("nutrients-from-fish", 8.0), ("biosulfur", 2.0),
    ("burnt-spoilage", 1.0), ("rocket-fuel-from-jelly", 1.0), ("biolubricant", 8.0), ("copper-bacteria", 2.0), ("iron-bacteria", 2.0),
    ("artificial-yumako-soil", 2.0), ("artificial-jellynut-soil", 8.0),
])
def test_the_new_families_run_again_after_a_standstill(recipe: str, rate: float) -> None:
    v, cfg, _ = _built(recipe, rate)
    report = verify_variants_in_factorio([v], cfg, measure_ticks=7200, standstill=7200)
    assert report["ok"], report["error"]
    r = report["results"][0]
    assert not r["failed_placements"]
    assert "before_standstill_per_sec" not in r
    assert r["after_standstill_per_sec"] >= rate * 0.95
