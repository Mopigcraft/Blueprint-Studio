"""Cuts a blueprint into pieces small enough for a bridge to the game (many place at most 300 entities at once).

The area is halved again and again, across its longer side, until every piece is small enough, so the pieces are compact
and go from the top left to the bottom right. Every entity is in exactly one piece, and position in the piece + `offset` =
position in the whole layout, counted from its top left corner (as `ports` in the answers of the MCP server).

Never cut: a tunnel (both ends of an underground belt or pipe) and things joined by circuit wire. Copper wires between
poles cannot all stay whole. The game joins the poles of a new piece to those that stand by itself, so the power network is
one again (checked in Factorio 2.1, `agent/check_chunks.py`), but not always with the same wires. Those that cross a border
are listed in `wires_to_earlier`, and `seams` makes a blueprint of just the poles at the borders with these wires: pasted
over the finished layout it places nothing new and adds what is missing.
"""

from __future__ import annotations

from collections import Counter, defaultdict
import copy
import functools
import math
from typing import Any

from bp_studio.exporter import export_blueprint_string
from bp_studio.models import BlueprintVariant, StudioConfig
from bp_studio.rivals import decode, encode

DEFAULT_MAX = 300
LEAST_MAX = 50
Tile = tuple[int, int]
WAYS: dict[int, Tile] = {0: (0, -1), 4: (1, 0), 8: (0, 1), 12: (-1, 0)}
COPPER = {5, 6}  # connector numbers of poles (5) and power switches (5, 6)


@functools.cache
def _facts(name: str) -> tuple[int, int, int, str]:
    """(width, height, how many tiles a tunnel end reaches or 0, type) of an entity that faces north, from the game's data."""
    from draftsman.data import entities

    raw = entities.raw.get(name)
    if raw is None:
        raise ValueError(f"'{name[:60]}' is not in Factorio 2.1 + Space Age: blueprints with mods cannot be cut.")
    (x0, y0), (x1, y1) = (tuple(p.values()) if isinstance(p, dict) else p for p in raw.get("collision_box") or ((0, 0), (0, 0)))
    kind = str(raw.get("type", ""))
    reach = 0
    if kind == "underground-belt":
        reach = int(raw["max_distance"])
    elif kind == "pipe-to-ground":
        links = raw["fluid_box"]["pipe_connections"]
        reach = max(int(c.get("max_underground_distance") or 0) for c in (links.values() if isinstance(links, dict) else links))
    return max(1, math.ceil(x1 - x0)), max(1, math.ceil(y1 - y0)), reach, kind


def _box(e: dict[str, Any]) -> tuple[int, int, int, int]:
    """Tiles from (left, top) up to, not with, (right, bottom)."""
    w, h, _, _ = _facts(e["name"])
    if e.get("direction", 0) in (4, 12):
        w, h = h, w
    x, y = e["position"]["x"], e["position"]["y"]
    left, top = math.floor(x - w / 2 + 0.01), math.floor(y - h / 2 + 0.01)
    return left, top, left + w, top + h


@functools.cache
def _item_of(name: str) -> tuple[str, int]:
    """The item that builds an entity: the one with its name, else what the game says."""
    from draftsman.data import entities, items

    if name in items.raw:
        return name, 1
    by = entities.raw.get(name, {}).get("placeable_by")
    by = by[0] if isinstance(by, list) and by else by
    return (str(by["item"]), int(by.get("count", 1))) if isinstance(by, dict) else (name, 1)


def count_things(entities: list[dict[str, Any]]) -> tuple[dict[str, int], dict[str, int]]:
    """(what to build it from, what goes into the machines), most first, from the entities of a decoded blueprint."""
    things: Counter[str] = Counter()
    inside: Counter[str] = Counter()
    for e in entities:
        item, n = _item_of(e["name"])
        things[item] += n
        plans = e.get("items") or []
        if isinstance(plans, dict):  # 1.1 writes only the numbers
            inside.update({str(k): int(n) for k, n in plans.items()})
            continue
        for plan in plans:
            spots = plan.get("items") or {}
            inside[plan["id"]["name"]] += sum(int(s.get("count", 1)) for s in spots.get("in_inventory") or []) + int(spots.get("grid_count") or 0)
    return dict(things.most_common()), dict(inside.most_common())


