"""The tools an AI agent gets over MCP (`mcp_server.py`): a thin layer over what the app already does.

Everything an agent sends is untrusted: every value is checked against the schema of its tool before anything runs,
and no tool takes a path. Nothing is written to the saves or settings of the player.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
import contextlib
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

from bp_studio import chunking, fuel_factory, heat, heat_power, mall, mall_stations, own, own_job, own_more, platforms, power_plants, scrap_order, ships, simulator, smelting, tech_filter, words
from bp_studio.catalog import BELTS, INSERTERS, MACHINES, RECIPES, RESEARCH, loop_items, research_of
from bp_studio.cpu_limit import limit_cores, release_cores
from bp_studio.book import block_text, book_text
from bp_studio.exporter import export_blueprint_string, export_book_string
from bp_studio.judge import STRICT, alone, checked
from bp_studio.egg_farm import FARM_BEFORE, farm_words, is_egg_farm
from bp_studio.loops import first_fill, self_feeding
from bp_studio.models import BeaconStrategy, BlueprintVariant, MachinePreferences, ModulePreset, QualityTier, StudioConfig, SupplyChoices
from bp_studio.oracle import _detect_io_ports, oracle_available, reaches_rate
from bp_studio.planner import (
    StagePlan, machine_swaps, planet_conflict, planet_note, settled, solve_production_dag, water_from_outside,
)
from bp_studio.rivals import decode, encode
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
                 "nauvis_molten_bus: molten iron and copper in pipes, cast in foundries, on any planet; nauvis_raw_ores: ores; direct_only: only the direct ingredients of the recipe; exact: only external_items; "
                 "the vulcanus_* values: Vulcanus sources; fulgora_scrap_bus: what recyclers make from scrap, heavy oil and water.", enum=_choices(SupplyChoices, "planet_preset")),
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
    "tech_stage": _s("string", "Sets realistic gear for a stage of the game in place of the end game defaults: start (Automation only: no "
                     "splitters or undergrounds), early (red science), green, "
                     "blue, space (all Nauvis science and space science, before other planets), endgame. Gear named in other fields wins. "
                     "Recipes that cannot be researched by then are refused.", enum=list(tech_filter.STAGES)),
    "researched": _s("array", "What the player has really researched: internal names of technologies (e.g. 'automation-2', 'logistics') or of items "
                     "they unlock. What comes before a technology is added by itself. The best gear among it becomes the default, and an order "
                     "that needs anything else is refused with the technology to research. More exact than tech_stage; with both, the list decides.",
                     items={"type": "string", "maxLength": 80}, maxItems=600),
    "beacon_strategy": _s("string", "auto (default), none: no beacons, compact: a few close by, sandwich: rows of beacons on both sides.",
                          enum=[b.value for b in BeaconStrategy]),
    "allow_belt_weaving": _s("boolean", "Default true: underground belts of two speeds may share one row (saves space, needs both kinds)."),
    "stacked_inputs": _s("boolean", "Default false. true: the belts that come in carry stacks (loaded by stack inserters), four times more on a belt, so large orders "
                         "need fewer belts in. Only with inserter stack-inserter; with belts of single items the factory would get too little."),
    "allow_long_inserters": _s("boolean", "Default true: long-handed inserters may be used. Without them some compact shapes are not possible."),
    "iron_source": _s("string", "Where iron comes from, when not as `supply` says. molten: molten iron in a pipe, cast in foundries (any planet); "
                      "melt_ore: ore and calcite melted on site (any planet); lava: Vulcanus only; ores: smelted on site.", enum=_choices(SupplyChoices, "iron_source")),
    "copper_source": _s("string", "The same for copper.", enum=_choices(SupplyChoices, "copper_source")),
    "add_roboports": _s("boolean", "Default false. true: roboports with power, joined into one network over the whole layout; it may grow by a strip of 4 tiles. Only where a side of the layout has at least 40 tiles."),
    "add_lamps": _s("boolean", "Default false. true: small lamps on free tiles that have power."),
    "aquilo_heating": _s("string", "Heat pipes for Aquilo. auto (default): when the product can only be made there. yes: the factory will stand on Aquilo. "
                         "no: none. A heated line with several steps comes as a book, one heated page for every step, joined by the player.", enum=["auto", "yes", "no"]),
}
MAX_ENTITIES = _s("integer", "The most entities your way of building places at once (bridges to the game often allow 300). A bigger layout also comes "
                  "as `chunks`: pieces with their offset, to be built one after another.", minimum=50, maximum=5000)
JOB_ID = _s("string", "The job_id returned by design_blueprint, design_mall, check_blueprint or improve_blueprint.", maxLength=40)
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


def _config(args: dict[str, Any], threads: int) -> tuple[StudioConfig, tech_filter.Known | None]:
    """The settings of an order, and what is researched (None: nobody said)."""
    _check_recipe(args["recipe"])
    items = {n for r in RECIPES.values() for n, _, _ in (*r.ingredients, *r.results)}
    if odd := [n for n in args.get("external_items", []) if n not in items]:
        raise ToolError(f"external_items: unknown item names: {', '.join(odd)[:200]}.")
    named = [args[k] for k in ("belt", "inserter", "quality") if k in args] + list(args.get("machines", {}).values())
    named += tech_filter.gear_items(args.get("pole", ""), args.get("modules", ""), args.get("beacon_strategy", ""))
    try:
        gear, known = tech_filter.choose(args.get("tech_stage"), args.get("researched"), named)
    except tech_filter.UnknownName as exc:
        raise ToolError(f"researched: {exc}") from exc
    machines = {**gear.pop("machines", {}), **args.get("machines", {})}
    if {"belt", "inserter"} & set(args) and known is not None and known.stage:
        gear.pop("research", None)  # better gear than usual for the stage: its own bonuses (`catalog.research_of`)
    supply = SupplyChoices(external_items=args.get("external_items", []), **({"planet_preset": args["supply"]} if "supply" in args else {}),
                           **{k: args[k] for k in ("iron_source", "copper_source") if k in args})
    asked = {field: args[name] for name, field in (
        ("modules", "module_preset"), ("belt", "belt_tier"), ("inserter", "inserter_tier"), ("pole", "pole_type"), ("quality", "quality"),
        ("beacon_strategy", "beacon_strategy"), ("allow_belt_weaving", "allow_belt_weaving"), ("allow_long_inserters", "allow_long_inserters"),
        ("stacked_inputs", "stacked_inputs"), ("add_roboports", "add_roboports"), ("add_lamps", "add_lamps"),
        ("aquilo_heating", "aquilo_heating"),
    ) if name in args}
    cfg = StudioConfig(target_recipe=args["recipe"], target_items_per_sec=args["rate_per_sec"], supply=supply,
                       machines=MachinePreferences(**machines), cpu_workers=threads, **{**gear, **asked})
    return cfg, known


def _planned(cfg: StudioConfig) -> StudioConfig:
    """The settings the plan is made with: water and what is made from the product come from outside."""
    if water_from_outside(cfg.target_recipe, cfg.supply):
        cfg = cfg.model_copy(update={"supply": cfg.supply.model_copy(update={"water_source": "water_pipe"})})
    return settled(cfg)


def _order(args: dict[str, Any], threads: int) -> tuple[StudioConfig, tech_filter.Known | None]:
    """`_config`, refused when it needs something that is not researched."""
    cfg, known = _config(args, threads)
    if known is None:
        return cfg, known
    plan = _planned(cfg)
    if smelting.burns(plan.target_recipe, plan.machines):
        stages = [(plan.target_recipe, plan.machines.furnace, tech_filter.LONG, "")]
    else:
        stages = [(s.recipe.name, s.machine.name, s.machine_module, s.beacon_module if s.beacon_strategy_effective != BeaconStrategy.NONE else "")
                  for s in solve_production_dag(plan).stages]
    lacks = [*tech_filter.missing_gear(cfg, known), *tech_filter.missing_in_plan(stages, cfg.target_recipe, known)]
    if lacks:
        how = (f"tech_stage '{known.stage}' does not have it yet: take a later stage, or give `researched` if the player is further on."
               if known.stage else "Research it first, ask for something simpler, or add to `researched` what is missing there.")
        raise ToolError(f"Not researched: {'; '.join(lacks[:8])}{' and more' if len(lacks) > 8 else ''}. {how}")
    return cfg, known


def _gear(cfg: StudioConfig) -> dict[str, Any]:
    """What a layout will be made with, told back when it was chosen from the research."""
    return {
        "belt": cfg.belt_tier, "inserter": cfg.inserter_tier, "pole": cfg.pole_type, "modules": cfg.module_preset.value,
        "beacon_strategy": cfg.beacon_strategy.value, "machines": cfg.machines.model_dump(),
        "inserter_bonuses": next(name for name, r in RESEARCH.items() if r is research_of(cfg)),
    }


# How many things a layout has, fitted to the 17 factories of benchmarks/suite 1.4.0 (each case left out once): the truth
# lay between 0.6 and 2.2 times the estimate. Belts depend on the shape, which only a search finds.
PER_ARM, PER_LINE, PER_FLUID = 2.4, 7.3, 1.0
LEAST, MOST = 0.6, 2.2


def _expected(stages: list[StagePlan]) -> dict[str, Any]:
    """What can be said about size and materials before there is a layout."""
    things: Counter[str] = Counter()
    modules: Counter[str] = Counter()
    arms: Counter[str] = Counter()
    lines = fluid = 0
    for s in stages:
        n = s.machine_count
        things[s.machine.name] += n
        if s.machine_module and s.machine.module_slots:
            modules[s.machine_module] += n * s.machine.module_slots
        for _, count, name in s.inserters_in:
            arms[name] += n * count
        if s.inserter_out_count:
            arms[s.inserter_out_name] += n * s.inserter_out_count
        lines += len(s.item_inputs_each) + len(s.fluid_inputs_each) + 1
        fluid += n * s.machine.width * len(s.fluid_inputs_each)
    total = max(sum(things.values()) + arms.total(), round(PER_ARM * arms.total() + PER_LINE * lines + PER_FLUID * fluid))
    return {
        "entities_total": total, "entities_range": [round(total * LEAST), round(total * MOST)],
        "materials_estimate": dict((things + arms).most_common()), **({"modules_estimate": dict(modules.most_common())} if modules else {}),
        "estimate_note": "entities_total is a rough guess; materials_estimate has machines and inserters only. Belts, pipes, poles and beacons "
                         "are known once there is a layout (design_status).",
    }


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
        self.known: tech_filter.Known | None = None  # what is researched, when the agent said so
        self.mall: mall.MallJob | None = None
        self.max_entities: int | None = None
        self.own: own_job.OwnJob | None = None  # check and improve
        self.game: dict[str, Any] | None = None  # check: measured in Factorio
        self.answer: dict[str, Any] = {}  # scrap: what design_status gives when it is done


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
            self._keep(job)

    def _keep(self, job: Job) -> None:
        """A finished design as a file in the folder BP_STUDIO_FINISHED: whoever ordered it may be gone before asking for it."""
        folder = os.environ.get("BP_STUDIO_FINISHED")
        if not folder or job.state not in ("done", "stopped"):
            return
        try:
            told = self.design_status({"job_id": job.id, "include_blueprint": True}, threading.Event())
            if told.get("blueprint"):
                if job.kind == "mall":  # so that things can be added to it later (`add_to`), after this server is gone
                    with contextlib.suppress(ToolError):
                        stands, gear = self._mall_to_go_on_from(job)
                        told |= {"standing": stands.model_dump(), "gear": gear}
                Path(folder).mkdir(parents=True, exist_ok=True)
                part = Path(folder) / f"{job.id}.part"
                part.write_text(json.dumps(told), encoding="utf-8")
                part.replace(part.with_suffix(".json"))
        except Exception:  # noqa: BLE001 - the design itself is fine, only its copy is missing
            log.exception("Job %s could not be kept", job.id)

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
        if job.mall is not None:
            job.mall.ask_stop()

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
        cfg, known = _order(args, self.threads)
        cfg = _planned(cfg)
        gear = {"gear": _gear(cfg)} if known is not None or "tech_stage" in args else {}
        if smelting.burns(cfg.target_recipe, cfg.machines):
            row = smelting.full_row(cfg.target_recipe, cfg.machines.furnace, cfg)
            rows, _ = smelting.split_into_rows(cfg.target_items_per_sec, row.per_sec)
            ore = row.recipe.ingredients[0][0]
            belt = BELTS[cfg.belt_tier].items_per_sec
            made = round(row.per_sec * rows, 3)
            ore_s = round(row.ore_per_sec * rows, 4)
            fuel_s = round(row.fuel_per_sec * rows, 4)
            layout = smelting.rows_for(cfg)
            assert layout is not None  # `burns` said so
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
                "entities_total": len(_placed(layout, cfg)), "materials": _materials(layout, cfg)[0], **gear,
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
            **_expected(dag.stages), **gear,
            **({"feeds_itself": f"It sends its own {', '.join(loop_items(dag.stages[-1].recipe)[:1])} back to the machines and only the surplus leaves. Tell the player: "
                f"before it can start, every machine needs {first_fill(dag.stages[-1].recipe)} by hand, once."} if loop_items(dag.stages[-1].recipe) else {}),
            **({"feeds_itself": FARM_BEFORE} if is_egg_farm(cfg.target_recipe) else {}),
            "basis": "calculation only: nothing was laid out or measured. A layout may use a slightly different number of machines.",
        }

    def design_blueprint(self, args: dict[str, Any], _: threading.Event) -> dict[str, Any]:
        cfg, known = _order(args, self.threads)
        if not checked():
            raise ToolError("Neither Factorio 2.1 nor the simulator (rust_sim) is available, so no layout could be checked. Build rust_sim.")
        game = oracle_available() and args.get("verify_in_game", True)
        req = SimRequest(config=cfg, max_time_sec=args.get("max_time_sec", 120), save_result=False, auto_verify_oracle=game,
                         simulator_only=not game, allow_long_shapes=args.get("allow_long_shapes", False))
        job = Job("design")
        job.cfg, job.known = cfg, known

        def work() -> None:
            job.sim = SESSION_MANAGER.get_sim(SESSION_MANAGER.start_simulation(req))
            assert job.sim is not None
            while job.sim.status in ("running", "verifying"):
                if job.stopping:
                    SESSION_MANAGER.stop_sim(job.sim.sim_id)  # again: it may have been asked before the search existed
                time.sleep(0.2)
            job.error = job.sim.error
            if job.error and not job.cfg.allow_logistics:
                job.error += (" Without splitters and undergrounds belts cannot cross: bring half-products from outside (external_items) "
                              "and make each in a layout of its own, or research logistics.")

        job.work = work
        self._add(job, queued=True)
        return {
            "job_id": job.id, "state": job.state, "max_time_sec": req.max_time_sec, "threads": self.threads,
            "next": "Call design_status with this job_id and wait_sec (e.g. 30) until state is 'done'.",
            **({} if game else {"checked_by": "simulator only"}),
            **({"gear": _gear(cfg)} if known is not None or "tech_stage" in args else {}),
        }

    def design_platform(self, args: dict[str, Any], cancelled: threading.Event) -> dict[str, Any]:
        try:
            p = platforms.build_platform(args.get("science_per_min", 45))
        except platforms.PlatformError as exc:
            raise ToolError(str(exc)) from exc
        out: dict[str, Any] = {
            "science_per_min": p.spm, "width": p.variant.tile_width, "height": p.variant.tile_height, "foundation": len(p.tiles),
            "materials": p.materials(), "rockets_with_starter_pack": p.rockets(), "rate_source": "plan",
            "send_up_first": "space-platform-starter-pack (makes the platform and its hub), then the materials, which the platform asks for itself once the blueprint is pasted on it",
            "science_comes_down": "Request space science packs at the cargo landing pad on Nauvis.",
            "blueprint": platforms.blueprint_of(p),
        }
        if args.get("verify_in_game", False):
            if not oracle_available():
                raise ToolError("verify_in_game: Factorio is not installed here.")
            from bp_studio.platform_test import measure_platforms

            report = measure_platforms([p], stop=cancelled.is_set)
            if not report["ok"]:
                raise ToolError(f"The game could not measure it: {report['error'][-300:]}")
            r = report["results"][0]
            out |= {"rate_source": "game", "measured_science_per_min": r["real"], "passed": r["passed"]}
        return out

    def design_ship(self, args: dict[str, Any], cancelled: threading.Event) -> dict[str, Any]:
        route = tuple(args.get("route") or ships.ROUTE)
        try:
            s = ships.build_ship(args.get("cargo_bays", 0), route)
        except ValueError as exc:
            raise ToolError(str(exc)) from exc
        return {
            "route": list(route), "width": s.variant.tile_width, "height": s.variant.tile_height, "foundation": len(s.tiles),
            "cargo_bays": s.cargo_bays, "free_slots_certain": s.free_slots, "materials": s.materials(), "rockets_with_starter_pack": s.rockets(),
            "research": "physical projectile damage 5 and weapon shooting speed 5 (at least), efficiency module 2, bulk inserter, the planets of the route",
            "create_over": "Create the platform over Nauvis and paste there. A ship built over another planet is destroyed before it makes ammunition.",
            "cargo": f"The game reserves no slots: request cargo of at most {s.free_slots} stacks in total. The ship carries cargo only, it makes no science.",
            "times": "First departure about 20-25 minutes after building; stops after that usually 4-12 minutes.",
            "rate_source": "flights measured in Factorio 2.1.28 on 2026-12-28 with 0 and 8 cargo bays; 2, 4 and 6 bays have not flown",
            "blueprint": ships.blueprint_of(s),
        }

    def design_scrap_order(self, args: dict[str, Any], cancelled: threading.Event) -> dict[str, Any]:
        try:
            order = scrap_order.OrderRequest.model_validate({k: v for k, v in args.items() if k != "with_line"}).order()
            try:
                result = scrap_order.plan(order)
            except scrap_order.TooMuch as exc:
                most = scrap_order.most_per_min(order)
                raise ToolError(f"{exc}. The most {scrap_order.MOST_LOOPS} scrap loops give: {most} a minute.") from exc
        except ValueError as exc:  # ScrapError too
            raise ToolError(str(exc)) from exc
        out = scrap_order.summary(result)
        for key in ("line", "whole", "joined", "join_problem", "robots", "roboports", "power_mw", "power_peak_mw"):  # known once the line is
            out.pop(key, None)
        out["notes"] = ("With the line, page 1 of the book is the whole factory in one blueprint: the scrap loop, the line and logistic robots "
                        "between them. Pages 2 and 3 are the loop alone and the line alone, each with roboports of its own, for placing them apart. "
                        "The player brings the logistic robots (research: Logistic system), scrap on a belt, heavy oil by pipe where listed and power "
                        "from their own grid. Should joining fail (join_problem), only the two halves are in the book.")
        if not args.get("with_line", True):
            return out | {"loop_blueprint": scrap_order.ring_blueprint(result, args.get("lang", "en"))}
        if not simulator.SIM_BIN.is_file():
            raise ToolError("The simulator is not built (rust_sim: cargo build --release): ask with with_line false for the loop alone.")
        job = Job("scrap")
        req = SimRequest(config=result.order.config(cpu_workers=self.threads, add_lamps=False), max_time_sec=150, simulator_only=True,
                         auto_verify_oracle=False, save_result=False)

        def work() -> None:
            job.sim = SESSION_MANAGER.get_sim(SESSION_MANAGER.start_simulation(req))
            assert job.sim is not None
            while job.sim.status in ("running", "verifying"):
                if job.stopping:
                    SESSION_MANAGER.stop_sim(job.sim.sim_id)
                time.sleep(0.2)
            if lines := list(job.sim.variants):
                try:
                    if scrap_order.can_check():  # the layouts are run in the game: one that misses the order is passed over
                        scrap_order.make(result, lines, scrap_order.game_check(result, lambda: job.stopping))
                    job.answer = {**scrap_order.summary(result, lines), "blueprint": scrap_order.book(result, lines, args.get("lang", "en"))}
                except ValueError as exc:
                    job.error = str(exc)
            else:
                job.error = job.sim.error or f"No line found for {order.product}."

        job.work = work
        self._add(job, queued=True)
        return out | {"job_id": job.id, "state": job.state, "next": "Call design_status with this job_id and wait_sec (e.g. 30) until state is "
                                                                     "'done': it then gives the blueprint book (the whole factory, lightning power)."}

    def design_power_plant(self, args: dict[str, Any], cancelled: threading.Event) -> dict[str, Any]:
        kind = args["kind"]
        if kind == "fuel":
            return self._full_belts_of_fuel(args, cancelled)
        surplus = args.get("burn_surplus")
        if surplus is not None and kind != "heating":
            raise ToolError("burn_surplus goes with kind heating.")
        if "megawatts" not in args and not (kind == "solar" and args.get("block")) and not surplus:
            raise ToolError("megawatts: how much power is needed? Only a solar block, burn_surplus and kind fuel go without it.")
        try:
            p = heat_power.burn(surplus, "megawatts" in args, args.get("megawatts", 0.0), args.get("fuel", "rocket-fuel")) if surplus is not None else power_plants.build_plant(kind, args.get("megawatts", 0.0), args.get("fuel", "coal"), args.get("roboports", False), args.get("belt", "transport-belt"),
                                         args.get("planet", "nauvis"), args.get("block", 0), args.get("boilers_in_row", 0), args.get("collector", False))
        except power_plants.PlantError as exc:
            raise ToolError(str(exc)) from exc
        out = {
            "kind": kind, "planned_mw": p.planned_mw, "width": p.variant.tile_width, "height": p.variant.tile_height,
            "entities_total": len(p.variant.entities), "materials": dict(sorted(p.counts.items(), key=lambda c: -c[1])),
            "inputs_per_sec": p.supplies(),
            "ports": [{"item": q["name"], "way": q["way"], "x": q["x"], "y": q["y"], **({"per_sec": q["per_sec"]} if q["per_sec"] else {}), **({"mixed_per_sec": q["mix"]} if "mix" in q else {})} for q in p.ports[:60]],
            "first_start": [power_plants.start_text(n, a) for n, a in p.first_start.items()],
            "blueprint": power_plants.blueprint_of(p), "rate_source": "calculation",
        }
        if surplus:
            s = p.summary()
            out |= {"surplus_mw": s["surplus_mw"], "minutes_to_warm_up": s["warm_minutes"]}
            out["note"] = "Everything left over goes mixed on one belt; the towers burn all of it, whatever power is used, so that belt never stops." + (
                " Fuel on the other belt is taken only while a tower is colder than 800 degrees." if s["top_up"] else " When the surplus ends, so does the power.")
        elif any(steps := power_plants.power_steps(kind, p.planned_mw)):
            out["next_sizes_mw"] = steps
        if kind == "lightning":
            out["needs"] = p.summary()["needs"]
            out["note"] = (f"Blueprint, materials and size are of one tile: paste it {p.copies} times, side by side (rows may bend with the island). "
                           "`needs` has the totals: accumulators and attractors, tiles of spacing between attractors, days to fill from empty, "
                           "about how much ground. A steady load was not short in the game.")
        if kind == "solar":
            out["planet"] = p.planet
            out["note"] = f"Average over day and night on {p.planet.capitalize()}; the mix of panels and accumulators is made for this planet only."
            if p.block:
                out["note"] += " Copies pasted side by side snap to one grid and join, power and robots."
        if args.get("verify_in_game", False):
            if not oracle_available():
                raise ToolError("verify_in_game: Factorio is not installed here.")
            from bp_studio.power_test import measure_plants

            report = measure_plants([p], stop=cancelled.is_set)
            if not report["ok"]:
                raise ToolError(f"The game could not measure it: {report['error'][-300:]}")
            r = report["results"][0]
            out |= {"rate_source": "game", "measured_mw": r["real_mw"], "passed": r["passed"]}
        if most := args.get("max_entities"):
            out |= _chunks(out["blueprint"], most)
        if (wishes := args.get("fuel_factory")) is not None:  # {}: the defaults
            if kind != "steam" or args.get("fuel") != fuel_factory.FUEL:
                raise ToolError("fuel_factory goes with kind steam and fuel solid-fuel.")
            try:
                f = fuel_factory.FuelRequest.model_validate(wishes).build(args["megawatts"], args.get("belt", "transport-belt"), args.get("boilers_in_row", 0))
            except power_plants.PlantError as exc:
                raise ToolError(str(exc)) from exc
            out["fuel_factory"] = _fuel_told(f, args, cancelled)
        return out

    @staticmethod
    def _full_belts_of_fuel(args: dict[str, Any], cancelled: threading.Event) -> dict[str, Any]:
        """Whole belts of solid fuel from light oil, without a plant."""
        wish = args.get("fuel_factory") or {}
        try:
            f = fuel_factory.FullBeltsRequest.model_validate({"belt": args.get("belt", "transport-belt"), "belts": args.get("full_belts", 1),
                                                              **{k: wish[k] for k in ("module", "beacon") if k in wish}}).build()
        except ValueError as exc:  # PlantError too
            raise ToolError(str(exc)) from exc
        return {"kind": "fuel", **_fuel_told(f, args, cancelled)}

    def design_mall(self, args: dict[str, Any], _: threading.Event) -> dict[str, Any]:
        wanted = list(args.get("products", []))
        for name in wanted:
            if name not in RECIPES:
                near = difflib.get_close_matches(name, RECIPES, 5, 0.5)
                raise ToolError(f"products: unknown recipe '{name}'." + (f" Close names: {', '.join(near)}." if near else "") + " Use find_recipes to search.")
        # as on the page: a ready list leaves out what no assembler makes
        wanted += [n for n in mall.PRESETS.get(args.get("preset", ""), []) if n in mall_stations.STATIONS or mall._assembler_can(n, "assembling-machine-3", fluids=True)]
        if not wanted:
            raise ToolError("Say what the mall should make: products (recipe names), a preset, or both.")
        fields = {k: args[k] for k in ("belt", "inserter", "machine", "pole", "chest", "fill_minutes", "search_sec") if k in args}
        if args.get("on_belts"):
            fields["sources"] = {i: "belt" for i in args["on_belts"]}
        if args.get("add_to"):
            stands, gear = self._standing_mall(args["add_to"])
            fields = {**gear, **fields, "add_to": stands}
        req = mall.MallRequest(products=[mall.MallProduct(recipe=n) for n in dict.fromkeys(wanted)], **fields)
        if req.add_to and (apart := [p.recipe for p in mall_stations.stations(req)]):
            raise ToolError(f"These stand as stations of their own, not in a mall: {', '.join(apart)}. Order them without add_to.")
        left_out = _left_out(mall.problems(req), req.machine)
        if len(left_out) == len(req.products):
            raise ToolError("The mall can make none of these: " + "; ".join(f"{n} {why}" for n, why in left_out.items()) + ".")
        job = Job("mall")
        job.max_entities = args.get("max_entities")
        builder = job.mall = mall.MallJob(req, job.id)

        def work() -> None:
            builder.started = time.monotonic()  # not when it was asked for: it may have waited
            limit_cores(self.threads, job.id)
            try:
                builder.run()
                shown = builder.picture
                job.error = builder.error or ("" if shown and shown.get("ok") else "No layout holds this list. Try fewer products.")
            finally:
                release_cores(job.id)

        job.work = work
        self._add(job, queued=True)
        return {"job_id": job.id, "state": job.state, "products": len(req.products) - len(left_out), **({"left_out": left_out} if left_out else {}),
                "next": "Call design_status with this job_id and wait_sec (e.g. 30) until state is 'done'."}

    def _standing_mall(self, job_id: str) -> tuple[mall.Standing, dict[str, Any]]:
        """The mall of a finished order, from this server's memory or from its file, and what it was built of."""
        with self.lock:
            job = self.jobs.get(job_id)
        if job is None:
            folder = os.environ.get("BP_STUDIO_FINISHED")
            there = [f for f in Path(folder).parent.parent.glob(f"*/{Path(folder).name}/*.json") if f.stem == job_id] if folder else []
            told = json.loads(there[0].read_text(encoding="utf-8")) if there else {}
            if "standing" not in told:
                raise ToolError("add_to: this order is not known any more, so nobody knows what its belts carry. Order a new mall with all the things.")
            return mall.Standing.model_validate(told["standing"]), told["gear"]
        built = job.mall.picture if job.mall else None
        if not job.over.is_set() or not built or not built.get("ok"):
            raise ToolError("add_to must be the job_id of a finished mall.")
        return self._mall_to_go_on_from(job)

    @staticmethod
    def _mall_to_go_on_from(job: Job) -> tuple[mall.Standing, dict[str, Any]]:
        assert job.mall is not None and job.mall.picture is not None
        try:
            stands = mall.standing(job.mall.picture)
        except ValueError as exc:
            raise ToolError(f"Nothing can be added to this mall: {exc}.") from exc
        return stands, {k: getattr(job.mall.req, k) for k in ("belt", "inserter", "machine", "pole", "chest", "fill_minutes")}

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
            out |= self._design_report(job, args.get("include_blueprint"), args.get("max_width"), args.get("max_height"))
        elif job.kind == "scrap":
            out |= {k: v for k, v in job.answer.items() if k != "blueprint" or args.get("include_blueprint") is not False}
        elif job.kind == "mall":
            out |= self._mall_report(job, args.get("include_blueprint"), args.get("max_width"), args.get("max_height"))
        else:
            out |= self._own_report(job, args.get("include_blueprint"))
        most = args.get("max_entities", job.max_entities)
        if most and "blueprint" in out:
            out |= _chunks(out["blueprint"], most)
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

    def _design_report(self, job: Job, include: bool | None, max_width: int | None = None, max_height: int | None = None) -> dict[str, Any]:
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
        cfg = sim.req.config
        v, more = _pick(variants, cfg, job.known, max_width, max_height)
        out |= more
        own_cfg = sim.block_cfgs.get(v.variant_id, cfg)
        out["best"] = _variant_summary(v, cfg)
        if not over:
            out["best"]["note"] = "still searching; may change"
        if include if include is not None else over:
            out["blueprint"] = export_blueprint_string(v, own_cfg)
        if over and sim.book and "heat_mw" in sim.book[0]:
            out |= _heated_steps(sim, include is not False)
        if over:
            materials, modules = _materials(v, cfg)
            out["best"]["materials"] = materials
            if modules:
                out["best"]["modules"] = modules
            out["best"]["ports"] = _ports(v, own_cfg)
        return out

    def _mall_report(self, job: Job, include: bool | None, max_width: int | None = None, max_height: int | None = None) -> dict[str, Any]:
        builder = job.mall
        assert builder is not None
        over = job.over.is_set()
        now = builder.status()
        out: dict[str, Any] = {"elapsed_sec": round(job.seconds, 1) if over else now["seconds"]}
        if not over:
            out["progress"] = now["share"]
        built = now["result"]
        if not built or not built.get("ok"):
            out["best"] = None
            return out
        whole = decode(built["whole"])["blueprint"]
        materials, modules = chunking.count_things(whole["entities"])
        left_out = _left_out(built["problems"], builder.req.machine)
        away = {s["station"]: s["planet"] for s in built["segments"] if s.get("planet")}
        here = len(away) < len(built["segments"])
        out["best"] = {
            "width": built.get("here_width", built["width"]), "height": built["height"], "area": built.get("here_width", built["width"]) * built["height"],
            "products": sum(not m["head"] and not m["helper"] for m in built["machines"]), "machines": len(built["machines"]),
            "fill_minutes": built["fill_minutes"], "fill_minutes_source": "estimate: minutes until the last chest is full; not measured in the game",
            "entities_total": len(whole["entities"]), "materials": materials, **({"modules": modules} if modules else {}),
            # a belt an agent has to feed: which item on which lane, '' for a lane that the mall fills itself or leaves empty
            "inputs": [{"x": int(k.split(",")[0]), "y": int(k.split(",")[1]), "north_lane": lanes[0], "south_lane": lanes[1]} for k, lanes in built["entries"].items()],
            **({"fluid_inputs": [{"x": f["x"], "y": f["y"], "item": f["name"], **({"station_of": f["for"]} if "for" in f else {}), **({"stations": f["stations"]} if "stations" in f else {})}
                                 for f in built["fluids"] if f.get("for") not in away or not here]} if built.get("fluids") else {}),
            **({"other_planets": away, "other_planets_note": "These can be made only on that planet. They are not in the blueprint of the whole mall: "
                "each planet has its own entry in blocks (build_on) and its own page of the book."} if away and here else {}),
            **({"requester_items": built["chest_items"], "requester_note": "These come on no belt: robots bring them to the requester chests, "
                "or the player puts them there by hand."} if built["chest_items"] else {}),
            **({"left_out": left_out} if left_out else {}),
            **({"layout_note": "The blocks could not hold this list, so it is one long strip."} if built.get("fell_back") else {}),
        }
        if (old := builder.req.add_to) is not None:
            best = out["best"]
            best.pop("inputs")
            best["place"] = {"x_from_west_edge_of_the_mall": old.width, "y_from_its_top_edge": -built["up"],
                             "note": "Put the top left corner of this blueprint there: right against the east edge of the mall, so that its belts run on "
                                     "into these blocks. Everything those belts carry, the made parts too, comes from the mall."}
            if wire := built.get("wire"):
                best["power"] = {"pole_of_the_mall": {"x": old.width + wire[0][0], "y": wire[0][1] - built["up"]}, "pole_of_this_blueprint": {"x": wire[1][0], "y": wire[1][1]},
                                 "note": "Tiles counted from the top left corner of each. Join these two poles with a wire: a blueprint joins only its own poles."}
            if built["new_lanes"]:
                best["new_inputs"] = [{k: v for k, v in n.items() if k != "belt_stands"} | {"row_of_this_blueprint": n["row"],
                                      "how": "an empty lane of a belt that stands: feed it where that belt of the mall is fed" if n["belt_stands"]
                                      else "a new belt along the outer side of the mall, to the west edge of this blueprint"} for n in built["new_lanes"]]
                for n in best["new_inputs"]:
                    del n["row"]
        if not over:
            out["best"]["note"] = "still searching; may get narrower"
        if max_width or max_height:
            out |= _size_note([(built.get("here_width", built["width"]), built["height"])], max_width, max_height)
        if include if include is not None else over:
            out["blueprint"] = built["whole"]
            out["blocks"] = _blocks(built)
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
            out["improved"]["entities_total"] = len(decode(after["blueprint"])["blueprint"]["entities"])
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


