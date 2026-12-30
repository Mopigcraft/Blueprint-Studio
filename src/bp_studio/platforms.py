"""A space platform that stands over Nauvis and makes space science from asteroids. Rules, no search.

Over Nauvis only asteroid chunks drift by, never an asteroid that could hurt (measured: no damage in hours of game time),
so there are no turrets. The chunks are the whole supply, and the ice of the oxide ones is what limits it: one chunk
in six is oxide, and one oxide chunk makes about 36 science.

A platform is one electric network, so there is not a single pole (measured: everything has power without them).

Foundation costs rockets, so it lies only under what stands (and, where a gap has to be bridged, one tile wide):

    north collectors, far apart, over one line of chunks running east
    >>>>>>>>>>>>>>>>>>>>> chunk line >>>>>>>>>>>>>>>>>> arm > space    what no crusher took is thrown out: nothing can jam
    west    ^      hub | carbon+ice, plates | ice, carbon, metal crusher
    collectors     hub | assemblers         |              furnace under the metal crusher
            ^      hub | < science          |
            ^<<<<<<<<<<<<<<<<<<<<<<<<<<<<<<<<<<<<<<<<<<<  south collectors
     solar panels wherever they cost the least new foundation

Carbon and ice share one belt, each on its own lane. The science goes west into the hub. When the hub is full everything
stops, and the chunks simply drift on and are thrown out. The starter pack brings 10x10 foundation around the hub for
free; it is used, and not counted among what has to be sent up.

How many chunks the game throws at a platform grows with how wide it is, so the collectors of the bigger sizes stand far
apart, and the game's luck differs from platform to platform: the sizes have collectors to spare, so the plan is reached
also in a lean run. Foundation now: 45 a minute 362, 75 529 tiles, the 100 of the starter pack among them.
90 a minute works too (689 tiles, 94.0 measured) but is 114 tiles wide, so it waits for a tighter layout: docs/badanie-platformy.md.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any

from pydantic import BaseModel

from bp_studio.models import BlueprintVariant, Direction21, PlacedEntity, StudioConfig, TileMode
from bp_studio.power_plants import _Ground

N, E, S, W = Direction21.NORTH, Direction21.EAST, Direction21.SOUTH, Direction21.WEST
STEPS = ((1, 0), (-1, 0), (0, 1), (0, -1))

SCIENCE = "space-science-pack"
BELT = "transport-belt"
ARM = "fast-inserter"
LONG = "long-handed-inserter"
CHUNKS = {"m": "metallic-asteroid-chunk", "c": "carbonic-asteroid-chunk", "o": "oxide-asteroid-chunk"}
SIZE = {
    "space-platform-hub": (8, 8), "asteroid-collector": (3, 3), "crusher": (2, 3), "electric-furnace": (3, 3),
    "assembling-machine-2": (3, 3), "solar-panel": (3, 3), "accumulator": (2, 2),
}


@dataclass(frozen=True)
class Size:
    """What one size is made of; every number was chosen by measuring in the game, see docs/badanie-platformy.md."""

    assemblers: int  # an assembler 2 makes 15 science a minute
    north: int  # collectors on each side
    west: int
    south: int
    panels: int
    accumulators: int
    north_from: int  # the column of the westmost north collector: the further out, the wider the platform
    west_step: int = 4  # rows from one west collector to the next
    south_gap: int = 0  # empty rows above the southern line
    south_far: int = 0  # how far east of the crushers the southern collectors reach


SIZES: dict[int, Size] = {
    45: Size(3, north=2, west=2, south=1, panels=7, accumulators=3, north_from=-1),
    75: Size(5, north=4, west=3, south=3, panels=9, accumulators=4, north_from=-18, south_far=15),
}
PANEL_KW = 180.0  # a normal solar panel over Nauvis: 300 percent of 60 kW, and there is no night
# Kilograms of one item, as the game weighs them; a rocket takes 1000
WEIGHTS = {
    "space-platform-foundation": 20.0, "asteroid-collector": 100.0, "crusher": 100.0, "electric-furnace": 20.0,
    "assembling-machine-2": 20.0, "solar-panel": 20.0, "accumulator": 20.0,
    "transport-belt": 10.0, "fast-inserter": 20.0, "long-handed-inserter": 20.0,
}


class PlatformError(ValueError):
    """The wanted platform cannot be built; the text is for the user."""


class PlatformRequest(BaseModel):
    """What the page and the assistants ask for."""

    spm: int = 45

    def build(self) -> Platform:
        return build_platform(self.spm)


class _Deck(_Ground):
    """The ground of a platform: the same rules, its own sizes."""

    sizes = SIZE

    def put(self, name: str, x: int, y: int, way: Direction21 = N, role: str = "primary", **more: Any) -> PlacedEntity:
        w, h = self.sizes.get(name, (1, 1))
        e = PlacedEntity(name=name, x=x, y=y, width=w, height=h, direction=way, role=role, **more)
        for i in range(x, x + w):
            for j in range(y, y + h):
                if (i, j) in self.at:
                    raise AssertionError(f"{name} at {i},{j} stands on {self.at[i, j].name}")
                self.at[i, j] = e
        self.things.append(e)
        return e

    def arm(self, x: int, y: int, takes_from: Direction21, name: str = ARM, only: str | None = None) -> None:
        self.put(name, x, y, takes_from, "inserter", filters=[only] if only else [])

    def run(self, *corners: tuple[int, int]) -> None:
        """A belt through these tiles; every piece goes straight, the last one keeps the way of the one before."""
        way = E
        for (ax, ay), (bx, by) in zip(corners, corners[1:]):
            way = E if bx > ax else W if bx < ax else S if by > ay else N
            x, y = ax, ay
            while (x, y) != (bx, by):
                if (x, y) not in self.at:
                    self.put(BELT, x, y, way, "in_belt")
                x, y = x + (way == E) - (way == W), y + (way == S) - (way == N)
        if corners[-1] not in self.at:
            self.put(BELT, *corners[-1], way, "in_belt")


@dataclass
class Platform:
    spm: int
    variant: BlueprintVariant
    counts: dict[str, int]
    tiles: list[tuple[int, int]]  # foundation
    ports: list[dict[str, Any]]
    tail: tuple[int, int] = (0, 0)  # the last belt tile of the chunk line, the arm into space stands east of it

    @property
    def config(self) -> StudioConfig:
        return StudioConfig(target_recipe=SCIENCE, target_items_per_sec=self.spm / 60, tile_mode=TileMode.NONE)

    def materials(self) -> dict[str, int]:
        """What goes up by rocket besides the starter pack: everything standing on the platform (the hub is already there)."""
        out = {name: n for name, n in self.counts.items() if name != "space-platform-hub"}
        out["space-platform-foundation"] = len(self.tiles) - STARTER_TILES
        return dict(sorted(out.items(), key=lambda kv: (-kv[1], kv[0])))

    def rockets(self) -> int:
        """Rocket launches, if every item travels in its own rocket, plus one for the starter pack."""
        return 1 + sum(math.ceil(n * WEIGHTS[name] / 1000) for name, n in self.materials().items())

    def summary(self) -> dict[str, Any]:
        v = self.variant
        return {
            "spm": self.spm, "planned_per_min": self.spm, "width": v.tile_width, "height": v.tile_height, "foundation": len(self.tiles),
            "counts": self.counts, "materials": self.materials(), "tiles": [list(t) for t in self.tiles], "rockets": self.rockets(),
            "sizes": sorted(SIZES), "ports": self.ports,
        }


def build_platform(spm: int = 45) -> Platform:
    if spm not in SIZES:
        raise PlatformError(f"space science: {', '.join(map(str, sorted(SIZES)))} a minute, not {spm}")
    return _build(spm, SIZES[spm])


FIRST = 9  # west edge of the assemblers: the hub is 0-7, the arm into it 8
HUB_Y = 5  # north edge of the hub; above it: collectors 0-2, their arms 3, the chunk line 4
CHUNK_Y = 4
STARTER_TILES = 100  # the starter pack: 10x10 around the hub
WEST_LINE = -2  # the column of the chunk line that brings in what the west and south collectors caught


def _build(spm: int, size: Size) -> Platform:
    g = _Deck()
    last = _factory(g, size.assemblers)
    _collectors(g, size, last)

    void = _void(g.things, last)
    floor = {(x, y) for x in range(-1, 9) for y in range(HUB_Y - 1, HUB_Y + 9)}
    floor |= {(x, y) for e in g.things for x in range(e.x, e.x2) for y in range(e.y, e.y2)} - void
    for name, count in (("solar-panel", size.panels), ("accumulator", size.accumulators)):
        for _ in range(count):
            _place(g, name, floor, void)
    if void & floor:
        raise AssertionError("foundation where space has to be")
    _bridge(floor, void, (0, HUB_Y))

    dx, dy = -min(min(x for x, _ in floor), min(e.x for e in g.things)), -min(e.y for e in g.things)
    things = [e.model_copy(update={"x": e.x + dx, "y": e.y + dy}) for e in g.things]
    tiles = sorted((x + dx, y + dy) for x, y in floor)
    counts: dict[str, int] = {}
    for e in things:
        counts[e.name] = counts.get(e.name, 0) + 1
    kw = PANEL_KW * size.panels
    variant = BlueprintVariant(
        variant_id=f"platform-{spm}", path_name="space science", path_tagline="", strategy_tag="platform|science|none", entities=things,
        tile_width=max(max(e.x2 for e in things), max(x for x, _ in tiles) + 1), tile_height=max(max(e.y2 for e in things), max(y for _, y in tiles) + 1),
        occupied_tiles=len(g.at), items_per_sec=spm / 60, power_mw=round(kw / 1000, 3), beacons_avg=0.0,
        max_belt_load_pct=0.0, raw_inputs_per_sec={},
    )
    return Platform(spm, variant, counts, tiles, [], (last + dx, CHUNK_Y + dy))


def _spread(count: int, low: int, high: int) -> list[int]:
    """Left edges of `count` collectors evenly between `low` and `high`."""
    step = (high - low - 3) / max(count - 1, 1)
    if step < 3:
        raise AssertionError("no room for the collectors")
    return [low + int(step * k) for k in range(count)]


def _collectors(g: _Deck, size: Size, last: int) -> None:
    """The collectors on three sides, their arms and the one chunk line that takes it all past the crushers.

    The line comes from the south (westward), goes up past the west collectors and runs east under the north ones.
    """
    crushers = FIRST + 3 * size.assemblers  # north collectors stay west of the crushers, or their catch would miss them
    for x in _spread(size.north, size.north_from, crushers):
        g.put("asteroid-collector", x, 0, N)
        g.arm(x + 1, 3, N)
    for k in range(size.west):
        y = HUB_Y + size.west_step * k
        g.put("asteroid-collector", WEST_LINE - 4, y, W)
        g.arm(WEST_LINE - 1, y + 1, W)
    low = HUB_Y + size.west_step * (size.west - 1) + 4  # below the last west collector
    way = [(WEST_LINE, CHUNK_Y), (last, CHUNK_Y)]
    if size.south:
        low = max(low, max(e.y2 for e in g.things)) + size.south_gap
        xs = _spread(size.south, -1, last + 1 + size.south_far)
        for x in xs:
            g.put("asteroid-collector", x, low + 2, S)
            g.arm(x + 1, low + 1, S)
        way = [(xs[-1] + 1, low), (WEST_LINE, low), *way]
    else:
        way = [(WEST_LINE, low - 2), *way]
    g.run(*way)
    first = size.north_from + 1
    if first < WEST_LINE:  # north collectors further west than the line: their piece of it joins at the corner
        g.run((first, CHUNK_Y), (WEST_LINE, CHUNK_Y))
    g.arm(last + 1, CHUNK_Y, W)


def _front(e: PlacedEntity, i: int, j: int) -> bool:
    """The front row of a collector: it has to hang over space."""
    return (j == 0 and e.direction == N) or (j == 2 and e.direction == S) or (i == 0 and e.direction == W)


def _void(things: list[PlacedEntity], last: int) -> set[tuple[int, int]]:
    """Where no foundation may lie: a collector's front row and three rows before it, and where the last arm throws."""
    out = {(last + 2, CHUNK_Y)}
    for e in things:
        if e.name == "asteroid-collector":
            if e.direction == W:
                out |= {(x, y) for x in range(e.x - 3, e.x + 1) for y in range(e.y, e.y2)}
            else:
                edge = e.y - 3 if e.direction == N else e.y2 - 1
                out |= {(x, y) for x in range(e.x, e.x2) for y in range(edge, edge + 4)}
    return out


