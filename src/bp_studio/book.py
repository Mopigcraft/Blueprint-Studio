"""A very big factory as a book of blocks: one block for every product, built and joined by the player.

Every block says what it needs, where it comes in, how much of it, from which block, and what leaves it and for which blocks.
The numbers follow the order of building: a block needs only what the blocks before it make, or what comes from outside.
"""

from __future__ import annotations

from typing import Any

from bp_studio.models import BlueprintVariant, StudioConfig
from bp_studio.oracle import _detect_io_ports
from bp_studio.sections import Section
from bp_studio import words

TEXT = {
    "pl": {
        "book": "Fabryka z {n} bloków: {goal}. Buduj w kolejności numerów; taśmy między blokami kładziesz sam. Przy wejściach i wyjściach: pole (x,y) od lewego górnego rogu.",
        "outside": "Z zewnątrz:",
        "block": "Blok {n}/{of}: {item}",
        "copies": "×{k}, każda {w}×{h}",
        "copy": "{w}×{h}",
        "makes": "Potrzeba {total}/s",
        "measured": "Factorio {real}/s",
        "unmeasured": "nie zmierzone",
        "needs": "Wejścia kopii:",
        "gives": "Wyjścia kopii:",
        "from_block": "z bloku {n}",
        "from_out": "z zewn.",
        "to_blocks": "→ {n}",
        "to_goal": "cel",
        "away": "wywieź",
    },
    "en": {
        "book": "A factory of {n} blocks: {goal}. Build them in the order of their numbers; you lay the belts between them. Inputs and outputs: tile (x,y) from the top left corner.",
        "outside": "From outside:",
        "block": "Block {n}/{of}: {item}",
        "copies": "×{k}, each {w}×{h}",
        "copy": "{w}×{h}",
        "makes": "Needed {total}/s",
        "measured": "Factorio {real}/s",
        "unmeasured": "not measured",
        "needs": "Inputs of a copy:",
        "gives": "Outputs of a copy:",
        "from_block": "from block {n}",
        "from_out": "from outside",
        "to_blocks": "→ {n}",
        "to_goal": "goal",
        "away": "take away",
    },
}
TEXT = words.section("book", TEXT)
LIMIT = 500  # bytes: Factorio cuts a longer description of a blueprint or a book


def _fit(lines: list[str], short: list[str]) -> str:
    """The text within the limit of the game: first without the tiles, then without the last lines."""
    for text in ("\n".join(lines), "\n".join(short)):
        if len(text.encode()) <= LIMIT:
            return text
    while short and len(("\n".join(short) + "\n…").encode()) > LIMIT:
        short = short[:-1]
    return "\n".join(short) + "\n…"


def _num(x: float, lang: str) -> str:
    return words.number(x, lang)


def _icon(name: str, kind: str) -> str:
    return f"[{'fluid' if kind == 'fluid' else 'item'}={name}]"


def _fluids(v: BlueprintVariant) -> set[str]:
    return {e.fluid_name for e in v.entities if e.fluid_name}


def plan_book(parts: list[Section]) -> list[dict[str, Any]]:
    """What the player needs to know about each block, for the page and for the descriptions in the game."""
    maker = {p.item: n for n, p in enumerate(parts, 1)}
    blocks: list[dict[str, Any]] = []
    for n, p in enumerate(parts, 1):
        one = p.layout
        assert one is not None
        k = max(1, p.copies)
        own = p.config.model_copy(update={"target_items_per_sec": p.config.target_items_per_sec / k})
        into, out = _detect_io_ports(one, own)
        fluids = _fluids(one)
        needs: dict[str, dict[str, Any]] = {}
        for port in into:
            got = needs.setdefault(port["name"], {"name": port["name"], "kind": port["kind"], "tiles": []})
            got["tiles"].append([port["x"], port["y"]])
        for name, rate in one.raw_inputs_per_sec.items():
            got = needs.setdefault(name, {"name": name, "kind": "fluid" if name in fluids else "item", "tiles": []})
            got["per_copy"] = round(rate, 3)
        # A copy can make more than its share (the game asked for one more copy): the block takes only what is needed
        load = p.config.target_items_per_sec / max(1e-9, one.items_per_sec * k)
        for got in needs.values():
            got.setdefault("per_copy", 0.0)
            got["need"] = round(got["per_copy"] * k * load, 3)
            got["from"] = maker.get(got["name"])  # None: from outside
        gives: dict[str, dict[str, Any]] = {}
        for port in out:
            got = gives.setdefault(port["name"], {"name": port["name"], "kind": port["kind"], "tiles": []})
            got["tiles"].append([port["x"], port["y"]])
        gives.setdefault(p.item, {"name": p.item, "kind": "fluid" if p.item in fluids else "item", "tiles": []})["per_copy"] = round(one.items_per_sec, 3)
        for name, rate in one.byproducts_per_sec.items():
            gives.setdefault(name, {"name": name, "kind": "fluid" if name in fluids else "item", "tiles": []})["per_copy"] = round(rate, 3)
        blocks.append(
            {
                "number": n,
                "item": p.item,
                "kind": gives[p.item]["kind"],
                "variant_id": one.variant_id,
                "copies": k,
                "width": one.tile_width,
                "height": one.tile_height,
                "per_copy": round(one.items_per_sec, 3),
                "total": round(p.config.target_items_per_sec, 3),
                "real": round(p.real, 3) if p.real else None,
                "needs": sorted(needs.values(), key=lambda x: (x["from"] is None, x["from"] or 0, x["name"])),
                "gives": list(gives.values()),
                "last": n == len(parts),
            }
        )
    for b in blocks:  # where every product goes
        for g in b["gives"]:
            g["to"] = [c["number"] for c in blocks if any(x["name"] == g["name"] for x in c["needs"])]
            g.setdefault("per_copy", 0.0)
    return blocks


