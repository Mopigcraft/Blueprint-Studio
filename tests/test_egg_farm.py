"""Agricultural science from bioflux and water: the block breeds its own pentapod eggs (`egg_farm.py`)."""

import pytest

from bp_studio import own
from bp_studio.auditor import audit_variant
from bp_studio.catalog import RECIPES
from bp_studio.egg_farm import EGG, EGG_BELT, FEED, FULL, LANE_FULL, SCIENCE, SPARE_EGGS, _settings, _sized, first_start
from bp_studio.bus import ways_along_bus
from bp_studio.exporter import export_blueprint_string, first_fill_note
from bp_studio.loops import is_loop, self_feeding
from bp_studio.models import BlueprintVariant, StudioConfig
from bp_studio.module_search import whole_patterns
from bp_studio.modules import module_config, tidied
from bp_studio.oracle import _detect_io_ports, oracle_available, verify_variants_in_factorio
from bp_studio.pieces import Piece, rotate
from bp_studio.planner import inspect_recipe_supply, solve_production_dag
from bp_studio.rivals import decode

in_game = pytest.mark.skipif(not oracle_available(), reason="Factorio is not installed")


def _cfg(rate: float, modules: str = "none", **more) -> StudioConfig:
    return StudioConfig(target_recipe=SCIENCE, target_items_per_sec=rate, module_preset=modules, **more)


def _count(v: BlueprintVariant, recipe: str) -> int:
    return sum(e.recipe == recipe for e in v.entities)


SLOW = {"belt_tier": "transport-belt", "inserter_tier": "inserter"}
RED = {"belt_tier": "fast-transport-belt", "inserter_tier": "fast-inserter", "pole_type": "small-electric-pole"}


def test_the_plan_takes_bioflux_and_water():
    dag = solve_production_dag(_cfg(0.5))
    assert [s.recipe.name for s in dag.stages] == [FEED, EGG, SCIENCE]
    assert set(dag.raw_inputs_per_sec) == {"bioflux", "water"} and not dag.byproducts_per_sec
    assert dag.raw_inputs_per_sec["bioflux"] > 0.5 / 1.5  # one for every pack, and the nutrients
    assert is_loop(SCIENCE) and not RECIPES[SCIENCE].problem
    assert RECIPES[EGG].problem == "spoils"  # eggs alone are still not offered: they would wait on the way out
    seen = inspect_recipe_supply(SCIENCE)
    assert seen["intermediates"] == [] and seen["planet_note"]["planets"] == ["gleba"]


@pytest.mark.parametrize("rate,modules,gear", [(0.05, "none", SLOW), (0.15, "none", {}), (0.3, "none", RED), (0.8, "none", {}), (1.1, "max_prod_speed_beacons", {})])
def test_the_block_is_whole(rate, modules, gear):
    cfg = _cfg(rate, modules, **gear)
    v = whole_patterns(cfg)[0]
    taken = [(x, y) for e in v.entities for x in range(e.x, e.x2) for y in range(e.y, e.y2)]
    assert len(taken) == len(set(taken)) and not v.flow_problems
    assert tidied(v, cfg) is v
    assert _count(v, FEED) == 1 and _count(v, EGG) >= 1
    # Every egg machine lays its eggs ahead of the arm it eats with: it feeds itself first
    for m in (e for e in v.entities if e.recipe == EGG):
        out, back = (next(e for e in v.entities if (e.x, e.y) == (m.x + dx, m.y + 3)) for dx in (0, 2))
        assert out.direction == 0 and back.direction == 8 and out.hand == back.hand == 1 and not out.filters
    # The belt with the eggs is the slow one whatever was asked for, and ends at the arm of the tower
    assert {e.name for e in v.entities if "belt" in e.name and e.y == m.y + 5} == {EGG_BELT}
    assert sum(e.name == "heating-tower" for e in v.entities) == 1


def test_one_science_machine_alone_missed_eggs():
    """0.3/s instead of 0.5/s: the eggs of several machines come in bunches, and what one arm misses the next one gets."""
    for cfg in (_cfg(0.3, **RED), _cfg(0.5), _cfg(0.6, "max_prod_speed_beacons")):
        v = whole_patterns(cfg)[0]
        assert _count(v, EGG) == 1 or _count(v, SCIENCE) >= 2


def test_the_nutrients_suffice_for_the_full_appetite():
    """With fast arms and late research the egg machines ate everything; the last science machine starved with an egg
    inside, and it hatched (2 in the game, at 0.3/s on yellow belts). Now such a rate needs two blocks."""
    slow = {"belt_tier": "transport-belt", "inserter_tier": "fast-inserter"}
    assert whole_patterns(_cfg(0.3, **slow)) == [] and whole_patterns(_cfg(0.15, **slow))
    assert whole_patterns(_cfg(2.0)) == []
    for rate in (0.15, 0.5, 1.0, 1.25):
        f = _sized(_settings(_cfg(rate)))
        assert f.appetite <= 30 * LANE_FULL
        assert f.eggs.output_per_sec_each * f.eggs_run * f.eggs.machine_count * f.science.effective_productivity >= rate * SPARE_EGGS * 0.999


def test_the_chest_holds_the_science_back_in_the_string():
    cfg = _cfg(0.8)
    v = whole_patterns(cfg)[0]
    bp = decode(export_blueprint_string(v, cfg))["blueprint"]
    by_id = {e["entity_number"]: e for e in bp["entities"]}
    held = {n for n, e in by_id.items() if e.get("control_behavior", {}).get("circuit_enabled")}
    assert len(held) == 2 * _count(v, SCIENCE)
    for n in held:
        assert by_id[n]["override_stack_size"] == 1 and by_id[n]["control_behavior"]["circuit_condition"]["constant"] == FULL == 20
    # One red net: the chest and every arm that brings eggs to the science
    net = {next(n for n, e in by_id.items() if e["name"] == "steel-chest")}
    red = [(a, b) for a, k, b, _ in bp["wires"] if k == 1]
    for _ in red:
        net |= {n for pair in red if net & set(pair) for n in pair}
    assert net >= held and len(net) == len(held) + 1


