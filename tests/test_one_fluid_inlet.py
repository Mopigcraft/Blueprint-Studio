"""Every blueprint takes each fluid at one place, and everything that needs it hangs on that place.

The one exception: none. Where a plant has several halves or blocks (nuclear, heating towers, steam) or a mall has several
stations of one fluid, pipes inside the blueprint join them.
"""

from __future__ import annotations

from collections import Counter

import pytest

from bp_studio.egg_farm import EGG
from bp_studio.mall import MallProduct, MallRequest, build
from bp_studio.mall_stations import planet_of
from bp_studio.models import PlacedEntity, StudioConfig
from bp_studio.module_search import whole_patterns
from bp_studio.power_plants import PowerPlant, build_plant
from bp_studio.rivals import decode

STEP = {0: (0, -1), 4: (1, 0), 8: (0, 1), 12: (-1, 0)}
THROUGH = ("boiler", "heat-exchanger")  # water runs through them to the next one
TUNNEL = 10  # how far a pipe-to-ground reaches


def _segments(tiles: dict[tuple[int, int], tuple[str, int, object]]) -> list[set[tuple[int, int]]]:
    """Tiles that share their fluid. `tiles`: tile -> (kind, open side, thing): "pipe" joins all round, "under" its open side
    and the other end of its tunnel, "machine" all round and its own tiles; a pump is in neither, so it splits."""
    links: dict[tuple[int, int], set[tuple[int, int]]] = {t: set() for t in tiles}

    def open_to(t: tuple[int, int], u: tuple[int, int]) -> bool:
        kind, way, _ = tiles[t]
        return kind != "under" or (u[0] - t[0], u[1] - t[1]) == STEP[way]

    for t, (kind, way, thing) in tiles.items():
        for dx, dy in STEP.values():
            u = (t[0] + dx, t[1] + dy)
            if u in tiles and (tiles[u][2] is thing or open_to(t, u) and open_to(u, t)):
                links[t].add(u)
        if kind == "under":
            dx, dy = STEP[way]
            for k in range(1, TUNNEL + 1):
                u = (t[0] - k * dx, t[1] - k * dy)
                if u in tiles and tiles[u][0] == "under" and tiles[u][1] in (way, (way + 8) % 16):
                    if tiles[u][1] == (way + 8) % 16:
                        links[t].add(u)
                        links[u].add(t)
                    break
    left, out = set(tiles), []
    while left:
        group, row = set(), [left.pop()]
        while row:
            t = row.pop()
            group.add(t)
            for u in links[t] & left:
                left.remove(u)
                row.append(u)
        out.append(group)
    return out


def _water_tiles(things: list[PlacedEntity]) -> dict[tuple[int, int], tuple[str, int, object]]:
    out = {}
    for e in things:
        if e.name in THROUGH or e.name in ("pipe", "pipe-to-ground") and e.fluid_name == "water":
            kind = "machine" if e.name in THROUGH else "under" if e.name == "pipe-to-ground" else "pipe"
            out |= {(x, y): (kind, int(e.direction.value), e) for x in range(e.x, e.x2) for y in range(e.y, e.y2)}
    return out


def _fluid_ins(p: PowerPlant) -> Counter[str]:
    return Counter(q["name"] for q in p.ports if q["way"] == "in" and q["kind"] == "fluid")


