"""Heat on Aquilo, told without the game.

There everything that takes heat freezes unless a heat pipe (or heating tower) stands within one tile, diagonals
counted (measured in Factorio 2.1 on the planet). The game's data says how much each building takes. Whether the
heat really gets there only the game can tell: `oracle` tests layouts for Aquilo on the planet itself.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
import math
from typing import Protocol

from bp_studio.models import BlueprintVariant

AQUILO = "aquilo"
TOWER_MW = 40.0  # one heating tower
MIN_TEMPERATURE = 30  # a colder heat pipe warms nothing
WARM = ("heat-pipe", "heating-tower", "heat-interface", "nuclear-reactor", "heat-exchanger")


class _Placed(Protocol):
    name: str
    x: int
    y: int
    width: int
    height: int


def heating_kw(name: str) -> float:
    """What keeping this building from freezing takes; 0 when it never freezes."""
    from draftsman.data import entities

    text = str(entities.raw.get(name, {}).get("heating_energy") or "")
    return float(text[:-2]) * {"kW": 1.0, "MW": 1000.0}[text[-2:]] if text else 0.0


def heat_mw(entities: Iterable[_Placed]) -> float:
    return sum(heating_kw(e.name) for e in entities) / 1000.0


def towers(mw: float) -> int:
    return math.ceil(mw / TOWER_MW - 1e-9) if mw > 0 else 0


def cold(entities: Sequence[_Placed]) -> list[_Placed]:
    """The buildings that have no source of heat next to them: on Aquilo they freeze, whatever else is done."""
    warm = {(x, y) for e in entities if e.name in WARM for x in range(e.x, e.x + e.width) for y in range(e.y, e.y + e.height)}
    out = []
    for e in entities:
        if heating_kw(e.name) <= 0:
            continue
        if not any((x, y) in warm for x in range(e.x - 1, e.x + e.width + 1) for y in range(e.y - 1, e.y + e.height + 1)):
            out.append(e)
    return out


AQUILO_FLUIDS = frozenset({"ammoniacal-solution", "lithium-brine", "fluorine", "ammonia"})  # as `page.js`
HEAT_PLANTS = frozenset({"nuclear-reactor", "heat-exchanger", "fusion-reactor"})  # there heat pipes mean power


def for_aquilo(recipes: Iterable[str], entities: Iterable[_Placed]) -> bool:
    """Was this built for Aquilo? Something that can only be made there, or heat pipes that are not for power."""
    names = {e.name for e in entities}
    if "heat-pipe" in names and not names & HEAT_PLANTS:
        return True
    return any(on_aquilo([r], []) for r in recipes)


def on_aquilo(recipes: Iterable[str], inputs: Iterable[str]) -> bool:
    """Does a factory with these recipes, fed with these things, stand on Aquilo? By a recipe that no other planet allows,
    or by a fluid that only Aquilo (or its own fluids) give."""
    from bp_studio.catalog import get_recipe
    from bp_studio.planner import planets_for

    recipes = list(recipes)
    if AQUILO_FLUIDS & set(inputs):
        return True
    if any(AQUILO_FLUIDS & {name for name, _, _ in get_recipe(r).ingredients} for r in recipes):
        return True
    return any(planets_for([r]) == [AQUILO] for r in recipes)


def cold_note(recipes: Iterable[str], entities: Sequence[_Placed]) -> dict | None:
    """For a blueprint of the player's own: how many buildings would freeze, and what heating it takes. No game."""
    if not for_aquilo(recipes, entities):
        return None
    mw = heat_mw(entities)
    args = {"mw": round(mw, 1), "towers": towers(mw)}
    frozen = cold(entities)
    if not frozen:
        return {"code": "aquilo_warm", "args": args}
    where = "; ".join(f"{e.x},{e.y}" for e in frozen[:4]) + ("; ..." if len(frozen) > 4 else "")
    return {"code": "aquilo_frozen", "args": {**args, "count": len(frozen), "where": where}}


def unfed(v: BlueprintVariant) -> list[tuple[int, int]]:
    """Heat pipes of a layout that no heat input reaches: in the game they cool down and freeze their neighbours."""
    pipes = {(e.x, e.y) for e in v.entities if e.name == "heat-pipe"}
    seen = {t for t in v.heat_inputs if t in pipes}
    todo = list(seen)
    while todo:
        x, y = todo.pop()
        for t in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
            if t in pipes and t not in seen:
                seen.add(t)
                todo.append(t)
    return sorted(pipes - seen)
