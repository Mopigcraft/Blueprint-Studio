"""How many recipes get a layout of the shapes people build, and why the others get none.

    PYTHONPATH=src python tools/shape_coverage.py [--sets default,am3,am3_plain] [--json out.json] [--table out.md] [--quiet]

Every supported recipe is tried at 1/s and 5/s, once with its own ingredients coming in and once with the Nauvis main bus.
A recipe counts when a shape returns at least one piece in one of the four tries: this says that a layout can be drawn,
not that it reaches its rate in the game. "Sprawne" are those that also pass the checks of a factory in one piece (belts
that can carry it, check_flow, check_fluids, one filled lane). `--table`: the area of the general rows (rows.py) against
the smallest older shape, for the same task. `strips` (one plain row) is shown apart: the first count (2026-12-22) left it out.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
import json
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from bp_studio.assemble import CellLayout, bare_factory, factory_variant
from bp_studio.catalog import BELTS, RECIPES
from bp_studio.cell_store import works_with_one_lane
from bp_studio.cells import stacked_patterns
from bp_studio.chains import chain_pieces
from bp_studio.feeders import feeder_pieces
from bp_studio.fluid_pieces import fluid_pieces
from bp_studio.fluid_rows import fluid_row_pieces
from bp_studio.models import BeaconStrategy, MachinePreferences, ModulePreset, StudioConfig, SupplyChoices
from bp_studio.patterns import pattern_pieces
from bp_studio.module_search import _carries
from bp_studio.pieces import Piece
from bp_studio.planner import DagSolution, StagePlan, solve_production_dag
from bp_studio.rows import row_pieces
from bp_studio.sandwich import sandwich_pieces, stacked_pieces
from bp_studio.strips import strip_pieces
from bp_studio.towers import tower_pieces

SPECIAL = {
    "chains": chain_pieces, "towers": tower_pieces, "sandwich": sandwich_pieces, "fluid_pieces": fluid_pieces,
    "fluid_rows": fluid_row_pieces, "feeders": feeder_pieces,
}
OLD = (*SPECIAL, "patterns", "strips")
ALL_OLD = (*OLD, "tight", "stacked")
AM3 = MachinePreferences(electronics="assembling-machine-3", metallurgy="assembling-machine-3")
SETS: dict[str, tuple[str, dict]] = {
    "default": ("domyślne maszyny + beacony", {}),
    "am3": ("asembler 3 + beacony", {"machines": AM3}),
    "am3_plain": ("asembler 3 bez modułów", {"machines": AM3, "module_preset": ModulePreset.NONE, "beacon_strategy": BeaconStrategy.NONE}),
}
RATES = (1.0, 5.0)
SUPPLIES = ("direct", "bus")
MOST_MACHINES = 120  # as in module_search.whole_patterns


def config(recipe: str, rate: float, supply: str, kw: dict) -> StudioConfig:
    own = SupplyChoices(planet_preset="exact", external_items=[i for i, _, _ in RECIPES[recipe].ingredients])
    return StudioConfig(target_recipe=recipe, target_items_per_sec=rate, supply=own if supply == "direct" else SupplyChoices(), **kw)


def shapes(stages: list[StagePlan], cfg: StudioConfig) -> dict[str, list]:
    """Every shape that gives a piece, with its pieces."""
    found = {name: make(stages, cfg) for name, make in SPECIAL.items()}
    found["patterns"] = pattern_pieces(stages, cfg)
    found["rows"] = row_pieces(stages, cfg)
    found["strips"] = strip_pieces(stages[0], cfg, cfg.beacon_strategy) if len(stages) == 1 else []
    # What `cells.own_pieces` also offers: the exact number of machines, and copies one above another
    found["tight"] = pattern_pieces(stages, cfg, tight=True)[:4] if len(stages) <= 4 else []
    found["stacked"] = [*stacked_pieces(cfg)[:2], *(stacked_patterns(cfg) if len(stages) == 2 else [])] if len(stages) <= 2 else []
    return {k: v for k, v in found.items() if v}


def works(piece: Piece, dag: DagSolution, cfg: StudioConfig) -> bool:
    """The checks a shape has to pass as a whole factory, before the game."""
    if not _carries(piece, dag, cfg):
        return False
    rate = cfg.target_items_per_sec
    cell = CellLayout(dag.stages[-1].item_name, 1, piece, rate, dag.raw_inputs_per_sec, rate, dag.byproducts_per_sec)
    f = bare_factory(cell, piece, BELTS[cfg.belt_tier].belt_name)
    return f is not None and works_with_one_lane(factory_variant(f, [cell], [dag], cfg, "check"), cfg)


def why_not(stages: list[StagePlan], cfg: StudioConfig) -> str:
    """The first thing about this try that none of today's shapes can take."""
    if sum(s.machine_count for s in stages) > MOST_MACHINES:
        return f"ponad {MOST_MACHINES} maszyn"
    if len(stages) > 2:
        return "3 lub więcej receptur"
    if any(len(s.recipe.results) != 1 for s in stages):
        return "produkt uboczny"
    if any(s.recipe.results[0][2] == "fluid" for s in stages):
        return "produkt płynny"
    if any(len(s.fluid_inputs_each) > 1 for s in stages):
        return "dwa płyny lub więcej"
    last, belt = stages[-1], BELTS[cfg.belt_tier].items_per_sec
    if any(not s.item_inputs_each for s in stages):
        return "same płyny na wejściu, stały produkt"
    direct = stages[0].item_name if len(stages) == 2 else ""
    solids = [i for i, _ in last.item_inputs_each if i != direct]
    if len(solids) > 4:
        return "ponad 4 stałe składniki"
    if any(r * s.machine_count > 2 * belt for s in stages for _, r in s.item_inputs_each):
        return "składnik nie mieści się na dwóch taśmach"
    if len(stages) == 2 and any(s.fluid_inputs_each for s in stages):
        return "dwie receptury i płyn"
    if last.machine_count < 2 and len(stages) == 1:
        size = "" if last.machine.width == 3 else f", maszyna {last.machine.width}x{last.machine.height}"
        fluid = ", płyn" if last.fluid_inputs_each else ""
        return f"jedna maszyna ({'1-2' if len(solids) <= 2 else '3-4'} składniki{fluid}{size})"
    if len(stages) == 2:
        return "dwie receptury: przekazanie wprost się nie składa"
    if last.fluid_inputs_each:
        return "kilka maszyn, płyn i składniki się nie mieszczą"
    return "kilka maszyn: podajniki albo taśmy się nie mieszczą"


