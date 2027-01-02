"""The search for one module: a puzzle of cells, its second stage and its proof in the game."""

from __future__ import annotations

from pathlib import Path

from collections import Counter
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, Future, ProcessPoolExecutor, wait
from dataclasses import dataclass
import math
import os
import subprocess
import time
from typing import Any

from bp_studio.assemble import BARE, Assembler, CellLayout, Factory, Unbuildable, bare_factory, factory_variant, surface_only
from bp_studio.auditor import audit_variant
from bp_studio.catalog import BELTS, loop_items, stack_in
from bp_studio.cells import NO_SPLIT_PATIENCE, CellPlan, CellSearch, SplitResult, own_pieces
from bp_studio.models import BeaconStrategy, BlueprintVariant, CellInfo, StudioConfig
from bp_studio.multi import (
    REQUIRE_BACKUP_ISOLATION,
    all_reach,
    check_backup_static,
    exits_side_by_side,
    is_multi,
    note_products,
    orders_of,
    planned_rates,
    variant_worst_share,
    verify_backup_in_factorio,
)
from bp_studio.modules import clean, pull, stack
from bp_studio.judge import worth_testing
from bp_studio import judge
from bp_studio.oracle import best_known, game_notes, ticks_for_rate, verify_variants_in_factorio
from bp_studio.balance import flows
from bp_studio.egg_farm import is_egg_farm
from bp_studio.pieces import Piece, make_piece
from bp_studio.planner import DagSolution, _short, solve_production_dag
from bp_studio.refinery import is_refinery_recipe, refinery_pieces
from bp_studio.rows_engine import _worker_explore_path
from bp_studio.sandwich import BELT_TILES, on_sides, stack as copies_of
from bp_studio.silo import is_silo
from bp_studio.scoring import score_variant
from bp_studio.search_state import (
    LONG_WARMUP_TICKS,
    PROOF_TICKS,
    PULL_SEC,
    WARMUP_TICKS,
    ContinuousSimJob,
    SearchBase,
    _diagnose_variant,
    _pulled_gain,
    _take,
    _thin_history,
    size_of,
)

CELLS_SEC = 40.0
REFINE_SEC = 6.0
NEW_CELLS_SEC = 10.0  # second stage: time for tighter layouts of the chosen cells
TIGHTEN_SEC = 45.0  # this is polishing: every percent counts
TIGHTEN_PATIENCE = 12.0  # scaled with the time limit, but never below two turns (`patience_for`)
TIGHTEN_LEAST = 4.0
ONE_PIECE_SEC = 5.0  # a puzzle of one cell has little to move: its first turns find nearly everything
PATIENT = 15.0  # from this "when to stop" on the player asked for a thorough search: no stage is cut short
FRESH_STARTS = 4  # new puzzles to pull together next to the polished one, two seconds each
SIMULATED = 12  # puzzles looked at before the test in the game, smallest first
MIN_COPIES_TO_ADD = 2
MIN_PUZZLE_SEC = 20.0  # a puzzle improves in rarer steps than the other engines
FIRST_STARTS = 5  # with six starts the results of two factories were 0.5% and 1.6% smaller on average, in the same time
MAX_SNAPS = 80  # layouts from the way of a search that are kept


def to_measure(found: list[BlueprintVariant], most: int = 4) -> list[BlueprintVariant]:
    """The puzzles that go to Factorio: the smallest ones and the loosest one (`found` is smallest first).

    Pulling together can cost speed in the game. Green circuits with beacons: tightened to 986 tiles they made 79/s, the
    puzzle before it 92/s on 1044 tiles. Without that one among the measured the search added machines: 1254 tiles.
    """
    return found[:most] if len(found) <= most else [*found[: most - 1], found[-1]]


@dataclass(frozen=True)
class Patience:
    """How long the stages of the puzzle go on without a gain, and how many new puzzles the second one adds."""

    puzzle: float
    tighten: float
    fresh: int


def patience_for(window: float, pace: float, pieces: int) -> Patience:
    """`window`: the player's "when to stop", 0 = only Stop or the time limit. `pace`: share of the usual time."""
    thorough = window == 0 or window >= PATIENT
    one = pieces == 1 and not thorough
    return Patience(
        puzzle=max((ONE_PIECE_SEC if one else MIN_PUZZLE_SEC) * pace, window),
        tighten=TIGHTEN_PATIENCE if thorough else TIGHTEN_LEAST if one else max(TIGHTEN_LEAST, TIGHTEN_PATIENCE * pace),
        fresh=1 if one else FRESH_STARTS,
    )