def _heated_steps(sim: Any, include: bool) -> dict[str, Any]:
    """A whole line for Aquilo: every page with its blueprint, and the book of them all. `blueprint` of the answer is
    then the book."""
    with sim.lock:
        blocks, pages, own, cfg = list(sim.book), list(sim.variants), dict(sim.block_cfgs), sim.req.config
    texts = [block_text(b, len(blocks)) for b in blocks]
    mw = sum(b["heat_mw"] for b in blocks)
    missing = sorted({x["name"] for b in blocks for x in b["needs"] if x.get("missing")})
    steps = [{
        "page": b["number"], "item": b["item"], "per_sec": b["total"], "measured_per_sec": b["real"], "copies": b["copies"],
        "width": b["width"], "height": b["height"], "heat_mw": b["heat_mw"], "heat_comes_in": [{"x": x, "y": y} for x, y in v.heat_inputs],
        "takes": [{"item": x["name"], "per_sec": x["need"], "from_page": x["from"], **({"no_page_bring_it": True} if x["missing"] else {})} for x in b["needs"]],
        **({"blueprint": export_blueprint_string(v, own[v.variant_id], text)} if include else {}),
    } for b, v, text in zip(blocks, pages, texts)]
    return {
        "steps": steps, "heat_mw_in_all": round(mw, 2), "heating_towers_at_least": heat.towers(mw), "bring_ready": missing,
        **({"blueprint": export_book_string(pages, cfg, f"{cfg.target_recipe} {cfg.target_items_per_sec:g}/s, {len(blocks)} pages",
                                            book_text(blocks, cfg), [(own[v.variant_id], text) for v, text in zip(pages, texts)])} if include else {}),
        "tell_the_player": "Aquilo: one heated blueprint for every step, together as a book (blueprint). Build them in the order of "
        "the pages and join them with belts and pipes yourself. Bring a heat pipe of 200 degrees or more to each heat_comes_in.",
    }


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
        "entities_total": len(_placed(v, cfg)), "power_mw": round(v.power_mw, 1), "inputs_per_sec": v.raw_inputs_per_sec,
        **({"feeds_itself": {**fill, "tell_the_player": farm_words(fill) if fill.get("farm") else "Put `each` of `item` into every machine by hand, once. The surplus usually starts to leave within about `minutes`."}}
           if (fill := self_feeding(v)) else {}),
        **({"byproducts_per_sec": v.byproducts_per_sec} if v.byproducts_per_sec else {}),
        **({"heating": {
            "heat_mw": v.heat_mw, "heating_towers": heat.towers(v.heat_mw),
            "heat_comes_in": [{"x": x, "y": y} for x, y in v.heat_inputs],
            "tell_the_player": "Heated for Aquilo. One step of a line: what it takes comes ready from outside or from its other pages. Bring a heat pipe of 200 degrees or more to each tile of heat_comes_in. The blueprint lays the concrete.",
        }} if v.heat_inputs else {}),
    }


