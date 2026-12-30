"""Big factories are built from identical modules, one above the other.

Every module has its own inputs on the left wall, so modules need no belts between them. Their product is collected on
the right, on as few belts as can carry it. Solving one small module well takes seconds; solving hundreds of machines at once never finishes.
"""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from functools import lru_cache
from itertools import repeat
import math
import subprocess
import time

from bp_studio.assemble import LANE_SAFE, Assembler, CellLayout, Factory, Unbuildable, _link_poles, factory_variant, narrow_inputs
from bp_studio.catalog import BELTS, get_fluidbox_ports, stack_in
from bp_studio.compact import compact, resized, surfaced
from bp_studio.flow import check_flow
from bp_studio.fold import Ports, unfolded
from bp_studio.layout import prune_redundant_poles, validate_factory_physical
from bp_studio.models import BeaconStrategy, BlueprintVariant, Direction21, PlacedEntity, StudioConfig, TileMode
from bp_studio.one_row_of_beacons import merged_rows
from bp_studio.oracle import _detect_io_ports
from bp_studio.pieces import is_pipe, make_piece, tiles_of
from bp_studio.planner import _short, solve_production_dag
from bp_studio.trim import trimmed

MAX_MODULE_MACHINES = 45
MAX_BLOCK_MACHINES = 18  # what the engine lays out freely as one block
MODULE_OVERHEAD = 60.0  # tiles every further module spends on its own inputs and exit
MAX_MODULES = 100
BEACONS_SHARE = 0.7  # of the time for pulling a module together, spent before it on beacons it can do without
WORTH_PROGRAMS = 3000  # things in all modules together, from which they are pulled in programs of their own
_BELT_OF = {name: b.belt_name for b in BELTS.values() for name in (b.underground_name, b.splitter_name)}


def module_config(cfg: StudioConfig, copies: int) -> StudioConfig:
    return cfg.model_copy(update={"target_items_per_sec": cfg.target_items_per_sec / copies})


def uncrowded(cfg: StudioConfig) -> int:
    """How many modules until no belt between the machines has to carry more than belts do that are filled from the side.

    Several cells that fill one belt together, or several that empty it, leave one lane half empty.
    """
    dag = solve_production_dag(cfg)
    solid = {item for s in dag.stages for item, _ in s.item_inputs_each}
    most = max((s.required_per_sec for s in dag.stages[:-1] if s.item_name in solid), default=0.0)
    return max(1, math.ceil(most / (BELTS[cfg.belt_tier].items_per_sec * LANE_SAFE) - 1e-6))


def _one_belt_each(cfg: StudioConfig) -> int:
    """How many modules until one belt carries what each takes of every thing and gives; 1 when what is made inside fits on a belt.

    Then rows and cells do better: with modules plastic took 1258 tiles for 884, magazines 1804 for 460.
    """
    dag = solve_production_dag(cfg)
    # A machine that takes three things needs belts the block has no room for: inserters took 1890 tiles for 918, piercing rounds 2752 for 1560
    if len(dag.stages) != 2 or len(dag.stages[-1].item_inputs_each) > 2 or uncrowded(cfg) == 1:
        return 1
    last = dag.stages[-1].recipe.results[0][2]
    solid = {item for s in dag.stages for item, _ in s.item_inputs_each}
    taken = [r / stack_in(cfg, i) for i, r in dag.raw_inputs_per_sec.items() if i in solid]
    most = max(taken + ([cfg.target_items_per_sec] if last == "item" else []), default=0.0)
    return max(1, math.ceil(most / BELTS[cfg.belt_tier].items_per_sec - 0.02))


def choose_copies(cfg: StudioConfig, strategies: tuple[BeaconStrategy, ...], least: int = 1) -> int:
    """How many modules, `least` or more: small enough to solve, with as few half-used machines as possible."""

    @lru_cache(maxsize=None)
    def plan(copies: int) -> tuple[int, float]:
        plans = []
        for s in strategies:
            stages = solve_production_dag(module_config(cfg, copies), beacon_strategy_override=s).stages
            plans.append((sum(p.machine_count for p in stages), float(sum(p.machine_count * p.machine.width * p.machine.height for p in stages))))
        return min(plans, key=lambda p: p[1])

    if plan(least)[0] <= MAX_MODULE_MACHINES:
        # More is handed from machine to machine than a belt carries, so cells cannot send it to each other, and the engine lays
        # out no block for more than a belt out. What is left are rows without modules: 120 green circuits a second took 3570 tiles, and two blocks of 60 take a quarter of that
        belts = _one_belt_each(cfg)
        return belts if least < belts <= MAX_MODULES and plan(belts)[0] <= MAX_BLOCK_MACHINES else least
    fits = [k for k in range(least + 1, MAX_MODULES + 1) if plan(k)[0] <= MAX_MODULE_MACHINES]
    if not fits:
        return MAX_MODULES
    return min(fits[:25], key=lambda k: k * (plan(k)[1] * 2.0 + MODULE_OVERHEAD))


