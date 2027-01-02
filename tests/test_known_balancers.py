"""Balancers of players: read from any blueprint, turned the same way, told apart, and given back as blueprint books."""

import base64
import json
import re
import zlib
from pathlib import Path

import pytest

from bp_studio.balancers import known, known_book, known_check, page
from bp_studio.balancers.known import Part, lowest_tier

YELLOW = "transport-belt"


def _bp(parts: list[Part], version: int = known_book.VERSION) -> dict:
    return known_book.blueprint({**known.write(next(known.readings(parts))), "along": 9, "across": 9, "splitters": 1, "one_colour": True, "unlimited": False,
                                 "lanes": False, "take": True, "sources": [["x", ""]]})["blueprint"] | {"version": version}


def _two_to_two() -> list[Part]:
    return [Part(0, 0, "belt", 0, YELLOW), Part(0, 1, "belt", 0, YELLOW), Part(1, 0, "splitter", 0, YELLOW), Part(2, 0, "belt", 0, YELLOW), Part(2, 1, "belt", 0, YELLOW)]


def _decoded(text: str) -> dict:
    return json.loads(zlib.decompress(base64.b64decode(text[1:])))


def test_the_same_balancer_is_known_again_turned_mirrored_longer_and_in_another_colour() -> None:
    k = next(known.readings(_two_to_two()))
    same = known.key(k)
    for quarters in range(4):
        for flip in (False, True):
            assert known.key(known._turned(k, quarters, flip).in_tier("turbo-transport-belt")) == same
    longer = [*_two_to_two(), Part(-1, 0, "belt", 0, YELLOW), Part(-1, 1, "belt", 0, YELLOW), Part(3, 0, "belt", 0, YELLOW)]
    assert known.key(next(known.readings(longer))) == same


def test_a_blueprint_gives_back_what_was_written_into_it() -> None:
    for record in json.loads(page.KNOWN.read_text(encoding="utf-8"))[::25] if page.KNOWN.is_file() else []:
        want = known.upright(known.read(record))
        assert known.write(known.read(known.write(want))) == known.write(want)
        bp = known_book.blueprint(record)["blueprint"]
        parts = known.parts_of(bp)
        assert parts and any(known.upright(k).parts == want.parts for k in known.readings(parts)), record["sources"][0]


def test_a_shut_side_gives_nothing() -> None:
    """A filter for a planner shuts one side of a splitter: everything leaves on the other, and the free half is no exit."""
    parts = _two_to_two()
    parts[2] = Part(1, 0, "splitter", 0, YELLOW, "", "left", True)
    assert parts[2].shut_tile() == (1, 0)
    k = known.Known(tuple(parts), (known.Port(0, 0, 0), known.Port(0, 1, 0)), (known.Port(2, 1, 0),))
    assert k.net().splitters == ((0, 1, -1, 2),)
    bp = _bp([p for p in parts if (p.x, p.y) != (2, 0)])
    rule = next(e for e in bp["entities"] if "splitter" in e["name"])
    assert rule["output_priority"] == "left" and rule["filter"]["name"] == "deconstruction-planner"
    assert any(p.shut for p in known.parts_of(bp))
    for e in bp["entities"]:
        if "filter" in e:
            e["filter"]["name"] = "iron-plate"
    with pytest.raises(known.NotABalancer, match="sorts"):
        next(known.readings(known.parts_of(bp)))


def test_ends_of_tunnels_that_look_at_each_other_are_not_offered() -> None:
    """Factorio joins two ways up whose open sides face within reach and turns one round (measured). With yellow belts
    these two are too far apart, with turbo belts they are not: then the layout is only for its own colour."""
    apart = [Part(0, 0, "out", 2, YELLOW), Part(7, 0, "out", 0, YELLOW)]
    assert not known.Board(apart).turned()
    assert known.Board([Part(p.x, p.y, p.kind, p.way, "turbo-transport-belt") for p in apart]).turned()


