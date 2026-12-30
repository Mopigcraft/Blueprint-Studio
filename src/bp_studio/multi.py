"""Multi-product production lines (up to 3 products in one factory).

Keeps the rules for several products in one clear place:
- target list and planned rates (the first product stays `target_recipe` + `target_items_per_sec`);
- scoring share (worst share of plan among the products);
- right-edge exit check (each product on its own belt, exits side by side);
- backup isolation (`REQUIRE_BACKUP_ISOLATION`): when any one product backs up and nobody takes it,
  the remaining products must keep running at >= 97% of their planned rate in real Factorio.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from bp_studio.catalog import get_recipe
from bp_studio.models import BlueprintVariant, MoreProduct, ProductResult, StudioConfig

# Firm requirement: when one product is not taken (backs up), every other product keeps >= 97% of plan.
# Kept in one place so the check and the game test are easy to inspect or relax later.
REQUIRE_BACKUP_ISOLATION = True

SIM_STRICT = 0.98  # matches `judge.STRICT` when the simulator judges alone


def is_multi(cfg: StudioConfig) -> bool:
    """True when the order asks for 2 or 3 products in one line."""
    return bool(cfg.more_products)


def orders_of(cfg: StudioConfig) -> list[MoreProduct]:
    """All requested products in the user's chosen order (first product + `more_products`).

    Not checked again: a part of a factory asks this too, and one that makes steam or another fluid passes the 240/s
    that hold for what the user orders (water on Vulcanus: thousands of steam per second).
    """
    return [MoreProduct.model_construct(recipe=cfg.target_recipe, items_per_sec=cfg.target_items_per_sec), *cfg.more_products]


def target_items(cfg: StudioConfig) -> list[str]:
    """Primary output item name of every requested product, in order."""
    return [get_recipe(o.recipe).results[0][0] for o in orders_of(cfg)]


def target_recipes(cfg: StudioConfig) -> list[str]:
    """Recipe name of every requested product, in order."""
    return [o.recipe for o in orders_of(cfg)]


def planned_rates(cfg: StudioConfig) -> dict[str, float]:
    """Item name -> planned items/s for every requested product."""
    return {get_recipe(o.recipe).results[0][0]: o.items_per_sec for o in orders_of(cfg)}


def make_product_rates(cfg: StudioConfig, share: float = 1.0, per_item: dict[str, float] | None = None) -> list[ProductResult]:
    """Build `BlueprintVariant.products` for a multi-product config (empty for a single product)."""
    if not is_multi(cfg):
        return []
    out: list[ProductResult] = []
    for o in orders_of(cfg):
        item = get_recipe(o.recipe).results[0][0]
        rate = per_item[item] if per_item and item in per_item else o.items_per_sec * share
        out.append(ProductResult(recipe=o.recipe, item=item, planned=round(rate, 4) if rate >= 0.1 else round(rate, 9)))
    return out


def worst_share(got: dict[str, float], planned: dict[str, float]) -> float:
    """Worst share of planned rate among all products (0.0 when anything is missing)."""
    if not planned:
        return 0.0
    return min(got.get(item, 0.0) / max(1e-9, rate) for item, rate in planned.items())


def variant_worst_share(v: BlueprintVariant, alone: bool | None = None) -> float | None:
    """Worst share of planned rate recorded on `v.products`, or None when not yet measured/simulated."""
    if not v.products:
        return None
    if alone is None:
        vals = [p.measured if p.measured is not None else p.simulated for p in v.products]
    elif alone:
        vals = [p.simulated for p in v.products]
    else:
        vals = [p.measured for p in v.products]
    if any(x is None for x in vals):
        return None
    return min(float(x) / max(1e-9, p.planned) for x, p in zip(vals, v.products))


def note_products(v: BlueprintVariant, rates: dict[str, float] | None, alone: bool = False) -> None:
    """Record measured or simulated per-product rates on `v`, keeping `real_items_per_sec` on the first product."""
    if not v.products:
        return
    for p in v.products:
        val = rates.get(p.item) if rates is not None else None
        if alone:
            p.simulated = val
        else:
            p.measured = val
    first = rates.get(v.products[0].item) if rates is not None else None
    if alone:
        v.simulated_items_per_sec = first
    else:
        v.real_items_per_sec = first


def all_reach(got: dict[str, float], cfg: StudioConfig, alone: bool = False) -> bool:
    """True when EVERY product reaches its planned rate (97% in Factorio with discrete slack, 98% in simulator alone)."""
    from bp_studio.oracle import reaches_rate

    for o in orders_of(cfg):
        item = get_recipe(o.recipe).results[0][0]
        rate = got.get(item, 0.0)
        ok = (rate > 0 and rate >= o.items_per_sec * SIM_STRICT) if alone else reaches_rate(rate, o.items_per_sec, o.recipe)
        if not ok:
            return False
    return True


def variant_reaches(v: BlueprintVariant, cfg: StudioConfig, alone: bool = False) -> bool:
    """True when `v` has measured/simulated rates for every product and all reach their target."""
    if not is_multi(cfg) or not v.products:
        from bp_studio import judge

        got = judge.rate_of(v) or 0.0
        return judge.reaches(got, min(cfg.target_items_per_sec, v.items_per_sec), cfg.target_recipe)
    got_map: dict[str, float] = {}
    for p in v.products:
        val = p.simulated if alone else p.measured
        if val is None:
            return False
        got_map[p.item] = val
    return all_reach(got_map, cfg, alone=alone)


def exits_side_by_side(v: BlueprintVariant, cfg: StudioConfig) -> tuple[bool, str]:
    """Check that every product leaves on its own exit on the right edge and the exits stand next to each other.

    Adjacent exits on the right edge have at most one tile between them (their display panels stand above each belt),
    so consecutive sorted `y` coordinates satisfy `y2 - y1 <= 2`.
    """
    from bp_studio.oracle import _detect_io_ports

    targets = set(target_items(cfg))
    _, outs = _detect_io_ports(v, cfg)
    product_outs = [p for p in outs if p["name"] in targets]
    found_items = {p["name"] for p in product_outs}
    missing = sorted(targets - found_items)
    if missing:
        return False, f"Missing right-edge exit for: {', '.join(missing)}"
    right = v.tile_width - 1
    off_edge = [p["name"] for p in product_outs if p["x"] != right]
    if off_edge:
        return False, f"Exit not on the right edge: {', '.join(sorted(set(off_edge)))}"
    tiles = [(p["x"], p["y"]) for p in product_outs]
    if len(tiles) != len(set(tiles)):
        return False, "Two products share one exit tile"
    ys = sorted(p["y"] for p in product_outs)
    if any(b - a > 2 for a, b in zip(ys, ys[1:])):
        return False, f"Product exits on the right edge are not next to each other (rows {ys})"
    return True, ""


def shared_lanes(v: BlueprintVariant, cfg: StudioConfig) -> set[frozenset[str]]:
    """The sets of items that share a belt lane somewhere in `v`."""
    from bp_studio.flow import check_flow
    from bp_studio.oracle import _detect_io_ports

    entries: dict[str, list[tuple[int, int]]] = {}
    for p in _detect_io_ports(v, cfg)[0]:
        if p["kind"] == "item":
            entries.setdefault(p["name"], []).append((p["x"], p["y"]))
    mixed: set[frozenset[str]] = set()
    check_flow(v.entities, entries, True, mixed=mixed)
    return mixed


def check_backup_static(v: BlueprintVariant, cfg: StudioConfig, within: set[frozenset[str]] | None = None) -> list[str]:
    """Fast static check before running Factorio: can backing up one product stall another?

    Checks:
    1. No two items share a belt lane anywhere inside the layout.
    2. No machine crafts two requested target products at once.
    3. Every product has its own exit tile on the right edge.

    `within`: items that already share a lane inside the line of one product: that stops nobody else.
    """
    if not REQUIRE_BACKUP_ISOLATION or not is_multi(cfg):
        return []
    from bp_studio.oracle import _detect_io_ports

    problems: list[str] = []
    targets = set(target_items(cfg))
    _, outs = _detect_io_ports(v, cfg)
    mixed = shared_lanes(v, cfg) - (within or set())
    if mixed:
        pairs = [", ".join(sorted(m)) for m in sorted(mixed, key=lambda s: sorted(s))]
        problems.append(f"Two items share a belt lane ({'; '.join(pairs)}): backing up one would block the other")
    for e in v.entities:
        if e.recipe:
            made = {name for name, _, _ in get_recipe(e.recipe).results}
            both = sorted(made & targets)
            if len(both) > 1:
                problems.append(f"One machine ({e.recipe}) makes both {' and '.join(both)}")
                break
    product_tiles = [(p["x"], p["y"]) for p in outs if p["name"] in targets]
    if len(product_tiles) != len(set(product_tiles)):
        problems.append("Two products share an exit belt")
    return problems


def verify_backup_in_factorio(
    v: BlueprintVariant,
    cfg: StudioConfig,
    measure_ticks: int = 14_400,
    warmup: int | None = None,
    timeout_sec: float = 300.0,
    stop: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """Game test for backup isolation: block each product's exit in turn (in one batched Factorio run)
    and check that every OTHER product still runs at >= 97% of its planned rate.
    """
    if not REQUIRE_BACKUP_ISOLATION or not is_multi(cfg):
        return {"ok": True, "passed": True, "elapsed_sec": 0.0, "cases": [], "failures": []}
    from bp_studio.oracle import verify_backup_isolation

    return verify_backup_isolation(v, cfg, measure_ticks=measure_ticks, warmup=warmup, timeout_sec=timeout_sec, stop=stop)
