"""What the tab "Balancers" of the page asks for: which sizes there are, and one of them as a blueprint.

Only layouts that Factorio itself has been seen doing right are offered (`tools/balancer_verify.py`).
"""

from __future__ import annotations

from typing import Any

from bp_studio.balancers import store
from bp_studio.balancers.tiles import TIERS
from bp_studio.models import BlueprintVariant

MOST = 10  # belts on a side


def options() -> dict[str, Any]:
    """"n-m" of everything on offer -> whether one of its layouts gives full flow whatever is blocked."""
    pairs: dict[str, bool] = {}
    for record in store.load()["layouts"]:
        n, m = record["n"], record["m"]
        for a, b, key in ((n, m, "game"), (m, n, "game_back")):
            if record.get(key if a != b else "game") is True:
                pairs[f"{a}-{b}"] = pairs.get(f"{a}-{b}", False) or bool(record["unlimited"])
    return {"most": MOST, "tiers": list(TIERS), "pairs": pairs}


def build(n: int, m: int, tier: str = TIERS[0], goal: str = "area", unlimited: bool = False) -> tuple[BlueprintVariant, dict[str, Any]]:
    """The layout as the drawing and the blueprint want it (belts run east), and what to say about it."""
    if tier not in TIERS or goal not in store.GOALS:
        raise ValueError("no such belt or shape")
    got = store.pick(n, m, tier, goal, unlimited, seen=True)
    if got is None:
        raise ValueError(f"there is no balancer for {n} belts in and {m} out yet")
    layout, record = got
    entities = layout.entities(tier)
    variant = BlueprintVariant(
        variant_id="balancer", path_name=f"Balancer {n}-{m}", path_tagline="", strategy_tag="balancer|rows", entities=entities,
        tile_width=layout.length, tile_height=layout.width, occupied_tiles=sum(e.width * e.height for e in entities),
        items_per_sec=0.0, power_mw=0.0, beacons_avg=0.0, max_belt_load_pct=100.0)
    facts = {"n": n, "m": m, "tier": tier, "across": layout.width, "along": layout.length, "splitters": record["splitters"],
             "unlimited": bool(record["unlimited"]), "worst": record["worst"]}
    return variant, facts


def blueprint_string(variant: BlueprintVariant) -> str:
    from draftsman.blueprintable import Blueprint

    bp = Blueprint()
    bp.version = (2, 1)
    bp.label = f"{variant.path_name} [{variant.tile_width}x{variant.tile_height}]"
    bp.description = "Blueprint Studio. Belts run from left to right."
    for e in variant.entities:
        more: dict[str, Any] = {"io_type": e.io_type} if e.io_type else {}
        bp.entities.append(e.name, tile_position=(e.x, e.y), direction=e.direction.value, **more)
    return bp.to_string()
