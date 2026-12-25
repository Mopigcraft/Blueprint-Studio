"""Factories of long rows: every product has rows of its own, and the puzzle solver joins them.

Big factories are copies of one module otherwise. Rows need fewer half-used machines and fewer belts, but a row is limited
by what one lane of its belt carries, and only a test in Factorio shows which rows really keep up. So rows are measured one
by one (and remembered), and only those that work are put together.
"""

from __future__ import annotations

from pathlib import Path

from collections.abc import Callable, Iterator
from contextlib import suppress
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from heapq import heappop, heappush
import math
import time

from bp_studio.assemble import Assembler, CellLayout, Factory, Unbuildable, factory_variant, share_lanes
from bp_studio.catalog import BELTS
from bp_studio.cell_store import CellStore, layout_hash, store_folder, works_with_one_lane
from bp_studio.cells import _measure, _space, _strip_layouts
from bp_studio.models import BeaconStrategy, BlueprintVariant, CellInfo, StudioConfig
from bp_studio.pieces import Piece, make_piece
from bp_studio.planner import DagSolution, StagePlan, solve_production_dag

MAX_IN_ROW = 18  # machines in one pair of rows; longer ones hardly save anything
MAX_ROWS = 24  # pairs of rows per product
MAX_PIECES = 45
KEEP = 4  # proven ways to build one product
TRIES = 14  # rows measured per product
COMBOS = 3  # ways to combine the rows that are wired for a moment; 16% smaller than only the first one (low density structure, 15/s)
SPARE = 1.02  # a row makes a little more than its share, because rows do not wait for each other

Measure = Callable[[BlueprintVariant, StudioConfig], float | None]
Stop = Callable[[], bool]


@dataclass
class Rows:
    """One way to make all of a product: `copies` equal pieces."""

    item: str
    copies: int
    piece: Piece
    config: StudioConfig
    dag: DagSolution
    layout: BlueprintVariant
    beacons: BeaconStrategy

    @property
    def space(self) -> int:
        return _space(self.piece) * self.copies

    @property
    def machines(self) -> int:
        return sum(e.role == "primary" for e in self.layout.entities)


def _row_config(stage: StagePlan, cfg: StudioConfig, copies: int) -> StudioConfig:
    """Everything the recipe takes comes from outside."""
    needs = sorted({name for name, _ in (*stage.item_inputs_each, *stage.fluid_inputs_each)})
    return cfg.model_copy(
        update={
            "target_recipe": stage.recipe.name, "target_items_per_sec": stage.required_per_sec / copies,
            "supply": cfg.supply.model_copy(update={"external_items": needs}),
        }
    )


def _ideas(stage: StagePlan, cfg: StudioConfig, last: bool) -> list[Rows]:
    """Rows that fit on paper, smallest first."""
    belt = BELTS[cfg.belt_tier].items_per_sec
    lane = belt / 2 * 0.95
    beacons = (BeaconStrategy.NONE,) if cfg.beacon_strategy == BeaconStrategy.NONE else (BeaconStrategy.COMPACT, BeaconStrategy.NONE)
    found: list[Rows] = []
    for copies in range(1, MAX_ROWS + 1):
        each = stage.exact_machines / copies
        made = stage.required_per_sec / copies
        if each > MAX_IN_ROW or made > belt or (not last and made > lane and (copies > 1 or stage.required_per_sec > belt * 0.67)):
            continue
        # Two ingredients share a belt, one on each lane
        if any(q * each > (lane if len(stage.item_inputs_each) > 1 else 2 * lane) for _, q in stage.item_inputs_each):
            continue
        c = _row_config(stage, cfg, copies)
        for b in beacons:
            dag = solve_production_dag(c, beacon_strategy_override=b)
            found += [Rows(stage.item_name, copies, make_piece(v, c), c, dag, v, b) for v in _strip_layouts(c, b)[:3]]
        if copies >= 4 * max(1, math.ceil(stage.exact_machines / MAX_IN_ROW)) + 8:
            break
    return sorted(found, key=lambda r: r.space)


def proven_rows(
    stage: StagePlan, cfg: StudioConfig, last: bool, measure: Measure = _measure, stop: Stop = lambda: False, tries: int = TRIES,
    folder: Path | None = None,
) -> list[Rows]:
    """The smallest rows that make their share, each with another number of copies."""
    store = CellStore(folder or store_folder().parent / "rows") if measure is _measure else None
    good: list[Rows] = []
    for r in _ideas(stage, cfg, last)[:tries]:
        if stop() or len(good) >= KEEP:
            break
        if any(g.copies == r.copies for g in good) or not works_with_one_lane(r.layout, r.config):
            continue
        # The file is found by the settings, the beacons and what the layout consists of: every layout has a name of its own
        name = layout_hash(r.layout)
        known = store.load(r.config, r.beacons, name) if store else None
        real = known[1] if known else None
        if real is None:
            real = _measure(r.layout, r.config, stop, spare=SPARE) if measure is _measure else measure(r.layout, r.config)
            if store and real is not None and not stop():  # a game that was stopped says nothing
                store.save(r.config, r.beacons, [r.layout], real, name)
        if real is not None and real >= r.config.target_items_per_sec * SPARE:
            good.append(r)
    return good


