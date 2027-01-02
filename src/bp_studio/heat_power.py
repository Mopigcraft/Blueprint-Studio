"""A power plant with heating towers (Space Age): fuel is burnt at 250% into heat, heat makes steam, steam drives turbines.

One block at any power, placed by rule like the nuclear plant: heating towers edge to edge in two rows whose backs carry the fuel
belts, heat pipes going out like the teeth of a comb with heat exchangers on both sides, turbines behind them. Towers are whole, so the
power grows by 40 MW; with an odd number the upper row has one more than the lower one.
A tower with fuel burns 16 MW all the time, also when the factory takes less. So every inserter reads the heat of its tower and adds
fuel only while it is colder than `COLD`: when little power is used the towers stay hot and take less.

`burn`: the same block for what Gleba has too much of. Everything comes mixed on one belt from the left; the towers there burn all
of it, whatever the factory takes, so the belt never stops. Towers for bought fuel may stand on the right with a belt of their own:
their inserters read the heat of their tower and add fuel only when the surplus is too little.
"""

from __future__ import annotations

import math
from typing import Any

from bp_studio.catalog import BELTS
from bp_studio.models import BlueprintVariant, StudioConfig
from bp_studio.power_plants import (
    E, EXCHANGER_MW, EXCHANGER_WATER, FUEL_MJ, N, S, TURBINE_MW, TURBINE_ROWS, W, PlantError, PowerPlant, _from_middle, _Ground, one_water, turbine_places,
)

TOWER_MW = 40.0  # heat
TOWER_FUEL_MW = 16.0  # 40 MW of heat at 250%
FUELS = {n: mj for n, mj in FUEL_MJ.items() if mj > 3}  # MJ per item. No wood, carbon or spoilage: two fast inserters do not bring a tower enough
LIMITS = (40.0, 500.0)
# What spoils or is left over on Gleba and burns in a tower, MJ (bioflux and nutrients do not burn there: another kind of fuel in the game)
SURPLUS: dict[str, float] = {
    "spoilage": 0.25, "yumako-seed": 4.0, "jellynut-seed": 4.0, "yumako": 2.0, "jellynut": 10.0, "yumako-mash": 1.0, "jelly": 1.0,
    "pentapod-egg": 5.0, "biter-egg": 6.0,
}
ARM_RATE = 2.0  # things a second one fast inserter takes off a belt into a tower
BURN_FILL = 0.9  # so full are the towers for the surplus, so that its belt never waits
BURN_MOST = 240.0  # megawatts in one row of towers
COLD = 800  # degrees under which a tower may take bought fuel; the exchangers work from 500, above 1000 heat is lost
HEAT_MJ = {"heating-tower": 5.0, "heat-pipe": 1.0, "heat-exchanger": 1.0}  # for one degree
ARM_EXCHANGERS = 12  # on one tooth of the comb at most (both sides together), so that the heat still arrives at its end


class HeatPlant(PowerPlant):
    surplus: dict[str, float] = {}  # what it burns that is left over, a second
    top_up: str = ""  # the fuel that is added when the surplus is too little

    @property
    def config(self) -> StudioConfig:
        return StudioConfig(target_recipe="heating-tower", target_items_per_sec=1.0)

    @property
    def warm_minutes(self) -> float:
        """Until the first steam: everything has to get 500 degrees hot."""
        heat = self.planned_mw if self.top_up else sum(n * SURPLUS[k] for k, n in self.surplus.items()) * 2.5
        return sum(HEAT_MJ.get(n, 0.0) * c for n, c in self.counts.items()) * 485 / max(heat, 0.1) / 60

    def summary(self) -> dict[str, Any]:
        out = super().summary()
        if self.surplus:
            out |= {"steps": (None, None), "surplus": self.surplus, "top_up": self.top_up, "surplus_mw": round(2.5 * sum(n * SURPLUS[k] for k, n in self.surplus.items()), 2),
                    "warm_minutes": round(self.warm_minutes, 1)}
        return out


