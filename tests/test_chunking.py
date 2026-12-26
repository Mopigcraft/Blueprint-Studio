"""Pieces of a blueprint put together again are the blueprint: every entity once, every wire, every tunnel whole."""

import json
from pathlib import Path

import pytest

from bp_studio import chunking
from bp_studio.exporter import export_blueprint_string
from bp_studio.models import StudioConfig
from bp_studio.rivals import decode, encode

SUITE = Path(__file__).parent.parent / "benchmarks" / "suite" / "versions" / "1.4.0.json"
CASES = {f"{c['id']}-{k}": c["bp"] for k, c in enumerate(json.loads(SUITE.read_text(encoding="utf-8"))["cases"]) if c.get("bp")}
BIG = next(k for k in CASES if k.startswith("big-chemical-science"))  # 2364 entities, measured in the game


def spots(bp: dict, dx: float = 0, dy: float = 0) -> dict:
    """number -> everything about an entity but its number, moved by (dx, dy)."""
    return {e["entity_number"]: json.dumps({**e, "entity_number": 0, "position": [e["position"]["x"] + dx, e["position"]["y"] + dy]}, sort_keys=True)
            for e in bp["entities"]}


def wires(bp: dict, at: dict) -> list:
    return [tuple(sorted([(at[a], ca), (at[b], cb)])) for a, ca, b, cb in bp.get("wires", [])]


def put_together(whole: str, most: int) -> list[dict]:
    """Checks the pieces against the whole and gives them back."""
    bp = decode(whole)["blueprint"]
    boxes = [chunking._box(e) for e in bp["entities"]]
    left, top = min(b[0] for b in boxes), min(b[1] for b in boxes)
    pieces = chunking.split(whole, most)
    found, joined = [], []
    for n, p in enumerate(pieces, 1):
        part = decode(p["blueprint"])["blueprint"]
        at = spots(part, p["offset"]["x"] + left, p["offset"]["y"] + top)
        assert (p["index"], p["total"]) == (n, len(pieces)) and len(part["entities"]) == p["entities_count"] <= most
        assert [e["entity_number"] for e in part["entities"]] == list(range(1, len(at) + 1))
        small = [chunking._box(e) for e in part["entities"]]
        assert (min(b[0] for b in small), min(b[1] for b in small)) == (0, 0)
        assert (max(b[2] for b in small), max(b[3] for b in small)) == (p["width"], p["height"])
        assert sum(p["materials"].values()) == p["entities_count"]
        found += at.values()
        joined += wires(part, at)
    assert sorted(found) == sorted(spots(bp).values())  # the same things, none twice, none missing
    seam = chunking.seams(whole, pieces)
    if seam:
        part = decode(seam["blueprint"])["blueprint"]
        at = spots(part, seam["offset"]["x"] + left, seam["offset"]["y"] + top)
        assert set(at.values()) <= set(found)
        assert seam["wires"] == sum(len(p.get("wires_to_earlier", [])) for p in pieces) == len(part["wires"])
        joined += wires(part, at)
    assert sorted(joined) == sorted(wires(bp, spots(bp)))
    return pieces


@pytest.mark.parametrize("name", list(CASES))
def test_every_layout_of_the_suite_comes_back_whole(name: str) -> None:
    put_together(CASES[name], 100)