def one(job: tuple[str, str]) -> dict:
    """One recipe with one set of settings: which shapes fit in any try, and why none does."""
    name, key = job
    out: dict = {"recipe": name, "set": key, "shapes": {}, "works": {}, "why": {}, "errors": []}
    for rate in RATES:
        for supply in SUPPLIES:
            label = f"{supply} {rate:g}/s"
            try:
                cfg = config(name, rate, supply, SETS[key][1])
                dag = solve_production_dag(cfg)
                stages = dag.stages
            except Exception as e:
                out["errors"].append(f"{label}: {type(e).__name__} {e}")
                continue
            if sum(s.machine_count for s in stages) <= MOST_MACHINES:
                for shape, pieces in shapes(stages, cfg).items():
                    pieces = sorted(pieces, key=lambda p: p.width * p.height)
                    out["shapes"].setdefault(shape, {})[label] = [pieces[0].width, pieces[0].height]
                    good = next((p for p in pieces[:6] if works(p, dag, cfg)), None)
                    if good:
                        out["works"].setdefault(shape, {})[label] = [good.width, good.height]
            out["why"][label] = why_not(stages, cfg)
    return out


def summary(key: str, rows: list[dict], quiet: bool) -> None:
    hit: dict[str, set[str]] = defaultdict(set)
    for r in rows:
        for shape in r["shapes"]:
            hit[shape].add(r["recipe"])
    special = set().union(*(hit[s] for s in SPECIAL))
    both = special | hit["patterns"]
    print(f"\n== {SETS[key][0]}: {len(rows)} receptur")
    print("   " + ", ".join(f"{s} {len(hit[s])}" for s in (*OLD, "rows")))
    print(f"   specjalne razem {len(special)}, z patterns {len(both)}, ze zwykłym rzędem (strips) {len(both | hit['strips'])}")
    fine: dict[str, set[str]] = defaultdict(set)
    for r in rows:
        for shape in r["works"]:
            fine[shape].add(r["recipe"])
    old = set().union(*(fine[s] for s in ALL_OLD))
    print(f"   sprawne: stare razem {len(old)}, rows {len(fine['rows'])}, wszystkie razem {len(old | fine['rows'])} (nowe: {len(fine['rows'] - old)}, tylko stare: {len(old - fine['rows'])})")
    if not quiet:
        print("   nowe:", ", ".join(sorted(fine["rows"] - old)))
        print("   tylko stare:", ", ".join(sorted(old - fine["rows"])))
    both |= hit["rows"]
    # The easiest try: its own ingredients, 1/s. At 5/s a belt that is too small would hide the reason behind it
    none = [r for r in rows if r["recipe"] not in both]
    why: dict[str, list[str]] = defaultdict(list)
    for r in none:
        why[r["why"].get("direct 1/s") or next(iter(r["why"].values()), "plan się nie liczy")].append(r["recipe"])
    print(f"   bez układu: {len(none)}, w tym {sum(r['recipe'] in hit['strips'] for r in none)} ma zwykły rząd (*)")
    for reason, names in sorted(why.items(), key=lambda t: -len(t[1])):
        print(f"   {len(names):4d}  {reason}")
        if not quiet:
            print("         " + ", ".join(n + ("*" if n in hit["strips"] else "") for n in sorted(names)))
    errors = Counter(e.split(": ", 1)[1] for r in rows for e in r["errors"])
    if errors:
        print("   błędy:", dict(errors))


