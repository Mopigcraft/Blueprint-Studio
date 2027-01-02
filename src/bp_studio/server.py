"""FastAPI server for Blueprint Studio (Pure Vanilla Factorio 2.1 + Space Age, English UI)."""

from __future__ import annotations

import argparse
import math
import os
from pathlib import Path
import subprocess
import threading
import time
import types
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
import psutil
import uvicorn

from pydantic import BaseModel, Field

from bp_studio import __version__, game_clock, game_save, settings
from bp_studio.catalog import ALL_POLES, BELTS, INSERTERS, MODULE_PRESET_INFO, POLES, RECIPES, loop_items
from bp_studio.egg_farm import EGG, is_egg_farm
from bp_studio.loops import self_feeding
from bp_studio.book import block_text, book_text, bundle, test_copy
from bp_studio.exporter import export_blueprint_string, export_book_string, panel_texts
from bp_studio.game_clock import watch
from bp_studio.icons import get_icon_png, icons_available
from bp_studio.sprites import BIG_PICTURES, get_big_png
from bp_studio import saves
from bp_studio import judge, smelting
from bp_studio.oracle import game_check, oracle_available, ticks_for_rate, verify_variants_in_factorio
from bp_studio.vlsi_bridge import vlsi_engine_available
from bp_studio.models import (
    BeaconStrategy,
    BlueprintVariant,
    MachinePreferences,
    MoreProduct,
    QualityTier,
    StudioConfig,
    SupplyChoices,
    TileMode,
)
from bp_studio.multi import is_multi, note_products, orders_of
from bp_studio.planner import inspect_recipe_supply
from bp_studio.graph import drawing_extras, production_graph
from bp_studio.cells import MAX_CELL_MACHINES, MAX_PATTERN_MACHINES
from bp_studio.modules import MAX_MODULE_MACHINES
from bp_studio.scoring import score_variant
from bp_studio.sections import BIG
from bp_studio.hardware import read_telemetry
from bp_studio.sessions import BLOCK_GIVE_UP_SEC, MAX_BLOCK_MACHINES, MIN_PUZZLE_MACHINES, SESSION_MANAGER, ContinuousSimJob, SimRequest

STATIC_DIR = Path(__file__).parent / "static"

app = FastAPI(
    title=f"Blueprint Studio {__version__}",
    description="Pure Vanilla Factorio 2.1 + Space Age — Continuous Rust 2D VLSI + Real Factorio Batch Oracle",
    version=__version__,
)


@app.exception_handler(RequestValidationError)
async def _bad_request(request: Request, exc: RequestValidationError) -> Response:
    try:
        return await request_validation_exception_handler(request, exc)
    except ValueError:  # the answer repeats what was sent, and half of a two-part character cannot be written out
        return JSONResponse(status_code=400, content={"detail": "The text holds a character that cannot be used."})


# The app listens on this computer only. A web page elsewhere could still call it from the reader's browser: through a name
# that points at 127.0.0.1 (DNS rebinding: it could then read saves and settings) or with a form that needs no question
# first (it could stop a search or start the ranking). So only local names are answered, and changes only from the app's page.
LOCAL_NAMES = {"127.0.0.1", "localhost", "::1", "testserver", *filter(None, os.environ.get("BP_STUDIO_HOSTS", "").split(","))}
# 1.0.0: the page on GitHub Pages talks to this app in the reader's browser; only that site (and its test copies named
# in BP_STUDIO_ORIGINS) may read answers and make changes, besides the app's own page
WEB_ORIGINS = {"https://mopigcraft.github.io", *filter(None, os.environ.get("BP_STUDIO_ORIGINS", "").split(","))}


def _host_of(value: str) -> str:
    value = value.strip().lower()
    if value.startswith("["):  # [::1]:8765
        return value[1 : value.find("]")]
    return value.rsplit(":", 1)[0] if value.count(":") == 1 else value


MAX_BODY_BYTES = 10 * 1024 * 1024  # 10 MB: enough for huge blueprint books, stops accidental OOM


@app.middleware("http")
async def security_headers(request: Request, call_next: Any) -> Response:
    if _host_of(request.headers.get("host", "")) not in LOCAL_NAMES:
        return Response("This app answers on 127.0.0.1 / localhost only.", status_code=403)
    raw_len = request.headers.get("content-length")
    if raw_len is not None:
        try:
            if int(raw_len) > MAX_BODY_BYTES:
                return Response("Request body is too large.", status_code=413)
        except ValueError:
            return Response("Invalid Content-Length header.", status_code=400)
    web = request.headers.get("origin", "").rstrip("/")
    web = web if web in WEB_ORIGINS else ""
    if web and request.method == "OPTIONS":  # the browser asks first; Private Network Access: a public page to this computer
        return Response(status_code=204, headers={
            "Access-Control-Allow-Origin": web, "Access-Control-Allow-Methods": "GET, POST, PUT, PATCH, DELETE",
            "Access-Control-Allow-Headers": "content-type", "Access-Control-Allow-Private-Network": "true",
            "Access-Control-Max-Age": "600", "Vary": "Origin"})
    if request.method not in ("GET", "HEAD", "OPTIONS") and not web:
        origin = request.headers.get("origin")
        # Same site is not enough: another program on this computer, on another port, is the same site (review, point 12)
        cross = request.headers.get("sec-fetch-site") in ("cross-site", "same-site")
        own = request.headers.get("host", "").strip().lower()
        there = origin.split("://", 1)[-1].split("/", 1)[0].strip().lower() if origin else ""
        port = lambda h: h.rsplit(":", 1)[1] if h.count(":") == 1 or h.startswith("[") and "]:" in h else ""  # noqa: E731
        if cross or (origin and (_host_of(there) not in LOCAL_NAMES or (port(own) and port(there) != port(own)))):
            return Response("Changes are accepted from the app's own page only.", status_code=403)
    resp: Response = await call_next(request)
    if web:
        resp.headers["Access-Control-Allow-Origin"] = web
    resp.headers["Vary"] = "Origin"  # always: an answer kept without leave must not be given to a page that asks for it
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "no-referrer"
    return resp


def _serialize_variant(v: BlueprintVariant, cfg: StudioConfig) -> dict[str, Any]:
    texts = panel_texts(v)
    pole_specs = {k: {"supply": p.supply_area_size, "reach": p.wire_reach} for k, p in ALL_POLES.items()}
    return {
        "variant_id": v.variant_id,
        "path_name": v.path_name,
        "path_tagline": v.path_tagline,
        "strategy_tag": v.strategy_tag,
        "algorithm": v.algorithm,
        "copies": v.copies,
        "repeat": v.repeat.model_dump() if v.repeat else None,
        "cells": [c.model_dump() for c in v.cells],
        "tile_width": v.tile_width,
        "tile_height": v.tile_height,
        "area": v.area,
        "occupied_tiles": v.occupied_tiles,
        "packing_density": round(v.packing_density, 4),
        "items_per_sec": v.items_per_sec,
        "real_items_per_sec": v.real_items_per_sec,
        "simulated_items_per_sec": v.simulated_items_per_sec,
        "products": [p.model_dump() for p in v.products],
        "power_mw": v.power_mw,
        "beacons_avg": v.beacons_avg,
        "heat_inputs": v.heat_inputs,  # made to be heated on Aquilo
        "heat_mw": v.heat_mw,
        "max_belt_load_pct": v.max_belt_load_pct,
        "redundant_poles_pruned": v.redundant_poles_pruned,
        "stages": [s.model_dump() for s in v.stages],
        "graph": production_graph(v),
        "raw_inputs_per_sec": v.raw_inputs_per_sec,
        "byproducts_per_sec": v.byproducts_per_sec,
        "joining_share": v.joining_share,
        "belt_loads": [b.model_dump() for b in v.belt_loads],
        "audit": v.audit.model_dump(),
        "ai_diagnosis": v.ai_diagnosis,
        "self_feeding": self_feeding(v),
        "ai_diagnosis_say": [s.model_dump() if s else None for s in v.ai_diagnosis_say],
        "score_breakdown": v.score_breakdown.model_dump() if v.score_breakdown else None,
        "entities": [{**e.model_dump(), "text": texts.get(id(e)), **more} for e, more in zip(v.entities, drawing_extras(v))],
        "pole_specs": pole_specs,
    }


