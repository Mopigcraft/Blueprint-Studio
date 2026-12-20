"""Ranking against people: reading their blueprints, the task our program gets, and other ways to load entry belts."""

from __future__ import annotations

from bp_studio.exporter import export_blueprint_string
from bp_studio.models import StudioConfig
from bp_studio.planner import solve_production_dag
from bp_studio.rival_measure import lane_choices
from bp_studio.rivals import analyse, blueprints, decode, encode, single
from bp_studio.ranking import density, plan, task_for


def _person_bp() -> dict:
    """A tiny hand-made 2.0 blueprint: two cable machines feeding one circuit machine, with a module and a beacon."""
    return {
        "item": "blueprint", "label": "test", "version": 562949954076673,
        "entities": [
            {"entity_number": 1, "name": "assembling-machine-2", "position": {"x": 1.5, "y": 1.5}, "recipe": "copper-cable"},
            {"entity_number": 2, "name": "assembling-machine-2", "position": {"x": 4.5, "y": 1.5}, "recipe": "electronic-circuit",
             "items": [{"id": {"name": "speed-module"}, "items": {"in_inventory": [{"inventory": 4, "stack": 0}]}}]},
            {"entity_number": 3, "name": "fast-transport-belt", "position": {"x": 0.5, "y": 3.5}, "direction": 4},
            {"entity_number": 4, "name": "fast-inserter", "position": {"x": 1.5, "y": 3.5}},
            {"entity_number": 5, "name": "beacon", "position": {"x": 8.5, "y": 1.5}},
        ],
    }


def test_strings_survive_a_round_trip_and_books_open() -> None:
    bp = _person_bp()
    book = {"blueprint_book": {"label": "book", "blueprints": [{"index": 0, "blueprint": bp}]}}
    assert decode(encode(book)) == book
    found = list(blueprints(decode(encode(book))))
    assert [label for label, _ in found] == ["book / test"]
    assert decode(single(bp))["blueprint"]["entities"] == bp["entities"]


def test_a_person_s_layout_is_read() -> None:
    r = analyse(_person_bp())
    assert r.problem == ""
    assert r.product == "electronic-circuit"
    assert r.inputs == ["copper-plate", "iron-plate"]
    assert r.recipes == {"copper-cable": 1, "electronic-circuit": 1}
    assert r.modules == {"speed-module": 1} and r.beacons == 1 and r.category == "beacons"
    assert (r.width, r.height) == (10, 4) and r.belt == "fast-transport-belt"


def test_a_layout_that_makes_only_a_fluid_names_it() -> None:
    """Sulfuric acid from chemical plants: the product is a fluid, there is no item for outside."""
    bp = {"item": "blueprint", "label": "acid", "version": 562949954076673, "entities": [
        {"entity_number": 1, "name": "chemical-plant", "position": {"x": 1.5, "y": 1.5}, "recipe": "sulfuric-acid"},
    ]}
    r = analyse(bp)
    assert r.product == "sulfuric-acid" and r.problem == ""


def test_trains_and_furnaces_are_not_measured() -> None:
    bp = _person_bp()
    bp["entities"].append({"entity_number": 9, "name": "stone-furnace", "position": {"x": 12, "y": 12}})
    assert analyse(bp).problem == "furnaces"
    bp["entities"][-1] = {"entity_number": 9, "name": "straight-rail", "position": {"x": 13, "y": 13}}
    assert analyse(bp).problem.startswith("needs")


def test_our_task_matches_the_person() -> None:
    person = {
        "product": "electronic-circuit", "machines": {"copper-cable": "assembling-machine-2", "electronic-circuit": "assembling-machine-2"},
        "modules": {}, "category": "plain", "belt": "fast-transport-belt", "inserter": "long-handed-inserter",
        "inputs": ["copper-plate", "iron-plate"], "measured": {"rate": 6.004, "area": 364},
    }
    task = task_for(person)
    assert task["target_items_per_sec"] == 6.0 and task["module_preset"] == "none" and task["beacon_strategy"] == "none"
    assert task["machines"]["assembling"] == "assembling-machine-2" and task["machines"]["electronics"] == "assembling-machine-2"
    assert task["belt_tier"] == "fast-transport-belt" and task["inserter_tier"] == "inserter"
    # Only what the person gets comes in
    dag = solve_production_dag(StudioConfig(**task))
    assert set(dag.raw_inputs_per_sec) == {"copper-plate", "iron-plate"}
    assert density(6.0, 300) == 2.0


def test_entry_belts_get_other_loads_that_bring_everything() -> None:
    feeds = [
        {"x": 0, "y": 5, "lanes": ["a", "b"], "how": "auto", "want": ["a:6", "b:6", "c:1"]},
        {"x": 7, "y": 5, "lanes": ["c", "c"], "how": "sign", "want": ["c:2"]},
    ]
    ways = lane_choices(feeds)
    assert ways and all({"a", "b", "c"} <= {n for lanes in w.values() for n in lanes} for w in ways)
    # A marked belt keeps its item, alone on one lane or on both
    assert {tuple(w["7,5"]) for w in ways} <= {("c", "c"), ("c", ""), ("", "c")}


