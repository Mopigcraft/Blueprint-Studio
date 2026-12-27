"""Aquilo: layouts made to be heated are tested on the planet itself, where what has no heat next to it freezes."""

from __future__ import annotations

import time

import pytest

from bp_studio import aquilo, aquilo_book, heat, saves, server
from bp_studio.book import TEXT, block_text, book_text, bundle
from bp_studio.exporter import to_draftsman_blueprint
from bp_studio.mcp_tools import _heated_steps
from bp_studio.models import BlueprintVariant, Direction21, PlacedEntity, StudioConfig, SupplyChoices
from bp_studio.planner import solve_production_dag
from bp_studio.rivals import decode
from bp_studio.oracle import game_notes, oracle_available, reaches_rate, ticks_for_rate, verify_variants_in_factorio
from bp_studio.search_state import PROOF_TICKS, SimRequest
from bp_studio.sessions import SESSION_MANAGER

N, E = Direction21.NORTH, Direction21.EAST
RATE = 0.3125  # one electric furnace without modules


def furnace_on_ice(heated: bool = True) -> BlueprintVariant:
    """One electric furnace that makes lithium plates, with its heat pipes; without them when `heated` is False.

        y0  lithium in >
        y1  heat pipes across (the heat comes in at the left end)
        y2  long arm, heat pipes beside it
        y3  furnace 3x3, a column of heat pipes east of it
        y6  arm, heat pipes east of it
        y7  lithium plates out >
    """
    belt = "turbo-transport-belt"
    es = [PlacedEntity(name=belt, x=x, y=0, direction=E, role="in_belt") for x in range(2)]
    es[0].icon_name = "lithium"
    es += [PlacedEntity(name="long-handed-inserter", x=1, y=2, direction=N, role="inserter"),
           PlacedEntity(name="electric-furnace", x=0, y=3, width=3, height=3, recipe="lithium-plate", role="primary"),
           PlacedEntity(name="inserter", x=1, y=6, direction=N, role="inserter"),
           PlacedEntity(name="medium-electric-pole", x=4, y=3, role="pole")]
    es += [PlacedEntity(name=belt, x=x, y=7, direction=E, role="out_belt") for x in range(1, 5)]
    es[-1].icon_name = "lithium-plate"
    pipes = [(x, 1) for x in range(5)] + [(x, 2) for x in (0, 2, 3, 4)] + [(3, y) for y in range(3, 6)] + [(x, 6) for x in (2, 3, 4)]
    if heated:
        es += [PlacedEntity(name="heat-pipe", x=x, y=y, role="heat") for x, y in pipes]
    return BlueprintVariant(
        variant_id="heated" if heated else "cold", path_name="furnace", path_tagline="", strategy_tag="auto|bare|med|s4",
        entities=es, tile_width=5, tile_height=8, occupied_tiles=len(es), items_per_sec=RATE, power_mw=0.2, beacons_avg=0.0,
        max_belt_load_pct=1.0, raw_inputs_per_sec={"lithium": RATE}, planet=heat.AQUILO, heat_inputs=[(0, 1)] if heated else [],
    )


def test_the_heated_furnace_has_heat_next_to_everything() -> None:
    v = furnace_on_ice()
    assert heat.cold(v.entities) == []
    assert heat.unfed(v) == []
    assert heat.heat_mw(v.entities) == pytest.approx(0.1 + 6 * 0.01 + 0.05 + 0.03)  # furnace, six belts, two arms
    assert heat.towers(heat.heat_mw(v.entities)) == 1 and (heat.towers(40.0), heat.towers(40.1)) == (1, 2)


def test_without_heat_pipes_everything_that_takes_heat_is_cold() -> None:
    cold = heat.cold(furnace_on_ice(heated=False).entities)
    assert sorted({e.name for e in cold}) == ["electric-furnace", "inserter", "long-handed-inserter", "turbo-transport-belt"]


def test_a_pipe_two_tiles_away_warms_nothing() -> None:
    furnace = PlacedEntity(name="electric-furnace", x=0, y=0, width=3, height=3)
    pipe = PlacedEntity(name="heat-pipe", x=4, y=0)
    assert heat.cold([furnace, pipe]) == [furnace]
    assert heat.cold([furnace, pipe.model_copy(update={"x": 3, "y": 3})]) == []  # one diagonal tile is enough