def test_first_look_tells_a_balancer_from_a_row_of_splitters() -> None:
    good, _ = known_check.first_look({"options": [known.write(next(known.readings(_two_to_two())))], "sources": [["x", "2-2"]]})
    assert good and (good["n"], good["m"], good["unlimited"]) == (2, 2, True)
    row = [*_two_to_two(), Part(2, 2, "belt", 0, YELLOW), Part(3, 0, "belt", 0, YELLOW), Part(3, 1, "splitter", 0, YELLOW), Part(4, 1, "belt", 0, YELLOW), Part(4, 2, "belt", 0, YELLOW)]
    bad, why = known_check.first_look({"options": [known.write(next(known.readings(row)))], "sources": [["x", "3-3"]]})
    assert bad is None and "equal" in why


def test_every_size_goes_from_the_widest_to_the_longest_and_was_seen_in_the_game() -> None:
    for (n, m), found in page.layouts().items():
        shapes = [(-r["across"], r["along"]) for r in found]
        assert shapes == sorted(shapes), (n, m)
        assert all(r["game"] is True for r in found) and len({r["id"] for r in found}) == len(found)


def test_every_layout_has_its_entries_on_the_left_and_its_exits_on_the_right() -> None:
    """Side by side at the edge, in the drawing and in the blueprint alike: what the user asked of every layout that is published."""
    side_by_side = lambda ports: sorted(p.y for p in ports) == list(range(min(p.y for p in ports), min(p.y for p in ports) + len(ports)))  # noqa: E731
    for size, found in page.layouts().items():
        for r in found:
            k = known.read(r)
            assert side_by_side(k.ins) and side_by_side(k.outs), (size, r["id"])
            assert {p.x for p in k.ins} == {0} and {p.x for p in k.outs} == {k.along - 1} and {p.way for p in k.outs} == {0}, (size, r["id"])
            assert all(p.way != 2 for p in k.ins) and (k.along, k.across) == (r["along"], r["across"]), (size, r["id"])
    bp = known_book.blueprint(page.layouts()[2, 2][0])["blueprint"]["entities"]
    assert min(bp, key=lambda e: e["position"]["x"])["direction"] == 4  # east


def test_a_layout_that_another_one_beats_is_not_offered() -> None:
    small = {**known.write(next(known.readings(_two_to_two()))), "along": 3, "across": 2, "splitters": 1, "one_colour": True, "take": True, "lanes": False, "unlimited": True, "worst": 1.0}
    heavy = {**small, "splitters": 2}
    longer = {**small, "along": 4}  # the same, only bigger
    lanes = {**small, "along": 5, "splitters": 3, "lanes": True}  # can do something the small one cannot
    wider = {**small, "along": 2, "across": 3}  # shorter, so another choice
    assert known_book.neatest([heavy, small, longer, lanes, wider]) == [small, lanes, wider]
    for found in page.layouts().values():
        marks = [(-r["across"], -r["along"], *known_book.gifts(r)) for r in found]
        assert not any(i != j and all(a >= b for a, b in zip(x, y)) for i, x in enumerate(marks) for j, y in enumerate(marks))


def test_a_layout_is_turned_and_its_belts_drawn_out_to_the_edge() -> None:
    k = next(known.readings(_two_to_two()))
    for quarters in range(4):
        assert known.sided(known._turned(k, quarters, False)) == known.sided(k)
    uneven = known.sided(next(known.readings([*_two_to_two(), Part(-1, 0, "belt", 0, YELLOW)])))
    assert uneven and [(p.x, p.y) for p in uneven.ins] == [(0, 0), (0, 1)] and len(uneven.parts) == 7
    bent = next(known.readings([Part(0, 0, "belt", 1, YELLOW), Part(0, 1, "belt", 0, YELLOW), Part(1, 1, "belt", 0, YELLOW)]))
    there = known.sided(bent)
    assert there and [(p.x, p.way) for p in there.ins] == [(0, 0)] and there.along == 3
    apart = [Part(0, 0, "belt", 0, YELLOW), Part(1, 0, "belt", 0, YELLOW), Part(0, 2, "belt", 0, YELLOW), Part(1, 2, "belt", 0, YELLOW)]
    assert known.sided(next(known.readings(apart))) is None


