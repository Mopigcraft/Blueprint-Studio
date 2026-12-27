"""Recipes of one planet, the production diagram and what the drawing shows."""

from __future__ import annotations

from pathlib import Path
import re

import pytest

from bp_studio.catalog import RECIPES, get_fluidbox_ports, get_recipe, port_fluid
from bp_studio.flow import check_fluids
from bp_studio.graph import drawing_extras, production_graph
from bp_studio.models import BeaconStrategy, BlueprintVariant, Direction21, PlacedEntity, StudioConfig, SupplyChoices
from bp_studio.oracle import game_notes, oracle_available, reaches_rate, surface_for, verify_variants_in_factorio
from bp_studio.planner import (
    HOME_OF, ONLY_FROM, PLANET_BASE_INPUTS, PLANETS, inspect_recipe_supply, on_one_planet, planet_conflict, planet_note, planets_for, settled,
    solve_production_dag,
)
from bp_studio.rows_engine import _build_variant_from_params
from bp_studio.vlsi_bridge import run_rust_vlsi


def _factory(recipe: str, rate: float, preset: str) -> tuple[StudioConfig, BlueprintVariant]:
    cfg = StudioConfig(target_recipe=recipe, target_items_per_sec=rate, supply=SupplyChoices(planet_preset=preset))
    v, _ = _build_variant_from_params(
        cfg=cfg, beacon_strategy=BeaconStrategy.NONE, pack_mode="compact_strip", use_substation=True, beacon_stride=4,
        beacon_offset=0, machine_gap=0, path_name="Test", path_tagline="Test", variant_id="test",
    )
    assert v is not None
    return cfg, v


def test_test_ground_has_the_conditions_of_the_planet() -> None:
    _, home = _factory("electronic-circuit", 1.0, "nauvis_main_bus")
    assert surface_for(home) == []
    _, science = _factory("metallurgic-science-pack", 0.2, "direct_only")
    assert {"property": "pressure", "value": 4000} in surface_for(science)


@pytest.mark.skipif(not oracle_available(), reason="Factorio is not installed")
def test_recipe_of_vulcanus_runs_in_factorio() -> None:
    # Steam from acid needs the air pressure of Vulcanus
    cfg = StudioConfig(target_recipe="steam-condensation", target_items_per_sec=30, supply=SupplyChoices(planet_preset="vulcanus_raw_planet"))
    v = run_rust_vlsi(cfg, BeaconStrategy.NONE, "optimize_space", 2000, 4)[0][0]
    result = verify_variants_in_factorio([v], cfg, measure_ticks=1800)["results"][0]
    assert result["real_items_per_sec"] >= 30


def test_water_must_not_leak_into_the_pipe_of_another_fluid() -> None:
    def pipe(x: int, y: int, fluid: str) -> PlacedEntity:
        return PlacedEntity(name="pipe", x=x, y=y, direction=Direction21.NORTH, role="pipe", fluid_name=fluid)

    # A plant with one fluid on a side lets it out of both connections there
    plant = PlacedEntity(name="chemical-plant", x=0, y=0, width=3, height=3, recipe="steam-condensation", role="primary")
    (x1, y1, _), (x2, y2, _) = get_fluidbox_ports("chemical-plant", 0, 0, 0, "output")
    assert check_fluids([plant, pipe(x1, y1, "water")]) == []
    assert check_fluids([plant, pipe(x1, y1, "water"), pipe(x2, y2, "light-oil")]) == ["a pipe mixes light-oil and water"]


def test_production_diagram_goes_from_inputs_to_the_product() -> None:
    _, v = _factory("advanced-circuit", 0.5, "vulcanus_raw_planet")
    graph = production_graph(v)
    nodes = {n["id"]: n for n in graph["nodes"]}
    assert {n["item"] for n in nodes.values() if n["kind"] == "input"} == set(v.raw_inputs_per_sec)
    assert {n["item"] for n in nodes.values() if n["kind"] == "stage"} == {s.item_name for s in v.stages}
    assert all(nodes[e["from"]]["column"] < nodes[e["to"]]["column"] for e in graph["edges"])
    product = max(nodes.values(), key=lambda n: n["column"])
    assert product["item"] == "advanced-circuit"
    for n in nodes.values():
        if n["kind"] == "input":
            assert n["rate"] == pytest.approx(v.raw_inputs_per_sec[n["item"]], rel=0.05)