def _pipe_rows(entities: list[PlacedEntity], height: int) -> tuple[bool, bool]:
    """Is there something that a pipe could join on the top row, on the bottom row?"""
    ys = [e.y for e in entities if is_pipe(e)]
    for e in entities:
        if e.recipe:
            ys += [y for kind in ("input", "output") for _, y, _ in get_fluidbox_ports(e.name, e.x, e.y, e.direction.value, kind)]
    return any(y <= 0 for y in ys), any(y >= height - 1 for y in ys)


def _product_exit(v: BlueprintVariant) -> tuple[PlacedEntity, PlacedEntity] | None:
    """The only thing that leaves a module on the right, and its panel. None when there are several."""
    right = v.tile_width - 1
    out = [e for e in v.entities if e.x == right and e.role in ("out_belt", "pipe")]
    if len(out) != 1 or (out[0].name != "pipe" and out[0].direction != Direction21.EAST):
        return None
    e = out[0]
    beside = ((e.x, e.y - 1), (e.x, e.y + 1), (e.x - 1, e.y))
    panel = next((p for p in v.entities if p.role == "signpost" and (p.x, p.y) in beside), None)
    return (e, panel) if panel else None


def _collect(v: BlueprintVariant, copies: int, pitch: int) -> tuple[list[PlacedEntity], int] | None:
    """Bring the product of all modules to as few exits as can carry it, along one more column on the right.

    The exit lies between two modules. Belts from above fill one of its lanes and belts from below the other one.
    """
    found = _product_exit(v)
    if copies == 1 or found is None:
        return None
    out, panel = found
    entities = [e.model_copy(update={"y": e.y + k * pitch}) for k in range(copies) for e in v.entities if e is not panel]
    taken = {t for e in entities for t in tiles_of(e)}
    x = v.tile_width
    most = copies
    if out.name != "pipe":
        lane = next(b.items_per_sec for b in BELTS.values() if out.name in (b.belt_name, b.underground_name, b.splitter_name)) / 2
        most = max(1, 2 * math.floor(lane / max(1e-9, v.items_per_sec) + 1e-6))
    groups = math.ceil(copies / most)
    rows = [out.y + k * pitch for k in range(copies)]

    def put(y: int, direction: Direction21) -> None:
        name = "pipe" if out.name == "pipe" else _BELT_OF.get(out.name, out.name)
        entities.append(PlacedEntity(name=name, x=x, y=y, direction=direction, role=out.role, fluid_name=out.fluid_name))

    first = 0
    for g in range(groups):
        size = copies // groups + (g < copies % groups)
        mine = rows[first : first + size]
        first += size
        if size == 1:
            put(mine[0], Direction21.EAST)
            entities.append(panel.model_copy(update={"x": x, "y": mine[0] - 1 if mine[0] else mine[0] + 1, "flow_per_sec": v.items_per_sec}))
            continue
        above, below = mine[(size - 1) // 2], mine[(size - 1) // 2 + 1]
        middle = (above + below) // 2
        free = [y for y in range(above + 1, below) if (x - 1, y) not in taken]
        if not free:
            return None
        exit_y = min(free, key=lambda y: abs(y - middle))
        for y in range(mine[0], mine[-1] + 1):
            put(y, Direction21.EAST if y == exit_y else Direction21.SOUTH if y < exit_y else Direction21.NORTH)
        entities.append(panel.model_copy(update={"x": x - 1, "y": exit_y, "flow_per_sec": v.items_per_sec * size}))
    return entities, x + 1


def stack(v: BlueprintVariant, copies: int, choice: str | None = None) -> BlueprintVariant:
    """`copies` of a finished module, one above the other."""
    if copies == 1:
        return v
    gap = int(all(_pipe_rows(v.entities, v.tile_height)))
    pitch = v.tile_height + gap
    entities, width = _collect(v, copies, pitch) or (
        [e.model_copy(update={"y": e.y + k * pitch}) for k in range(copies) for e in v.entities], v.tile_width
    )
    height = copies * pitch - gap
    _link_poles(entities, width, height, tries=12 + copies, choice=choice)
    stages = [
        s.model_copy(
            update={
                "required_per_sec": _short(s.required_per_sec * copies), "actual_per_sec": _short(s.actual_per_sec * copies),
                "exact_machines": s.exact_machines * copies, "machine_count": s.machine_count * copies, "power_mw": s.power_mw * copies,
                "stage_height": height,
            }
        )
        for s in v.stages
    ]
    return v.model_copy(
        update={
            "entities": entities, "tile_width": width, "tile_height": height, "occupied_tiles": sum(e.width * e.height for e in entities),
            "items_per_sec": round(v.items_per_sec * copies, 4), "power_mw": round(v.power_mw * copies, 2), "stages": stages, "copies": copies,
            "raw_inputs_per_sec": {k: round(r * copies, 3) for k, r in v.raw_inputs_per_sec.items()},
            "byproducts_per_sec": {k: round(r * copies, 3) for k, r in v.byproducts_per_sec.items()},
        }
    )


def clean(v: BlueprintVariant, cfg: StudioConfig) -> tuple[BlueprintVariant, int]:
    """Leave out poles, beacons, belts and pipes that do nothing. Returns the module and how many things are gone."""
    machines = [e for e in v.entities if e.role == "primary"]

    def helps(b: PlacedEntity) -> bool:
        return any(m.x < b.x + 6 and m.x2 > b.x - 3 and m.y < b.y + 6 and m.y2 > b.y - 3 for m in machines)

    left = [e for e in trimmed(v, cfg) if e.role != "beacon" or helps(e)]
    left, _ = prune_redundant_poles(left, v.tile_width, v.tile_height, TileMode.NONE)
    gone = len(v.entities) - len(left)
    if not gone or not validate_factory_physical(left)[0]:
        return v, 0
    name = f"{v.variant_id} clean"
    return v.model_copy(update={"entities": left, "variant_id": name, "occupied_tiles": sum(e.width * e.height for e in left)}), gone


def _item_entries(v: BlueprintVariant, cfg: StudioConfig) -> dict[str, list[tuple[int, int]]]:
    entries: dict[str, list[tuple[int, int]]] = {}
    for p in _detect_io_ports(v, cfg)[0]:
        if p["kind"] == "item":
            entries.setdefault(p["name"], []).append((p["x"], p["y"]))
    return entries


def port_finder(v: BlueprintVariant, cfg: StudioConfig) -> Ports:
    """Finds the entries and exits of changed layouts of `v`."""
    return lambda entities: [((p["x"], p["y"]), p["name"]) for side in _detect_io_ports(resized(v, entities), cfg) for p in side]


def _as_good_as(v: BlueprintVariant, cfg: StudioConfig) -> Callable[[list[PlacedEntity]], bool]:
    """A check for changed layouts: do they have the same entries and exits, does as much reach the machines, and are no
    other things on one lane together than before?"""
    together: set[frozenset[str]] = set()
    share = check_flow(v.entities, _item_entries(v, cfg), True, mixed=together)[0]

    def ends(w: BlueprintVariant) -> list[tuple[str, bool, str, int]]:
        into, out = _detect_io_ports(w, cfg)
        at = {t: e for e in w.entities for t in tiles_of(e)}
        found = [(p, p["x"] == wall) for side, wall in ((into, 0), (out, w.tile_width - 1)) for p in side]
        return sorted((p["name"], here, at[p["x"], p["y"]].name, at[p["x"], p["y"]].direction.value) for p, here in found)

    def runs(entities: list[PlacedEntity]) -> bool:
        w = resized(v, entities)
        now: set[frozenset[str]] = set()
        return ends(w) == ends(v) and check_flow(entities, _item_entries(w, cfg), True, mixed=now)[0] >= share and now <= together

    return runs


def tidied(v: BlueprintVariant, cfg: StudioConfig) -> BlueprintVariant:
    """The finished layout with plain belts instead of needless tunnels, and without the rows it can do without.

    A block with a loop stays as it is: the bend that brings the wave down to one lane looks needless to the check, and
    without it the loop runs dry (`loops.py`)."""
    if any(e.start for e in v.entities):
        return v
    v = resized(v, surfaced(v.entities))
    return resized(v, unfolded(v.entities, _as_good_as(v, cfg), port_finder(v, cfg)))


def pull(modules: list[BlueprintVariant], cfg: StudioConfig, seconds: float, workers: int) -> list[BlueprintVariant]:
    """Every module pulled together as far as its connections allow, the smallest one first.

    They end up in a different order than they started: how much a layout can be pulled together shows only by trying.
    """
    # Most of the work is Python, and threads take turns at that: 12 modules of 1000 things took 27 seconds. In a program of its
    # own a module needs half the time for the same result. For little work starting the programs takes longer than it saves
    apart = len(modules) > 1 and workers > 1 and sum(len(v.entities) for v in modules) > WORTH_PROGRAMS
    with (ProcessPoolExecutor if apart else ThreadPoolExecutor)(max(1, min(workers, len(modules)))) as pool:
        return sorted(pool.map(_pulled, modules, repeat(cfg), repeat(seconds / 2 if apart else seconds)), key=lambda v: (v.area, len(v.entities)))


def _pulled(v: BlueprintVariant, cfg: StudioConfig, seconds: float) -> BlueprintVariant:
    stages = solve_production_dag(cfg).stages if any(e.role == "beacon" for e in v.entities) else []
    v, _ = clean(v, cfg)
    runs = _as_good_as(v, cfg)
    ports = port_finder(v, cfg)
    # Beacons first: a row that goes leaves room to pull the rest together
    fewer = merged_rows(v.entities, stages, cfg, runs, seconds * BEACONS_SHARE) if stages else v.entities
    entities = unfolded(compact(unfolded(fewer, runs, ports), seconds, 1, 6, runs), runs, ports)
    if entities is v.entities:
        return v
    return resized(v, entities).model_copy(update={"variant_id": f"{v.variant_id} pulled"})


def arrange(v: BlueprintVariant, copies: int, cfg: StudioConfig, seconds: float, workers: int, stop: Callable[[], bool] = lambda: False, first: int = 0) -> BlueprintVariant | None:
    """`copies` of a module placed like pieces of a puzzle: they share inputs and exits, on as few belts and pipes as possible.

    `cfg` is the configuration of one module. None when no arrangement could be wired in time.
    """
    dag = solve_production_dag(cfg)
    try:
        cell = CellLayout(cfg.target_recipe, copies, make_piece(v, cfg), v.items_per_sec, v.raw_inputs_per_sec, v.items_per_sec, v.byproducts_per_sec)
        cell.narrow = narrow_inputs(cell.piece)
        puzzle = Assembler([cell], cfg)
    except (Unbuildable, ValueError, KeyError):
        return None
    best: Factory | None = None
    start = last_gain = time.perf_counter()
    turn = first
    while not stop():
        now = time.perf_counter()
        if now - start > seconds or (best and now - last_gain > seconds / 3):
            break
        turn += 1
        try:
            found = puzzle.solve(2.5, workers, turn, best, tighten=best is not None and turn % 2 == 0, stop=stop)
        except (RuntimeError, subprocess.TimeoutExpired):  # too big for the solver: the modules stay one above the other
            break
        if found and (best is None or found[0].cost < best.cost):
            if best is None or found[0].area < best.area * 0.99:
                last_gain = time.perf_counter()
            best = found[0]
    if best is None:
        return None
    out = factory_variant(best, [cell], [dag], cfg, f"{v.path_name} x{copies}")
    stages = stack(v, copies).stages
    return out.model_copy(update={"cells": v.cells, "copies": copies, "stages": stages, "strategy_tag": v.strategy_tag})


def on_side_walls(v: BlueprintVariant, cfg: StudioConfig, strategy: BeaconStrategy, seconds: float, workers: int) -> list[BlueprintVariant]:
    """The block engine feeds its layout from the top edge. Here it gets its inputs on the left and its exit on the right, smallest first."""
    dag = solve_production_dag(cfg, beacon_strategy_override=strategy)
    try:
        cell = CellLayout(dag.stages[-1].item_name, 1, make_piece(v, cfg), cfg.target_items_per_sec, dag.raw_inputs_per_sec, v.items_per_sec, dag.byproducts_per_sec)
        found = Assembler([cell], cfg).solve(seconds, workers, seed=7)
    except (Unbuildable, ValueError, KeyError):
        return []
    return [
        factory_variant(f, [cell], [dag], cfg, f"{v.path_name} {f.area}").model_copy(
            update={"strategy_tag": v.strategy_tag, "byproducts_per_sec": v.byproducts_per_sec, "stages": v.stages}
        )
        for f in found
    ]
