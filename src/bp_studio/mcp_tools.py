"""The tools an AI agent gets over MCP (`mcp_server.py`): a thin layer over what the app already does.

Everything an agent sends is untrusted: every value is checked against the schema of its tool before anything runs,
and no tool takes a path. Nothing is written to the saves or settings of the player.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
import difflib
import json
import logging
import os
from pathlib import Path
import queue
import re
import threading
import time
from typing import Any, get_args
import uuid

from bp_studio import own, own_job, own_more, simulator, smelting
from bp_studio.catalog import BELTS, INSERTERS, MACHINES, RECIPES, loop_items
from bp_studio.cpu_limit import limit_cores, release_cores
from bp_studio.exporter import export_blueprint_string
from bp_studio.judge import STRICT, alone, checked
from bp_studio.loops import first_fill, self_feeding
from bp_studio.models import BlueprintVariant, MachinePreferences, ModulePreset, QualityTier, StudioConfig, SupplyChoices
from bp_studio.oracle import _detect_io_ports, oracle_available, reaches_rate
from bp_studio.planner import (
    machine_swaps, planet_conflict, planet_note, settled, solve_production_dag, water_from_outside,
)
from bp_studio.search_state import ContinuousSimJob, SimRequest
from bp_studio.sessions import SESSION_MANAGER

log = logging.getLogger("bp_studio.mcp")

MAX_BLUEPRINT = 4_000_000  # characters, as in the app
MOST_WAITING = 5  # jobs not finished at the same time
KEPT_JOBS = 30
MAX_THREADS = max(1, int((os.cpu_count() or 4) * 0.75))  # the player is using this computer
DEFAULT_THREADS = min(8, MAX_THREADS)


class ToolError(Exception):
    """Told to the agent as the result of the call: say what to change."""


# -- schemas --
def _s(kind: str, text: str, **more: Any) -> dict[str, Any]:
    return {"type": kind, "description": text, **more}


def _object(properties: dict[str, Any], required: tuple[str, ...] = ()) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": list(required), "additionalProperties": False}


def _choices(model: type, name: str) -> list[str]:
    return list(get_args(model.model_fields[name].annotation))


BELT_NAMES = list(BELTS)
ARM_NAMES = list(INSERTERS)
RECIPE_ARG = _s("string", "Recipe name as in the game's internal names, e.g. 'electronic-circuit' (green circuit), "
                "'iron-plate', 'automation-science-pack'. Use find_recipes when unsure.", maxLength=80)
FACTORY_ARGS: dict[str, Any] = {
    "recipe": RECIPE_ARG,
    "rate_per_sec": _s("number", "Wanted output of the whole factory, items (or fluid units) per second. A yellow belt carries 15/s.",
                       minimum=0.0001, maximum=240),
    "supply": _s("string", "What comes into the factory ready-made. nauvis_main_bus (default): plates, plastic and fluids; "
                 "nauvis_raw_ores: ores; direct_only: only the direct ingredients of the recipe; exact: only external_items; "
                 "the vulcanus_* values: Vulcanus sources.", enum=_choices(SupplyChoices, "planet_preset")),
    "external_items": _s("array", "Items or fluids that arrive from outside and are not crafted on site (with supply=exact: the full list).",
                         items={"type": "string", "maxLength": 80}, maxItems=30),
    "modules": _s("string", "Module and beacon set. The default max_prod_speed_beacons is END GAME (tier 3 modules and beacons): "
                  "early in a game use 'none'.", enum=[m.value for m in ModulePreset]),
    "belt": _s("string", "Fastest belt that may be used. Default turbo (end game); early game: transport-belt.", enum=BELT_NAMES),
    "inserter": _s("string", "Best inserter that may be used. Default stack-inserter (end game); early game: inserter or fast-inserter.",
                   enum=ARM_NAMES),
    "pole": _s("string", "Power pole.", enum=_choices(StudioConfig, "pole_type")),
    "quality": _s("string", "Quality of machines, modules and beacons.", enum=[q.value for q in QualityTier]),
    "machines": {**_object({
        name: _s("string", f"Building for {name} recipes (the default is the Space Age / late one).", enum=_choices(MachinePreferences, name))
        for name in MachinePreferences.model_fields
    }), "description": "Which buildings to use. Early game: assembling-machine-1/2 for assembling and electronics, electric-furnace or assembler for metallurgy."},
}
JOB_ID = _s("string", "The job_id returned by design_blueprint, check_blueprint or improve_blueprint.", maxLength=40)
BLUEPRINT_ARGS: dict[str, Any] = {
    "blueprint": _s("string", "A Factorio blueprint string (starts with '0'), as 'Export to string' gives it. A book is accepted: see number.",
                    maxLength=MAX_BLUEPRINT),
    "number": _s("integer", "Which blueprint of a book, from 0.", minimum=0, maximum=10_000),
    "product": _s("string", "The main product, when the blueprint makes several.", maxLength=80),
}


# -- checking what came in --
def validate(value: Any, schema: dict[str, Any], where: str = "arguments") -> None:
    kind = schema.get("type")
    good = {
        "object": lambda: isinstance(value, dict), "array": lambda: isinstance(value, list), "string": lambda: isinstance(value, str),
        "boolean": lambda: isinstance(value, bool),
        "integer": lambda: isinstance(value, int) and not isinstance(value, bool),
        "number": lambda: isinstance(value, (int, float)) and not isinstance(value, bool) and -1e300 < value < 1e300,
    }.get(kind, lambda: True)()
    if not good:
        raise ToolError(f"{where} must be of type {kind}.")
    if "enum" in schema and value not in schema["enum"]:
        raise ToolError(f"{where} must be one of: {', '.join(map(str, schema['enum']))}.")
    if kind == "string" and len(value) > schema.get("maxLength", 1_000):
        raise ToolError(f"{where} is too long (at most {schema.get('maxLength', 1_000)} characters).")
    if "minimum" in schema and value < schema["minimum"]:
        raise ToolError(f"{where} must be at least {schema['minimum']}.")
    if "maximum" in schema and value > schema["maximum"]:
        raise ToolError(f"{where} must be at most {schema['maximum']}.")
    if "exclusiveMinimum" in schema and value <= schema["exclusiveMinimum"]:
        raise ToolError(f"{where} must be more than {schema['exclusiveMinimum']}.")
    if kind == "array":
        if len(value) > schema.get("maxItems", 100):
            raise ToolError(f"{where} has too many entries (at most {schema.get('maxItems', 100)}).")
        for i, item in enumerate(value):
            validate(item, schema.get("items", {}), f"{where}[{i}]")
    if kind == "object" and "properties" in schema:
        for name in schema.get("required", []):
            if name not in value:
                raise ToolError(f"{where}: '{name}' is missing.")
        for name, item in value.items():
            if name not in schema["properties"]:
                if schema.get("additionalProperties") is False:
                    raise ToolError(f"{where}: unknown field '{name[:40]}'. Allowed: {', '.join(schema['properties'])}.")
                continue
            validate(item, schema["properties"][name], name if where == "arguments" else f"{where}.{name}")


# -- words --
PROBLEMS = {
    "spoils": "something in it spoils and there is no tested way to handle that for this recipe",
    "machine": "no machine of the planner makes it (mined, gathered or without ingredients)",
    "many": "more than 4 solid or 2 fluid ingredients",
    "nutrients": "needs a biochamber fed with nutrients, which is not handled for this recipe",
    "loop": "it uses its own product as an ingredient (a loop), which the planner cannot build",
    "outputs": "several fluid results, which the planner cannot build",
    "untested": "",
}


def _problem(recipe: str) -> str:
    return PROBLEMS.get(RECIPES[recipe].problem, RECIPES[recipe].problem)


_words: dict[str, str] | None = None


def _say(kind: str, code: str, args: dict[str, Any]) -> str:
    """The sentence the page shows for this code (static/lang/en.js, keys ow_l_* for limits, ow_n_* for notes, ow_r_* for refusals),
    else the code itself."""
    global _words
    if _words is None:
        _words = {}
        try:
            text = (Path(__file__).parent / "static" / "lang" / "en.js").read_text(encoding="utf-8")
            for key, raw in re.findall(r'^\s*(ow_[lnr]_\w+):\s*("(?:[^"\\]|\\.)*")', text, re.M):
                _words[key] = json.loads(raw)
        except (OSError, ValueError):
            log.warning("The English words of the page cannot be read; answers carry codes.")
    plain = {k: ", ".join(map(str, v)) if isinstance(v, (list, tuple)) else v for k, v in args.items()}
    plain.setdefault("n", plain.get("count", ""))
    template = _words.get(f"ow_{kind}_{code}")
    if template is None:
        return f"{code} {plain}" if plain else code
    return re.sub(r"\{(\w+)\}", lambda m: str(plain.get(m[1], m[0])), template)


def _check_recipe(name: str) -> None:
    if name not in RECIPES:
        near = difflib.get_close_matches(name, RECIPES, 5, 0.5) or [r for r in RECIPES if name.lower() in r][:5]
        hint = f" Close names: {', '.join(near)}." if near else ""
        raise ToolError(f"Unknown recipe '{name[:80]}'.{hint} Use find_recipes to search.")
    if RECIPES[name].problem not in ("", "untested"):
        raise ToolError(f"'{name}' is not supported yet: {_problem(name)}. Plan its ingredients instead, or choose another recipe.")


def _config(args: dict[str, Any], threads: int) -> StudioConfig:
    _check_recipe(args["recipe"])
    items = {n for r in RECIPES.values() for n, _, _ in (*r.ingredients, *r.results)}
    if odd := [n for n in args.get("external_items", []) if n not in items]:
        raise ToolError(f"external_items: unknown item names: {', '.join(odd)[:200]}.")
    supply = SupplyChoices(external_items=args.get("external_items", []), **({"planet_preset": args["supply"]} if "supply" in args else {}))
    more = {field: args[name] for name, field in (("modules", "module_preset"), ("belt", "belt_tier"), ("inserter", "inserter_tier"),
                                                  ("pole", "pole_type"), ("quality", "quality")) if name in args}
    return StudioConfig(target_recipe=args["recipe"], target_items_per_sec=args["rate_per_sec"], supply=supply,
                        machines=MachinePreferences(**args.get("machines", {})), cpu_workers=threads, **more)


def _warnings(cfg: StudioConfig, made: list[str]) -> list[str]:
    out = []
    if conflict := planet_conflict(cfg.target_recipe, cfg.supply):
        out.append(f"No planet has all of this: {', '.join(conflict['missing'])} is not available on {', '.join(conflict['planets'])}. "
                   f"Try supply={conflict['preset']}." if conflict["preset"] else
                   f"No planet has all of this: {', '.join(conflict['missing'])} is not available on {', '.join(conflict['planets'])}.")
    note = planet_note(cfg.target_recipe, cfg.supply)
    if note:
        where = ", ".join(note["planets"]) or ("a space platform only" if note["space"] else "no single planet")
        out.append(f"Can be built on: {where}.")
    for s in machine_swaps(made, cfg.machines):
        out.append(f"{s['wanted']} cannot make {s['recipe']}; {s['used']} is used instead.")
    return out


# -- jobs --
class Job:
    def __init__(self, kind: str) -> None:
        self.id = f"{kind}_{uuid.uuid4().hex[:10]}"
        self.kind = kind
        self.state = "queued"  # queued, running, done, stopped, failed
        self.error = ""
        self.created = time.monotonic()
        self.seconds = 0.0
        self.stopping = False
        self.over = threading.Event()
        self.work: Callable[[], None] = lambda: None
        self.sim: ContinuousSimJob | None = None  # design
        self.cfg: StudioConfig | None = None
        self.own: own_job.OwnJob | None = None  # check and improve
        self.game: dict[str, Any] | None = None  # check: measured in Factorio


class Studio:
    """The jobs of one server. Searches run one after another: they share the processor, and a new search of the app
    stops the one before it (`SESSION_MANAGER.start_simulation`)."""

    def __init__(self, threads: int = DEFAULT_THREADS) -> None:
        self.threads = max(1, min(MAX_THREADS, threads))
        self.jobs: dict[str, Job] = {}
        self.lock = threading.Lock()
        self.queue: queue.Queue[Job] = queue.Queue()
        threading.Thread(target=self._worker, daemon=True).start()

    def _add(self, job: Job, queued: bool) -> None:
        with self.lock:
            if sum(not j.over.is_set() for j in self.jobs.values()) >= MOST_WAITING:
                raise ToolError(f"{MOST_WAITING} jobs are not finished yet. Wait for one (design_status) or stop one (stop_design).")
            for old in [j for j in self.jobs.values() if j.over.is_set()][:-KEPT_JOBS]:
                del self.jobs[old.id]
            self.jobs[job.id] = job
        if queued:
            self.queue.put(job)
        else:
            threading.Thread(target=self._run, args=(job,), daemon=True).start()

    def _worker(self) -> None:
        while True:
            self._run(self.queue.get())

    def _run(self, job: Job) -> None:
        with self.lock:
            if job.over.is_set():
                return  # stopped while it waited
            job.state = "running"
        started = time.monotonic()
        try:
            job.work()
            job.state = "stopped" if job.stopping else "failed" if job.error else "done"
        except Exception as exc:  # noqa: BLE001 - the agent is told what went wrong, the server goes on
            log.exception("Job %s failed", job.id)
            job.state, job.error = "stopped" if job.stopping else "failed", str(exc)[:500]
        finally:
            job.seconds = time.monotonic() - started
            job.over.set()

    def job(self, job_id: str) -> Job:
        with self.lock:
            job = self.jobs.get(job_id)
        if job is None:
            raise ToolError("Unknown job_id. Jobs are kept only while this server runs; start a new one.")
        return job

    def stop(self, job: Job) -> None:
        with self.lock:
            if job.over.is_set():
                return
            job.stopping = True
            if job.state == "queued":
                job.state = "stopped"
                job.over.set()
                return
        if job.sim is not None:
            SESSION_MANAGER.stop_sim(job.sim.sim_id)
        if job.own is not None:
            job.own.ask_stop()

    def stop_all(self) -> None:
        with self.lock:
            jobs = list(self.jobs.values())
        for job in jobs:
            self.stop(job)
        end = time.monotonic() + 3.0
        for job in jobs:
            job.over.wait(max(0.0, end - time.monotonic()))

    @staticmethod
    def wait(job: Job, seconds: float, cancelled: threading.Event) -> None:
        end = time.monotonic() + seconds
        while not job.over.is_set() and not cancelled.is_set() and time.monotonic() < end:
            job.over.wait(0.1)

    # -- the tools --
    def find_recipes(self, args: dict[str, Any], _: threading.Event) -> dict[str, Any]:
        words = args["query"].lower().replace("_", " ").replace("-", " ").split()
        if not words:
            raise ToolError("query is empty: give part of a recipe name, e.g. 'circuit' or 'science'.")
        hay = lambda r: f"{r.name} {r.display_name}".lower().replace("-", " ")  # noqa: E731
        found = [r for r in RECIPES.values() if all(w in hay(r) for w in words)]
        found.sort(key=lambda r: (r.name != args["query"], not r.listed, len(r.name), r.name))
        most = args.get("limit", 15)
        return {
            "found": len(found),
            "recipes": [{
                "name": r.name, "display_name": r.display_name, "makes": r.results[0][0],
                "ingredients": {n: a for n, a, _ in r.ingredients}, "supported": r.problem in ("", "untested"),
                **({"why_not": _problem(r.name)} if r.problem not in ("", "untested") else {}),
                **({"note": "not tested in the game"} if r.problem == "untested" else {}),
            } for r in found[:most]],
            **({"hint": "Nothing matches. Try one word of the English item name."} if not found else {}),
        }

    def plan_factory(self, args: dict[str, Any], _: threading.Event) -> dict[str, Any]:
        cfg = _config(args, self.threads)
        if water_from_outside(cfg.target_recipe, cfg.supply):
            cfg.supply = cfg.supply.model_copy(update={"water_source": "water_pipe"})
        cfg = settled(cfg)
        if smelting.burns(cfg.target_recipe, cfg.machines):
            row = smelting.full_row(cfg.target_recipe, cfg.machines.furnace, cfg)
            rows, _ = smelting.split_into_rows(cfg.target_items_per_sec, row.per_sec)
            ore = row.recipe.ingredients[0][0]
            belt = BELTS[cfg.belt_tier].items_per_sec
            made = round(row.per_sec * rows, 3)
            ore_s = round(row.ore_per_sec * rows, 4)
            fuel_s = round(row.fuel_per_sec * rows, 4)
            return {
                "recipe": cfg.target_recipe, "rate_per_sec": cfg.target_items_per_sec,
                "stages": [{
                    "recipe": row.recipe.name, "machine": row.furnace.name, "machines": row.furnaces * rows,
                    "exact_machines": round(row.furnaces * rows, 2), "output_per_sec": made,
                }],
                "machines_total": row.furnaces * rows,
                "inputs_per_sec": {ore: ore_s, row.fuel: fuel_s},
                "byproducts_per_sec": {},
                "input_belts": {ore: round(ore_s / belt, 2), row.fuel: round(fuel_s / belt, 2)},
                "warnings": _warnings(cfg, [row.recipe.name]),
                "furnace_rows": {"rows": rows, "per_row": row.furnaces, "actual_per_sec": made},
                "basis": "calculation only: full rows of fuel-burning furnaces, one under another.",
            }
        dag = solve_production_dag(cfg)
        return {
            "recipe": cfg.target_recipe, "rate_per_sec": cfg.target_items_per_sec,
            "stages": [{
                "recipe": s.recipe.name, "machine": s.machine.name, "machines": s.machine_count,
                "exact_machines": round(s.exact_machines, 2), "output_per_sec": round(s.required_per_sec, 3),
            } for s in dag.stages],
            "machines_total": sum(s.machine_count for s in dag.stages),
            "inputs_per_sec": dag.raw_inputs_per_sec,
            "byproducts_per_sec": dag.byproducts_per_sec,
            "input_belts": {b.item_name: b.belts_needed for b in dag.belt_loads},
            "warnings": _warnings(cfg, [s.recipe.name for s in dag.stages]),
            **({"feeds_itself": f"It sends its own {', '.join(loop_items(dag.stages[-1].recipe)[:1])} back to the machines and only the surplus leaves. Tell the player: "
                f"before it can start, every machine needs {first_fill(dag.stages[-1].recipe)} by hand, once."} if loop_items(dag.stages[-1].recipe) else {}),
            "basis": "calculation only: nothing was laid out or measured. A layout may use a slightly different number of machines.",
        }

    def design_blueprint(self, args: dict[str, Any], _: threading.Event) -> dict[str, Any]:
        cfg = _config(args, self.threads)
        if not checked():
            raise ToolError("Neither Factorio 2.1 nor the simulator (rust_sim) is available, so no layout could be checked. Build rust_sim.")
        game = oracle_available() and args.get("verify_in_game", True)
        req = SimRequest(config=cfg, max_time_sec=args.get("max_time_sec", 120), save_result=False, auto_verify_oracle=game,
                         simulator_only=not game, allow_long_shapes=args.get("allow_long_shapes", False))
        job = Job("design")
        job.cfg = cfg

        def work() -> None:
            job.sim = SESSION_MANAGER.get_sim(SESSION_MANAGER.start_simulation(req))
            assert job.sim is not None
            while job.sim.status in ("running", "verifying"):
                if job.stopping:
                    SESSION_MANAGER.stop_sim(job.sim.sim_id)  # again: it may have been asked before the search existed
                time.sleep(0.2)
            job.error = job.sim.error

        job.work = work
        self._add(job, queued=True)
        return {
            "job_id": job.id, "state": job.state, "max_time_sec": req.max_time_sec, "threads": self.threads,
            "next": "Call design_status with this job_id and wait_sec (e.g. 30) until state is 'done'.",
            **({} if game else {"checked_by": "simulator only"}),
        }

    def design_status(self, args: dict[str, Any], cancelled: threading.Event) -> dict[str, Any]:
        job = self.job(args["job_id"])
        self.wait(job, args.get("wait_sec", 0), cancelled)
        out: dict[str, Any] = {"job_id": job.id, "kind": job.kind, "state": job.state}
        if job.error:
            out["error"] = job.error
        if job.state == "queued":
            with self.lock:
                ahead = [j for j in self.jobs.values() if not j.over.is_set() and j.created < job.created]
            out["jobs_ahead"] = len(ahead)
        elif job.kind == "design":
            out |= self._design_report(job, args.get("include_blueprint"))
        else:
            out |= self._own_report(job, args.get("include_blueprint"))
        return out

    def stop_design(self, args: dict[str, Any], cancelled: threading.Event) -> dict[str, Any]:
        job = self.job(args["job_id"])
        already = job.over.is_set()
        self.stop(job)
        self.wait(job, 10, cancelled)
        return {
            "job_id": job.id, "state": job.state if job.over.is_set() else "stopping",
            **({"note": "It had already finished."} if already else {"next": "design_status gives the best result found until now."}),
        }

    def _design_report(self, job: Job, include: bool | None) -> dict[str, Any]:
        sim = job.sim
        if sim is None:
            return {}
        over = job.over.is_set()
        with sim.lock:
            variants, step, elapsed = list(sim.variants), sim.current_step, sim.elapsed_sec
            events = list(sim.event_log)
        out: dict[str, Any] = {"elapsed_sec": round(job.seconds if over else time.perf_counter() - sim.started_at, 1)}
        if not over:
            out["step"] = step
        if not variants:
            out["best"] = None
            if over:
                out["hint"] = ("No layout was found. Try a lower rate, a longer max_time_sec, faster belt/inserter, "
                               "or pole=auto_substation.")
                out["log"] = events[-5:]
            return out
        v = variants[0]
        out["best"] = _variant_summary(v, sim.req.config)
        if not over:
            out["best"]["note"] = "still searching; may change"
        if include if include is not None else over:
            out["blueprint"] = export_blueprint_string(v, sim.block_cfgs.get(v.variant_id, sim.req.config))
        if over:
            out["best"]["materials"] = _materials(v)
            out["best"]["ports"] = _ports(v, sim.block_cfgs.get(v.variant_id, sim.req.config))
        return out

    def check_blueprint(self, args: dict[str, Any], cancelled: threading.Event) -> dict[str, Any]:
        job = self._own(args, "check", goal="read")
        in_game = args.get("in_game", False)
        if in_game and not oracle_available():
            raise ToolError("Factorio 2.1 is not available to this server, so only the simulator can be used: leave in_game out.")
        assert job.own is not None
        reader = job.own

        def work() -> None:
            limit_cores(self.threads, job.id)
            try:
                reader.run()
                job.error = reader.error or ""
                if in_game and reader.before and not job.stopping:
                    o = reader.own_obj
                    if o is None:
                        req = reader.req
                        o = own.read(req.text, req.number, req.product, req.answers, req.entries)
                        own.ask(o, reader.stop)
                    rates, why = own_job.in_game(o, [("it", own.encode({"blueprint": o.bp}), o.entities)], reader.stop)
                    job.game = {"rate_per_sec": rates.get("it"), **({"error": why} if why else {})}
            finally:
                release_cores(job.id)

        job.work = work
        self._add(job, queued=in_game)  # a game beside a search would be too much for the computer
        try:
            self.wait(job, args.get("wait_sec", 30), cancelled)
        finally:
            if cancelled.is_set():
                self.stop(job)
        if not job.over.is_set():
            return {"job_id": job.id, "state": job.state, "next": "Call design_status with this job_id to get the answer."}
        return {"job_id": job.id, "state": job.state, **({"error": job.error} if job.error else {}), **self._own_report(job, None)}

    def improve_blueprint(self, args: dict[str, Any], _: threading.Event) -> dict[str, Any]:
        job = self._own(args, "improve", goal=args["goal"])
        assert job.own is not None
        improver = job.own

        def work() -> None:
            limit_cores(self.threads, job.id)
            try:
                improver.run()
                job.error = improver.error or ""
            finally:
                release_cores(job.id)

        job.work = work
        self._add(job, queued=True)
        return {"job_id": job.id, "state": job.state, "next": "Call design_status with this job_id and wait_sec until state is 'done'."}

    def _own(self, args: dict[str, Any], kind: str, goal: str) -> Job:
        """A job on a blueprint of the agent. What can be told at once (not a blueprint, unsupported) is told at once."""
        if not simulator.SIM_BIN.is_file():
            raise ToolError("The simulator is not built (rust_sim: cargo build --release), so blueprints cannot be read.")
        entries = args.get("entries", [])
        answers = args.get("parameters", [])
        req = own_job.OwnRequest(
            text=args["blueprint"], number=args.get("number", 0), product=args.get("product", ""), goal=goal,
            entries={f"{e['x']},{e['y']}": e["lanes"] for e in entries}, answers={p["id"]: p["value"] for p in answers},
            seconds=args.get("seconds", 60), top_belt=args.get("top_belt", "turbo-transport-belt"), top_arm=args.get("top_inserter", ""),
            top_machine=args.get("top_machine", ""), modules=args.get("module_tier", 0), beacons=args.get("beacons", False),
            swap_productivity=args.get("swap_productivity", False),
        )
        try:
            own.read(req.text, req.number, req.product, req.answers, req.entries)
        except own.Refused as exc:
            raise ToolError(_refusal(exc.code, exc.args_)) from exc
        except (KeyError, TypeError, IndexError, AttributeError, ValueError) as exc:  # a string that decodes to something odd
            raise ToolError(f"The blueprint cannot be read (damaged or not a blueprint): {type(exc).__name__}.") from exc
        job = Job(kind)
        # no pictures: only the page draws them
        job.own = own_job.OwnJob(req, job.id, lambda v, cfg: {"entities": []})
        return job

    def _own_report(self, job: Job, include: bool | None) -> dict[str, Any]:
        worker = job.own
        assert worker is not None
        out: dict[str, Any] = {}
        if worker.refused:
            out["refused"] = _refusal(worker.refused["code"], worker.refused["args"])
        before, after = worker.before, worker.after
        if not job.over.is_set():
            out["step"] = worker.step
        if before:
            out["blueprint_now" if job.kind == "improve" else "result"] = _side(before, full=job.kind == "check")
        if job.kind == "check":
            if len(worker.names) > 1:
                out["book"] = worker.names[:50]
            if job.game:
                out["measured_in_game"] = job.game
            return out
        if not job.over.is_set():
            if after and after.get("area"):
                out["best_so_far"] = {"width": after["width"], "height": after["height"], "rate_per_sec": after.get("rate")}
            return out
        if after and after.get("none"):
            out["improved"] = None
            out["why"] = "Nothing better was found; keep your blueprint."
        elif after and after.get("blueprint"):
            out["improved"] = _side(after, full=False)
            if after.get("changes"):
                out["improved"]["changes"] = after["changes"]
            if after.get("game_error"):
                out["improved"]["game_error"] = after["game_error"]
            if include is None or include:
                out["blueprint"] = after["blueprint"]
        return out

    def call(self, name: str, args: Any, cancelled: threading.Event) -> dict[str, Any]:
        tool = TOOL_BY_NAME[name]
        validate(args, tool["inputSchema"])
        return getattr(self, name)(args, cancelled)


def _refusal(code: str, args: dict[str, Any]) -> str:
    if code == "parameters":
        ask = [{"id": a["id"], "options": a["options"][:30]} for a in args.get("ask", [])]
        return f"This blueprint has parameters. Call again with parameters=[{{id, value}}] for each of: {json.dumps(ask)}"
    return _say("r", code, args)


def _side(side: dict[str, Any], full: bool) -> dict[str, Any]:
    """One side (before or after) of an OwnJob in few words."""
    real = side.get("real")
    out = {
        "rate_per_sec": real if real is not None else side["rate"],
        "rate_source": "game" if real is not None else "simulator",
        **({"simulator_rate_per_sec": side["rate"]} if real is not None else {}),
        "width": side["width"], "height": side["height"], "area": side["area"], "things": side["things"],
        "power_mw": side["power_mw"], "limited_by": _say("l", side["limit"]["code"], side["limit"]["args"]),
    }
    if len(side["products"]) > 1:
        out["products"] = {p["name"]: p["real"] if p.get("real") is not None else p["rate"] for p in side["products"]}
    if full:
        out |= {
            "product": side.get("product"), "most_per_sec": side["most"],
            "machines": [{k: s[k] for k in ("recipe", "machine", "machines", "working")} for s in side["stages"]],
            "inputs": [{"x": n["x"], "y": n["y"], "items": [x for x in n["names"] if x], "per_sec": n["rate"]} for n in side["needs"]],
            "notes": [_say("n", n["code"], n["args"]) for n in side.get("notes", [])],
        }
    return out


def _variant_summary(v: BlueprintVariant, cfg: StudioConfig) -> dict[str, Any]:
    target = cfg.target_items_per_sec
    if v.real_items_per_sec is not None:
        rate, source = v.real_items_per_sec, "game"
    elif v.simulated_items_per_sec is not None:
        rate, source = v.simulated_items_per_sec, "simulator"
    else:
        rate, source = None, "not measured"
    return {
        "width": v.tile_width, "height": v.tile_height, "area": v.area, "identical_modules": v.copies,
        "target_per_sec": target, "planned_per_sec": round(v.items_per_sec, 3),
        "measured_per_sec": None if rate is None else round(rate, 3), "rate_source": source,
        "reaches_target": None if rate is None else (
            rate > 0 and rate >= target * STRICT if source == "simulator" else reaches_rate(rate, target, cfg.target_recipe)
        ),
        "power_mw": round(v.power_mw, 1), "inputs_per_sec": v.raw_inputs_per_sec,
        **({"feeds_itself": {**fill, "tell_the_player": "Put `each` of `item` into every machine by hand, once. The surplus usually starts to leave within about `minutes`."}}
           if (fill := self_feeding(v)) else {}),
        **({"byproducts_per_sec": v.byproducts_per_sec} if v.byproducts_per_sec else {}),
    }


def _materials(v: BlueprintVariant) -> dict[str, int]:
    """What it takes to build it by hand."""
    count = Counter(e.name for e in v.entities)
    for e in v.entities:
        count.update(e.modules)
    return dict(count.most_common())


def _ports(v: BlueprintVariant, cfg: StudioConfig) -> list[dict[str, Any]]:
    """Where things come in and leave, from the top left corner of the layout: the belts and pipes the simulator feeds and
    empties. The panels are not enough: a tight layout has none and the item is written on the belt."""
    x0, y0 = min(e.x for e in v.entities), min(e.y for e in v.entities)
    told = {(e.icon_name, e.icon_name in v.raw_inputs_per_sec): e.flow_per_sec for e in v.entities if e.role == "signpost" and e.flow_per_sec is not None}
    out = []
    for way, ends in zip(("in", "out"), _detect_io_ports(v, cfg)):
        for q in ends:
            flow = q.get("flow") or told.get((q["name"], way == "in"))
            out.append({"item": q["name"], "way": way, "x": q["x"] - x0, "y": q["y"] - y0,
                        **({"lane": ("left", "right")[q["lane"] - 1]} if q.get("lane") else {}), **({"per_sec": round(flow, 2)} if flow else {})})
    return out[:60]


# -- the list --
_BOOL = lambda text: _s("boolean", text)  # noqa: E731
_ENTRIES = _s("array", "Only when the guess of what lies on an entry belt is wrong: x,y as in 'inputs' of the answer, and the items "
              "on the left and right lane ('' for an empty lane).", maxItems=64,
              items=_object({"x": _s("integer", "", minimum=-10_000, maximum=10_000), "y": _s("integer", "", minimum=-10_000, maximum=10_000),
                             "lanes": _s("array", "", items={"type": "string", "maxLength": 80}, maxItems=2)}, ("x", "y", "lanes")))
_PARAMETERS = _s("array", "For parameterised blueprints: the value for each parameter the error message lists.", maxItems=20,
                 items=_object({"id": _s("string", "", maxLength=80), "value": _s("string", "", maxLength=80)}, ("id", "value")))


def _tool(name: str, title: str, description: str, schema: dict[str, Any], read_only: bool) -> dict[str, Any]:
    return {"name": name, "title": title, "description": description, "inputSchema": schema,
            "annotations": {"readOnlyHint": read_only, "destructiveHint": False, "openWorldHint": False}}


TOOLS = [
    _tool("plan_factory", "Plan a factory",
          "Calculate, instantly, what a factory needs: production stages, number of machines, inputs per second and input belts. "
          "Lays out nothing. Use it first to choose a sensible rate and settings, then design_blueprint with the same arguments. "
          "IMPORTANT: the defaults are end game (turbo belts, stack inserters, tier 3 modules, beacons, electromagnetic plants); "
          "set modules, belt, inserter and machines to what the player has researched.",
          _object(FACTORY_ARGS, ("recipe", "rate_per_sec")), True),
    _tool("design_blueprint", "Design a blueprint",
          "Start searching for a compact blueprint (vanilla Factorio 2.1 + Space Age) that makes recipe at rate_per_sec. Returns a "
          "job_id at once; get progress and the blueprint string with design_status. A search takes 10 s to max_time_sec, plus "
          "up to a few minutes when the result is checked in the real game. One search runs at a time; further ones wait in a queue. "
          "Uses a good part of the processor while it runs. Nothing is saved to the player's saves.",
          _object({**FACTORY_ARGS,
                   "max_time_sec": _s("integer", "Longest search, seconds (default 120). Longer can give a smaller layout.", minimum=5, maximum=300),
                   "allow_long_shapes": _BOOL("Accept long narrow layouts when they have the smallest area."),
                   "verify_in_game": _BOOL("Default true: measure the result in the real Factorio when it is installed (hidden, "
                                           "in a temporary folder). false: skip that last check.")},
                  ("recipe", "rate_per_sec")), False),
    _tool("design_status", "Status of a job",
          "Progress and result of a job of design_blueprint, improve_blueprint or check_blueprint. rate_source says whether a rate "
          "was measured in the real game ('game') or only by the built-in simulator ('simulator'): tell the player which one. "
          "When a design is done the answer has the blueprint string, the materials needed and where each input and output is "
          "(ports, tiles from the top left corner).",
          _object({"job_id": JOB_ID,
                   "wait_sec": _s("integer", "Wait up to this long for the job to finish before answering (default 0).", minimum=0, maximum=60),
                   "include_blueprint": _BOOL("The blueprint string is included when the job is done. true: also the best one so far; "
                                              "false: never (it is long).")},
                  ("job_id",)), True),
    _tool("stop_design", "Stop a job",
          "Stop a running or queued job. The best result found until then stays available through design_status.",
          _object({"job_id": JOB_ID}, ("job_id",)), False),
    _tool("check_blueprint", "Check a blueprint",
          "Read an existing blueprint (of the player or from anywhere) and tell what it makes, how much per second, what limits it, "
          "what has to come in and where. Rates come from the built-in simulator unless in_game is true. Trains, mods and some "
          "circuit signals are not supported (the error says what). Waits up to wait_sec; a slower one returns a job_id for design_status.",
          _object({**BLUEPRINT_ARGS, "entries": _ENTRIES, "parameters": _PARAMETERS,
                   "in_game": _BOOL("Also measure it in the real Factorio (takes longer, needs the game)."),
                   "wait_sec": _s("integer", "Default 30.", minimum=0, maximum=60)}, ("blueprint",)), True),
    _tool("improve_blueprint", "Improve a blueprint",
          "Start making an existing blueprint smaller (same machines and rate, less ground) or faster (more per second on the same "
          "ground, using only the upgrades you allow). Returns a job_id; get the new blueprint string with design_status. The "
          "result is measured in the real game when it is installed.",
          _object({**BLUEPRINT_ARGS, "entries": _ENTRIES, "parameters": _PARAMETERS,
                   "goal": _s("string", "smaller or faster.", enum=["smaller", "faster"]),
                   "seconds": _s("integer", "Search time (default 60).", minimum=5, maximum=300),
                   "top_belt": _s("string", "faster: the fastest belt that may be used (default turbo).", enum=BELT_NAMES),
                   "top_inserter": _s("string", "faster: also allow better inserters up to this one.", enum=ARM_NAMES),
                   "top_machine": _s("string", "faster: also allow better machines up to this one.", enum=list(MACHINES)),
                   "module_tier": _s("integer", "faster: also allow adding modules up to this tier (0 = no).", minimum=0, maximum=3),
                   "beacons": _BOOL("faster: may beacons be added."),
                   "swap_productivity": _BOOL("faster: may a productivity module give way to speed.")},
                  ("blueprint", "goal")), False),
    _tool("find_recipes", "Find recipes",
          "Search recipe names (English). Says which are supported, and why not otherwise. Use it to get the exact recipe name.",
          _object({"query": _s("string", "Words from the name, e.g. 'green circuit', 'science', 'plate'.", maxLength=80),
                   "limit": _s("integer", "Default 15.", minimum=1, maximum=40)}, ("query",)), True),
]
TOOL_BY_NAME = {t["name"]: t for t in TOOLS}
