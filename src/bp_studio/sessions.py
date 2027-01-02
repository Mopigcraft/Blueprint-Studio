"""Searches: starting, stopping and the order of their steps. The steps are in `module_search` and `joining`, the state in `search_state`."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
import os
import threading
import time
from typing import Any
import uuid

from bp_studio import __version__, aquilo, aquilo_book, heat, saves
from bp_studio.assemble import wrong_pole
from bp_studio.auditor import audit_variant
from bp_studio.bus import preview
from bp_studio.catalog import POLES, get_recipe
from bp_studio.cell_store import layout_hash
from bp_studio.cpu_limit import limit_cores, release_cores
from bp_studio.joining import PART_SEC, Joining
from bp_studio.apart import Apart, smaller_or_apart
from bp_studio.book import bundle
from bp_studio.models import BeaconStrategy, BlueprintVariant, ModulePreset, QualityTier, StudioConfig
from bp_studio.multi import (
    REQUIRE_BACKUP_ISOLATION,
    all_reach,
    exits_side_by_side,
    is_multi,
    note_products,
    orders_of,
    variant_reaches,
    variant_worst_share,
    verify_backup_in_factorio,
)
from bp_studio.module_search import ModuleSearch, whole_patterns
from bp_studio.balance import summary
from bp_studio.modules import MAX_BLOCK_MACHINES, choose_copies, module_config, on_side_walls, pull, stack, tidied
from bp_studio import judge, smelting
from bp_studio.lamps import add_lamps
from bp_studio import storms
from bp_studio.roboports import WORTH_FROM, big_enough, has_roboports, with_extras
from bp_studio.loops import is_loop
from bp_studio.refinery import is_refinery_recipe
from bp_studio.oracle import best_known, oracle_available, reaches_rate, game_notes, ticks_for_rate, verify_variants_in_factorio
from bp_studio.trim import without_wall_lanes
from bp_studio.planner import careful, settled, solve_production_dag, validate_multi_products, water_from_outside
from bp_studio.procs import Stopped
from bp_studio.feeds import merged
from bp_studio.scoring import measured_rate, score_variant
from bp_studio.silo import is_silo
from bp_studio.search_state import (
    PROOF_TICKS,
    PULL_SEC,
    SEARCHED,
    ContinuousSimJob,
    SimRequest,
    _config_fingerprint,
    _diagnose_variant,
    _extract_seed_placement,
    _pulled_gain,
    _thin_history,
    remember,
)
from bp_studio.vlsi_bridge import stream_rust_vlsi, vlsi_engine_available

MIN_PUZZLE_MACHINES = 7
MOST_LOOPS = 12  # blocks with a loop side by side
BLOCK_GIVE_UP_SEC = 4.5  # without any layout by then, other algorithms take over
NO_LONG_ROWS = "No factory of long rows can be made here."  # the page knows this sentence (`searchError`)
MIN_WORKERS_AT_ONCE = 4  # fewer threads are not shared: long rows wait for the puzzle
KEPT_SEARCHES = 3  # finished searches that stay in memory, so that the page can still show them
KEPT_STARTS = 30  # settings whose best result is remembered for a warm start; the oldest go first (memory of a long session)


def _keep_last(d: dict[str, Any]) -> None:
    """Forget the oldest entries of a memory of earlier searches beyond `KEPT_STARTS`."""
    while len(d) > KEPT_STARTS:
        d.pop(next(iter(d)))


def fits_pole(v: BlueprintVariant, choice: str) -> bool:
    """Only the chosen pole, everything that needs power near one, and one grid."""
    return not wrong_pole(v.entities, choice) and judge.powered(v)


def once_each(variants: list[BlueprintVariant]) -> list[BlueprintVariant]:
    """Every layout once: a second search with the same settings can find the one kept from before. The measured copy stays.

    Where only the poles stand differently it is the same layout to the player.
    """
    keys = [
        (v.tile_width, v.tile_height, v.copies, layout_hash(v.model_copy(update={"entities": [e for e in v.entities if e.role not in ("pole", "rod")]})))
        for v in variants
    ]
    keep: dict[tuple[int, int, int, str], BlueprintVariant] = {}
    for key, v in zip(keys, variants):
        if key not in keep or (measured_rate(keep[key]) is None and measured_rate(v) is not None):
            keep[key] = v
    return [v for key, v in zip(keys, variants) if keep[key] is v]


COMMON_ALONE = 0.6  # several products whose lines could not be joined: this share of the time is left for the common factory
COMMON_BESIDE = 0.5  # and with joined lines in hand it gets at least this share: it is often the smaller of the two


def _only_passing(sim: ContinuousSimJob, listed: list[BlueprintVariant], rank: Callable[[BlueprintVariant], tuple[int, float]]) -> list[BlueprintVariant]:
    """With several products a layout that misses any rate is refused, not listed last. When none is left, `sim.short`
    says what the best of them made."""
    kept = [v for v in listed if rank(v)[0] != 2]
    checked = [v for v in kept if measured_rate(v) is not None]
    if not kept and listed:
        best = max(listed, key=lambda v: variant_worst_share(v) or 0.0)
        sim.short = ", ".join(f"{p.item} {p.measured if p.measured is not None else p.simulated or 0}/{p.planned}/s" for p in best.products)
    return smaller_or_apart([(rank(v)[0] == 0, v) for v in checked or kept])


def settle(sim: ContinuousSimJob, whole: StudioConfig) -> None:
    """The finished list: every layout once, scored again with what was measured, and those that miss their rate last."""
    goal = sum(o.items_per_sec for o in orders_of(whole)) if is_multi(whole) else whole.target_items_per_sec

    def rank(v: BlueprintVariant) -> tuple[int, float]:
        got = measured_rate(v)
        if got is None:
            return int(judge.alone()), 0.0  # without the game, not known to the simulator comes after what passed it
        if is_multi(whole) and v.products:
            # two ways of building (one factory, lines of their own) both reach: the better score goes first
            return (0, v.score) if variant_reaches(v, whole, judge.alone()) else (2, v.score)
        return (0, 0.0) if judge.reaches(got, min(goal, v.items_per_sec), whole.target_recipe) else (2, v.score)

    with sim.lock:
        for v in sim.variants:
            if measured_rate(v) is not None:
                score_variant(v, sim.req.objective, goal)
        # the order of the rest stays: the steps before may have put a layout first on purpose
        listed = sorted(once_each([v for v in sim.variants if fits_pole(v, whole.pole_type)]), key=rank)
        sim.variants = _only_passing(sim, listed, rank) if is_multi(whole) else listed
        sim.version += 1


def still_open(listed: list[BlueprintVariant], whole: StudioConfig) -> tuple[list[BlueprintVariant], Callable[[dict[str, float]], bool]]:
    """What the last test still has to measure, and when it has measured enough. The list stays in its order except that
    what misses its rate goes back, so nothing behind a layout that is known to hold can come before it."""
    def holds(v: BlueprintVariant, rate: float) -> bool:
        return reaches_rate(rate, min(whole.target_items_per_sec, v.items_per_sec), whole.target_recipe)

    todo: list[BlueprintVariant] = []
    for v in listed:
        if v.real_items_per_sec is None:
            todo.append(v)
        elif holds(v, v.real_items_per_sec):
            break
    by_id = {v.variant_id: v for v in todo}
    return todo, best_known(list(by_id), lambda i, rate: holds(by_id[i], rate))


def merge_belts(sim: ContinuousSimJob, cfg: StudioConfig) -> None:
    """The best layouts again with one trunk per item where their copies had a belt each (1.1.1, `feeds.py`).
    Both stay in the list; the score, which charges for every belt more, decides."""
    with sim.lock:
        shown = list(sim.variants)
    there = {v.variant_id for v in shown}
    more = [m for m in (merged(v, cfg) for v in shown[:6]) if m is not None and m.variant_id not in there]
    if not more:
        return
    goal = cfg.target_items_per_sec
    for m in more:
        score_variant(m, sim.req.objective, goal)
        sim.log(f"Fewer belts: {m.variant_id} {m.tile_width}x{m.tile_height}")
    with sim.lock:
        missed = lambda v: v.real_items_per_sec is not None and not reaches_rate(v.real_items_per_sec, min(goal, v.items_per_sec), cfg.target_recipe)  # noqa: E731
        sim.variants = sorted([*sim.variants, *more], key=lambda v: (missed(v), v.score))[:8]
        sim.version += 1


class StudioSessionManager(ModuleSearch, Joining, Apart):
    def __init__(self) -> None:
        self._sims: dict[str, ContinuousSimJob] = {}
        self._warm_cache: dict[str, dict[str, Any]] = {}
        self._best_before: dict[str, BlueprintVariant] = {}  # best factory of earlier searches with the same settings
        self._lock = threading.Lock()

    @staticmethod
    def _record(sim: ContinuousSimJob, best_map: dict[str, BlueprintVariant], improved: bool, idle_sec: float, by: str = "") -> None:
        """`ModuleSearch._record` with what may be shown only: the chosen pole, every layout once, scored with what was measured."""
        cfg = sim.req.config
        goal = sum(o.items_per_sec for o in orders_of(cfg)) if is_multi(cfg) else cfg.target_items_per_sec
        fit = {k: v for k, v in best_map.items() if fits_pole(v, cfg.pole_type)}
        for v in fit.values():
            if measured_rate(v) is not None:
                score_variant(v, sim.req.objective, goal)
        kept = {id(v) for v in once_each(list(fit.values()))}
        shown: dict[str, BlueprintVariant] = {}
        for k, v in fit.items():
            if id(v) in kept:
                kept.remove(id(v))  # one object may stand under two names
                shown[k] = v
        ModuleSearch._record(sim, shown, improved, idle_sec, by)

    def clear_warm_cache(self) -> int:
        with self._lock:
            n = len(self._warm_cache)
            self._warm_cache.clear()
            self._best_before.clear()
            return n

    def active_workers(self) -> int:
        with self._lock:
            return sum(s.active_workers for s in self._sims.values() if s.status in ("running", "verifying"))

    def running(self) -> list[dict[str, Any]]:
        """The searches that go on, for a page that shows what the computer is busy with."""
        with self._lock:
            sims = [s for s in self._sims.values() if s.status in ("running", "verifying")]
        return [{"kind": "line", "item": s.req.config.target_recipe, "rate": s.req.config.target_items_per_sec, "threads": s.req.config.cpu_workers,
                 "step": s._step or "", "limit": s.req.max_time_sec, "copies": s.copies, "area": s.best_area, "for": round(time.perf_counter() - s.started_at, 1)} for s in sims]

    def _forget_old_sims(self) -> None:
        """Only the newest finished searches keep their layouts and snapshots in memory. Call it with `_lock` held."""
        done = [sid for sid, s in self._sims.items() if s.status not in ("running", "verifying")]
        for sid in done[: max(0, len(done) - KEPT_SEARCHES)]:  # the dict keeps the order in which searches started
            del self._sims[sid]

    def start_simulation(self, req: SimRequest) -> str:
        problem = get_recipe(req.config.target_recipe).problem
        if problem and problem != "untested":
            raise ValueError(f"'{req.config.target_recipe}' is not supported yet ({problem}).")
        if is_multi(req.config):
            validate_multi_products(req.config)
        max_c = os.cpu_count() or 4
        req.config.cpu_workers = max(1, min(max_c, req.config.cpu_workers))
        piped = any(water_from_outside(o.recipe, req.config.supply) for o in orders_of(req.config))
        if piped:  # said here once, so that the parts of the factory, which are planned one by one, know it too
            req.config.supply = req.config.supply.model_copy(update={"water_source": "water_pipe"})
        sim_id = f"sim_{uuid.uuid4().hex[:10]}"
        sim = ContinuousSimJob(sim_id, req)
        sim.log(f"Blueprint Studio {__version__}, {time.strftime('%Y-%m-%d %H:%M')}")
        if piped:
            sim.log("Water comes from outside: making it from acid works on Vulcanus only, and this product cannot be made there.")
        with self._lock:  # in one go: of two searches started at once, the later one stops the earlier
            older = [s for s in self._sims.values() if s.status in ("running", "verifying")]
            self._sims[sim_id] = sim
            self._forget_old_sims()
        for old in older:
            self._halt(old)  # also kills the programs it has started, so that they do not run next to the new search

        threading.Thread(target=self._run_continuous_sim, args=(sim,), daemon=True).start()
        return sim_id

    def get_sim(self, sim_id: str) -> ContinuousSimJob | None:
        with self._lock:
            return self._sims.get(sim_id)

    def stop_sim(self, sim_id: str) -> bool:
        s = self.get_sim(sim_id)
        if s is None:
            return False
        self._halt(s)
        return True

    @staticmethod
    def _halt(sim: ContinuousSimJob) -> None:
        sim.stop_requested = True  # what polls it (the solver, the game) kills its program within 0.2 s
        with sim.lock:
            sender = sim._cmd_sender
        if sender is not None:
            sender({"cmd": "stop"})

    def set_sim_workers(self, sim_id: str, workers: int) -> int | None:
        s = self.get_sim(sim_id)
        if s is None:
            return None
        return s.set_live_workers(workers)

    def _run_continuous_sim(self, sim: ContinuousSimJob) -> None:
        with judge.simulator_only(sim.req.simulator_only):
            self._run_continuous_sim_body(sim)

    def _run_continuous_sim_body(self, sim: ContinuousSimJob) -> None:
        req = sim.req
        cfg = req.config
        if req.objective == "minimize_power":
            cfg = cfg.model_copy(update={"module_preset": ModulePreset.ECO_LOW_POWER})
            req.config = cfg
        workers = cfg.cpu_workers
        sim.active_workers = workers
        if not sim.is_part:
            limit_cores(workers, sim.sim_id)

        try:
            b_strat = (
                BeaconStrategy.NONE
                if req.objective == "minimize_power" or cfg.beacon_strategy == BeaconStrategy.NONE
                else (BeaconStrategy.SANDWICH if req.objective == "max_output_beacons" else BeaconStrategy.COMPACT)
            )
            whole = cfg = settled(cfg)
            req.config = whole
            multi = is_multi(whole)
            total_goal = sum(o.items_per_sec for o in orders_of(whole)) if multi else whole.target_items_per_sec
            if not multi and (self._run_furnaces(sim, whole) or self._run_heated(sim, whole)):
                return
            # Something spoils: only cells made of rows take spoilage out, and the factory is made as one module
            rots = careful(solve_production_dag(whole).stages)
            copies = sim.copies = 1 if (multi or rots or req.modules == "long_rows") else choose_copies(whole, (b_strat,) if b_strat == BeaconStrategy.NONE else (BeaconStrategy.NONE, b_strat), sim.least_copies)
            if not multi and req.book and not sim.is_part and not rots and self._run_book(sim, whole):
                return
            cfg = whole if multi else module_config(whole, copies)  # from here on one module is designed
            dag_preview = solve_production_dag(cfg)
            total_machs = sum(s.machine_count for s in dag_preview.stages)
            if multi:
                wants = ", ".join(f"{o.recipe} @ {o.items_per_sec}/s" for o in orders_of(whole))
                sim.log(f"Targets ({len(orders_of(whole))} products): {wants} ({len(dag_preview.stages)} stages, {total_machs} machines, {workers} threads).")
            else:
                sim.log(
                    f"Target: {cfg.target_recipe} @ {whole.target_items_per_sec}/s ({len(dag_preview.stages)} stages, {workers} threads): "
                    f"{copies} module(s) of {total_machs} machines."
                )

            def finished(module: BlueprintVariant, count: int = copies) -> BlueprintVariant:
                """The whole factory made of this module, scored."""
                draft = module
                one = whole if multi else module_config(whole, count)
                module = tidied(module, one)
                if count == 1:
                    cut = without_wall_lanes(module, one)  # a single module needs no lanes along its walls
                    if not multi or exits_side_by_side(cut, one)[0]:
                        module = cut
                beside = preview(module, count, one) if count > 1 and req.modules == "row" else None
                v = beside or stack(module, count, cfg.pole_type)
                if whole.add_lamps:
                    v = add_lamps(v)
                if not sim.is_part and storms.on_fulgora(whole):
                    v = storms.with_rods(v)
                v = remember(sim, v, module, draft)
                score_variant(v, req.objective, total_goal)
                if sim.current_step in SEARCHED:
                    sim.note_found(v)
                v.audit = audit_variant(v, whole)
                v.ai_diagnosis = _diagnose_variant(v)
                return v

            stag_ms = int(round(req.stagnation_window_sec * 1000.0))
            max_ms = int(round(req.max_time_sec * 1000.0))
            fp = f"{_config_fingerprint(whole, req.objective)}|{req.modules}"
            seed_pl: dict[str, Any] | None = None
            with self._lock:
                cached = self._warm_cache.get(fp) if req.warm_start else None
            if cached is not None:
                seed_pl = cached["seed"]
                sim.warm_started = True
                sim.warm_run_number = int(cached.get("runs", 1)) + 1
                sim.warm_prev_eff = float(cached.get("best_eff", 0.0))
                sim.log(f"🔥 50/50 Hybrid Warm-Start (Run #{sim.warm_run_number}) from previous best eff={sim.warm_prev_eff:.3f}.")

            # This engine plans its own beacons, so it may need a different number of machines
            block_machs = sum(s.machine_count for s in solve_production_dag(cfg, beacon_strategy_override=b_strat).stages)
            sim.step("plan", machines=total_machs, modules=copies)
            raw: list[BlueprintVariant] = []  # block layouts as the engine made them, fed from the top
            walls: dict[str, BlueprintVariant] = {}
            with self._lock:
                previous = self._best_before.get(fp) if req.warm_start else None
            if previous is not None:
                walls["previous"] = previous
            if walls:
                with sim.lock:
                    self._record(sim, walls, True, 0.0)
            if multi and not sim.is_part:  # first: it is quick to show something, and the common factory gets the time left
                self._run_apart(sim, whole, walls, finished)
                if "apart" in walls:
                    with sim.lock:
                        self._record(sim, walls, True, 0.0)
                # The lines may have used up the time: the common factory is searched all the same, and longest when it is all there is
                left = COMMON_BESIDE if "apart" in walls else COMMON_ALONE
                sim.modules_from = max(sim.modules_from, time.perf_counter() - req.max_time_sec * (1 - left))
            only_rows = req.modules == "long_rows" and not sim.is_part
            # First what people build: it is ready in seconds, wins more than half of the time and is tested while the search goes on
            tested: Future[None] | None = None
            if not multi and not sim.is_part and not only_rows and not is_loop(cfg.target_recipe) and not is_refinery_recipe(cfg.target_recipe):
                tested = self._ready_shapes(sim, whole, walls, finished)
            if only_rows and (multi or rots or is_loop(cfg.target_recipe) or is_refinery_recipe(cfg.target_recipe)):
                raise ValueError(NO_LONG_ROWS)
            if only_rows or multi:
                sim.skip("block", "multi_product" if multi else "not_needed")
            elif is_loop(cfg.target_recipe):
                self._run_loop(sim, whole, walls, finished)
            elif is_refinery_recipe(cfg.target_recipe):
                self._run_refinery(sim, whole, walls, finished)
            elif not vlsi_engine_available():
                sim.skip("block", "no_engine")
            elif rots:
                sim.skip("block", "spoils")
            elif is_silo(solve_production_dag(whole).stages):  # the engine knows nothing of a silo: its layouts stand still
                sim.skip("block", "not_needed")
            elif max(total_machs, block_machs) > MAX_BLOCK_MACHINES:
                sim.skip("block", "too_big")
            else:
                sim.begin("block")
                sim.step("block")
                block_from = time.perf_counter()
                sim.engine_used = f"Rust 2D VLSI {__version__} (Warm 50/50)" if sim.warm_started else f"Rust 2D VLSI {__version__}"
                sim.phase = f"Rust 2D VLSI streaming ({workers} threads) — auto-stop <+{req.min_improve_pct:.1f}% / {req.stagnation_window_sec:.0f}s"

                def _on_tick(msg: dict[str, Any], variants: list[BlueprintVariant] | None) -> None:
                    with sim.lock:
                        el_s = round(float(msg.get("elapsed_ms", 0)) / 1000.0, 2)
                        sim.elapsed_sec = el_s
                        sim.placement_evals = int(msg.get("placement_evals", 0))
                        sim.routing_evals = int(msg.get("routing_evals", 0))
                        sim.best_eff = float(msg.get("best_eff", 0.0))
                        # Once there is a finished layout, its size is what counts, not the engine's own draft
                        # A finished layout counts, not the engine's own draft: a result kept from before stays on the chart
                        sim.best_area = min(v.area for v in walls.values()) if walls else int(msg.get("best_area", 0))
                        sim.best_ips = float(msg.get("best_ips", 0.0))
                        sim.best_power_mw = float(msg.get("best_power_mw", 0.0))
                        sim.stagnation_sec = round(float(msg.get("stagnation_ms", 0)) / 1000.0, 2)
                        imp = bool(msg.get("improved", False))
                        # Always record every tick (including failed attempts before first routed solution!)
                        sim.history.append(
                            {
                                "t": el_s,
                                "eff": round(sim.best_eff, 4),
                                "area": sim.best_area,
                                "ips": round(sim.best_ips, 2),
                                "pwr": round(sim.best_power_mw, 2),
                                "evals": sim.placement_evals,
                                "routes": sim.routing_evals,
                                "imp": imp,
                                "algo": "block",
                            }
                        )
                        sim.history = _thin_history(sim.history)
                    # A draft whose machines cannot get what they need (too few inserters, broken flow) is not a result
                    variants = [x for x in variants or [] if not x.flow_problems]
                    if variants:
                        raw[:] = variants
                        v = next(iter(on_side_walls(variants[0], cfg, b_strat, 0.25, max(1, workers // 4))), None)
                        if v is not None and ("block" not in walls or v.area < sim.module_of[walls["block"].variant_id].area):
                            walls["block"] = finished(v)
                            with sim.lock:
                                self._record(sim, walls, True, sim.stagnation_sec)

                def _reg_sender(fn: Any) -> None:
                    with sim.lock:
                        sim._cmd_sender = fn

                stream_rust_vlsi(
                    cfg=cfg,
                    beacon_strategy=b_strat,
                    objective=req.objective,
                    stagnation_window_ms=stag_ms,
                    min_improve_pct=req.min_improve_pct,
                    max_time_ms=max_ms,
                    workers=workers,
                    seed=sim.req.seed if sim.req.seed is not None else int(time.time() * 1000) & 0xFFFF_FFFF,
                    stop_check=lambda: sim.stop_requested or sim.beaten() or (not raw and time.perf_counter() - block_from > BLOCK_GIVE_UP_SEC),
                    on_tick=_on_tick,
                    max_workers=os.cpu_count() or workers,
                    register_cmd_sender=_reg_sender,
                    seed_placement=seed_pl,
                )

            # The other block layouts may need less space once they are fed from the left
            fed = [] if sim.beaten() else [v for b in raw[:4] for v in on_side_walls(b, cfg, b_strat, 1.0, workers)[:3] if not v.flow_problems]
            if fed:
                fed.sort(key=lambda v: (v.area, len(v.entities)))
                walls["block"] = finished(fed[0])  # stays as it is, in case the tighter ones are too slow in the game
                with sim.lock:
                    self._record(sim, walls, True, 0.0)
                    sim.keep("block", walls["block"])
                    sim.engine_used = "Second stage: pulling together"
                tight = [v for v in pull(fed, cfg, PULL_SEC, workers) if v.area < fed[0].area]
                for i, v in enumerate(tight[:3]):
                    walls[f"block{i}"] = finished(v)
                with sim.lock:
                    sim.tools["pull"]["tries"] += len(fed)
                    if tight:
                        sim.keep("block_pull", walls["block0"])
                        sim.count_tools({}, [_pulled_gain(fed[0], tight[0])])
                        self._record(sim, walls, True, 0.0, "pull")
            if "block" in walls:
                with sim.lock:
                    self._record(sim, walls, True, 0.0)

            # Save best discovered layout into fingerprint warm-start cache for next run!
            if raw and sim.best_eff > 0:
                top_v = raw[0]
                with self._lock:
                    prev_c = self._warm_cache.get(fp)
                    runs_n = int(prev_c.get("runs", 0)) + 1 if prev_c else 1
                    if prev_c is None or top_v.score <= float(prev_c["best_score"]):
                        self._warm_cache[fp] = {
                            "seed": _extract_seed_placement(top_v),
                            "best_eff": sim.best_eff,
                            "best_score": top_v.score,
                            "best_area": top_v.area,
                            "runs": runs_n,
                        }
                        _keep_last(self._warm_cache)
                    else:
                        prev_c["runs"] = runs_n

            looped = is_loop(cfg.target_recipe) or is_refinery_recipe(cfg.target_recipe)
            if looped:
                pass
            elif any(k.startswith("block") for k in walls):
                sim.end()
            elif sim.working == "block":
                sim.end("failed", "no_layout")
            # One block is good for small factories, but a puzzle of cells may still beat it
            solved = bool(walls)
            if only_rows:
                sim.skip("puzzle", "not_needed")
                self._run_long_rows(sim, whole, walls)
                solved = bool(walls)
                if not solved and not sim.stop_requested:
                    raise ValueError(NO_LONG_ROWS)
            elif looped:
                sim.skip("puzzle", "not_needed")
            elif walls and total_machs < MIN_PUZZLE_MACHINES and not rots and not multi:
                sim.skip("puzzle", "too_small")
            elif sim.beaten():
                sim.skip("puzzle", "beaten")
            elif not sim.stop_requested:
                # Which of the two is smaller cannot be told beforehand (three factories, 12 searches: about half each)
                rows_too = copies > 1 and not sim.is_part and req.modules != "tower" and oracle_available() and not judge.alone()
                if rows_too and workers >= MIN_WORKERS_AT_ONCE:
                    solved = self._cells_and_rows(sim, cfg, whole, walls, finished) or solved
                else:
                    try:
                        solved = self._run_cells(sim, cfg, walls, finished) or solved
                    except Stopped:
                        raise
                    except Exception as exc:  # with the joined lines in hand, a fault of the common factory takes nothing away
                        if "apart" not in walls:
                            raise
                        sim.log(f"The common factory could not be searched: {exc}")
                        sim.end("failed", "unbuildable")
                    if rows_too and not sim.stop_requested and not sim.beaten():
                        self._run_long_rows(sim, whole, walls)
            if solved or rots or only_rows or multi:
                sim.skip("rows", "not_needed")
            elif not sim.stop_requested:
                self._run_rows(sim, whole, b_strat, total_machs * copies, walls, {}, max_seconds=min(30.0, req.max_time_sec))
                sim.end()
            # Parts lost to modules in every measurement and take minutes: only with time to spare
            left = req.max_time_sec - (time.perf_counter() - sim.started_at)
            if not multi and not sim.is_part and not rots and not looped and req.modules == "row" and not sim.stop_requested and not sim.beaten() and left >= PART_SEC:
                self._run_sections(sim, whole, late=True, shown=walls)
                if sim.from_parts is not None:
                    walls["parts"] = sim.from_parts
                    with sim.lock:
                        self._record(sim, walls, True, 0.0)

            if tested is not None:  # the list is put in order only when all is known
                if not tested.done():
                    sim.step("test")
                tested.result()
            if not sim.stop_requested and not rots and not looped and not multi:
                merge_belts(sim, whole)
            winner = sim.variants[0] if sim.variants else None
            if winner is not None and winner.items_per_sec > 0:
                with self._lock:
                    self._best_before.pop(fp, None)  # to the end: the newest stays longest
                    self._best_before[fp] = winner
                    _keep_last(self._best_before)

            if (whole.add_roboports or whole.add_lamps or storms.on_fulgora(whole)) and not sim.stop_requested:
                self._add_extras(sim, whole, walls)

            # Without the game the simulator checks every finished layout, also the ones that fell off the short list
            if judge.alone() and sim.variants and not sim.stop_requested:
                self._check_in_simulator(sim, whole, walls)
                if not sim.is_part:
                    self._more_machines(sim, whole)
                    if req.modules == "repeat" and not sim.stop_requested:
                        self._make_piece(sim, whole)
                self._last_point(sim)

            # Optional automatic Factorio 2.1 Batch Oracle verification right after convergence!
            # Several products: always, because a layout that misses one of the rates is not offered at all
            if (req.auto_verify_oracle or multi) and not req.simulator_only and sim.variants and oracle_available() and not sim.stop_requested:
                with sim.lock:
                    sim.status = "verifying"
                    sim.step("test")
                    sim.phase = "🎮 Verifying top blueprints inside real Factorio 2.1..."
                # A piece for repeating is chosen among all that hold, and of several products each has to hold: then every layout is measured
                every = req.modules == "repeat" or multi
                todo, enough = ([v for v in sim.variants[:4] if v.real_items_per_sec is None], None) if every else still_open(sim.variants[:4], whole)
                ticks = max(PROOF_TICKS, *(ticks_for_rate(o.items_per_sec) for o in orders_of(whole)))
                rep = verify_variants_in_factorio(todo, whole, measure_ticks=ticks, stop=lambda: sim.stop_requested, enough=enough)
                for line in game_notes(rep):
                    sim.log(line)
                real = {r["variant_id"]: r["real_items_per_sec"] for r in rep["results"]}
                real_prod = {r["variant_id"]: r["real_products"] for r in rep["results"] if "real_products" in r}
                goal = whole.target_items_per_sec
                for v in sim.variants:
                    if v.variant_id in real_prod and multi:
                        note_products(v, real_prod[v.variant_id], alone=False)
                        ok_all = all_reach(real_prod[v.variant_id], whole, alone=False)
                        if ok_all and REQUIRE_BACKUP_ISOLATION and not sim.stop_requested:
                            bkp = verify_backup_in_factorio(v, whole, measure_ticks=ticks, stop=lambda: sim.stop_requested)
                            if not bkp["passed"]:
                                for msg in bkp.get("failures", []):
                                    sim.log(f"Refused ({v.tile_width}x{v.tile_height}): {msg}.")
                                note_products(v, {p.item: 0.0 for p in v.products}, alone=False)
                                ok_all = False
                        sim.note_test(v.area, v.real_items_per_sec or 0.0, goal, ok_all)
                    elif v.variant_id in real:
                        need = min(goal, v.items_per_sec)
                        sim.note_test(v.area, real[v.variant_id], need, reaches_rate(real[v.variant_id], need, cfg.target_recipe))
                with sim.lock:
                    sim.oracle_report = rep
                    if not multi:
                        for v in sim.variants:
                            v.real_items_per_sec = real.get(v.variant_id, v.real_items_per_sec)
                    # What misses its rate in the game goes behind the ones that reach it
                    sim.variants.sort(
                        key=lambda v: (not variant_reaches(v, whole, False)) if multi else (v.variant_id in real and not reaches_rate(real[v.variant_id], min(whole.target_items_per_sec, v.items_per_sec), whole.target_recipe))
                    )
                    sim.version += 1
                if not sim.is_part:
                    self._more_machines(sim, whole)
                    if not multi and req.modules == "repeat" and not rots and not sim.stop_requested:
                        self._make_piece(sim, whole)
                self._last_point(sim)

            if not sim.stop_requested and sim.book is None:
                settle(sim, whole)
                self._last_point(sim)
                if multi and not sim.variants and sim.short and not sim.is_part:
                    raise ValueError(f"No layout makes every product at its rate (the closest one: {sim.short}). Ask for less, or take faster belts or machines.")
                if not sim.variants and not sim.is_part and "no_split" in {run.note for run in sim.algorithms.values()}:
                    raise ValueError("No layout was found: the factory could not be divided into parts that work with these machines, belts and inserters. "
                                     "Let some of the half products come from outside, ask for less, or allow faster belts and inserters.")
                if not sim.variants and not sim.is_part and whole.pole_type != "auto_substation":
                    pole = POLES[whole.pole_type].display_name
                    raise ValueError(f"No layout was found that the chosen power pole ({pole}) can power. Choose another pole.")

            with sim.lock:
                sim.step(None)
                sim.elapsed_sec = round(time.perf_counter() - sim.started_at, 2)
                if sim.stop_requested:
                    sim.status = "stopped"
                    sim.stop_reason = "manual"
                    sim.phase = f"Stopped manually at {sim.elapsed_sec:.1f}s ({sim.placement_evals:,} evals)"
                else:
                    sim.status = "converged"
                    sim.stop_reason = "beaten" if sim.given_up else "converged"
                    sim.phase = f"Converged in {sim.elapsed_sec:.1f}s — <+{req.min_improve_pct:.1f}% over {req.stagnation_window_sec:.0f}s ({sim.placement_evals:,} evals)"
            self._save_result(sim)
        except Stopped:  # a game was killed in the middle of a measurement
            with sim.lock:
                sim.elapsed_sec = round(time.perf_counter() - sim.started_at, 2)
                sim.status, sim.stop_reason = "stopped", "manual"
                sim.phase = f"Stopped manually at {sim.elapsed_sec:.1f}s ({sim.placement_evals:,} evals)"
            self._save_result(sim)
        except Exception as exc:
            with sim.lock:
                sim.status = "error"
                sim.error = str(exc)
                sim.phase = f"Error: {exc}"
        finally:
            with sim.lock:
                sim.end()
                for name, run in sim.algorithms.items():
                    if run.state == "waiting":
                        sim.skip(name, "stopped")
            sim.active_workers = 0
            if not sim.is_part:
                release_cores(sim.sim_id)  # the last search to end gives all cores back
                with self._lock:
                    self._forget_old_sims()

    def _ready_shapes(self, sim: ContinuousSimJob, whole: StudioConfig, walls: dict[str, BlueprintVariant],
                      finished: Callable[..., BlueprintVariant]) -> Future[None] | None:
        """Shapes people build, which may hold the whole factory in one piece, however many modules the search makes. They are
        shown at once and tested beside the search."""
        sim.step("whole")
        shapes: list[BlueprintVariant] = []
        try:
            for i, v in enumerate(whole_patterns(whole)[:4]):
                if sim.stop_requested:
                    break
                walls[f"pattern{i}"] = finished(v, 1)
                shapes.append(walls[f"pattern{i}"])
                sim.log(f"One piece as people build it: {v.tile_width}x{v.tile_height}.")
                if (fewer := merged(walls[f"pattern{i}"], whole)) is not None:  # shown at once with as few belts as it needs
                    score_variant(fewer, sim.req.objective, whole.target_items_per_sec)
                    walls[f"pattern{i}m"] = fewer
                    shapes.append(fewer)
            if (rows := smelting.rows_for(whole)) is not None:
                walls["furnaces"] = self._described(sim, rows, whole)
                sim.log(f"Rows of furnaces: {rows.copies}, {rows.tile_width}x{rows.tile_height}. Their ore belts have to be full on both lanes.")
        except Exception as exc:  # noqa: BLE001 - a shape that cannot be made is simply not offered
            sim.log(f"No piece as people build it: {exc}")
        with sim.lock:
            self._record(sim, walls, True, 0.0)
        shapes = sorted((v for v in shapes if fits_pole(v, whole.pole_type)), key=lambda v: v.score)[:4]
        quiet = judge.alone()
        if not shapes or sim.stop_requested or not (quiet or (sim.req.auto_verify_oracle and oracle_available())):
            return None

        def test() -> None:
            sim.beside("test", True)
            try:
                with judge.simulator_only(quiet):  # threads do not inherit "without the game"
                    self._test_shapes(sim, whole, shapes, walls)
            except Stopped:
                pass
            except Exception as exc:  # noqa: BLE001 - then they are tested at the end, as everything else
                sim.log(f"The ready shapes could not be tested yet: {exc}")
            finally:
                sim.beside("test", False)

        pool = ThreadPoolExecutor(1, thread_name_prefix="shapes")
        job = pool.submit(test)
        pool.shutdown(wait=False)
        return job

    def _test_shapes(self, sim: ContinuousSimJob, whole: StudioConfig, shapes: list[BlueprintVariant], walls: dict[str, BlueprintVariant]) -> None:
        goal = whole.target_items_per_sec
        todo, enough = still_open(shapes, whole)
        rep = judge.checker(verify_variants_in_factorio)(todo, whole, measure_ticks=max(PROOF_TICKS, ticks_for_rate(goal)), stop=lambda: sim.stop_requested, enough=enough)
        if sim.stop_requested or rep.get("stopped"):
            return
        for line in game_notes(rep):
            sim.log(line)
        real = {r["variant_id"]: r["real_items_per_sec"] for r in rep["results"]}
        with sim.lock:
            for v in todo:
                if v.variant_id not in real:
                    continue
                rate, need = real[v.variant_id], min(goal, v.items_per_sec)
                judge.note(v, rate)
                ok = judge.reaches(rate, need, whole.target_recipe)
                sim.note_test(v.area, rate, need, ok)
                if ok:
                    sim.shape = v if sim.shape is None or v.score < sim.shape.score else sim.shape
                    sim.keep("shape", v)
            if real:
                self._record(sim, dict(walls), True, 0.0)
        if sim.shape is not None:
            sim.log(f"A ready shape holds in {judge.place()}: {sim.shape.area} tiles. The search goes on.")

    def _cells_and_rows(self, sim: ContinuousSimJob, cfg: StudioConfig, whole: StudioConfig, walls: dict[str, BlueprintVariant],
                        finished: Callable[[BlueprintVariant], BlueprintVariant]) -> bool:
        """The puzzle of cells and the long rows at once, half of the threads each. One after the other took 1.6 times as long
        and the factories were not smaller. The rows are shown when both are ready: `walls` belongs to the puzzle till then."""
        half = whole.cpu_workers // 2
        rows: dict[str, BlueprintVariant] = {}
        enough = threading.Event()
        started = time.perf_counter()
        with ThreadPoolExecutor(1, thread_name_prefix="long-rows") as pool:
            sim.lent_workers = half
            job = pool.submit(self._run_long_rows, sim, whole.model_copy(update={"cpu_workers": half}), rows, enough)
            job.add_done_callback(lambda _: setattr(sim, "lent_workers", 0))  # the puzzle goes on with all of them
            sim.beside("rows", True)
            job.add_done_callback(lambda _: sim.beside("rows", False))
            try:
                solved = self._run_cells(sim, cfg.model_copy(update={"cpu_workers": whole.cpu_workers - half}), walls, finished)
            except BaseException:
                enough.set()
                raise
            if not job.done():
                sim.step("rows")
                with sim.lock:
                    sim.engine_used = "Long rows: finishing"
            try:
                job.result()
            except Stopped:
                raise
            except Exception as exc:  # noqa: BLE001 - the puzzle has its result, whatever happens to the rows
                sim.log(f"The long rows ended with an error: {exc}")
        with sim.lock:
            sim.log(f"Puzzle and long rows at once: {time.perf_counter() - started:.0f}s.")
            if rows:
                walls.update(rows)
                self._record(sim, walls, True, 0.0)
        return solved or bool(rows)

    def _run_furnaces(self, sim: ContinuousSimJob, whole: StudioConfig) -> bool:
        """Furnaces that burn fuel: rows with one shape, nothing to search for. True = done here."""
        if sim.is_part or not smelting.burns(whole.target_recipe, whole.machines):
            return False
        v = smelting.rows_for(whole)
        assert v is not None
        sim.copies = v.copies
        sim.step("whole")
        for name in sim.algorithms:
            sim.skip(name, "not_needed")
        sim.log(f"Rows of furnaces: {v.copies} of {v.stages[0].machine_count // v.copies} each, {v.tile_width}x{v.tile_height}.")
        if whole.quality != QualityTier.NORMAL:
            sim.log("Furnaces that burn coal are placed in normal quality.")
        v = self._described(sim, v, whole)
        with sim.lock:
            self._record(sim, {"furnaces": v}, True, 0.0)
        if judge.alone() and not sim.stop_requested:
            self._check_in_simulator(sim, whole, {"furnaces": v})
        elif sim.req.auto_verify_oracle and oracle_available() and not sim.stop_requested:
            self._test_made_by_rule(sim, whole, v)
        self._finish_made_by_rule(sim)
        return True

    def _run_heated(self, sim: ContinuousSimJob, whole: StudioConfig) -> bool:
        """Aquilo: rows with heat pipes, made by rule for some products (`aquilo.py`). True = done here. Only the game
        knows heat, so without it the rows are shown untested."""
        if sim.is_part or not aquilo.asked(whole):
            return False
        line = aquilo_book.line_for(whole)
        if line is not None:
            self._heated_book(sim, whole, line)
            return True
        v = aquilo.rows_for(whole)
        if v is None:
            sim.no_heating = aquilo.why_not(whole)
            sim.log("No heated rows fit these settings: the usual layouts follow, without heating.")
            return False
        sim.step("whole")
        for name in sim.algorithms:
            sim.skip(name, "not_needed")
        sim.log(f"Heated rows for Aquilo, the last step only: {v.stages[0].machine_count} machines, {v.tile_width}x{v.tile_height}, "
                f"{v.heat_mw} MW of heat ({heat.towers(v.heat_mw)} heating tower(s)).")
        # roboports and lamps are left out: roboports freeze, and no heat reaches them
        v = self._described(sim, v, whole.model_copy(update={"add_roboports": False, "add_lamps": False}))
        with sim.lock:
            self._record(sim, {"heated": v}, True, 0.0)
        if sim.req.auto_verify_oracle and oracle_available() and not judge.alone() and not sim.stop_requested:
            self._test_made_by_rule(sim, whole, v)
        else:
            sim.log("Not tested: only the game knows heat.")
        self._finish_made_by_rule(sim)
        return True

    def _heated_book(self, sim: ContinuousSimJob, whole: StudioConfig, line: aquilo_book.Line) -> None:
        """A whole line for Aquilo: one heated page for every step, as a book (`aquilo_book.py`). Every page is tested
        on the planet by itself."""
        sim.step("whole")
        for name in sim.algorithms:
            sim.skip(name, "not_needed")
        mw = sum(b["heat_mw"] for b in line.blocks)
        sim.log(f"Heated pages for Aquilo, one for every step: {len(line.blocks)} pages, {mw:.1f} MW of heat in all "
                f"({heat.towers(mw)} heating tower(s)).")
        if line.missing:
            sim.log(f"No page, bring ready: {', '.join(line.missing)}.")
        pages = []
        for v in line.pages:
            one = line.configs[v.variant_id]
            label = v.path_name
            v = self._described(sim, v, one)
            v.path_name = label
            pages.append(v)
        with sim.lock:
            sim.book, sim.block_cfgs, sim.variants = line.blocks, line.configs, pages
            sim.version += 1
        if sim.req.auto_verify_oracle and oracle_available() and not judge.alone() and not sim.stop_requested:
            self._test_heated_book(sim, whole)
        else:
            sim.log("Not tested: only the game knows heat.")
        self._finish_made_by_rule(sim)

    @staticmethod
    def _test_heated_book(sim: ContinuousSimJob, whole: StudioConfig) -> None:
        with sim.lock:
            sim.status = "verifying"
            sim.step("test")
            sim.phase = "Checking in real Factorio..."
            pages, own = list(sim.variants), dict(sim.block_cfgs)
        ticks = max(PROOF_TICKS, *(ticks_for_rate(v.items_per_sec) for v in pages))
        rep = verify_variants_in_factorio(pages, whole, measure_ticks=ticks, timeout_sec=600.0, own=own, stop=lambda: sim.stop_requested)
        for line in [*game_notes(rep), *([f"Factorio could not check the pages: {rep['error']}"] if rep.get("error") and not sim.stop_requested else [])]:
            sim.log(line)
        got = {r["variant_id"]: r for r in rep["results"]}
        with sim.lock:
            for b, v in zip(sim.book or [], pages):
                r = got.get(v.variant_id)
                if r is None:
                    continue
                v.real_items_per_sec = r["real_items_per_sec"]
                b["real"] = round(r["real_items_per_sec"] * b["copies"], 3)
                sim.log(f"Page {b['number']} ({b['item']}): {r['real_items_per_sec']}/s of {v.items_per_sec}/s planned"
                        + (f", coldest heat pipe {r['heat_min']} degrees." if not r.get("frozen") and r.get("heat_min") is not None else "."))
                aim = own[v.variant_id].target_items_per_sec  # what the line needs of this page, not all it could make
                sim.note_test(v.area, r["real_items_per_sec"], aim, reaches_rate(r["real_items_per_sec"], aim, own[v.variant_id].target_recipe))
            sim.oracle_report = rep
            sim.version += 1

    @staticmethod
    def _test_made_by_rule(sim: ContinuousSimJob, whole: StudioConfig, v: BlueprintVariant) -> None:
        with sim.lock:
            sim.status = "verifying"
            sim.step("test")
            sim.phase = "Checking in real Factorio..."
        rep = verify_variants_in_factorio([v], whole, measure_ticks=max(PROOF_TICKS, ticks_for_rate(v.items_per_sec)), stop=lambda: sim.stop_requested)
        for line in [*game_notes(rep), *([f"Factorio could not check the rows: {rep['error']}"] if rep.get("error") and not sim.stop_requested else [])]:
            sim.log(line)
        for r in rep["results"]:
            v.real_items_per_sec = r["real_items_per_sec"]
            sim.log(f"Factorio: {r['real_items_per_sec']}/s of {v.items_per_sec}/s planned.")
            if v.planet and not r.get("frozen") and r.get("heat_min") is not None:
                sim.log(f"Nothing froze; the coldest heat pipe had {r['heat_min']} degrees.")
            score_variant(v, sim.req.objective, whole.target_items_per_sec)
            sim.note_test(v.area, r["real_items_per_sec"], v.items_per_sec, reaches_rate(r["real_items_per_sec"], v.items_per_sec))
        with sim.lock:
            sim.oracle_report = rep
            sim.version += 1

    def _finish_made_by_rule(self, sim: ContinuousSimJob) -> None:
        with sim.lock:
            sim.step(None)
            sim.elapsed_sec = round(time.perf_counter() - sim.started_at, 2)
            sim.status, sim.stop_reason = ("stopped", "manual") if sim.stop_requested else ("converged", "converged")
            sim.phase = f"{'Stopped manually at' if sim.stop_requested else 'Converged in'} {sim.elapsed_sec:.1f}s"
        self._save_result(sim)

    @staticmethod
    def _described(sim: ContinuousSimJob, v: BlueprintVariant, whole: StudioConfig) -> BlueprintVariant:
        """Scored and audited as it is: pulling it together would break the shape that lets rows stand under each other."""
        v = with_extras(v, whole)
        v = remember(sim, v, v, v)
        score_variant(v, sim.req.objective, whole.target_items_per_sec)
        v.audit = audit_variant(v, whole)
        v.ai_diagnosis = _diagnose_variant(v)
        return v

    @staticmethod
    def _add_extras(sim: ContinuousSimJob, whole: StudioConfig, walls: dict[str, BlueprintVariant]) -> None:
        """Roboports and lamps for the layouts that are left, before the last test: what got roboports is measured again."""
        done: dict[str, BlueprintVariant] = {}

        def extra(v: BlueprintVariant) -> BlueprintVariant:
            if v.variant_id not in done:
                new = with_extras(v, whole)
                if new is not v:
                    score_variant(new, sim.req.objective, whole.target_items_per_sec)
                    new.audit, new.ai_diagnosis = audit_variant(new, whole), _diagnose_variant(new)
                done[v.variant_id] = new
            return done[v.variant_id]

        with sim.lock:
            shown = list(sim.variants)
        # The game tests four at a time; without the game the simulator checks all of them
        new = [extra(v) for v in (shown if judge.alone() or not whole.add_roboports else shown[:4])]
        for k in walls:
            walls[k] = extra(walls[k])
        if whole.add_roboports and new:
            new.sort(key=lambda v: (big_enough(v) and not has_roboports(v), v.score))  # those that wanted one and got none come last
            if sim.req.modules == "repeat":
                sim.log("Roboports: the piece to be repeated is made without them.")
            sim.log(f"Roboports: {sum(e.name == 'roboport' for e in new[0].entities)} in the best layout, {new[0].tile_width}x{new[0].tile_height}."
                    if has_roboports(new[0]) else f"Roboports: none, no side of the layout has {WORTH_FROM} tiles." if not big_enough(new[0]) else "Roboports: no place for them was found that a pole can power.")
        with sim.lock:
            sim.variants = new
            sim.version += 1

    def _run_refinery(self, sim: ContinuousSimJob, whole: StudioConfig, walls: dict[str, BlueprintVariant], finished: Callable[..., BlueprintVariant]) -> None:
        """3-product oil refinery (`refinery.py`): dedicated row generator with 2 fluid inputs and 3 fluid outputs."""
        sim.step("whole")
        found = whole_patterns(whole)
        if not found:
            raise ValueError("Could not build a 3-product refinery layout for these settings. Try another pole type.")
        for i, v in enumerate(found[:2]):
            walls[f"pattern{i}"] = finished(v, 1)
            sim.log(f"Refinery row: {v.tile_width}x{v.tile_height}.")
        with sim.lock:
            self._record(sim, walls, True, 0.0)

    def _run_loop(self, sim: ContinuousSimJob, whole: StudioConfig, walls: dict[str, BlueprintVariant], finished: Callable[..., BlueprintVariant]) -> None:
        """A recipe that takes back a part of what it gives has one shape (`loops.py`): the biggest block that holds, as often as it takes."""
        sim.step("whole")
        for count in range(1, MOST_LOOPS + 1):
            one = module_config(whole, count)
            found = whole_patterns(one)
            if whole.beacon_strategy != BeaconStrategy.NONE:  # slow arms cannot keep up with beacons: more machines without them can
                found += whole_patterns(one.model_copy(update={"beacon_strategy": BeaconStrategy.NONE}))
            found.sort(key=lambda v: v.area)
            for i, v in enumerate(found[:2]):
                walls[f"pattern{i}"] = finished(v, count)
                sim.log(f"A block with a loop: {v.tile_width}x{v.tile_height}, {count} of them.")
            if found:
                break
        else:
            least = module_config(whole.model_copy(update={"target_items_per_sec": 0.01, "beacon_strategy": BeaconStrategy.NONE}), 1)
            if not whole_patterns(least):  # not the amount is in the way
                arm = "fast" if whole.target_recipe == "coal-liquefaction" else "long-handed"  # one plain arm is too slow for a refinery
                raise ValueError(f"This block needs {arm} inserters and a small or medium pole. Allow them in the parameters.")
            raise ValueError("No block with a loop holds this much. Ask for less, or build several of them.")
        with sim.lock:
            self._record(sim, walls, True, 0.0)

    @staticmethod
    def _check_in_simulator(sim: ContinuousSimJob, whole: StudioConfig, walls: dict[str, BlueprintVariant]) -> None:
        """Every finished layout through the simulator. Those that pass come first, then the ones it does not know (not
        checked), and last the ones that make too little."""
        with sim.lock:
            sim.status = "verifying"
            sim.step("test")
            sim.phase = "Checking the best blueprints in the simulator..."
            listed = {v.variant_id for v in sim.variants}
            shown = [*sim.variants, *(v for v in walls.values() if v.variant_id not in listed)]
        ticks = max(PROOF_TICKS, *(ticks_for_rate(o.items_per_sec) for o in orders_of(whole))) if is_multi(whole) else max(PROOF_TICKS, ticks_for_rate(whole.target_items_per_sec))
        todo = [v for v in shown if v.simulated_items_per_sec is None]
        rep = judge.simulated_report(todo, whole, ticks, stop=lambda: sim.stop_requested)
        real = {r["variant_id"]: r["real_items_per_sec"] for r in rep["results"]}
        real_prod = {r["variant_id"]: r["real_products"] for r in rep["results"] if "real_products" in r}
        for v in todo:
            if v.variant_id in real_prod and is_multi(whole):
                note_products(v, real_prod[v.variant_id], alone=True)
                sim.note_test(v.area, v.simulated_items_per_sec or 0.0, whole.target_items_per_sec, all_reach(real_prod[v.variant_id], whole, alone=True))
            elif v.variant_id in real:
                v.simulated_items_per_sec = real[v.variant_id]
                need = min(whole.target_items_per_sec, v.items_per_sec)
                sim.note_test(v.area, real[v.variant_id], need, judge.reaches(real[v.variant_id], need, whole.target_recipe))

        def rank(v: BlueprintVariant) -> tuple[int, float]:
            got = v.simulated_items_per_sec
            if got is None:
                return 1, v.score
            ok = variant_reaches(v, whole, True) if is_multi(whole) and v.products else judge.reaches(got, min(whole.target_items_per_sec, v.items_per_sec), whole.target_recipe)
            return (0 if ok else 2), v.score

        with sim.lock:
            sim.variants = sorted(shown, key=rank)[:8]
            sim.version += 1
        slow = sum(rank(v)[0] == 2 for v in shown)
        sim.log(f"Simulator: {len(shown) - slow} of {len(shown)} finished layouts pass or are not known to it, {slow} make too little.")

    @staticmethod
    def _last_point(sim: ContinuousSimJob) -> None:
        """After the test in Factorio the winner can be another layout than the last one on the chart: the chart ends on it."""
        with sim.lock:
            top = next(iter(sim.variants), None)
            if top is None or (sim.history and sim.history[-1].get("area") == top.area):
                return
            snap = max(sim.snaps, default=0) + 1
            sim.snaps[snap] = top
            sim.elapsed_sec = round(time.perf_counter() - sim.started_at, 2)
            sim.best_area, sim.best_ips = top.area, top.items_per_sec
            sim.history.append(
                {
                    "snap": snap, "t": sim.elapsed_sec, "eff": round(sim.best_eff, 4), "area": top.area, "ips": round(top.items_per_sec, 2),
                    "pwr": round(top.power_mw, 2), "evals": sim.placement_evals, "routes": sim.routing_evals, "imp": False,
                    "algo": None, "step": "test", "by": "",
                }
            )

    @staticmethod
    def _save_result(sim: ContinuousSimJob) -> None:
        """Keep the best layout for good, if Factorio confirmed it."""
        goal = sim.req.config.target_items_per_sec
        top = next(iter(sim.variants), None)
        if top is not None:
            line = summary(top.entities, sim.req.config)
            if line:
                sim.log(f"Made inside, at most a second / what its users can take at most: {line}.")
        if sim.book is not None:  # a book is kept whole, when every block reached its rate in Factorio
            if sim.req.save_result and sim.variants and all(b["real"] and b["real"] >= b["total"] * 0.97 for b in sim.book):
                try:
                    kept = saves.save(sim.variants[0], sim.req.model_dump(mode="json"), list(sim.event_log), auto=True, book=bundle(sim))
                    sim.log(f"{'Already saved' if kept['existed'] else 'Saved'} as {kept['id']}.")
                except OSError as exc:
                    sim.log(f"The book could not be saved: {exc}")
            return
        if not sim.req.save_result or top is None:
            return
        if is_multi(sim.req.config):
            if not variant_reaches(top, sim.req.config, False):
                return
        elif not reaches_rate(top.real_items_per_sec or 0.0, goal, sim.req.config.target_recipe):
            return
        try:
            kept = saves.save(top, sim.req.model_dump(mode="json"), list(sim.event_log), auto=True)
            sim.log(f"{'Already saved' if kept['existed'] else 'Saved'} as {kept['id']}.")
        except OSError as exc:
            sim.log(f"The result could not be saved: {exc}")


SESSION_MANAGER = StudioSessionManager()
