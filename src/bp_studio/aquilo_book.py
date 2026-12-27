"""A whole line for Aquilo as a blueprint book: one heated page for every step, joined by the player.

The line is planned as the normal planner does, with what the player said comes from outside. Then, from the product down,
every step gets heated rows (`aquilo.rows_for`) for what the pages above it take, with a small reserve. A step without a
page (it cannot be made on Aquilo, or there are no heated rows for it) is something the player brings, and what only it
would need is not made at all.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from bp_studio import aquilo, heat
from bp_studio.book import plan_book
from bp_studio.catalog import get_recipe
from bp_studio.models import BeaconStrategy, BlueprintVariant, StudioConfig, SupplyChoices
from bp_studio.planner import StagePlan, planets_for, solve_production_dag
from bp_studio.sections import Section

RESERVE = 1.05  # a page below makes this much more than the pages above take, so that they never starve
MOST_COPIES = 8  # of one page, when a step is too big for one
# Things of the ground (or of a living thing) that Aquilo does not have: what is made from them is brought, not made
NOT_THERE = frozenset({
    "iron-ore", "copper-ore", "stone", "coal", "uranium-ore", "tungsten-ore", "holmium-ore", "calcite", "scrap", "wood",
    "raw-fish", "yumako", "jellynut", "biter-egg", "pentapod-egg", "metallic-asteroid-chunk", "carbonic-asteroid-chunk",
    "oxide-asteroid-chunk", "promethium-asteroid-chunk",
})


@dataclass
class Line:
    blocks: list[dict[str, Any]]  # as `book.plan_book`, with the heat of every page
    pages: list[BlueprintVariant]  # one copy of every page, in the order of building
    configs: dict[str, StudioConfig]  # the plan of one copy of every page, by variant id
    missing: list[str]  # steps of the line without a page


def made_there(s: StagePlan) -> bool:
    """Can this step of a line be done on Aquilo from what is there or brought?"""
    return (heat.AQUILO in planets_for([s.recipe.name]) and s.recipe.results[0][0] == s.item_name
            and not NOT_THERE & {name for name, _, _ in s.recipe.ingredients})


def _page(cfg: StudioConfig, recipe: str, rate: float) -> tuple[BlueprintVariant, StudioConfig, int] | None:
    """Heated rows that make `rate` of this recipe, as few copies as will do; with the plan of one copy."""
    for copies in range(1, MOST_COPIES + 1):
        one = cfg.model_copy(update={
            "target_recipe": recipe, "target_items_per_sec": rate / copies,
            "supply": SupplyChoices(planet_preset="direct_only"), "beacon_strategy": BeaconStrategy.NONE,
            "add_roboports": False, "add_lamps": False, "speed_recipes": [],
        })
        v = aquilo.rows_for(one)
        if v is not None:
            return v, one, copies
    return None


def line_for(cfg: StudioConfig) -> Line | None:
    """The book for this order; None when there is nothing to make a book of: the line is one step, the last step has no
    heated rows, or no other step has."""
    dag = solve_production_dag(cfg)
    if len(dag.stages) < 2:
        return None
    goal = dag.stages[-1].item_name
    demand: defaultdict[str, float] = defaultdict(float, {goal: cfg.target_items_per_sec})
    parts: list[Section] = []
    missing: list[str] = []
    for s in reversed(dag.stages):  # the product first: whoever uses a thing comes before the step that makes it
        if s.item_name not in demand:
            continue  # only what is brought anyway would take it
        top = s.item_name == goal
        rate = demand[s.item_name] * (1.0 if top else RESERVE)
        built = _page(cfg, s.recipe.name, rate) if top or made_there(s) else None
        if built is None:
            if top:
                return None
            missing.append(s.item_name)
            continue
        v, one, copies = built
        for name, flow in v.raw_inputs_per_sec.items():
            demand[name] += flow * rate / v.items_per_sec
        total = one.model_copy(update={"target_items_per_sec": rate})
        parts.append(Section(s.item_name, total, dag, v, copies))
    if len(parts) < 2:
        return None
    parts.reverse()
    missing.reverse()
    for n, p in enumerate(parts, 1):
        assert p.layout is not None
        p.layout.variant_id = f"heated-{n}-{p.config.target_recipe}"
    blocks = plan_book(parts)
    for b, p in zip(blocks, parts):
        v = p.layout
        assert v is not None
        b["heat_mw"] = round(v.heat_mw * p.copies, 2)
        b["heat_rows"] = [y + 1 for _, y in v.heat_inputs]
        name = get_recipe(p.config.target_recipe).display_name.removesuffix(" (Aquilo)")
        v.path_name = f"{b['number']}/{len(blocks)} [{'fluid' if b['kind'] == 'fluid' else 'item'}={p.item}] {name} {p.config.target_items_per_sec:.2g}/s"
        for need in b["needs"]:
            need["missing"] = need["name"] in missing
    for b in blocks:  # a by-product that the pages which take it cannot take all of
        for g in b["gives"]:
            used = sum(x["need"] for c in blocks if c["number"] in g["to"] for x in c["needs"] if x["name"] == g["name"])
            g["rest"] = bool(g["to"]) and g["name"] != b["item"] and g["per_copy"] * b["copies"] > used * 1.02
    return Line(
        blocks, [p.layout for p in parts if p.layout],
        {p.layout.variant_id: p.config.model_copy(update={"target_items_per_sec": p.config.target_items_per_sec / p.copies})
         for p in parts if p.layout},
        missing,
    )
