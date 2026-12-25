"""Packs solar panels and accumulators into the 18 x 18 tiles a substation powers (`power_plants.SOLAR_TILE`)."""

from __future__ import annotations

import sys

from ortools.sat.python import cp_model

SIDE = 18


def pack(panels: int, accumulators: int, roboport: bool, seconds: float = 100.0) -> dict[str, list[tuple[int, int]]] | None:
    m = cp_model.CpModel()
    use: dict[tuple[int, int], list[cp_model.IntVar]] = {(x, y): [] for x in range(SIDE) for y in range(SIDE)}
    spots: dict[str, dict[tuple[int, int], cp_model.IntVar]] = {}
    for name, size, count in (("solar-panel", 3, panels), ("accumulator", 2, accumulators), ("roboport", 4, int(roboport))):
        spots[name] = {(x, y): m.new_bool_var(f"{name}{x},{y}") for x in range(SIDE - size + 1) for y in range(SIDE - size + 1)}
        for (x, y), v in spots[name].items():
            for i in range(size):
                for j in range(size):
                    use[x + i, y + j].append(v)
        m.add(sum(spots[name].values()) == count)
    for t, vs in use.items():
        m.add(sum(vs) <= (0 if t[0] in (8, 9) and t[1] in (8, 9) else 1))
    s = cp_model.CpSolver()
    s.parameters.max_time_in_seconds, s.parameters.num_workers = seconds, 8
    if s.solve(m) not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return None
    return {"substation": [(8, 8)], **{n: [t for t, v in vs.items() if s.value(v)] for n, vs in spots.items() if any(s.value(v) for v in vs.values())}}


if __name__ == "__main__":
    for with_port, (p, a) in ((False, (25, 21)), (True, (24, 20))):
        print(f"    {with_port}: {pack(p, a, with_port)},", flush=True)
    sys.exit()