@pytest.mark.skipif(not oracle_available(), reason="Factorio is not installed")
def test_on_aquilo_the_game_freezes_what_has_no_heat_and_passes_what_has() -> None:
    cfg = StudioConfig(target_recipe="lithium-plate", target_items_per_sec=RATE, module_preset="none")
    report = verify_variants_in_factorio([furnace_on_ice(), furnace_on_ice(heated=False)], cfg, measure_ticks=7_200)
    assert report["ok"], report["error"]
    warm, cold = report["results"]
    assert warm["failed_placements"] == cold["failed_placements"] == 0
    assert (warm["frozen"], warm["passed"]) == (0, True), warm["frozen_names"]
    assert warm["real_items_per_sec"] == pytest.approx(RATE, rel=0.05)
    assert warm["heat_min"] > heat.MIN_TEMPERATURE
    assert cold["frozen"] >= 8 and not cold["passed"] and cold["real_items_per_sec"] == 0.0
    assert any("froze on Aquilo" in note for note in game_notes(report))


def test_an_own_blueprint_for_aquilo_is_told_what_would_freeze() -> None:
    recipes = ["cryogenic-science-pack"]
    plant = PlacedEntity(name="cryogenic-plant", x=0, y=0, width=5, height=5)
    arm = PlacedEntity(name="inserter", x=9, y=0)
    note = heat.cold_note(recipes, [plant, arm, PlacedEntity(name="heat-pipe", x=5, y=2)])
    assert note == {"code": "aquilo_frozen", "args": {"mw": 0.1, "towers": 1, "count": 1, "where": "9,0"}}
    assert heat.cold_note(recipes, [plant, PlacedEntity(name="heat-pipe", x=5, y=5)])["code"] == "aquilo_warm"
    assert heat.cold_note(["iron-gear-wheel"], [plant, arm]) is None  # a factory that may stand anywhere
    assert heat.cold_note(["iron-gear-wheel"], [plant, PlacedEntity(name="heat-pipe", x=5, y=2)]) is not None


@pytest.mark.parametrize(("recipe", "inputs", "there"), [
    ("cryogenic-science-pack", [], True), ("fluoroketone", [], True), ("lithium", [], True), ("ammonia-rocket-fuel", [], True),
    ("lithium-plate", [], False), ("lithium-plate", ["lithium-brine"], True), ("iron-gear-wheel", [], False),
])
def test_what_stands_on_aquilo(recipe: str, inputs: list[str], there: bool) -> None:
    assert heat.on_aquilo([recipe], inputs) is there


# ---- the heated rows of aquilo.py ----

ORDERS = [  # recipe, a small factory and a bigger one (items or units per second)
    ("cryogenic-science-pack", 0.2, 2.9), ("fluoroketone", 8.0, 60.0), ("fluoroketone-cooling", 30.0, 200.0),
    ("lithium", 1.0, 12.0), ("lithium-plate", 1.0, 6.0), ("ammonia-rocket-fuel", 0.3, 4.0),
]


def _order(recipe: str, rate: float) -> tuple[StudioConfig, BlueprintVariant]:
    cfg = StudioConfig(target_recipe=recipe, target_items_per_sec=rate)
    assert aquilo.asked(cfg)
    v = aquilo.rows_for(cfg)
    assert v is not None
    return cfg, v


@pytest.mark.parametrize(("recipe", "rate"), [(r, x) for r, small, big in ORDERS for x in (small, big)])
def test_heated_rows_have_heat_everywhere_and_say_where_it_comes_in(recipe: str, rate: float) -> None:
    cfg, v = _order(recipe, rate)
    assert heat.cold(v.entities) == [] and heat.unfed(v) == []
    assert v.planet == heat.AQUILO and v.items_per_sec >= rate
    assert v.tile_width <= aquilo.MOST_TILES  # a longer heat pipe gets too cold at its far end
    assert v.heat_mw == pytest.approx(heat.heat_mw(v.entities), abs=0.01)
    pipes = {(e.x, e.y) for e in v.entities if e.name == "heat-pipe"}
    assert v.heat_inputs and all(x == 0 and (x, y) in pipes for x, y in v.heat_inputs)
    bp = to_draftsman_blueprint(v, cfg)
    assert len(bp.tiles) == v.tile_width * v.tile_height  # concrete: nothing can be built on the ice
    assert "heat pipe" in bp.description and len(bp.description.encode()) <= 500  # the game cuts the rest off