def _tunnels(entities: list[dict[str, Any]]) -> list[tuple[int, int]]:
    """Pairs of ends (by place in the list) that belong together, found as the game does: the nearest one that fits."""
    at = {(math.floor(e["position"]["x"]), math.floor(e["position"]["y"])): k for k, e in enumerate(entities) if _facts(e["name"])[2]}
    pairs = []
    for (x, y), k in at.items():
        e = entities[k]
        reach, kind = _facts(e["name"])[2:]
        way = e.get("direction", 0)
        if way not in WAYS:
            continue
        dx, dy = WAYS[way]
        if kind == "underground-belt":
            if e.get("type", "input") != "input":  # the game leaves "input" out
                continue
            other = (way, "output")
        else:  # a pipe points to its open end, the tunnel goes the other way
            dx, dy, other = -dx, -dy, ((way + 8) % 16, "input")
        for n in range(1, reach + 1):
            m = at.get((x + dx * n, y + dy * n))
            if m is None or entities[m]["name"] != e["name"]:
                continue
            o = entities[m]
            if (o.get("direction", 0), o.get("type", "input")) == other:
                pairs.append((k, m))
                break
            if kind == "underground-belt" and o.get("direction", 0) == way:
                break  # another entrance of the same line: this one has no partner
    return pairs


def _groups(entities: list[dict[str, Any]], wires: list[list[int]], number: dict[int, int], most: int) -> list[list[int]]:
    """Entities that must stay together."""
    root = list(range(len(entities)))

    def find(k: int) -> int:
        while root[k] != k:
            root[k] = root[root[k]]
            k = root[k]
        return k

    def joined(pairs: list[tuple[int, int]]) -> list[list[int]]:
        for a, b in pairs:
            root[find(a)] = find(b)
        out = defaultdict(list)
        for k in range(len(entities)):
            out[find(k)].append(k)
        return list(out.values())

    tunnels = _tunnels(entities)
    plain = joined(tunnels)
    circuit = [(number[a], number[b]) for a, ca, b, cb in wires if not {ca, cb} <= COPPER]
    whole = joined(circuit)
    if all(len(g) <= most for g in whole):
        return whole
    return plain  # one circuit bigger than a piece: its wires are cut and listed like those of the poles


def _halves(groups: list[list[int]], middle: list[tuple[float, float]], most: int) -> list[list[int]]:
    total = sum(map(len, groups))
    if total <= most or len(groups) == 1:
        return [[k for g in groups for k in g]]
    parts = math.ceil(total / most)
    first = parts // 2
    span = [max(m[i] for m in middle) - min(m[i] for m in middle) for i in (0, 1)]
    axis = 0 if span[0] >= span[1] else 1
    order = sorted(range(len(groups)), key=lambda g: (middle[g][axis], middle[g][1 - axis]))
    goal = total * first / parts
    size, cut = 0, 0
    for n, g in enumerate(order[:-1], 1):
        if cut and (size + len(groups[g]) > first * most or size >= goal):
            break
        size, cut = size + len(groups[g]), n
    out = []
    for side in (order[:cut], order[cut:]):
        out += _halves([groups[g] for g in side], [middle[g] for g in side], most)
    return out


def _single(source: str | dict[str, Any]) -> dict[str, Any]:
    data = decode(source) if isinstance(source, str) else source
    bp = data.get("blueprint")
    if not isinstance(bp, dict):
        raise ValueError("Only a single blueprint can be cut, not a book.")
    if not bp.get("entities"):
        raise ValueError("The blueprint has no entities.")
    if bp.get("schedules") or bp.get("stock_connections"):
        raise ValueError("Blueprints with trains cannot be cut.")
    if any(e.get("neighbours") or e.get("connections") for e in bp["entities"]):
        raise ValueError("This blueprint is from Factorio 1.1: import it into the game and export it again.")
    return bp