def test_the_books_hold_every_layout_in_every_colour_it_can_have() -> None:
    known_book.speak("pl")
    (n, m), some = max(page.layouts().items(), key=lambda x: len(x[1]))
    inside = lambda b: b["blueprint_book"]["blueprints"]  # noqa: E731
    used = lambda b: {re.sub("-?(underground-belt|transport-belt|splitter)$", "", e["name"]) for e in b["blueprint"]["entities"]}  # noqa: E731
    one = {b["blueprint_book"]["label"]: inside(b) for b in inside(_decoded(page.book(n, m)))}
    assert len(one["Zielone taśmy"]) + len(one.get("Mieszane kolory", [])) == len(some) >= len(one["Żółte taśmy"])
    for name, colour in (("Żółte taśmy", ""), ("Czerwone taśmy", "fast"), ("Niebieskie taśmy", "express"), ("Zielone taśmy", "turbo")):
        assert all(used(b) == {colour} for b in one[name]), name
    wide = [int(re.search(r"(\d+)×", b["blueprint"]["label"])[1]) for b in one["Zielone taśmy"]]
    assert wide == sorted(wide, reverse=True)
    every = {b["blueprint_book"]["label"]: inside(b) for b in inside(_decoded(page.book()))}
    count = lambda name: sum(len(inside(size)) for ins in every.get(name, []) for size in inside(ins))  # noqa: E731
    assert count("Zielone taśmy") + count("Mieszane kolory") == sum(map(len, page.layouts().values()))

def test_the_program_works_without_the_layouts_of_players(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(page, "KNOWN", Path("nowhere.json"))
    assert page.options()["pairs"]["4-4"] and {r["sources"][0][0] for x in page.layouts().values() for r in x} == {page.OURS}


def test_a_belt_too_slow_for_the_tunnels_is_replaced(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    red = "fast-transport-belt"  # a 2-2 with one entry through a tunnel of five tiles; the players' file is not in every copy
    parts = [Part(0, 0, "in", 0, red), Part(6, 0, "out", 0, red), *(Part(x, 1, "belt", 0, red) for x in range(7)), Part(7, 0, "splitter", 0, red), Part(8, 0, "belt", 0, red), Part(8, 1, "belt", 0, red)]
    long = {**known.write(next(known.readings(parts))), "along": 9, "across": 2, "splitters": 1, "one_colour": True, "plain": True, "take": True, "lanes": True,  # so that no small one beats it
            "unlimited": True, "worst": 1.0, "sources": [["x", ""]], "game": True}
    (tmp_path / "known.json").write_text(json.dumps([long]), encoding="utf-8")
    monkeypatch.setattr(page, "KNOWN", tmp_path / "known.json")
    r = next(r for r in page.layouts()[2, 2] if r["gap"] > 4)
    variant, facts, _ = page.build(r["n"], r["m"], r["id"], YELLOW)
    assert facts["drawn"] == lowest_tier(r["gap"]) != YELLOW and {e.name for e in variant.entities}.isdisjoint({"transport-belt", "underground-belt"})


def test_the_books_speak_the_language_of_the_page() -> None:
    assert known_book.WORDS["en"].keys() == known_book.WORDS["pl"].keys()
    known_book.speak("pl")
    assert _decoded(page.book(2, 2))["blueprint_book"]["blueprints"][0]["blueprint_book"]["label"] == "Żółte taśmy"
    known_book.speak("ja")  # no words of its own yet
    assert _decoded(page.book(2, 2))["blueprint_book"]["blueprints"][0]["blueprint_book"]["label"] == "Yellow belts"