def _placed(v: BlueprintVariant, cfg: StudioConfig) -> list[Any]:
    """The entities that are in the blueprint string (the panels can be left out of it, `exporter`)."""
    return [e for e in v.entities if cfg.add_io_signposts or e.name != tech_filter.DISPLAY]


def _materials(v: BlueprintVariant, cfg: StudioConfig) -> tuple[dict[str, int], dict[str, int]]:
    """What it takes to build it by hand: (entities, modules that go into them)."""
    placed = _placed(v, cfg)
    modules: Counter[str] = Counter()
    for e in placed:
        modules.update(e.modules)
    return dict(Counter(e.name for e in placed).most_common()), dict((+modules).most_common())


def _fits(size: tuple[int, int], width: int | None, height: int | None) -> bool:
    return (not width or size[0] <= width) and (not height or size[1] <= height)


def _size_note(sizes: list[tuple[int, int]], width: int | None, height: int | None) -> dict[str, Any]:
    if any(_fits(s, width, height) for s in sizes):
        return {"fits_size": True}
    w, h = min(sizes, key=lambda s: (s[0] * s[1], s))
    turned = next((s for s in sizes if _fits((s[1], s[0]), width, height)), None)
    return {"fits_size": False, "size_note": f"Nothing found fits {width or 'any'}x{height or 'any'} tiles; the smallest is {w}x{h}."
            + (f" {turned[0]}x{turned[1]} would fit turned by 90 degrees." if turned else " Try a lower rate, a longer search or allow_long_shapes.")}