def _factory(g: _Deck, assemblers: int) -> int:
    """Hub, assemblers and crushers with their belts. Returns the column where the chunk line ends."""
    g.put("space-platform-hub", 0, HUB_Y, role="hub")
    mixed, plates, arms_in, row, arms_out, science = 5, 6, 7, 8, 11, 12
    for k in range(assemblers):
        x = FIRST + 3 * k
        g.put("assembling-machine-2", x, row, recipe=SCIENCE)
        g.arm(x, arms_in, N)  # iron plates from the belt right above
        g.arm(x + 1, arms_in, N, LONG)  # carbon and ice from the belt above that
        g.arm(x, arms_out, N)  # science down onto its belt
    g.run((FIRST + 3 * assemblers - 1, science), (FIRST, science))
    g.arm(FIRST - 1, science, E)

    ice = FIRST + 3 * assemblers + 3  # before it: the plates' column, the mixed belt, the carbon's way up
    carbon = ice + 2
    metal = ice + 4

    g.put("crusher", ice, 6, recipe="oxide-asteroid-crushing")
    g.arm(ice - 1, 7, E, only="ice")  # from the east: the west lane going north, the south lane going west
    g.run((ice - 2, 9), (ice - 2, mixed), (FIRST, mixed))
    g.put("crusher", carbon, 6, recipe="carbonic-asteroid-crushing")
    g.arm(carbon, 9, N, only="carbon")
    g.run((carbon, 10), (ice - 1, 10), (ice - 1, 8), (ice - 2, 8))  # onto the mixed belt from the east: the other lane

    g.put("crusher", metal, 6, recipe="metallic-asteroid-crushing")
    g.arm(metal, 9, N, only="iron-ore")
    g.put("electric-furnace", metal, 10)  # one is enough: 37 plates a minute, and 90 science takes 36
    g.arm(metal, 13, N)
    g.run((metal, 14), (ice - 3, 14), (ice - 3, plates), (FIRST, plates))

    # Each crusher: its own chunk in from the line above, and the one it gave back put on the line before the input arm
    for x, kind in ((ice, "o"), (carbon, "c"), (metal, "m")):
        g.arm(x, 5, N, only=CHUNKS[kind])
        g.arm(x + 1, 5, S, only=CHUNKS[kind])
    return metal + 1