def test_the_player_says_whether_there_is_heating() -> None:
    gear = StudioConfig(target_recipe="iron-gear-wheel", target_items_per_sec=2.0)
    assert not aquilo.asked(gear)  # stands anywhere, so nothing changes without being asked
    assert aquilo.asked(gear.model_copy(update={"aquilo_heating": "yes"}))
    science = StudioConfig(target_recipe="cryogenic-science-pack", target_items_per_sec=0.2)
    assert aquilo.asked(science) and not aquilo.asked(science.model_copy(update={"aquilo_heating": "no"}))


def test_what_has_no_heated_rows_says_why() -> None:
    def order(recipe: str, rate: float = 1.0) -> StudioConfig:
        return StudioConfig(target_recipe=recipe, target_items_per_sec=rate, aquilo_heating="yes")

    for recipe in ("quantum-processor", "rocket-part", "bioflux"):  # five ingredients, a silo, a chamber
        assert aquilo.rows_for(order(recipe)) is None, recipe
    assert aquilo.why_not(order("quantum-processor")) == "no_shape"
    assert aquilo.rows_for(order("big-mining-drill")) is None and aquilo.why_not(order("big-mining-drill")) == "not_there"
    assert aquilo.rows_for(order("lithium-plate", 200.0)) is None  # too many rows


# one of every shape of the tall layout, and ordinary things a player may build on Aquilo
OTHERS = [
    ("electronic-circuit", 2.0, 16.0),  # an electromagnetic plant, two things on one belt
    ("inserter", 2.0, 7.0),  # three things on two belts, modules left out
    ("advanced-circuit", 0.5, 4.0),
    ("processing-unit", 0.3, 2.0),  # one fluid from below
    ("sulfur", 4.0, 20.0),  # two fluids from below, a thing out
    ("heavy-oil-cracking", 30.0, 150.0),  # two fluids from below, a fluid out above
    ("solid-fuel-from-ammonia", 2.0, 10.0),
    ("iron-gear-wheel", 2.0, 20.0),
    ("plastic-bar", 2.0, 12.0),
    ("ice-platform", 0.3, 2.0),
    ("fusion-power-cell", 0.3, 2.0),
    ("railgun-ammo", 0.3, 2.0),
    ("storage-tank", 1.0, 4.0),
]


@pytest.mark.parametrize(("recipe", "rate"), [(r, x) for r, small, big in OTHERS for x in (small, big)])
def test_any_recipe_that_fits_gets_heated_rows(recipe: str, rate: float) -> None:
    v = aquilo.rows_for(StudioConfig(target_recipe=recipe, target_items_per_sec=rate, aquilo_heating="yes"))
    assert v is not None and v.items_per_sec >= rate
    assert heat.cold(v.entities) == [] and heat.unfed(v) == []
    assert v.tile_width <= aquilo.MOST_TILES and v.max_belt_load_pct <= 100.0


def test_two_fluids_never_share_a_pipe() -> None:
    """Their runs stood in rows next to each other in the first tall shape."""
    for recipe, rate in (("sulfur", 4.0), ("heavy-oil-cracking", 30.0), ("solid-fuel-from-ammonia", 2.0)):
        v = aquilo.rows_for(StudioConfig(target_recipe=recipe, target_items_per_sec=rate, aquilo_heating="yes"))
        pipes = {(e.x, e.y): e for e in v.entities if e.role == "pipe"}
        open_to = {t: {(0, -1), (1, 0), (0, 1), (-1, 0)} if e.name == "pipe" else {e.direction.dx_dy()} for t, e in pipes.items()}
        named = {t: e.icon_name for t, e in pipes.items() if e.icon_name}
        for start, fluid in named.items():
            seen, todo = {start}, [start]
            while todo:
                x, y = todo.pop()
                for dx, dy in open_to[x, y]:
                    n = x + dx, y + dy
                    if n in pipes and n not in seen and (-dx, -dy) in open_to[n]:
                        seen.add(n)
                        todo.append(n)
                if pipes[x, y].name == "pipe-to-ground":  # through the tunnel to its other mouth
                    dx, dy = pipes[x, y].direction.dx_dy()
                    for k in range(1, 11):
                        other = pipes.get((x - dx * k, y - dy * k))
                        if other is not None and other.name == "pipe-to-ground" and other.direction.dx_dy() == (-dx, -dy):
                            n = x - dx * k, y - dy * k
                            if n not in seen:
                                seen.add(n)
                                todo.append(n)
                            break
            assert {named[t] for t in seen if t in named} == {fluid}, (recipe, fluid)


