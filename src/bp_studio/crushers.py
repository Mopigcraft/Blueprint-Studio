"""A row of crushers for one kind of asteroid, for a space platform (basic crushing).

    y0   fresh chunks > v
    y1                  > > > > > > > > >     chunks: fresh on the far lane, returned on the near one
    y2                  ^    v     v          arms into the crushers
    y3-5                ^   [ ]   [ ]         crushers (2 wide, a free column between them for poles)
    y6                  ^   P C   P C         P: bulk arm, product only; C: long arm, chunks only
    y7                  ^   > > > > > >  out  the product
    y8                  ^ < < < < < < <       chunks a crusher gave back

A crusher gives the chunk back now and then. Product and chunk are parted at the crusher itself: on one shared belt a
full output would hold the chunks too, and the ring of belts could lock. The returned chunks have to be used before the
fresh ones: merged by a splitter with priority they still shared the belt lane by lane, the arms took the other lane,
and in the game every crusher stood still within minutes.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any

from bp_studio.catalog import BELTS, INSERTERS
from bp_studio.models import BlueprintVariant, Direction21, PlacedEntity
from bp_studio.poles import feed_with_poles
from bp_studio.scrap import _Site
from bp_studio.start_base import Block

NORTH, EAST, SOUTH, WEST = (Direction21(d) for d in (0, 4, 8, 12))

CRUSHER, ARM_IN, ARM_OUT, ARM_BACK = "crusher", "fast-inserter", "bulk-inserter", "long-handed-inserter"
CRUSHER_KW = 540.0
SECONDS, RETURNED = 2.0, 0.3  # one craft, and the chance of the chunk coming back (game data 2.1)
KINDS = {"metallic": ("iron-ore", 20), "carbonic": ("carbon", 10), "oxide": ("ice", 5)}  # product, and how many a craft
ARM_RATE = 5.3  # what a bulk inserter took out of one crusher in the game (5.6), with some to spare; it has the research of red and green science
SPARE = 0.85  # of a crusher: at the full number three of them gave 14.5 carbon a second instead of 15, and 13 after a full output
LIMITS = (0.5, 22.5)  # the product a second; the arms fill one lane, so at most half a turbo belt
CHUNK_BELT = "transport-belt"
PITCH = 3


class CrusherError(ValueError):
    """The wanted block cannot be built; the text is for the user."""


@dataclass
class Plan:
    kind: str
    product: str
    per_sec: float
    crushers: int
    belt: str  # of the product
    chunks_per_sec: float  # fresh ones that have to come in


def plan(kind: str, per_sec: float) -> Plan:
    if kind not in KINDS:
        raise CrusherError(f"No crushing for {kind!r}. There is: {', '.join(KINDS)}.")
    low, high = LIMITS
    if not (math.isfinite(per_sec) and low <= per_sec <= high):
        raise CrusherError(f"Crushers: from {low:g} to {high:g} per second, not {per_sec:g}")
    product, amount = KINDS[kind]
    each = min(amount / SECONDS * SPARE, ARM_RATE)
    # A lane that has to be full to the last item came short in the game (15/s on a fast belt); an express belt held its 22.5
    belt = next((name for name, b in BELTS.items() if b.items_per_sec / 2 >= per_sec * 1.05 and name != "turbo-transport-belt"), "express-transport-belt")
    chunks = per_sec / amount * (1 - RETURNED)
    return Plan(kind, product, per_sec, math.ceil(per_sec / each - 1e-9), belt, round(chunks, 4))


def build(kind: str, per_sec: float) -> Block:
    p = plan(kind, per_sec)
    chunk, recipe = f"{kind}-asteroid-chunk", f"{kind}-asteroid-crushing"
    back = _Site(CHUNK_BELT)
    out = BELTS[p.belt].belt_name
    first = 3
    last = first + PITCH * (p.crushers - 1) + 1  # the last column of the last crusher
    back.put(back.belt.belt_name, 0, 0, EAST, "in_belt")
    back.lay(1, 0, SOUTH)  # fresh chunks side-load from the north, onto the far lane of the input belt
    back.lay(1, 1, EAST, to=(last - 1, 1))
    back.lay(2, 8, WEST, to=(last, 8))
    back.lay(1, 2, NORTH, to=(1, 8))  # returned ones side-load from the south, onto the lane the arms take from first
    back.sign(0, 3, chunk, p.chunks_per_sec)
    for k in range(p.crushers):
        x = first + PITCH * k
        back.put(ARM_IN, x, 2, NORTH, "inserter")
        back.put(CRUSHER, x, 3, NORTH, "primary", 2, 3, recipe=recipe)
        back.put(ARM_OUT, x, 6, NORTH, "inserter", filters=[p.product])
        back.put(ARM_BACK, x + 1, 6, NORTH, "inserter", filters=[chunk])
    for i in range(first, last + 1):
        back.put(out, i, 7, EAST, "out_belt")
    back.sign(last, 2, p.product, p.per_sec)
    feed_with_poles(back, [e for e in back.things if e.name in (CRUSHER, ARM_IN, ARM_OUT, ARM_BACK)])
    ports: list[dict[str, Any]] = [
        {"way": "in", "name": chunk, "kind": "item", "x": 0, "y": 0, "dx": -1, "dy": 0, "per_sec": p.chunks_per_sec},
        {"way": "out", "name": p.product, "kind": "item", "x": last, "y": 7, "dx": 1, "dy": 0, "per_sec": p.per_sec},
    ]
    things = back.things
    kw = {CRUSHER: CRUSHER_KW, **{a: INSERTERS[a].power_kw for a in (ARM_IN, ARM_OUT, ARM_BACK)}}
    power = round(sum(kw.get(e.name, 0.0) for e in things) / 1000, 3)
    v = BlueprintVariant(
        variant_id=f"base-crushers-{kind}", path_name="crushers", path_tagline="", strategy_tag="platform|crushing|none", entities=things,
        tile_width=max(e.x2 for e in things), tile_height=max(e.y2 for e in things), occupied_tiles=len(back.at), items_per_sec=p.per_sec,
        power_mw=power, beacons_avg=0.0, max_belt_load_pct=round(200 * p.per_sec / BELTS[p.belt].items_per_sec, 1),
        raw_inputs_per_sec={chunk: p.chunks_per_sec},
    )
    counts: dict[str, int] = {}
    for e in things:
        counts[e.name] = counts.get(e.name, 0) + 1
    return Block(f"{kind} crushers", v, counts, ports, {p.product: p.per_sec}, power, {"crushers": p.crushers}, key="crushers", icon="iron-gear-wheel")