def table(rows: list[dict]) -> str:
    """The area of the general rows against the smallest older shape, for every task that both can do."""
    out = ["# Pole: ogólne rzędy (`rows.py`) kontra stare wzory", "",
           "Z `python tools/shape_coverage.py --table`. Każdy wiersz to to samo zadanie (`tight`, `stacked`: ciaśniejsze i piętrowe wersje `patterns` i `sandwich`); oba układy przechodzą te same kontrole (bez gry).",
           "„brak” w kolumnie nowych: stary wzór działa, nowy nie powstał.", ""]
    for key in dict.fromkeys(r["set"] for r in rows):
        lines, ratios = [], []
        for r in (r for r in rows if r["set"] == key):
            for label in r["why"]:
                old = [(w * h, s, w, h) for s in ALL_OLD if label in r["works"].get(s, {}) for w, h in [r["works"][s][label]]]
                if not old:
                    continue
                area, shape, w, h = min(old)
                new = r["works"].get("rows", {}).get(label)
                if new:
                    ratios.append(new[0] * new[1] / area)
                lines.append(f"| {r['recipe']} | {label} | {shape} {w}x{h} = {area} | " + (f"{new[0]}x{new[1]} = {new[0] * new[1]} | {100 * (ratios[-1] - 1):+.0f}% |" if new else "brak | |"))
        ratios.sort()
        out += [f"## {SETS[key][0]}", ""]
        if ratios:
            out += [f"Zadań ze starym układem: {len(lines)}. Nowy mniejszy: {sum(q < 0.999 for q in ratios)}, tak samo duży: {sum(0.999 <= q <= 1.001 for q in ratios)}, "
                    f"większy: {sum(q > 1.001 for q in ratios)}, brak: {len(lines) - len(ratios)}. Mediana pola: {100 * (ratios[len(ratios) // 2] - 1):+.0f}%.", ""]
        out += ["| Receptura | Zadanie | Najmniejszy stary | Nowy | Różnica |", "|---|---|---|---|---|", *lines, ""]
    return "\n".join(out)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    ap = argparse.ArgumentParser()
    ap.add_argument("--sets", default=",".join(SETS))
    ap.add_argument("--json", type=Path)
    ap.add_argument("--table", type=Path)
    ap.add_argument("--quiet", action="store_true", help="only the numbers, no names")
    ap.add_argument("--jobs", type=int, default=3)  # the solver of the poles takes two threads in each
    a = ap.parse_args()
    keys = a.sets.split(",")
    names = [r.name for r in RECIPES.values() if not r.problem]
    start = time.time()
    with ProcessPoolExecutor(a.jobs) as pool:
        rows = list(pool.map(one, [(n, k) for k in keys for n in names], chunksize=4))
    for k in keys:
        summary(k, [r for r in rows if r["set"] == k], a.quiet)
    print(f"\n{time.time() - start:.0f} s")
    if a.table:
        a.table.write_text(table(rows), encoding="utf-8")
    if a.json:
        a.json.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