def test_an_order_for_aquilo_gets_the_heated_rows() -> None:
    req = SimRequest(config=StudioConfig(target_recipe="lithium", target_items_per_sec=1.0), auto_verify_oracle=False, save_result=False)
    sim = SESSION_MANAGER.get_sim(SESSION_MANAGER.start_simulation(req))
    for _ in range(600):
        if sim.status not in ("running", "verifying"):
            break
        time.sleep(0.1)
    assert sim.status == "converged", sim.event_log
    (v,) = sim.variants
    assert v.planet == heat.AQUILO and v.heat_mw > 0 and not any(e.name == "roboport" for e in v.entities)
    assert any("Not tested" in line for line in sim.event_log)


@pytest.mark.skipif(not oracle_available(), reason="Factorio is not installed")
@pytest.mark.parametrize(("recipe", "rate"), [
    *((r, small) for r, small, _ in ORDERS),
    ("cryogenic-science-pack", 1.0),  # froze 7 buildings when one spine fed the heat of every row
    ("fluoroketone", 60.0),  # froze 32 the same way, and 3 after a warm-up of 4 minutes
])
def test_heated_rows_work_on_aquilo(recipe: str, rate: float) -> None:
    cfg, v = _order(recipe, rate)
    report = verify_variants_in_factorio([v], cfg, measure_ticks=max(PROOF_TICKS, ticks_for_rate(v.items_per_sec)))
    assert report["ok"], report["error"]
    (r,) = report["results"]
    assert (r["failed_placements"], r["frozen"], r["passed"]) == (0, 0, True), r["frozen_names"]
    assert reaches_rate(r["real_items_per_sec"], rate, recipe), r["real_items_per_sec"]


def test_a_full_row_says_what_its_lane_carries_not_what_its_machines_could() -> None:
    from bp_studio.models import QualityTier

    v = aquilo.rows_for(StudioConfig(target_recipe="ammonia-rocket-fuel", target_items_per_sec=5.0, belt_tier="transport-belt", quality=QualityTier.LEGENDARY))
    assert v is not None and 5.0 <= v.items_per_sec and v.max_belt_load_pct <= 100.0  # was 100.8


@pytest.mark.game
@pytest.mark.skipif(not oracle_available(), reason="Factorio is not installed")
@pytest.mark.parametrize(("recipe", "rate"), [
    ("electronic-circuit", 2.0), ("inserter", 2.0), ("advanced-circuit", 0.5), ("processing-unit", 0.3), ("sulfur", 4.0),
    ("heavy-oil-cracking", 30.0),
])
def test_the_tall_rows_work_on_aquilo(recipe: str, rate: float) -> None:
    cfg = StudioConfig(target_recipe=recipe, target_items_per_sec=rate, aquilo_heating="yes")
    v = aquilo.rows_for(cfg)
    report = verify_variants_in_factorio([v], cfg, measure_ticks=max(PROOF_TICKS, ticks_for_rate(v.items_per_sec)))
    assert report["ok"], report["error"]
    (r,) = report["results"]
    assert (r["failed_placements"], r["frozen"], r["passed"]) == (0, 0, True), r["frozen_names"]
    assert reaches_rate(r["real_items_per_sec"], rate, recipe), r["real_items_per_sec"]


# ---- a whole line as a book of heated pages (aquilo_book.py) ----


def _line(recipe: str, rate: float, **more: object) -> aquilo_book.Line:
    line = aquilo_book.line_for(StudioConfig(target_recipe=recipe, target_items_per_sec=rate, aquilo_heating="yes", **more))
    assert line is not None
    return line


BOOKS = [("lithium-plate", 1.0), ("cryogenic-science-pack", 1.0), ("cryogenic-science-pack", 2.9), ("fusion-power-cell", 1.0),
         ("railgun-ammo", 1.0), ("supercapacitor", 0.5)]


@pytest.mark.parametrize(("recipe", "rate"), BOOKS)
def test_every_page_gives_at_least_what_the_later_pages_take(recipe: str, rate: float) -> None:
    line = _line(recipe, rate)
    assert line.blocks[-1]["total"] == pytest.approx(rate) and line.pages[-1].items_per_sec * line.blocks[-1]["copies"] >= rate
    for b, v in zip(line.blocks, line.pages):
        assert heat.cold(v.entities) == [] and heat.unfed(v) == [] and v.planet == heat.AQUILO
        assert all(n["from"] is None or n["from"] < b["number"] for n in b["needs"])  # in the order of building
        taken = sum(n["need"] for c in line.blocks for n in c["needs"] if n["from"] == b["number"])
        assert v.items_per_sec * b["copies"] >= taken * (1.0 if b["last"] else 1.04), (b["item"], taken)


