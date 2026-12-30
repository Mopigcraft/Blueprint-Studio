"""Single source of truth for ranking finished blueprints (both engines).

`score` is a cost, lower = better, in "tile-equivalents per useful item/s":

    cost_tiles = area + aspect + transport + power + belts      (+ shortfall when the target is missed)

`belts` (1.1.1) charges every belt in or out beyond what the amounts need: four copies with an iron belt each at 16%
instead of one trunk. Only the finished layouts know their entries, so the Rust engine leaves this term out; its drafts
are single pieces with one belt per item anyway (see `feeds.py`).
    score      = cost_tiles / rate ** rate_exponent

`rate` is `min(items/s, target)` unless the goal explicitly asks for more output, so overproduction
earns nothing. The Rust engine receives these weights inside its ProblemSpec and applies the same
formula (`rust_vlsi/src/score.rs`); `tests/test_scoring.py` checks that both agree.
"""

from __future__ import annotations

from typing import Any

from bp_studio.models import BlueprintVariant, ScoreBreakdown, ScoreTerm

TARGET_TOLERANCE = 0.98  # >= 98% of the target counts as "target met"
SHORTFALL_FACTOR = 20.0  # missing 10% of the target triples the cost
MIN_RATE = 1e-6

_BALANCED: dict[str, Any] = {
    "aspect_free": 1.6, "aspect_tiles": 12.0, "transport_tiles": 0.06, "power_tiles": 0.05,
    "cap_at_target": True, "rate_exponent": 1.0,
    "extra_belt_tiles": 100.0,  # a belt more to bring from the bus is worth about this many tiles of a layout
}

# Weights are tile-equivalents: per unit of aspect ratio above `aspect_free`, per transport tile, per MW.
OBJECTIVE_WEIGHTS: dict[str, dict[str, Any]] = {
    "balanced": _BALANCED,
    "optimize_space": {**_BALANCED, "aspect_free": 1.4, "aspect_tiles": 4.5, "transport_tiles": 0.05, "power_tiles": 0.0},
    "minimize_power": {**_BALANCED, "aspect_tiles": 0.0, "transport_tiles": 0.33, "power_tiles": 400.0},
    # The user explicitly asks for output above the target here, so the rate is not capped.
    "max_output_beacons": {**_BALANCED, "aspect_tiles": 0.0, "power_tiles": 0.0, "cap_at_target": False},
    # Absolute output matters more than density when scaling up.
    "max_output_scale": {**_BALANCED, "aspect_tiles": 0.0, "power_tiles": 0.0, "cap_at_target": False, "rate_exponent": 2.0},
}
OBJECTIVE_WEIGHTS["maximize_output"] = OBJECTIVE_WEIGHTS["max_output_scale"]
# The same, without the cost of a long, narrow shape (an option: a 36x10 corridor lost to a squarer but bigger layout)
OBJECTIVE_WEIGHTS["optimize_space_long"] = {**OBJECTIVE_WEIGHTS["optimize_space"], "aspect_tiles": 0.0}


def weights_for(objective: str) -> dict[str, Any]:
    """Weights sent to Rust and used here. Unknown goals (e.g. `deep_structural`) rank as balanced."""
    return {
        **OBJECTIVE_WEIGHTS.get(objective, _BALANCED),
        "target_tolerance": TARGET_TOLERANCE,
        "shortfall_factor": SHORTFALL_FACTOR,
    }


def effective_rate(final_stage_ips: float, target: float, stage_ratios: list[float]) -> float:
    """Output limited by the weakest stage. `stage_ratios` = produced / required-at-target, per stage."""
    return min([final_stage_ips, *(target * r for r in stage_ratios)])


def compute_score(
    *, objective: str, area: int, width: int, height: int, transport_tiles: int,
    power_mw: float, items_per_sec: float, target: float, extra_belts: int = 0,
) -> ScoreBreakdown:
    w = weights_for(objective)
    aspect = max(width, height) / max(1, min(width, height))
    terms = [
        ScoreTerm(key="area", value=float(area), tiles=float(area)),
        ScoreTerm(key="aspect", value=aspect, tiles=max(0.0, aspect - w["aspect_free"]) * w["aspect_tiles"]),
        ScoreTerm(key="transport", value=float(transport_tiles), tiles=transport_tiles * w["transport_tiles"]),
        ScoreTerm(key="power", value=power_mw, tiles=power_mw * w["power_tiles"]),
        ScoreTerm(key="belts", value=float(extra_belts), tiles=extra_belts * w.get("extra_belt_tiles", 0.0)),
    ]
    base = sum(t.tiles for t in terms)
    ratio = items_per_sec / max(MIN_RATE, target)
    miss = 1.0 - ratio if ratio < TARGET_TOLERANCE else 0.0
    terms.append(ScoreTerm(key="shortfall", value=miss, tiles=base * SHORTFALL_FACTOR * miss))
    total = sum(t.tiles for t in terms)
    rate = max(MIN_RATE, min(items_per_sec, target) if w["cap_at_target"] else items_per_sec)
    if objective == "minimize_power":
        efficiency = rate / max(0.05, power_mw)
    else:
        efficiency = rate / max(1, area) * 100.0
    return ScoreBreakdown(
        objective=objective,
        target_per_sec=target,
        counted_per_sec=rate,
        capped=bool(w["cap_at_target"]),
        rate_exponent=w["rate_exponent"],
        terms=terms,
        total_tiles=total,
        score=total / rate ** w["rate_exponent"],
        efficiency=efficiency,
    )


def measured_rate(v: BlueprintVariant) -> float | None:
    """What the game measured, or else the simulator; None while the layout is only planned."""
    return v.real_items_per_sec if v.real_items_per_sec is not None else v.simulated_items_per_sec


def score_variant(v: BlueprintVariant, objective: str, target: float) -> None:
    """(Re)score a finished blueprint in place from its final entity list.

    A layout that was measured and misses its rate counts with the measured rate. One that reaches it counts with the plan:
    what is left is the chance of the measurement.
    For multi-product layouts (`v.products`), the useful rate follows the worst share of plan among all products.
    """
    from bp_studio.feeds import extra_belts  # feeds needs the oracle, which needs this module
    from bp_studio.multi import variant_worst_share
    from bp_studio.oracle import reaches_rate

    if v.products:
        planned_total = sum(p.planned for p in v.products)
        eff_target = max(target, planned_total)
        share = variant_worst_share(v)
        if share is not None:
            all_ok = all(
                reaches_rate(
                    (p.measured if p.measured is not None else p.simulated) or 0.0,
                    p.planned,
                    p.recipe,
                )
                for p in v.products
            )
            rate = planned_total if all_ok else planned_total * share
        else:
            rate = planned_total
    else:
        rate, got = v.items_per_sec, measured_rate(v)
        if got is not None and not reaches_rate(got, min(target, rate), v.stages[-1].recipe_name if v.stages else ""):
            rate = got
        eff_target = target

    b = compute_score(
        objective=objective,
        area=v.area,
        width=v.tile_width,
        height=v.tile_height,
        transport_tiles=sum(e.width * e.height for e in v.entities if e.role in ("in_belt", "out_belt", "pipe")),
        power_mw=v.power_mw,
        items_per_sec=rate,
        target=eff_target,
        extra_belts=extra_belts(v),
    )
    v.score = b.score
    v.score_breakdown = b
