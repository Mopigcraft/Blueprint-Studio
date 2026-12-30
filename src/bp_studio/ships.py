"""A cargo ship for the inner routes (Nauvis, Vulcanus, Gleba, Fulgora). Rules, no search; one design that stretches.

It catches asteroid chunks and makes its own yellow ammunition, thruster fuel and oxidizer from them. The hub is the
only store: every arm that fills it works only while the hub holds less than a limit, so no item can crowd out the
others, and the line of chunks ends over space, so nothing can jam.

    bow        guns, three collectors, the ammunition belt behind the guns
    below it   the line of chunks running west past four crushers; the ice one hands straight to the melter beside it
    hub        two assemblers on its west side, so its south side stays free
    cargo      0 to 8 cargo bays under the hub; everything below moves down with them
    below      eight electric furnaces between their belts
    stern      two oxidizer and two fuel plants, one thruster

Every arm that takes from the hub names what it takes; an arm without that carries the player's spare turrets and pipes
onto the belts while the ship is being built (measured). The ship waits at a stop until its hub holds enough magazines:
in flight the guns take more than the two assemblers make, the rest comes out of that stock.

The thruster needs no pump and no circuit: two plants of each fluid make 75 a second, and a thruster burns that much
when it is half full, so it stays there by itself. Measured facts about routes and guns: docs/badanie-lotow.md, the
ship itself: docs/statek.md. It is tried in the game by flight_test.py.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass
import json
import math
import zlib
from typing import Any

from bp_studio.models import BlueprintVariant, Direction21, PlacedEntity, StudioConfig, TileMode
from bp_studio.platforms import E, N, S, W, STEPS, STARTER_TILES, SIZE, _Deck

HUB = "space-platform-hub"
BELT, UNDER, ARM, PIPE, PIPE_UNDER = "transport-belt", "underground-belt", "fast-inserter", "pipe", "pipe-to-ground"
SLOW_ARM = "inserter"
MAGAZINE = "firearm-magazine"
CHUNKS = {"iron": "metallic-asteroid-chunk", "carbon": "carbonic-asteroid-chunk", "ice": "oxide-asteroid-chunk"}
ROUTE = ("nauvis", "fulgora")
SHIP_SIZE = {**SIZE, "gun-turret": (2, 2), "thruster": (4, 5), "chemical-plant": (3, 3), "cargo-bay": (4, 4)}
BULK = "bulk-inserter"  # 4.8 a second without any research, twice a fast arm
SAVE_POWER = {"efficiency-module-2": 2}  # in every machine with two slots: a fifth of the power, so far fewer panels

WIDTH = 26
HUB_SLOTS, BAY_SLOTS = 59, 20
BAYS = (0, 2, 4, 6, 8)
# What the panels have to give over the darkest planet of the route. The machines draw up to 1.6 MW (measured), the
# inserters a third of it; 21 panels over Fulgora give 1.5 MW, and in flight the light is better
POWER_KW = 21 * 72.0
STACKS = {"iron-ore": 50, "carbon": 50, "iron-plate": 100, "firearm-magazine": 100}
PANEL_KW = {"nauvis": 180.0, "vulcanus": 360.0, "gleba": 120.0, "fulgora": 72.0}

# The hub keeps less than this of each, and the ship leaves when it has this much
# Ore is stocked high: metallic chunks are plenty in flight and scarce over some planets (Gleba), so what the ship
# crushes on the way has to last through the wait
LIMITS = {"iron-ore": 1500, "carbon": 200, "iron-plate": 600, MAGAZINE: 700}
# Magazines and carbon only stay in the hub once the belts that carry them on are full, so these numbers mean
# "everything on board is stocked". Iron ore is not waited for: the furnaces take it as fast as it comes, and on the way
# the collectors bring far more of it than the ship uses.
LEAVES_WITH = {MAGAZINE: 500, "carbon": 100}
ORE_SPARE = 100  # the furnaces wait while the hub holds less ore than this

# Kilograms of one item, as the game weighs them (a rocket takes 1000)
WEIGHTS = {
    "space-platform-foundation": 20.0, "asteroid-collector": 100.0, "crusher": 100.0, "electric-furnace": 20.0,
    "assembling-machine-2": 20.0, "chemical-plant": 100.0, "solar-panel": 20.0, "thruster": 200.0, "gun-turret": 20.0,
    "transport-belt": 10.0, "underground-belt": 20.0, "fast-inserter": 20.0, "inserter": 20.0, "bulk-inserter": 20.0, "cargo-bay": 100.0, "pipe": 5.0, "pipe-to-ground": 20.0,
    "efficiency-module": 20.0, "efficiency-module-2": 20.0,
}

# What the plan says the ship makes, a second
PLAN = {
    "magazines": 8 * 2.0 / 3.2 / 4,  # eight furnaces, four plates a magazine
    "thruster-fuel": 2 * 75 / 2.0,
    "thruster-oxidizer": 2 * 75 / 2.0,
}


class _Ship(_Deck):
    sizes = SHIP_SIZE

    def belt(self, *corners: tuple[int, int], end: Direction21 | None = None) -> None:
        """A belt through these tiles; the last piece goes `end`, or on the way it came."""
        tiles: list[tuple[int, int]] = [corners[0]]
        for (ax, ay), (bx, by) in zip(corners, corners[1:]):
            x, y = ax, ay
            while (x, y) != (bx, by):
                x, y = x + (bx > x) - (bx < x), y + (by > y) - (by < y)
                tiles.append((x, y))
        way = E
        for here, then in zip(tiles, tiles[1:] + [None]):
            if then is not None:
                way = E if then[0] > here[0] else W if then[0] < here[0] else S if then[1] > here[1] else N
            self.put(BELT, *here, end if then is None and end is not None else way, "in_belt")

    def hop(self, a: tuple[int, int], b: tuple[int, int]) -> None:
        """A belt under the ground from `a` to `b`."""
        way = E if b[0] > a[0] else W if b[0] < a[0] else S if b[1] > a[1] else N
        self.put(UNDER, *a, way, "in_belt", io_type="input")
        self.put(UNDER, *b, way, "in_belt", io_type="output")

    def fill_arm(self, x: int, y: int, takes_from: Direction21, item: str, name: str = ARM) -> None:
        """An arm that puts into the hub; it works only while the hub holds less of `item` than its limit."""
        self.put(name, x, y, takes_from, "inserter", filters=[item], condition={"hub": item, "below": LIMITS[item]})

    def take_arm(self, x: int, y: int, takes_from: Direction21, item: str, only_under: str | None = None, name: str = ARM) -> None:
        """An arm that takes from the hub. It must name what it takes: without that it carries the player's spare turrets
        and pipes onto the belts (measured). With `only_under`, it works while the hub holds less than that limit."""
        more: dict[str, Any] = {"condition": {"hub": only_under, "below": LIMITS[only_under]}} if only_under else {}
        self.put(name, x, y, takes_from, "inserter", filters=[item], **more)

    def pipes(self, *tiles: tuple[int, int]) -> None:
        for x, y in tiles:
            self.put(PIPE, x, y, role="pipe")


@dataclass
class Ship:
    variant: BlueprintVariant
    counts: dict[str, int]
    tiles: list[tuple[int, int]]  # foundation
    cargo_bays: int = 0
    route: tuple[str, ...] = ROUTE

    @property
    def free_slots(self) -> int:
        """Hub slots the ship itself never takes: all of them less its stock at its fullest.

        An arm may overshoot its limit by a hand or two, and the starter pack leaves ten spare foundation behind. Cargo
        beyond this number can leave the ship without room for its own ore and magazines.
        """
        stock = sum(math.ceil((limit + 4) / STACKS[item]) for item, limit in LIMITS.items())
        return HUB_SLOTS + BAY_SLOTS * self.cargo_bays - stock - 1

    @property
    def config(self) -> StudioConfig:
        return StudioConfig(target_recipe=MAGAZINE, target_items_per_sec=PLAN["magazines"], tile_mode=TileMode.NONE)

    @property
    def tons(self) -> float:
        return 40 + 0.2 * len(self.tiles)

    def materials(self) -> dict[str, int]:
        """What goes up by rocket besides the starter pack: all that stands on it, the modules, the foundation."""
        out = {name: n for name, n in self.counts.items() if name != HUB}
        for e in self.variant.entities:
            for module, n in e.modules.items():
                out[module] = out.get(module, 0) + n
        out["space-platform-foundation"] = len(self.tiles) - STARTER_TILES
        return dict(sorted(out.items(), key=lambda kv: (-kv[1], kv[0])))

    def rockets(self) -> int:
        """Rocket launches if every item travels in its own rocket, plus one for the starter pack."""
        return 1 + sum(math.ceil(n * WEIGHTS[name] / 1000) for name, n in self.materials().items())

    def summary(self) -> dict[str, Any]:
        v = self.variant
        return {
            "width": v.tile_width, "height": v.tile_height, "foundation": len(self.tiles), "tons": round(self.tons),
            "counts": self.counts, "materials": self.materials(), "rockets": self.rockets(), "plan": PLAN,
            "leaves_with": LEAVES_WITH, "hub_keeps_under": LIMITS,
            "cargo_bays": self.cargo_bays, "slots": HUB_SLOTS + BAY_SLOTS * self.cargo_bays, "free_slots": self.free_slots, "route": list(self.route),
        }


def _bow(g: _Ship, at: _Places) -> None:
    for x in (4, 11, 18):  # collectors: their front row and three more before it stay empty
        g.put("asteroid-collector", x, 0, N)
        g.arm(x + 1, 3, N)
    for x in (7, 9, 14, 16, 21):
        g.put("gun-turret", x, 0)
        g.arm(x, 2, S)
    for x, arm_x, takes in ((0, 2, E), (24, 23, W)):  # the corner guns are fed from the side, where the belt turns
        g.put("gun-turret", x, 2)
        g.arm(arm_x, 3, takes)
    for x, arm_x, takes in ((0, 2, E), (24, 23, W)):  # side guns: a row behind the bow and more further back
        for y in at.side_guns:
            g.put("gun-turret", x, y)
            g.arm(arm_x, y, takes)
    g.put("asteroid-collector", 0, 9, W)
    g.arm(3, 10, W)
    g.put("asteroid-collector", 23, 9, E)
    g.arm(22, 10, E)
    g.put("asteroid-collector", 0, at.low_net, W)  # a second one low on the west side: metallic chunks run short
    g.arm(3, at.low_net + 1, W)


def _chunks(g: _Ship, at: _Places) -> None:
    """One line: the east collector and the others' catch run west past the crushers and off the west edge."""
    g.belt((21, 10), (21, 6), (7, 6))
    g.hop((6, 6), (2, 6))
    g.belt((1, 6), end=W)
    g.arm(0, 6, E)  # what no crusher took goes overboard
    g.belt((4, 10), (4, 4), (16, 4), (16, 5))  # the west collector and the bow ones join from above
    g.belt((19, 4), (17, 4), end=W)  # the eastmost bow collector
    g.belt((4, at.low_net + 1), (4, 21), end=N)  # the lower west collector, under the two ammunition belts
    g.hop((4, 20), (4, 17))
    g.belt((4, 16), (4, 11), end=N)
    for x, what, recipe in ((15, "ice", "oxide"), (13, "iron", "metallic"), (11, "iron", "metallic"), (9, "carbon", "carbonic")):
        g.put("crusher", x, 8, recipe=f"{recipe}-asteroid-crushing", modules=dict(SAVE_POWER))
        g.arm(x, 7, N, only=CHUNKS[what])
        g.arm(x + 1, 7, S, only=CHUNKS[what])  # the chunk a crusher gives back goes on the line again
        if what == "ice":  # straight into the melter beside it: the hub need not hold ice
            g.arm(17, 9, W, only="ice")
        else:
            if what == "iron":  # two bulk arms take all a metallic crusher makes: what the flight brings is the stock
                g.fill_arm(x, 11, N, "iron-ore", name=BULK)
                g.fill_arm(x + 1, 11, N, "iron-ore", name=BULK)
            else:
                g.fill_arm(x, 11, N, what)
    g.put("chemical-plant", 18, 8, recipe="ice-melting", modules={"efficiency-module": 3})


