"""What Fulgora scrap gives and what recycling gives back (game data), and a sheet to draw a layout on."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from bp_studio.catalog import BELTS
from bp_studio.models import Direction21, PlacedEntity

NORTH, EAST, SOUTH, WEST = (Direction21(d) for d in (0, 4, 8, 12))

SCRAP, HOLMIUM, STEEL, ICE, WATER = "scrap", "holmium-ore", "steel-plate", "ice", "water"
# What one scrap gives, at most one thing of these (game data 2.1, recipe "scrap-recycling")
ODDS = {
    "iron-gear-wheel": 0.20, "solid-fuel": 0.07, "concrete": 0.06, "ice": 0.05, "steel-plate": 0.04, "battery": 0.04, "stone": 0.04,
    "advanced-circuit": 0.03, "copper-cable": 0.03, "processing-unit": 0.02, "low-density-structure": 0.01, "holmium-ore": 0.01,
}
# What recycling one of a thing gives on average, and the seconds of the recipe (game data 2.1.28, `--dump-data`; the
# recipes of the Python library have the red circuit wrong). A recycler has crafting speed 0.5.
_SELF = {n: (s, {n: 0.25}) for n, s in (
    ("solid-fuel", 0.03125), ("ice", 0.03125), ("stone", 0.03125), ("holmium-ore", 0.03125), ("steel-plate", 1.0),
    ("iron-plate", 0.2), ("copper-plate", 0.2), ("stone-brick", 0.2), ("iron-ore", 0.03125), ("plastic-bar", 0.03125))}
RECYCLE: dict[str, tuple[float, dict[str, float]]] = {
    **_SELF,
    "iron-gear-wheel": (0.03125, {"iron-plate": 0.5}),
    "copper-cable": (0.015625, {"copper-plate": 0.125}),
    "processing-unit": (0.625, {"electronic-circuit": 5.0, "advanced-circuit": 0.5}),
    "low-density-structure": (0.9375, {"steel-plate": 0.5, "copper-plate": 5.0, "plastic-bar": 1.25}),
    "advanced-circuit": (0.375, {"electronic-circuit": 0.5, "plastic-bar": 0.5, "copper-cable": 1.0}),
    "electronic-circuit": (0.03125, {"iron-plate": 0.25, "copper-cable": 0.75}),
    "battery": (0.25, {"iron-plate": 0.25, "copper-plate": 0.25}),
    "concrete": (0.0625, {"stone-brick": 0.125, "iron-ore": 0.025}),
}
CHESTS = "steel chests"  # steel becomes chests first: a chest is recycled far faster than its eight plates
# What is taken apart, in this order: what a thing gives stands further along, every time
STATIONS = (
    "iron-gear-wheel", "solid-fuel", "ice", "stone", "holmium-ore",  # first what nothing else gives: over half of the things
    "processing-unit", "low-density-structure", "advanced-circuit", "electronic-circuit", "battery", "concrete",
    CHESTS, "copper-cable", "steel-plate", "iron-plate", "copper-plate", "stone-brick", "iron-ore", "plastic-bar",
)
RECYCLER_SPEED = 0.5
RECYCLER, ARM = "recycler", "bulk-inserter"
SCRAP_EACH = 2.5  # scrap a second in one recycler without modules
ARM_RATE = 6.4  # a bulk inserter with the research of red and green science, the least this is planned for
WATER_EACH = 20.0  # water from one ice
POWER_KW = {RECYCLER: 180.0, "assembling-machine-2": 150.0, "chemical-plant": 210.0, ARM: 133.0}
MAX_SCRAP = 60.0


class ScrapError(ValueError):
    """The wanted factory cannot be built; the text is for the user."""


@dataclass
class Sums:
    """Things a second, on average. `supply[kind]` is what there is of a thing where the line takes it; `load[kind]`
    passes the recyclers."""

    supply: dict[str, float] = field(default_factory=dict)
    load: dict[str, float] = field(default_factory=dict)


def sums(scrap: float, demand: dict[str, float], chests: bool = True) -> Sums:
    """Expected flows, exact: `demand` is what the line takes of each kind."""
    flow: dict[str, float] = defaultdict(float)
    out = Sums()
    for name, p in ODDS.items():
        flow[name] += scrap * p

    def take_line(name: str) -> None:
        out.supply[name] = flow[name]
        flow[name] -= min(demand.get(name, 0.0), flow[name])

    for kind in STATIONS:
        if kind == CHESTS:
            take_line(STEEL)  # before the assembler takes it
            if chests:
                eaten, flow[STEEL] = flow[STEEL], 0.0
                out.load[CHESTS] = eaten / 8
                flow[STEEL] += eaten * 0.25
            continue
        if kind != STEEL:
            take_line(kind)
        at = flow[kind]
        _, gives = RECYCLE[kind]
        if kind in _SELF:  # comes back as itself, a quarter of the time
            out.load[kind] = at / (1 - 0.25)
        else:
            out.load[kind] = at
            for result, amount in gives.items():
                flow[result] += at * amount
    return out


class Site:
    """Things put on tiles; two on one tile is a fault of the program."""

    def __init__(self, belt: str) -> None:
        self.belt = BELTS[belt]
        self.at: dict[tuple[int, int], PlacedEntity] = {}
        self.things: list[PlacedEntity] = []

    def put(self, name: str, x: int, y: int, way: Direction21 = NORTH, role: str = "primary", width: int = 1, height: int = 1, **more: Any) -> PlacedEntity:
        e = PlacedEntity(name=name, x=x, y=y, width=width, height=height, direction=way, role=role, **more)
        for tile in ((i, j) for i in range(x, x + width) for j in range(y, y + height)):
            if tile in self.at:
                raise AssertionError(f"{name} at {tile} stands on {self.at[tile].name}")
            self.at[tile] = e
        self.things.append(e)
        return e

    def lay(self, x: int, y: int, way: Direction21 = EAST, to: tuple[int, int] | None = None) -> None:
        """Belt from (x, y) to `to`, both with it, all facing `way`."""
        x1, y1 = to or (x, y)
        for i in range(min(x, x1), max(x, x1) + 1):
            for j in range(min(y, y1), max(y, y1) + 1):
                self.put(self.belt.belt_name, i, j, way, "in_belt")

    def split(self, x: int, y: int, way: Direction21) -> None:
        wide = way in (NORTH, SOUTH)
        self.put(self.belt.splitter_name, x, y, way, "in_belt", 2 if wide else 1, 1 if wide else 2)

    def recycler(self, x: int, y: int, way: Direction21) -> None:
        self.put(RECYCLER, x, y, way, "primary", 2, 4)

    def arm(self, x: int, y: int, takes_from: Direction21, **more: Any) -> None:
        self.put(ARM, x, y, takes_from, "inserter", **more)