def test_the_player_is_told_what_goes_in_by_hand():
    cfg = _cfg(0.8)
    v = whole_patterns(cfg)[0]
    said = self_feeding(v)
    assert said == first_start(v) and said["farm"] and said["total"] == _count(v, EGG) and said["feeders"] == 1
    note = first_fill_note(v)
    assert "1 pentapod-egg" in note and "10 nutrients" in note
    text = decode(export_blueprint_string(v, cfg))["blueprint"]["description"]
    assert note in text and len(text.encode()) <= 500  # the game cuts off the rest
    assert not [f for f in audit_variant(v, cfg).findings if f.rule.startswith(("Machine Utilization", "Beacon"))]


def test_our_own_block_is_refused_as_a_players_blueprint():
    cfg = _cfg(0.5)
    with pytest.raises(own.Refused) as why:
        own.ask(own.read(export_blueprint_string(whole_patterns(cfg)[0], cfg)))
    assert why.value.code == "unknown_things"  # the heating tower: refused before anything is counted


def _three_blocks() -> tuple[StudioConfig, BlueprintVariant]:
    whole = _cfg(3.0, "max_prod_speed_beacons")
    one = module_config(whole, 3)
    return whole, next(iter(ways_along_bus(whole_patterns(one)[0], 3, one)))


def test_blocks_side_by_side_keep_their_wires_and_only_the_outer_ends():
    """The bus turns the blocks. The wires kept their old way (no string could be made), and the old entries of every
    block were still counted as entries of the factory."""
    whole, v = _three_blocks()
    at = {(e.x, e.y): e.name for e in v.entities}
    wires = [at.get((e.x + dx, e.y + dy)) for e in v.entities if e.condition for dx, dy in e.condition["wire"]]
    assert len(wires) == 2 * _count(v, SCIENCE) and wires.count("steel-chest") == 3 and set(wires) == {"steel-chest", "long-handed-inserter"}
    into, out = _detect_io_ports(v, whole)
    assert sorted(p["name"] for p in into) == ["bioflux", "water"] and len(out) == 1
    assert self_feeding(v)["total"] == _count(v, EGG) and self_feeding(v)["feeders"] == 3
    assert export_blueprint_string(v, whole)


def test_four_quarter_turns_change_nothing():
    for recipe, rate in ((SCIENCE, 0.8), ("coal-liquefaction", 5.0)):
        c = StudioConfig(target_recipe=recipe, target_items_per_sec=rate, module_preset="none", beacon_strategy="none")
        v = whole_patterns(c)[0]
        turned = p = Piece(v.entities, v.tile_width, v.tile_height, [], [])
        for _ in range(4):
            turned = rotate(turned)
            for e in turned.entities:  # the pump finds its tank, the arm its chest
                if e.condition and "tank" in e.condition:
                    dx, dy = e.condition["tank"]
                    assert any((t.x, t.y, t.name) == (e.x + dx, e.y + dy, "storage-tank") for t in turned.entities)
        assert turned.entities == p.entities


def _run(todo: list[StudioConfig], **more) -> list[dict]:
    """Research goes by the last one, so only the same gear in one run."""
    vs = [whole_patterns(c)[0].model_copy(update={"variant_id": str(k)}) for k, c in enumerate(todo)]
    rep = verify_variants_in_factorio(vs, todo[-1], own={str(k): c for k, c in enumerate(todo)}, **more)
    assert rep["ok"], rep["error"]
    return sorted(rep["results"], key=lambda r: r["variant_id"])


@in_game
@pytest.mark.parametrize("modules,rates,pasted", [("none", (0.15, 0.5, 1.25), False), ("max_prod_speed_beacons", (0.15, 0.6, 1.1), True)])
def test_in_the_game_nothing_hatches(modules, rates, pasted):
    """Measured, then 20 minutes with nobody taking the packs (an egg lives 15), then measured again. Once from the string."""
    todo = [_cfg(r, modules) for r in rates]
    for cfg, r in zip(todo, _run(todo, measure_ticks=18_000, timeout_sec=600.0, pasted=pasted)):
        assert not r["failed_names"] and r["hatched"] == 0 and r["oldest_egg"] < 0.5
        assert r["real_items_per_sec"] >= cfg.target_items_per_sec * 0.97
        assert r["after_standstill_per_sec"] >= cfg.target_items_per_sec * 0.97


@in_game
def test_in_the_game_with_slow_gear():
    """The cases that once gave too little: one science machine that missed eggs."""
    for gear, rates in ((SLOW, (0.05,)), (RED, (0.3,))):
        todo = [_cfg(r, **gear) for r in rates]
        for cfg, r in zip(todo, _run(todo, measure_ticks=18_000, timeout_sec=600.0)):
            assert r["hatched"] == 0 and min(r["real_items_per_sec"], r["after_standstill_per_sec"]) >= cfg.target_items_per_sec * 0.97


@in_game
def test_in_the_game_three_blocks_on_one_belt():
    whole, v = _three_blocks()
    r = verify_variants_in_factorio([v], whole, measure_ticks=18_000, timeout_sec=600.0, pasted=True)["results"][0]
    assert not r["failed_names"] and r["hatched"] == 0
    assert min(r["real_items_per_sec"], r["after_standstill_per_sec"]) >= 3.0 * 0.97