def test_a_step_without_a_page_is_brought_and_what_only_it_would_take_is_not_made() -> None:
    rail = _line("railgun-ammo", 1.0)
    assert rail.missing == ["explosives"]  # coal is not on Aquilo
    assert [b["item"] for b in rail.blocks] == ["copper-cable", "railgun-ammo"]
    brought = [n for n in rail.blocks[-1]["needs"] if n["missing"]]
    assert [n["name"] for n in brought] == ["explosives"] and brought[0]["from"] is None
    assert not is_made_there("explosives") and is_made_there("copper-cable")


def is_made_there(recipe: str) -> bool:
    """Is this step made on Aquilo?"""
    cfg = StudioConfig(target_recipe=recipe, target_items_per_sec=1.0)
    return aquilo_book.made_there(solve_production_dag(cfg).stages[-1])


def test_a_line_of_one_step_and_a_step_without_a_shape_make_no_book() -> None:
    for recipe in ("lithium", "cryogenic-plant", "rocket-part"):  # one step; no heated rows for the last step
        cfg = StudioConfig(target_recipe=recipe, target_items_per_sec=1.0, aquilo_heating="yes")
        assert aquilo_book.line_for(cfg) is None, recipe


def test_what_the_player_brings_gets_no_page() -> None:
    line = _line("cryogenic-science-pack", 1.0, supply=SupplyChoices(external_items=["lithium-plate"]))
    assert "lithium-plate" not in [b["item"] for b in line.blocks] and "lithium-plate" not in line.missing
    plate = next(n for n in line.blocks[-1]["needs"] if n["name"] == "lithium-plate")
    assert plate["from"] is None and not plate["missing"]


@pytest.mark.parametrize("lang", ["en", "pl", "de", "fr", "es-ES", "pt-BR", "ja", "zh-CN"])
def test_every_page_says_what_it_is_and_fits_what_the_game_shows(lang: str) -> None:
    for recipe, rate in BOOKS:
        line = _line(recipe, rate)
        cfg = StudioConfig(target_recipe=recipe, target_items_per_sec=rate)
        whole = book_text(line.blocks, cfg, lang)
        assert len(whole.encode()) <= 500 and "…" not in whole, (lang, recipe)
        for b in line.blocks:
            text = block_text(b, len(line.blocks), lang)
            assert len(text.encode()) <= 500, (lang, recipe, b["item"])  # the game cuts the rest off
            assert f"{b['number']}/{len(line.blocks)}" in text and "MW" in text
            for need in b["needs"]:
                assert f"={need['name']}]" in text, (lang, b["item"], need["name"])
    assert TEXT[lang]["page"] != TEXT["en"]["page"] or lang == "en"


def test_an_order_for_a_whole_line_gets_a_book() -> None:
    req = SimRequest(config=StudioConfig(target_recipe="cryogenic-science-pack", target_items_per_sec=1.0), auto_verify_oracle=False, save_result=False)
    sim = SESSION_MANAGER.get_sim(SESSION_MANAGER.start_simulation(req))
    for _ in range(600):
        if sim.status not in ("running", "verifying"):
            break
        time.sleep(0.1)
    assert sim.status == "converged", sim.event_log
    n = len(sim.book)
    assert n == 7 and [v.path_name.split()[0] for v in sim.variants] == [f"{k}/{n}" for k in range(1, n + 1)]
    assert len({v.variant_id for v in sim.variants}) == n
    book = decode(server.api_sim_book(sim.sim_id, "pl")["book_string"])["blueprint_book"]
    assert len(book["blueprints"]) == n and "Akwilo" in book["description"]
    assert all(b["blueprint"]["description"].startswith("Akwilo, strona") for b in book["blueprints"])
    one = decode(server.api_sim_blueprint(sim.sim_id, 1, sim.version, "en")["blueprint_string"])["blueprint"]
    assert one["description"].startswith("Aquilo, page 2/7") and one["label"].startswith("2/7 ")
    steps = _heated_steps(sim, True)
    assert len(steps["steps"]) == n and all(s["blueprint"].startswith("0") for s in steps["steps"]) and steps["blueprint"].startswith("0")
    kept = saves.save(sim.variants[0], sim.req.model_dump(mode="json"), [], book=bundle(sim, "pl"))
    opened = server.api_saved(kept["id"])
    assert len(opened["layouts"]) == n and opened["save"]["book"][0]["heat_mw"] > 0 and opened["book_string"].startswith("0")


