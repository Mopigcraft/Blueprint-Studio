"""Blueprints made by people, measured by the same rules as ours.

A blueprint string from anywhere (Factorio Prints, a friend, the game) is read here: what it makes, from what, with which
machines and modules, and how much ground it takes. `rival_measure.py` then runs it in Factorio.
"""

from __future__ import annotations

import base64
import json
import math
import zlib
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Iterator

from bp_studio import own_machines
from bp_studio.catalog import MACHINES, READ_ONLY, RECIPES

BELT_TIERS = ("transport-belt", "fast-transport-belt", "express-transport-belt", "turbo-transport-belt")
INSERTER_TIERS = ("burner-inserter", "inserter", "long-handed-inserter", "fast-inserter", "bulk-inserter", "stack-inserter")
FURNACES = {"stone-furnace", "steel-furnace", "electric-furnace"}
# A layout with these needs more than belts and power: trains, robots or another planet's machines that we do not feed
NEEDS_MORE = {
    "straight-rail", "curved-rail-a", "curved-rail-b", "half-diagonal-rail", "legacy-straight-rail", "legacy-curved-rail",
    "locomotive", "cargo-wagon", "fluid-wagon", "train-stop", "roboport", "passive-provider-chest", "active-provider-chest",
    "storage-chest", "buffer-chest", "logistic-chest-passive-provider", "logistic-chest-active-provider",
    "logistic-chest-storage", "logistic-chest-buffer", "rocket-silo", "lab", "biolab", "space-platform-hub", "asteroid-collector",
    "thruster", "cargo-landing-pad", "agricultural-tower",
    # Requester chests are filled by robots; the test filled them by hand, for free (4.14.2)
    "requester-chest", "logistic-chest-requester",
}
# Old names of 1.1 blueprints; the game renames them on import, we rename them to count them right
RENAMED = {"filter-inserter": "fast-inserter", "stack-filter-inserter": "bulk-inserter", "stack-inserter": "bulk-inserter"}


# Science packs had numbers before the game gave them names (0.15 and 0.16)
OLD_RECIPES = {
    "science-pack-1": "automation-science-pack", "science-pack-2": "logistic-science-pack",
    "science-pack-3": "chemical-science-pack", "high-tech-science-pack": "utility-science-pack",
}
# Items and recipes that got another name in 2.0 (the game's own list, data/base/migrations); it writes them over by itself
_CHESTS = {f"logistic-chest-{k}": f"{k}-chest" for k in ("passive-provider", "active-provider", "storage", "buffer", "requester")}
_MODULES = {f"effectivity-module{k}": f"efficiency-module{k}" for k in ("", "-2", "-3")}
OLD_ITEMS = {**RENAMED, **_CHESTS, **_MODULES, "empty-barrel": "barrel", "used-up-uranium-fuel-cell": "depleted-uranium-fuel-cell"}
MOST_BYTES = 50_000_000  # unpacked; the biggest books people share are a few million


def decode(text: str) -> dict[str, Any]:
    text = text.strip()
    if not text or text[0] != "0":
        raise ValueError("Not a Factorio blueprint string.")
    # A few million characters can unpack to gigabytes: stop at the limit instead of filling the memory
    unpack = zlib.decompressobj()
    raw = unpack.decompress(base64.b64decode(text[1:]), MOST_BYTES)
    if unpack.unconsumed_tail or len(raw) >= MOST_BYTES:
        raise ValueError("The blueprint string is too big.")
    if not unpack.eof:
        raise ValueError("The blueprint string is cut off.")
    return json.loads(raw.decode("utf-8"))


def encode(data: dict[str, Any]) -> str:
    raw = json.dumps(data, separators=(",", ":")).encode("utf-8")
    return "0" + base64.b64encode(zlib.compress(raw, 9)).decode("ascii")


