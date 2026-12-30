"""Split a factory into small mixed cells that a free-form layout can handle.

A cell is a small factory of its own: it makes one item and crafts some of the ingredients inside, next to the machines
that use them, so inserters can pass them on directly. Everything else arrives by belt from other cells.

A split is the set of intermediate items shipped between cells plus the number of copies of every cell. Costs of cells
are independent, so every split is ranked by a cheap estimate and only promising cells are laid out for real.
The winning cells must also reach their rate in real Factorio; a cell that does not is replaced by the next best one.
"""

from __future__ import annotations

from pathlib import Path

from collections import Counter, defaultdict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from itertools import combinations
import math
import os
import random
import subprocess
import time

from bp_studio.beacons import thinned
from bp_studio import egg_farm
from bp_studio.catalog import BELTS, STAYS, loop_items, stack_in, stack_made, with_loose
from bp_studio.loops import loop_pieces
from bp_studio.cell_store import MAX_LAYOUTS, CellStore, works_with_one_lane
from bp_studio.assemble import Assembler, CellLayout, LANE_SAFE, NoPort, Unbuildable, _same_ports, factory_variant, in_stacks, surface_only
from bp_studio.compact import compact, resized
from bp_studio.fold import unfolded
from bp_studio.models import BeaconStrategy, BlueprintVariant, PlacedEntity, StudioConfig
from bp_studio.procs import Stopped
from bp_studio import judge, two_results
from bp_studio.judge import LIMIT, measure_cell
from bp_studio.simulator import verdict as judge_verdict
from bp_studio.oracle import _detect_io_ports, oracle_available, ticks_for_rate
from bp_studio.feeders import feeder_pieces, feeder_shape
from bp_studio.chains import chain_pieces
from bp_studio.towers import tower_pieces
from bp_studio.pair_beacons import beacon_chain_pieces, beacon_pair_pieces
from bp_studio.fluid_pieces import fluid_pieces
from bp_studio.silo import is_silo, silo_pieces
from bp_studio.fluid_rows import fluid_row_pieces
from bp_studio.rows import row_pieces
from bp_studio.sandwich import on_sides, sandwich_pieces, stack, stacked_pieces
from bp_studio.patterns import helper_shape, pattern_pieces, turned_pieces
from bp_studio.pieces import Piece, make_piece
from bp_studio.planner import DagSolution, StagePlan, careful, solve_production_dag
from bp_studio.strips import longest_strip, strip_pieces
from bp_studio.vlsi_bridge import run_rust_vlsi

MAX_CELL_MACHINES = 12  # the free-form router rarely succeeds above this
MAX_PATTERN_MACHINES = 60  # two recipes in rows, one handing over to the other (24 until 4.9.2; people put 50 in one block)
# Intermediates made at the head of the corridor (feeders.py): logistic science 380 -> 363 tiles on two seeds, each with
# an empty cell store. BP_STUDIO_FEEDERS=0 turns it off.
FEEDERS = os.environ.get("BP_STUDIO_FEEDERS") != "0"
MAX_SURPLUS = 1.15  # machine area compared with sharing every machine in the factory
PORT_TILES = 15.0  # space a belt or pipe between cells is expected to take, per cell port
MAX_EXHAUSTIVE_ITEMS = 10  # 2^n splits
PARALLEL_CELLS = 5
SECOND_TRY_SEC = 1.5  # when the engine found nothing in its first, short try: a cell of 5 machines got a layout in one of four tries of 0.4 s
MEASURE_TICKS = 10_800  # machines in a row work in step, a single minute can be 5% off
MIN_RATE_SHARE = 0.97
NO_SPLIT_PATIENCE = 3
OTHER_SPLITS = 9
MUCH_CHEAPER = 0.85  # a split expected to take this little of the best finished one is worth waiting for
WAIT_FOR_CHEAPER = 1.6  # times the usual time, at most
OTHER_LAYOUTS = 3
TURNED_LAYOUTS = 5  # versions of a chosen cell with belts that run the other way; some of them cannot be fed
PULL_SEC = 2.0  # a cell is usually pulled together in half a second
TWO_SIDED_FROM = 22  # machines without beacons in one cell: from here on rows of beacons on both sides save about 12%, below they cost
INNER_SLACK = 1.03  # without any, a factory needs up to 40 minutes of game time to reach its rate


@dataclass(frozen=True)
class CellSpec:
    """One kind of cell: `copies` identical ones together make `rate` of `item`."""

    item: str
    recipe: str
    shipped: frozenset[str]  # intermediate items that arrive from other cells
    rate: float
    copies: int
    beacons: BeaconStrategy