def _pick(variants: list[BlueprintVariant], cfg: StudioConfig, known: tech_filter.Known | None, width: int | None,
          height: int | None) -> tuple[BlueprintVariant, dict[str, Any]]:
    """The best layout (they come best first) that has nothing in it that was ruled out, and that fits the ground."""
    clean = [v for v in variants if not tech_filter.not_allowed(v, cfg, known)]
    out: dict[str, Any] = {}
    if not clean:
        out["not_allowed"] = tech_filter.not_allowed(variants[0], cfg, known)
        out["warning"] = "Every layout found uses things you ruled out or have not researched (not_allowed). Do not build it as it is."
        if "beacon" in out["not_allowed"]:
            out["warning"] += " To get one without beacons, order again with modules=nauvis_tier1 or modules=none."
    pool = clean or variants
    if width or height:
        out |= _size_note([(v.tile_width, v.tile_height) for v in pool], width, height)
        fitting = [v for v in pool if _fits((v.tile_width, v.tile_height), width, height)]
        pool = fitting or sorted(pool, key=lambda v: v.area)
    return pool[0], out


def _fuel_told(f: fuel_factory.FuelFactory, args: dict[str, Any], cancelled: threading.Event) -> dict[str, Any]:
    """A factory of solid fuel for the assistants, measured in the game when they ask for it."""
    out = {k: v for k, v in f.summary().items() if k not in ("kind", "counts", "ports")}
    out |= {"materials": dict(sorted(f.counts.items(), key=lambda c: -c[1])), "blueprint": fuel_factory.blueprint_of(f), "rate_source": "calculation",
            "ports": [{"item": q["name"], "way": q["way"], "x": q["x"], "y": q["y"], "per_sec": q["per_sec"]} for q in f.ports]}
    if args.get("verify_in_game", False):
        from bp_studio.fuel_test import measure_fuel

        r = measure_fuel(f, stop=cancelled.is_set)
        if not r["ok"]:
            raise ToolError(f"The game could not measure it: {r['error'][-300:]}")
        out |= {"rate_source": "game", "measured_per_sec": r["real"], "measured_stock_minutes": r["stock_minutes"], "passed": r["passed"]}
    if most := args.get("max_entities"):
        out |= _chunks(out["blueprint"], most)
    return out


