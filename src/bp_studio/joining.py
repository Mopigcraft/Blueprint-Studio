"""From modules to a whole factory: along a bus, placed freely, from parts for single products, or from long rows."""

from __future__ import annotations

from pathlib import Path

from concurrent.futures import ThreadPoolExecutor
import subprocess
import threading
import time

from bp_studio.assemble import Unbuildable
from bp_studio.auditor import audit_variant
from bp_studio.book import block_label, plan_book
from bp_studio.bus import LOOSE, ways_along_bus
from bp_studio.long_rows import TRIES, LongRows
from bp_studio.models import BlueprintVariant, StudioConfig
from bp_studio.multi import is_multi, variant_reaches, variant_worst_share
from bp_studio.modules import arrange, module_config, pull, tidied, uncrowded
from bp_studio import judge
from bp_studio.judge import too_slow, worth_testing
from bp_studio.oracle import best_known, oracle_available, reaches_rate, ticks_for_rate, verify_variants_in_factorio
from bp_studio.planner import _short, careful, solve_production_dag
from bp_studio.repeat import TESTED, repeatable, side_by_side
from bp_studio.roboports import has_roboports, with_extras
from bp_studio.scoring import score_variant
from bp_studio.search_state import LONG_WARMUP_TICKS, PROOF_TICKS, PULL_SEC, WARMUP_TICKS, ContinuousSimJob, SearchBase, _diagnose_variant
from bp_studio.sections import FULLNESS, Joiner, Section, plan_sections
from bp_studio.vlsi_bridge import vlsi_engine_available

PART_SEC = 150.0  # very big factories: for one part
PARTS_AT_ONCE = 3
JOIN_SEC = 120.0  # for wiring the parts
LONG_ROWS_SEC = 90.0  # big factories: joining long rows, after the copies of a module
ARRANGE_SEC = 40.0
MORE_GAIN = 1.02  # a second round of more machines only when the first one gave more than noise
MORE_MIN_SEC = 20.0  # without the game: with less of the time limit left, no second search with more machines
MAX_FREE_MODULES = 12  # more are only placed along a bus
MOST_PULLED = 8000  # things in a joined factory that is still pulled together: 12000 took 26 s and gained nothing
MUCH_WASTE = 0.4  # of the modules' own area, spent on joining them: worth another try, and a word to the user


def more_for(real: float, goal: float) -> float:
    """How many times the machines to try when Factorio measured `real` instead of `goal`.

    A small shortfall gets a little more (idea 99): green circuits 28.5/s made 27.6/s with two modules, a quarter more machines
    gave three modules and 41.4/s. Far below the goal it stays at least a quarter more, at most three times.
    """
    need = goal / max(0.01, real)
    if need <= 1.15:
        return max(1.03, need * 1.03)
    return max(1.25, min(3.0, need * 1.1))