@dataclass
class CellPlan:
    spec: CellSpec
    dag: DagSolution
    machines: int
    machine_tiles: int
    layouts: list[BlueprintVariant] | None = None  # smallest first; None = not laid out yet, [] = impossible
    real_per_sec: float | None = None  # output of the first layout measured in Factorio
    config: StudioConfig = field(default_factory=StudioConfig)
    experience: float = 1.0  # how much more than the first guess such cells have needed so far

    @property
    def layout(self) -> BlueprintVariant | None:
        return self.layouts[0] if self.layouts else None

    @property
    def piece(self) -> Piece:
        assert self.layout is not None
        return make_piece(self.layout, self.config)

    @property
    def ports(self) -> int:
        return len(self.dag.raw_inputs_per_sec) + len(self.dag.byproducts_per_sec) + 1

    @property
    def tiles(self) -> float:
        """Area of one copy without its feed lines, or an optimistic guess before it is laid out."""
        return float(self.layout.occupied_tiles) if self.layout else self.first_guess * self.experience

    @property
    def first_guess(self) -> float:
        return 20.0 + self.machine_tiles * 1.5

    @property
    def kind(self) -> tuple[bool, int]:
        """Cells that are about equally hard to lay out."""
        return len(self.dag.stages) == 1, min(4, self.machines // 3)

    @property
    def cost(self) -> float:
        return math.inf if self.layouts == [] else self.spec.copies * (self.tiles + self.ports * PORT_TILES)


@dataclass
class SplitResult:
    cells: list[CellPlan] = field(default_factory=list)
    splits_ranked: int = 0
    cells_laid_out: int = 0
    others: list[SplitResult] = field(default_factory=list)  # the next best complete splits; their cells may be unproven

    @property
    def area(self) -> int:
        return sum(c.spec.copies * c.layout.area for c in self.cells if c.layout)

    @property
    def machines(self) -> int:
        return sum(c.spec.copies * c.machines for c in self.cells)


def _machine_tiles(dag: DagSolution) -> int:
    return sum(s.machine_count * s.machine.width * s.machine.height for s in dag.stages)


def _surplus(cells: list[CellPlan]) -> float:
    """Machine area of the split divided by the area needed if equal machines were shared between all cells."""
    shared: dict[tuple[str, BeaconStrategy], float] = defaultdict(float)
    tiles: dict[str, int] = {}
    for c in cells:
        for s in c.dag.stages:
            shared[s.item_name, c.spec.beacons] += s.exact_machines * c.spec.copies
            tiles[s.item_name] = s.machine.width * s.machine.height
    needed = sum(math.ceil(n - 1e-6) * tiles[item] for (item, _), n in shared.items())
    return sum(c.spec.copies * c.machine_tiles for c in cells) / max(1, needed)


def cell_config(cfg: StudioConfig, spec: CellSpec) -> StudioConfig:
    supply = cfg.supply.model_copy(update={"external_items": sorted({*cfg.supply.external_items, *spec.shipped})})
    return cfg.model_copy(
        update={"target_recipe": spec.recipe, "target_items_per_sec": spec.rate / spec.copies, "more_products": [], "supply": supply,
                **with_loose(cfg, set(spec.shipped) - set(cfg.supply.external_items), spec.item)}
    )


def heavy(stages: list[StagePlan], cfg: StudioConfig) -> list[str]:
    """What is made inside in such amounts that one belt of single pieces would not carry it: it is handed on in stacks."""
    if stack_made(cfg) == 1 or cfg.more_products:
        return []
    belt = BELTS[cfg.belt_tier].items_per_sec * LANE_SAFE
    return sorted(s.item_name for s in stages[:-1] if s.recipe.results[0][2] == "item" and len(s.recipe.results) == 1 and s.required_per_sec * INNER_SLACK > belt)


def _max_internal_demand(whole: DagSolution, targets: dict[str, float]) -> tuple[dict[str, float], dict[str, float]]:
    """For a multi-product factory: `(total_max_internal, biggest_single_consumer)` per item.

    Propagates each root's installed machine capacity down the DAG so shared producers and root-as-ingredient stages
    are sized enough not to be starved by an over-provisioned downstream consumer.
    """
    total: dict[str, float] = defaultdict(float)
    biggest: dict[str, float] = defaultdict(float)
    for s in reversed(whole.stages):
        ext = targets.get(s.item_name, 0.0)
        cap_s = s.output_per_sec_each * s.machine_count
        # A root product is drained freely by its exit, so its machines can run at full installed speed;
        # an internal-only stage runs only as fast as its downstream consumers can take.
        run_rate = cap_s if ext > 0 else min(cap_s, total[s.item_name])
        scale = run_rate / max(1e-9, s.output_per_sec_each)
        for iname, irate_one in (*s.item_inputs_each, *s.fluid_inputs_each):
            total[iname] += irate_one * scale
            biggest[iname] = max(biggest[iname], irate_one * s.exact_machines)
    return dict(total), dict(biggest)


def _measure(
    v: BlueprintVariant, cfg: StudioConfig, stop: Callable[[], bool] | None = None, count: Counter[str] | None = None, spare: float = LIMIT,
) -> float | None:
    """The rate of a cell: from the simulator, from Factorio when it is too close to tell. `spare`: the part of its plan it has to
    make. None: no game and the simulator does not know it. Raises `Stopped` when `stop` says yes: the program is killed then."""
    goal = cfg.target_items_per_sec
    return measure_cell(v, cfg, stop, max(MEASURE_TICKS, ticks_for_rate(goal)), goal * spare, count)


class CellSearch:
    """Finds the cheapest split. `lay_out` is replaceable so tests can run without the Rust engine."""

    def __init__(
        self,
        cfg: StudioConfig,
        seconds_per_cell: float = 2.0,
        seed: int = 1,
        lay_out: Callable[[StudioConfig, BeaconStrategy], list[BlueprintVariant]] | None = None,
        measure: Callable[[BlueprintVariant, StudioConfig], float | None] | None = None,
        stop: Callable[[], bool] | None = None,
        folder: Path | None = None,
    ) -> None:
        self.cfg = cfg
        self.seconds_per_cell = seconds_per_cell
        self.pull_sec = PULL_SEC  # shorter when the whole search has to be quick
        self.least_patience = 0.0  # without any split the search goes on at least this long, also when it has to be quick
        self.seed = seed
        self.timeouts = 0
        self._unlucky: set[str] = set()  # cells the engine gave nothing for in its short time, see `_keep`
        self._lay_out = lay_out or self._lay_out_with_rust
        self.store = None if lay_out else CellStore(folder)
        self._stop = stop
        self.asked: Counter[str] = Counter()  # who measured the cells: "simulator" or "game"
        self._sim_only = judge.is_simulator_only()
        ask = measure or ((lambda v, c: _measure(v, c, self._stop, self.asked)) if oracle_available() or judge.available() else None)

        def quiet(v: BlueprintVariant, c: StudioConfig) -> float | None:  # threads do not inherit "without the game"
            assert ask
            with judge.simulator_only(self._sim_only):
                return ask(v, c)

        self._measure = quiet if ask else None
        # Beacons save machines but take space themselves, so "auto" tries cells both with and without them
        self.beacon_options = (
            [BeaconStrategy.NONE, BeaconStrategy.COMPACT] if cfg.beacon_strategy == BeaconStrategy.AUTO else [cfg.beacon_strategy]
        )
        self.whole = solve_production_dag(cfg, beacon_strategy_override=BeaconStrategy.NONE)
        if thick := heavy(self.whole.stages, cfg):
            self.cfg = cfg.model_copy(update={"stacked": thick})
        self.targets: dict[str, float] = dict(self.whole.targets) if cfg.more_products else {self.whole.stages[-1].item_name: cfg.target_items_per_sec}
        self.target = self.whole.stages[-1].item_name
        self.stages = {s.item_name: s for s in self.whole.stages}
        self.inner_items = [s.item_name for s in self.whole.stages if s.item_name not in self.targets]
        self._max_int, self._biggest_use = _max_internal_demand(self.whole, self.targets) if cfg.more_products else ({}, {})
        self._plans: dict[CellSpec, CellPlan | None] = {}
        self._checked: dict[tuple, bool] = {}
        # Without the game: layouts the simulator does not know (they stay, not checked), and ones it was close to passing
        self._unknown: set[int] = set()
        self._close: dict[CellSpec, tuple[BlueprintVariant, float]] = {}

    def _arriving(self, item: str, shipped: frozenset[str]) -> frozenset[str]:
        """Shipped items that the cell making `item` really uses (nothing upstream of them is crafted in it)."""
        arriving: set[str] = set()
        seen: set[str] = set()
        todo = [item]
        while todo:
            now = todo.pop()
            if now in seen:  # chambers that make nutrients burn them too: without this the way back never ended
                continue
            seen.add(now)
            stage = self.stages[now]
            for name, _ in (*stage.item_inputs_each, *stage.fluid_inputs_each):
                if name in shipped:
                    arriving.add(name)
                elif name in self.stages:
                    todo.append(name)
        return frozenset(arriving)

    def _plan(self, spec: CellSpec) -> CellPlan | None:
        if spec not in self._plans:
            plan = None
            if spec.copies <= 24:
                own = cell_config(self.cfg, spec)
                dag = solve_production_dag(own, beacon_strategy_override=spec.beacons)
                machines = sum(s.machine_count for s in dag.stages)
                # Every item has one belt into a cell and one out of it
                belt = BELTS[self.cfg.belt_tier].items_per_sec * 1.005
                solids = {name for s in dag.stages for name, _ in s.item_inputs_each}
                # A fluid product leaves through a pipe, not a belt (sulfuric acid 100/s found no cell at all)
                piped = dag.stages[-1].recipe.results[0][2] == "fluid"
                # Rows on both sides of the corridor have a belt each (copper for cables above and below): up to two
                lanes = 2 if len(dag.stages) == 2 else 1
                fits = (piped or spec.rate / spec.copies <= belt * stack_in(own, spec.item)) and all(r <= belt * lanes * stack_in(own, i) for i, r in dag.raw_inputs_per_sec.items() if i in solids)
                # Three or more recipes: the free engine, or intermediates made at the head of the corridor (feeders.py)
                # Three or four recipes: also helpers at the head of the producers' belts (patterns.py, chemical science)
                inside = (FEEDERS and feeder_shape(dag.stages)) or helper_shape(dag.stages)
                most = MAX_CELL_MACHINES if len(dag.stages) > 2 and not inside else MAX_PATTERN_MACHINES
                # a silo takes nothing made next to it (silo.py): such a cell would never get a layout
                alone = len(dag.stages) == 1 or not is_silo(dag.stages)
                if alone and fits and machines <= (longest_strip(dag.stages[0]) if len(dag.stages) == 1 else most):
                    plan = CellPlan(spec, dag, machines, _machine_tiles(dag), config=cell_config(self.cfg, spec))
                    known = self.store.load(plan.config, spec.beacons) if self.store else None
                    if known and known[0]:
                        plan.layouts, plan.real_per_sec = known
            self._plans[spec] = plan
        return self._plans[spec]

    def _best_cell(self, item: str, shipped: frozenset[str], laid: bool = False) -> CellPlan | None:
        """Cheapest number of copies for the cell that makes `item`; with `laid` only among finished layouts."""
        stage = self.stages[item]
        arriving = self._arriving(item, shipped)
        best: CellPlan | None = None
        if self.cfg.more_products:
            d_ext = self.targets.get(item, 0.0)
            d_int = max(0.0, stage.required_per_sec - d_ext)
            if d_ext > 0 and d_int <= 1e-9:
                rate = d_ext
            elif d_ext > 0:
                # Both exported on the right edge and consumed internally: guard against over-provisioned consumers
                cap_i = self._max_int.get(item, d_int)
                base = d_ext + d_int * INNER_SLACK
                safe = min(d_ext + cap_i * 1.02, 2.0 * max(d_ext, d_int * INNER_SLACK))
                rate = max(base, safe)
            else:
                base = d_int * INNER_SLACK
                cap_i = self._max_int.get(item, d_int)
                big = self._biggest_use.get(item, d_int)
                belt_cap = BELTS[self.cfg.belt_tier].items_per_sec
                safe = min(cap_i * 1.02, max(base, 2.0 * big * INNER_SLACK)) if (big < d_int * 0.99 and d_int <= belt_cap) else base
                rate = min(max(base, safe), base * 1.2)
        else:
            rate = stage.required_per_sec * (1.0 if item == self.target else INNER_SLACK)
        # A fast machine can take more than a belt brings: then more copies than machines, each with belts of its own
        belt = BELTS[self.cfg.belt_tier].items_per_sec
        solid = [q * stage.exact_machines / (1 if i in self.stages and i not in self.cfg.stacked else stack_in(self.cfg, i)) for i, q in stage.item_inputs_each]
        solid += [stage.required_per_sec / stack_in(self.cfg, item)] if stage.recipe.results[0][2] == "item" else []
        belts = math.ceil(max(solid, default=0.0) * rate / max(1e-9, stage.required_per_sec) / belt)
        options = [(b, max(stage.machine_count, min(24, belts))) for b in self.beacon_options]
        if self.cfg.beacon_strategy == BeaconStrategy.AUTO:
            options.append((BeaconStrategy.SANDWICH, stage.machine_count // TWO_SIDED_FROM))
        for beacons, most in options:
            for copies in range(1, most + 1):
                plan = self._plan(CellSpec(item, stage.recipe.name, arriving, rate, copies, beacons))
                if plan is not None and (plan.layout or not laid) and (best is None or plan.cost < best.cost):
                    best = plan
        return best

    def _split(self, shipped: frozenset[str], laid: bool = False) -> tuple[float, list[CellPlan]]:
        cells: list[CellPlan] = []
        if self.cfg.more_products:
            eff_shipped = shipped | frozenset(self.targets)
            ordered = (*(i for i in self.inner_items if i in shipped), *self.targets)
        else:
            eff_shipped = shipped
            ordered = (*(i for i in self.inner_items if i in shipped), self.target)
        for item in ordered:
            plan = self._best_cell(item, eff_shipped, laid)
            if plan is None:
                return math.inf, []
            cells.append(plan)
        penalty = 1.0 + max(0.0, _surplus(cells) - MAX_SURPLUS) * 2.0
        return sum(c.cost for c in cells) * penalty, cells

    def _candidate_splits(self) -> list[frozenset[str]]:
        n = len(self.inner_items)
        if n <= MAX_EXHAUSTIVE_ITEMS:
            return [frozenset(c) for k in range(n + 1) for c in combinations(self.inner_items, k)]
        # Too many to list: climb from random splits by shipping or inlining one item at a time
        rng = random.Random(self.seed)
        seen: dict[frozenset[str], float] = {}

        def cost(s: frozenset[str]) -> float:
            if s not in seen:
                seen[s] = self._split(s)[0]
            return seen[s]

        starts = [frozenset(self.inner_items)]
        starts += [frozenset(i for i in self.inner_items if rng.random() < 0.6) for _ in range(6)]
        for cur in starts:
            while True:
                better = min((cur ^ {i} for i in self.inner_items), key=cost)
                if cost(better) >= cost(cur):
                    break
                cur = better
        return list(seen)

    def run(
        self,
        max_seconds: float = 60.0,
        on_progress: Callable[[int], None] | None = None,
        stop: Callable[[], bool] = lambda: False,
        on_simple: Callable[[SplitResult], None] | None = None,
        usable: Callable[[list[CellPlan]], bool] = lambda _: True,
    ) -> SplitResult | None:
        """Lay out cells of the best-looking splits until the best one consists of finished layouts only.

        When time runs out, the best split that is already complete wins; until there is one, time is extended.
        """
        candidates = self._candidate_splits()
        start = time.perf_counter()
        laid_out = 0
        shown = False  # a first complete split was handed to on_simple
        retried: set[CellSpec] = set()  # cells laid out a second time after the first gave nothing
        with ThreadPoolExecutor(PARALLEL_CELLS) as pool:
            # First a split that is easy to build and proven in Factorio. Whatever happens later, it can be used.
            simple = frozenset(self.inner_items)
            while not stop() and time.perf_counter() - start < max_seconds / 2:
                cells = self._split(simple)[1]
                missing = [c for c in cells if c.layouts is None]
                if not cells:
                    break
                if missing:
                    self._lay_out_all(missing[:PARALLEL_CELLS], pool)
                    laid_out += len(missing[:PARALLEL_CELLS])
                elif not all(c.layouts for c in cells):
                    break  # nothing was found for one of them
                elif self._all_work_in_game(cells):
                    if on_simple and usable(cells):
                        shown = True
                        on_simple(SplitResult(cells, len(candidates), laid_out))
                    break
                if on_progress:
                    on_progress(laid_out)
            while True:
                self._learn()
                ranked = sorted((self._split(s) for s in candidates), key=lambda t: t[0])
                ranked = [(cost, cells) for cost, cells in ranked if math.isfinite(cost)]
                complete = sorted((t for t in (self._split(s, laid=True) for s in candidates) if math.isfinite(t[0])), key=lambda t: t[0])
                good = [cells for _, cells in complete if self._usable(cells, usable)]
                done = good[0] if good else None
                if done and on_simple and not shown:
                    shown = True
                    on_simple(SplitResult(done, len(candidates), laid_out))
                # Without any complete split there is nothing to fall back on, so the search may take longer
                if done:
                    patience = max_seconds * _worth_waiting(ranked[0][0] if ranked else math.inf, next(cost for cost, cells in complete if cells is done))
                else:
                    patience = max(max_seconds * NO_SPLIT_PATIENCE, self.least_patience)
                timeout = time.perf_counter() - start > patience
                if stop():
                    return None
                nothing_open = all(c.layouts is not None for _, cells in ranked for c in cells)
                if timeout or nothing_open or (done and ranked[0][1] == done):
                    if done is None:
                        # A cell without any layout may only have been unlucky: the engine starved by other work, for one.
                        # While time is left, each is laid out once more with another seed (4.7.1 gave up after 9 of 120 s).
                        again = {} if timeout else {c.spec: c for c in self._plans.values() if c is not None and c.layouts == [] and c.spec not in retried}
                        if not again:
                            if self._take_close():
                                continue
                            return None
                        self.seed += 1
                        for c in again.values():
                            retried.add(c.spec)
                            c.layouts = None
                        continue
                    if self._all_work_in_game(done):
                        others = [SplitResult(c) for c in good[1:]]
                        return SplitResult(done, len(candidates), laid_out, others[:OTHER_SPLITS])
                    continue  # a weak layout was dropped, so the ranking changed
                todo: dict[CellSpec, CellPlan] = {}
                for _, cells in ranked:
                    todo.update({c.spec: c for c in cells if c.layouts is None})
                    if len(todo) >= PARALLEL_CELLS:
                        break
                batch = list(todo.values())[:PARALLEL_CELLS]
                self._lay_out_all(batch, pool)
                laid_out += len(batch)
                if on_progress:
                    on_progress(laid_out)

    def _lay_out_all(self, plans: list[CellPlan], pool: ThreadPoolExecutor) -> None:
        for plan, layouts in zip(plans, pool.map(lambda p: self._lay_out(cell_config(self.cfg, p.spec), p.spec.beacons), plans)):
            plan.layouts = layouts
            self._keep(plan)

    def _keep(self, plan: CellPlan) -> None:
        """Kept for the next search, but not when the engine was stopped, broke down or ran out of time: the plain row that is
        left then (742 tiles instead of 266) was read back every time after, and the engine never got another chance."""
        if self.store and plan.layouts and _cell_key(plan.config, plan.spec.beacons) not in self._unlucky:
            self.store.save(plan.config, plan.spec.beacons, plan.layouts, plan.real_per_sec)

    def _learn(self) -> None:
        """Expect from cells not laid out yet what similar ones have turned out to need. Failures count as three times the space."""
        seen: dict[tuple[bool, int], list[float]] = defaultdict(list)
        plans = [p for p in self._plans.values() if p is not None]
        for p in plans:
            if p.layouts is not None:
                seen[p.kind].append(p.layouts[0].occupied_tiles / p.first_guess if p.layouts else 3.0)
        for p in plans:
            if p.layouts is None and seen[p.kind]:
                known = seen[p.kind]
                p.experience = (1.0 + sum(known)) / (1 + len(known))

    def _usable(self, cells: list[CellPlan], check: Callable[[list[CellPlan]], bool]) -> bool:
        key = tuple((c.spec, c.layout.variant_id if c.layout else "", c.layout.area if c.layout else 0) for c in cells)
        if key not in self._checked:
            self._checked[key] = check(cells)
        return self._checked[key]

    def refine(self, split: SplitResult, seconds: float) -> None:
        """Spend more time on the cells that were chosen; a tighter layout counts only when it works in Factorio."""
        plans = [c for c in split.cells if c.layout]

        def again(c: CellPlan) -> list[BlueprintVariant]:
            fresh = self._lay_out_with_rust(cell_config(self.cfg, c.spec), c.spec.beacons, seconds, self.seed + 100)
            return sorted((v for v in (pulled(c.layout, c.config), *fresh) if has_ports(v, c.config, c.dag)), key=lambda v: v.occupied_tiles) if c.layout else fresh

        with ThreadPoolExecutor(PARALLEL_CELLS) as pool:
            better = list(pool.map(again, plans))
        for c, layouts in zip(plans, better):
            if c.layout and layouts and layouts[0].occupied_tiles < c.layout.occupied_tiles * 0.99:
                c.layouts = [layouts[0], *(c.layouts or [])]
                c.real_per_sec = None
        while not self._all_work_in_game(split.cells):
            pass  # a layout that failed was dropped, the proven one comes next
        self._take_close()  # without the game a cell kept only for want of a better one stays

    def turned(self, split: SplitResult, stop: Callable[[], bool] = lambda: False) -> dict[int, list[BlueprintVariant]]:
        """`id(plan)` -> the chosen cells with some of their belts running the other way, all proven in Factorio."""
        if self.store is None or self._measure is None or stop():
            return {}
        wanted: list[tuple[CellPlan, Piece]] = []
        for c in split.cells:
            if c.layout and len(c.dag.stages) <= 2 and not careful(c.dag.stages):
                now = c.piece
                fit = [p for p in turned_pieces(c.dag.stages, c.config) if _space(p) <= _space(now) * 1.06]
                wanted += [(c, p) for p in sorted(fit, key=_space)[:TURNED_LAYOUTS]]
        measure = self._measure

        def proven(w: tuple[CellPlan, Piece]) -> BlueprintVariant | None:
            with judge.simulator_only(self._sim_only):
                c, piece = w
                v = None if stop() else _fed(piece, c.dag, c.config)
                if v is None:
                    return None
                joined = make_piece(v, c.config)  # with its exits led together, like the chosen one
                if _same_ports(c.piece, joined) is None or _space(joined) > _space(c.piece) * 1.06:
                    return None
                real = measure(v, c.config) if works_with_one_lane(v, c.config) else None
                return v if real is not None and judge.reaches(real, c.spec.rate / c.spec.copies, c.config.target_recipe) else None

        with ThreadPoolExecutor(PARALLEL_CELLS) as pool:
            made = list(pool.map(proven, wanted))
        good: dict[int, list[BlueprintVariant]] = defaultdict(list)
        for (c, _), v in zip(wanted, made):
            if v is not None:
                good[id(c)].append(v)
        return good

    def other_layouts(self, split: SplitResult, seconds: float, stop: Callable[[], bool] = lambda: False) -> dict[int, list[BlueprintVariant]]:
        """`id(plan)` -> other layouts of chosen cells that work in Factorio: tighter ones and ones of another shape."""
        plans = [c for c in split.cells if c.layout]
        big = sorted((c for c in plans if c.machines >= 3), key=lambda c: -c.spec.copies * c.tiles)[:PARALLEL_CELLS]
        with ThreadPoolExecutor(PARALLEL_CELLS) as pool:
            fresh = pool.map(lambda c: self._lay_out_with_rust(cell_config(self.cfg, c.spec), c.spec.beacons, seconds, self.seed + 200), big)
            made = {id(c): layouts for c, layouts in zip(big, fresh)}
            wanted: list[tuple[CellPlan, BlueprintVariant]] = []
            for c in plans:
                assert c.layout
                shapes = {_shape_of(c.layout, c.config)}
                pool_of = sorted([*made.get(id(c), []), *(c.layouts or [])[1:]], key=lambda v: v.occupied_tiles)
                for v in pool_of:
                    shape = _shape_of(v, c.config)
                    if shape not in shapes and v.occupied_tiles <= c.layout.occupied_tiles * 1.12 and len(shapes) <= OTHER_LAYOUTS:
                        shapes.add(shape)
                        wanted.append((c, v))
            if stop() or self._measure is None:
                return {}
            measure = self._measure
            rates = list(pool.map(lambda w: measure(w[1], w[0].config), wanted))
        good: dict[int, list[BlueprintVariant]] = defaultdict(list)
        for (c, v), real in zip(wanted, rates):
            if real is not None and judge.reaches(real, c.spec.rate / c.spec.copies, c.config.target_recipe):
                good[id(c)].append(v)
        return good

    def proven(self, split: SplitResult) -> bool:
        """Do all cells of this split reach their rate in Factorio?"""
        return self._all_work_in_game(split.cells)

    def _all_work_in_game(self, cells: list[CellPlan]) -> bool:
        """Measure cells that were not measured yet and drop layouts that miss their rate."""
        if self._measure is None:
            return True
        ok = True
        new = [(c, c.layouts) for c in cells if c.real_per_sec is None and c.layouts and id(c.layouts[0]) not in self._unknown]
        measure = self._measure
        with ThreadPoolExecutor(PARALLEL_CELLS) as pool:
            rates = list(pool.map(lambda n: measure(n[1][0], n[0].config), new))
        for (c, layouts), real in zip(new, rates):
            goal = c.spec.rate / c.spec.copies
            if real is None:
                self._unknown.add(id(layouts[0]))
            elif not judge.reaches(real, goal, c.config.target_recipe):
                dropped = layouts.pop(0)
                if judge.alone() and judge_verdict(real, goal) == "close":
                    best = self._close.get(c.spec)
                    if best is None or dropped.occupied_tiles < best[0].occupied_tiles:
                        self._close[c.spec] = dropped, real
                ok = False
            else:
                c.real_per_sec = real
            self._keep(c)
        return ok

    def _take_close(self) -> bool:
        """Without the game: when nothing else makes a factory, a cell that was close to its rate is better than none."""
        back = [(spec, v, real) for spec, (v, real) in self._close.items() if (p := self._plans.get(spec)) is not None and not p.layouts]
        self._close.clear()
        for spec, v, real in back:
            plan = self._plans[spec]
            assert plan is not None
            plan.layouts, plan.real_per_sec = [v], real
        return bool(back)

    def _lay_out_with_rust(self, cfg: StudioConfig, beacons: BeaconStrategy, seconds: float = 0.0, seed: int = 0) -> list[BlueprintVariant]:
        strips = _strip_layouts(cfg, beacons)
        dag = solve_production_dag(cfg, beacon_strategy_override=beacons)
        # the engine knows nothing of spoilage, of silos, nor of a splitter that parts two products
        if careful(dag.stages) or two_results.fits(dag.stages) or is_silo(dag.stages) or sum(s.machine_count for s in dag.stages) > MAX_CELL_MACHINES:
            return [v for v in strips if works_with_one_lane(v, cfg)]
        workers = max(1, self.cfg.cpu_workers // PARALLEL_CELLS)
        better_only = seconds > 0  # it has a layout already, from `refine`: finding no better one is no bad luck
        seconds, seed, key = seconds or self.seconds_per_cell, seed or self.seed, _cell_key(cfg, beacons)
        good: list[BlueprintVariant] = []
        for sec, luck in ((seconds, seed), (max(SECOND_TRY_SEC, seconds), seed + 1)):
            try:
                variants, _ = run_rust_vlsi(cfg, beacons, "optimize_space", int(sec * 1000), workers, luck, "Cell", self._stop)
            except subprocess.TimeoutExpired:
                self.timeouts += 1  # the engine got stuck on this cell only, the others are fine
                if not better_only:
                    self._unlucky.add(key)
                return [v for v in strips if works_with_one_lane(v, cfg)]
            good = [v for v in variants if surface_only(v.entities, cfg) and not v.flow_problems and v.items_per_sec >= cfg.target_items_per_sec * MIN_RATE_SHARE]
            if good or better_only or self._stop():
                break
        if good:
            self._unlucky.discard(key)
        elif not better_only:
            self._unlucky.add(key)
        for v in good:
            v.occupied_tiles = _space(make_piece(v, cfg))
            if dag.stages[-1].item_name in cfg.stacked:
                v.entities = in_stacks(v.entities, dag.stages[-1].item_name)
        good.sort(key=lambda v: v.occupied_tiles)
        for v in good[:2]:
            less = thinned(v.entities, dag.stages, cfg)
            if len(less) < len(v.entities):
                fewer = resized(v, less).model_copy(update={"variant_id": f"{v.variant_id} thin"})
                good.insert(0, fewer.model_copy(update={"occupied_tiles": _space(make_piece(fewer, cfg))}))
        if self._stop():  # nobody waits for these any more, and what was not finished is not kept
            self._unlucky.add(key)
            return [v for v in strips if works_with_one_lane(v, cfg)]
        strips = [v for v in (pulled(v, cfg, self.pull_sec, self._stop) for v in strips) if has_ports(v, cfg, dag)]
        open_ones = [v for v in (pulled(v, cfg, self.pull_sec, self._stop) for v in good[:MAX_LAYOUTS]) if _connectable(v, cfg, dag, workers)]
        if self._stop():
            self._unlucky.add(key)
        return sorted((v for v in strips + open_ones if works_with_one_lane(v, cfg) and enough_belts(v, cfg, dag)), key=lambda v: v.occupied_tiles)


def _cell_key(cfg: StudioConfig, beacons: BeaconStrategy) -> str:
    return f"{beacons.value} {cfg.model_dump_json()}"


def enough_belts(v: BlueprintVariant, cfg: StudioConfig, dag: DagSolution) -> bool:
    """Does every raw item have as many entries as it needs belts? A cell may take more than one belt of an item."""
    belt = BELTS[cfg.belt_tier].items_per_sec * 1.005
    entries = Counter(q.item for q in make_piece(v, cfg).inputs if q.kind == "item")  # fluids come through pipes
    return all(r <= belt * stack_in(cfg, i) * entries[i] for i, r in dag.raw_inputs_per_sec.items() if i in entries)


def has_ports(v: BlueprintVariant, cfg: StudioConfig, dag: DagSolution) -> bool:
    """Is there an entry for everything the cell needs and an exit for everything it makes?"""
    piece = make_piece(v, cfg)
    leaves = {dag.stages[-1].item_name, *dag.byproducts_per_sec} - STAYS
    return set(dag.raw_inputs_per_sec) <= {q.item for q in piece.inputs} and leaves <= {q.item for q in piece.outputs}


def _connectable(v: BlueprintVariant, cfg: StudioConfig, dag: DagSolution, workers: int) -> bool:
    """Can belts and pipes from outside reach every port? Some layouts have an entry walled in by their own machines."""
    try:
        cell = CellLayout(dag.stages[-1].item_name, 1, make_piece(v, cfg), cfg.target_items_per_sec, dag.raw_inputs_per_sec, v.items_per_sec, dag.byproducts_per_sec)
        return bool(Assembler([cell], cfg).solve(0.5, workers, enough=1))
    except NoPort:
        return False
    except Unbuildable:
        return True  # needs two belts of something: says nothing about the layout


def pulled(v: BlueprintVariant, cfg: StudioConfig, seconds: float = PULL_SEC, stop: Callable[[], bool] = lambda: False) -> BlueprintVariant:
    """The same cell pulled together, when that makes it take less space in a puzzle."""
    def space(entities: list[PlacedEntity]) -> int:
        return _space(make_piece(resized(v, entities), cfg))

    def ends(entities: list[PlacedEntity]) -> list[list[str]]:
        return [sorted(p["name"] for p in side) for side in _detect_io_ports(resized(v, entities), cfg)]

    before = ends(v.entities)
    def same(entities: list[PlacedEntity]) -> bool:
        return ends(entities) == before and works_with_one_lane(resized(v, entities), cfg)

    def ports(entities: list[PlacedEntity]) -> list[tuple[tuple[int, int], str]]:
        return [((p["x"], p["y"]), p["name"]) for side in _detect_io_ports(resized(v, entities), cfg) for p in side]

    entities = unfolded(compact(unfolded(v.entities, same, ports), seconds, 1, 4, same, space, stop), same, ports)
    if entities is v.entities:
        return v
    return resized(v, entities).model_copy(update={"variant_id": f"{v.variant_id} pulled", "occupied_tiles": space(entities)})


def _shape_of(v: BlueprintVariant, cfg: StudioConfig) -> tuple[int, int]:
    p = make_piece(v, cfg)
    return min(p.width, p.height), max(p.width, p.height)


def _worth_waiting(expected: float, finished: float) -> float:
    """How many times the usual time to look for splits. Time that ran out a moment too early left processing units with the
    only finished split: 2068 tiles instead of 1320."""
    return WAIT_FOR_CHEAPER if expected < MUCH_CHEAPER * finished else 1.0


def _space(p: Piece) -> int:
    """What a piece takes up in a puzzle: its neighbours can use about half of the corners it leaves free."""
    return (p.width * p.height + sum(row.bit_count() for row in p.rows)) // 2


def _strip_pieces(cfg: StudioConfig, beacons: BeaconStrategy) -> tuple[StudioConfig, DagSolution, list[Piece]]:
    """Cells in straight rows, still without feed lines: those take the engine, and long rows need them for a few only."""
    if beacons == BeaconStrategy.NONE:  # else "auto" put beacons in, and the cell was kept as one without them
        cfg = cfg.model_copy(update={"beacon_strategy": beacons})
    dag = solve_production_dag(cfg, beacon_strategy_override=beacons)
    if is_silo(dag.stages):
        return cfg, dag, silo_pieces(dag.stages, cfg, joined=True)
    if careful(dag.stages):
        return cfg, dag, row_pieces(dag.stages, cfg, joined=True)
    if two_results.fits(dag.stages):  # other shapes would leave both products on one belt
        return cfg, dag, pattern_pieces(dag.stages, cfg)[:6]
    if len(dag.stages) > 2:
        return cfg, dag, [*(feeder_pieces(dag.stages, cfg) if FEEDERS else []), *pattern_pieces(dag.stages, cfg)[:4]]
    strips = strip_pieces(dag.stages[0], cfg, beacons)[:3] if len(dag.stages) == 1 else []
    return cfg, dag, [*sandwich_pieces(dag.stages, cfg, joined=True)[:2], *beacon_pair_pieces(dag.stages, cfg), *pattern_pieces(dag.stages, cfg)[:4],
                      *strips, *row_pieces(dag.stages, cfg, joined=True, most=2)]


def _strip_layouts(cfg: StudioConfig, beacons: BeaconStrategy) -> list[BlueprintVariant]:
    """Cells in straight rows, with feed lines so they can be measured on their own."""
    cfg, dag, pieces = _strip_pieces(cfg, beacons)
    return [v for v in (_fed(piece, dag, cfg) for piece in pieces) if v is not None]


def stacked_patterns(cfg: StudioConfig) -> list[Piece]:
    """People's rows for a share of the goal, copies one above another: when one corridor's belts cannot carry it all
    (28.5 circuits a second on yellow belts need two belts out)."""
    out = []
    for n in (2, 3, 4):
        sub = cfg.model_copy(update={"target_items_per_sec": cfg.target_items_per_sec / n})
        pieces = [p for p in pattern_pieces(solve_production_dag(sub).stages, sub, tight=True)[:2] if on_sides(p)]
        if pieces:
            out.append(stack(pieces[0], n, pieces[0].height))
    return sorted(out, key=lambda p: p.width * p.height)[:2]


def own_pieces(dag: DagSolution, cfg: StudioConfig) -> list[Piece]:
    """The pieces of the shapes people build, as they are made, before any feed lines: for a factory of one cell."""
    stages = dag.stages
    if is_silo(stages):
        return silo_pieces(stages, cfg)
    if egg_farm.is_egg_farm(stages[-1].recipe.name):
        return egg_farm.farm_pieces(cfg)
    if careful(stages):
        return row_pieces(stages, cfg)
    if any(loop_items(s.recipe) for s in stages):
        return loop_pieces(stages, cfg)
    if two_results.fits(stages):
        return pattern_pieces(stages, cfg, tight=True)[:4]
    if len(stages) > 2:
        return [*tower_pieces(stages, cfg), *chain_pieces(stages, cfg)[:2], *beacon_chain_pieces(stages, cfg), *(feeder_pieces(stages, cfg) if FEEDERS else []), *pattern_pieces(stages, cfg, tight=True)[:4]]
    if len(stages) == 1:
        return [*fluid_pieces(stages, cfg), *fluid_row_pieces(stages, cfg), *sandwich_pieces(stages, cfg), *stacked_pieces(cfg)[:2], *pattern_pieces(stages, cfg, tight=True)[:4], *strip_pieces(stages[0], cfg, cfg.beacon_strategy)[:3], *row_pieces(stages, cfg)]
    return [*sandwich_pieces(stages, cfg), *beacon_pair_pieces(stages, cfg, joined=False), *stacked_pieces(cfg)[:2], *pattern_pieces(stages, cfg, tight=True)[:4], *stacked_patterns(cfg), *row_pieces(stages, cfg)]


def _fed(piece: Piece, dag: DagSolution, cfg: StudioConfig) -> BlueprintVariant | None:
    """A piece with its own feed lines and exit, so that it can be measured."""
    if dag.stages[-1].item_name in cfg.stacked:
        piece = replace(piece, entities=in_stacks(piece.entities, dag.stages[-1].item_name))
    cell = CellLayout(dag.stages[-1].item_name, 1, piece, cfg.target_items_per_sec, dag.raw_inputs_per_sec, cfg.target_items_per_sec, dag.byproducts_per_sec)
    try:
        factories = Assembler([cell], cfg).solve(1.0, enough=1)
    except Unbuildable:
        return None
    if not factories:
        return None
    v = factory_variant(factories[0], [cell], [dag], cfg, "Strip")
    v.occupied_tiles = _space(make_piece(v, cfg))  # as a puzzle takes it: feed lines that cannot be peeled off count too
    return v