def _place(g: _Deck, name: str, floor: set[tuple[int, int]], void: set[tuple[int, int]]) -> None:
    """One more panel or accumulator where it needs the least new foundation, next to what already stands, near the hub."""
    w, h = SIZE[name]
    best: tuple[int, int, int, int] | None = None
    xs, ys = [x for x, _ in floor], [y for _, y in floor]
    for x in range(min(xs) - w, max(xs) + 1):
        for y in range(1, max(ys) + 2):
            cells = [(x + i, y + j) for i in range(w) for j in range(h)]
            if any(c in g.at or c in void for c in cells):
                continue
            if not any(c in floor or any((c[0] + a, c[1] + b) in floor for a, b in STEPS) for c in cells):
                continue
            score = (sum(c not in floor for c in cells), abs(x + w / 2 - 4) + abs(y + h / 2 - (HUB_Y + 4)), y, x)
            if best is None or score < best:
                best = score
    if best is None:
        raise AssertionError(f"no room for a {name}")
    y, x = best[2], best[3]
    g.put(name, x, y)
    floor |= {(x + i, y + j) for i in range(w) for j in range(h)}


def _bridge(floor: set[tuple[int, int]], void: set[tuple[int, int]], at: tuple[int, int]) -> None:
    """A platform is one piece: what hangs loose is joined to the piece with `at` by the fewest new tiles."""
    while True:
        seen = {at: None}
        todo = [at]
        for c in todo:
            for a, b in STEPS:
                n = (c[0] + a, c[1] + b)
                if n in floor and n not in seen:
                    seen[n] = None
                    todo.append(n)
        if len(seen) == len(floor):
            return
        came: dict[tuple[int, int], tuple[int, int] | None] = dict(seen)
        todo = sorted(seen)
        for c in todo:
            if c in floor and c not in seen:
                while c not in seen:
                    floor.add(c)
                    c = came[c]  # type: ignore[assignment]
                break
            for a, b in STEPS:
                n = (c[0] + a, c[1] + b)
                if n not in came and n not in void:
                    came[n] = c
                    todo.append(n)
        else:
            raise AssertionError("foundation cannot be joined")