@app.get("/", response_class=HTMLResponse)
def home() -> str:
    # The version after each file name makes the browser fetch it again after an update
    return (STATIC_DIR / "index.html").read_text(encoding="utf-8").replace("__V__", __version__).replace("__PREFS__", settings.for_page())


@app.get("/api/boot")
def api_boot() -> dict[str, Any]:
    """What the page on GitHub Pages needs before it starts: the app's version and the settings of the page."""
    import json

    return {"version": __version__, "prefs": json.loads(settings.for_page())}


@app.put("/api/settings")
def api_settings(data: dict[str, Any]) -> dict[str, bool]:
    """All settings of the page, after every change."""
    try:
        settings.store(data)
    except ValueError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    return {"ok": True}


class GameSaveRequest(BaseModel):
    name: str = Field(max_length=255)


@app.get("/api/game-saves")
def api_game_saves() -> list[dict[str, Any]]:
    return game_save.saved_games()


@app.post("/api/game-saves")
def api_read_game_save(req: GameSaveRequest) -> dict[str, Any]:
    """What is unlocked in a saved game. Takes up to a few minutes, the game has to open a copy of it."""
    try:
        return game_save.read(req.name)
    except game_save.SaveError as exc:
        raise HTTPException(status_code=409, detail={"code": exc.code, "text": str(exc)}) from exc


PAGE_FILES = {"app.css": "text/css", "i18n.js": "text/javascript", "canvas.js": "text/javascript", "reading.js": "text/javascript", "page.js": "text/javascript", "gear.js": "text/javascript", "supplies.js": "text/javascript", "products.js": "text/javascript", "search.js": "text/javascript", "results.js": "text/javascript", "settings.js": "text/javascript", "saves.js": "text/javascript", "app.js": "text/javascript", "mall.js": "text/javascript", "own.js": "text/javascript", "power.js": "text/javascript", "platforms.js": "text/javascript", "ships.js": "text/javascript", "scrap.js": "text/javascript", "upgrades.js": "text/javascript", "balancers.js": "text/javascript", "start.js": "text/javascript", "find.js": "text/javascript", "tips.js": "text/javascript", "flow.js": "text/javascript", "share.js": "text/javascript", "report.js": "text/javascript", "factoriolab.js": "text/javascript", "running.js": "text/javascript"}


@app.get("/static/{name}")
def static_file(name: str) -> FileResponse:
    if name not in PAGE_FILES:
        raise HTTPException(status_code=404, detail="File not found")
    return FileResponse(STATIC_DIR / name, media_type=PAGE_FILES[name], headers={"Cache-Control": "no-cache"})


LANG_FILES = {"en", "pl", "de", "fr", "es-ES", "pt-BR", "ja", "zh-CN"}


@app.get("/static/lang/{name}")
def lang_file(name: str) -> FileResponse:
    """The words of the page in one language (static/lang/<code>.js)."""
    code = name.removesuffix(".js")
    if not name.endswith(".js") or code not in LANG_FILES or not (STATIC_DIR / "lang" / name).is_file():
        raise HTTPException(status_code=404, detail="File not found")
    return FileResponse(STATIC_DIR / "lang" / name, media_type="text/javascript", headers={"Cache-Control": "no-cache"})



@app.get("/api/icon/{name}")
def api_icon(name: str) -> Response:
    png = get_big_png(name) if name.startswith("big--") else get_icon_png(name)
    if png is None:
        raise HTTPException(status_code=404, detail="Icon not found")
    return Response(
        content=png,
        media_type="image/png",
        headers={"Cache-Control": "public, max-age=86400"},
    )


@app.get("/api/telemetry")
def api_telemetry() -> dict[str, Any]:
    return read_telemetry(active_workers=SESSION_MANAGER.active_workers())


@app.get("/api/game-tests")
def api_game_tests() -> dict[str, int]:
    """How many games the tests have run on this computer, and how long they went on in the game's own time."""
    from bp_studio.game_clock import tests_so_far

    return tests_so_far()


@app.get("/api/jobs")
def api_jobs() -> list[dict[str, Any]]:
    """Everything this program works on now: searches, a mall, an own blueprint, tests asked for by hand."""
    import time

    jobs = SESSION_MANAGER.running()
    for kind, held in (("mall", _MALL_JOB), ("own", _OWN_JOB)):
        job = held.get("job")
        if job is not None and job.state == "running":
            jobs.append({"kind": kind, "for": round(time.monotonic() - job.started, 1)})
    busy = {j["kind"] for j in jobs}
    return jobs + [{"kind": f"test-{name}", "for": s["elapsed"], "left": s["left"]} for name in ("line", "mall", "power", "platform")
                   if (s := game_clock.status(name))["running"] and name not in busy]


@app.get("/api/names")
def api_names(lang: str = "en") -> dict[str, str]:
    """Names in the player's language from the installed game, for finding machines by name (Ctrl+F)."""
    from bp_studio.locale_names import names

    return names(lang)