class _Puzzle:
    """The cells of one split, ready to be assembled again and again."""

    def __init__(self, split: SplitResult, cfg: StudioConfig, others: dict[int, list[BlueprintVariant]] | None = None, second_stage: bool = False, mixers: bool = False) -> None:
        self.cfg = cfg
        self.variants = others or {}  # by `id` of the cell plan
        chosen = [c for c in split.cells if c.layout]
        self.plans = chosen
        self.dags = [c.dag for c in chosen]
        self.cells = [
            CellLayout(c.spec.item, c.spec.copies, c.piece, c.spec.rate / c.spec.copies, c.dag.raw_inputs_per_sec, c.layout.items_per_sec,
                       c.dag.byproducts_per_sec, others=[make_piece(v, c.config) for v in (others or {}).get(id(c), [])])
            for c in chosen
            if c.layout
        ]
        self.infos = [
            CellInfo(
                item_name=c.spec.item, copies=c.spec.copies, machine_count=sum(e.role == "primary" for e in c.layout.entities) if c.layout else c.machines,
                made_by="strip" if c.layout and c.layout.algorithm == "puzzle" else "block",
            )
            for c in chosen
        ]
        self.second_stage = second_stage
        self.solver = Assembler(self.cells, cfg, mixers=mixers)  # raises Unbuildable

    def solve(
        self, seconds: float, workers: int, seed: int, start: Factory | None = None, tighten: bool = False, stop: Callable[[], bool] | None = None
    ) -> tuple[Factory, BlueprintVariant] | None:
        """The smallest factory found in this time, going on from `start`, also as a blueprint."""
        found = self.solver.solve(seconds, workers, seed, start, tighten=tighten, stop=stop)
        if not found:
            return None
        return found[0], self.blueprint(found[0])

    def blueprint(self, f: Factory) -> BlueprintVariant:
        v = factory_variant(f, self.cells, self.dags, self.cfg, f"Cell puzzle {f.area}")
        v.cells = self.infos
        return v

    def bare(self) -> list[BlueprintVariant]:
        """A factory of one cell without the lanes along the walls: its belts start right at its edge, as people build."""
        if len(self.cells) != 1 or is_multi(self.cfg):
            return []
        c = self.cells[0]
        out = []
        try:
            fresh = own_pieces(self.plans[0].dag, self.plans[0].config)
        except Exception:  # noqa: BLE001 - a shape that cannot be made is simply not offered
            fresh = []
        for piece in [c.piece, *c.others, *fresh]:
            f = bare_factory(c, piece, BELTS[self.cfg.belt_tier].belt_name)
            if f is not None and surface_only(f.entities, self.cfg):
                v = factory_variant(f, self.cells, self.dags, self.cfg, f"One cell {f.area}")
                v.strategy_tag = f"auto|{BARE}|med|s4"
                v.path_tagline = "one cell, belts start at its edge"
                v.cells = self.infos
                out.append(v)
        return out


MAX_COPIED = 16  # copies of a row in one factory
COPIED_TRIES = 4  # numbers of copies tried: fewer and longer rows need fewer belts, more and shorter ones may be smaller
WHOLE_PATTERN_MACHINES = 120  # the most machines a shape people build is tried for, as one piece of the whole factory


def copied_rows(dag: DagSolution, cfg: StudioConfig) -> list[Piece]:
    """An order too large for one piece: the piece for a share of it, copies one above another, each with belts of its own.

    A row is made in a moment and is about as small as the whole search gets, but only for what its belts carry and up to
    `WHOLE_PATTERN_MACHINES`. Beyond that puzzles of cells took over: 73 flamethrowers a second on 6035 tiles instead of 3456."""
    if is_silo(dag.stages) or is_egg_farm(cfg.target_recipe) or len(dag.stages) > 2 or is_multi(cfg) or any(loop_items(s.recipe) for s in dag.stages):
        return []
    machines = sum(s.machine_count for s in dag.stages)
    first = max(2, math.ceil(machines / WHOLE_PATTERN_MACHINES))
    out: list[Piece] = []
    found = 0
    for n in range(first, MAX_COPIED + 1):
        sub = cfg.model_copy(update={"target_items_per_sec": cfg.target_items_per_sec / n})
        plan = solve_production_dag(sub)
        fit = [p for p in own_pieces(plan, sub) if on_sides(p) and _carries(p, plan, sub)]
        if fit:
            one = min(fit, key=lambda p: p.width * p.height + BELT_TILES * (len(p.inputs) + len(p.outputs)))  # every copy has belts of its own
            out.append(copies_of(one, n, one.height))
            found += 1
            if found == COPIED_TRIES:
                break
    return out


def whole_patterns(cfg: StudioConfig) -> list[BlueprintVariant]:
    """Shapes people build that hold the whole factory in one piece, with every belt starting right at its edge.

    People build 30 green circuits per second as one block of fifty machines; the search would make modules of it.
    """
    dag = solve_production_dag(cfg)
    if is_refinery_recipe(cfg.target_recipe):
        pieces = refinery_pieces(dag.stages[-1], cfg)
    else:
        pieces = own_pieces(dag, cfg) if sum(s.machine_count for s in dag.stages) <= WHOLE_PATTERN_MACHINES else []
        if not any(_carries(p, dag, cfg) for p in pieces):
            pieces = copied_rows(dag, cfg)
    out = []
    for piece in pieces:
        # belts too small, or machines that would wait for what is made for them (on an egg farm they should: no egg may wait)
        if not _carries(piece, dag, cfg) or not is_egg_farm(cfg.target_recipe) and any(f.users_too_many for f in flows(piece.entities, cfg)):
            continue
        cell = CellLayout(dag.stages[-1].item_name, 1, piece, cfg.target_items_per_sec, dag.raw_inputs_per_sec, cfg.target_items_per_sec, dag.byproducts_per_sec)
        f = bare_factory(cell, piece, BELTS[cfg.belt_tier].belt_name)
        if f is None or not surface_only(f.entities, cfg):
            continue
        v = factory_variant(f, [cell], [dag], cfg, f"One piece {f.area}")
        v.strategy_tag = f"auto|{BARE}|med|s4"
        v.path_tagline = "one piece as people build it, belts start at its edge"
        out.append(v)
    # Same size twice (18x12 and 18x12) would waste a place; prefer fewer extra belts when equal (4.14.7)
    from bp_studio.feeds import extra_belts

    seen: set[tuple[int, int]] = set()
    unique = []
    for v in sorted(out, key=lambda v: (v.area, extra_belts(v))):
        size = (v.tile_width, v.tile_height)
        if size not in seen and (size[1], size[0]) not in seen:
            seen.add(size)
            unique.append(v)
    return unique


def _carries(piece: Piece, dag: DagSolution, cfg: StudioConfig) -> bool:
    """Whether the belts that come in and go out can carry what is needed at all (one yellow belt out holds 15 a second)."""
    lane = BELTS[cfg.belt_tier].items_per_sec / 2
    tiles: dict[tuple[int, int], int] = {}
    for q in piece.inputs:
        if q.kind == "item":
            tiles[q.tile] = tiles.get(q.tile, 0) + 1
    thick = {i: stack_in(cfg, i) for i in dag.raw_inputs_per_sec}
    room: dict[str, float] = {}
    for q in [*piece.inputs, *piece.outputs]:
        if q.kind == "item":
            room[q.item] = room.get(q.item, 0.0) + (lane if q.lane or tiles.get(q.tile, 1) > 1 else 2 * lane) * thick.get(q.item, 1)
    want = {**dag.raw_inputs_per_sec, dag.stages[-1].item_name: cfg.target_items_per_sec}
    return all(room.get(i, math.inf) >= r * 0.98 for i, r in want.items() if i in room)


