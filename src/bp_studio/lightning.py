"""A power plant from the lightning of Fulgora: one tile, repeated until the wanted average power is reached.

A tile is 18 x 18 around a substation: one lightning rod or collector beside it and accumulators on every other place.
The accumulators are what matters: an attractor loses what it has not passed on, and each accumulator takes only 0.3 MW.
How much a tile gives was measured in the game on Fulgora itself (`lightning_test.py`).
"""

from __future__ import annotations

from dataclasses import dataclass
import math

from bp_studio.models import BlueprintVariant, PlacedEntity, StudioConfig
from bp_studio.power_plants import PlantError, PowerPlant, _Ground

SIDE = 18
ROD, COLLECTOR = "lightning-rod", "lightning-collector"
# Megawatts one tile is planned with. Measured over 20 days: a steady load held up to 2 MW a tile with rods (1.5 with only four
# tiles) and 3 with collectors, and failed at 2.5 and 4. The rest is margin for the chance of lightning.
TILE_MW = {ROD: 1.5, COLLECTOR: 2.5}
LIMITS = (1.0, 200.0)


@dataclass
class LightningPlant(PowerPlant):
    attractor: str = ROD

    @property
    def config(self) -> StudioConfig:
        return StudioConfig(target_recipe=self.attractor, target_items_per_sec=1.0)


def _tile(attractor: str) -> _Ground:
    g = _Ground()
    g.put("substation", 8, 8, role="pole")
    size = 2 if attractor == COLLECTOR else 1
    g._take(PlacedEntity(name=attractor, x=8, y=10, width=size, height=size, role="primary"))
    for x in range(0, SIDE, 2):
        for y in range(0, SIDE, 2):
            if (x, y) not in ((8, 8), (8, 10)):
                g.put("accumulator", x, y)
    return g


def build(mw: float, collector: bool = False) -> PowerPlant:
    """A plant that gives at least `mw` megawatts day and night, as near to a square as whole tiles allow."""
    low, high = LIMITS
    if not (math.isfinite(mw) and low <= mw <= high):
        raise PlantError(f"lightning: from {low:g} to {high:g} MW, not {mw:g}")
    attractor = COLLECTOR if collector else ROD
    tiles = max(4, math.ceil(mw / TILE_MW[attractor] - 1e-9))  # fewer than four tiles rely too much on luck
    across = math.ceil(math.sqrt(tiles))
    one, g = _tile(attractor), _Ground()
    for i in range(tiles):
        g.add(one, SIDE * (i % across), SIDE * (i // across))
    g.join_poles("substation")
    return _finish(g, mw, round(tiles * TILE_MW[attractor], 3), tiles, attractor)


def _finish(g: _Ground, wanted: float, made: float, copies: int, attractor: str) -> PowerPlant:
    """The same ending as `power_plants.build_plant`."""
    x0, y0, x1, y1 = g.box()
    things = [e.model_copy(update={"x": e.x - x0, "y": e.y - y0}) for e in g.things]
    counts: dict[str, int] = {}
    for e in things:
        counts[e.name] = counts.get(e.name, 0) + 1
    variant = BlueprintVariant(
        variant_id="power-lightning", path_name="lightning power", path_tagline="", strategy_tag="power|lightning|none", entities=things,
        tile_width=x1 - x0, tile_height=y1 - y0, occupied_tiles=len(g.at), items_per_sec=made, power_mw=0.0, beacons_avg=0.0,
        max_belt_load_pct=0.0, raw_inputs_per_sec={}, byproducts_per_sec={},
    )
    return LightningPlant("lightning", wanted, made, variant, counts, [], {}, copies, "fulgora", 0, attractor)  # type: ignore[arg-type]
