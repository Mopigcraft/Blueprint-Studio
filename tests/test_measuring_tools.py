"""The tools that compare two versions and review the recipes: what they run and what they say."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import ModuleType

import pytest

from bp_studio import suite
from bp_studio.catalog import RECIPES, get_recipe
from bp_studio.models import StudioConfig, SupplyChoices
from bp_studio.planner import planet_conflict, solve_production_dag

ROOT = Path(__file__).resolve().parents[1]


def _tool(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"tool_{name}", ROOT / "tools" / f"{name}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


compare = _tool("compare")


def _row(name: str, seed: int, before: int | None, after: int | None, **more: object) -> dict:
    run = lambda area: {"area": area, "reached": True, "extra": 0} if area else {"error": "no layout"}  # noqa: E731
    return {"id": name, "seed": seed, "before": run(before), "after": {**run(after), **more}}


def test_only_what_differs_is_repeated() -> None:
    rows = [_row("same", 0, 100, 100), _row("smaller", 0, 100, 90), _row("slower", 0, 100, 100, reached=False),
            _row("belts", 0, 100, 100, extra=1), _row("failed", 0, 100, None)]
    ids = [r["id"] for r in rows]
    assert compare.next_round(ids, [], 0, full=False) == ids
    assert compare.next_round(ids, rows, 0, full=False) == []
    assert compare.next_round(ids, rows, 1, full=False) == ids[1:]
    assert compare.next_round(ids, rows, 1, full=True) == ids
    assert compare.next_round(ids, [*rows, _row("smaller", 1, 100, 100)], 1, full=False) == ids[2:]


def test_a_rate_that_falls_is_a_difference() -> None:
    run = lambda rate: {"area": 100, "reached": True, "rate": rate}  # noqa: E731
    assert not compare.differ(run(10.0), run(9.95))
    assert compare.differ(run(10.0), run(9.8))


def test_what_was_not_repeated_counts_as_the_same() -> None:
    rows = [_row("same", 0, 100, 100), _row("smaller", 0, 100, 80), _row("smaller", 1, 100, 100), _row("failed", 0, 100, None)]
    said = compare.summary(["same", "smaller", "failed"], rows, 3)
    assert "1 smaller, 1 the same, 0 larger; area -5.0% on average" in said
    assert "8 runs instead of 18" in said
    assert "failed (after)" in said


def test_the_seed_is_found_wherever_it_stands() -> None:
    assert compare.seeded(lambda a, seed, b=2: (a, seed, b), 10)(1, 5) == (1, 15, 2)
    assert compare.seeded(lambda a, workers, seed=0: (a, workers, seed), 10)(1, 4) == (1, 4, 10)


def test_the_short_review_has_every_kind() -> None:
    cases = json.loads(_tool("recipe_review").SHORT.read_text(encoding="utf-8"))["cases"]
    assert len({(c["recipe"], c["preset"]) for c in cases}) == len(cases) <= 35
    assert {c["preset"] for c in cases} >= {"nauvis_main_bus", "nauvis_raw_ores", "vulcanus_raw_planet", "vulcanus_molten_bus"}
    kinds: set[str] = set()
    for c in cases:
        assert not RECIPES[c["recipe"]].problem, c
        assert planet_conflict(c["recipe"], SupplyChoices(planet_preset=c["preset"])) is None, c
        dag = solve_production_dag(StudioConfig(target_recipe=c["recipe"], target_items_per_sec=c["rate"], module_preset="midgame_tier2",
                                                supply={"planet_preset": c["preset"]}))
        kinds |= {"left over"} if dag.byproducts_per_sec else set()
        kinds |= {"spoils"} if any(s.waste for s in dag.stages) else set()
        kinds |= {"fluid product"} if get_recipe(c["recipe"]).results[0][2] == "fluid" else set()
        kinds |= {"many stages"} if len(dag.stages) > 15 else set()
        kinds |= {"tiny"} if c["rate"] <= 0.05 else set()
        kinds |= {"fast"} if c["rate"] >= 120 else set()
        kinds |= {s.machine.name for s in dag.stages}
    assert kinds >= {"left over", "spoils", "fluid product", "many stages", "tiny", "fast", "biochamber", "foundry",
                     "electromagnetic-plant", "cryogenic-plant", "chemical-plant", "oil-refinery"}


@pytest.mark.parametrize("task", suite.tasks(), ids=lambda t: t["id"])
def test_every_fixed_task_has_a_plan_and_a_floor(task: dict) -> None:
    assert suite.floor(task)["floor"] > 0


def test_the_fixed_tasks_cover_the_other_planets() -> None:
    used = {s.machine.name for t in suite.tasks() if "kind" not in t for s in solve_production_dag(StudioConfig(**suite.config(t))).stages}
    assert used >= {"cryogenic-plant", "biochamber", "foundry", "electromagnetic-plant"}


def test_own_blueprints_for_the_comparison_are_there() -> None:
    if not compare.PEOPLE.is_file():
        pytest.skip("people's blueprints are not in the public copy")
    known = {x["id"][-8:] for x in json.loads(compare.PEOPLE.read_text(encoding="utf-8"))}
    ids = json.loads((ROOT / "benchmarks/suite/own.json").read_text(encoding="utf-8"))["ids"]
    assert set(ids) <= known and len(set(ids)) == len(ids)
