"""The whole way from crude oil to solid fuel: advanced oil processing and all three of its oils burnt into one belt.

    R R R R R R > > > > > gas, light and heavy leave the refineries on three pipes
                      v v v
                      |     chemical plants: heavy oil, then light oil
                      |     > > > > > > > > > > > > > > > >     one belt, each side fills one lane
                      |     chemical plants: petroleum gas, then light oil

Nothing can clog: the only thing that leaves is solid fuel, and every one of the three oils has plants enough for all the
refineries make of it. Light oil goes to both sides of the belt, so that both lanes are filled alike.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from types import SimpleNamespace
from typing import Any

from bp_studio.catalog import BELTS, MACHINES, RECIPES
from bp_studio.models import BlueprintVariant, ModulePreset, StudioConfig
from bp_studio.poles import feed_with_poles
from bp_studio.power_plants import E, N, PlantError, S, W, _Ground
from bp_studio.refinery import MOST, _build_row

FUEL, PLANT, REFINERY, ARM = "solid-fuel", "chemical-plant", "oil-refinery", "fast-inserter"
PROCESS = "advanced-oil-processing"
OILS = ("heavy-oil", "light-oil", "petroleum-gas")
CRAFTS = {o: f"solid-fuel-from-{o}" for o in OILS}
ARM_MW = 0.046
LONGEST = 320  # tiles a pipe may span


def _made_per_refinery() -> dict[str, float]:
    """Chemical plants one refinery keeps busy, for each oil (a plant makes one solid fuel a second)."""
    r = RECIPES[PROCESS]
    return {name: amount / r.energy_required / RECIPES[CRAFTS[name]].ingredients[0][1] for name, amount, _ in r.results}


@dataclass
class RefineryFuel:
    wanted: float  # solid fuel a second that has to leave
    made: float  # what the plants make, as far as the belt takes it
    variant: BlueprintVariant
    counts: dict[str, int]
    ports: list[dict[str, Any]]
    uses_mw: float
    # It has no power of its own and no chests; fuel_test.measure_fuel reads these
    own_mw: float = 0.0
    stock: int = 0
    stock_minutes: float = 0.0

    @property
    def config(self) -> StudioConfig:
        return StudioConfig(target_recipe=CRAFTS["light-oil"], target_items_per_sec=1.0)

    def summary(self) -> dict[str, Any]:
        v = self.variant
        return {"kind": "fuel-refinery", "wanted": round(self.wanted, 4), "made": round(self.made, 4), "width": v.tile_width, "height": v.tile_height,
                "counts": self.counts, "ports": self.ports, "uses_mw": round(self.uses_mw, 3)}


def _refineries(g: _Ground, count: int) -> tuple[int, dict[str, int], dict[str, int]]:
    """The row of refineries in the corner, without its poles. Returns its last column, the rows of its pipes and its height."""
    stage = SimpleNamespace(recipe=RECIPES[PROCESS], machine=MACHINES[REFINERY])
    piece = _build_row(stage, StudioConfig(target_recipe=PROCESS, target_items_per_sec=1.0, module_preset=ModulePreset.NONE), count, False)  # type: ignore[arg-type]
    if piece is None:
        raise PlantError("no row of refineries")
    for e in piece.entities:
        if e.role != "pole":
            g._take(e)
    rows = {p.item: p.tile[1] for p in [*piece.inputs, *piece.outputs]}
    rows["height"] = piece.height
    return piece.outputs[0].tile[0], rows, {p.item: p.tile[0] for p in piece.inputs}


def _plants(g: _Ground, x0: int, belt_row: int, side: int, groups: list[tuple[str, int]]) -> int:
    """Plants on one side of the belt (`side` -1 above, 1 below), one group for each oil. Returns the first free column.

    The first group takes its oil from the pipe row next to the plants, the second from the row two further out.
    """
    x = x0
    for k, (oil, count) in enumerate(groups):
        near = belt_row + 5 * side
        if k:
            far = belt_row + 7 * side
            g.pipe([(i, far) for i in range(x0, x + 1)], oil)
            g.pipe([(x, far - side)], oil)
        g.pipe([(i, near) for i in range(x, x + 3 * count)], oil)
        for i in range(x, x + 3 * count, 3):
            g.put(PLANT, i, belt_row - 4 if side < 0 else belt_row + 2, N if side < 0 else S, recipe=CRAFTS[oil])
            g.inserter(ARM, i + 1, belt_row + side, N if side < 0 else S)
        x += 3 * count + 1
    return x


def _feed(g: _Ground, oil: str, column: int, top: int, turns: list[int], x0: int, crossed: set[int]) -> None:
    """Oil from its refinery pipe down a column of its own and east to the plants. `crossed`: rows where another column is in the way."""
    g.pipe([(column, y) for y in range(top, max(turns) + 1)], oil)
    for y in turns:
        if y in crossed:
            g.tunnel((column + 1, y), (x0 - 1, y), oil)
        else:
            g.pipe([(i, y) for i in range(column + 1, x0)], oil)


def build(per_sec: float, belt: str = "transport-belt") -> RefineryFuel:
    """Crude oil and water in, at least `per_sec` solid fuel a second out on one belt."""
    if belt not in BELTS:
        raise PlantError(f"unknown belt: {belt}; one of {', '.join(BELTS)}")
    most = BELTS[belt].items_per_sec
    if not (math.isfinite(per_sec) and 0 < per_sec <= most):
        raise PlantError(f"solid fuel: up to {most:g} per second on this belt, not {per_sec:g}")
    share = _made_per_refinery()
    total = sum(share.values())
    n = math.ceil(per_sec / total - 1e-9)
    if n > MOST:
        raise PlantError(f"{per_sec:g} solid fuel per second needs {n} refineries, more than one row of {MOST}")
    plants = {oil: math.ceil(n * each - 1e-9) for oil, each in share.items()}
    # Each side gets light oil plants enough to fill its lane by itself (one plant more than the oil needs, at most):
    # when a lane is full, its plants wait and the oil goes to the other side
    upper_light = math.ceil(n * (total / 2 - share["heavy-oil"]) - 1e-9)
    lower_light = math.ceil(n * (total / 2 - share["petroleum-gas"]) - 1e-9)
    plants["light-oil"] = upper_light + lower_light
    g = _Ground()
    end, rows, west = _refineries(g, n)
    heavy_x, light_x, gas_x, x0 = end + 1, end + 3, end + 5, end + 8
    for oil, column in (("heavy-oil", heavy_x), ("light-oil", light_x), ("petroleum-gas", gas_x)):
        g.pipe([(i, rows[oil]) for i in range(end + 1, column + 1)], oil)
    b = rows["height"] + 8  # the belt, with room above for both pipe rows of the upper plants
    # Down and east. A row is crossed by the columns further right that reach it
    _feed(g, "heavy-oil", heavy_x, rows["heavy-oil"], [b - 5], x0, {b - 5})
    _feed(g, "light-oil", light_x, rows["light-oil"], [b - 7, b + 7], x0, {b - 7})
    _feed(g, "petroleum-gas", gas_x, rows["petroleum-gas"], [b + 5], x0, set())
    stop = max(_plants(g, x0, b, -1, [("heavy-oil", plants["heavy-oil"]), ("light-oil", upper_light)]),
               _plants(g, x0, b, 1, [("petroleum-gas", plants["petroleum-gas"]), ("light-oil", lower_light)]))
    for i in range(x0, stop + 1):
        g.put(belt, i, b, E, "in_belt")
    for name, per in (("water", 50.0), ("crude-oil", 100.0)):
        g.port("in", name, "fluid", west[name], rows[name], W, n * per / RECIPES[PROCESS].energy_required)
    g.port("out", FUEL, "item", stop, b, E, per_sec)
    feed_with_poles(g, [e for e in g.things if e.name in (PLANT, REFINERY, ARM)])
    made = min(n * total, most)
    burners = sum(plants.values())
    uses = n * MACHINES[REFINERY].power_kw / 1000 + burners * (MACHINES[PLANT].power_kw / 1000 + ARM_MW)
    return _finished(g, per_sec, made, uses)


def _finished(g: _Ground, wanted: float, made: float, uses: float) -> RefineryFuel:
    x0, y0, x1, y1 = g.box()
    if max(x1 - x0, y1 - y0) > LONGEST:
        raise PlantError(f"{wanted:g} solid fuel per second makes pipes longer than {LONGEST} tiles: build it in two parts")
    things = [e.model_copy(update={"x": e.x - x0, "y": e.y - y0}) for e in g.things]
    ports = [{**q, "x": q["x"] - x0, "y": q["y"] - y0} for q in g.ports]
    counts: dict[str, int] = {}
    for e in things:
        counts[e.name] = counts.get(e.name, 0) + 1
    v = BlueprintVariant(
        variant_id="base-fuel-refinery", path_name="solid fuel from crude oil", path_tagline="", strategy_tag="fuel|refinery|none", entities=things,
        tile_width=x1 - x0, tile_height=y1 - y0, occupied_tiles=len(g.at), items_per_sec=round(wanted, 4), power_mw=round(uses, 3),
        beacons_avg=0.0, max_belt_load_pct=0.0, raw_inputs_per_sec={q["name"]: q["per_sec"] for q in ports if q["way"] == "in"},
    )
    return RefineryFuel(wanted, made, v, counts, ports, uses)


def blueprint_of(f: RefineryFuel) -> str:
    from bp_studio import __version__
    from bp_studio.exporter import to_draftsman_blueprint

    v = f.variant
    lines = [f"Blueprint Studio {__version__} (Vanilla Factorio 2.1 + Space Age)", f"{f.wanted:.3g} solid fuel/s | {v.tile_width}x{v.tile_height}"]
    lines += [f"In: {q['name'].replace('-', ' ')} {q['per_sec']:.3g}/s" for q in f.ports if q["way"] == "in"]
    lines.append(f"Uses {f.uses_mw:.3g} MW.")
    bp = to_draftsman_blueprint(v, f.config, "\n".join(lines))
    bp.label = f"Solid fuel from oil {f.wanted:.3g}/s [{v.tile_width}x{v.tile_height}]"
    return bp.to_string()