def _tile(x: dict[str, Any]) -> str:
    return " " + " ".join(f"({a},{b})" for a, b in x["tiles"][:2]) if x["tiles"] else ""


def block_label(b: dict[str, Any]) -> str:
    """The name of a block in the game, with the icon of its product."""
    return f"{b['number']}. {_icon(b['item'], b.get('kind', 'item'))} ×{b['copies']} {b['width']}x{b['height']}"


def block_text(b: dict[str, Any], count: int, lang: str = "en") -> str:
    """The description of one block in the game: icons instead of names, so that it fits the limit of the game."""
    t = TEXT.get(lang, TEXT["en"])
    w, h = b["width"], b["height"]
    size = t["copies"].format(k=b["copies"], w=w, h=h) if b["copies"] > 1 else t["copy"].format(w=w, h=h)
    head = [
        t["block"].format(n=b["number"], of=count, item=f"{_icon(b['item'], b.get('kind', 'item'))} {size}"),
        t["makes"].format(total=_num(b["total"], lang)) + ", " + (t["measured"].format(real=_num(b["real"], lang)) if b["real"] else t["unmeasured"]),
    ]
    rows: list[tuple[str, str]] = [(t["needs"], "")]
    for x in b["needs"]:
        where = t["from_block"].format(n=x["from"]) if x["from"] else t["from_out"]
        rows.append((f"{_icon(x['name'], x['kind'])} {_num(x['per_copy'], lang)}/s {where}", _tile(x)))
    rows.append((t["gives"], ""))
    for g in b["gives"]:
        where = (
            t["to_blocks"].format(n=", ".join(map(str, g["to"]))) if g["to"]
            else t["to_goal"] if b["last"] and g["name"] == b["item"] else t["away"]
        )
        rows.append((f"{_icon(g['name'], g['kind'])} {_num(g['per_copy'], lang)}/s {where}", _tile(g)))
    return _fit(head + [a + tile for a, tile in rows], head + [a for a, _ in rows])


def book_text(blocks: list[dict[str, Any]], cfg: StudioConfig, lang: str = "en") -> str:
    """The description of the whole book: what it makes, the order, and everything that comes from outside."""
    t = TEXT.get(lang, TEXT["en"])
    goal = f"{_icon(blocks[-1]['item'], blocks[-1].get('kind', 'item'))} {_num(cfg.target_items_per_sec, lang)}/s" if blocks else ""
    lines = [t["book"].format(n=len(blocks), goal=goal)]
    outside: dict[str, float] = {}
    for b in blocks:
        for x in b["needs"]:
            if not x["from"]:
                key = _icon(x["name"], x["kind"])
                outside[key] = outside.get(key, 0.0) + x.get("need", x["per_copy"] * b["copies"])
    if outside:
        lines.append(t["outside"])
        lines += [f"{k} {_num(v, lang)}/s" for k, v in outside.items()]
    return _fit(lines, lines)


def bundle(sim: Any, lang: str = "en") -> dict[str, Any]:
    """A finished book with everything a save keeps: the blocks, their plans, and the blueprint strings with instructions."""
    from bp_studio.exporter import export_blueprint_string, export_book_string

    c = sim.req.config
    blocks = list(sim.book or [])
    variants = list(sim.variants)
    own = [(sim.block_cfgs.get(v.variant_id, c), block_text(b, len(blocks), lang)) for v, b in zip(variants, blocks)]
    label = f"{c.target_recipe} {c.target_items_per_sec:g}/s, {len(blocks)} blocks"
    return {
        "blocks": blocks,
        "string": export_book_string(variants, c, label, book_text(blocks, c, lang), own),
        "layouts": [{"layout": v, "config": cfg, "blueprint": export_blueprint_string(v, cfg, text)} for v, (cfg, text) in zip(variants, own)],
    }


def _temperature(fluid: str) -> int:
    """The usual temperature of a fluid: the endless pipe of a test copy needs one (draftsman refuses none)."""
    from draftsman.data import fluids

    return int(fluids.raw.get(fluid, {}).get("default_temperature", 15))


def _say_hand(bp: Any, names: list[str]) -> None:
    """What the player has to put on the belts: no loader of the copy feeds one lane alone."""
    if names:
        bp.description = (bp.description or "") + "\nPut by hand on their lanes (two things on one entry belt): " + ", ".join(sorted(set(names)))


