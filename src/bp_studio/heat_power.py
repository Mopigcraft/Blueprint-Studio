"""A power plant with heating towers (Space Age): fuel is burnt at 250% into heat, heat makes steam, steam drives turbines.

One block at any power, placed by rule like the nuclear plant: heating towers edge to edge in two rows whose backs carry the fuel
belts, heat pipes going out like the teeth of a comb with heat exchangers on both sides, turbines behind them.
A tower burns its 16 MW of fuel all the time, also when the factory takes less.
"""

from __future__ import annotations

import math

from bp_studio.catalog import BELTS
from bp_studio.models import BlueprintVariant, StudioConfig
from bp_studio.power_plants import (
    E, EXCHANGER_MW, EXCHANGER_WATER, FUEL_MJ, N, S, TURBINE_MW, TURBINE_ROWS, W, PlantError, PowerPlant, _Ground,
)

TOWER_MW = 40.0  # heat
TOWER_FUEL_MW = 16.0  # 40 MW of heat at 250%
FUELS = {n: mj for n, mj in FUEL_MJ.items() if mj > 3}  # MJ per item. No wood, carbon or spoilage: two fast inserters do not bring a tower enough
LIMITS = (40.0, 500.0)
ARM_EXCHANGERS = 12  # on one tooth of the comb at most (both sides together), so that the heat still arrives at its end


class HeatPlant(PowerPlant):
    @property
    def config(self) -> StudioConfig:
        return StudioConfig(target_recipe="heating-tower", target_items_per_sec=1.0)