def test_machines_tell_their_fluids_and_module_slots() -> None:
    _, v = _factory("battery", 1.0, "direct_only")
    plants = [x for e, x in zip(v.entities, drawing_extras(v)) if e.recipe == "battery"]
    assert plants and all(x["slots"] == 3 for x in plants)
    assert all({f["item"] for f in x["fluids"]} == {"sulfuric-acid"} for x in plants)


@pytest.mark.parametrize("recipe", ["artillery-shell", "processing-unit", "chemical-science-pack", "utility-science-pack"])
def test_molten_bus_differs_from_the_raw_planet_only_by_the_lava(recipe: str) -> None:
    def preview(preset: str) -> tuple[set[str], set[str]]:
        p = inspect_recipe_supply(recipe, SupplyChoices(planet_preset=preset))  # type: ignore[arg-type]
        return set(p["preview_external_inputs"]), set(p["preview_stages"])

    (raw_in, raw_made), (molten_in, molten_made) = preview("vulcanus_raw_planet"), preview("vulcanus_molten_bus")
    metals = {"molten-iron", "molten-copper"}
    assert raw_in - molten_in <= {"lava", "calcite"} and molten_in - raw_in <= metals and molten_in & metals
    assert molten_made == {r for r in raw_made if "from-lava" not in r}


@pytest.mark.parametrize("preset", ["vulcanus_raw_planet", "vulcanus_molten_bus", "nauvis_molten_bus", "nauvis_main_bus"])
def test_every_factory_can_stand_on_one_planet(preset: str) -> None:
    """A fusion reactor (Aquilo) made its water from acid (Vulcanus): the game refused the recipe and it made 0/s."""
    from draftsman.data import recipes

    for name, spec in RECIPES.items():
        if spec.problem or not recipes.raw.get(name, {}).get("surface_conditions"):
            continue
        dag = solve_production_dag(StudioConfig(target_recipe=name, target_items_per_sec=0.05, supply=SupplyChoices(planet_preset=preset)))
        assert on_one_planet(*{s.recipe.name for s in dag.stages}), name


def test_water_for_a_product_of_aquilo_comes_from_outside() -> None:
    supply = SupplyChoices(planet_preset="vulcanus_raw_planet")
    made = {s.item_name for s in solve_production_dag(StudioConfig(target_recipe="fusion-reactor", target_items_per_sec=0.05, supply=supply)).stages}
    assert not made & {"water", "steam"}
    made = {s.item_name for s in solve_production_dag(StudioConfig(target_recipe="superconductor", target_items_per_sec=1.0, supply=supply)).stages}
    assert {"water", "steam"} <= made  # possible on Vulcanus, so as before


def test_a_refused_recipe_is_named() -> None:
    machines = [{"recipe": "acid-neutralisation", "samples": {"no_recipe": 60}}, {"recipe": "plastic-bar", "samples": {"working": 60}}]
    (line,) = game_notes({"results": [{"machines": machines}]})
    assert "acid-neutralisation" in line and "plastic-bar" not in line


def test_second_fluid_of_a_cryogenic_plant_has_the_last_inlet() -> None:
    """Measured in the game with every fluid at every inlet: with two fluids the first one has two of the three inlets."""
    two = ["fluorine", "ammonia"]
    at = {x: port_fluid(k, two, "input") for k, (x, _, _) in enumerate(get_fluidbox_ports("cryogenic-plant", 0, 0, 0, "input"))}
    assert at == {0: "fluorine", 2: "fluorine", 4: "ammonia"}
    assert [port_fluid(k, ["water"], "input") for k in range(3)] == ["water"] * 3
    assert [port_fluid(k, two, "input") for k in range(2)] == two  # machines with two inlets

    x, y, _ = get_fluidbox_ports("cryogenic-plant", 0, 0, 0, "input")[2]
    plant = PlacedEntity(name="cryogenic-plant", x=0, y=0, width=5, height=5, recipe="fluoroketone", role="primary")
    wrong = PlacedEntity(name="pipe", x=x, y=y, role="pipe", fluid_name="ammonia")
    assert "a pipe mixes ammonia and fluorine" in check_fluids([plant, wrong])