def split(source: str | dict[str, Any], max_entities: int = DEFAULT_MAX) -> list[dict[str, Any]]:
    """The pieces of a blueprint string (or its decoded form), in the order to build them."""
    if max_entities < 2:
        raise ValueError("max_entities must be at least 2.")  # a tunnel has two ends
    bp = _single(source)
    entities = bp["entities"]
    wires = bp.get("wires") or []
    number = {e["entity_number"]: k for k, e in enumerate(entities)}
    boxes = [_box(e) for e in entities]
    left, top = min(b[0] for b in boxes), min(b[1] for b in boxes)
    groups = _groups(entities, wires, number, max_entities)
    middle = [(sum(entities[k]["position"]["x"] for k in g) / len(g), sum(entities[k]["position"]["y"] for k in g) / len(g)) for g in groups]
    pieces = [sorted(p) for p in _halves(groups, middle, max_entities)]
    piece_of = {k: n for n, piece in enumerate(pieces) for k in piece}
    rails = any("rail" in _facts(e["name"])[3] or _facts(e["name"])[3] == "train-stop" for e in entities)

    def place(k: int) -> dict[str, Any]:
        p = entities[k]["position"]
        return {"name": entities[k]["name"], "x": p["x"] - left, "y": p["y"] - top}

    inner: dict[int, list[list[int]]] = defaultdict(list)
    crossing: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for a, ca, b, cb in wires:
        ka, kb = number[a], number[b]
        if piece_of[ka] == piece_of[kb]:
            inner[piece_of[ka]].append([a, ca, b, cb])
        else:  # told with the later piece: only then both ends stand
            if piece_of[ka] < piece_of[kb]:
                ka, ca, kb, cb = kb, cb, ka, ca
            crossing[piece_of[ka]].append({"from": place(ka), "to": place(kb), "wire": "copper" if {ca, cb} <= COPPER else "circuit"})

    out = []
    for n, piece in enumerate(pieces):
        x0, y0 = min(boxes[k][0] for k in piece), min(boxes[k][1] for k in piece)
        if rails:  # rails stand on a grid of two tiles
            x0, y0 = left + (x0 - left) // 2 * 2, top + (y0 - top) // 2 * 2
        new = {entities[k]["entity_number"]: i for i, k in enumerate(piece, 1)}
        part = {key: copy.deepcopy(v) for key, v in bp.items() if key not in
                ("entities", "wires", "tiles", "snap-to-grid", "absolute-snapping", "position-relative-to-grid")}
        part["label"] = f"{str(bp.get('label') or 'Blueprint')[:150]} ({n + 1}/{len(pieces)})"
        part["entities"] = [
            {**copy.deepcopy(entities[k]), "entity_number": new[entities[k]["entity_number"]],
             "position": {"x": entities[k]["position"]["x"] - x0, "y": entities[k]["position"]["y"] - y0}} for k in piece]
        if inner[n]:
            part["wires"] = [[new[a], ca, new[b], cb] for a, ca, b, cb in inner[n]]
        if n == 0 and bp.get("tiles"):  # the ground first, under everything that follows
            part["tiles"] = [{**t, "position": {"x": t["position"]["x"] - x0, "y": t["position"]["y"] - y0}} for t in bp["tiles"]]
        materials, modules = count_things(part["entities"])
        out.append({
            "index": n + 1, "total": len(pieces), "entities_count": len(piece), "offset": {"x": x0 - left, "y": y0 - top},
            "width": max(boxes[k][2] for k in piece) - x0, "height": max(boxes[k][3] for k in piece) - y0,
            "blueprint": encode({"blueprint": part}), "materials": materials, **({"modules": modules} if modules else {}),
            **({"wires_to_earlier": crossing[n]} if crossing[n] else {}),
        })
    return out


def split_variant(v: BlueprintVariant, cfg: StudioConfig, max_entities: int = DEFAULT_MAX) -> list[dict[str, Any]]:
    return split(export_blueprint_string(v, cfg), max_entities)


def seams(source: str | dict[str, Any], pieces: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The wires between the pieces as a blueprint of the poles (or combinators) they join; None when nothing was cut.

    Pasted over the finished layout at its offset it finds everything standing and only adds the wires."""
    cut = {tuple(sorted(((w["from"]["x"], w["from"]["y"]), (w["to"]["x"], w["to"]["y"])))) for p in pieces for w in p.get("wires_to_earlier", [])}
    if not cut:
        return None
    bp = _single(source)
    boxes = {e["entity_number"]: _box(e) for e in bp["entities"]}
    left, top = min(b[0] for b in boxes.values()), min(b[1] for b in boxes.values())
    at = {e["entity_number"]: (e["position"]["x"] - left, e["position"]["y"] - top) for e in bp["entities"]}
    wires = [w for w in bp["wires"] if tuple(sorted((at[w[0]], at[w[2]]))) in cut]
    ends = sorted({n for w in wires for n in (w[0], w[2])})
    x0, y0 = min(boxes[n][0] for n in ends), min(boxes[n][1] for n in ends)
    new = {n: i for i, n in enumerate(ends, 1)}
    part = {"item": "blueprint", "label": f"{str(bp.get('label') or 'Blueprint')[:150]} (wires)", "version": bp.get("version", 0),
            "entities": [{**copy.deepcopy(e), "entity_number": new[e["entity_number"]],
                          "position": {"x": e["position"]["x"] - x0, "y": e["position"]["y"] - y0}} for e in bp["entities"] if e["entity_number"] in new],
            "wires": [[new[a], ca, new[b], cb] for a, ca, b, cb in wires]}
    part["entities"].sort(key=lambda e: e["entity_number"])
    return {"offset": {"x": x0 - left, "y": y0 - top}, "entities_count": len(ends), "wires": len(wires), "blueprint": encode({"blueprint": part})}