@pytest.mark.parametrize(("kind", "mw", "fuel"), [
    *(("nuclear", mw, "coal") for mw in (40, 160, 480, 1120, 5000, 19_680, 20_000)),
    *(("heating", mw, "solid-fuel") for mw in (40, 80, 200, 500)),
    *(("steam", mw, "coal") for mw in (20, 100, 500, 560, 2000)),
    ("steam", 2000, "rocket-fuel"), ("steam", 54, "wood"),
])
def test_a_power_plant_has_one_water_inlet_that_feeds_everything(kind: str, mw: float, fuel: str) -> None:
    p = build_plant(kind, mw, fuel)  # type: ignore[arg-type]
    assert _fluid_ins(p) == {"water": 1}
    (port,) = [q for q in p.ports if q["kind"] == "fluid"]
    things = p.variant.entities
    assert [(e.x, e.y) for e in things if e.icon_type == "fluid" and e.icon_name] == [(port["x"], port["y"])]
    assert port["dx"] == -1  # on the west side, with nothing further west in its row
    assert not [e for e in things if e.y <= port["y"] < e.y2 and e.x < port["x"]]
    drinking = [e for e in things if e.name in THROUGH]
    assert port["per_sec"] == pytest.approx(sum(6.0 if e.name == "boiler" else 10.31 for e in drinking), abs=0.1)

    tiles = _water_tiles(things)
    segments = _segments(tiles)
    for seg in segments:  # further than 320 tiles the game stops the flow
        assert max(x for x, _ in seg) - min(x for x, _ in seg) < 318 and max(y for _, y in seg) - min(y for _, y in seg) < 318
    # from the inlet, through every pump the way it faces, to every machine
    of = {t: k for k, seg in enumerate(segments) for t in seg}
    pumps = [e for e in things if e.name == "pump"]
    reached = {of[port["x"], port["y"]]}
    for _ in range(len(pumps) + 1):
        for e in pumps:
            dx, dy = STEP[int(e.direction.value)]
            back, front = (e.x, e.y) if dx + dy > 0 else (e.x2 - 1, e.y2 - 1), (e.x2 - 1, e.y2 - 1) if dx + dy > 0 else (e.x, e.y)
            if of.get((back[0] - dx, back[1] - dy)) in reached:
                reached.add(of[front[0] + dx, front[1] + dy])
    assert all(of[e.x, e.y] in reached for e in drinking)
    steam = {(e.x, e.y): e for e in things if e.fluid_name == "steam" and e.name == "pipe"}
    assert not [t for t, (kind_, _, _) in tiles.items() if kind_ == "pipe" and any((t[0] + dx, t[1] + dy) in steam for dx, dy in STEP.values())]


STATIONS = ["concrete", "refined-concrete", "teslagun", "tesla-turret", "tesla-ammo", "railgun", "railgun-turret", "foundation", "ice-platform",
            "flamethrower-ammo", "turbo-transport-belt", "turbo-underground-belt", "turbo-splitter", "big-mining-drill", "lightning-collector"]


@pytest.mark.parametrize("names", [STATIONS, ["concrete", "refined-concrete"], ["turbo-transport-belt", "turbo-splitter", "express-transport-belt"],
                                   ["express-transport-belt", "express-splitter", "concrete", "refined-concrete", "inserter"]])
def test_a_mall_takes_every_fluid_once_on_every_page(names: list[str]) -> None:
    out = build(MallRequest(products=[MallProduct(recipe=n) for n in names], search_sec=0.0))
    assert out["ok"]
    inlets = out["fluids"]
    groups = Counter((planet_of(f["for"]) if "for" in f else None, f["name"]) for f in inlets)
    assert set(groups.values()) == {1}, inlets  # one of each fluid on each planet: each planet is a blueprint of its own
    things = [(e, (int(e["x"]), int(e["y"]))) for e in out["entities"]]
    pipes = {t: ("under" if e["name"] == "pipe-to-ground" else "pipe", e["direction"] or 0, e) for e, t in things if e["name"] in ("pipe", "pipe-to-ground")}
    segments = _segments(pipes)
    of = {t: k for k, seg in enumerate(segments) for t in seg}
    for f in (f for f in inlets if f["edge"] in ("station", "joined")):
        port = out["segments"]  # every station it serves has its own port in the same network
        for recipe in f.get("stations") or [f["for"]]:
            (m,) = [m for s in port for m in s["machines"] if m["recipe"] == recipe]
            under = [t for t in of if of[t] == of[f["x"], f["y"]] and m["x"] <= t[0] < m["x"] + m["size"] and t[1] == m["size"]]
            assert under, (f["name"], recipe)
    used = [of[f["x"], f["y"]] for f in inlets if f["edge"] in ("station", "joined")]
    assert len(used) == len(set(used)), "two fluids in one network"
    for page in decode(out["book"])["blueprint_book"]["blueprints"]:
        ents = page["blueprint"]["entities"]
        recipes = {e.get("recipe") for e in ents}
        if len(recipes & set(names)) == 1 and recipes & set(STATIONS):  # a page of one station keeps its own port and sign
            assert sum(e["name"] == "display-panel" for e in ents) <= 1


@pytest.mark.parametrize(("recipe", "rate"), [("sulfur", 20.0), ("plastic-bar", 30.0), ("processing-unit", 2.0), ("coal-liquefaction", 60.0),
                                              ("advanced-oil-processing", 40.0), (EGG, 1.0)])
def test_a_line_in_one_piece_takes_every_fluid_once(recipe: str, rate: float) -> None:
    made = whole_patterns(StudioConfig(target_recipe=recipe, target_items_per_sec=rate, beacon_strategy="none", module_preset="none"))
    for v in made[:4]:
        ins = Counter(e.icon_name for e in v.entities if e.role == "signpost" and e.icon_type == "fluid" and e.icon_name in v.raw_inputs_per_sec)
        assert all(n == 1 for n in ins.values()), (recipe, v.path_name, ins)