def _chunks(text: str, most: int) -> dict[str, Any]:
    """The blueprint in pieces, when it has more entities than can be placed at once."""
    try:
        total = len(decode(text)["blueprint"]["entities"])
        if total <= most:
            return {}
        pieces = chunking.split(text, most)
    except ValueError as exc:
        return {"chunks_error": str(exc)}
    patch = chunking.seams(text, pieces)
    return {
        "chunks": pieces,
        "chunks_note": "Build them in order. offset: tiles from the top left corner of the whole layout to the top left corner of the piece "
                       "(a bridge that places a blueprint by its middle needs offset + half of width and height). Give the machines `modules` where listed.",
        **({"wire_patch": {**patch, "note": "Wires between the pieces. The game joins neighbouring poles by itself; paste this over the finished "
                                            "layout only when some part has no power."}} if patch else {}),
    }


def _left_out(problems: dict[str, str], machine: str) -> dict[str, str]:
    words = {"fluid": "needs a fluid that the mall cannot bring in", "machine": f"cannot be made in {machine}", "no_room": "found no room",
             "unknown": "is not a recipe"}
    return {name: words.get(why, why) for name, why in problems.items()}


def _blocks(built: dict[str, Any]) -> list[dict[str, Any]]:
    """The blocks of a mall one by one; each works alone when the belts of the bus pass through it."""
    out = []
    pages = decode(built["book"])["blueprint_book"]["blueprints"][1:]
    parts = [s for s in built["segments"] if not s.get("planet")]
    for planet in dict.fromkeys(s["planet"] for s in built["segments"] if s.get("planet")):  # one page holds all of a planet
        own = [s for s in built["segments"] if s.get("planet") == planet]
        ms = [m for s in own for m in s["machines"]]
        parts.append({"planet": planet, "station": True, "products": [n for s in own for n in s["products"]], "heads": [], "machines": ms,
                      "width": round(max(m["x"] + MACHINES[m["machine"]].width for m in ms) - min(m["x"] for m in ms))})
    for k, (page, about) in enumerate(zip(pages, parts), 1):
        bp = page["blueprint"]
        # the machines are told by their place in the whole mall: the first one says how far its block was moved
        here = min(e["position"]["x"] - MACHINES[e["name"]].width / 2 for e in bp["entities"] if e["name"] in MACHINES)
        offset = round(min(m["x"] for m in about["machines"]) - here)
        fluids = [{"x": f["x"] - offset, "y": f["y"], "item": f["name"], "station_of": f["for"], **({"stations": f["stations"]} if "stations" in f else {})} for f in built.get("fluids", []) if f.get("for") in about["products"]]
        out.append({"index": k, "products": about["products"], **({"parts_made": about["heads"]} if about["heads"] else {}), "width": about["width"],
                    **({"station": True} if about.get("station") else {}),
                    # what only another planet allows is not a part of the whole, so it has no place in it
                    **({"build_on": about["planet"], **({"note": "Everything freezes on Aquilo: lay heat pipes beside it."} if about["planet"] == "aquilo" else {}), **({"fluid_inputs": fluids} if fluids else {})} if about.get("planet") else {"offset": {"x": offset, "y": 0}}),
                    "entities_total": len(bp["entities"]), "blueprint": encode({"blueprint": bp})})
    return out


