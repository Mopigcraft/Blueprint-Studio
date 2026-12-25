"""Follow the items of a built mall lane by lane, without the game: which machines never get all they take.

Items start on the lanes that come in from the west and in the requester chests; belts, tunnels, splitters and inserters
carry them on; a machine that got everything gives its product. Fluids are left out."""

from __future__ import annotations

from collections import defaultdict
import math
from typing import Any

from bp_studio.catalog import MACHINES, RECIPES
from bp_studio.rivals import blueprints, decode

STEP = {0: (0, -1), 4: (1, 0), 8: (0, 1), 12: (-1, 0)}


def starving(built: dict[str, Any]) -> list[tuple[str, list[str]]]:
    """(recipe, what never reaches it) for every machine of `mall.build(...)` that can never work."""
    bp = next(b for _p, b in blueprints(decode(built["whole"])))
    ents = bp["entities"]
    tiles: dict[int, list[tuple[int, int]]] = {}
    at: dict[tuple[int, int], dict[str, Any]] = {}
    for e in ents:
        name, d = e["name"], e.get("direction", 0)
        w, h = (3, 3) if name in MACHINES else ((1, 2) if d in (4, 12) else (2, 1)) if "splitter" in name else (1, 1)
        x0 = math.floor(e["position"]["x"] - w / 2 + 1e-6)
        y0 = math.floor(e["position"]["y"] - h / 2 + 1e-6)
        tiles[e["entity_number"]] = [(x0 + i, y0 + j) for i in range(w) for j in range(h)]
        for t in tiles[e["entity_number"]]:
            at[t] = e

    def belt(t: tuple[int, int]) -> dict[str, Any] | None:
        e = at.get(t)
        return e if e and ("transport-belt" in e["name"] or "underground-belt" in e["name"] or "splitter" in e["name"]) else None

    exits: dict[tuple[int, int], tuple[int, int]] = {}  # tunnel entrance -> its exit
    for e in ents:
        if "underground-belt" in e["name"] and e.get("type") == "input":
            x, y = tiles[e["entity_number"]][0]
            d = e.get("direction", 0)
            for k in range(1, 12):
                o = at.get((x + STEP[d][0] * k, y + STEP[d][1] * k))
                if o and o["name"] == e["name"] and o.get("type") == "output" and o.get("direction", 0) == d:
                    exits[(x, y)] = tiles[o["entity_number"]][0]
                    break

    def enter(t: tuple[int, int], d: int, lane: int) -> list[tuple[tuple[int, int], int]]:
        """Items that leave a belt going `d` on `lane` for tile t: the lanes of t they land on. Lane 0 is the left one."""
        e = belt(t)
        if e is None:
            return []
        td = e.get("direction", 0)
        if td == d:
            return [(t, lane)]
        if (td - d) % 8 == 0 or "splitter" in e["name"]:
            return []
        behind = [s for s, (dx, dy) in STEP.items() if (f := belt((t[0] - dx, t[1] - dy))) and f.get("direction", 0) == s
                  and f.get("type") != "input"]
        if "underground-belt" not in e["name"] and len(behind) == 1:
            return [(t, lane)]  # a corner
        return [(t, 0 if (d - td) % 16 == 4 else 1)]  # side loading: the near lane

    def onward(t: tuple[int, int], lane: int) -> list[tuple[tuple[int, int], int]]:
        e = at[t]
        d = e.get("direction", 0)
        dx, dy = STEP[d]
        if "underground-belt" in e["name"] and e.get("type") == "input":
            return [(exits[t], lane)] if t in exits else []
        outs = tiles[e["entity_number"]] if "splitter" in e["name"] else [t]
        return [s for u in outs for s in enter((u[0] + dx, u[1] + dy), d, lane)]

    on: defaultdict[tuple[tuple[int, int], int], set[str]] = defaultdict(set)  # (tile, lane) -> items
    holds: defaultdict[int, set[str]] = defaultdict(set)  # chest or machine -> items in it
    ran: set[int] = set()
    for key, lanes in {**built.get("quiet", {}), **built["entries"]}.items():
        x, y = map(int, key.split(","))
        for lane, item in enumerate(lanes):
            if item:
                on[((x, y), lane)].add(item)
    for e in ents:
        for section in (e.get("request_filters") or {}).get("sections", []):
            holds[e["entity_number"]].update(f["name"] for f in section["filters"])

    changed = True

    def add(where: set[str], items: set[str]) -> None:
        nonlocal changed
        if not items <= where:
            where |= items
            changed = True

    while changed:
        changed = False
        for (t, lane), items in list(on.items()):
            for nt, nl in onward(t, lane):
                add(on[(nt, nl)], items)
        for e in ents:
            num = e["entity_number"]
            if e["name"] in MACHINES:
                if all(n in holds[num] for n, _a, k in RECIPES[e["recipe"]].ingredients if k != "fluid"):
                    ran.add(num)
                continue
            if "inserter" not in e["name"]:
                continue
            d = e.get("direction", 0)  # towards where it picks up
            reach = 2 if "long" in e["name"] else 1
            x, y = tiles[num][0]
            take = (x + STEP[d][0] * reach, y + STEP[d][1] * reach)
            give = (x - STEP[d][0] * reach, y - STEP[d][1] * reach)
            src, dst = at.get(take), at.get(give)
            if src is None or dst is None:
                continue
            if belt(take):
                have = on[(take, 0)] | on[(take, 1)]
            elif src["name"] in MACHINES:
                have = {n for n, *_ in RECIPES[src["recipe"]].results} if src["entity_number"] in ran else set()
            else:
                have = holds[src["entity_number"]]
            if not have:
                continue
            if belt(give):  # it fills the far lane
                add(on[(give, 1 if (d - dst.get("direction", 0)) % 16 == 12 else 0)], set(have))
            elif dst["name"] in MACHINES:
                add(holds[dst["entity_number"]], have & {n for n, *_ in RECIPES[dst["recipe"]].ingredients})
            else:
                add(holds[dst["entity_number"]], set(have))

    return [(e["recipe"], sorted(n for n, _a, k in RECIPES[e["recipe"]].ingredients if k != "fluid" and n not in holds[e["entity_number"]]))
            for e in ents if e["name"] in MACHINES and e["entity_number"] not in ran]