def _middle(g: _Ship, at: _Places) -> None:
    f = at.furnaces
    g.put(HUB, 9, 12, role="hub")
    for k in range(at.cargo_bays):  # two across under the hub, then the next two under those
        g.put("cargo-bay", 9 + 4 * (k % 2), 20 + 4 * (k // 2))
    for y in (12, 15):  # the assemblers: two arms in, or the furnaces wait, and one out
        g.put("assembling-machine-2", 5, y, recipe=MAGAZINE, modules=dict(SAVE_POWER))
        g.take_arm(8, y, E, "iron-plate", only_under=MAGAZINE)
        g.take_arm(8, y + 1, E, "iron-plate", only_under=MAGAZINE)
        g.put(ARM, 8, y + 2, W, "inserter")  # magazines into the hub
    for x in (6, 9, 12, 15):
        for y, out_y, out_way, in_y, in_way in ((f + 2, f + 1, S, f + 5, S), (f + 8, f + 11, N, f + 7, N)):
            g.put("electric-furnace", x, y, modules=dict(SAVE_POWER))
            g.arm(x + 1, out_y, out_way, SLOW_ARM)  # a furnace needs 0.6 a second, and the slow arm spares power
            # only while the hub has ore to spare: the belt goes on to the oxidizer plants, and they come first
            g.put(SLOW_ARM, x + 1, in_y, in_way, "inserter", condition={"hub": "iron-ore", "above": ORE_SPARE})
    # ore out of the hub to the furnaces and on to the oxidizer plants
    for y in (14, 15, 16, 17):
        g.take_arm(17, y, W, "iron-ore")
    g.belt((18, 14), (18, 17), (19, 17), (19, f + 6), (5, f + 6), (5, f + 13), (8, f + 13), (8, f + 16))
    # plates back into the hub from both rows of furnaces
    g.belt((6, f), (18, f), (18, 19))
    g.belt((18, 18), end=W)
    for y in (18, 19):
        g.fill_arm(17, y, E, "iron-plate")
    g.belt((6, f + 12), (18, f + 12), (18, f + 8))
    g.hop((18, f + 7), (18, f + 5))
    g.belt((18, f + 4), (18, f + 1))


def _ammunition(g: _Ship, at: _Places) -> None:
    """Two belts out of the hub: one past the west, bow and east guns, one down the west side to the stern."""
    t, low = at.thruster, at.low_net
    g.take_arm(8, 18, E, MAGAZINE, name=BULK)
    g.belt((7, 18), (3, 18), (3, 12))
    g.hop((3, 11), (3, 9))
    g.belt((3, 8), (3, 3), end=E)
    g.hop((4, 3), (6, 3))
    g.belt((7, 3), (10, 3), end=E)
    g.hop((11, 3), (13, 3))
    g.belt((14, 3), (17, 3), end=E)
    g.hop((18, 3), (20, 3))
    g.belt((21, 3), (22, 3), (22, 8))
    g.hop((22, 9), (22, 11))
    g.belt((22, 12), (22, t), (19, t))
    g.take_arm(8, 19, E, MAGAZINE)
    g.belt((7, 19), (3, 19), (3, low - 1), end=S)
    g.hop((3, low), (3, low + 2))
    g.belt((3, low + 3), (3, t), (7, t))
    for x in (6, 19):  # rear guns
        g.put("gun-turret", x, t + 2)
        g.arm(x + (1 if x == 6 else 0), t + 1, N)


def _stern(g: _Ship, at: _Places) -> None:
    """The chemical plants and the thruster: carbon comes from the hub, ore from the furnaces' belt, water from the bow."""
    f, t = at.furnaces, at.thruster
    w, p, h = f + 14, f + 15, f + 18  # water row, plants, fluid rows
    g.take_arm(17, 13, W, "carbon")
    g.belt((18, 13), (21, 13), (21, f + 11), (19, f + 11), (19, f + 13), (17, f + 13), (17, f + 16))
    for x, recipe in ((4, "thruster-oxidizer"), (10, "thruster-oxidizer"), (13, "thruster-fuel"), (19, "thruster-fuel")):
        g.put("chemical-plant", x, p, recipe=recipe, modules={"efficiency-module": 3})
    g.arm(7, p + 1, E)
    g.arm(9, p + 1, W)
    g.arm(16, p + 1, E)
    g.arm(18, p + 1, W)
    # water: from the melter at the bow down the east side, then along to the four inlets
    g.pipes((18, 11), (19, 11), (20, 11), *((20, y) for y in range(15, f + 10)), (20, f + 13), (20, w), (19, w))
    g.tunnel((20, 12), (20, 14), "water")
    g.tunnel((20, f + 10), (20, f + 12), "water")
    g.pipes(*((x, w) for x in range(4, 7)), *((x, w) for x in range(10, 16)))
    g.tunnel((7, w), (9, w), "water")
    g.tunnel((16, w), (18, w), "water")
    g.pipes(*((x, h) for x in range(4, 11)), (9, t), (9, t + 1), (9, t + 2), (10, t + 2))  # oxidizer
    g.pipes(*((x, h) for x in range(13, 20)), (16, t), (16, t + 1), (16, t + 2), (15, t + 2))  # fuel
    g.put("thruster", 11, t)


def _panels(g: _Ship, at: _Places, count: int) -> None:
    """The panels where they cost the least new foundation: first what a row already covers, then the sides."""
    for _ in range(count):
        floor = _floor(g.things, _void(g.things))
        void = _void(g.things)
        best: tuple[int, int, int, int] | None = None
        for x in range(0, WIDTH - 2):
            for y in range(3, at.thruster + 9):
                cells = [(x + i, y + j) for i in range(3) for j in range(3)]
                if any(c in g.at or c in void for c in cells):
                    continue
                score = (sum(c not in floor for c in cells), min(x, WIDTH - 3 - x), y, x)
                if best is None or score < best:
                    best = score
        if best is None:
            raise AssertionError("no room for a panel")
        g.put("solar-panel", best[3], best[2])


def _void(things: list[PlacedEntity]) -> set[tuple[int, int]]:
    """Where no foundation may lie: before the collectors, behind the thruster, where the last arm throws."""
    out = {(-1, 6)}
    for e in things:
        if e.name == "asteroid-collector":
            if e.direction == N:
                out |= {(x, y) for x in range(e.x, e.x2) for y in range(e.y - 3, e.y + 1)}
            elif e.direction == W:
                out |= {(x, y) for x in range(e.x - 3, e.x + 1) for y in range(e.y, e.y2)}
            else:
                out |= {(x, y) for x in range(e.x2 - 1, e.x2 + 3) for y in range(e.y, e.y2)}
        elif e.name == "thruster":
            out |= {(x, y) for x in range(e.x, e.x2) for y in range(e.y2, e.y2 + 88)}
    return out


def _floor(things: list[PlacedEntity], void: set[tuple[int, int]]) -> set[tuple[int, int]]:
    """Every row of the ship filled from its first used tile to its last, so there is no hole in it."""
    used = {(x, y) for e in things for x in range(e.x, e.x2) for y in range(e.y, e.y2)} - void
    floor: set[tuple[int, int]] = set()
    for y in {y for _, y in used}:
        xs = [x for x, j in used if j == y]
        floor |= {(x, y) for x in range(min(xs), max(xs) + 1)} - void
    return floor


def joined(floor: set[tuple[int, int]]) -> bool:
    seen = {next(iter(floor))}
    todo = list(seen)
    for c in todo:
        for a, b in STEPS:
            n = (c[0] + a, c[1] + b)
            if n in floor and n not in seen:
                seen.add(n)
                todo.append(n)
    return len(seen) == len(floor)


@dataclass(frozen=True)
class _Places:
    """The rows that move with the number of cargo bays."""

    cargo_bays: int

    @property
    def furnaces(self) -> int:  # the upper plate belt
        return 20 + 4 * math.ceil(self.cargo_bays / 2)

    @property
    def thruster(self) -> int:
        return self.furnaces + 19

    @property
    def low_net(self) -> int:
        return self.furnaces + 5

    @property
    def side_guns(self) -> list[int]:
        """A row behind the bow, one at each end of the furnaces, and one every twelve rows of the cargo section."""
        f = self.furnaces
        return [7, *range(20, f - 8, 12), f, f + 12]


# Planets with a straight way between them. Vulcanus-Fulgora has none: the ship flew two legs without a stop, shot 800 to
# 1190 magazines instead of about 450 and its hub ran out of them (3 ships, 33 flights, nothing lost by luck)
NEIGHBOURS = {frozenset(p) for p in (("nauvis", "vulcanus"), ("nauvis", "gleba"), ("nauvis", "fulgora"), ("vulcanus", "gleba"), ("gleba", "fulgora"))}


def build_ship(cargo_bays: int = 0, route: tuple[str, ...] = ROUTE) -> Ship:
    if cargo_bays not in BAYS:
        raise ValueError(f"cargo bays: {', '.join(map(str, BAYS))}, not {cargo_bays}")
    if not set(route) <= set(PANEL_KW) or len(set(route)) < 2:
        raise ValueError(f"a route goes between two or more of {', '.join(PANEL_KW)}")
    if any(a != b and frozenset((a, b)) not in NEIGHBOURS for a, b in zip(route, (*route[1:], route[0]))):
        raise ValueError(f"{'-'.join(route)}: there is no straight way between two of its stops")
    at = _Places(cargo_bays)
    g = _Ship()
    for part in (_bow, _chunks, _middle, _ammunition, _stern):
        part(g, at)
    _panels(g, at, math.ceil(POWER_KW / min(PANEL_KW[place] for place in route)))
    void = _void(g.things)
    floor = _floor(g.things, void)
    counts: dict[str, int] = {}
    for e in g.things:
        counts[e.name] = counts.get(e.name, 0) + 1
    width = max(e.x2 for e in g.things)
    height = max(e.y2 for e in g.things)
    variant = BlueprintVariant(
        variant_id=f"ship-inner-{cargo_bays}", path_name="cargo ship", path_tagline="", strategy_tag="ship|inner|none", entities=g.things,
        tile_width=width, tile_height=height, occupied_tiles=len(g.at), items_per_sec=PLAN["magazines"],
        power_mw=round(counts["solar-panel"] * min(PANEL_KW[place] for place in route) / 1000, 3), beacons_avg=0.0,
        max_belt_load_pct=0.0, raw_inputs_per_sec={},
    )
    return Ship(variant, counts, sorted(floor), cargo_bays, route)


ROUTE = ("nauvis", "fulgora")


def _with_schedule(text: str, route: tuple[str, ...]) -> str:
    """The string with the schedule in it, written the way the game itself exports a platform (checked in the game)."""
    whole = json.loads(zlib.decompress(base64.b64decode(text[1:])))
    bp = whole["blueprint"]
    hub = next(e["entity_number"] for e in bp["entities"] if e["name"] == HUB)
    conditions = [{"type": "item_count", "compare_type": "and", "condition": {"first_signal": {"name": item}, "constant": n, "comparator": "≥"}}
                  for item, n in LEAVES_WITH.items()]
    records = [{"station": place, "wait_conditions": conditions} for place in route]
    bp["schedules"] = [{"locomotives": [hub], "schedule": {"records": records}}]
    return text[0] + base64.b64encode(zlib.compress(json.dumps(whole, separators=(",", ":")).encode(), 9)).decode()


WIRE_REACH = 9.0
# Things a red wire can hang on; belts carry it on where the next arm is too far
_WIRED = {HUB, BELT, ARM, BULK, SLOW_ARM}


def _wire_path(wired: list[Any], to: Any, everything: Any) -> list[tuple[Any, Any]]:
    """The fewest new pieces of wire from what already hangs on it to `to`, over other things if it is far."""
    def near(a: Any, b: Any) -> bool:
        return math.dist((a.position.x, a.position.y), (b.position.x, b.position.y)) <= WIRE_REACH - 1

    came: dict[int, Any] = {id(e): None for e in wired}
    todo = list(wired)
    rest = [e for e in everything if e.name in _WIRED and id(e) not in came]
    for here in todo:
        if here is to:
            break
        for other in [e for e in rest if near(here, e)]:
            rest.remove(other)
            came[id(other)] = here
            todo.append(other)
    if id(to) not in came:
        raise AssertionError("no way for the wire")
    path: list[tuple[Any, Any]] = []
    while came[id(to)] is not None:
        path.append((came[id(to)], to))
        to = came[id(to)]
    return path[::-1]


def blueprint_of(ship: Ship) -> str:
    """The string to paste on a new platform; the hub's middle is at point 0, 0, so it falls onto the hub by itself.

    Arms with a limit are wired to the hub with a red wire and read its contents. The schedule comes with it: at each
    planet of the ship's route the ship waits until it is stocked; the player changes the planets, not the conditions.
    """
    from draftsman.signatures import Condition, SignalID

    from bp_studio import __version__
    from bp_studio.exporter import to_draftsman_blueprint

    hub = next(e for e in ship.variant.entities if e.name == HUB)
    dx, dy = -(hub.x + 4), -(hub.y + 4)
    moved = [e.model_copy(update={"x": e.x + dx, "y": e.y + dy, "condition": None}) for e in ship.variant.entities]
    lines = [
        f"Blueprint Studio {__version__} (Vanilla Factorio 2.1 + Space Age)",
        f"Cargo ship for the inner routes, {ship.variant.tile_width}x{ship.variant.tile_height}, {round(ship.tons)} t",
        "Paste it on a new platform: it finds the hub by itself. It needs 5 levels of physical damage and of shooting speed.",
        "The schedule comes along: it waits at each stop until the hub holds " + ", ".join(f"{n} {k}" for k, n in LEAVES_WITH.items()) + ".",
    ]
    bp = to_draftsman_blueprint(ship.variant.model_copy(update={"entities": moved}), ship.config, "\n".join(lines))
    bp.label = f"Cargo ship, inner routes [{ship.variant.tile_width}x{ship.variant.tile_height}]"
    at = {(e.tile_position.x, e.tile_position.y): e for e in bp.entities}
    hub_there = at[hub.x + dx, hub.y + dy]
    hub_there.read_contents = True
    wired = [hub_there]
    for e in sorted((e for e in ship.variant.entities if e.condition), key=lambda e: math.dist((e.x, e.y), (hub.x + 4, hub.y + 4))):
        arm = at[e.x + dx, e.y + dy]
        arm.circuit_enabled = True
        side = ">" if "above" in e.condition else "<"
        limit = e.condition.get("above", e.condition.get("below"))
        arm.circuit_condition = Condition(first_signal=SignalID(name=e.condition["hub"], type="item"), comparator=side, constant=limit)
        for a, b in _wire_path(wired, arm, bp.entities):
            bp.add_circuit_connection("red", a, b)
            wired.append(b)
    for x, y in ship.tiles:
        bp.tiles.append("space-platform-foundation", position=(x + dx, y + dy))
    return _with_schedule(bp.to_string(), ship.route)