def test_copy(v: BlueprintVariant, cfg: StudioConfig, description: str | None = None) -> str:
    """The layout with what Factorio's editor needs to run it alone: an endless chest and a loader at every item input, an
    endless pipe at every fluid input, and at every output a loader into a chest that empties itself. The same places as in
    the test in the game (`oracle`), so what works there works here. For the editor or a sandbox game only."""
    from draftsman.constants import Direction
    from draftsman.entity import InfinityContainer, InfinityPipe, Loader

    from bp_studio.exporter import to_draftsman_blueprint
    from bp_studio.oracle import _from_the_left, _way

    loader = {"transport-belt": "loader", "fast-transport-belt": "fast-loader", "express-transport-belt": "express-loader"}.get(cfg.belt_tier, "turbo-loader")
    bp = to_draftsman_blueprint(v, cfg, description)
    into, out = _detect_io_ports(v, cfg)
    way = {(1, 0): Direction.EAST, (-1, 0): Direction.WEST, (0, 1): Direction.SOUTH, (0, -1): Direction.NORTH}
    by_tile: dict[tuple[int, int], int] = {}
    for p in into:
        if p["kind"] == "item":
            by_tile[(p["x"], p["y"])] = by_tile.get((p["x"], p["y"]), 0) + 1
    hand: list[str] = []  # entries a loader cannot feed: two things on one belt, one on each lane
    if "bare" in v.strategy_tag.split("|"):
        # A factory with its ends on its own edge (4.14): the feeder stands behind each end, the sink in front of it, as in `oracle`
        done: set[tuple[int, int]] = set()
        for p in into:
            x, y = p["x"], p["y"]
            dx, dy = _way(v, p, False)
            if p["kind"] == "fluid":
                pipe = InfinityPipe("infinity-pipe", tile_position=(x - dx, y - dy))
                pipe.set_infinite_fluid(p["name"], 1.0, "at-least", _temperature(p["name"]))
                bp.entities.append(pipe)
                continue
            if by_tile.get((x, y), 0) > 1 or "lane" in p:
                hand.append(p["name"])
                continue
            if (x, y) in done:
                continue
            done.add((x, y))
            chest = InfinityContainer("infinity-chest", tile_position=(x - 3 * dx, y - 3 * dy))
            chest.set_infinity_filter(0, p["name"], "at-least", 200)
            bp.entities.append(chest)
            bp.entities.append(Loader(loader, tile_position=(min(x - dx, x - 2 * dx), min(y - dy, y - 2 * dy)), direction=way[(dx, dy)], io_type="output"))
        for p in out:
            x, y = p["x"], p["y"]
            dx, dy = _way(v, p, True)
            if p["kind"] == "fluid":
                pipe = InfinityPipe("infinity-pipe", tile_position=(x + dx, y + dy))
                pipe.set_infinite_fluid(p["name"], 0.0, "at-most", _temperature(p["name"]))
                bp.entities.append(pipe)
                continue
            bp.entities.append(Loader(loader, tile_position=(min(x + dx, x + 2 * dx), min(y + dy, y + 2 * dy)), direction=way[(dx, dy)], io_type="input"))
            sink = InfinityContainer("infinity-chest", tile_position=(x + 3 * dx, y + 3 * dy))
            sink.remove_unfiltered_items = True
            bp.entities.append(sink)
        _say_hand(bp, hand)
        bp.label = f"{bp.label} (test)"
        return bp.to_string()
    for p in into:
        x, y, west = p["x"], p["y"], _from_the_left(v, p)
        if by_tile.get((x, y), 0) > 1 or "lane" in p:  # a second chest and loader would stand on the first
            hand.append(p["name"])
            continue
        if p["kind"] == "fluid":
            pipe = InfinityPipe("infinity-pipe", tile_position=(-1, y) if west else (x, y - 1))
            pipe.set_infinite_fluid(p["name"], 1.0, "at-least", _temperature(p["name"]))
            bp.entities.append(pipe)
            continue
        chest = InfinityContainer("infinity-chest", tile_position=(-3, y) if west else (x, y - 3))
        chest.set_infinity_filter(0, p["name"], "at-least", 200)
        bp.entities.append(chest)
        bp.entities.append(Loader(loader, tile_position=(-2, y) if west else (x, y - 2), direction=Direction.EAST if west else Direction.SOUTH, io_type="output"))
    for p in out:
        x, y = p["x"], p["y"]
        if p["kind"] == "fluid":
            pipe = InfinityPipe("infinity-pipe", tile_position=(x + 1, y))
            pipe.set_infinite_fluid(p["name"], 0.0, "at-most", _temperature(p["name"]))
            bp.entities.append(pipe)
            continue
        bp.entities.append(Loader(loader, tile_position=(x + 1, y), direction=Direction.EAST, io_type="input"))
        sink = InfinityContainer("infinity-chest", tile_position=(x + 3, y))
        sink.remove_unfiltered_items = True  # what comes in disappears
        bp.entities.append(sink)
    _say_hand(bp, hand)
    bp.label = f"{bp.label} (test)"
    return bp.to_string()