# The books measured on Aquilo: two steps; many steps with fluids between the pages; a step that is brought
GAME_BOOKS = [("lithium-plate", 1.0), ("fusion-power-cell", 0.5), ("cryogenic-science-pack", 1.0), ("supercapacitor", 0.5)]


@pytest.mark.game
@pytest.mark.skipif(not oracle_available(), reason="Factorio is not installed")
@pytest.mark.parametrize(("recipe", "rate"), GAME_BOOKS)
def test_every_page_of_a_book_works_on_aquilo(recipe: str, rate: float) -> None:
    line = _line(recipe, rate)
    cfg = StudioConfig(target_recipe=recipe, target_items_per_sec=rate)
    # Ten minutes: cryogenic plants that all started together hand out in batches, and the last one, not yet done, is
    # missing from any window. 30 of them, working all the time: 1.008/s over 4 minutes, 1.05 over 10, 1.067 over 30
    ticks = 36_000
    report = verify_variants_in_factorio(line.pages, cfg, measure_ticks=ticks, timeout_sec=600.0, own=line.configs)
    assert report["ok"], report["error"]
    for v, r in zip(line.pages, report["results"]):
        print(f"BOOK {recipe} {v.path_name} plan {v.items_per_sec} real {r['real_items_per_sec']} frozen {r['frozen']} "
              f"cold {r.get('heat_min')} mw {v.heat_mw}")
        assert (r["variant_id"], r["failed_placements"], r["frozen"]) == (v.variant_id, 0, 0), r["frozen_names"]
        assert reaches_rate(r["real_items_per_sec"], v.items_per_sec, line.configs[v.variant_id].target_recipe), (v.path_name, r["real_items_per_sec"])


# More single steps measured on the planet: other machines, other numbers of solids and fluids, two things made
MORE_STEPS = [
    ("ammoniacal-solution-separation", 5.0), ("battery", 1.0), ("concrete", 2.0), ("engine-unit", 1.0), ("electric-engine-unit", 1.0),
    ("rocket-fuel", 1.0), ("explosives", 1.0), ("chemical-science-pack", 1.0), ("copper-cable", 8.0), ("sulfuric-acid", 50.0),
    ("lubricant", 30.0), ("holmium-solution", 100.0), ("ice-melting", 40.0), ("carbon", 1.0), ("tungsten-carbide", 1.0),
    ("solar-panel", 1.0), ("speed-module-3", 0.1), ("steel-plate", 2.0), ("foundation", 0.5), ("tesla-ammo", 0.5),
    ("steam-condensation", 40.0),
]


@pytest.mark.parametrize(("recipe", "rate"), MORE_STEPS)
def test_more_single_steps_have_heated_rows(recipe: str, rate: float) -> None:
    v = aquilo.rows_for(StudioConfig(target_recipe=recipe, target_items_per_sec=rate, aquilo_heating="yes"))
    assert v is not None and v.items_per_sec >= rate and heat.cold(v.entities) == [] and heat.unfed(v) == []


@pytest.mark.game
@pytest.mark.skipif(not oracle_available(), reason="Factorio is not installed")
@pytest.mark.parametrize(("recipe", "rate"), MORE_STEPS)
def test_more_single_steps_work_on_aquilo(recipe: str, rate: float) -> None:
    cfg = StudioConfig(target_recipe=recipe, target_items_per_sec=rate, aquilo_heating="yes")
    v = aquilo.rows_for(cfg)
    report = verify_variants_in_factorio([v], cfg, measure_ticks=max(PROOF_TICKS, ticks_for_rate(v.items_per_sec)))
    assert report["ok"], report["error"]
    (r,) = report["results"]
    print(f"STEP {recipe} {v.tile_width}x{v.tile_height} plan {v.items_per_sec} real {r['real_items_per_sec']} frozen {r['frozen']} "
          f"cold {r.get('heat_min')} mw {v.heat_mw}")
    assert (r["failed_placements"], r["frozen"], r["passed"]) == (0, 0, True), r["frozen_names"]
    assert reaches_rate(r["real_items_per_sec"], rate, recipe), r["real_items_per_sec"]