@app.get("/api/catalog")
def api_catalog() -> dict[str, Any]:
    groups_order = [
        "Circuits & Modules",
        "Science Packs",
        "Military & Artillery",
        "Metallurgy & Casting",
        "Oil & Chemistry",
        "Logistics & Intermediates",
        "Space Age Planets",
    ]
    recipes_list = [
        {
            "name": r.name,
            "display_name": r.display_name,
            "group": r.group,
            "product": r.results[0][0],
            "fluid": r.results[0][2] == "fluid",
            "problem": r.problem,
            "self_feeding": EGG if is_egg_farm(r.name) else loop_items(r)[0] if loop_items(r) else None,
            "allow_productivity": r.allow_productivity,
            "main": r.main,
            "energy_required": r.energy_required,
            "ingredients": [{"name": n, "amount": a, "type": t} for n, a, t in r.ingredients],
            "results": [{"name": n, "amount": a, "type": t} for n, a, t in r.results],
        }
        for r in sorted(RECIPES.values(), key=lambda x: (groups_order.index(x.group) if x.group in groups_order else 99, x.display_name))
        if r.listed
    ]
    tel = read_telemetry(0)
    return {
        "game_version": "Factorio 2.1 + Space Age (Vanilla, No Mods)",
        "groups": groups_order,
        "recipes": recipes_list,
        "module_presets": MODULE_PRESET_INFO,
        "qualities": [q.value for q in QualityTier],
        "beacon_strategies": [b.value for b in BeaconStrategy],
        "belts": [{"id": k, "label": v.display_name, "rate": v.items_per_sec} for k, v in BELTS.items()],
        "inserters": [{"id": k, "label": v.display_name} for k, v in INSERTERS.items()],
        "poles": [
            {"id": "auto_substation", "label": "Auto Substation-First (18×18 + Medium fallback)"},
            *[{"id": k, "label": v.display_name} for k, v in POLES.items()],
        ],
        "tile_modes": [
            {"id": TileMode.TILE_X.value, "label": "Tile Horizontally (X)"},
            {"id": TileMode.TILE_Y.value, "label": "Tile Vertically (Y)"},
            {"id": TileMode.TILE_XY.value, "label": "Tile 2D Grid (X & Y)"},
            {"id": TileMode.NONE.value, "label": "Standalone (No Grid Snap)"},
        ],
        "planet_presets": [
            {"id": "nauvis_main_bus", "label": "Nauvis Main Bus (Plates & Fluids)"},
            {"id": "nauvis_molten_bus", "label": "Nauvis Molten Bus (Molten Iron & Copper, Usual Water & Oil)"},
            {"id": "vulcanus_raw_planet", "label": "Vulcanus 100% Raw Planet (Lava, Calcite, Coal, Tungsten, Acid)"},
            {"id": "vulcanus_molten_bus", "label": "Vulcanus Molten Bus (Molten Iron & Copper Pipes)"},
            {"id": "fulgora_scrap_bus", "label": "Fulgora Scrap Bus (Everything Recyclers Give, Heavy Oil, Water)"},
            {"id": "direct_only", "label": "Direct Recipe Only (Single Stage, Supply Exact Ingredients)"},
            {"id": "exact", "label": "Only the Chosen Inputs (as in the Ranking)"},
        ],
        "machine_options": {
            "electronics": [
                {"id": "electromagnetic-plant", "label": "Electromagnetic Plant (4×4, +50% Prod, 5 slots)"},
                {"id": "assembling-machine-3", "label": "Assembling Machine 3 (3×3, 4 slots)"},
                {"id": "assembling-machine-2", "label": "Assembling Machine 2 (3×3, 2 slots)"},
                {"id": "assembling-machine-1", "label": "Assembling Machine 1 (3×3, 0 slots)"},
            ],
            "metallurgy": [
                {"id": "foundry", "label": "Foundry (5×5, +50% Prod, 4 slots)"},
                {"id": "electric-furnace", "label": "Electric Furnace (3×3, 2 slots)"},
                {"id": "assembling-machine-3", "label": "Assembling Machine 3 (3×3, 4 slots)"},
            ],
            "chemistry": [
                {"id": "chemical-plant", "label": "Chemical Plant (3×3, 3 slots)"},
                {"id": "cryogenic-plant", "label": "Cryogenic Plant (5×5, 8 slots)"},
            ],
            "furnace": [
                {"id": "stone-furnace", "label": "Stone Furnace (2×2, burns coal)"},
                {"id": "steel-furnace", "label": "Steel Furnace (2×2, burns coal)"},
                {"id": "electric-furnace", "label": "Electric Furnace (3×3, 2 slots)"},
            ],
            "assembling": [
                {"id": "assembling-machine-3", "label": "Assembling Machine 3 (3×3, 4 slots)"},
                {"id": "assembling-machine-2", "label": "Assembling Machine 2 (3×3, 2 slots)"},
                {"id": "assembling-machine-1", "label": "Assembling Machine 1 (3×3, 0 slots)"},
            ],
        },
        "version": __version__,
        "cpu_count": os.cpu_count() or 4,
        "gpu_name": tel["gpu"]["name"],
        "icons_available": icons_available(),
        "big_pictures": BIG_PICTURES,
        "vlsi_available": vlsi_engine_available(),
        "oracle_available": oracle_available(),
        "game_check": game_check(),
        "algorithm_limits": {
            "block_max": MAX_BLOCK_MACHINES, "block_sec": BLOCK_GIVE_UP_SEC, "module_max": MAX_MODULE_MACHINES,
            "puzzle_min": MIN_PUZZLE_MACHINES, "cell_max": MAX_CELL_MACHINES, "rows_max": MAX_PATTERN_MACHINES, "parts_min": BIG,
        },
        "engine_version": f"{__version__} (Continuous Rust 2D VLSI + Factorio 2.1 Oracle)",
    }


@app.post("/api/supply-preview")
def api_supply_preview(payload: dict[str, Any]) -> dict[str, Any]:
    cfg_raw = payload.get("config") if isinstance(payload.get("config"), dict) else {}
    recipe = str(payload.get("recipe") or cfg_raw.get("target_recipe") or "")
    supply_raw = payload.get("supply") or cfg_raw.get("supply") or {}
    machines_raw = payload.get("machines") or cfg_raw.get("machines") or {}
    more_raw = payload.get("more_products") if "more_products" in payload else cfg_raw.get("more_products") or []
    try:
        supply = SupplyChoices.model_validate(supply_raw)
        machines = MachinePreferences.model_validate(machines_raw)
        more = [
            MoreProduct.model_validate({"recipe": m, "items_per_sec": 1.0} if isinstance(m, str) else {"items_per_sec": 1.0, **m})
            for m in more_raw
        ]
        if len(more) > 2:
            raise ValueError("At most 3 products can be made in one production line.")
        seen = {recipe}
        for m in more:
            if m.recipe in seen:
                raise ValueError(f"Recipe '{m.recipe}' is listed more than once.")
            seen.add(m.recipe)
        base = inspect_recipe_supply(recipe, supply, machines, more_products=more)
        extra = {"furnaces": []} if more else smelting.preview(recipe, machines)
        return base | extra
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ---------------------------------------------------------------- mall


@app.get("/api/game-clock/{name}")
def api_game_clock(name: Literal["line", "mall", "power", "own", "platform"]) -> dict[str, Any]:
    """How far the test in Factorio that this mode of the page waits for has come."""
    return game_clock.status(name)


@app.get("/api/mall/options")
def api_mall_options() -> dict[str, Any]:
    from bp_studio.catalog import MACHINES
    from bp_studio.mall import CHESTS, MALL_POLES, PRESETS, _assembler_can
    from bp_studio.mall_stations import STATIONS, planet_of

    assemblers = ["assembling-machine-1", "assembling-machine-2", "assembling-machine-3"]
    makeable = sorted(
        ({"name": r.name, "display_name": r.display_name} for r in RECIPES.values()
         if r.results and r.results[0][0] == r.name
         and (r.name in STATIONS or _assembler_can(r.name, "assembling-machine-3", fluids=True) and r.problem not in ("spoils", "nutrients"))),
        key=lambda r: r["display_name"],
    )
    return {
        "presets": {k: [r for r in v if r in STATIONS or _assembler_can(r, "assembling-machine-3", fluids=True)] for k, v in PRESETS.items()},
        "recipes": makeable,
        "belts": list(BELTS), "inserters": ["inserter", "fast-inserter", "bulk-inserter"],
        "machines": [m for m in assemblers if m in MACHINES], "poles": list(MALL_POLES), "chests": list(CHESTS),
        "names": {r.name: r.display_name for r in RECIPES.values()},
        "stations": list(STATIONS), "planets": {n: w for n in STATIONS if (w := planet_of(n))},
        "game": oracle_available(),
    }


