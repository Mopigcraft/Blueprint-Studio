"""Balancers as blueprint books: a book for every colour of belts, in it one for every number of belts in, then out, and
there every layout from the widest and shortest to the narrowest and longest. Belts run east: what comes in is on the left, what goes out on the right."""

from __future__ import annotations

import base64
import json
import zlib
from contextvars import ContextVar
from collections.abc import Callable
from typing import Any

from bp_studio.balancers.known import lowest_tier, read
from bp_studio.balancers.known_check import SHUT
from bp_studio.catalog import BELTS

VERSION = (2 << 48) | (1 << 32)
LANG: ContextVar[str] = ContextVar("LANG", default="en")  # of what is written on the blueprints
WORDS = {
    "en": {"transport-belt": "Yellow belts", "fast-transport-belt": "Red belts", "express-transport-belt": "Blue belts", "turbo-transport-belt": "Green belts", "": "Mixed colours",
           "all": "Balancers", "in": "Belts in: {}", "TU": "TU", "lanes": "lanes", "source": "Source",
           "size": "{n}-{m}, across {across}, along {along}, splitters: {splitters}.", "slowest": "The slowest it works on: {}.",
           "mixed_d": "Belts of several colours: do not change them.", "TU_d": "TU: full flow from any belts in to any belts out.",
           "lanes_d": "Evens out the lanes of the belts out too.", "take_d": "Does not take equally from the belts in.",
           "book": "From the widest and shortest to the narrowest and longest. Belts in are on the left, belts out on the right. Checked in Factorio on green belts, not yet on the other colours; our own layouts on yellow ones, those of mixed colours on their own. The source is in the description of each."},
    "pl": {"transport-belt": "Żółte taśmy", "fast-transport-belt": "Czerwone taśmy", "express-transport-belt": "Niebieskie taśmy", "turbo-transport-belt": "Zielone taśmy", "": "Mieszane kolory",
           "all": "Balancery", "in": "Wejścia: {}", "TU": "TU", "lanes": "pasy", "source": "Źródło",
           "size": "{n}-{m}, w poprzek {across}, wzdłuż {along}, rozdzielacze: {splitters}.", "slowest": "Najwolniejsze, na jakich działa: {}.",
           "mixed_d": "Taśmy w kilku kolorach: nie zmieniaj ich.", "TU_d": "TU: pełny przepływ z dowolnych wejść do dowolnych wyjść.",
           "lanes_d": "Wyrównuje też pasy na wyjściu.", "take_d": "Wejść nie opróżnia po równo.",
           "book": "Od najszerszego i najkrótszego do najwęższego i najdłuższego. Wejścia są po lewej, wyjścia po prawej. Sprawdzone w Factorio na zielonych taśmach, na innych kolorach jeszcze nie; nasze własne układy na żółtych, a te z mieszanych kolorów na swoich. Źródło jest w opisie każdego schematu."},
}


def speak(lang: str) -> None:
    """The language of what is written from now on, here and in what is called from here; English where there are no words."""
    LANG.set(lang if lang in WORDS else "en")


def shape(record: dict[str, Any]) -> tuple:
    """The order of the layouts of one size: widest first, among equally wide ones the shortest."""
    return -record["across"], record["along"], record["splitters"], record["parts"]


def gifts(record: dict[str, Any]) -> tuple:
    """What a layout can do that another one of its size may not, each the more the better."""
    return (bool(record["unlimited"]), round(record["worst"] or 0, 1), bool(record["lanes"]), bool(record["take"]), bool(record["one_colour"]),
            -list(BELTS).index(lowest_tier(record["gap"])))


def grace(record: dict[str, Any]) -> tuple:
    """The neatest first: what gets through at worst, then few splitters, few bends and tunnels, symmetry, few belts."""
    k = read(record)
    return -round(record["worst"] or 0, 2), record["splitters"], k.bends + sum(p.kind == "in" for p in k.parts), -round(k.symmetry, 2), len(k.parts), record["parts"]