def _half(towers: int, exchangers: int, turbines: int, fuel: str, belt: str, mix: dict[str, float] | None = None, bought: int = 0) -> _Ground:
    """One row of towers (rows 0-2), its inserters and fuel belt below, everything else above.

    With `mix` the belt brings that and the last `bought` towers take `fuel` from a second belt, which comes from the left too, under the first, and turns back at the end."""
    g = _Ground()
    own = towers - bought
    for i in range(towers):
        x = 3 * i
        g.put("heating-tower", x, 0)
        for dx in (0, 2):
            g.inserter("fast-inserter", x + dx, 3, S)
            if i >= own:  # a red wire to its tower
                g.things[-1].condition = {"tower": (-dx, -3), "below": COLD}
        g.pole(x + 1, 3)
    for x in range(-2, 3 * own):
        g.put(belt, x, 4, E, "in_belt")
    if mix:
        g.port("in", max(mix, key=lambda n: mix[n]), "item", -2, 4, W, sum(mix.values()))
        g.ports[-1]["mix"] = mix
    else:
        g.port("in", fuel, "item", -2, 4, W, towers * TOWER_FUEL_MW / FUELS[fuel])
    if bought:
        for x in range(3 * own, 3 * towers + 1):  # towards the first belt, so that nothing of the surplus runs onto it
            g.put("transport-belt", x, 4, W, "in_belt")
        for x in range(-2, 3 * towers):
            g.put("transport-belt", x, 5, E, "in_belt")
        g.put("transport-belt", 3 * towers, 5, N, "in_belt")
        g.port("in", fuel, "item", -2, 5, W, 0.0)

    arms = max(1, math.ceil(exchangers / ARM_EXCHANGERS), min(math.ceil(exchangers / 2), towers // 2))
    first = round((3 * towers - 1) / 2 - 3 * (arms - 1))
    spots = sorted(((r, a, side) for r in range(math.ceil(exchangers / 2 / arms)) for a in range(arms) for side in (-1, 1)), key=lambda s: _from_middle(s, arms))[:exchangers]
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
    for k, level in turbine_places(turbines, wide):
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
    towers = math.ceil(mw / TOWER_MW - 1e-9)  # whole towers, all of their heat used
    rows = [towers] if towers <= 2 else [(towers + 1) // 2, towers // 2]
    eaten = rows[0] * TOWER_FUEL_MW / FUELS[fuel]
    if eaten > 0.9 * BELTS[belt].items_per_sec:
        raise PlantError(f"{fuel}: one row of towers eats {eaten:.3g}/s, more than {belt} brings; take a faster belt or a better fuel")
    halves, made = [], 0.0
    for n in rows:
        exchangers, turbines = math.ceil(n * TOWER_MW / EXCHANGER_MW - 1e-9), math.ceil(n * TOWER_MW / TURBINE_MW - 1e-9)
        halves.append(_half(n, exchangers, turbines, fuel, belt))
        made += min(turbines * TURBINE_MW, exchangers * EXCHANGER_MW, n * TOWER_MW)
    g = halves[0]
    if len(halves) == 2:
        other = halves[1].mirrored(9)
        for e in other.things:
            if e.name == "heating-tower":
                e.direction = N  # a tower has no direction, the mirroring gives it one
        g.add(other)
        one_water(g)
    for e in g.things:
        if e.name == "fast-inserter":  # a red wire to the tower it feeds, above or below it
            tower = g.at.get((e.x, e.y - 1))
            if tower is None or tower.name != "heating-tower":
                tower = g.at[e.x, e.y + 1]
            e.condition = {"tower": (tower.x - e.x, tower.y - e.y), "below": COLD}
    g.join_poles()
    return _finished(g, mw, round(made, 3))


def burn(surplus: dict[str, float], top_up: bool = False, mw: float = 0.0, fuel: str = "rocket-fuel") -> HeatPlant:
    """Towers that burn all of `surplus` (things a second), mixed on one belt. With `top_up` the plant gives at least `mw`: more towers
    add `fuel` when the surplus is too little, also when none comes at all."""
    surplus = {n: float(a) for n, a in surplus.items() if a}
    if unknown := [n for n in surplus if n not in SURPLUS]:
        raise PlantError(f"does not burn in a heating tower: {', '.join(unknown)}; one of {', '.join(SURPLUS)}")
    if not surplus or not all(math.isfinite(a) and a > 0 for a in surplus.values()):
        raise PlantError("how much is left over a second? At least one thing, more than 0")
    if top_up and fuel not in FUELS:
        raise PlantError(f"unknown fuel: {fuel}; one of {', '.join(FUELS)}")
    things = sum(surplus.values())
    belt = next((n for n, b in BELTS.items() if things <= 0.9 * b.items_per_sec), None)
    if belt is None:
        raise PlantError(f"{things:.3g} things a second do not fit on one belt (at most 54); build two of these plants")
    burnt = sum(a * SURPLUS[n] for n, a in surplus.items())
    heat = 2.5 * burnt
    if not 1.0 <= heat <= BURN_MOST:
        raise PlantError(f"this surplus gives {heat:.3g} MW; one plant takes from 1 to {BURN_MOST:g} MW")
    if top_up and not (math.isfinite(mw) and 1.0 <= mw <= BURN_MOST):
        raise PlantError(f"heating towers for a surplus: from 1 to {BURN_MOST:g} MW, not {mw:g}")
    made = max(heat, mw) if top_up else heat
    own = max(math.ceil(burnt / TOWER_FUEL_MW / BURN_FILL - 1e-9), math.ceil(things / 2 / ARM_RATE - 1e-9))
    bought = math.ceil(made / TOWER_MW - 1e-9) if top_up else 0  # enough for the day when no surplus comes
    g = _half(own + bought, math.ceil(made / EXCHANGER_MW - 1e-9), math.ceil(made / TURBINE_MW - 1e-9), fuel, belt, surplus, bought)
    if bought:
        g.ports[1]["per_sec"] = round(max(0.0, made - heat) / 2.5 / FUELS[fuel], 4)
        g.at[g.ports[1]["x"], g.ports[1]["y"]].flow_per_sec = g.ports[1]["per_sec"]
    g.join_poles()
    plant = _finished(g, mw if top_up else made, round(made, 3))
    plant.surplus, plant.top_up = surplus, fuel if top_up else ""
    return plant


def _finished(g: _Ground, mw: float, made: float) -> HeatPlant:
    x0, y0, x1, y1 = g.box()
    things = [e.model_copy(update={"x": e.x - x0, "y": e.y - y0}) for e in g.things]
    ports = [{**p, "x": p["x"] - x0, "y": p["y"] - y0} for p in g.ports]
    counts: dict[str, int] = {}
    for e in things:
        counts[e.name] = counts.get(e.name, 0) + 1
    supplies: dict[str, float] = {}
    for p in ports:
        for name, amount in p.get("mix", {p["name"]: p["per_sec"]}).items():
            supplies[name] = supplies.get(name, 0.0) + amount
    variant = BlueprintVariant(
        variant_id="power-heating", path_name="heating power", path_tagline="", strategy_tag="power|heating|none", entities=things,
        tile_width=x1 - x0, tile_height=y1 - y0, occupied_tiles=len(g.at), items_per_sec=made, power_mw=0.0, beacons_avg=0.0,
        max_belt_load_pct=0.0, raw_inputs_per_sec=supplies, byproducts_per_sec={},
    )
    # The inserters are electric: a plant that stands cold needs a little power from elsewhere to take its first fuel
    first = {"electricity_mw": round(max(0.1, counts["fast-inserter"] * 0.08), 1)}
    return HeatPlant("heating", mw, made, variant, counts, ports, first)