def blueprint_of(p: Platform) -> str:
    """The string to paste on the platform, with the foundation under everything.

    The game lays a blueprint with a hub by its point 0, 0, wherever the player clicks: so the hub's middle is put
    there, and the drawing falls onto the hub of the platform by itself.
    """
    from bp_studio import __version__
    from bp_studio.exporter import to_draftsman_blueprint

    hub = next(e for e in p.variant.entities if e.name == "space-platform-hub")
    dx, dy = -(hub.x + 4), -(hub.y + 4)
    variant = p.variant.model_copy(update={"entities": [e.model_copy(update={"x": e.x + dx, "y": e.y + dy}) for e in p.variant.entities]})
    lines = [
        f"Blueprint Studio {__version__} (Vanilla Factorio 2.1 + Space Age)",
        f"Space platform over Nauvis: {p.spm} space science a minute | {p.variant.tile_width}x{p.variant.tile_height} | {len(p.tiles)} foundation",
        "Paste it on a new platform: it finds the hub by itself.",
        "Request space science packs at the cargo landing pad on Nauvis: the platform sends them down.",
    ]
    bp = to_draftsman_blueprint(variant, p.config, "\n".join(lines))
    bp.label = f"Space science {p.spm}/min [{p.variant.tile_width}x{p.variant.tile_height}]"
    for x, y in p.tiles:
        bp.tiles.append("space-platform-foundation", position=(x + dx, y + dy))
    return bp.to_string()