@pytest.mark.parametrize("recipe,planet,fluids", [
    ("fusion-reactor", "aquilo", ["lava"]),
    ("cryogenic-plant", "aquilo", ["lava"]),
    ("lightning-rod", "fulgora", ["lava"]),
    ("biochamber", "gleba", ["lava"]),
])
def test_a_source_of_another_planet_is_told_and_a_better_one_offered(recipe: str, planet: str, fluids: list[str]) -> None:
    found = planet_conflict(recipe, SupplyChoices(planet_preset="vulcanus_raw_planet"))
    assert found and found["planets"] == [planet] and found["missing"] == fluids
    assert found["preset"] == ("fulgora_scrap_bus" if planet == "fulgora" else "nauvis_main_bus") and not found["vulcanus_sources"]
    assert planet_conflict(recipe, SupplyChoices(planet_preset=found["preset"])) is None


def test_vulcanus_sources_with_a_fluid_of_aquilo_are_told() -> None:
    found = planet_conflict("lithium-plate", SupplyChoices(planet_preset="vulcanus_raw_planet"))
    assert found and found["vulcanus_sources"] and found["missing"] == ["lithium-brine"] and found["missing_from"] == ["aquilo"]
    assert planet_conflict("lithium-plate", SupplyChoices(planet_preset="nauvis_main_bus")) is None


@pytest.mark.parametrize("recipe,preset", [
    ("electronic-circuit", "vulcanus_raw_planet"),
    ("electronic-circuit", "vulcanus_molten_bus"),
    ("metallurgic-science-pack", "vulcanus_raw_planet"),
    ("fusion-reactor", "vulcanus_molten_bus"),  # water comes from outside by itself
    ("space-science-pack", "vulcanus_raw_planet"),  # made in space only: no planet to name
    ("cryogenic-science-pack", "nauvis_main_bus"),
])
def test_no_warning_when_the_choice_fits(recipe: str, preset: str) -> None:
    assert planet_conflict(recipe, SupplyChoices(planet_preset=preset)) is None


def test_supply_preview_says_the_conflict() -> None:
    from fastapi.testclient import TestClient

    from bp_studio.server import app

    with TestClient(app) as client:
        ask = lambda preset: client.post("/api/supply-preview", json={"recipe": "fusion-reactor", "supply": {"planet_preset": preset}}).json()
        bad, good = ask("vulcanus_raw_planet"), ask("nauvis_main_bus")
    assert bad["planet_conflict"]["missing"] == ["lava"] and bad["preview_external_inputs"]
    assert good["planet_conflict"] is None


def test_the_table_of_planets_is_the_game_s() -> None:
    from draftsman.data import planets, recipes, tiles

    assert set(PLANETS) == set(planets.raw)
    for name, has in PLANETS.items():
        for prop, value in planets.raw[name]["surface_properties"].items():
            assert has.get(prop, value) == value, (name, prop)
    made = {r["name"] for rec in recipes.raw.values() if rec.get("category") != "recycling" and not rec["name"].startswith("empty-")
            for r in rec.get("results") or []}
    for fluid, planet in ONLY_FROM.items():
        assert fluid not in made
        for name, data in planets.raw.items():
            settings = data["map_gen_settings"]["autoplace_settings"]
            here = {tiles.raw[t].get("fluid") for t in settings["tile"]["settings"] if t in tiles.raw}
            if fluid in here:
                assert name == planet