def _mall_request(payload: dict[str, Any]) -> Any:
    from bp_studio.mall import MallRequest

    try:
        return MallRequest.model_validate(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/mall/table")
def api_mall_table(payload: dict[str, Any]) -> dict[str, Any]:
    from bp_studio.mall import problems, table

    req = _mall_request(payload)
    return {"rows": table(req), "problems": problems(req)}


# The last mall built, so the test in Factorio runs the layout on the screen (the search gives a different one each
# time) and does not search again
_LAST_MALL: dict[str, Any] = {}


def _mall_key(req: Any) -> str:
    return req.model_dump_json(exclude={"lang"})


def _mall_built(req: Any) -> dict[str, Any]:
    from bp_studio.mall import build

    try:
        return build(req)
    except ValueError as exc:  # nothing on the list can be made: said in words, not as a server error
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/mall/build")
def api_mall_build(payload: dict[str, Any]) -> dict[str, Any]:
    req = _mall_request(payload)
    built = _mall_built(req)
    _LAST_MALL.clear()
    _LAST_MALL[_mall_key(req)] = built
    return built


# One mall built in the background at a time (a new one stops the old): the page asks how it goes
_MALL_JOB: dict[str, Any] = {}
_MALL_LOCK = threading.Lock()


@app.post("/api/mall/start")
def api_mall_start(payload: dict[str, Any]) -> dict[str, Any]:
    import threading
    import uuid

    from bp_studio.mall import MallJob

    req = _mall_request(payload)
    with _STARTING:
        old = _MALL_JOB.get("job")
        if old is not None:
            old.ask_stop()
        job = MallJob(req, uuid.uuid4().hex[:12])
        _MALL_JOB["job"] = job

    def run() -> None:
        job.run()
        if job.state == "done" and job.picture and job.picture.get("ok"):
            with _MALL_LOCK:
                _LAST_MALL.clear()
                _LAST_MALL[_mall_key(req)] = job.picture

    threading.Thread(target=run, name="mall-build", daemon=True).start()
    return {"id": job.id}


@app.get("/api/mall/job/{job_id}")
def api_mall_job(job_id: str, have: int = -1) -> dict[str, Any]:
    job = _MALL_JOB.get("job")
    if job is None or job.id != job_id:
        raise HTTPException(status_code=404, detail="no such mall")
    return job.status(have)


@app.post("/api/mall/job/{job_id}/stop")
def api_mall_job_stop(job_id: str) -> dict[str, Any]:
    job = _MALL_JOB.get("job")
    if job is None or job.id != job_id:
        raise HTTPException(status_code=404, detail="no such mall")
    job.ask_stop()
    return {"ok": True}


@app.post("/api/mall/verify")
def api_mall_verify(payload: dict[str, Any]) -> dict[str, Any]:
    global _MALL_CHECK
    from bp_studio.mall import verify

    req = _mall_request(payload)
    if req.add_to is not None:  # new blocks take their parts from the old mall: alone they would fail and tell nothing
        return {"ok": False, "error": "add_to", "machines": []}
    with _MALL_LOCK:
        _MALL_CHECK["stop"] = True  # only one test at a time
        check = _MALL_CHECK = {"stop": False}  # before the mall is built: Stop pressed meanwhile counts too
        cached = _LAST_MALL.get(_mall_key(req))
    built = cached or _mall_built(req)
    if not built.get("ok"):
        return {"ok": False, "error": built.get("error"), "machines": []}
    if check["stop"]:
        return {"ok": False, "error": "stopped", "machines": []}
    if not oracle_available():
        return {"ok": False, "error": "Factorio.exe not found on this machine.", "machines": []}
    with watch("mall"):
        return verify(built, req.fill_minutes, stop=lambda: check["stop"])


# The mall's game test that runs now
_MALL_CHECK: dict[str, bool] = {"stop": False}


@app.post("/api/mall/verify/stop")
def api_mall_verify_stop() -> dict[str, Any]:
    with _MALL_LOCK:
        _MALL_CHECK["stop"] = True
    return {"ok": True}


# The player's own blueprint: one run at a time, a new one stops the old
_OWN_JOB: dict[str, Any] = {}
_STARTING = threading.Lock()  # of two jobs started at once, the later one stops the earlier


@app.post("/api/own/start")
def api_own_start(payload: dict[str, Any]) -> dict[str, Any]:
    import threading
    import uuid

    from bp_studio.own_job import OwnJob, OwnRequest

    try:
        req = OwnRequest.model_validate(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    with _STARTING:
        old = _OWN_JOB.get("job")
        if old is not None:
            old.ask_stop()
        job = OwnJob(req, uuid.uuid4().hex[:12], _serialize_variant)
        _OWN_JOB["job"] = job
    threading.Thread(target=job.run, name="own-blueprint", daemon=True).start()
    return {"id": job.id}


def _own_job(job_id: str) -> Any:
    job = _OWN_JOB.get("job")
    if job is None or job.id != job_id:
        raise HTTPException(status_code=404, detail="no such run")
    return job


@app.get("/api/own/job/{job_id}")
def api_own_job(job_id: str, have: int = -1) -> dict[str, Any]:
    return _own_job(job_id).status(have)


@app.post("/api/own/job/{job_id}/stop")
def api_own_job_stop(job_id: str) -> dict[str, Any]:
    _own_job(job_id).ask_stop()
    return {"ok": True}


# ---------------------------------------------------------------- power plants


def _plant(payload: dict[str, Any]) -> Any:
    from bp_studio.power_plants import PlantError, PlantRequest

    try:
        return PlantRequest.model_validate(payload).build()
    except (PlantError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/power/build")
def api_power_build(payload: dict[str, Any]) -> dict[str, Any]:
    from bp_studio.power_plants import blueprint_of

    if payload.get("kind") == "fuel":
        return _fuel_answer(_full_belts(payload))
    p = _plant(payload)
    out = {**p.summary(), "supplies": [{"name": n, "per_sec": a} for n, a in p.supplies().items()], "blueprint": blueprint_of(p), "view": _plant_view(p)}
    if payload.get("factory") is not None:  # {} asks for one with the defaults
        out["factory"] = _fuel_answer(_fuel_factory(payload))
    return out


def _fuel_answer(f: Any) -> dict[str, Any]:
    from bp_studio.fuel_factory import blueprint_of

    return {**f.summary(), "supplies": [{"name": q["name"], "per_sec": q["per_sec"]} for q in f.ports if q["way"] == "in"],
            "blueprint": blueprint_of(f), "view": _plant_view(f)}


def _full_belts(payload: dict[str, Any]) -> Any:
    """Whole belts of solid fuel, without a plant."""
    from bp_studio.fuel_factory import FullBeltsRequest

    try:
        return FullBeltsRequest.model_validate(payload).build()
    except ValueError as exc:  # PlantError too
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _plant_view(p: Any) -> dict[str, Any]:
    from bp_studio.heat_power import COLD

    view = _serialize_variant(p.variant, p.config)
    if getattr(p, "top_up", ""):  # taken only as far as the surplus falls short, so the picture says from nothing to this much
        for e in view["entities"]:
            if e["icon_name"] == p.top_up:  # type: ignore[attr-defined]
                e["text"] = (f"0-{e['text']}" if e["flow_per_sec"] else "0/s") + f" (< {COLD}°)"
    ends = {(q["x"], q["y"]): q["way"] for q in p.ports}
    for e in view["entities"]:
        if e["icon_name"]:
            e["port"] = ends.get((e["x"], e["y"]))
            if not e["flow_per_sec"] and not (e["text"] or "").startswith("0/s"):
                once = getattr(p, "first_start", {}).get(e["icon_name"])  # filled once, then nothing flows in
                e["text"] = f"{once:,.0f}".replace(",", " ") if once and e["port"] == "in" else None
    return view


def _fuel_factory(payload: dict[str, Any]) -> Any:
    """The solid fuel factory in front of the steam plant that is asked for."""
    from bp_studio.fuel_factory import FuelRequest
    from bp_studio.power_plants import PlantError, PlantRequest

    if payload.get("kind", "steam") != "steam" or payload.get("fuel") != "solid-fuel":
        raise HTTPException(status_code=400, detail="a fuel factory goes with a steam plant that burns solid fuel")
    try:
        plant = PlantRequest.model_validate(payload)  # the same numbers the plant is built from, not the raw ones
        return FuelRequest.model_validate(payload["factory"]).build(plant.mw, plant.belt, plant.row)
    except (PlantError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


_POWER_CHECK: dict[str, bool] = {"stop": False}
_POWER_LOCK = threading.Lock()


@app.post("/api/power/verify")
def api_power_verify(payload: dict[str, Any]) -> dict[str, Any]:
    """The plant in the real game under a load of its planned power."""
    global _POWER_CHECK
    from bp_studio.power_test import measure_plants

    p = _plant(payload) if payload.get("kind") != "fuel" else None
    factory = _full_belts(payload) if p is None else _fuel_factory(payload) if payload.get("factory") is not None else None  # then this is what is measured
    if not oracle_available():
        return {"ok": False, "error": "Factorio.exe not found on this machine."}
    with _POWER_LOCK:
        _POWER_CHECK["stop"] = True  # only one test at a time
        check = _POWER_CHECK = {"stop": False}
    if factory:
        from bp_studio.fuel_test import measure_fuel

        with watch("power"):
            return measure_fuel(factory, stop=lambda: check["stop"])
    with watch("power"):
        report = measure_plants([p], stop=lambda: check["stop"])
    if not report["ok"]:
        return {"ok": False, "error": report["error"]}
    return {"ok": True, "elapsed_sec": report["elapsed_sec"], **report["results"][0]}


@app.post("/api/power/verify/stop")
def api_power_verify_stop() -> dict[str, Any]:
    with _POWER_LOCK:
        _POWER_CHECK["stop"] = True
    return {"ok": True}


# ---------------------------------------------------------------- space platforms


def _platform(payload: dict[str, Any]) -> Any:
    from bp_studio.platforms import PlatformError, PlatformRequest

    try:
        return PlatformRequest.model_validate(payload).build()
    except (PlatformError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/platform/build")
def api_platform_build(payload: dict[str, Any]) -> dict[str, Any]:
    from bp_studio.platforms import blueprint_of

    p = _platform(payload)
    return {**p.summary(), "blueprint": blueprint_of(p), "view": _serialize_variant(p.variant, p.config)}


_PLATFORM_CHECK: dict[str, bool] = {"stop": False}
_PLATFORM_LOCK = threading.Lock()


@app.post("/api/platform/verify")
def api_platform_verify(payload: dict[str, Any]) -> dict[str, Any]:
    """The platform on a real platform over Nauvis, about an hour of game time."""
    global _PLATFORM_CHECK
    from bp_studio.platform_test import measure_platforms

    p = _platform(payload)
    if not oracle_available():
        return {"ok": False, "error": "Factorio.exe not found on this machine."}
    with _PLATFORM_LOCK:
        _PLATFORM_CHECK["stop"] = True  # only one test at a time
        check = _PLATFORM_CHECK = {"stop": False}
    with watch("platform"):
        report = measure_platforms([p], stop=lambda: check["stop"])
    if not report["ok"]:
        return {"ok": False, "error": "stopped" if check["stop"] else report["error"]}
    return {"ok": True, "elapsed_sec": report["elapsed_sec"], **report["results"][0]}


@app.post("/api/platform/verify/stop")
def api_platform_verify_stop() -> dict[str, Any]:
    with _PLATFORM_LOCK:
        _PLATFORM_CHECK["stop"] = True
    return {"ok": True}


# ---------------------------------------------------------------- cargo ships


@app.post("/api/ship/build")
def api_ship_build(payload: dict[str, Any]) -> dict[str, Any]:
    from bp_studio.ships import ROUTE, blueprint_of, build_ship

    try:
        ship = build_ship(int(payload.get("cargo_bays", 0)), tuple(str(p) for p in payload.get("route") or ROUTE))
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {**ship.summary(), "blueprint": blueprint_of(ship), "view": _serialize_variant(ship.variant, ship.config), "tiles": ship.tiles}


# ---------------------------------------------------------------- an order from Fulgora scrap


SCRAP_SEARCH_SEC = 150.0


def _scrap(payload: dict[str, Any]) -> Any:
    from bp_studio.scrap_order import OrderRequest

    try:
        return OrderRequest.model_validate(payload).order()
    except ValueError as exc:  # ScrapError too
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _scrap_view(factory: Any, config: Any) -> dict[str, Any]:
    variant, ports = factory.variant, factory.ports
    holds = {tuple(t): kind for places in (factory.chests, factory.requesters) for kind, at in places.items() for t in at}
    view = _plant_view(types.SimpleNamespace(variant=variant, config=config, ports=ports))
    ways = {q["name"]: q["way"] for q in ports}  # a sign of the block stands beside its belt end, not on it: the item says which way
    for e in view["entities"]:
        if e["icon_name"]:
            e["port"] = ways.get(e["icon_name"])
        if kind := holds.get((e["x"], e["y"])):
            e["holds"] = kind  # its picture stands on the chest
    if ports:  # the drawing tells what comes in from what leaves by these two (leavesHere in canvas.js)
        for way, key in (("in", "raw_inputs_per_sec"), ("out", "byproducts_per_sec")):
            view[key] = {q["name"]: sum(p["per_sec"] for p in ports if (p["way"], p["name"]) == (way, q["name"])) for q in ports if q["way"] == way}
    return view


def _scrap_plan(order: Any) -> Any:
    from bp_studio import scrap_order

    try:
        return scrap_order.plan(order)
    except scrap_order.TooMuch:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _scrap_answer(result: Any, lines: list[Any] | None = None) -> dict[str, Any]:
    """The numbers and the drawings: the loop alone at once; with the lines of the search also the whole and the line."""
    from bp_studio import scrap_order

    config = result.order.config()
    made = scrap_order.make(result, lines) if lines else None
    factories = {"whole": made.whole, "ring": made.ring, "line": made.line} if made else {"ring": scrap_order.loop_of(result)}
    views = {key: _scrap_view(f, config) for key, f in factories.items() if f is not None}
    return {"ok": True, **scrap_order.summary(result, lines), "views": views}


@app.get("/api/scrap/products")
def api_scrap_products() -> dict[str, list[str]]:
    """`here`: what belongs to Fulgora, shown first; `rest`: everything else that scrap gives."""
    from bp_studio.scrap_order import of_fulgora, products

    return {"here": list(of_fulgora()), "rest": [n for n in products() if n not in of_fulgora()]}


@app.get("/api/upgrades/options")
def api_upgrades_options() -> dict[str, Any]:
    from bp_studio import upgrades

    return upgrades.options()


@app.post("/api/upgrades/build")
def api_upgrades_build(payload: dict[str, Any]) -> dict[str, Any]:
    """Validate mappings and build a Factorio 2.1 upgrade planner string."""
    from bp_studio import upgrades

    raw_rules = payload.get("rules")
    if raw_rules is None:
        raw_rules = payload.get("mappers")
    if not isinstance(raw_rules, list):
        raise HTTPException(status_code=400, detail="Upgrade rules must be a list.")
    icons = payload.get("icons")
    if icons is not None and not isinstance(icons, list):
        raise HTTPException(status_code=400, detail="Icons must be a list.")
    try:
        return upgrades.build_upgrade_planner(
            raw_rules,
            label=str(payload.get("label") or ""),
            description=str(payload.get("description") or ""),
            icons=[str(x) for x in icons] if icons is not None else None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/balancers/options")
def api_balancers_options() -> dict[str, Any]:
    from bp_studio.balancers import page

    return page.options()


@app.post("/api/balancers/build")
def api_balancers_build(payload: dict[str, Any]) -> dict[str, Any]:
    from bp_studio.balancers import known_book, page

    known_book.speak(str(payload.get("lang") or ""))
    try:
        variant, facts, text = page.build(int(payload.get("n", 0)), int(payload.get("m", 0)), str(payload.get("id") or ""), str(payload.get("tier") or "transport-belt"))
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    view = _serialize_variant(variant, StudioConfig(belt_tier=facts["drawn"] or "transport-belt"))
    return {**facts, "blueprint": text, "view": view}


@app.get("/api/balancers/size")
def api_balancers_size(n: int, m: int) -> list[dict[str, Any]]:
    from bp_studio.balancers import page

    try:
        return page.size(n, m)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/balancers/book")
def api_balancers_book(n: int = 0, m: int = 0, lang: str = "en") -> Response:
    """A file to paste into the game: the book of one size, or of every size."""
    from bp_studio.balancers import known_book, page

    known_book.speak(lang)
    try:
        text = page.book(n, m)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    name = f"balancers-{n}-{m}.txt" if n else "balancers-all.txt"
    return Response(text, media_type="text/plain", headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.post("/api/scrap/plan")
def api_scrap_plan(payload: dict[str, Any]) -> dict[str, Any]:
    """The loop and the numbers, at once. An order too large is an answer, with the most that can be had."""
    from bp_studio import scrap_order

    order = _scrap(payload)
    try:
        result = _scrap_plan(order)
    except scrap_order.TooMuch as exc:
        return {"ok": False, "worst": exc.worst, "most_per_min": scrap_order.most_per_min(order), "most_loops": scrap_order.MOST_LOOPS,
                "loop_scrap": exc.most, "loops_needed": math.ceil(1 / exc.share) if exc.share > 0 else None}
    return _scrap_answer(result)


@app.post("/api/scrap/start")
def api_scrap_start(payload: dict[str, Any]) -> dict[str, Any]:
    """Starts the search for the line; follow it with /api/sim/{sim_id}, stop it with /api/sim/{sim_id}/stop."""
    from bp_studio import scrap_order

    try:
        part = _scrap_plan(_scrap(payload)).order  # what one loop is to make
    except scrap_order.TooMuch as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    req = SimRequest(config=part.config(cpu_workers=3, add_lamps=False), max_time_sec=SCRAP_SEARCH_SEC, simulator_only=True,
                     auto_verify_oracle=False, save_result=False)
    try:
        return {"sim_id": SESSION_MANAGER.start_simulation(req)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/scrap/book")
def api_scrap_book(payload: dict[str, Any]) -> dict[str, Any]:
    """The book of the order with the line that the search `sim_id` found."""
    from bp_studio import scrap_order

    order = _scrap(payload.get("order") or {})
    sim_id = str(payload.get("sim_id", ""))
    sim = SESSION_MANAGER.get_sim(sim_id)
    if sim is None:
        raise HTTPException(status_code=404, detail="Simulation not found.")
    with sim.lock:
        lines = list(sim.variants)
    if not lines or sim.req.config.target_recipe != order.product:
        raise HTTPException(status_code=400, detail=sim.error or f"No line found for {order.product}")
    lang = str((payload.get("order") or {}).get("lang", "en"))
    try:
        result = _scrap_plan(order)
        check = bool(payload.get("check")) and scrap_order.can_check()  # minutes in the game: the page asks again until it is done
        job = _scrap_check(sim_id, result, lines, start=check and not payload.get("follow"))
        if job and check and job.thread.is_alive():
            return {"ok": True, "checking": True}
        if job and job.made:
            result._made[:] = [(lines[0], job.made)]
        return {**_scrap_answer(result, lines), "blueprint": scrap_order.book(result, lines, lang)}
    except ValueError as exc:  # TooMuch and a line that cannot be given its stations
        raise HTTPException(status_code=400, detail=str(exc)) from exc


class _ScrapCheck:
    """The layouts of one search run in the game, in the background."""

    def __init__(self, result: Any, lines: list[Any]) -> None:
        from bp_studio import scrap_order

        self.stop, self.made = threading.Event(), None

        def work() -> None:
            try:
                self.made = scrap_order.make(result, lines, scrap_order.game_check(result, self.stop.is_set))
            except ValueError:
                pass  # `book` says what is wrong

        self.thread = threading.Thread(target=work, daemon=True)
        self.thread.start()


_SCRAP_CHECKS: dict[tuple[str, str, float, str | None], _ScrapCheck] = {}
_SCRAP_CHECKS_LOCK = threading.Lock()


def _scrap_check(sim_id: str, result: Any, lines: list[Any], start: bool) -> _ScrapCheck | None:
    """The test of these layouts, if there was one; with `start` it begins, also again after it was stopped."""
    key = (sim_id, result.order.product, result.asked.per_min, result.order.belt)
    with _SCRAP_CHECKS_LOCK:
        old = _SCRAP_CHECKS.get(key)
        if start and (old is None or old.stop.is_set() and not old.thread.is_alive()):
            _SCRAP_CHECKS[key] = _ScrapCheck(result, lines)
        return _SCRAP_CHECKS.get(key)


@app.post("/api/sim/start")
def api_sim_start(req: SimRequest) -> dict[str, Any]:
    try:
        # Never accept arbitrary filesystem paths from HTTP callers; cells_dir is internal (ranking / suite)
        safe_req = req.model_copy(update={"cells_dir": None}) if req.cells_dir is not None else req
        sim_id = SESSION_MANAGER.start_simulation(safe_req)
        return {"sim_id": sim_id, "status": "running"}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/sim/{sim_id}/stop")
def api_sim_stop(sim_id: str) -> dict[str, Any]:
    for key, job in list(_SCRAP_CHECKS.items()):  # the test in the game of a scrap order stops too
        if key[0] == sim_id:
            job.stop.set()
    if not SESSION_MANAGER.stop_sim(sim_id):
        raise HTTPException(status_code=404, detail="Simulation not found.")
    return {"sim_id": sim_id, "stopping": True}


@app.post("/api/sim/reset-warm")
def api_sim_reset_warm() -> dict[str, Any]:
    cleared = SESSION_MANAGER.clear_warm_cache()
    return {"cleared": cleared}


@app.post("/api/sim/{sim_id}/workers")
def api_sim_workers(sim_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    raw = payload.get("workers", 1)
    try:
        if isinstance(raw, bool) or not isinstance(raw, (int, float, str)) or (isinstance(raw, float) and not raw.is_integer()):
            raise ValueError
        w = int(raw)
    except ValueError:
        raise HTTPException(status_code=422, detail="`workers` must be a whole number.") from None
    applied = SESSION_MANAGER.set_sim_workers(sim_id, w)
    if applied is None:
        raise HTTPException(status_code=404, detail="Simulation not found.")
    return {"sim_id": sim_id, "workers": applied}


@app.get("/api/sim/{sim_id}")
def api_sim_status(sim_id: str, known_version: int = -1) -> dict[str, Any]:
    sim = SESSION_MANAGER.get_sim(sim_id)
    if sim is None:
        raise HTTPException(status_code=404, detail="Simulation not found.")

    with sim.lock:
        status = sim.status
        phase = sim.phase
        err = sim.error
        engine = sim.engine_used
        algorithms = sim.algorithm_report()
        steps, tools, gains = sim.step_report(), {k: dict(t) for k, t in sim.tools.items()}, list(sim.gains)
        pl_evals = sim.placement_evals
        rt_evals = sim.routing_evals
        best_eff = sim.best_eff
        best_area = sim.best_area
        best_ips = sim.best_ips
        best_pwr = sim.best_power_mw
        stag_sec = sim.stagnation_sec
        ver = sim.version
        hist = [p if p.get("snap") in sim.snaps else {**p, "snap": 0} for p in sim.history]
        logs = list(sim.event_log)
        variants = list(sim.variants)
        milestones = dict(sim.milestones)
        oracle_rep = sim.oracle_report
        stop_reason = sim.stop_reason
        copies = sim.copies
        warm_started = sim.warm_started
        lines_apart = sim.lines_apart
        warm_run_number = sim.warm_run_number
        warm_prev_eff = round(sim.warm_prev_eff, 4)
        book = sim.book
        ways = dict(sim.ways)
        tests = list(sim.tests)
        elapsed = sim.elapsed_sec if status not in ("running", "verifying") else round(time.perf_counter() - sim.started_at, 2)

    resp: dict[str, Any] = {
        "sim_id": sim_id,
        # Who says what a layout makes: without a game the simulator, and the page words it so
        "checker": "simulator" if judge.alone() else "game",
        "status": status,
        "stop_reason": stop_reason,
        "engine_used": engine,
        "steps": steps,
        "tools": tools,
        "gains": gains,
        "algorithms": algorithms,
        "copies": copies,
        "warm_started": warm_started,
        "warm_run_number": warm_run_number,
        "warm_prev_eff": warm_prev_eff,
        "phase": phase,
        "error": err,
        "elapsed_sec": elapsed,
        "stagnation_sec": stag_sec,
        "stagnation_limit_sec": sim.req.stagnation_window_sec,
        "min_improve_pct": sim.req.min_improve_pct,
        "objective": sim.req.objective,
        "target_recipe": sim.req.config.target_recipe,
        "no_heating": sim.no_heating,  # heating was wanted and no heated layout can be made: why
        "target_items_per_sec": sim.req.config.target_items_per_sec,
        "more_products": [p.model_dump() for p in sim.req.config.more_products],
        "cpu_workers": sim.req.config.cpu_workers,
        "placement_evals": pl_evals,
        "routing_evals": rt_evals,
        "evals_per_sec": round(pl_evals / max(0.05, elapsed), 0),
        "best_eff": round(best_eff, 4),
        "best_area": best_area,
        "best_ips": round(best_ips, 2),
        "best_power_mw": round(best_pwr, 2),
        "version": ver,
        "history": hist,
        "event_log": logs,
        "book": book,
        "ways": ways,
        "tests": tests,
        "lines_apart": lines_apart,
        "telemetry": read_telemetry(active_workers=SESSION_MANAGER.active_workers()),
    }

    if oracle_rep is not None:
        resp["oracle_report"] = oracle_rep

    # Send layouts ONLY when they changed. Blueprint strings are slow to encode, so they have their own endpoint.
    if variants and ver != known_version:
        resp["variants"] = [_serialize_variant(v, sim.block_cfgs.get(v.variant_id, sim.req.config)) for v in variants]
    resp["milestones"] = [
        {
            "name": name, "area": v.area, "tile_width": v.tile_width, "tile_height": v.tile_height, "things": len(v.entities),
            "items_per_sec": v.items_per_sec, "real_items_per_sec": v.real_items_per_sec,
            "simulated_items_per_sec": v.simulated_items_per_sec, "variant_id": v.variant_id,
        }
        for name, v in milestones.items()
    ]
    return resp


def _milestone(sim_id: str, name: str) -> tuple[ContinuousSimJob, BlueprintVariant]:
    sim = SESSION_MANAGER.get_sim(sim_id)
    if sim is None:
        raise HTTPException(status_code=404, detail="Simulation not found.")
    with sim.lock:
        v = sim.milestones.get(name)
    if v is None:
        raise HTTPException(status_code=404, detail="Step not found.")
    return sim, v


@app.get("/api/sim/{sim_id}/milestone/{name}")
def api_sim_milestone(sim_id: str, name: str) -> dict[str, Any]:
    """The whole layout as it was after one step of the search."""
    sim, v = _milestone(sim_id, name)
    return {**_serialize_variant(v, sim.req.config), "blueprint_string": export_blueprint_string(v, sim.req.config)}


def _snap(sim_id: str, number: int) -> tuple[ContinuousSimJob, BlueprintVariant]:
    sim = SESSION_MANAGER.get_sim(sim_id)
    if sim is None:
        raise HTTPException(status_code=404, detail="Simulation not found.")
    with sim.lock:
        v = sim.snaps.get(number)
    if v is None:
        raise HTTPException(status_code=404, detail="This moment was not kept.")
    return sim, v


@app.get("/api/sim/{sim_id}/snap/{number}")
def api_sim_snap(sim_id: str, number: int) -> dict[str, Any]:
    """The best layout at one moment of the search, as the chart names it."""
    sim, v = _snap(sim_id, number)
    return {**_serialize_variant(v, sim.req.config), "blueprint_string": export_blueprint_string(v, sim.req.config)}


@app.post("/api/sim/{sim_id}/milestone/{name}/verify-oracle")
def api_sim_milestone_verify(sim_id: str, name: str) -> dict[str, Any]:
    sim, v = _milestone(sim_id, name)
    if not oracle_available():
        raise HTTPException(status_code=503, detail="Local Factorio 2.1 executable not found on this machine.")
    cfg = sim.req.config
    ticks = max(ticks_for_rate(o.items_per_sec) for o in orders_of(cfg)) if is_multi(cfg) else ticks_for_rate(cfg.target_items_per_sec)
    report = _measured([v], cfg, measure_ticks=ticks)
    if report["ok"] and report["results"]:
        with sim.lock:
            if is_multi(cfg) and "real_products" in report["results"][0]:
                note_products(v, report["results"][0]["real_products"], alone=False)
                score_variant(v, sim.req.objective, sum(o.items_per_sec for o in orders_of(cfg)))
            else:
                v.real_items_per_sec = report["results"][0]["real_items_per_sec"]
                score_variant(v, sim.req.objective, cfg.target_items_per_sec)
            sim.version += 1
    return report


class SaveRequest(BaseModel):
    sim_id: str
    milestone: str = ""  # a step of the search; empty = the result number `index`
    snap: int = 0  # a moment from the chart
    index: int = Field(default=0, ge=0)
    name: str = Field(default="", max_length=120)
    lang: str = "en"  # of the instructions in a book of blocks


class SaveEdit(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    note: str | None = Field(default=None, max_length=4000)
    tags: list[str] | None = Field(default=None, max_length=20)
    star: bool | None = None


@app.get("/api/saves")
def api_saves(trash: bool = False) -> dict[str, Any]:
    return {"folder": str(saves.folder()), "saves": saves.all_saves(trash)}


@app.post("/api/saves")
def api_save(req: SaveRequest) -> dict[str, Any]:
    if req.snap:
        sim, v = _snap(req.sim_id, req.snap)
    elif req.milestone:
        sim, v = _milestone(req.sim_id, req.milestone)
    else:
        found = SESSION_MANAGER.get_sim(req.sim_id)
        if found is None:
            raise HTTPException(status_code=404, detail="Simulation not found.")
        sim = found
        with sim.lock:
            if req.index >= len(sim.variants):
                raise HTTPException(status_code=404, detail="Blueprint not found.")
            v = sim.variants[req.index]
            if sim.book:  # a block of a book is saved with the whole book
                return saves.save(sim.variants[0], sim.req.model_dump(mode="json"), list(sim.event_log), req.name, book=bundle(sim, req.lang))
    return saves.save(v, sim.req.model_dump(mode="json"), list(sim.event_log), req.name)


@app.get("/api/saves/{save_id}")
def api_saved(save_id: str) -> dict[str, Any]:
    try:
        facts, v, cfg = saves.load(save_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Saved blueprint not found.") from exc
    if facts.get("book_layouts"):  # a book: every block with its own plan and its instructions
        layouts = []
        for b in facts["book_layouts"]:
            one = BlueprintVariant.model_validate(b["layout"])
            layouts.append({**_serialize_variant(one, StudioConfig.model_validate(b["config"])), "blueprint_string": b["blueprint"]})
        info = {k: x for k, x in facts.items() if k not in ("blueprint", "book_layouts")}
        return {"save": info, "layout": layouts[0], "layouts": layouts, "book_string": facts["blueprint"]}
    return {"save": {k: x for k, x in facts.items() if k != "blueprint"}, "layout": {**_serialize_variant(v, cfg), "blueprint_string": facts["blueprint"]}}


@app.patch("/api/saves/{save_id}")
def api_saved_edit(save_id: str, changes: SaveEdit) -> dict[str, Any]:
    try:
        return saves.edit(save_id, changes.model_dump(exclude_none=True))
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Saved blueprint not found.") from exc
    except UnicodeEncodeError as exc:  # pydantic lets it through in a list of tags
        raise HTTPException(status_code=400, detail="The text holds a character that cannot be used.") from exc


@app.delete("/api/saves/{save_id}")
def api_saved_delete(save_id: str) -> dict[str, Any]:
    try:
        saves.delete(save_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Saved blueprint not found.") from exc
    return {"deleted": save_id}


@app.post("/api/saves/{save_id}/restore")
def api_saved_restore(save_id: str) -> dict[str, Any]:
    try:
        saves.restore(save_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Saved blueprint not found.") from exc
    return {"restored": save_id}


def _block_text(sim: ContinuousSimJob, v: BlueprintVariant, lang: str) -> str | None:
    """The description of a block of a book in the game, or None for an ordinary layout."""
    book = sim.book or []
    b = next((b for b in book if b["variant_id"] == v.variant_id), None)
    return block_text(b, len(book), lang) if b else None


@app.get("/api/sim/{sim_id}/blueprint/{index}")
def api_sim_blueprint(sim_id: str, index: int, version: int, lang: str = "en") -> dict[str, str]:
    sim = SESSION_MANAGER.get_sim(sim_id)
    if sim is None:
        raise HTTPException(status_code=404, detail="Simulation not found.")
    with sim.lock:
        current, variants = sim.version, list(sim.variants)
    if version != current:
        raise HTTPException(status_code=409, detail="A newer result replaced this blueprint.")
    if not 0 <= index < len(variants):
        raise HTTPException(status_code=404, detail="Blueprint not found.")
    v = variants[index]
    return {"blueprint_string": export_blueprint_string(v, sim.block_cfgs.get(v.variant_id, sim.req.config), _block_text(sim, v, lang))}


@app.get("/api/sim/{sim_id}/test/{index}")
def api_sim_test(sim_id: str, index: int, version: int, lang: str = "en") -> dict[str, str]:
    """The shown layout with endless chests and loaders on its inputs and outputs, for the editor of Factorio."""
    sim = SESSION_MANAGER.get_sim(sim_id)
    if sim is None:
        raise HTTPException(status_code=404, detail="Simulation not found.")
    with sim.lock:
        current, variants = sim.version, list(sim.variants)
    if version != current:
        raise HTTPException(status_code=409, detail="A newer result replaced this blueprint.")
    if not 0 <= index < len(variants):
        raise HTTPException(status_code=404, detail="Blueprint not found.")
    v = variants[index]
    return {"blueprint_string": test_copy(v, sim.block_cfgs.get(v.variant_id, sim.req.config), _block_text(sim, v, lang))}


@app.get("/api/saves/{save_id}/test/{index}")
def api_saved_test(save_id: str, index: int = 0) -> dict[str, str]:
    try:
        facts, v, cfg = saves.load(save_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Saved blueprint not found.") from exc
    blocks = facts.get("book_layouts") or []
    if blocks:
        if not 0 <= index < len(blocks):
            raise HTTPException(status_code=404, detail="Blueprint not found.")
        v, cfg = BlueprintVariant.model_validate(blocks[index]["layout"]), StudioConfig.model_validate(blocks[index]["config"])
    return {"blueprint_string": test_copy(v, cfg)}


@app.get("/api/sim/{sim_id}/book")
def api_sim_book(sim_id: str, lang: str = "en") -> dict[str, str]:
    sim = SESSION_MANAGER.get_sim(sim_id)
    if sim is None or not sim.variants:
        raise HTTPException(status_code=404, detail="No blueprints available yet.")
    if sim.book:  # the blocks of one factory, in the order of building, each with how it joins the others
        c = sim.req.config
        with sim.lock:
            blocks = list(sim.variants)
        own = [(sim.block_cfgs.get(v.variant_id, c), _block_text(sim, v, lang) or "") for v in blocks]
        label = f"{c.target_recipe} {c.target_items_per_sec:g}/s, {len(blocks)} blocks"
        return {"book_string": export_book_string(blocks, c, label, book_text(sim.book, c, lang), own), "count": str(len(blocks))}
    with sim.lock:  # everything the side panel lists: the results, then the steps that led there
        listed = {v.variant_id: v for v in (*sim.variants, *sim.milestones.values())}
    c = sim.req.config
    return {"book_string": export_book_string(list(listed.values()), c, label=f"{c.target_recipe} {c.target_items_per_sec:g}/s"), "count": str(len(listed))}


@app.post("/api/sim/{sim_id}/verify-oracle")
def api_sim_verify_oracle(sim_id: str) -> dict[str, Any]:
    sim = SESSION_MANAGER.get_sim(sim_id)
    if sim is None:
        raise HTTPException(status_code=404, detail="Simulation not found.")
    with sim.lock:
        variants = list(sim.variants)
        cfg = sim.req.config
        own = dict(sim.block_cfgs) if sim.book else {}  # the blocks of a book: each makes its own product
    if not variants:
        raise HTTPException(status_code=400, detail="No blueprints available to verify yet.")
    if not oracle_available():
        raise HTTPException(status_code=503, detail="Local Factorio 2.1 executable not found on this machine.")

    if is_multi(cfg) and not own:
        ticks = max(ticks_for_rate(o.items_per_sec) for o in orders_of(cfg))
    else:
        ticks = max(ticks_for_rate(own.get(v.variant_id, cfg).target_items_per_sec) for v in variants)
    report = _measured(  # a book is tested whole, its many blocks need more time
        variants if own else variants[:4], cfg, measure_ticks=ticks, timeout_sec=900.0 if own else 300.0, own=own or None
    )
    if is_multi(cfg) and report["ok"]:
        real_prod = {r["variant_id"]: r["real_products"] for r in report["results"] if "real_products" in r}
        with sim.lock:
            for v in variants:
                if v.variant_id in real_prod:
                    note_products(v, real_prod[v.variant_id], alone=False)
            sim.oracle_report = report
            sim.version += 1
        return report
    with sim.lock:
        sim.oracle_report = report
    return report


def _measured(variants: list[BlueprintVariant], cfg: StudioConfig, **kw: Any) -> dict[str, Any]:
    """The test in Factorio; a game that was still running after the longest wait is said in words, not as a server error."""
    try:
        with watch("line"):
            return verify_variants_in_factorio(variants, cfg, **kw)
    except subprocess.TimeoutExpired:
        return {"ok": False, "results": [], "error": "The test in Factorio took too long and was stopped."}


def _yield_cpu_to_games() -> None:
    """A search may use every core, so it must give way to the game. Worker processes inherit the priority."""
    me = psutil.Process()
    if os.name == "nt" and me.nice() == psutil.NORMAL_PRIORITY_CLASS:
        me.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="bp-studio", description="Launch Blueprint Studio web UI")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8765)
    args = p.parse_args(argv)
    _yield_cpu_to_games()
    from bp_studio.procs import clean_old_temp

    clean_old_temp()  # folders that earlier runs could not remove (Windows held a file of an ended Factorio)
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