class Joining(SearchBase):
    """From modules to a whole factory: along a bus, placed freely, from parts for single products, or from long rows."""

    def _more_machines(self, sim: ContinuousSimJob, whole: StudioConfig) -> None:
        """Every layout makes too little: belts or inserters cannot feed the machines fast enough. Try with more machines."""
        multi = is_multi(whole)
        goal, headroom = whole.target_items_per_sec, whole.headroom
        apart = 1 if (multi or careful(solve_production_dag(whole).stages)) else uncrowded(whole)
        machines = lambda room: sum(s.machine_count for s in solve_production_dag(whole.model_copy(update={"headroom": round(room, 2)})).stages)  # noqa: E731
        planned, grew = machines(headroom), True
        for _ in range(2):
            if multi:
                if sim.stop_requested or any(variant_reaches(v, whole, judge.alone()) for v in sim.variants) or not sim.variants:
                    return
                real = max((variant_worst_share(v, judge.alone()) or 0.0 for v in sim.variants), default=0.0)
            else:
                real = max((judge.rate_of(v) or 0.0 for v in sim.variants), default=0.0)
                if sim.stop_requested or judge.reaches(real, goal, whole.target_recipe) or not sim.variants:
                    return
            own = {}
            if judge.alone():  # in the browser one search follows the other: the time limit holds for both
                left = sim.req.max_time_sec - (time.perf_counter() - sim.started_at)
                if all(judge.rate_of(v) is None for v in sim.variants):
                    return  # nothing is known to be too slow
                if left < MORE_MIN_SEC:
                    sim.log(f"Only {f'{real:.0%}' if multi else f'{real}/s'} in the simulator, and no time left to try with more machines.")
                    return
                own = {"max_time_sec": left}
            split = apart > sim.copies  # more machines on the same full belt would give nothing
            if split:
                sim.log(f"Only {real}/s in {judge.place()}. A belt inside is too full: trying again with {apart} modules.")
            else:
                headroom = min(8.0, headroom * more_for(real, 1.0 if multi else goal))
                while not grew and headroom < 8.0 and machines(headroom) <= planned:
                    headroom = min(8.0, headroom * 1.05)  # the last round was too small a step to add a machine
                sim.log(f"Only {f'{real:.0%}' if multi else f'{real}/s'} in {judge.place()}. Trying again with {headroom:.1f} times the machines.")
            sim.engine_used = "More machines"
            own |= {"config": whole.model_copy(update={"headroom": round(headroom, 2)}), "save_result": False, "warm_start": False}
            child = ContinuousSimJob(f"{sim.sim_id}_more", sim.req.model_copy(update=own))
            child.is_part = True
            child.least_copies = apart if split else sim.least_copies
            with ThreadPoolExecutor(1) as pool:
                job = pool.submit(self._run_continuous_sim, child)
                while not job.done():
                    time.sleep(0.2)
                    child.stop_requested |= sim.stop_requested
                    sim.elapsed_sec = round(time.perf_counter() - sim.started_at, 2)
            if multi:
                good = [v for v in child.variants if variant_reaches(v, whole, judge.alone())]
                some = good or [v for v in child.variants if (variant_worst_share(v, judge.alone()) or 0.0) > real]
                best = max((variant_worst_share(v, judge.alone()) or 0.0 for v in child.variants), default=0.0)
            else:
                good = [v for v in child.variants if judge.reaches(judge.rate_of(v) or 0.0, goal, whole.target_recipe)]
                some = good or [v for v in child.variants if (judge.rate_of(v) or 0.0) > real]
                best = max((judge.rate_of(v) or 0.0 for v in child.variants), default=0.0)
            if some:
                for v in some:
                    v.variant_id += f" {apart} modules" if split else f" x{headroom:.1f}"
                with sim.lock:
                    sim.variants = [*some, *sim.variants][:8]
                    sim.version += 1
            if split:
                apart = 1  # tried once
                continue
            # In a small factory a few percent more may still be the same number of machines: that says nothing about more of them
            grew, planned = machines(headroom) > planned, machines(headroom)
            if grew and child.variants and best <= real * MORE_GAIN and not sim.stop_requested:
                sim.log(f"More machines do not help ({f'{best:.0%}' if multi else f'{best}/s'}): something else holds this factory back, such as a full belt.")
                return

    @staticmethod
    def _make_piece(sim: ContinuousSimJob, whole: StudioConfig) -> None:
        """Turn the best layouts into a piece that can be placed again and again. The one that takes least room wins."""
        found: dict[str, tuple[BlueprintVariant, BlueprintVariant]] = {}
        for v in sim.variants:
            one = sim.module_of.get(v.variant_id, v)
            if len(found) < 4 and one.variant_id not in found and judge.reaches(judge.rate_of(v) or 0.0, whole.target_items_per_sec, whole.target_recipe):
                piece = repeatable(one.model_copy(update={"copies": 1}), whole)
                if piece:
                    found[one.variant_id] = piece, one
        for piece, _ in sorted(found.values(), key=lambda p: p[0].area / p[0].items_per_sec):
            assert piece.repeat
            count = min(TESTED, piece.repeat.most)
            row = side_by_side(piece, count)
            cfg = whole.model_copy(update={"target_items_per_sec": row.items_per_sec})
            # Every belt starts empty and runs past all pieces, so it takes longer until they all work
            rep = judge.checker(verify_variants_in_factorio)([row], cfg, measure_ticks=ticks_for_rate(cfg.target_items_per_sec), warmup=7200, stop=lambda: sim.stop_requested)
            real = rep["results"][0]["real_items_per_sec"] / count if rep["results"] else 0.0
            goal = min(whole.target_items_per_sec, piece.items_per_sec)
            if not judge.reaches(real, goal, cfg.target_recipe):
                sim.log(f"{count} pieces side by side made only {real:.2f}/s each.")
                continue
            judge.note(piece, _short(real))
            score_variant(piece, sim.req.objective, whole.target_items_per_sec)
            piece.audit, piece.ai_diagnosis = audit_variant(piece, whole), _diagnose_variant(piece)
            sim.log(f"One piece: {piece.repeat.pitch}x{piece.tile_height}, {real:.2f}/s. {count} side by side were measured, {piece.repeat.most} fit on the belts.")
            with sim.lock:
                sim.variants = [piece, *sim.variants][:8]
                sim.version += 1
            return
        sim.log("No piece for repeating: one factory needs more than a belt brings, or makes more than fits on one lane.")

    def _run_sections(self, sim: ContinuousSimJob, cfg: StudioConfig, late: bool = False, shown: dict[str, BlueprintVariant] | None = None) -> bool:
        """A very big factory from one part for every product. The result waits in `sim.from_parts`: modules and long rows are
        tried as well, because parts can take more than twice the space. True: the search is over (Stop)."""
        parts = plan_sections(cfg) if oracle_available() and vlsi_engine_available() else []
        if not parts:
            return False

        def over() -> bool:
            return True if late else self._sections_over(sim)
        goal = cfg.target_items_per_sec
        children = self._make_parts(sim, cfg, parts)
        for p, c in zip(parts, children):
            whole = next((v for v in c.variants if reaches_rate(v.real_items_per_sec or 0.0, p.config.target_items_per_sec, p.config.target_recipe)), None)
            if whole is None:
                sim.log(f"Part {p.item}: not found ({c.error or (c.event_log[-1] if c.event_log else 'stopped')})")
                continue
            # Its modules are placed one by one: small pieces fit together better than one long one
            p.real = whole.real_items_per_sec or 0.0
            p.layout = c.module_of.get(whole.variant_id, whole)
            p.copies = whole.copies if p.layout is not whole else 1
            sim.log(f"Part {p.item}: {p.copies}x {p.layout.tile_width}x{p.layout.tile_height}, {p.real}/s")
        if sim.stop_requested or not all(p.layout for p in parts):
            return sim.stop_requested and over()
        return self._join_parts(sim, cfg, parts, late, shown, over)

    def _make_parts(self, sim: ContinuousSimJob, cfg: StudioConfig, parts: list[Section], check: bool = True) -> list[ContinuousSimJob]:
        """A search of its own for every part, a few at once. `check`: each part tests its best layouts in Factorio itself."""
        goal = cfg.target_items_per_sec
        sim.log(f"Target: {cfg.target_recipe} @ {goal}/s from {len(parts)} parts: " + ", ".join(f"{p.item} {p.config.target_items_per_sec:.1f}/s" for p in parts))
        sim.step("plan", machines=sum(s.machine_count for p in parts for s in p.dag.stages), modules=1)
        sim.begin("puzzle")
        sim.step("parts", products=len(parts))
        sim.engine_used = f"Parts 0/{len(parts)}"
        # The bigger a part, the more it has to gain
        sizes = [sum(s.machine_count for s in p.dag.stages) for p in parts]
        share = cfg.cpu_workers / sum(sorted(sizes)[-PARTS_AT_ONCE:])
        children = []
        for p, size in zip(parts, sizes):
            p.config = p.config.model_copy(update={"cpu_workers": max(2, round(size * share))})
            # Its modules stay close together, one above the other: their inputs are joined outside, with those of the other parts
            # Roboports and lamps come once, into the joined factory (or into each block of a book)
            p.config = p.config.model_copy(update={"add_roboports": False, "add_lamps": False})
            own = {"config": p.config, "save_result": False, "max_time_sec": PART_SEC, "modules": "tower", "share_inputs": False, "book": False}
            if not check:
                own["auto_verify_oracle"] = False
            child = ContinuousSimJob(f"{sim.sim_id}_{p.item}", sim.req.model_copy(update=own))
            child.is_part = True
            children.append(child)

        def make(child: ContinuousSimJob) -> None:
            if not sim.stop_requested:
                self._run_continuous_sim(child)

        with ThreadPoolExecutor(PARTS_AT_ONCE) as pool:
            jobs = [pool.submit(make, c) for c in children]
            while not all(j.done() for j in jobs):
                time.sleep(0.2)
                for c in children:
                    c.stop_requested |= sim.stop_requested
                with sim.lock:
                    sim.elapsed_sec = round(time.perf_counter() - sim.started_at, 2)
                    sim.engine_used = f"Parts {sum(j.done() for j in jobs)}/{len(parts)}"
                    sim.routing_evals = sum(c.routing_evals for c in children)
                    sim.step("parts", ready=sum(j.done() for j in jobs))
        return children

    def _run_book(self, sim: ContinuousSimJob, cfg: StudioConfig) -> bool:
        """A very big factory as separate blocks, one for every product, without joining them: the player lays the belts
        between them. All blocks are tested in Factorio together, in one start of the game. True: the search is over."""
        parts = plan_sections(cfg) if vlsi_engine_available() else []
        if not parts:
            sim.log("Blocks: this factory is too small or too simple for blocks, so it is built as one.")
            return False
        children = self._make_parts(sim, cfg, parts, check=False)
        if sim.stop_requested:
            return self._sections_over(sim)
        for p, c in zip(parts, children):
            if not c.variants:
                sim.log(f"Block {p.item}: no layout was found ({c.error or c.event_log[-1]}).")
                continue
            # A layout Factorio already confirmed, or else the smallest one, to be tested below with the others
            whole = next((v for v in c.variants if judge.reaches(judge.rate_of(v) or 0.0, p.config.target_items_per_sec, p.config.target_recipe)), c.variants[0])
            p.layout = c.module_of.get(whole.variant_id, whole)
            p.copies = whole.copies if p.layout is not whole else 1
            measured = whole.real_items_per_sec or 0.0
            p.real = measured if reaches_rate(measured, p.config.target_items_per_sec, p.config.target_recipe) else 0.0
        if not all(p.layout for p in parts):
            with sim.lock:
                sim.variants = []
            sim.log("Blocks: not every block could be laid out, so there is no book.")
            return self._sections_over(sim)
        for p in parts:
            assert p.layout is not None
            before, p.layout = p.layout, with_extras(p.layout, cfg)
            if has_roboports(p.layout) and not has_roboports(before):
                p.real = 0.0  # a changed block is tested again
        own = {p.layout.variant_id: module_config(p.config, p.copies) for p in parts if p.layout}
        test = [p for p in parts if not p.real and p.layout]
        if test and (judge.alone() or (sim.req.auto_verify_oracle and oracle_available())):
            sim.step("test")
            sim.engine_used = f"Testing {len(test)} blocks in {judge.place()} at once"
            ticks = max(PROOF_TICKS, *(ticks_for_rate(own[p.layout.variant_id].target_items_per_sec) for p in test if p.layout))
            rep = judge.checker(verify_variants_in_factorio)(
                [p.layout for p in test if p.layout], cfg, measure_ticks=ticks, timeout_sec=400.0, stop=lambda: sim.stop_requested, own=own
            )
            real = {r["variant_id"]: r["real_items_per_sec"] for r in rep["results"]}
            for p in test:
                assert p.layout is not None
                got = real.get(p.layout.variant_id)
                if got is None:
                    continue
                judge.note(p.layout, got)
                if not judge.alone():  # a book counts as confirmed only from the game
                    p.real = got * p.copies
                aim = own[p.layout.variant_id].target_items_per_sec
                if not judge.reaches(got, aim, p.config.target_recipe):
                    sim.log(f"Block {p.item}: {got}/s per copy in {judge.place()}, below the {aim:.2f}/s it should make.")
            sim.log(f"Blocks: {len(real)} of {len(test)} tested in {judge.place()}.")
            if not rep["ok"] and rep.get("error"):
                sim.log(f"Blocks: the test in Factorio failed: {rep['error']}")
        blocks = plan_book(parts)
        shown = []
        for b, p in zip(blocks, parts):
            v = p.layout
            assert v is not None
            if p.real and v.real_items_per_sec is None:
                v.real_items_per_sec = _short(p.real / p.copies)
            v.path_name = block_label(b)
            score_variant(v, sim.req.objective, own[v.variant_id].target_items_per_sec)
            v.audit = audit_variant(v, own[v.variant_id])
            shown.append(v)
        with sim.lock:
            sim.book = blocks
            sim.block_cfgs = own
            sim.variants = shown
            sim.version += 1
        sim.log(f"Blocks: {len(blocks)} blocks, " + ", ".join(f"{b['number']}. {b['item']} {b['copies']}x {b['width']}x{b['height']}" for b in blocks) + ".")
        return self._sections_over(sim)

    def _join_parts(self, sim, cfg, parts, late, shown, over) -> bool:  # type: ignore[no-untyped-def]
        """The parts joined into one factory and tested in Factorio."""
        goal = cfg.target_items_per_sec
        best_map: dict[str, BlueprintVariant] = dict(shown or {})  # with what was found before, so that it stays on the list

        def show(v: BlueprintVariant) -> None:
            score_variant(v, sim.req.objective, goal)
            v.audit, v.ai_diagnosis = audit_variant(v, cfg), _diagnose_variant(v)
            with sim.lock:
                best_map["parts"] = v
                sim.keep("draft", v)
                sim.step("join", area=v.area)
                self._record(sim, best_map, True, 0.0)

        ok, real = None, {}
        for full in FULLNESS:
            try:
                joiner = Joiner(parts, cfg, cfg.cpu_workers, full)
                sim.step("join", pieces=len(joiner.solver.owner))
                sim.engine_used = "Parts: joining"
                found = joiner.solve(JOIN_SEC, show, lambda: sim.stop_requested)
            except (Unbuildable, RuntimeError, subprocess.TimeoutExpired) as exc:
                sim.log(f"The parts cannot be joined: {exc}")
                break
            if sim.stop_requested:
                return over()
            if not found:
                sim.log("The parts could not be joined.")
                break
            sim.step("test")
            sim.engine_used = "Checking the whole factory in Factorio"
            tested = worth_testing(found[:2], cfg, goal, max(PROOF_TICKS, ticks_for_rate(goal)), LONG_WARMUP_TICKS, lambda: sim.stop_requested)
            for warmup in (WARMUP_TICKS, LONG_WARMUP_TICKS):
                rep = verify_variants_in_factorio(tested, cfg, measure_ticks=max(PROOF_TICKS, ticks_for_rate(goal)), warmup=warmup, timeout_sec=400.0, stop=lambda: sim.stop_requested)
                real = {r["variant_id"]: r["real_items_per_sec"] for r in rep["results"]}
                ok = next((v for v in tested if reaches_rate(real.get(v.variant_id, 0.0), goal, cfg.target_recipe)), None)
                if ok or sim.stop_requested:
                    break
            if ok or sim.stop_requested:
                break
            sim.log(f"The joined parts ({found[0].area} tiles) are too slow in Factorio ({sorted(real.values())}).")
        if sim.stop_requested:
            return over()
        if ok is None:
            if not late:
                with sim.lock:
                    sim.variants = []
            sim.end("failed", "no_layout")
            return False
        ok.real_items_per_sec = real[ok.variant_id]
        with sim.lock:
            best_map["parts"] = ok
            sim.keep("final", ok)
            sim.log(f"Parts: {ok.tile_width}x{ok.tile_height} = {ok.area} tiles, {ok.real_items_per_sec}/s in Factorio.")
            self._record(sim, best_map, True, 0.0)
        sim.end()
        sim.from_parts = ok
        return False

    def _sections_over(self, sim: ContinuousSimJob) -> bool:
        with sim.lock:
            sim.end("done" if sim.variants else "failed")
            sim.skip("block", "too_big")
            sim.skip("rows", "not_needed")
            sim.step(None)
            sim.elapsed_sec = round(time.perf_counter() - sim.started_at, 2)
            sim.status = "stopped" if sim.stop_requested else "converged"
            sim.stop_reason = "manual" if sim.stop_requested else "converged"
        self._save_result(sim)
        return True

    def _run_long_rows(self, sim: ContinuousSimJob, whole: StudioConfig, best_map: dict[str, BlueprintVariant],
                       beside: threading.Event | None = None) -> None:
        """The same factory from long rows of one product each. It joins the results when Factorio confirms its rate; the
        simulator does where there is no game, but only when nothing but long rows was asked for.

        `beside`: the puzzle is solved at the same time and it is what the page follows, so only `best_map` and the log are
        written. Set, it ends the work."""
        asked = sim.req.modules == "long_rows"
        if not (judge.checked() if asked else oracle_available() and not judge.alone()):
            return
        started = time.perf_counter()

        def halt() -> bool:
            # the time limit is for the modules: they may have used all of it
            return sim.stop_requested or sim.beaten() or (beside is not None and beside.is_set())

        def found_one(v: BlueprintVariant) -> None:
            score_variant(v, sim.req.objective, whole.target_items_per_sec)
            sim.note_found(v)
            say(f"Long rows 2/3: joining rows ({v.area} tiles)")

        def say(text: str) -> None:
            if beside is not None:
                return
            with sim.lock:
                sim.engine_used = text

        if beside is None:
            sim.step("rows")
        say("Long rows 1/3: choosing rows")
        try:
            rows = LongRows(whole, whole.cpu_workers, stop=halt, tries=max(3, round(TRIES * sim.req.pace)),
                            folder=Path(sim.req.cells_dir).parent / "rows" if sim.req.cells_dir else None)
            if not rows.choose():
                sim.log("Stopped while rows were chosen." if halt() else f"Long rows cannot be used here: {rows.why}.")
                return
            say("Long rows 2/3: joining rows")
            found = rows.solve(LONG_ROWS_SEC * sim.req.pace, found_one)
            if not found:
                sim.log("The long rows could not be joined.")
                return
            sim.log("Long rows: " + ", ".join(f"{r.copies}x {r.item} ({r.machines} machines)" for r in rows.chosen))
            say("Long rows 2/3: pulling together")
            tight = [] if halt() else pull(found[:3], whole, PULL_SEC, whole.cpu_workers)
        except (Unbuildable, RuntimeError, subprocess.TimeoutExpired) as exc:
            sim.log(f"Long rows cannot be used here: {exc}")
            return
        options = sorted([*tight[:2], *found[:2]], key=lambda v: (v.area, len(v.entities)))
        options = [v for n, v in enumerate(options) if v.variant_id not in {o.variant_id for o in options[:n]}]
        if halt():
            return
        if beside is None:
            sim.step("test")
        say(f"Long rows 3/3: checking in {'the simulator' if judge.alone() else 'real Factorio'}")
        goal, real = whole.target_items_per_sec, {}
        options = worth_testing(options, whole, goal, max(PROOF_TICKS, ticks_for_rate(goal)), LONG_WARMUP_TICKS, halt)
        for warmup in (WARMUP_TICKS, LONG_WARMUP_TICKS):
            rep = judge.checker(verify_variants_in_factorio)(options, whole, measure_ticks=max(PROOF_TICKS, ticks_for_rate(goal)), warmup=warmup, timeout_sec=400.0, stop=halt,
                                                             enough=best_known([v.variant_id for v in options], lambda _, r: judge.reaches(r, goal, whole.target_recipe)))
            real = {r["variant_id"]: r["real_items_per_sec"] for r in rep["results"]}
            if halt() or any(judge.reaches(rate, goal, whole.target_recipe) for rate in real.values()):
                break
        ok = next((v for v in options if judge.reaches(real.get(v.variant_id, 0.0), goal, whole.target_recipe)), None)
        if ok is None:
            sim.log(f"The long rows are too slow in {judge.place()} ({sorted(real.values())}).")
            return
        rate = real[ok.variant_id]
        ok = tidied(ok, whole)
        judge.note(ok, rate)
        score_variant(ok, sim.req.objective, goal)
        ok.audit, ok.ai_diagnosis = audit_variant(ok, whole), _diagnose_variant(ok)
        with sim.lock:
            best_map["long_rows"] = ok
            sim.keep("long_rows", ok)
            sim.log(f"Long rows: {ok.tile_width}x{ok.tile_height} = {ok.area} tiles, {rate}/s in {judge.place()} ({time.perf_counter() - started:.0f}s).")
            if beside is None:
                self._record(sim, best_map, True, 0.0)
            else:  # the race on the page shows it at once
                sim.found_beside["long_rows"] = ok
                sim.ways = {**sim.ways, "rows": ok.area}

    def _share_inputs(self, sim: ContinuousSimJob, module: BlueprintVariant, count: int, stacked: BlueprintVariant) -> BlueprintVariant:
        """Place the modules so that they share inputs and exits. `stacked` stays when that fails or is too slow in Factorio."""
        whole = sim.req.config
        sim.step("modules", count=count)
        sim.engine_used = "Placing the modules"
        one = module_config(whole, count)
        along = sim.req.modules == "row"
        found = [tidied(v, whole) for v in ways_along_bus(module, count, one)] if along else []
        if not found or count <= MAX_FREE_MODULES:
            found += self._freely(sim, module, count, one, 0)
        smallest = min((v.area for v in found), default=0)
        if count <= MAX_FREE_MODULES and smallest > stacked.area * (1 + MUCH_WASTE) and not sim.stop_requested:
            sim.log(f"Joining the modules takes {smallest / stacked.area - 1:.0%} more space. Trying once more to place them freely.")
            found += self._freely(sim, module, count, one, 1)
        found = self._pulled_too(sim, found)
        if len(found) > 1:
            sim.log("Ways to place the modules: " + ", ".join(f"{v.tile_width}x{v.tile_height}={v.area}" for v in sorted(found, key=lambda v: v.area)) + " tiles.")
        for loose in (False, True):
            if loose:  # belts of the bus with more room on them
                found = self._pulled_too(sim, [tidied(v, whole) for v in ways_along_bus(module, count, one, LOOSE)]) if along else []
            for v in sorted(found, key=lambda v: v.area):
                if sim.stop_requested:
                    return stacked
                proven = self._proven_whole(sim, v, stacked)
                if proven is not None:
                    proven.joining_share = round(proven.area / stacked.area - 1, 3)
                    if proven.joining_share > MUCH_WASTE:
                        sim.log(f"Joining the modules still takes {proven.joining_share:.0%} more space. One above the other they need {stacked.area} tiles, with more entries.")
                    return proven
        sim.log("The modules could not share their inputs, so they stay one above the other.")
        return stacked

    def _pulled_too(self, sim: ContinuousSimJob, found: list[BlueprintVariant]) -> list[BlueprintVariant]:
        """The smallest way once more, pulled together: between the branches of a bus and the modules ragged gaps stay, which
        took 7 to 18% of big factories without modules. The way itself stays: when the tight one is too slow, it is next."""
        if not found or sim.stop_requested:
            return found
        smallest = min(found, key=lambda v: v.area)
        if len(smallest.entities) > MOST_PULLED:
            return found
        tight = pull([smallest], sim.req.config, PULL_SEC * sim.req.pace, sim.req.config.cpu_workers)[0]
        if tight.area >= smallest.area:
            return found
        sim.log(f"Pulled together: {smallest.tile_width}x{smallest.tile_height} = {smallest.area} -> {tight.tile_width}x{tight.tile_height} = {tight.area} tiles.")
        return [*found, tight]

    def _freely(self, sim: ContinuousSimJob, module: BlueprintVariant, count: int, one: StudioConfig, again: int) -> list[BlueprintVariant]:
        """The modules placed like pieces of a puzzle. `again`: another try begins from other places."""
        if sim.stop_requested:
            return []
        sim.engine_used = "Placing the modules freely"
        v = arrange(module, count, one, ARRANGE_SEC * sim.req.pace, sim.req.config.cpu_workers, lambda: sim.stop_requested, first=1000 * again)
        return [tidied(v, sim.req.config)] if v is not None else []

    def _proven_whole(self, sim: ContinuousSimJob, v: BlueprintVariant, stacked: BlueprintVariant) -> BlueprintVariant | None:
        """`v` with its rate from Factorio, or None when it makes less than the modules one above the other."""
        whole = sim.req.config
        sim.step("test")
        sim.engine_used = "Checking the whole factory in Factorio"
        rate, wanted = 0.0, min(whole.target_items_per_sec, judge.rate_of(stacked) or 0.0)
        # Many ways to place the modules come here, and a slow one costs two long tests in the game
        slow = too_slow([v], whole, wanted, ticks_for_rate(whole.target_items_per_sec), LONG_WARMUP_TICKS, lambda: sim.stop_requested)
        if slow and not sim.stop_requested:
            sim.log(f"Shared inputs make only {slow[v.variant_id]:.3f}/s in the simulator.")
            return None
        for warmup in (WARMUP_TICKS, LONG_WARMUP_TICKS):
            rep = judge.checker(verify_variants_in_factorio)([v], whole, measure_ticks=ticks_for_rate(whole.target_items_per_sec), warmup=warmup, timeout_sec=400.0, stop=lambda: sim.stop_requested)
            rate = rep["results"][0]["real_items_per_sec"] if rep["results"] else 0.0
            if judge.reaches(rate, wanted, whole.target_recipe) or sim.stop_requested:
                break
        if not judge.reaches(rate, wanted, whole.target_recipe):
            sim.log(f"Shared inputs make only {rate}/s in {judge.place()}.")
            return None
        score_variant(v, sim.req.objective, whole.target_items_per_sec)
        v.audit = audit_variant(v, whole)
        v.ai_diagnosis = _diagnose_variant(v)
        judge.note(v, rate)
        sim.log(f"The modules share inputs and exits: {v.tile_width}x{v.tile_height}, {rate}/s in {judge.place()} ({stacked.area} -> {v.area} tiles).")
        return v