@pytest.mark.parametrize("path", sorted((Path(__file__).resolve().parents[1] / "src/bp_studio/static/lang").glob("*.js")), ids=lambda p: p.stem)
def test_every_language_has_the_words_of_the_warning(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    for key in ("planet_only", "planet_away", "planet_fix", "planet_on"):
        assert re.search(rf"^  {key}: ", text, re.M), key
    line = re.search(r"^  planet_on: \{.*?\}", text, re.M | re.S).group(0)
    assert all(f"{planet}: " in line for planet in PLANETS)


def test_scrap_of_fulgora_feeds_a_factory_there() -> None:
    """Only what recyclers give, the sea and the ice come in: no ore but holmium, no coal, no crude oil."""
    supply = SupplyChoices(planet_preset="fulgora_scrap_bus")
    for name in ("electromagnetic-science-pack", "supercapacitor", "electromagnetic-plant", "recycler", "accumulator", "sulfuric-acid", "rocket-part"):
        p = inspect_recipe_supply(name, supply)
        assert set(p["preview_external_inputs"]) <= PLANET_BASE_INPUTS["fulgora_scrap_bus"], name
        assert not {"iron-ore", "copper-ore", "coal", "crude-oil"} & set(p["preview_external_inputs"]), name
        assert p["planet_conflict"] is None and (not p["planet_note"] or p["planet_note"]["here"]), name


SOURCES = ["fulgora_scrap_bus", "nauvis_main_bus", "nauvis_molten_bus", "vulcanus_raw_planet", "vulcanus_molten_bus", "nauvis_raw_ores", "exact", "direct_only"]


def _bound_recipes() -> list[str]:
    from draftsman.data import recipes

    names = [n for n, r in RECIPES.items() if r.problem in ("", "untested") and r.listed and recipes.raw.get(n, {}).get("surface_conditions")]
    return [*names, "steam-condensation"]  # no condition of its own, but its steam has one


def test_every_pair_of_a_bound_recipe_and_a_set_of_sources_is_told_right() -> None:
    for name in _bound_recipes():
        for preset in SOURCES:
            supply = SupplyChoices(planet_preset=preset)  # type: ignore[arg-type]
            preview = inspect_recipe_supply(name, supply)
            planets = planets_for(preview["preview_stages"])
            home = HOME_OF.get(preset)
            far = [f for f in preview["preview_external_inputs"] if f in ONLY_FROM and ONLY_FROM[f] not in planets]
            impossible = not planets or bool(home and home not in planets) or bool(far)
            note, conflict = preview["planet_note"], preview["planet_conflict"]
            warned = bool(conflict) or bool(note and not note["here"])
            assert warned == impossible, (name, preset, planets, note, conflict)
            for offer in {(conflict or {}).get("preset"), (note or {}).get("preset")} - {None}:
                other = SupplyChoices(planet_preset=offer)
                there = inspect_recipe_supply(name, other)
                where = planets_for(there["preview_stages"])
                assert where and there["planet_conflict"] is None, (name, preset, offer)
                assert offer == "nauvis_main_bus" or HOME_OF[offer] in where, (name, preset, offer)


def test_a_stage_inside_binds_the_factory_too() -> None:
    note = planet_note("steam-condensation", SupplyChoices(planet_preset="nauvis_main_bus"))
    assert note and note["planets"] == ["vulcanus"] and not note["here"] and note["preset"] == "vulcanus_molten_bus"
    assert [w["recipe"] for w in note["why"]] == ["acid-neutralisation"]
    assert planet_note("electronic-circuit", SupplyChoices()) is None


@pytest.mark.parametrize("recipe", ["fusion-power-cell", "sulfur", "fusion-reactor", "coal-synthesis"])
def test_nothing_is_needed_to_make_itself(recipe: str) -> None:
    supply = SupplyChoices(planet_preset="exact")
    made = inspect_recipe_supply(recipe, supply)["preview_stages"]
    order = {get_recipe(n).results[0][0]: k for k, n in enumerate(made)}
    for n in made:  # inputs side first: nothing takes what is only made later
        assert all(order.get(i, -1) < order[get_recipe(n).results[0][0]] for i, _, _ in get_recipe(n).ingredients), (n, made)


def test_water_of_chosen_inputs_only_comes_from_outside() -> None:
    cfg = StudioConfig(target_recipe="fusion-power-cell", target_items_per_sec=0.5, supply=SupplyChoices(planet_preset="exact"))
    assert "water" in solve_production_dag(cfg).raw_inputs_per_sec
    assert "water" in settled(cfg).supply.external_items
    # nor from acid that would be made of the product just to get the water
    sulfur = inspect_recipe_supply("sulfur", SupplyChoices(planet_preset="exact"))
    assert "water" in sulfur["preview_external_inputs"] and "acid-neutralisation" not in sulfur["preview_stages"]


# -- molten metal away from Vulcanus (1.4.2) --
MELT = {"iron_source": "melt_ore", "copper_source": "melt_ore"}


@pytest.mark.parametrize("more", [{}, MELT], ids=["pipes", "ore"])
@pytest.mark.parametrize("recipe", ["electronic-circuit", "low-density-structure", "chemical-science-pack", "processing-unit", "steel-plate", "artillery-shell"])
def test_the_molten_bus_of_nauvis_casts_without_vulcanus(recipe: str, more: dict[str, str]) -> None:
    supply = SupplyChoices(planet_preset="nauvis_molten_bus", **more)
    p = inspect_recipe_supply(recipe, supply)
    made, brought = p["preview_stages"], set(p["preview_external_inputs"])
    assert any(r.startswith("casting-") for r in made)
    assert not {"acid-neutralisation", "steam-condensation", "simple-coal-liquefaction"} & set(made) and not any("from-lava" in r for r in made)
    assert "lava" not in brought and "nauvis" in planets_for(made)
    assert p["planet_conflict"] is None and (p["planet_note"] is None or p["planet_note"]["here"])
    if more:
        assert "calcite" in brought and brought & {"iron-ore", "copper-ore"} and not brought & {"molten-iron", "molten-copper"}
        assert {"iron-ore-melting", "copper-ore-melting"} & set(made)
    else:
        assert brought & {"molten-iron", "molten-copper"} and not any("melting" in r for r in made)


def test_water_and_oil_of_the_molten_bus_are_the_usual_ones() -> None:
    p = inspect_recipe_supply("sulfur", SupplyChoices(planet_preset="nauvis_molten_bus"))
    assert p["preview_stages"] == ["sulfur"] and set(p["preview_external_inputs"]) == {"water", "petroleum-gas"}


def test_melting_ore_works_with_every_set_of_sources() -> None:
    for preset in ("nauvis_main_bus", "nauvis_molten_bus", "nauvis_raw_ores"):
        made = inspect_recipe_supply("iron-gear-wheel", SupplyChoices(planet_preset=preset, iron_source="melt_ore"))["preview_stages"]
        assert made == ["iron-ore-melting", "casting-iron-gear-wheel"], preset
    lava = inspect_recipe_supply("iron-gear-wheel", SupplyChoices(planet_preset="nauvis_main_bus", iron_source="lava"))["preview_stages"]
    assert lava == ["molten-iron-from-lava", "casting-iron-gear-wheel"]


def test_the_bus_of_vulcanus_offers_the_one_that_works_elsewhere() -> None:
    note = planet_note("processing-unit", SupplyChoices(planet_preset="vulcanus_molten_bus"))
    assert note and note["here"] and note["preset"] == "nauvis_molten_bus"  # only its water and oil keep it on Vulcanus
    tied = planet_note("metallurgic-science-pack", SupplyChoices(planet_preset="vulcanus_molten_bus"))
    assert tied and tied["here"] and tied["preset"] is None  # the product itself is of Vulcanus


@pytest.mark.game
@pytest.mark.skipif(not oracle_available(), reason="Factorio is not installed")
@pytest.mark.parametrize("recipe,rate,more", [("iron-gear-wheel", 10.0, {}), ("iron-gear-wheel", 10.0, MELT), ("electronic-circuit", 5.0, {})],
                         ids=["pipes", "ore", "circuits"])
def test_casting_on_nauvis_in_factorio(recipe: str, rate: float, more: dict[str, str], tmp_path: Path) -> None:
    import time

    from bp_studio.search_state import SimRequest
    from bp_studio.sessions import StudioSessionManager

    cfg = StudioConfig(target_recipe=recipe, target_items_per_sec=rate, supply=SupplyChoices(planet_preset="nauvis_molten_bus", **more))
    manager = StudioSessionManager()
    sim = manager.get_sim(manager.start_simulation(SimRequest(config=cfg, max_time_sec=20, save_result=False, warm_start=False, cells_dir=str(tmp_path))))
    assert sim is not None
    end = time.monotonic() + 240
    while sim.status in ("running", "verifying") and time.monotonic() < end:
        time.sleep(0.5)
    assert sim.status == "converged", (sim.status, sim.error)
    best = sim.variants[0]
    print(f"  [molten bus, Nauvis] {recipe}: planned {best.items_per_sec:.2f}/s, measured {best.real_items_per_sec}/s, {best.tile_width}x{best.tile_height}, "
          f"{sorted({e.recipe for e in best.entities if e.recipe})}")
    assert any((e.recipe or "").startswith("casting-") for e in best.entities)
    assert surface_for(best) == [] or all(PLANETS["nauvis"].get(c["property"]) == c["value"] for c in surface_for(best))
    assert reaches_rate(best.real_items_per_sec or 0.0, rate)