def _ports(v: BlueprintVariant, cfg: StudioConfig) -> list[dict[str, Any]]:
    """Where things come in and leave, from the top left corner of the layout: the belts and pipes the simulator feeds and
    empties. The panels are not enough: a tight layout has none and the item is written on the belt."""
    x0, y0 = min(e.x for e in _placed(v, cfg)), min(e.y for e in _placed(v, cfg))  # panels that are left out do not move the corner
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
          "say what the player has with tech_stage or researched, or set modules, belt, inserter and machines yourself. "
          "entities_total and the materials are estimates here.",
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
    _tool("design_mall", "Design a mall",
          "Start building a mall: many building items (belts, inserters, machines...) in small amounts, one machine for each into its own chest, "
          "fed by a bus of belts. Turbo belts, concrete and a few other late things that need another machine or a fluid "
          "stand as separate stations after the last block: robots bring their ingredients, the player connects one pipe (fluid_inputs). "
          "Returns a job_id at once; design_status gives its size, materials, what to put on which belt, the "
          "blueprint of the whole and of every block. Give products, a preset, or both. Set belt, inserter, machine, pole and chest to what "
          "the player has. The fill time is an estimate, not a measurement in the game. Not for making one item in bulk: that is design_blueprint.",
          _object({"products": _s("array", "Recipe names of what the mall should make, e.g. ['transport-belt', 'inserter'].",
                                  items={"type": "string", "maxLength": 80}, maxItems=mall.MAX_PRODUCTS // 2),
                   "preset": _s("string", "A ready list, added to products. early: what a new base needs.", enum=list(mall.PRESETS)),
                   "belt": _s("string", "Belt of the mall (default transport-belt).", enum=BELT_NAMES),
                   "inserter": _s("string", "Default inserter. Long-handed inserters are used beside it.", enum=["inserter", "fast-inserter", "bulk-inserter"]),
                   "machine": _s("string", "Default assembling-machine-2. Express belts and other things with a fluid need 2 or 3.", enum=list(mall.MALL_MACHINES)),
                   "pole": _s("string", "Default medium-electric-pole.", enum=list(mall.MALL_POLES)),
                   "chest": _s("string", "Chest for the products (default iron-chest).", enum=list(mall.CHESTS)),
                   "fill_minutes": _s("number", "How fast an empty mall should fill its chests, minutes (default 10). Shorter needs more belts.", minimum=1, maximum=120),
                   "search_sec": _s("integer", "How long to look for a narrower layout (default 15).", minimum=0, maximum=60),
                   "on_belts": _s("array", "Ingredients that must come on belts. Without it an ingredient that few products need comes by robots "
                                           "(requester_items): name all of them while the player has no logistic robots.",
                                  items={"type": "string", "maxLength": 80}, maxItems=20),
                   "add_to": _s("string", "job_id of a finished mall that stands already: the answer is only the new blocks, which go right against its "
                                          "east edge (place) and use its belts and its gears. Everything not given is as in that mall. Better than a second mall."),
                   "max_entities": MAX_ENTITIES}), False),
    _tool("design_platform", "Design a space platform",
          "A space platform that stands over Nauvis and makes space science from asteroid chunks, at once: collectors, crushers, furnace, assemblers, "
          "solar panels, foundation under everything. No engines and no flight. The answer has the blueprint string, the materials and rocket launches, "
          "and how the science gets down. It needs no turrets: only harmless chunks reach a platform standing over Nauvis. "
          "With verify_in_game the real Factorio runs it on a real platform for over an hour of game time (about two minutes).",
          _object({"science_per_min": _s("integer", "Space science packs a minute (default 45).", enum=sorted(platforms.SIZES)),
                   "verify_in_game": _BOOL("Default false: also measure it in the real Factorio.")}), True),
    _tool("design_ship", "Design a cargo ship",
          "A space platform that only carries cargo between two planets and feeds itself on the way: thruster, turrets, its own fuel and "
          "ammunition, cargo bays. Straight routes only. The answer has the blueprint string, the materials, the slots certain for cargo, "
          "the research it needs and what the player has to know before flying. It makes no science (design_platform does).",
          _object({"route": _s("array", "Two planets with a straight way between them (default nauvis, fulgora): nauvis with vulcanus, gleba or "
                                        "fulgora; vulcanus with gleba; gleba with fulgora.", minItems=2, maxItems=2,
                               items=_s("string", "", enum=sorted(ships.PANEL_KW))),
                   "cargo_bays": _s("integer", "Cargo bays under the hub, 20 slots each (default 0).", enum=list(ships.BAYS))}), True),
    _tool("design_scrap_order", "Design an order from Fulgora scrap",
          "So much of one product a minute, made on Fulgora from scrap alone, as one construction: a loop belt that sorts and recycles the "
          "scrap, the production line beside it and logistic robots between them; no quality. An order too large for one belt of scrap is built as "
          "several equal factories one under another (`loops`; scrap_per_sec and needs_per_sec are of one). The loop and the numbers (scrap a second, the "
          "input that limits, what to bring by pipe, the belt) come at once; the line is searched for about 150 s and design_status then "
          "gives the book with the whole factory, its size, the logistic robots to put in, average and peak power and the warm-up time.",
          _object({"product": _s("string", "Recipe of an item that scrap and pumps can give, e.g. electromagnetic-science-pack.", maxLength=80),
                   "per_min": _s("number", "Items a minute.", exclusiveMinimum=0, maximum=100_000),
                   "belt": _s("string", "The best belt the player has; default: whatever the scrap needs.", enum=list(scrap_order.scrap_block.BELTS)),
                   "lang": _s("string", "Language of the words in the book (default en).", enum=list(words.LANGS)),
                   "with_line": _BOOL("Default true. False: only the loop and the numbers, no search.")}, ("product", "per_min")), True),
    _tool("design_power_plant", "Design a power plant",
          "A whole power plant that gives at least the wanted megawatts, at once: steam (boilers and steam engines), solar (panels and "
          "accumulators), nuclear, fusion or heating towers (Space Age), or lightning on Fulgora (there the answer is how many accumulators and rods or collectors, counting the luck of the storms, and one tile to paste many times). The answer has the blueprint string, the materials, what has to come in and where, and "
          "what the first start needs. planned_mw is what is left for the factory; nuclear, fusion and heating plants are made of whole reactors or towers, so it is rounded up to all they give (next_sizes_mw: one step down and up). With verify_in_game the real Factorio runs it under full load (about 15 s). Heating towers take bought fuel only while they are below 800 degrees, so less of it goes when less power is used; the amounts given are for full load. None of these plants has heat pipes for its buildings, so on Aquilo they freeze and give nothing.",
          _object({"kind": _s("string", "steam: early game; solar; nuclear: from 40 MW up sensible; fusion: Space Age; heating: heating towers (Space Age); lightning: Fulgora only, see `needs` in the answer; fuel: no plant, whole belts of solid fuel made from light oil.", enum=[*power_plants.KINDS, "fuel"]),
                   "megawatts": _s("number", "Power the factory needs. " + "; ".join(f"{k} {a:g}-{b:g}" for k, (a, b) in power_plants.LIMITS.items()) + ".",
                                   minimum=0.5, maximum=max(b for _, b in power_plants.LIMITS.values())),
                   "fuel": _s("string", "steam and heating (default coal). Steam burns wood, coal, solid, rocket or nuclear fuel; heating towers take no wood, but also yumako and jellynut seeds.", enum=list(get_args(power_plants.Fuel))),
                   "belt": _s("string", "steam and heating: the belt that brings the fuel (default transport-belt). A faster one makes longer and fewer blocks. fuel: the belts it fills, turbo only here.",
                              enum=[*get_args(power_plants.FuelBelt), "turbo-transport-belt"]),
                   "full_belts": _s("integer", "fuel only: how many full belts of solid fuel (default 1).", minimum=1, maximum=fuel_factory.MOST_BELTS),
                   "boilers_in_row": _s("integer", "steam only: boilers side by side at most. Default: as many as the belt feeds at full load.", minimum=2, maximum=power_plants.ROW_MOST),
                   "fuel_factory": {**_object({
                       "module": _s("string", "In the chemical plants (default none).", enum=list(fuel_factory.MODULES)),
                       "beacon": _s("string", "Beacons with this module (default none).", enum=list(fuel_factory.BEACON_MODULES)),
                       "minutes": _s("number", "Stock in chests, minutes at full load (default 10, 0: none).", minimum=0, maximum=fuel_factory.MINUTES[1]),
                       "own_power": _BOOL("Default true: a few boilers of its own on a separate network, so a shortage elsewhere does not stop the fuel.")}),
                       "description": "steam with solid-fuel only: also a second blueprint that makes the fuel from light oil. Paste `copies` of it, one before each block of boilers; {} for the defaults."},
                   "burn_surplus": {**_object({n: _s("number", f"{mj:g} MJ each.", minimum=0, maximum=60) for n, mj in heat_power.SURPLUS.items()}),
                                    "description": "heating only: burn what Gleba has too much of, things a second, mixed on one belt (bioflux and nutrients do not burn in a tower). Without megawatts the power is what the surplus gives; "
                                                   "with megawatts more towers add `fuel` (default rocket-fuel) when it is too little."},
                   "roboports": _BOOL("solar only: roboports among the panels."),
                   "collector": _BOOL("lightning only: lightning collectors instead of rods: fewer attractors."),
                   "planet": _s("string", "solar only (default nauvis): light and day of this planet. Not on Aquilo, it is too dark.", enum=list(power_plants.PLANET_SUN)),
                   "block": _s("integer", "solar only, instead of megawatts: a square of 50x50 blocks with one roboport each, to be tiled. How many roboports.", enum=[1, 4, 9]),
                   "verify_in_game": _BOOL("Default false: also measure it in the real Factorio."),
                   "max_entities": MAX_ENTITIES}, ("kind",)), True),
    _tool("design_status", "Status of a job",
          "Progress and result of a job of design_blueprint, design_mall, improve_blueprint or check_blueprint. rate_source says whether a rate "
          "was measured in the real game ('game') or only by the built-in simulator ('simulator'): tell the player which one. "
          "When a design is done the answer has the blueprint string, the materials needed and where each input and output is "
          "(ports, tiles from the top left corner). entities_total counts what has to be placed; modules are listed apart from materials.",
          _object({"job_id": JOB_ID,
                   "wait_sec": _s("integer", "Wait up to this long for the job to finish before answering (default 0).", minimum=0, maximum=60),
                   "include_blueprint": _BOOL("The blueprint string is included when the job is done. true: also the best one so far; "
                                              "false: never (it is long)."),
                   "max_entities": MAX_ENTITIES,
                   "max_width": _s("integer", "Free ground, tiles: gives the best layout found that is not wider, or says how small the smallest is.", minimum=1, maximum=2000),
                   "max_height": _s("integer", "The same for the height.", minimum=1, maximum=2000)},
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