def blueprints(data: dict[str, Any], path: str = "") -> Iterator[tuple[str, dict[str, Any]]]:
    """Every single blueprint in a string, books opened. Path: labels from the book down."""
    if "blueprint" in data:
        bp = data["blueprint"]
        yield (path + " / " if path else "") + str(bp.get("label") or "blueprint"), bp
    elif "blueprint_book" in data:
        book = data["blueprint_book"]
        here = (path + " / " if path else "") + str(book.get("label") or "book")
        for child in book.get("blueprints") or []:
            yield from blueprints(child, here)


def _size(name: str, direction: int) -> tuple[float, float]:
    from draftsman.data import entities

    box = (entities.raw.get(name) or {}).get("collision_box") or [[-0.4, -0.4], [0.4, 0.4]]
    w, h = math.ceil(box[1][0] - box[0][0] - 0.01), math.ceil(box[1][1] - box[0][1] - 0.01)
    w, h = max(1, w), max(1, h)
    return (h, w) if direction % 8 == 4 else (w, h)  # 2.0 has 16 directions: 4 and 12 turn a box


def bounds(bp: dict[str, Any]) -> tuple[float, float, float, float]:
    """Left, top, right, bottom of everything that stands (tiles under it do not count, as with our layouts)."""
    x0 = y0 = math.inf
    x1 = y1 = -math.inf
    old = int(bp.get("version") or 0) < (2 << 48)
    for e in bp.get("entities") or []:
        d = int(e.get("direction") or 0) * (2 if old else 1)
        w, h = _size(RENAMED.get(e["name"], e["name"]) if old else e["name"], d)
        x, y = e["position"]["x"], e["position"]["y"]
        x0, y0, x1, y1 = min(x0, x - w / 2), min(y0, y - h / 2), max(x1, x + w / 2), max(y1, y + h / 2)
    return x0, y0, x1, y1


def slots_of(name: str) -> int | None:
    """Module slots of a machine or beacon; None for what we do not know."""
    return 2 if name == "beacon" else MACHINES[name].module_slots if name in MACHINES else None


def _modules(e: dict[str, Any]) -> Counter[str]:
    """Modules in a machine: 1.1 wrote {name: count}, 2.0 writes a list of insert plans."""
    items = e.get("items")
    out: Counter[str] = Counter()
    if isinstance(items, dict):
        out.update({k: int(v) for k, v in items.items() if "module" in k})
    elif isinstance(items, list):
        for plan in items:
            name = (plan.get("id") or {}).get("name", "")
            if "module" in name:
                out[name] += sum(int(s.get("count", 1)) for s in (plan.get("items") or {}).get("in_inventory") or [{}])
    left = slots_of(e.get("name", ""))
    if left is not None:  # the game leaves out what does not fit
        for name in out:
            out[name] = min(max(out[name], 0), left)
            left -= out[name]
        out = +out
    return out


def today(bp: dict[str, Any]) -> dict[str, Any]:
    """The same blueprint with today's names of recipes, modules and filters, to read it. Not to be given to the game: it
    changes the names of an old blueprint once more, and `stack-inserter` and `bulk-inserter` changed places."""
    if int(bp.get("version") or 0) >= (2 << 48):
        return bp

    def names(v: Any) -> Any:
        if isinstance(v, dict):
            return {OLD_ITEMS.get(k, k): names(x) for k, x in v.items()}
        if isinstance(v, list):
            return [names(x) for x in v]
        return OLD_ITEMS.get(v, v) if isinstance(v, str) else v

    settings = ("recipe", "items", "filters", "filter", "request_filters", "control_behavior")
    return {**bp, "entities": [{k: names(x) if k in settings else x for k, x in e.items()} for e in bp.get("entities") or []]}


