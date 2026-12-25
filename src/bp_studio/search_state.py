"""What is known about a running search: its settings, steps, algorithms, history and layouts."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
import os
import threading
import time
from typing import Any, Literal

from pydantic import BaseModel, Field

from bp_studio import __version__
from bp_studio.assemble import TOOLS, Gain
from bp_studio.cpu_limit import limit_cores, release_cores
from bp_studio.models import Algorithm, BlueprintVariant, StudioConfig

PULL_SEC = 6.0
PROOF_TICKS = 14_400  # machines in a row work in step, so a single minute can be 5% off
WARMUP_TICKS = 72_000  # belts between the cells have to fill up first
LONG_WARMUP_TICKS = 240_000  # long chains of slow machines take up to an hour of game time to fill
STEPS = ("plan", "parts", "join", "block", "whole", "cells", "puzzle", "tighten", "modules", "rows", "test")


def _diagnose_variant(v: BlueprintVariant) -> list[str]:
    """Deterministic layout critic: pinpoints geometric and throughput waste. Also sets `v.ai_diagnosis_say`, the same notes as codes."""
    from bp_studio.models import Say

    notes: list[str] = []
    say: list[Say | None] = []
    if len(v.stages) >= 2:
        widest = max(v.stages, key=lambda s: s.stage_width)
        avg_w = sum(s.stage_width for s in v.stages) / len(v.stages)
        if widest.stage_width > avg_w * 1.25 and widest.machine_count >= 2:
            waste_cols = int(round(widest.stage_width - avg_w))
            notes.append(
                f"Width bottleneck: '{widest.recipe_name}' ({widest.stage_width} tiles wide, {widest.machine_count}x) "
                f"creates ~{waste_cols} empty columns beside narrower stages -> splitting it into {widest.parallel_rows + 1} rows shrinks total area."
            )
            say.append(Say(code="width", args={"recipe": widest.recipe_name, "wide": widest.stage_width, "count": widest.machine_count, "waste": waste_cols, "rows": widest.parallel_rows + 1}))
    aspect = max(v.tile_width, v.tile_height) / max(1, min(v.tile_width, v.tile_height))
    if aspect > 1.8:
        shape = "tall/narrow" if v.tile_height > v.tile_width else "wide/flat"
        notes.append(
            f"Aspect ratio is {aspect:.2f}:1 ({shape}, {v.tile_width}×{v.tile_height}) -> splitting rows and tuning beacons can square the footprint."
        )
        say.append(Say(code="aspect", args={"ratio": round(aspect, 2), "tall": v.tile_height > v.tile_width, "w": v.tile_width, "h": v.tile_height}))
    dual_stages = [s.recipe_name for s in v.stages if s.dual_lane_output]
    if dual_stages:
        notes.append(
            f"2-lane output balancing active on: {', '.join(dual_stages)} (both belt sides loaded at full inserter speed)."
        )
        say.append(Say(code="dual", args={"recipes": dual_stages}))
    if v.packing_density < 0.40:
        notes.append(
            f"Fill density is {v.packing_density * 100:.1f}% -> switching low-utilization stages to unbeaconed / compact strip recovers empty bus tiles."
        )
        say.append(Say(code="fill", args={"pct": round(v.packing_density * 100, 1)}))
    if not notes:
        notes.append(
            f"Well-balanced layout ({v.tile_width}×{v.tile_height}, {v.packing_density * 100:.1f}% fill, {v.power_mw:.1f} MW)."
        )
        say.append(Say(code="balanced", args={"w": v.tile_width, "h": v.tile_height, "pct": round(v.packing_density * 100, 1), "mw": round(v.power_mw, 1)}))
    v.ai_diagnosis_say = say
    return notes


class SimRequest(BaseModel):
    """Continuous simulation configuration: no rounds, all assumptions upfront."""

    config: StudioConfig
    objective: Literal["balanced", "optimize_space", "optimize_space_long", "max_output_beacons", "minimize_power"] = "optimize_space"
    # "Allow long, narrow layouts": the smallest area counts alone, without the cost of a shape far from a square
    allow_long_shapes: bool = False
    stagnation_window_sec: float = Field(default=5.0, ge=0.0, le=60.0)
    min_improve_pct: float = Field(default=2.0, ge=0.1, le=50.0)
    max_time_sec: float = Field(default=300.0, ge=5.0, le=300.0)  # 10 minutes gave no smaller layouts, only a longer wait

    def model_post_init(self, _ctx: Any) -> None:
        if self.allow_long_shapes and self.objective == "optimize_space":
            self.objective = "optimize_space_long"

    @property
    def pace(self) -> float:
        """Share of the usual time for every step: a shorter limit makes all of them shorter, not only the first ones."""
        return min(1.0, max(0.15, self.max_time_sec / 300.0))
    share_inputs: bool = True  # modules around common inputs: fewer belts come in, the factory takes more space
    # How the modules of a big factory stand: side by side along a bus, wherever they fit best, or one above the other
    modules: Literal["row", "puzzle", "tower", "repeat"] = "row"  # repeat: one piece to be placed again and again
    save_result: bool = True  # keep the best confirmed layout in the `saves` folder
    seed: int | None = None  # the ranking repeats a run with the same seed; the app takes the time
    auto_verify_oracle: bool = True  # the best results that were not measured during the search
    warm_start: bool = True
    # A very big factory as a book of separate blocks, one for every product, joined by the player
    book: bool = False
    # Where the cells and rows of this search are kept; None: the shared folder. The ranking gives each case its own, empty
    # one, without touching BP_STUDIO_CELLS of the whole program (a search started meanwhile used it, and lost it, 4.14.4)
    cells_dir: str | None = None


def _config_fingerprint(cfg: StudioConfig, objective: str) -> str:
    import hashlib
    import json as _json

    key = {
        "recipe": cfg.target_recipe,
        "rate": round(cfg.target_items_per_sec, 3),
        "supply": cfg.supply.model_dump(),
        "machines": cfg.machines.model_dump(),
        "mod": cfg.module_preset.value,
        "q": cfg.quality.value,
        "belt": cfg.belt_tier,
        "ins": cfg.inserter_tier,
        "pole": cfg.pole_type,
        "weave": cfg.allow_belt_weaving,
        "obj": objective,
    }
    if cfg.headroom != 1.0:
        key["headroom"] = cfg.headroom
    if cfg.speed_recipes:
        key["speed"] = sorted(cfg.speed_recipes)
    return hashlib.sha1(_json.dumps(key, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def _extract_seed_placement(v: BlueprintVariant) -> dict[str, Any]:
    prims = [e for e in v.entities if e.role == "primary"]
    beacs = [e for e in v.entities if e.role == "beacon"]
    return {
        "mx": [e.x for e in prims],
        "my": [e.y for e in prims],
        "bx": [e.x for e in beacs],
        "by": [e.y for e in beacs],
        "box_w": v.tile_width,
        "box_h": v.tile_height,
    }


def _thin_history(hist: list[dict[str, Any]], limit: int = 600) -> list[dict[str, Any]]:
    """Keep the chart light without losing its beginning: drop every other older point, but keep improvements."""
    if len(hist) <= limit:
        return hist
    old, recent = hist[: -limit // 4], hist[-limit // 4 :]
    return [p for i, p in enumerate(old) if i % 2 == 0 or (p["imp"] and len(hist) < 2 * limit)] + recent


def _lines(v: BlueprintVariant) -> int:
    return sum(e.role in ("in_belt", "out_belt", "pipe") for e in v.entities)


def size_of(sim: ContinuousSimJob, v: BlueprintVariant) -> int:
    """What layouts are compared by during a search: the size of their modules.

    Of some modules a factory along a bus is shown and of others, which cannot be joined so, a plain stack. The stack is always
    smaller. In a test with 22 modules the size of a module told best how big the factory would be, better than a formula with its sides.
    """
    module = sim.module_of.get(v.variant_id)
    return v.area if module is None else module.area * v.copies


def _take(sim: ContinuousSimJob, best_map: dict[str, BlueprintVariant], new: BlueprintVariant) -> bool:
    """Show the new puzzle, unless the one on screen is smaller and makes as much. True = it is shown now."""
    old = best_map.get("cells")
    if old is not None and size_of(sim, old) < size_of(sim, new) and old.items_per_sec >= 0.999 * new.items_per_sec:
        return False
    best_map["cells"] = new
    return True


def remember(sim: ContinuousSimJob, v: BlueprintVariant, module: BlueprintVariant, draft: BlueprintVariant) -> BlueprintVariant:
    """Give the factory a name of its own and keep its module under it. `draft`: the module with all its tunnels."""
    name, n = v.variant_id, 1
    while v.variant_id in sim.module_of:
        n += 1
        v = v.model_copy(update={"variant_id": f"{name} #{n}"})
    # Factorio reports under the name of the module that was measured, so both have to have the same one
    sim.module_of[v.variant_id] = module.model_copy(update={"variant_id": v.variant_id})
    sim.tunnels_of[v.variant_id] = draft
    return v


def _pulled_gain(old: BlueprintVariant, new: BlueprintVariant) -> Gain:
    return Gain("pull", (old.tile_width, old.tile_height, _lines(old)), (new.tile_width, new.tile_height, _lines(new)))


@dataclass
class AlgorithmRun:
    """What one algorithm did in this search. `note` says why it ended or was skipped (translated in the UI)."""

    state: Literal["waiting", "running", "done", "failed", "skipped"] = "waiting"
    seconds: float = 0.0
    best_area: int = 0
    note: str = ""


@dataclass
class StepRun:
    """One stop on the way from the plan to the finished factory, as the Algorithms window shows it."""

    state: Literal["waiting", "running", "done", "skipped"] = "waiting"
    seconds: float = 0.0
    detail: dict[str, float] = field(default_factory=dict)


class ContinuousSimJob:
    def __init__(self, sim_id: str, req: SimRequest) -> None:
        self.sim_id = sim_id
        self.req = req
        self.status: Literal["running", "verifying", "converged", "stopped", "error"] = "running"
        self.stop_reason: str = ""
        self.engine_used: str = f"Rust 2D VLSI {__version__}"
        self.warm_started: bool = False
        self.warm_run_number: int = 1
        self.warm_prev_eff: float = 0.0
        self.phase: str = "Initializing continuous 2D VLSI engine..."
        self.error: str = ""
        self.stop_requested = False
        self.started_at = time.perf_counter()
        self.modules_from = self.started_at  # the time limit of the modules counts from here: parts may have used it up
        self.elapsed_sec = 0.0
        self.active_workers = 0
        self.placement_evals = 0
        self.routing_evals = 0
        self.best_eff = 0.0
        self.best_area = 0
        self.best_ips = 0.0
        self.best_power_mw = 0.0
        self.stagnation_sec = 0.0
        self.version = 0
        self.history: list[dict[str, Any]] = []
        self.variants: list[BlueprintVariant] = []
        self.snaps: dict[int, BlueprintVariant] = {}  # what was the best at some moments of `history`
        self.oracle_report: dict[str, Any] | None = None
        self.event_log: list[str] = []
        self._cmd_sender: Any = None
        self.lock = threading.RLock()  # the methods below take it themselves, and are often called with it held
        self.copies = 1  # identical modules the factory is made of
        self.least_copies = 1  # more when one module was held back by a crowded belt
        self.is_part = False  # it makes one part of a factory for another search
        self.from_parts: BlueprintVariant | None = None  # the whole factory from one part per product, proven in Factorio
        self.book: list[dict[str, Any]] | None = None  # the blocks of a book and how to join them (`book.plan_book`)
        self.block_cfgs: dict[str, StudioConfig] = {}  # the plan of one copy of every block, by variant id
        self.steps = {name: StepRun() for name in STEPS}
        self._step: str | None = None
        self._step_since = 0.0
        self.tools = {name: {"tries": 0, "gains": 0, "tiles": 0, "belts": 0} for name in ("cells", *TOOLS, "pull", "clean")}
        self.gains: list[dict[str, Any]] = []  # what the second stage improved, newest first
        self.module_of: dict[str, BlueprintVariant] = {}
        self.milestones: dict[str, BlueprintVariant] = {}  # what the factory looked like after every step, oldest first
        self.tunnels_of: dict[str, BlueprintVariant] = {}  # the same modules with all their tunnels: things can still move across those
        self.algorithms: dict[Algorithm, AlgorithmRun] = {"block": AlgorithmRun(), "puzzle": AlgorithmRun(), "rows": AlgorithmRun()}
        self.working: Algorithm | None = None
        self._working_since = 0.0
        self.ways: dict[str, int] = {}  # the smallest layout of every way of building (whole, cells, block, rows, parts) at the moment
        self.tests: list[dict[str, Any]] = []  # every layout measured in Factorio: when, how big, what it made and what it had to make

    def begin(self, name: Algorithm) -> None:
        with self.lock:
            self.working, self._working_since = name, time.perf_counter()
            self.algorithms[name].state, self.algorithms[name].note = "running", ""

    def end(self, state: Literal["done", "failed"] = "done", note: str = "") -> None:
        with self.lock:
            if self.working is None:
                return
            run = self.algorithms[self.working]
            run.seconds += time.perf_counter() - self._working_since
            run.state, run.note = state, "stopped" if self.stop_requested else note
            self.working = None

    def skip(self, name: Algorithm, note: str) -> None:
        with self.lock:
            self.algorithms[name] = AlgorithmRun(state="skipped", note=note)

    def note_areas(self, variants: Iterable[BlueprintVariant]) -> None:
        """Remember the smallest working layout of every algorithm."""
        areas: dict[str, int] = {}
        for v in variants:
            if v.items_per_sec > 0 and not v.flow_problems:
                areas[v.algorithm] = min(v.area, areas.get(v.algorithm, v.area))
        with self.lock:
            for name, run in self.algorithms.items():
                run.best_area = areas.get(name, 0)

    def note_ways(self, best: dict[str, BlueprintVariant]) -> None:
        """The smallest layout of every way of building, for the race in the Algorithms window. Call it with `lock` held."""
        ways: dict[str, int] = {}
        for key, v in best.items():
            if v.items_per_sec <= 0 or v.flow_problems:
                continue
            way = (
                "whole" if (v.strategy_tag or "").split("|")[1:2] == ["bare"]
                else "parts" if key == "parts"
                else "rows" if key == "long_rows" or v.algorithm == "rows"
                else "block" if v.algorithm == "block"
                else "cells"
            )
            ways[way] = min(v.area, ways.get(way, v.area))
        self.ways = ways

    def note_test(self, area: int, real: float, goal: float, ok: bool) -> None:
        """A layout was measured in Factorio: the chart shows it as a mark, passed or not."""
        with self.lock:
            t = round(time.perf_counter() - self.started_at, 2)
            self.tests.append({"t": t, "area": area, "real": round(real, 3), "goal": round(goal, 3), "ok": ok})
            del self.tests[:-40]

    def keep(self, name: str, v: BlueprintVariant | None) -> None:
        """Keep this layout, so that it can be looked at after later steps have changed it."""
        with self.lock:
            if v is None or v.items_per_sec <= 0 or any(m.variant_id == v.variant_id for m in self.milestones.values()):
                return
            self.milestones.pop(name, None)
            self.milestones[name] = v
            self.version += 1

    def step(self, name: str | None, **detail: float) -> None:
        """The search moves on to this step (None = it is over)."""
        now = time.perf_counter()
        with self.lock:
            if self._step and self._step != name:
                run = self.steps[self._step]
                run.seconds += now - self._step_since
                run.state = "done"
            if name:
                if name != self._step:
                    self._step_since = now
                self.steps[name].state = "running"
                self.steps[name].detail |= detail
            else:
                for run in self.steps.values():
                    run.state = "skipped" if run.state == "waiting" else run.state
            self._step = name

    @property
    def current_step(self) -> str:
        return self._step or ""

    def step_report(self) -> list[dict[str, Any]]:
        now = time.perf_counter()
        with self.lock:
            return [
                {
                    "name": name, "state": run.state, "detail": dict(run.detail),
                    "seconds": round(run.seconds + (now - self._step_since if name == self._step else 0.0), 1),
                }
                for name, run in self.steps.items()
            ]

    def count_tools(self, tries: dict[str, int], gains: list[Gain]) -> None:
        with self.lock:
            for name, n in tries.items():
                self.tools[name]["tries"] += n
            for g in gains:
                tiles = g.before[0] * g.before[1] - g.after[0] * g.after[1]
                t = self.tools[g.tool]
                t["gains"] += 1
                t["tiles"] += tiles
                t["belts"] += g.before[2] - g.after[2]
                self.gains.insert(0, {"tool": g.tool, "before": g.before, "after": g.after})
            del self.gains[12:]

    def algorithm_report(self) -> list[dict[str, Any]]:
        out = []
        with self.lock:
            for name, run in self.algorithms.items():
                live = time.perf_counter() - self._working_since if name == self.working else 0.0
                out.append({"name": name, "state": run.state, "seconds": round(run.seconds + live, 1), "best_area": run.best_area, "note": run.note})
        return out

    def set_live_workers(self, workers: int) -> int:
        max_c = os.cpu_count() or 4
        clamped = max(1, min(max_c, int(workers)))
        with self.lock:
            self.req.config.cpu_workers = clamped
        with self.lock:
            if self.status == "running":
                self.active_workers = clamped
            sender = self._cmd_sender
            running = self.status in ("running", "verifying")
        if running and not self.is_part:
            limit_cores(clamped, self.sim_id)
            with self.lock:
                over = self.status not in ("running", "verifying")
            if over:  # it ended meanwhile, and its own release may have come first
                release_cores(self.sim_id)
        if sender is not None:
            sender({"cmd": "workers", "workers": clamped})
        self.log(f"Live CPU workers adjusted to {clamped}/{max_c}.")
        return clamped

    def log(self, msg: str) -> None:
        dt = time.perf_counter() - self.started_at
        with self.lock:
            self.event_log.append(f"[{dt:5.1f}s] {msg}")
            if len(self.event_log) > 30:
                self.event_log = [self.event_log[0], *self.event_log[-29:]]  # the first line names the version


class SearchBase:
    """What the steps of a search need from each other; `StudioSessionManager` puts them together."""

    _run_continuous_sim: Callable[..., None]
    _record: Callable[..., None]
    _share_inputs: Callable[..., BlueprintVariant]