def test_our_layout_draws_like_a_person_s() -> None:
    from bp_studio.models import BlueprintVariant, PlacedEntity

    v = BlueprintVariant(
        variant_id="t", strategy_tag="t", path_name="t", path_tagline="t", tile_width=3, tile_height=3, items_per_sec=1.0,
        power_mw=0.1, occupied_tiles=9, beacons_avg=0.0, max_belt_load_pct=0.0,
        entities=[PlacedEntity(name="assembling-machine-2", x=0, y=0, width=3, height=3, recipe="iron-gear-wheel", role="primary")],
    )
    drawn = plan(export_blueprint_string(v, StudioConfig(target_recipe="iron-gear-wheel")))
    assert drawn["rects"][0]["k"] == "machine" and drawn["rects"][0]["r"] == "iron-gear-wheel"


def test_tasks_use_the_person_s_machines_and_reachable_rates() -> None:
    """In 4.7.1 our logistic science made belts in a foundry (5x5) where the person had an assembler (3x3), and the
    targets of chemical science and batteries were measured above what the person's machines can make."""
    from bp_studio.ranking import best_person, load_people

    people = load_people()
    for product in ("logistic-science-pack", "chemical-science-pack", "utility-science-pack"):
        person = best_person(product, people)
        dag = solve_production_dag(StudioConfig(**task_for(person)))
        assert {s.recipe.name: s.machine.name for s in dag.stages} == {r: m for r, m in person["machines"].items() if r in {s.recipe.name for s in dag.stages}}
    # Its author says 0.75/s; parts of crafts counted at both ends of the window (4.14.2) measure 0.726/s, not 0.783/s
    assert task_for(best_person("chemical-science-pack", people))["target_items_per_sec"] == 0.726
    # Until 4.14.2 the plain layout of 15 plants had the measurement of the one with beacons from the same book
    best = best_person("battery", people)
    assert best["beacons"] > 0 and task_for(best)["target_items_per_sec"] == 45.05
    assert task_for(best_person("logistic-science-pack", people))["target_items_per_sec"] == 1.5


def test_a_ranking_run_can_be_stopped(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    import time

    from bp_studio import ranking

    tried = []

    def slow(products, seconds):  # type: ignore[no-untyped-def]
        tried.append(products[0])
        while not ranking.RUN["stop"]:
            time.sleep(0.02)

    monkeypatch.setattr(ranking, "ours", slow)
    ranking.start_run(["a", "b", "c"], 30)
    while not tried:
        time.sleep(0.02)
    assert ranking.stop_run()["stop"]
    for _ in range(200):
        if not ranking.RUN["running"]:
            break
        time.sleep(0.02)
    assert not ranking.RUN["running"] and tried == ["a"] and ranking.RUN["left"] == []


def test_a_case_stopped_by_another_search_keeps_its_earlier_result(tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    import json

    from bp_studio import ranking

    path = tmp_path / "v.json"
    path.write_text(json.dumps({"version": "x", "cases": [{"product": "plastic-bar", "area": 276}]}), encoding="utf-8")
    monkeypatch.setattr(ranking, "version_file", lambda version="": path)
    monkeypatch.setattr(ranking, "best_person", lambda product, people: {"id": "p", "measured": {"area": 1, "rate": 1}})
    monkeypatch.setattr(ranking, "task_for", lambda person: {})
    monkeypatch.setattr(ranking, "solve", lambda task, seed, seconds, **search: {"status": "stopped", "area": 9999})
    monkeypatch.setitem(ranking.RUN, "error", "")
    monkeypatch.setitem(ranking.RUN, "stop", False)
    ranking.ours(["plastic-bar"], 30)
    assert json.loads(path.read_text(encoding="utf-8"))["cases"][0]["area"] == 276
    assert "stopped by another search" in ranking.RUN["error"]


def test_every_case_searches_without_stored_cells(monkeypatch, tmp_path) -> None:  # type: ignore[no-untyped-def]
    """The ranking promises no memory of earlier searches: each case gets its own empty cell folder."""
    import os
    from pathlib import Path

    from bp_studio import ranking
    from bp_studio.cell_store import CellStore

    seen = []
    monkeypatch.setenv("BP_STUDIO_CELLS", str(tmp_path / "shared"))
    # The folder goes to the search itself (4.14.5): changing BP_STUDIO_CELLS for the whole program reached other searches
    monkeypatch.setattr(ranking, "solve", lambda task, seed, sec, cells_dir: seen.append(CellStore(Path(cells_dir)).folder) or {"status": "done"})
    ranking.solve_fresh({}, 1, 5.0)
    ranking.solve_fresh({}, 2, 5.0)
    assert len(seen) == 2 and seen[0] != seen[1] and tmp_path / "shared" not in seen
    assert not seen[0].exists()  # removed afterwards
    assert os.environ["BP_STUDIO_CELLS"] == str(tmp_path / "shared")


def test_every_person_layout_has_its_own_id():
    """Two layouts of one book under one name shared an id, and one took the other's measurement (batteries, 4.14)."""
    from bp_studio.ranking import load_people

    ids = [p["id"] for p in load_people()]
    assert len(ids) == len(set(ids))
