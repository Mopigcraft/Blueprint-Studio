"""Blueprints with parameters, and blueprints with the names of Factorio 1.1."""

import json

import pytest

from bp_studio.catalog import RECIPES
from bp_studio import own, own_params, rivals

RAW = {
    "version": 2 << 48,
    "parameters": [
        {"type": "id", "id": "parameter-0", "name": "What to make"},
        {"type": "id", "id": "parameter-1", "ingredient-of": "parameter-0"},
        {"type": "id", "id": "parameter-2", "ingredient-of": "parameter-0"},
    ],
    "entities": [
        {"entity_number": 1, "name": "assembling-machine-2", "position": {"x": 1.5, "y": 1.5}, "recipe": "parameter-0"},
        {"entity_number": 2, "name": "fast-inserter", "position": {"x": 1.5, "y": 3.5}, "use_filters": True,
         "filters": [{"index": 1, "name": "parameter-1"}, {"index": 2, "name": "parameter-7"}]},
    ],
}


def test_a_parameter_is_asked_for_with_what_the_machine_can_make() -> None:
    with pytest.raises(own.Refused) as no:
        own.read_one(RAW)
    ask = no.value.args_["ask"]
    assert no.value.code == "parameters" and [(a["id"], a["name"]) for a in ask] == [("parameter-0", "What to make")]
    assert "electronic-circuit" in ask[0]["options"] and "tungsten-plate" not in ask[0]["options"]
    with pytest.raises(own.Refused):  # an answer this machine cannot make is no answer
        own.read_one(RAW, answers={"parameter-0": "tungsten-plate"})


def test_answers_are_written_in_with_their_ingredients() -> None:
    o = own.read_one(RAW, answers={"parameter-0": "electronic-circuit"})
    assert o.rival.product == "electronic-circuit" and "parameter" not in json.dumps(o.bp)
    first = RECIPES["electronic-circuit"].ingredients[0][0]
    assert next(e for e in o.entities if e.role == "inserter").filters == [first]  # the filter nobody answered is gone
    assert RAW["entities"][0]["recipe"] == "parameter-0"
    assert own_params.options({"no-such-machine"}) == []


def test_old_names_are_read_and_the_game_gets_its_own() -> None:
    old = {"version": (1 << 48) + (1 << 32), "entities": [
        {"entity_number": 1, "name": "assembling-machine-2", "position": {"x": 1.5, "y": 1.5}, "recipe": "stack-inserter",
         "items": {"effectivity-module": 2}},
        {"entity_number": 2, "name": "stack-inserter", "position": {"x": 1.5, "y": 3.5}},
    ]}
    o = own.read_one(old)
    m = next(e for e in o.entities if e.recipe)
    assert o.rival.product == "bulk-inserter" and m.recipe == "bulk-inserter" and m.modules == {"efficiency-module": 2}
    assert o.bp["entities"][0]["recipe"] == "stack-inserter"  # the game changes it itself, once
    new = {**old, "version": 2 << 48, "entities": [{**old["entities"][0], "items": []}, old["entities"][1]]}
    assert own.read_one(new).rival.product == "stack-inserter"
