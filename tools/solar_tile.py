"""Packs solar panels and accumulators around substations, for every planet (`src/bp_studio/solar_tiles.json`).

    python tools/solar_tile.py [planet ...] [--seconds 60] [--workers 14]

tile    18 x 18, what one substation powers; `port`: the same with a roboport.
block   50 x 50 around one roboport, exactly the square its logistic robots serve. The nine substations stand 17, 17 and 16
        tiles apart, so they join edge to edge with the next copy. On Fulgora lightning rods guard all of it.
Only places are searched for. The best mix of panels and accumulators follows from the light of the planet.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from ortools.sat.python import cp_model

from bp_studio.power_plants import PLANET_SUN, steady_mw

OUT = Path(__file__).resolve().parents[1] / "src" / "bp_studio" / "solar_tiles.json"
SIZE = {"solar-panel": 3, "accumulator": 2, "lightning-rod": 1}
Spots = dict[str, list[tuple[int, int]]]


def frame(shape: str, planet: str) -> tuple[int, Spots]:
    """What stands at fixed places."""
    rod = planet == "fulgora"
    if shape == "block":
        at = (8, 25, 42)  # 17, 17, and 16 to the next copy
        fixed: Spots = {"substation": [(x, y) for x in at for y in at], "roboport": [(21, 23)]}
        if rod:
            fixed["lightning-rod"] = [(x + 2, y) for x in at for y in at]
        return 50, fixed
    fixed = {"substation": [(8, 8)], **({"roboport": [(0, 0)]} if shape == "port" else {}), **({"lightning-rod": [(10, 8)]} if rod else {})}
    return 18, fixed


def pack(side: int, fixed: Spots, planet: str, seconds: float, workers: int) -> Spots:
    size = {**SIZE, "substation": 2, "roboport": 4}
    taken = {(x + i, y + j) for n, at in fixed.items() for x, y in at for i in range(size[n]) for j in range(size[n])}
    m = cp_model.CpModel()
    use: dict[tuple[int, int], list[cp_model.IntVar]] = {(x, y): [] for x in range(side) for y in range(side) if (x, y) not in taken}
    spots: dict[str, dict[tuple[int, int], cp_model.IntVar]] = {}
    for name in ("solar-panel", "accumulator"):
        k = SIZE[name]
        spots[name] = {}
        for x in range(side - k + 1):
            for y in range(side - k + 1):
                on = [(x + i, y + j) for i in range(k) for j in range(k)]
                if not taken.intersection(on):
                    v = spots[name][x, y] = m.new_bool_var(f"{name}{x},{y}")
                    for t in on:
                        use[t].append(v)
    for vs in use.values():
        m.add_at_most_one(vs)
    panel = steady_mw(1, 10**9, planet)
    accumulator = 5.0 / (0.24 * PLANET_SUN[planet][1])  # steady power it carries when panels and accumulators match
    free = len(use)
    z = m.new_int_var(0, 10**9, "z")
    m.add(z <= round(panel * 1e6) * sum(spots["solar-panel"].values()))
    m.add(z <= round(accumulator * 1e6) * sum(spots["accumulator"].values()))
    m.add(9 * sum(spots["solar-panel"].values()) + 4 * sum(spots["accumulator"].values()) <= free)
    m.maximize(z)
    s = cp_model.CpSolver()
    s.parameters.max_time_in_seconds, s.parameters.num_workers = seconds, workers
    if s.solve(m) not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        raise SystemExit(f"nothing found for {planet} {side}")
    out = {**fixed, **{n: [t for t, v in vs.items() if s.value(v)] for n, vs in spots.items()}}
    p, a = len(out["solar-panel"]), len(out["accumulator"])
    print(f"{planet} {side}: {p} panels, {a} accumulators, {steady_mw(p, a, planet):.3f} MW (bound {s.best_objective_bound / 1e6:.3f}), {free - 9 * p - 4 * a} tiles empty", flush=True)
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("planets", nargs="*", default=list(PLANET_SUN))
    ap.add_argument("--shapes", nargs="*", default=["tile", "port", "block"])
    ap.add_argument("--seconds", type=float, default=60.0)
    ap.add_argument("--workers", type=int, default=14)
    a = ap.parse_args()
    for planet in a.planets:
        for shape in a.shapes:
            side, fixed = frame(shape, planet)
            found = pack(side, fixed, planet, a.seconds, a.workers)
            known = json.loads(OUT.read_text(encoding="utf-8")) if OUT.is_file() else {}
            old = known.setdefault(planet, {}).get(shape)
            if old is None or steady_mw(len(found["solar-panel"]), len(found["accumulator"]), planet) >= steady_mw(len(old["solar-panel"]), len(old["accumulator"]), planet):
                known[planet][shape] = {n: sorted(v) for n, v in found.items()}
            OUT.write_text(json.dumps(known, separators=(",", ":")) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
