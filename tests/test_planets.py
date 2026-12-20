"""Recipes of one planet, the production diagram and what the drawing shows."""

from __future__ import annotations

import pytest

from bp_studio.catalog import get_fluidbox_ports
from bp_studio.flow import check_fluids
from bp_studio.graph import drawing_extras, production_graph
from bp_studio.models import BeaconStrategy, BlueprintVariant, Direction21, PlacedEntity, StudioConfig, SupplyChoices
from bp_studio.oracle import oracle_available, surface_for, verify_variants_in_factorio
from bp_studio.planner import inspect_recipe_supply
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