@dataclass
class Rival:
    """What one person-made blueprint is, before it runs."""

    label: str
    product: str = ""  # the one item it makes for others; empty when it makes none or several
    recipes: dict[str, int] = field(default_factory=dict)  # recipe -> machines
    machines: dict[str, str] = field(default_factory=dict)  # recipe -> machine that makes it
    inputs: list[str] = field(default_factory=list)  # what has to come from outside
    modules: dict[str, int] = field(default_factory=dict)
    beacons: int = 0
    belt: str = ""
    inserter: str = ""
    width: int = 0
    height: int = 0
    entities: int = 0
    problem: str = ""  # why it is not measured: trains, robots, furnaces, unknown recipes...

    @property
    def area(self) -> int:
        return self.width * self.height

    @property
    def category(self) -> str:
        """Fair comparison only between layouts with the same help: none, modules, modules with beacons."""
        if self.beacons:
            return "beacons"
        return "modules" if self.modules else "plain"


def analyse(bp: dict[str, Any], label: str = "") -> Rival:
    r = Rival(label=label or str(bp.get("label") or "blueprint"))
    ents = bp.get("entities") or []
    old = int(bp.get("version") or 0) < (2 << 48)
    names = Counter((RENAMED.get(e["name"], e["name"]) if old else e["name"]) for e in ents)
    r.entities = len(ents)
    if not ents:
        r.problem = "empty"
        return r
    x0, y0, x1, y1 = bounds(bp)
    r.width, r.height = int(round(x1 - x0)), int(round(y1 - y0))
    r.beacons = names.get("beacon", 0)
    r.belt = max((b for b in BELT_TIERS if names.get(b)), key=BELT_TIERS.index, default="")
    r.inserter = max((i for i in INSERTER_TIERS if names.get(i)), key=INSERTER_TIERS.index, default="")
    mods: Counter[str] = Counter()
    produced: set[str] = set()
    used: set[str] = set()
    machine_counts: dict[str, Counter[str]] = {}
    for e in ents:
        rec = e.get("recipe")
        if not rec:
            continue
        mods.update(_modules(e))
        if not own_machines.is_recipe(rec):
            r.problem = f"unknown recipe {rec}"
            return r
        r.recipes[rec] = r.recipes.get(rec, 0) + 1
        machine_counts.setdefault(rec, Counter())[e["name"]] += 1
        produced.update(n for n, _a, _k in own_machines.results(rec))
        used.update(n for n, _a, _k in own_machines.ingredients(rec))
    for rec, counts in machine_counts.items():
        r.machines[rec] = max(
            counts,
            key=lambda m: (
                own_machines.machine_spec(m).crafting_speed if m in MACHINES or m in READ_ONLY else 0.0,
                counts[m],
                m,
            ),
        )
    r.modules = dict(mods)
    blocked = sorted(n for n in names if n in NEEDS_MORE)
    if blocked:
        r.problem = "needs " + ", ".join(blocked[:3])
    elif any(e.get("quality", "normal") != "normal" for e in ents) or any(
        (plan.get("id") or {}).get("quality", "normal") != "normal" for e in ents if isinstance(e.get("items"), list) for plan in e["items"]
    ):
        r.problem = "quality"  # legendary machines are another league: ours are compared at normal quality
    elif names.keys() & FURNACES:
        r.problem = "furnaces"  # which ore goes in is guesswork, so smelting stays out for now
    elif not r.recipes:
        r.problem = "no machines"
    finals = sorted(n for n in produced - used if not _is_fluid(n))
    if not finals:
        finals = sorted(produced - used)  # a layout that makes only a fluid, such as sulfuric acid
    if len(finals) == 1:
        r.product = finals[0]
    elif not r.problem:
        r.problem = "makes " + (", ".join(finals[:3]) if finals else "nothing for outside")
    r.inputs = sorted(used - produced)
    return r


def _is_fluid(name: str) -> bool:
    from draftsman.data import fluids

    return name in fluids.raw


def single(bp: dict[str, Any], label: str = "") -> str:
    """One blueprint as its own string, out of a book."""
    return encode({"blueprint": {**bp, "label": label or bp.get("label") or "blueprint"}})