def _half(towers: int, exchangers: int, turbines: int, fuel: str, belt: str) -> _Ground:
    """One row of towers (rows 0-2), its inserters and fuel belt below, everything else above."""
    g = _Ground()
    for i in range(towers):
        x = 3 * i
        g.put("heating-tower", x, 0)
        g.inserter("fast-inserter", x, 3, S)
        g.inserter("fast-inserter", x + 2, 3, S)
        g.pole(x + 1, 3)
    for x in range(-2, 3 * towers):
        g.put(belt, x, 4, E, "in_belt")
    g.port("in", fuel, "item", -2, 4, W, towers * TOWER_FUEL_MW / FUELS[fuel])

    arms = max(1, math.ceil(exchangers / ARM_EXCHANGERS), min(math.ceil(exchangers / 2), towers // 2))
    first = round((3 * towers - 1) / 2 - 3 * (arms - 1))
    spots = sorted(((r, a, side) for r in range(math.ceil(exchangers / 2 / arms)) for a in range(arms) for side in (-1, 1)), key=lambda s: s[0])[:exchangers]
    main = -2 - 3 * (spots[-1][0] + 1)  # the row of the water pipe
    header = main - 2
    ends = [first, first + 6 * (arms - 1), 1, 3 * towers - 2]
    g.heat((x, -1) for x in range(min(ends), max(ends) + 1))
    tall: dict[int, int] = {}  # steam column -> its lowest row
    for a in range(arms):
        c = first + 6 * a
        deep = max((r + 1 for r, k, _ in spots if k == a), default=0)
        g.heat((c, y) for y in range(-1 - 3 * deep, -1))
        for r, k, side in spots:
            if k != a:
                continue
            y = -4 - 3 * r
            g.put("heat-exchanger", c + 1 if side > 0 else c - 2, y, E if side > 0 else W)
            tall[c + 3 * side] = max(tall.get(c + 3 * side, -999), y + 1)
        for side in (-1, 1):
            count = max((r + 1 for r, k, s in spots if (k, s) == (a, side)), default=0)
            if count:
                g.pipe(((c + side, y) for y in range(main, -1 - 3 * count)), "water")
        g.pipe([(c - 1, main), (c, main), (c + 1, main)], "water")
        if a < arms - 1:
            g.tunnel((c + 2, main), (c + 4, main), "water")
    g.tunnel((first - 4, main), (first - 2, main), "water")
    g.port("in", "water", "fluid", first - 4, main, W, exchangers * EXCHANGER_WATER)
    for x, low in tall.items():
        g.pipe(((x, y) for y in range(header, low + 1)), "steam")

    # Turbines in columns, steam goes through one into the next
    wide = max(math.ceil(turbines / TURBINE_ROWS), math.ceil(turbines / 6), min(turbines, 2 * arms))
    left = round((min(tall) + max(tall)) / 2 - 3 * wide / 2)
    centres = [left + 3 * k + 1 for k in range(wide)]
    g.pipe(((x, header) for x in range(min([*centres, *tall]), max([*centres, *tall]) + 1)), "steam")
    for n in range(turbines):
        k, level = n % wide, n // wide
        y = header - 5 - 6 * level
        g.put("steam-turbine", left + 3 * k, y)
        if level:
            g.pipe([(left + 3 * k + 1, y + 5)], "steam")
    for level in range(1, math.ceil(turbines / wide)):
        for x in range(left, left + 3 * wide + 1, 6):
            g.pole(x, header - 6 * level)
    if turbines <= wide:
        for x in range(left, left + 3 * wide + 1, 6):
            g.pole(x, header - 6)
    elif (turbines - 1) % wide + 1 < wide or wide % 2:
        g.pole(left + 3 * wide, header - 6)
    return g


def build(mw: float, fuel: str = "solid-fuel", belt: str = "transport-belt") -> PowerPlant:
    """A whole plant that gives at least `mw` megawatts from `fuel` brought on `belt` (one belt for each row of towers)."""
    if fuel not in FUELS:
        raise PlantError(f"unknown fuel: {fuel}; one of {', '.join(FUELS)}")
    if belt not in BELTS:
        raise PlantError(f"unknown belt: {belt}; one of {', '.join(BELTS)}")
    low, high = LIMITS
    if not (math.isfinite(mw) and low <= mw <= high):
        raise PlantError(f"heating towers: from {low:g} to {high:g} MW, not {mw:g}")
    rows = 1 if mw <= 2 * TOWER_MW else 2
    one = mw / rows
    towers = math.ceil(one / TOWER_MW - 1e-9)
    one = towers * TOWER_MW  # a tower burns its fuel at full anyway: use all of its heat
    exchangers, turbines = math.ceil(one / EXCHANGER_MW - 1e-9), math.ceil(one / TURBINE_MW - 1e-9)
    eaten = towers * TOWER_FUEL_MW / FUELS[fuel]
    if eaten > 0.9 * BELTS[belt].items_per_sec:
        raise PlantError(f"{fuel}: one row of towers eats {eaten:.3g}/s, more than {belt} brings; take a faster belt or a better fuel")
    g = _half(towers, exchangers, turbines, fuel, belt)
    if rows == 2:
        other = g.mirrored(9)
        for e in other.things:
            if e.name == "heating-tower":
                e.direction = N  # a tower has no direction, the mirroring gives it one
        g.add(other)
    g.join_poles()
    made = round(rows * min(turbines * TURBINE_MW, exchangers * EXCHANGER_MW, towers * TOWER_MW), 3)

    x0, y0, x1, y1 = g.box()
    things = [e.model_copy(update={"x": e.x - x0, "y": e.y - y0}) for e in g.things]
    ports = [{**p, "x": p["x"] - x0, "y": p["y"] - y0} for p in g.ports]
    counts: dict[str, int] = {}
    for e in things:
        counts[e.name] = counts.get(e.name, 0) + 1
    supplies: dict[str, float] = {}
    for p in ports:
        supplies[p["name"]] = supplies.get(p["name"], 0.0) + p["per_sec"]
    variant = BlueprintVariant(
        variant_id="power-heating", path_name="heating power", path_tagline="", strategy_tag="power|heating|none", entities=things,
        tile_width=x1 - x0, tile_height=y1 - y0, occupied_tiles=len(g.at), items_per_sec=made, power_mw=0.0, beacons_avg=0.0,
        max_belt_load_pct=0.0, raw_inputs_per_sec=supplies, byproducts_per_sec={},
    )
    # The inserters are electric: a plant that stands cold needs a little power from elsewhere to take its first fuel
    first = {"electricity_mw": round(max(0.1, counts["fast-inserter"] * 0.08), 1)}
    return HeatPlant("heating", mw, made, variant, counts, ports, first)  # type: ignore[arg-type]
