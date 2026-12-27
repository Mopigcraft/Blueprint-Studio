"""Lightning power on Fulgora as a calculator: megawatts wished -> accumulators and rods (or collectors).

Islands are irregular, so nothing big is laid out. The answer is how many of each, and one tile to paste as often as needed:
substations on an 18-tile grid, one attractor, its share of accumulators.

The numbers come from a Monte Carlo of the storms (`tools/lightning_odds.py`) and were checked in the game on Fulgora
(`lightning_test.py`). A plant planned with them was not short on more than about 1% of the days, also over bad nights.
Small plants need many more attractors per megawatt: what an attractor gets leaks at 150 MW until the network has taken it,
and a network with few accumulators takes little.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import functools
import math
from typing import Any

from bp_studio.models import BlueprintVariant, PlacedEntity, StudioConfig
from bp_studio.power_plants import ACCUMULATOR_FLOW_MW, ACCUMULATOR_MJ, PlantError, PowerPlant, _Ground

ROD, COLLECTOR = "lightning-rod", "lightning-collector"
LIMITS = (0.5, 20_000.0)
# Tiles between two attractors at which their catch areas hardly overlap and leave no gaps
APART = {ROD: 36, COLLECTOR: 54}
CATCH = {ROD: 25, COLLECTOR: 35}  # an attractor takes every strike within so many tiles
SAFE = {ROD: 15, COLLECTOR: 25}  # things this near to it are never struck
STRIKE_MJ = {ROD: 200.0, COLLECTOR: 400.0}  # what it keeps of one strike
LEAK_MW = 150.0
DARK = 0.3  # of a day, in full darkness
STRIKES = 1 / (1024 * 10)  # per tile and second in full darkness
DAY = 180.0
# megawatts -> attractors, from `tools/lightning_odds.py`
ATTRACTORS = {
    ROD: ((0.5, 4), (1, 5), (2, 6), (5, 7), (10, 8), (20, 8), (50, 12), (100, 19), (200, 32), (500, 75), (1000, 145)),
    COLLECTOR: ((0.5, 2), (1, 2), (2, 3), (5, 3), (10, 4), (20, 4), (50, 4), (100, 5), (200, 8), (500, 17), (1000, 32)),
}


@dataclass(frozen=True)
class LightningNeeds:
    accumulators: int
    attractors: int
    spacing: int  # tiles from one attractor to the next
    days_to_charge: float  # from empty to full, on an average day, with the load running
    land_tiles: int  # about: ground the attractors are spread over


@dataclass
class LightningPlant(PowerPlant):
    """One tile; `copies` says how many times it is pasted."""

    attractor: str = ROD
    needs: dict[str, Any] | None = None

    @property
    def config(self) -> StudioConfig:
        return StudioConfig(target_recipe=self.attractor, target_items_per_sec=1.0)

    def summary(self) -> dict[str, Any]:
        return {**super().summary(), "needs": self.needs}


def _check(mw: float) -> None:
    low, high = LIMITS
    if not (math.isfinite(mw) and low <= mw <= high):
        raise PlantError(f"lightning: from {low:g} to {high:g} MW, not {mw:g}")


def _attractors(mw: float, attractor: str) -> int:
    """Between two sizes of the table: on a scale where each doubling is as wide as the next."""
    table = ATTRACTORS[attractor]
    for (a, x), (b, y) in zip(table, table[1:]):
        if mw <= b:
            return math.ceil(x + (y - x) * math.log(mw / a) / math.log(b / a) - 1e-9)
    return math.ceil(mw * table[-1][1] / table[-1][0] - 1e-9)  # big fields: in step with the load (checked up to 5000 MW, a tenth less is too little)


def _accumulators(mw: float) -> int:
    # What half a day of dark and dim takes, with 8% on the load, and a quarter more for bad nights
    night = math.ceil(mw * 1.08 * 0.52 * DAY / ACCUMULATOR_MJ - 1e-9)
    return math.ceil(night * 1.25 - 1e-9)


@functools.cache
def _places(attractor: str) -> tuple[list[tuple[int, int]], tuple[int, int], list[tuple[int, int]]]:
    """A tile: its substations, its attractor, and the places for accumulators, nearest first.

    Substations stand every 18 tiles so that copies side by side join. A tile of three by three has none in its corners:
    they would be out of the attractor's cover. Every accumulator is powered and within that cover.
    """
    pitch = APART[attractor]
    spots = range(8, pitch, 18)
    middle = pitch // 2 - 1
    poles = [(x, y) for x in spots for y in spots if len(spots) < 3 or middle in (x, y)]
    free = sorted(((x, y) for x in range(0, pitch, 2) for y in range(0, pitch, 2) if (x, y) not in poles),
                  key=lambda c: (math.dist(c, (middle, middle)), c))
    at = free[0]
    half = 1 if attractor == COLLECTOR else 0.5
    safe = [c for c in free[1:]
            if math.dist((c[0] + 1, c[1] + 1), (at[0] + half, at[1] + half)) <= SAFE[attractor]
            and any(abs(c[0] - px) < 9 and abs(c[1] - py) < 9 for px, py in poles)]
    return poles, at, safe


def needs(mw: float, collector: bool = False) -> LightningNeeds:
    """What a steady load of `mw` megawatts needs, day and night."""
    _check(mw)
    attractor = COLLECTOR if collector else ROD
    accumulators = _accumulators(mw)
    # At least as many as it takes to keep every accumulator under the cover of one
    count = max(_attractors(mw, attractor), math.ceil(accumulators / len(_places(attractor)[2])))
    spacing = APART[attractor]
    # An average day: what the field catches and the network takes of it, less the load
    fringe = max(0.0, math.sqrt(math.pi) * CATCH[attractor] - APART[attractor])
    caught = (math.sqrt(count) * APART[attractor] + fringe) ** 2
    take = mw + ACCUMULATOR_FLOW_MW * accumulators
    gain = caught * STRIKES * DARK * STRIKE_MJ[attractor] * take / (take + LEAK_MW) - mw  # megawatts
    days = accumulators * ACCUMULATOR_MJ / (max(gain, 0.05 * mw) * DAY)
    return LightningNeeds(accumulators, count, spacing, round(days, 1), count * spacing**2)


def _tile(attractor: str, per_tile: int) -> _Ground:
    poles, at, free = _places(attractor)
    g = _Ground()
    for x, y in poles:
        g.put("substation", x, y, role="pole")
    size = 2 if attractor == COLLECTOR else 1
    g._take(PlacedEntity(name=attractor, x=at[0], y=at[1], width=size, height=size, role="primary"))
    for x, y in free[:per_tile]:
        g.put("accumulator", x, y)
    return g


def _plant(g: _Ground, mw: float, attractor: str, width: int, height: int, copies: int, wanted: dict[str, Any] | None) -> LightningPlant:
    counts: dict[str, int] = {}
    for e in g.things:
        counts[e.name] = counts.get(e.name, 0) + 1
    variant = BlueprintVariant(
        variant_id="power-lightning", path_name="lightning power", path_tagline="", strategy_tag="power|lightning|none", entities=g.things,
        tile_width=width, tile_height=height, occupied_tiles=len(g.at), items_per_sec=mw, power_mw=0.0, beacons_avg=0.0,
        max_belt_load_pct=0.0, raw_inputs_per_sec={}, byproducts_per_sec={},
    )
    return LightningPlant("lightning", mw, mw, variant, counts, [], {}, copies, "fulgora", 0, attractor, wanted)  # type: ignore[arg-type]


def tile(collector: bool = False, mw: float = 20.0) -> LightningPlant:
    """The tile to paste for a wish of `mw`: one attractor and its share of the accumulators, rounded up."""
    want = needs(mw, collector)
    attractor = COLLECTOR if collector else ROD
    per_tile = math.ceil(want.accumulators / want.attractors)
    g = _tile(attractor, per_tile)
    shown = {**asdict(want), "pastes": want.attractors, "accumulators_per_tile": per_tile, "attractor": attractor}
    shown["spacing_tiles"], shown["land_tiles"] = shown.pop("spacing"), shown.pop("land_tiles")
    return _plant(g, mw, attractor, want.spacing, want.spacing, want.attractors, shown)


def build(mw: float, collector: bool = False) -> LightningPlant:
    """What server, assistants and page ask for: one tile, `copies` times, with `needs` in its summary."""
    return tile(collector, mw)


def field(plant: PowerPlant, copies: int | None = None) -> LightningPlant:
    """The tile pasted `copies` times as near to a square as it goes. For tests in the game."""
    assert isinstance(plant, LightningPlant)
    copies = copies or plant.copies
    across = math.ceil(math.sqrt(copies))
    one, g = _Ground(), _Ground()
    for e in plant.variant.entities:
        one._take(e)
    w, h = plant.variant.tile_width, plant.variant.tile_height
    for i in range(copies):
        g.add(one, w * (i % across), h * (i // across))
    return _plant(g, plant.planned_mw, plant.attractor, w * across, h * math.ceil(copies / across), 1, plant.needs)
