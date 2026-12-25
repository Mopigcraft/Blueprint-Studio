"""Red and green wires, combinators and things that only stand, in a player's blueprint.

The count takes everything that a signal switches as switched on (measured in Factorio 2.1: a condition that is true
changes nothing, one that is false stops the arm), so it is the most the blueprint can make. What a signal sets (a
filter, a recipe) cannot be taken as anything, such a blueprint is refused. A changed layout keeps every wire: a belt
that is wired stays that belt, and no wire may get too long.
"""

from __future__ import annotations

import math
from typing import Any

from draftsman.data import entities as game

# They move no item and make nothing: they stand there and need their place
STANDS = {
    "solar-panel", "accumulator", "lightning-rod", "lightning-collector", "land-mine", "electric-energy-interface",
    "gun-turret", "laser-turret", "flamethrower-turret", "rocket-turret", "tesla-turret", "railgun-turret", "artillery-turret",
}
SIGNALS = {"arithmetic-combinator", "decider-combinator", "selector-combinator", "power-switch"}
SWITCH = "power-switch"
COPPER = ("5", "6", "Cu0", "Cu1", "pole")  # connectors of copper wires, in the words of 2.0 and of 1.1

Link = tuple[str, int, str]  # connector here, the other thing (its place in the blueprint), connector there


def needs_power(name: str) -> bool:
    return (game.raw.get(name, {}).get("energy_source") or {}).get("type") == "electric"


def reach(name: str, copper: bool) -> float:
    """How far a wire from this thing goes, from the game's data."""
    raw = game.raw.get(name, {})
    if copper or raw.get("type") == "electric-pole":
        return float(raw.get("maximum_wire_distance") or raw.get("wire_max_distance") or 0)
    return float(raw.get("circuit_wire_max_distance") or 0)


def _links(bp: dict[str, Any], old: bool, copper: bool) -> set[tuple[int, str, int, str]]:
    """Every wire once: (thing, connector, thing, connector). `copper`: the power wires as well."""
    place = {int(e.get("entity_number") or 0): i for i, e in enumerate(bp["entities"])}
    out: set[tuple[int, str, int, str]] = set()

    def add(a: int, ca: str, b: int, cb: str) -> None:
        out.add((a, ca, b, cb) if (a, ca) <= (b, cb) else (b, cb, a, ca))

    if not old:
        for a, ca, b, cb in bp.get("wires") or []:
            if a in place and b in place and (copper or ca < 5 and cb < 5):
                add(place[a], str(ca), place[b], str(cb))
        return out
    for i, e in enumerate(bp["entities"]):
        for side, value in (e.get("connections") or {}).items():
            if side in ("1", "2"):
                for colour, ends in value.items():
                    for t in ends:
                        if t.get("entity_id") in place:
                            add(i, f"{side}.{colour}", place[t["entity_id"]], f"{t.get('circuit_id', 1)}.{colour}")
            elif copper:
                for t in value:
                    if t.get("entity_id") in place:
                        add(i, side, place[t["entity_id"]], "pole")
        for n in (e.get("neighbours") or []) if copper else []:
            if n in place:
                add(i, "pole", place[n], "pole")
    return out


def _effect(name: str, e: dict[str, Any], old: bool, wired: bool, arms: set[str], belts: set[str], machines: set[str]) -> str:
    """What a signal does to this thing: "" nothing, "switch" turns it on and off, "set" says what it moves or makes."""
    c = e.get("control_behavior") or {}
    if name not in arms | belts | machines | {SWITCH}:
        return ""
    switched = bool(c.get("connect_to_logistic_network"))  # without roboports too: a false condition stops it
    if wired and old:
        if name in arms:
            mode = c.get("circuit_mode_of_operation", 0)
            if mode == 1:
                return "set"
            switched |= mode == 0 and "circuit_condition" in c or mode == 4 or bool(c.get("circuit_set_stack_size"))
        elif name in belts:
            switched |= bool(c.get("circuit_enable_disable"))
        elif name == SWITCH:
            switched = True
    elif wired:
        if c.get("set_recipe") and name in machines or c.get("circuit_set_filters") and name in arms:
            return "set"
        if name in belts and any(c.get(k) for k in ("set_filter", "set_input_side", "set_output_side")):
            return "set"
        switched |= bool(c.get("circuit_enabled") or c.get("circuit_set_stack_size")) or name == SWITCH
    return "switch" if switched else ""


def read(bp: dict[str, Any], names: list[str], old: bool, arms: set[str], belts: set[str], machines: set[str]) -> tuple[dict[int, list[Link]], set[int], int, bool]:
    """(wires of every thing that has some, things that must stay themselves, how many a signal switches, is anything set by a signal).
    With a power switch the copper wires are the player's choice too and are kept like the others."""
    found = _links(bp, old, SWITCH in names)
    links: dict[int, list[Link]] = {}
    kept: set[int] = set()
    wired: set[int] = set()
    for a, ca, b, cb in sorted(found):
        links.setdefault(a, []).append((ca, b, cb))
        kept |= {a, b}
        if ca not in COPPER:
            wired |= {a, b}
    switched, fixed = 0, False
    for i, (name, e) in enumerate(zip(names, bp["entities"])):
        effect = _effect(name, e, old, i in wired, arms, belts, machines)
        if effect:
            kept.add(i)
        switched += effect == "switch"
        fixed |= effect == "set"
    return links, kept, switched, fixed


def _centre(e: Any) -> tuple[float, float]:
    return e.x + e.width / 2, e.y + e.height / 2


def holds(before: list[Any], after: list[Any]) -> bool:
    """Is every wire of the changed layout still in reach? A wire that is no longer along either axis than it was in the
    player's blueprint is in reach too: the game measures a little more generously than a circle of 9 tiles."""
    was = {e.source: _centre(e) for e in before if e.kept}
    now = {e.source: e for e in after if e.kept}
    if was.keys() - now.keys():
        return False
    for e in now.values():
        for connector, other, _ in e.links:
            o = now[other]
            (ax, ay), (bx, by), (px, py), (qx, qy) = _centre(e), _centre(o), was[e.source], was[other]
            if abs(ax - bx) <= abs(px - qx) + 1e-9 and abs(ay - by) <= abs(py - qy) + 1e-9:
                continue
            if math.hypot(ax - bx, ay - by) > min(reach(e.name, connector in COPPER), reach(o.name, connector in COPPER)) + 1e-9:
                return False
    return True


def pairs(entities: list[Any]) -> list[tuple]:
    """Every wire by the places of its ends, to compare two layouts."""
    x, y = min(e.x for e in entities), min(e.y for e in entities)
    by = {e.source: e for e in entities if e.kept}
    out = []
    for e in by.values():
        for connector, other, there in e.links:
            o = by.get(other)
            ends = [(e.x - x, e.y - y, connector), (o.x - x, o.y - y, there) if o else (-1, -1, there)]
            out.append(tuple(sorted(ends)))
    return sorted(out)


def rewrite(raw: dict[str, Any], number: dict[int, int], copper: bool) -> None:
    """The wires written on an entry of a 1.1 blueprint, with the new numbers. `number`: old entity number -> new."""
    for side, value in list((raw.get("connections") or {}).items()):
        lists = value.values() if isinstance(value, dict) else [value]
        for ends in lists:
            ends[:] = [{**t, "entity_id": number[t["entity_id"]]} for t in ends if t.get("entity_id") in number]
    if copper and raw.get("neighbours"):
        raw["neighbours"] = [number[n] for n in raw["neighbours"] if n in number]