def neatest(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Without the layouts that another one of the same size beats: no wider, no longer, and it can do all the same. Of
    those alike in all this only the neatest."""
    alike: dict[tuple[int, int], dict[tuple, list[dict[str, Any]]]] = {}
    for r in records:
        alike.setdefault((r["n"], r["m"]), {}).setdefault((-r["across"], -r["along"], *gifts(r)), []).append(r)
    return [min(some, key=grace) if len(some) > 1 else some[0] for by in alike.values() for mine, some in by.items()
            if not any(other != mine and all(a >= b for a, b in zip(other, mine)) for other in by)]


def blueprint(record: dict[str, Any], tier: str | None = None) -> dict[str, Any]:
    """`tier`: another colour than the slowest that does; only for layouts of one colour whose tunnels it can reach."""
    known = read(record)
    if tier is not None and record["one_colour"]:
        if BELTS[tier].max_underground_gap < record["gap"]:
            raise ValueError("the tunnels are too long for these belts")
        known = known.in_tier(tier)
    entities = []
    for i, p in enumerate(known.parts, 1):
        b = BELTS[p.tier]
        name = b.splitter_name if p.kind == "splitter" else b.belt_name if p.kind == "belt" else b.underground_name
        tiles = p.tiles()
        middle = {"x": sum(t[0] for t in tiles) / len(tiles) + 0.5, "y": sum(t[1] for t in tiles) / len(tiles) + 0.5}
        e: dict[str, Any] = {"entity_number": i, "name": name, "position": middle, "direction": (p.way + 1) % 4 * 4}
        if p.kind in ("in", "out"):
            e["type"] = "input" if p.kind == "in" else "output"
        if p.first_in:
            e["input_priority"] = p.first_in
        if p.first_out:
            e["output_priority"] = p.first_out
        if p.shut:
            e["filter"] = {"name": SHUT, "quality": "normal", "comparator": "="}
        entities.append(e)
    w = WORDS[LANG.get()]
    marks = [w[key] for key, on in (("TU", record["unlimited"]), ("lanes", record["lanes"])) if on]
    lowest = lowest_tier(record["gap"]) if record["one_colour"] else None
    lines = [w["size"].format(**record), w["slowest"].format(w[lowest].lower()) if lowest else w["mixed_d"]]
    lines += [w["TU_d"]] if record["unlimited"] else []
    lines += [w["lanes_d"]] if record["lanes"] else []
    lines += [] if record["take"] else [w["take_d"]]
    source, label = record["sources"][0]
    lines.append(f"{w['source']}: {source}" + (f" ({label.rsplit(' / ', 1)[-1][:60]})" if label else ""))
    return {"blueprint": {"item": "blueprint", "label": f"{record['n']}-{record['m']}  {record['across']}×{record['along']}" + (f"  {' '.join(marks)}" if marks else ""),
                          "description": "\n".join(lines), "icons": icons(record["n"], record["m"]), "entities": entities, "version": VERSION}}


def icons(n: int, m: int | None = None) -> list[dict[str, Any]]:
    digits = [*str(n)[-3:], *(["minus"] if m is None or len(str(n)) + len(str(m)) < 4 else []), *(str(m) if m is not None else "")][:4]
    return [{"signal": {"type": "virtual", "name": "signal-minus" if d == "minus" else f"signal-{d}"}, "index": i} for i, d in enumerate(digits, 1)]


def book(label: str, inside: list[dict[str, Any]], marks: list[dict[str, Any]], text: str = "") -> dict[str, Any]:
    return {"blueprint_book": {"item": "blueprint-book", "label": label, "description": text, "icons": marks, "active_index": 0, "version": VERSION,
                               "blueprints": [{"index": i, **x} for i, x in enumerate(inside)]}}


COLOURS = ("transport-belt", "fast-transport-belt", "express-transport-belt", "turbo-transport-belt", "")


def coloured(records: list[dict[str, Any]], tier: str) -> list[dict[str, Any]]:
    """Those that can be built with these belts: of one colour, and with tunnels they reach. "": those made of several colours."""
    return [r for r in records if (r["one_colour"] and BELTS[tier].max_underground_gap >= r["gap"] if tier else not r["one_colour"])]


def in_colours(records: list[dict[str, Any]], inside: Callable[[list[dict[str, Any]], str | None], list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """A book for every colour of belts, each with what `inside` makes of the layouts that can have it."""
    return [book(WORDS[LANG.get()][tier], inside(some, tier or None), [{"signal": {"name": tier or "splitter"}, "index": 1}]) for tier in COLOURS if (some := coloured(records, tier))]


def sizes(records: list[dict[str, Any]], tier: str | None = None) -> list[dict[str, Any]]:
    by: dict[int, dict[int, list[dict[str, Any]]]] = {}
    for r in sorted(records, key=lambda r: (r["n"], r["m"], shape(r))):
        by.setdefault(r["n"], {}).setdefault(r["m"], []).append(r)
    return [book(WORDS[LANG.get()]["in"].format(n), [book(f"{n}-{m} ({len(rs)})", [blueprint(r, tier) for r in rs], icons(n, m)) for m, rs in outs.items()], icons(n)) for n, outs in by.items()]


def books(records: list[dict[str, Any]], label: str, text: str = "", tier: str | None = None) -> dict[str, Any]:
    """Everything: by colour of belts (only one of them with `tier`, "" for the mixed ones), belts in, belts out."""
    inside = in_colours(records, sizes) if tier is None else sizes(coloured(records, tier), tier or None)
    return book(label, inside, [{"signal": {"name": tier or "splitter"}, "index": 1}], text)


def size_book(records: list[dict[str, Any]], text: str = "") -> dict[str, Any]:
    """One size in every colour."""
    n, m = records[0]["n"], records[0]["m"]
    return book(f"{n}-{m}", in_colours(records, lambda some, tier: [blueprint(r, tier) for r in some]), icons(n, m), text)


def string(node: dict[str, Any]) -> str:
    return "0" + base64.b64encode(zlib.compress(json.dumps(node, separators=(",", ":"), ensure_ascii=False).encode("utf-8"), 9)).decode("ascii")
