"""Pumps wired to a tank, for the simulator: the one of `liquefaction.py`, which lets out only what the tank holds above a
level, and the fluid poured into that tank once.

Measured in Factorio 2.1 (coal liquefaction, 1, 5 and 21 refineries): the same rates as the game without a fill, with a
full one and on both sides of the least one that starts the loop, 25 heavy oil for every refinery. A level of 26,000,
more than one tank holds, is never reached in the game although the whole pipeline holds more, so what the wire reads
is not the pipeline: levels of a tank and above are left to the game.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from bp_studio.catalog import PUMP_PER_SEC, QUALITY_MULT
from bp_studio.models import PlacedEntity

TANK = 25_000  # a storage tank of normal quality
AS_A_PIPE = 108  # what `pipe_nets` counts for a tank when nothing reads its level


class Gates(ValueError):
    pass


def gates_of(entities: list[PlacedEntity], nets: list[dict[str, Any]], behind: list[tuple[PlacedEntity, int, int]],
             tank_net: Callable[[PlacedEntity], int]) -> list[dict[str, Any]]:
    """`behind`: (pump, the network behind it, the one in front). Gives every tank that is read its real size and what
    was poured in, and returns one gate for every pump. Raises `Gates` for any other use of a wire."""
    tanks = {(e.x, e.y): e for e in entities if e.name == "storage-tank"}
    out, read = [], set()
    for pump, a, b in behind:
        c = pump.condition
        tank = tanks.get((pump.x + c["tank"][0], pump.y + c["tank"][1]))
        if tank is None or tank_net(tank) != a or a == b or not nets[b]["sink"] or c["above"] >= TANK or (tank.x, tank.y) in read:
            raise Gates("a pump that waits for a wire")
        read.add((tank.x, tank.y))
        nets[a]["volume"] += int(TANK * QUALITY_MULT[tank.quality]) - AS_A_PIPE
        nets[a]["start"] = tank.start.get(c["fluid"], 0)
        out.append({"from": a, "to": b, "above": c["above"], "rate": PUMP_PER_SEC * QUALITY_MULT[pump.quality] / 60.0})
    if any(e.start and xy not in read for xy, e in tanks.items()):
        raise Gates("fluid poured into a tank nobody reads")
    return out