@pytest.mark.parametrize("most", [50, 300, 999])
def test_a_big_layout(most: int) -> None:
    total = len(decode(CASES[BIG])["blueprint"]["entities"])
    assert total > 400
    pieces = put_together(CASES[BIG], most)
    least = -(-total // most)
    assert least <= len(pieces) <= least * 1.15 + 1  # hardly more pieces than have to be


def test_the_pieces_of_a_variant() -> None:
    from bp_studio.module_search import whole_patterns

    cfg = StudioConfig(target_recipe="iron-gear-wheel", target_items_per_sec=20, belt_tier="fast-transport-belt", module_preset="none",
                       machines={"metallurgy": "assembling-machine-2", "assembling": "assembling-machine-2"}, beacon_strategy="none")
    v = whole_patterns(cfg)[0]
    pieces = chunking.split_variant(v, cfg, 50)
    assert len(pieces) > 1 and sum(p["entities_count"] for p in pieces) == len(v.entities) and max(p["entities_count"] for p in pieces) <= 50
    put_together(export_blueprint_string(v, cfg), 50)


def test_a_small_one_stays_whole() -> None:
    text = next(iter(CASES.values()))
    pieces = chunking.split(text, 5000)
    assert len(pieces) == 1 and pieces[0]["offset"] == {"x": 0, "y": 0} and "wires_to_earlier" not in pieces[0]
    assert chunking.seams(text, pieces) is None


def test_both_ends_of_every_tunnel_are_in_one_piece() -> None:
    seen = 0
    for text in CASES.values():
        whole = decode(text)["blueprint"]["entities"]
        pairs = {frozenset(p) for p in chunking._tunnels(whole)}
        paired = {k for p in pairs for k in p}
        assert len(paired) == 2 * len(pairs)
        # an entrance alone is meant so (it lets one lane of a belt from the side through); an exit alone would be a mistake
        alone = [e for k, e in enumerate(whole) if chunking._facts(e["name"])[2] and k not in paired]
        assert all("underground-belt" in e["name"] and e.get("type", "input") == "input" for e in alone)
        cut = sum(len({frozenset(t) for t in chunking._tunnels(decode(p["blueprint"])["blueprint"]["entities"])}) for p in chunking.split(text, 60))
        assert cut == len(pairs)
        seen += len(pairs)
    assert seen > 100


def _bp(entities: list[dict], **more: object) -> str:
    return encode({"blueprint": {"item": "blueprint", "version": 562954248388608, **more,
                                 "entities": [{"entity_number": k, **e} for k, e in enumerate(entities, 1)]}})


def _at(name: str, x: float, y: float, **more: object) -> dict:
    return {"name": name, "position": {"x": x, "y": y}, **more}


def test_circuit_wires_are_not_cut_and_modules_are_counted() -> None:
    row = [_at("pump", 0.5, 1, direction=8), *(_at("iron-chest", k + 1.5, 0.5) for k in range(8)), _at("constant-combinator", 9.5, 0.5),
           _at("beacon", 12.5, 1.5, items=[{"id": {"name": "speed-module-3"}, "items": {"in_inventory": [{"inventory": 1, "stack": 0}, {"inventory": 1, "stack": 1}]}}])]
    text = _bp(row, wires=[[1, 1, 10, 1]])
    pieces = put_together(text, 4)
    assert all("wires_to_earlier" not in p for p in pieces)
    assert [p["modules"] for p in pieces if "modules" in p] == [{"speed-module-3": 2}]


def test_a_circuit_bigger_than_a_piece_is_cut_and_told() -> None:
    text = _bp([_at("constant-combinator", k + 0.5, 0.5) for k in range(9)], wires=[[k, 1, k + 1, 1] for k in range(1, 9)])
    pieces = put_together(text, 3)
    assert {w["wire"] for p in pieces for w in p.get("wires_to_earlier", [])} == {"circuit"}


def test_a_layout_that_does_not_start_at_zero_and_its_ground() -> None:
    chests = [_at("iron-chest", x + 0.5, y + 0.5) for x in range(-7, 3) for y in range(40, 46)]
    pieces = put_together(_bp(chests, tiles=[{"name": "landfill", "position": {"x": -7, "y": 40}}]), 20)
    assert pieces[0]["offset"] == {"x": 0, "y": 0}  # from the corner of the layout, wherever it stands
    assert decode(pieces[0]["blueprint"])["blueprint"]["tiles"] == [{"name": "landfill", "position": {"x": 0, "y": 0}}]


@pytest.mark.parametrize(("text", "says"), [
    (encode({"blueprint_book": {"blueprints": []}}), "not a book"),
    (encode({"blueprint": {"item": "blueprint"}}), "no entities"),
    (_bp([_at("some-mod-machine", 1, 1)]), "mods"),
    (_bp([_at("locomotive", 1, 1)], schedules=[{"locomotives": [1]}]), "trains"),
    ("hello", "Not a Factorio blueprint"),
])
def test_what_cannot_be_cut_is_told(text: str, says: str) -> None:
    with pytest.raises(ValueError, match=says):
        chunking.split(text)
