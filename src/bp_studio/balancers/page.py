"""What the tab "Balancers" of the page asks for: which sizes there are, every layout of one size, one of them as a
blueprint, and whole blueprint books.

Two files: our own layouts (`base.json`) and those of players (`known.json`, with where each came from; the program works
without it). In all of them the entries are side by side on the left and the exits side by side on the right. Only what
Factorio itself has been seen doing right is offered (tools/balancer_verify.py, balancer_known_game.py).
"""

from __future__ import annotations

import hashlib
import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from bp_studio.balancers import known, known_book, store
from bp_studio.balancers.tiles import TIERS, Layout
from bp_studio.catalog import BELTS
from bp_studio.models import BlueprintVariant, Direction21, PlacedEntity

KNOWN = Path(__file__).with_name("known.json")
OURS = "Blueprint Studio"
OURS_ON, KNOWN_ON = "transport-belt", "turbo-transport-belt"  # the belts they were tried on in the game


def _of_ours(record: dict[str, Any], turned: bool) -> dict[str, Any]:
    layout: Layout = store.layout_of(record)
    layout = layout.mirrored() if turned else layout
    parts = []
    kinds = {"belt": "belt", "splitter": "splitter"}
    for e in layout.entities(TIERS[0]):
        kind = "in" if e.io_type == "input" else "out" if e.io_type == "output" else kinds["splitter" if "splitter" in e.name else "belt"]
        parts.append(known.Part(e.x, e.y, kind, (e.direction.value // 4 - 1) % 4, known.lowest_tier(layout.gap)))
    k = known.Known(tuple(sorted(parts)), tuple(known.Port(0, y, 0) for y in layout.ins), tuple(known.Port(layout.length - 1, y, 0) for y in layout.outs))
    return {**known.write(k), "along": k.along, "across": k.across, "splitters": k.splitters, "one_colour": True, "plain": True, "take": True,
            "lanes": False, "unlimited": record["unlimited"], "worst": record["worst"], "sources": [[OURS, ""]], "game": True}


@lru_cache(maxsize=4)
def _load(path: Path, changed: float) -> dict[tuple[int, int], list[dict[str, Any]]]:
    records = [r for r in json.loads(path.read_text(encoding="utf-8")) if r.get("game") is True] if changed else []
    have = {(r["n"], r["m"], r["parts"]) for r in records}
    for r in store.load()["layouts"]:
        for turned, key in ((False, "game"), (True, "game_back")):
            if r.get(key) is True and not (turned and r["n"] == r["m"]):
                mine = _of_ours(r, turned)
                if (mine["n"], mine["m"], mine["parts"]) not in have:
                    records.append(mine)
    out: dict[tuple[int, int], list[dict[str, Any]]] = {}
    for r in sorted(known_book.neatest(records), key=lambda r: (r["n"], r["m"], known_book.shape(r))):
        out.setdefault((r["n"], r["m"]), []).append({**r, "id": hashlib.sha1(f"{r['n']}-{r['m']} {r['parts']}".encode()).hexdigest()[:12]})
    return out


def layouts() -> dict[tuple[int, int], list[dict[str, Any]]]:
    """Everything on offer by size, each size from the widest and shortest layout to the narrowest and longest."""
    return _load(KNOWN, KNOWN.stat().st_mtime if KNOWN.is_file() else 0.0)


def options() -> dict[str, Any]:
    """"n-m" -> how many layouts there are."""
    return {"tiers": list(TIERS), "pairs": {f"{n}-{m}": len(x) for (n, m), x in layouts().items()}}


def size_facts(r: dict[str, Any]) -> dict[str, Any]:
    source, label = r["sources"][0]
    return {"id": r["id"], "across": r["across"], "along": r["along"], "splitters": r["splitters"], "unlimited": bool(r["unlimited"]), "lanes": r["lanes"],
            "take": r["take"], "worst": r["worst"], "tier": known.lowest_tier(r["gap"]) if r["one_colour"] else None,
            "checked": None if not r["one_colour"] else OURS_ON if source == OURS and not label else KNOWN_ON,
            "source": source, "label": label.rsplit(" / ", 1)[-1][:80]}


def size(n: int, m: int) -> list[dict[str, Any]]:
    found = layouts().get((n, m))
    if not found:
        raise ValueError(f"there is no balancer for {n} belts in and {m} out")
    return [size_facts(r) for r in found]


def build(n: int, m: int, which: str = "", tier: str = TIERS[0]) -> tuple[BlueprintVariant, dict[str, Any], str]:
    """One layout as the drawing wants it (belts run east), what to say about it, and its blueprint (the same way).

    `which`: its id, else the smallest one. A layout whose tunnels are too long for `tier` gets the slowest belts that do."""
    if tier not in TIERS:
        raise ValueError("no such belt")
    found = layouts().get((n, m))
    if not found:
        raise ValueError(f"there is no balancer for {n} belts in and {m} out")
    record = next((r for r in found if r["id"] == which), None) or min(found, key=lambda r: (r["along"] * r["across"], r["splitters"]))
    layout = known.read(record)
    if record["one_colour"]:
        tier = tier if BELTS[tier].max_underground_gap >= record["gap"] else known.lowest_tier(record["gap"])
        layout = layout.in_tier(tier)
    entities = []
    for p in layout.parts:
        b = BELTS[p.tier]
        two = p.kind == "splitter"
        rules = {k: v for k, v in (("input_priority", p.first_in), ("output_priority", p.first_out)) if v}
        if p.shut:
            rules["filter"] = {"name": "deconstruction-planner"}
        entities.append(PlacedEntity(
            name=b.splitter_name if two else b.belt_name if p.kind == "belt" else b.underground_name, x=p.x, y=p.y, width=2 if two and p.way % 2 else 1,
            height=2 if two and p.way % 2 == 0 else 1, direction=Direction21((p.way + 1) % 4 * 4), role="in_belt",
            io_type={"in": "input", "out": "output"}.get(p.kind), splitter=rules or None))  # type: ignore[arg-type]
    variant = BlueprintVariant(
        variant_id="balancer", path_name=f"Balancer {n}-{m}", path_tagline="", strategy_tag="balancer|rows", entities=entities,
        tile_width=layout.along, tile_height=layout.across, occupied_tiles=sum(e.width * e.height for e in entities),
        items_per_sec=0.0, power_mw=0.0, beacons_avg=0.0, max_belt_load_pct=100.0)
    return variant, {"n": n, "m": m, **size_facts(record), "drawn": tier if record["one_colour"] else None}, known_book.string(known_book.blueprint(record, tier))


def book(n: int = 0, m: int = 0) -> str:
    """Every layout of one size in every colour of belts as a blueprint book, or, without a size, of all of them."""
    every, words = layouts(), known_book.WORDS[known_book.LANG.get()]
    if not n:
        return known_book.string(known_book.books([r for x in every.values() for r in x], words["all"], words["book"]))
    if (n, m) not in every:
        raise ValueError(f"there is no balancer for {n} belts in and {m} out")
    return known_book.string(known_book.size_book(every[n, m], words["book"]))
