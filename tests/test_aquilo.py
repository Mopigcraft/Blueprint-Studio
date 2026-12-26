"""Aquilo: layouts made to be heated are tested on the planet itself, where what has no heat next to it freezes."""

from __future__ import annotations

import time

import pytest

from bp_studio import aquilo, heat
from bp_studio.exporter import to_draftsman_blueprint
from bp_studio.models import BlueprintVariant, Direction21, PlacedEntity, StudioConfig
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
    assert aquilo.wanted(cfg)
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


def test_what_has_no_heated_rows_is_left_to_the_usual_search() -> None:
    assert aquilo.rows_for(StudioConfig(target_recipe="lithium-plate", target_items_per_sec=40.0)) is None  # too many rows
    assert not aquilo.wanted(StudioConfig(target_recipe="iron-gear-wheel", target_items_per_sec=1.0))  # stands anywhere
    assert not aquilo.wanted(StudioConfig(target_recipe="quantum-processor", target_items_per_sec=1.0))  # Aquilo, no rows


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