class ModuleSearch(SearchBase):
    """The search for one module: a puzzle of cells, its second stage and its proof in the game."""

    @staticmethod
    def _record(sim: ContinuousSimJob, best_map: dict[str, BlueprintVariant], improved: bool, idle_sec: float, by: str = "") -> None:
        """Publish the current best layouts and one chart point. `by` is the tool to thank. Call it with `sim.lock` held."""
        cfg = sim.req.config

        def missed(v: BlueprintVariant) -> bool:  # tested, and too slow
            rate = judge.rate_of(v)
            return rate is not None and not is_multi(cfg) and not judge.reaches(rate, min(cfg.target_items_per_sec, v.items_per_sec), cfg.target_recipe)

        vs = sorted(best_map.values(), key=lambda x: (missed(x), x.score))
        if not vs:
            return
        top = vs[0]
        sim.note_areas(vs)
        sim.note_ways(best_map)
        sim.elapsed_sec = round(time.perf_counter() - sim.started_at, 2)
        sim.best_eff = top.score_breakdown.efficiency if top.score_breakdown else 0.0
        sim.best_area = top.area
        sim.best_ips = top.items_per_sec
        sim.best_power_mw = top.power_mw
        sim.stagnation_sec = round(idle_sec, 2)
        snap = max(sim.snaps, default=0)
        if not snap or sim.snaps[snap] is not top:
            snap += 1
            sim.snaps[snap] = top
            if len(sim.snaps) > MAX_SNAPS:  # every other older one goes; the first and the newest ones stay
                for k in list(sim.snaps)[1 : MAX_SNAPS // 2 : 2]:
                    del sim.snaps[k]
        sim.history.append(
            {
                "snap": snap,
                "t": sim.elapsed_sec,
                "eff": round(sim.best_eff, 4),
                "area": top.area,
                "ips": round(top.items_per_sec, 2),
                "pwr": round(top.power_mw, 2),
                "evals": sim.placement_evals,
                "routes": sim.routing_evals,
                "imp": improved,
                "algo": sim.working,
                "step": sim.current_step,
                "by": by if improved else "",
            }
        )
        sim.history = _thin_history(sim.history)
        if improved:
            shown = vs[:4]
            held = lambda v: not is_multi(cfg) and judge.rate_of(v) is not None and not missed(v)  # noqa: E731
            # Smaller layouts that nobody has tested yet must not push out the one that is known to work: they may all stand still
            if not any(map(held, shown)):
                shown[3:] = [v for v in vs[4:] if held(v)][:1] or shown[3:]
            sim.variants = shown
            sim.version += 1

    def _run_rows(
        self, sim: ContinuousSimJob, cfg: StudioConfig, b_strat: BeaconStrategy, total_machs: int,
        best_map: dict[str, BlueprintVariant], genomes: dict[str, dict[str, Any]], max_seconds: float,
    ) -> None:
        req = sim.req
        workers = cfg.cpu_workers
        # Structured Multi-Core Row-Corridor SA for >18 machines (or if flat 2D VLSI didn't route in 4.5s)
        sim.begin("rows")
        sim.engine_used = f"Multi-Core Row-Corridor SA ({total_machs}m)"
        sim.phase = f"Multi-Core SA ({workers} workers, {total_machs} machines)..."
        anchor_score = 0.0
        anchor_t = anchor_t0 = time.perf_counter()
        paths = [
            (b_strat.value, "compact_strip", "Compact Strip", False, "Tight tileable rows"),
            (b_strat.value, "two_col_square", "Square Block", True, "Balanced square footprint"),
            ("auto", "vertical_spine", "Hybrid Spine", True, "Auto-beacons on heavy stages"),
        ]
        task_no = 0
        pending: dict[Future[dict[str, Any]], str] = {}
        max_pool_w = os.cpu_count() or workers
        pool = ProcessPoolExecutor(max_workers=max_pool_w)
        try:
            while not sim.stop_requested:
                if time.perf_counter() - sim.modules_from >= req.max_time_sec or time.perf_counter() - anchor_t0 >= max_seconds:
                    break
                if req.stagnation_window_sec > 0 and anchor_score > 0 and (time.perf_counter() - anchor_t) >= req.stagnation_window_sec:
                    break
                # Refill each core as soon as it is free, so nobody waits for the slowest worker.
                cur_w = max(1, min(max_pool_w, sim.req.config.cpu_workers))
                sim.active_workers = cur_w
                while len(pending) < cur_w:
                    bs, pm, pn, us, pt = paths[task_no % len(paths)]
                    fut = pool.submit(
                        _worker_explore_path,
                        cfg.model_dump(), bs, pm, us, pn, pt, 0.85, 997 + task_no * 37, 1, req.objective, genomes.get(pn)
                    )
                    pending[fut] = pn
                    task_no += 1
                # The short timeout keeps Stop and auto-stop responsive.
                done, _ = wait(pending, timeout=0.1, return_when=FIRST_COMPLETED)
                for f in done:
                    pn = pending.pop(f)
                    res = f.result()
                    known = best_map.get(pn)
                    better = res["best"] and (known is None or res["best"]["score"] < known.score)
                    # Validate OUTSIDE sim.lock so GET /api/sim/{id} never stalls on 24k+ entity blueprints!
                    v = BlueprintVariant.model_validate(res["best"]) if better else None
                    imp_this = False
                    with sim.lock:
                        sim.placement_evals += int(res["evals"])
                        sim.routing_evals += 1
                        if v is not None:
                            best_map[pn] = v
                            if res.get("genome"):
                                genomes[pn] = res["genome"]
                            imp_this = True
                        top = min(best_map.values(), key=lambda x: x.score, default=None)
                        if top is not None:
                            if anchor_score == 0.0 or top.score * (1.0 + req.min_improve_pct / 100.0) <= anchor_score:
                                anchor_score = top.score
                                anchor_t = time.perf_counter()
                            self._record(sim, best_map, imp_this, time.perf_counter() - anchor_t)
        finally:
            pool.shutdown(wait=False, cancel_futures=True)  # running batches end on their own in <1 s

    def _run_cells(
        self, sim: ContinuousSimJob, cfg: StudioConfig, best_map: dict[str, BlueprintVariant],
        finished: Callable[[BlueprintVariant], BlueprintVariant],
    ) -> bool:
        """Split one module into small cells and solve the puzzle. False = nothing usable was found."""
        req = sim.req
        started = time.perf_counter()

        def halt() -> bool:
            # The time limit ends the search once there is something to show, not before
            return sim.stop_requested or sim.beaten() or (time.perf_counter() - sim.modules_from >= req.max_time_sec and "cells" in best_map)

        def lost() -> bool:
            """A ready shape has won: what is found so far stays as it is, nothing of it has to be tested."""
            if sim.stop_requested or not sim.beaten():
                return False
            sim.end("done", "beaten")
            return True

        strategy = BeaconStrategy.NONE if req.objective == "minimize_power" else cfg.beacon_strategy
        cells_cfg = cfg.model_copy(update={"beacon_strategy": strategy})
        sim.begin("puzzle")
        sim.step("cells")
        sim.engine_used = "Puzzle 1/3: choosing cells"
        sim.phase = "Splitting the factory into small cells..."

        def on_cells(laid_out: int) -> None:
            with sim.lock:
                sim.routing_evals += 1
                sim.step("cells", tried=laid_out)
                sim.engine_used = f"Puzzle 1/3: choosing cells ({laid_out} tried)"
                self._record(sim, best_map, False, 0.0)

        def puzzle_of(split: SplitResult) -> _Puzzle:
            return _Puzzle(split, cells_cfg)

        def usable(cells: list[CellPlan]) -> bool:
            try:
                puzzle_of(SplitResult(cells))
            except Unbuildable:
                return False
            return True

        drafts: list[BlueprintVariant] = []

        def on_simple(split: SplitResult) -> None:
            """A first factory of easy cells, so that there is something to look at while better cells are sought."""
            try:
                draft = puzzle_of(split).solve(2.0, sim.own_workers, 1, stop=lambda: sim.stop_requested)
            except Unbuildable:
                return
            if draft:
                v = finished(draft[1])
                drafts.append(v)
                with sim.lock:
                    if "cells" not in best_map:
                        best_map["cells"] = v
                        sim.keep("draft", v)
                        self._record(sim, best_map, True, 0.0)

        try:
            search = CellSearch(
                cells_cfg, 2.0 * req.pace, seed=req.seed if req.seed is not None else 1,
                stop=lambda: sim.stop_requested, folder=Path(req.cells_dir) if req.cells_dir else None,
            )
            search.pull_sec *= req.pace
            search.least_patience = CELLS_SEC * NO_SPLIT_PATIENCE  # a quick search must still find a split
            split = search.run(CELLS_SEC * req.pace, on_progress=on_cells, stop=halt, on_simple=on_simple, usable=usable)
            if lost():
                return True
            if split is None:
                sim.log("No way to split this factory into cells was found.")
                sim.end("failed", "no_split")
                if drafts and not sim.stop_requested and judge.checked():  # a first draft was only drawn, never tried
                    self._prove(sim, drafts, best_map, finished)
                return "cells" in best_map
            split, first = self._try_splits(sim, search, split, puzzle_of, halt)
            if lost():
                return True
            if not halt():
                before = [c.layout for c in split.cells]
                search.refine(split, REFINE_SEC * req.pace)
                if before != [c.layout for c in split.cells]:
                    first = None  # its pieces have changed
            sim.log("Cells: " + ", ".join(f"{c.spec.copies}x {c.spec.item} ({c.machines} machines)" for c in split.cells))
            puzzle = _Puzzle(split, cells_cfg, search.turned(split, halt))
            if getattr(sim, "copies", 1) == 1:
                bare = puzzle.bare()
                drafts += [finished(v) for v in bare]
                sim.log(f"One cell without wall lanes: {len(bare)} layout(s) " + ", ".join(str(v.area) for v in bare))
        except (Unbuildable, RuntimeError, subprocess.TimeoutExpired) as exc:
            if lost():
                return True
            sim.log(f"Cells cannot be used here: {exc}")
            sim.end("failed", "unbuildable")
            if drafts and not sim.stop_requested and judge.checked():
                self._prove(sim, drafts, best_map, finished)
            return "cells" in best_map

        solving = f"Puzzle 2/3: solving ({len(puzzle.solver.owner)} pieces)"
        sim.step("puzzle", pieces=len(puzzle.solver.owner))
        sim.engine_used = solving
        sim.phase = "Solving the cell puzzle..."
        manual = req.stagnation_window_sec == 0  # only Stop or the time limit ends the search
        patience = patience_for(req.stagnation_window_sec, req.pace, len(puzzle.solver.owner)).puzzle
        best = first  # the solver goes on polishing this one
        found = [finished(puzzle.blueprint(first))] if first else []  # not measured yet, smallest first
        proven: BlueprintVariant | None = None
        measured = False
        anchor_area, anchor_t = 0, time.perf_counter()
        turn = 0
        while True:
            if lost():
                return True
            tired = time.perf_counter() - anchor_t >= (patience if found or proven else 2 * patience)
            if (tired or halt()) and drafts:
                # The first factory of easy cells can be the smallest one: it is polished and measured with the others
                draft = min(drafts, key=lambda v: size_of(sim, v))
                if not found or size_of(sim, draft) < size_of(sim, found[0]):
                    found.insert(0, draft)
                drafts.clear()
            if tired and best is not None and not halt():
                puzzle, best, better_ones = self._tighten(sim, search, split, cells_cfg, puzzle, best, found, finished, best_map, halt)
                if lost():
                    return True
                found = sorted([*better_ones, *found], key=lambda v: size_of(sim, v))  # equal ones stay newest first
            if tired or halt():
                if found and not sim.stop_requested and judge.checked():
                    sim.step("test")
                    sim.engine_used = f"Puzzle 3/3: checking in {'the simulator' if judge.alone() else 'real Factorio'}"
                    if search.asked:
                        sim.log(f"Cells measured so far: {search.asked['simulator']} in the simulator, {search.asked['game']} in Factorio.")
                    newest = self._prove(sim, found, best_map, finished)
                    measured = True
                    if newest is None and proven is not None:
                        best_map["cells"] = proven
                    if newest and proven and size_of(sim, proven) < size_of(sim, newest):
                        best_map["cells"] = proven  # a longer search does not always find a smaller one
                    else:
                        proven = newest or proven
                    found = []
                if halt() or not manual or proven is None:
                    break
                anchor_t = time.perf_counter()
                sim.step("puzzle")
                sim.engine_used = solving
            turn += 1
            sim.active_workers = sim.req.config.cpu_workers
            # One start decides too much: the first turns all begin from nothing and the smallest factory goes on
            step = puzzle.solve(1.0 if turn <= FIRST_STARTS + 3 else 2.0, sim.own_workers, turn, best if turn > FIRST_STARTS else None, stop=lambda: sim.stop_requested)
            if turn == FIRST_STARTS:
                anchor_t = time.perf_counter()
            better = step is not None and (best is None or step[0].cost < best.cost if is_multi(cells_cfg) else best is None or step[0].area < best.area)
            if step and better:
                best = step[0]
                v = finished(step[1])
                found.insert(0, v)
                if not anchor_area or size_of(sim, v) * (1.0 + req.min_improve_pct / 100.0) <= anchor_area:
                    anchor_area, anchor_t = size_of(sim, v), time.perf_counter()
            with sim.lock:
                sim.placement_evals += puzzle.solver.attempts
                sim.routing_evals += puzzle.solver.attempts
                sim.step("puzzle", tries=puzzle.solver.attempts + sim.steps["puzzle"].detail.get("tries", 0))
                shown = better and _take(sim, best_map, found[0])
                if shown:
                    sim.step("puzzle", area=found[0].area)
                    if not {"tools", "pull"} & set(sim.milestones):
                        sim.keep("puzzle", found[0])
                self._record(sim, best_map, shown, time.perf_counter() - anchor_t)

        if found and proven is not None:
            # Stopped before the newest puzzle was measured: keep the one that was confirmed
            with sim.lock:
                best_map["cells"] = proven
                self._record(sim, best_map, True, 0.0)
        sim.log(f"Cell puzzle took {time.perf_counter() - started:.0f}s.")
        solved = proven is not None or bool(found)
        sim.end("done" if solved else "failed", "" if solved else "too_slow" if measured else "unbuildable")
        return solved or "cells" in best_map

    def _tighten(
        self, sim: ContinuousSimJob, search: CellSearch, split: SplitResult, cfg: StudioConfig, puzzle: _Puzzle, best: Factory, earlier: list[BlueprintVariant],
        finished: Callable[[BlueprintVariant], BlueprintVariant], best_map: dict[str, BlueprintVariant], halt: Callable[[], bool],
    ) -> tuple[_Puzzle, Factory, list[BlueprintVariant]]:
        """Second stage: new layouts of the cells, then tools that make the best factory smaller. Better ones come first."""
        before, things = best.area, len(best.entities)
        sim.step("tighten", before=before)
        sim.engine_used = "Second stage: tighter cells"
        if not puzzle.second_stage:
            others = search.other_layouts(split, NEW_CELLS_SEC * sim.req.pace, halt)
            with sim.lock:
                sim.tools["cells"]["tries"] += sum(c.machines >= 3 for c in split.cells)
                sim.tools["cells"]["gains"] += sum(len(v) for v in others.values())
            # The order of the layouts stays the same: `best` refers to them by number
            both = {key: [*puzzle.variants.get(key, []), *others.get(key, [])] for key in {*puzzle.variants, *others}}
            puzzle = _Puzzle(split, cfg, both, second_stage=True)
        sim.engine_used = "Second stage: tightening"
        found: list[BlueprintVariant] = []
        start = last_gain = time.perf_counter()
        turn = 0
        wait_for = patience_for(sim.req.stagnation_window_sec, sim.req.pace, len(puzzle.solver.owner)).tighten
        while not halt() and time.perf_counter() - start < TIGHTEN_SEC * sim.req.pace and time.perf_counter() - last_gain < wait_for:
            turn += 1
            step = puzzle.solve(2.0, sim.own_workers, 500 + turn, best, tighten=True, stop=lambda: sim.stop_requested)
            better = step is not None and step[0].cost < best.cost  # fewer belts in the same area count, too
            if step and better:
                best = step[0]
                found.insert(0, finished(step[1]))
                last_gain = time.perf_counter()
            with sim.lock:
                sim.placement_evals += puzzle.solver.attempts
                sim.routing_evals += puzzle.solver.attempts
                sim.count_tools(puzzle.solver.tries, puzzle.solver.gains if better else [])
                sim.step("tighten", after=best.area)
                shown = better and _take(sim, best_map, found[0])
                won: Counter[str] = Counter()
                for g in puzzle.solver.gains:
                    won[g.tool] += 1000 * (g.before[0] * g.before[1] - g.after[0] * g.after[1]) + g.before[2] - g.after[2]
                self._record(sim, best_map, shown, time.perf_counter() - last_gain, max(won, key=won.__getitem__, default=""))
        if found:
            with sim.lock:
                sim.keep("tools", best_map.get("cells"))
        tight = [] if sim.stop_requested else self._pull(sim, puzzle, [*found, *earlier], cfg, finished, halt)
        if tight:
            found = [*tight[:3], *found]  # the last one to be measured is a layout from before
            with sim.lock:
                self._record(sim, best_map, _take(sim, best_map, found[0]), 0.0, "pull")
                sim.keep("pull", best_map["cells"])
        newest = best_map.get("cells")
        if newest is not None and newest.variant_id in sim.module_of:
            tidy, gone = clean(sim.tunnels_of[newest.variant_id], cfg)
            with sim.lock:
                sim.tools["clean"]["tries"] += 1
                if gone:
                    sim.tools["clean"]["gains"] += 1
                    sim.tools["clean"]["belts"] += gone
                    tidy_one = finished(tidy)
                    found.insert(0, tidy_one)
                    self._record(sim, best_map, _take(sim, best_map, tidy_one), 0.0, "clean")
                    sim.keep("clean", best_map["cells"])
        now = sim.module_of[found[0].variant_id] if found else best
        sim.log(f"Second stage: {before} -> {now.area} tiles and {things} -> {len(now.entities)} things per module.")
        return puzzle, best, found

    @staticmethod
    def _pull(
        sim: ContinuousSimJob, puzzle: _Puzzle, versions: list[BlueprintVariant], cfg: StudioConfig,
        finished: Callable[[BlueprintVariant], BlueprintVariant], halt: Callable[[], bool],
    ) -> list[BlueprintVariant]:
        """Pull the last versions and a few new puzzles together. Those smaller than the best so far, smallest first."""
        sim.engine_used = "Second stage: pulling together"
        modules = [sim.tunnels_of[v.variant_id] for v in versions[:8] if v.variant_id in sim.module_of]
        if not modules:
            return []
        old = min(modules, key=lambda v: (v.area, len(v.entities)))
        for n in range(patience_for(sim.req.stagnation_window_sec, sim.req.pace, len(puzzle.solver.owner)).fresh):
            fresh = None if halt() else puzzle.solve(2.0, sim.own_workers, 900 + n, stop=lambda: sim.stop_requested)
            if fresh:
                modules.append(fresh[1])
        tight = [v for v in pull(modules, cfg, PULL_SEC, sim.own_workers) if (v.area, len(v.entities)) < (old.area, len(old.entities))]
        with sim.lock:
            sim.tools["pull"]["tries"] += len(modules)
            if tight:
                sim.count_tools({}, [_pulled_gain(old, tight[0])])
                sim.step("tighten", after=tight[0].area)
        return [finished(v) for v in tight[:3]]

    @staticmethod
    def _try_splits(
        sim: ContinuousSimJob, search: CellSearch, split: SplitResult, puzzle_of: Callable[[SplitResult], _Puzzle], halt: Callable[[], bool]
    ) -> tuple[SplitResult, Factory | None]:
        """The estimates only shortlist the splits. Assembling them for a moment shows which one really is the smallest."""
        tried: list[tuple[int, int, SplitResult, Factory]] = []
        pace = sim.req.pace
        for n, option in enumerate([split, *split.others][: max(2, round((1 + len(split.others)) * pace))]):
            if halt():
                break
            try:
                got = puzzle_of(option).solve(max(0.5, pace), sim.own_workers, 1, stop=lambda: sim.stop_requested)
            except Unbuildable:
                continue
            if got:
                tried.append((got[0].area, n, option, got[0]))
        # One second does not settle it: the best ones get more time
        tried.sort(key=lambda t: t[:2])
        for k, (area, n, option, factory) in enumerate(tried[: max(1, round(4 * pace))] if len(tried) > 1 else []):
            if halt():
                break
            got = puzzle_of(option).solve(max(1.0, 3.0 * pace), sim.own_workers, 2, factory, stop=lambda: sim.stop_requested)
            if got and got[0].area < area:
                tried[k] = (got[0].area, n, option, got[0])
        for area, n, option, factory in sorted(tried, key=lambda t: t[:2]):
            if halt() or search.proven(option):
                sim.log(f"{len(tried)} ways to split the factory were assembled; number {n + 1} is the smallest so far ({area} tiles).")
                return option, factory
        return split, None

    @staticmethod
    def _no_smaller_left(sim: ContinuousSimJob, tried: list[BlueprintVariant], pair: int) -> Callable[[dict[str, float]], bool]:
        """When the game has seen enough of `tried`: every module smaller than the smallest that holds has been measured."""
        cfg = sim.req.config
        by_id = {sim.module_of[v.variant_id].variant_id: v for v in tried}  # what `stack` of the module keeps
        order = sorted(by_id, key=lambda i: sim.module_of[by_id[i].variant_id].area)  # equal ones: the first of `tried`, as below

        def holds(vid: str, measured: float) -> bool:
            rate = measured * sim.copies / pair
            enough_modules = sim.copies < MIN_COPIES_TO_ADD or math.ceil(sim.copies * cfg.target_items_per_sec / rate - 0.02 * sim.copies) <= sim.copies
            return judge.reaches(rate, min(cfg.target_items_per_sec, by_id[vid].items_per_sec), cfg.target_recipe) and enough_modules

        return best_known(order, holds)

    def _prove(
        self, sim: ContinuousSimJob, found: list[BlueprintVariant], best_map: dict[str, BlueprintVariant],
        finished: Callable[..., BlueprintVariant],
    ) -> BlueprintVariant | None:
        """Measure the smallest puzzles in real Factorio; the smallest one that reaches its rate counts."""
        cfg = sim.req.config  # the whole factory, all modules together
        if is_multi(cfg):
            return self._prove_multi(sim, found, best_map)
        # Modules do not depend on each other, so two neighbours show what the whole stack makes
        pair = min(2, sim.copies)
        share = cfg.target_items_per_sec / sim.copies
        looked = found[:SIMULATED]
        alone = [sim.module_of[v.variant_id].model_copy(update={"variant_id": v.variant_id}) for v in looked]
        good = {v.variant_id for v in worth_testing(alone, cfg, share, max(PROOF_TICKS, ticks_for_rate(share)), LONG_WARMUP_TICKS, lambda: sim.stop_requested)}
        if sim.copies < MIN_COPIES_TO_ADD or len(good) < len(looked):
            fast = [v for v in looked if v.variant_id in good]
            # A slower module may still win with one more of it, when one more is little: not two and a third of 2440 tiles against two of 2912
            most = min((sim.module_of[v.variant_id].area for v in fast), default=0) * sim.copies
            found = [v for v in looked if v.variant_id in good or sim.module_of[v.variant_id].area * (sim.copies + 1) < most]
            if len(found) < len(looked):
                sim.log(f"The simulator left out {len(looked) - len(found)} of {len(looked)} puzzles: too slow.")
        tried = to_measure(found)
        enough = self._no_smaller_left(sim, tried, pair)
        for warmup in (WARMUP_TICKS, LONG_WARMUP_TICKS):
            rep = judge.checker(verify_variants_in_factorio)(
                [stack(sim.module_of[v.variant_id], pair, cfg.pole_type) for v in tried], cfg, measure_ticks=max(PROOF_TICKS, ticks_for_rate(share)), warmup=warmup, stop=lambda: sim.stop_requested, enough=enough
            )
            for line in game_notes(rep):
                sim.log(line)
            real = {r["variant_id"]: _short(r["real_items_per_sec"] * sim.copies / pair) for r in rep["results"]}
            if sim.stop_requested or any(judge.reaches(rate, cfg.target_items_per_sec, cfg.target_recipe) for rate in real.values()):
                break
            if rep["results"] and all("before_standstill_per_sec" in r for r in rep["results"]):
                break  # all of them failed after a standstill: a longer run-up does not help with that
            if warmup == WARMUP_TICKS:
                sim.log(f"Not at full speed yet ({sorted(real.values())}). Measuring again after a longer run-up.")
        for v in tried:
            judge.note(v, real.get(v.variant_id))
        target = cfg.target_items_per_sec
        for v in tried:
            if v.variant_id not in real:
                continue  # not measured, or not known to the simulator: not a test
            rate = real.get(v.variant_id, 0.0)
            sim.note_test(v.area, rate, min(target, v.items_per_sec), judge.reaches(rate, min(target, v.items_per_sec), cfg.target_recipe))
        options: list[tuple[int, BlueprintVariant, int]] = []  # area, puzzle, number of modules
        for v in tried:
            rate = real.get(v.variant_id, 0.0)
            count = sim.copies
            if count > 1 and rate > 0:
                # Every module works on its own: leave out the ones that are not needed, add some for a small shortfall
                count = max(1, math.ceil(sim.copies * target / rate - 0.02 * sim.copies))
            if judge.reaches(rate, min(target, v.items_per_sec), cfg.target_recipe) or (sim.copies >= MIN_COPIES_TO_ADD and rate >= 0.75 * target):
                module = sim.module_of[v.variant_id]
                options.append((module.area * count, v, count))
        ok = None
        if options:
            _, ok, count = min(options, key=lambda o: o[0])
            if count != sim.copies:
                rate = _short(real[ok.variant_id] * count / sim.copies)
                sim.log(f"{count} modules instead of {sim.copies}: they make {rate}/s in {judge.place()}.")
                module = sim.module_of[ok.variant_id]
                if count < sim.copies:  # the plan was too careful; belts have to carry the real amount
                    more = rate / count / max(1e-9, module.items_per_sec)
                    module = module.model_copy(
                        update={
                            "items_per_sec": rate / count,
                            "raw_inputs_per_sec": {k: r * more for k, r in module.raw_inputs_per_sec.items()},
                            "byproducts_per_sec": {k: r * more for k, r in module.byproducts_per_sec.items()},
                            "entities": [
                                e.model_copy(update={"flow_per_sec": e.flow_per_sec * more}) if e.flow_per_sec else e for e in module.entities
                            ],
                        }
                    )
                ok = finished(module, count)
                judge.note(ok, rate)
                real[ok.variant_id] = rate
            on_bus = sim.req.modules == "row"
            if count > 1 and not on_bus:
                with sim.lock:
                    sim.keep("stacked", ok)
            if count > 1 and sim.req.share_inputs and sim.req.modules != "tower" and not sim.stop_requested:
                tower = ok
                if on_bus:  # what counts if the bus does not bring enough
                    tower = stack(sim.module_of[ok.variant_id], count, cfg.pole_type).model_copy(update={"variant_id": f"{ok.variant_id} tower"})
                    score_variant(tower, sim.req.objective, cfg.target_items_per_sec)
                    tower.audit, tower.ai_diagnosis = audit_variant(tower, cfg), _diagnose_variant(tower)
                    judge.note(tower, judge.rate_of(ok))
                ok = self._share_inputs(sim, sim.module_of[ok.variant_id], count, tower)
                real[ok.variant_id] = judge.rate_of(ok) or 0.0
        unknown = [v for v in tried if v.variant_id not in real] if judge.alone() else []
        if ok is None and unknown:  # the simulator cannot say: the smallest of those stays, marked as not checked
            ok = min(unknown, key=lambda v: (v.area, len(v.entities)))
        with sim.lock:
            best_map.pop("cells", None)
            if ok is not None:
                best_map["cells"] = ok
                sim.keep("final", ok)
                if ok.variant_id in real:
                    sim.log(f"The puzzle passed in {judge.place()}: {real[ok.variant_id]}/s on {ok.area} tiles.")
                else:
                    sim.log(f"The simulator does not know the puzzle of {ok.area} tiles: it is shown not checked.")
            else:
                sim.log(f"The puzzle is too slow in {judge.place()} ({rep['error'] or sorted(real.values())}).")
                slow = max(tried, key=lambda v: real.get(v.variant_id, 0.0))
                if real.get(slow.variant_id, 0.0) > 0:
                    # Still better than a layout that does not run, so it is ranked with the rate it really reaches
                    if not judge.alone():  # alone, the plan stays: the final check says it misses it
                        slow.items_per_sec = real[slow.variant_id]
                    score_variant(slow, sim.req.objective, cfg.target_items_per_sec)
                    best_map["cells"] = slow
            self._record(sim, best_map, True, 0.0)
        return ok

    def _prove_multi(
        self, sim: ContinuousSimJob, found: list[BlueprintVariant], best_map: dict[str, BlueprintVariant],
    ) -> BlueprintVariant | None:
        """Measure multi-product puzzles in Factorio: every product must reach >= 97% of plan, exits must stand
        side by side on the right edge, and when any one product backs up, all others must keep >= 97% of plan."""
        cfg = sim.req.config
        total_goal = sum(o.items_per_sec for o in orders_of(cfg))
        ticks = max(PROOF_TICKS, *(ticks_for_rate(o.items_per_sec) for o in orders_of(cfg)))
        # Keep only layouts with side-by-side right exits and passing static backup isolation
        clean_found = [v for v in found if exits_side_by_side(v, cfg)[0] and not check_backup_static(v, cfg)]
        if not clean_found:
            for v in found[:2]:
                ok_ex, why_ex = exits_side_by_side(v, cfg)
                if not ok_ex:
                    sim.log(f"Layout rejected: {why_ex}.")
                for prob in check_backup_static(v, cfg):
                    sim.log(f"Layout rejected: {prob}.")
            return None
        looked = clean_found[:SIMULATED]
        good = {v.variant_id for v in worth_testing(looked, cfg, total_goal, ticks, LONG_WARMUP_TICKS, lambda: sim.stop_requested)}
        candidates = [v for v in looked if v.variant_id in good]
        if len(candidates) < len(looked):
            sim.log(f"The simulator left out {len(looked) - len(candidates)} of {len(looked)} puzzles: too slow.")
        tried = to_measure(candidates)
        real_prod: dict[str, dict[str, float]] = {}
        rep: dict[str, Any] = {"results": [], "error": None}
        for warmup in (WARMUP_TICKS, LONG_WARMUP_TICKS):
            rep = judge.checker(verify_variants_in_factorio)(
                tried, cfg, measure_ticks=ticks, warmup=warmup, stop=lambda: sim.stop_requested
            )
            for line in game_notes(rep):
                sim.log(line)
            real_prod = {r["variant_id"]: r["real_products"] for r in rep["results"] if "real_products" in r}
            if sim.stop_requested or any(all_reach(rp, cfg, alone=judge.alone()) for rp in real_prod.values()):
                break
            if warmup == WARMUP_TICKS:
                sim.log("Not all products at full speed yet. Measuring again after a longer run-up.")
        for v in tried:
            note_products(v, real_prod.get(v.variant_id), alone=judge.alone())
            if v.variant_id in real_prod:
                rp = real_prod[v.variant_id]
                ok_all = all_reach(rp, cfg, alone=judge.alone())
                sim.note_test(v.area, rp[v.products[0].item], v.products[0].planned, ok_all)
        passing = [v for v in tried if v.variant_id in real_prod and all_reach(real_prod[v.variant_id], cfg, alone=judge.alone())]
        ok: BlueprintVariant | None = None
        for v in sorted(passing, key=lambda x: (x.area, len(x.entities))):
            if sim.stop_requested:
                break
            if REQUIRE_BACKUP_ISOLATION and not judge.alone():
                sim.engine_used = "Puzzle 3/3: checking backed-up exits in Factorio"
                backup = verify_backup_in_factorio(v, cfg, measure_ticks=ticks, stop=lambda: sim.stop_requested)
                if not backup["passed"]:
                    for msg in backup.get("failures", []):
                        sim.log(f"Refused ({v.tile_width}x{v.tile_height}): {msg}.")
                    # Mark as failed by zeroing out its measured score ranking
                    note_products(v, {p.item: 0.0 for p in v.products}, alone=False)
                    continue
                sim.log(f"Backup test passed for all {len(v.products)} products ({backup['elapsed_sec']}s).")
            ok = v
            break
        unknown = [v for v in tried if v.variant_id not in real_prod] if judge.alone() else []
        if ok is None and unknown:
            ok = min(unknown, key=lambda v: (v.area, len(v.entities)))
        with sim.lock:
            best_map.pop("cells", None)
            if ok is not None:
                score_variant(ok, sim.req.objective, total_goal)
                best_map["cells"] = ok
                sim.keep("final", ok)
                if ok.variant_id in real_prod:
                    summary_txt = ", ".join(f"{p.item}: {real_prod[ok.variant_id].get(p.item, 0)}/{p.planned}/s" for p in ok.products)
                    sim.log(f"The puzzle passed in {judge.place()}: {summary_txt} on {ok.area} tiles.")
                else:
                    sim.log(f"The simulator does not know the puzzle of {ok.area} tiles: it is shown not checked.")
            else:
                sim.log(f"No multi-product layout passed in {judge.place()} ({rep.get('error') or 'rate or backup check failed'}).")
                if tried:
                    slow = max(tried, key=lambda v: variant_worst_share(v, alone=judge.alone()) or 0.0)
                    if (variant_worst_share(slow, alone=judge.alone()) or 0.0) > 0:
                        score_variant(slow, sim.req.objective, total_goal)
                        best_map["cells"] = slow
            self._record(sim, best_map, True, 0.0)
        return ok