def _smallest_first(ways: list[list[Rows]]) -> Iterator[tuple[Rows, ...]]:
    """One of each list, the combination that takes the least room first. One at a time: 12 products have up to nine
    million combinations, and sorting them all took a minute and over a gigabyte."""
    ways = [sorted(w, key=lambda r: r.space) for w in ways]
    start = (0,) * len(ways)
    heap, seen = [(sum(w[0].space for w in ways), start)], {start}
    while heap:
        space, at = heappop(heap)
        yield tuple(w[i] for w, i in zip(ways, at))
        for k, (w, i) in enumerate(zip(ways, at)):
            after = (*at[:k], i + 1, *at[k + 1:])
            if i + 1 < len(w) and after not in seen:
                seen.add(after)
                heappush(heap, (space - w[i].space + w[i + 1].space, after))


class LongRows:
    """Chooses the rows, then makes the factory smaller for as long as it is asked to."""

    def __init__(self, cfg: StudioConfig, workers: int, measure: Measure = _measure, stop: Stop = lambda: False, tries: int = TRIES,
                 folder: Path | None = None) -> None:
        self.folder = folder  # where measured rows are kept; None: next to the shared cell folder
        strategy = BeaconStrategy.NONE if cfg.beacon_strategy == BeaconStrategy.NONE else BeaconStrategy.COMPACT
        self.cfg = cfg
        self.workers = workers
        self.stop = stop
        self.tries = tries  # rows measured per product
        self.measure = measure
        self.stages = solve_production_dag(cfg, beacon_strategy_override=strategy).stages
        self.chosen: list[Rows] = []
        self.cells: list[CellLayout] = []
        self.solver: Assembler | None = None
        self.options: list[tuple[list[Rows], Assembler]] = []  # the ones that take the least room, as long as they can be wired
        self.shared: Assembler | None = None  # the same rows, pairs of ingredients on one belt
        self.why = ""  # why there is no such factory

    def choose(self) -> bool:
        """Measure rows for every product and pick the smallest ways to combine them that can be wired."""
        with ThreadPoolExecutor(max(1, min(7, self.workers // 2))) as pool:
            jobs = [pool.submit(proven_rows, s, self.cfg, s is self.stages[-1], self.measure, self.stop, self.tries, self.folder) for s in self.stages]
            ways = [j.result() for j in jobs]
        missing = [s.item_name for s, w in zip(self.stages, ways) if not w]
        if missing:
            self.why = f"no rows for {', '.join(missing)}"
            return False
        for combo in _smallest_first(ways):
            if self.stop():
                self.why = "stopped"
                return False
            if sum(r.copies for r in combo) > MAX_PIECES:
                continue
            try:
                self.options.append((list(combo), Assembler(self._cells(combo), self.cfg)))
            except Unbuildable as exc:
                self.why = str(exc)
                continue
            if len(self.options) == COMBOS:
                break
        if not self.options:
            self.why = self.why or "too many rows"
            return False
        self._take(0)
        return True

    def _take(self, n: int) -> None:
        """Go on with one of the combinations."""
        self.chosen, self.solver = self.options[n]
        self.cells, self.shared = self.solver.cells, None
        pairs = share_lanes(self.solver.cells, self.cfg)
        if pairs:
            with suppress(Unbuildable):
                self.shared = Assembler(pairs, self.cfg)

    @staticmethod
    def _cells(rows: tuple[Rows, ...]) -> list[CellLayout]:
        return [
            CellLayout(r.item, r.copies, r.piece, r.config.target_items_per_sec, r.dag.raw_inputs_per_sec, r.config.target_items_per_sec, r.dag.byproducts_per_sec)
            for r in rows
        ]

    def solve(self, seconds: float, on_better: Callable[[BlueprintVariant], None] = lambda v: None) -> list[BlueprintVariant]:
        """Factories found in this time, the smallest one first."""
        assert self.solver is not None
        best: Factory | None = None
        found: list[BlueprintVariant] = []
        end = time.perf_counter() + seconds
        # The belts between the rows can take more room than the rows: which combination is the smallest shows only when they are wired
        tried: list[tuple[int, int, Factory]] = []
        for n, (_, solver) in enumerate(self.options if len(self.options) > 1 else []):
            got = [] if self.stop() else solver.solve(6.0, self.workers, 100 + n, stop=self.stop)
            tried += [(got[0].area, n, got[0])] if got else []
        if tried:
            _, n, best = min(tried, key=lambda t: t[:2])
            self._take(n)
            found.append(self._blueprint(best))
            on_better(found[0])
        turn = 0
        while not self.stop() and (time.perf_counter() < end or (best is None and turn < 2 * seconds / 6)):
            turn += 1
            if turn == 2 and self.shared:  # which way of wiring is better shows only when both are tried
                got = self.shared.solve(6.0, self.workers, turn, stop=self.stop)
                if got and (best is None or got[0].cost < best.cost):
                    self.solver, best = self.shared, None
            else:
                got = self.solver.solve(6.0, self.workers, turn, best, tighten=best is not None and turn % 3 != 1, stop=self.stop)
            if not got or (best is not None and got[0].cost >= best.cost):
                continue
            best = got[0]
            v = self._blueprint(best)
            found.insert(0, v)
            on_better(v)
        return found

    def _blueprint(self, f: Factory) -> BlueprintVariant:
        v = factory_variant(f, self.cells, [r.dag for r in self.chosen], self.cfg, f"Long rows {f.area}")
        v.cells = [CellInfo(item_name=r.item, copies=r.copies, machine_count=r.machines, made_by="strip") for r in self.chosen]
        return v

