"""Ranking: our program against blueprints made by people, and each version against the one before.

    python -m bp_studio.ranking people            # fetch Factorio Prints, pick 3 best rated per product, measure them
    python -m bp_studio.ranking ours              # solve every case with this version and measure it in Factorio
    python -m bp_studio.ranking ours --only battery

People's layouts are measured in Factorio with endless supply (rival_measure.py). Our program then gets the same
task: the same product and rate, the same inputs, machines, belts and kind of modules. Files live in benchmarks/ranking:
`people.json` (the layouts of people) and `versions/<version>.json` (one per version of the program).
"""

from __future__ import annotations

import argparse
import hashlib
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import platform
import shutil
import tempfile
import time
from typing import Any
import urllib.request

from bp_studio import __version__, progress
from bp_studio.catalog import RECIPES
from bp_studio.procs import remove_dir
from bp_studio.rivals import INSERTER_TIERS, Rival, analyse, blueprints, decode, single
from bp_studio.paths import BUNDLE, FROZEN, HOME

ROOT = HOME  # the helper writes its ranking runs to the user's folder; the measured results come with it (BUNDLE)
FOLDER = ROOT / "benchmarks" / "ranking"
PEOPLE = FOLDER / "people.json"
if FROZEN:  # the measured results come with the helper: put the ones the user's folder lacks there (newer ones too)
    for _src in (BUNDLE / "benchmarks" / "ranking").rglob("*"):
        _dst = FOLDER / _src.relative_to(BUNDLE / "benchmarks" / "ranking")
        if _src.is_file() and (not _dst.exists() or _dst.stat().st_mtime < _src.stat().st_mtime):
            _dst.parent.mkdir(parents=True, exist_ok=True)
            _dst.write_bytes(_src.read_bytes())
PRINTS = "https://facorio-blueprints.firebaseio.com"
VIEW = "https://factorioprints.com/view/"

PRODUCTS = [
    "electronic-circuit", "advanced-circuit", "processing-unit", "plastic-bar", "battery",
    "low-density-structure", "engine-unit", "logistic-science-pack", "chemical-science-pack", "utility-science-pack",
]
PER_PRODUCT = 3
MAX_AREA = 6_000  # bigger ones are whole bases or need minutes of warm-up


def cache() -> Path:
    return Path(os.environ.get("BP_STUDIO_PRINTS") or ROOT / "cache" / "prints")


def _get(url: str) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": "blueprint-studio-ranking"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode("utf-8"))


def fetch(top: int = 2_000) -> list[dict[str, Any]]:
    """The best rated posts of Factorio Prints with their strings, kept in cache/prints."""
    folder = cache()
    (folder / "bp").mkdir(parents=True, exist_ok=True)
    summaries = _get(f'{PRINTS}/blueprintSummaries.json?orderBy="numberOfFavorites"&limitToLast={top}')
    (folder / "summaries.json").write_text(json.dumps(summaries), encoding="utf-8")

    def one(key: str) -> None:
        p = folder / "bp" / f"{key}.json"
        if not p.is_file():
            p.write_text(json.dumps(_get(f"{PRINTS}/blueprints/{key}.json")), encoding="utf-8")

    with ThreadPoolExecutor(6) as pool:
        list(pool.map(one, summaries))
    posts = []
    for key in summaries:
        p = folder / "bp" / f"{key}.json"
        data = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None
        if data and data.get("blueprintString"):
            posts.append({"key": key, **data})
    return posts


def candidates(posts: list[dict[str, Any]], products: list[str]) -> dict[str, list[tuple[dict[str, Any], str, dict[str, Any], Rival]]]:
    """Per product: single-product layouts without trains or robots, best rated first. One per post and label."""
    found: dict[str, list[tuple[dict[str, Any], str, dict[str, Any], Rival]]] = {p: [] for p in products}
    for post in sorted(posts, key=lambda p: -int(p.get("numberOfFavorites") or 0)):
        try:
            data = decode(post["blueprintString"])
        except Exception:  # noqa: BLE001 - a broken post is skipped
            continue
        seen: set[tuple[str, int]] = set()
        for label, bp in blueprints(data):
            try:
                r = analyse(bp, label)
            except Exception:  # noqa: BLE001
                continue
            if r.problem or (r.product in RECIPES and RECIPES[r.product].spoils) or r.product not in found or not 0 < r.area <= MAX_AREA:
                continue
            if (r.product, r.area) in seen:  # the same layout again in the same book
                continue
            seen.add((r.product, r.area))
            found[r.product].append((post, label, bp, r))
    return found


def person_entry(post: dict[str, Any], label: str, bp: dict[str, Any], r: Rival) -> dict[str, Any]:
    author = post.get("author") or {}
    return {
        # Label and layout: a book may hold two layouts under one name (batteries with and without beacons)
        "id": f"{post['key']}:{hashlib.sha1((label + single(bp, label)).encode()).hexdigest()[:8]}" if post.get("key") else f"own:{int(time.time())}",
        "product": r.product,
        "title": post.get("title") or label,
        "label": label,
        "author": author.get("displayName") or "",
        "author_id": author.get("userId") or post.get("authorId") or "",
        "url": VIEW + post["key"] if post.get("key") else "",
        "favorites": int(post.get("numberOfFavorites") or 0),
        "updated": int(post.get("lastUpdatedDate") or 0),
        "bp": single(bp, label),
        "category": r.category,
        "machines": r.machines,
        "machine_count": sum(r.recipes.values()),
        "modules": r.modules,
        "beacons": r.beacons,
        "belt": r.belt,
        "inserter": r.inserter,
        "inputs": r.inputs,
        "overrides": {},
    }


def measure_people(entries: list[dict[str, Any]]) -> None:
    """Measure the layouts in Factorio and write the result into each entry."""
    from bp_studio.rival_measure import measure_best, payload

    items = []
    for e in entries:
        r = analyse(decode(e["bp"])["blueprint"], e["label"])
        items.append(payload(e["id"], e["bp"], r, e.get("overrides") or None))
    # A few at a time: one Factorio per batch, so one broken layout costs little
    for i in range(0, len(items), 6):
        rep = measure_best(items[i : i + 6])
        by_id = {r["id"]: r for r in rep.get("results") or []}
        for e in entries[i : i + 6]:
            r = by_id.get(e["id"])
            if r is None:
                e["measured"] = {"rate": 0.0, "error": rep.get("error") or "no result"}
                continue
            working = [m["working_pct"] for m in r["machines"]]
            e["measured"] = {
                "rate": r["rate"], "area": r["area"], "width": r["width"], "height": r["height"],
                "failed": r["failed"], "error": r.get("error") or "", "feeds": r["feeds"],
                # What the fairer test of 4.14.2 left out: groups of poles without power, machines whose pipes do not reach out
                "dark_networks": r.get("dark_networks", 0), "unfed": sorted(set(r.get("unfed") or [])),
                "working_pct": round(sum(working) / len(working), 1) if working else 0.0,
                "starved": sorted({k for m in r["machines"] if m["working_pct"] < 80 for k in (m.get("short") or {})}),
                "date": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
            }


def density(rate: float, area: int) -> float:
    """Items per second on 100 tiles: the one number that compares layouts of different size and speed."""
    return round(rate / area * 100.0, 4) if area else 0.0


def load_people() -> list[dict[str, Any]]:
    return json.loads(PEOPLE.read_text(encoding="utf-8")) if PEOPLE.is_file() else []


def save_people(people: list[dict[str, Any]]) -> None:
    FOLDER.mkdir(parents=True, exist_ok=True)
    _write(PEOPLE, json.dumps(people, ensure_ascii=False, indent=1))


def people(products: list[str] | None = None) -> list[dict[str, Any]]:
    products = products or PRODUCTS
    found = candidates(fetch(), products)
    kept = [e for e in load_people() if e["product"] not in products]
    for product in products:
        # Up to three that work in Factorio, taken in the order of their rating
        chosen: list[dict[str, Any]] = []
        for i in range(0, len(found[product]), PER_PRODUCT):
            batch = [person_entry(*c) for c in found[product][i : i + PER_PRODUCT]]
            measure_people(batch)
            chosen += [e for e in batch if e["measured"].get("rate", 0) > 0][: PER_PRODUCT - len(chosen)]
            print(product, [(e["author"], e["measured"].get("rate")) for e in batch], flush=True)
            if len(chosen) >= PER_PRODUCT or i >= 12:
                break
        kept += chosen
    add_authors(kept)
    save_people(kept)
    return kept


def add_authors(entries: list[dict[str, Any]]) -> None:
    """Factorio Prints keeps only the author's id with a post; the name is asked for separately."""
    names: dict[str, str] = {}
    for e in entries:
        uid = e.pop("author_id", "") or ""
        post = cache() / "bp" / f"{e['id'].split(':')[0]}.json"
        if not uid and post.is_file():
            uid = json.loads(post.read_text(encoding="utf-8")).get("authorId") or ""
        if e.get("author") or not uid:
            continue
        if uid not in names:
            try:
                names[uid] = str(_get(f"{PRINTS}/users/{uid}/displayName.json") or "")
            except Exception:  # noqa: BLE001 - a name is nice to have
                names[uid] = ""
        e["author"] = names[uid]


def best_person(product: str, people_list: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The person's layout our program is measured against: the densest of the product's measured ones."""
    mine = [p for p in people_list if p["product"] == product and p.get("measured", {}).get("rate", 0) > 0]
    return max(mine, key=lambda p: density(p["measured"]["rate"], p["measured"]["area"]), default=None)


METALLURGY = {"metallurgy", "crafting-with-fluid-or-metallurgy", "metallurgy-or-assembling", "pressing"}  # as in `catalog.select_machine`
ELECTRONICS = {"electromagnetics", "electronics", "electronics-with-fluid", "electronics-or-assembling"}


def nominal(person: dict[str, Any]) -> float | None:
    """The most the person's machines of the product can make, for layouts without modules or beacons.

    Factorio counts over a short time, and a count that starts with half-made items can come out a little high:
    the chemical science of 0.75/s (as its author says) measured 0.783/s and made our task need two machines more.
    """
    from bp_studio.catalog import MACHINES, get_recipe

    if person["category"] != "plain" or not person.get("bp"):
        return None
    recipe = get_recipe(person["product"])
    made = next((amount for name, amount, _ in recipe.results if name == person["product"]), 0.0)
    speed = sum(
        MACHINES[e["name"]].crafting_speed * (1 + MACHINES[e["name"]].base_productivity)
        for _, bp in blueprints(decode(person["bp"]))
        for e in bp.get("entities", [])
        if e.get("recipe") == recipe.name and e["name"] in MACHINES
    )
    return speed * made / recipe.energy_required if speed and made else None


RIVAL_RESEARCH = "space"  # stack +2, bulk +10, belts +3: what `rival_control.lua` gives the person


def task_for(person: dict[str, Any]) -> dict[str, Any]:
    """Settings for our program that give it what the person had: product, rate, inputs, machines, belts, modules."""
    from bp_studio.catalog import get_recipe, select_machine
    from bp_studio.models import MachinePreferences

    used = set(person["machines"].values())
    assemblers = [m for m in ("assembling-machine-3", "assembling-machine-2", "assembling-machine-1") if m in used]
    prefs: dict[str, str] = {}
    if assemblers:
        prefs["assembling"] = assemblers[0]
        prefs["electronics"] = assemblers[0]
    if "electromagnetic-plant" in used:
        prefs["electronics"] = "electromagnetic-plant"
    if "foundry" in used:
        prefs["metallurgy"] = "foundry"
    elif "assembling-machine-3" in used:
        prefs["metallurgy"] = "assembling-machine-3"
    if "cryogenic-plant" in used:
        prefs["chemistry"] = "cryogenic-plant"
    # A recipe the person made in another machine than ours would pick, is made in that machine by us too
    machines = MachinePreferences(**prefs)
    for recipe, machine in person["machines"].items():
        try:
            ours = select_machine(get_recipe(recipe), machines).name
        except Exception:  # noqa: BLE001
            continue
        if ours != machine and machine in ("assembling-machine-1", "assembling-machine-2", "assembling-machine-3"):
            machines.assembling = machine
            if set(get_recipe(recipe).categories) & METALLURGY:
                machines.metallurgy = machine  # belts made in an assembler, not in a foundry five times its size
            if set(get_recipe(recipe).categories) & ELECTRONICS:
                machines.electronics = machine

    mods = person["modules"]
    tier = max((3 if n.endswith("-3") else 2 if n.endswith("-2") else 1 for n in mods), default=0)
    if person["category"] == "plain":
        preset, beacons = "none", "none"
    elif person["category"] == "modules":
        preset, beacons = "nauvis_tier1", "none"  # the only preset with modules and no beacons
    else:
        preset, beacons = ("max_prod_speed_beacons" if tier >= 3 else "midgame_tier2"), "auto"
    inserter = person.get("inserter") or "fast-inserter"
    inserter = {"burner-inserter": "inserter", "long-handed-inserter": "inserter"}.get(inserter, inserter)
    if inserter not in INSERTER_TIERS:
        inserter = "fast-inserter"
    # Never rounded up: 20 machines of 1/12 per second make 1.6667/s, and 1.67/s would need a 21st
    most = min(person["measured"]["rate"], nominal(person) or math.inf)
    rate = round(most, 2) if round(most, 2) <= most else math.floor(most * 1000 + 1e-6) / 1000
    return {
        "target_recipe": person["product"],
        "target_items_per_sec": max(0.05, min(240.0, rate)),
        "supply": {"planet_preset": "exact", "external_items": person["inputs"]},
        "machines": machines.model_dump(),
        "module_preset": preset,
        "beacon_strategy": beacons,
        "belt_tier": person.get("belt") or "transport-belt",
        "inserter_tier": inserter,
        "quality": "normal",
        # People are measured with this research (`rival_control.lua`, setup_all); until 4.13 our layouts had less
        "research": RIVAL_RESEARCH,
    }


def solve_fresh(task: dict[str, Any], seed: int, max_time_sec: float) -> dict[str, Any]:
    """`solve` without the memory of earlier searches: cells and rows go to an empty folder that is removed afterwards.

    Until 4.9.1 the ranking used the shared cell folder, so a case could reuse cells of an earlier search.
    """
    work = Path(tempfile.mkdtemp(prefix="bp-rank-"))
    try:
        return solve(task, seed, max_time_sec, cells_dir=str(work / "cells"))
    finally:
        remove_dir(work)


def solve(task: dict[str, Any], seed: int, max_time_sec: float, **search: Any) -> dict[str, Any]:
    """Run the program the way the app does, wait for the end, and take its best layout measured in Factorio."""
    from bp_studio.exporter import export_blueprint_string
    from bp_studio.models import StudioConfig
    from bp_studio.oracle import reaches_rate
    from bp_studio.sessions import SESSION_MANAGER, SimRequest

    cfg = StudioConfig(**task)
    req = SimRequest(config=cfg, max_time_sec=max_time_sec, save_result=False, warm_start=False, seed=seed, **search)
    t0 = time.perf_counter()
    sim_id = SESSION_MANAGER.start_simulation(req)
    RUN["sim_id"] = sim_id
    while True:
        sim = SESSION_MANAGER.get_sim(sim_id)
        if sim is None or sim.status not in ("running", "verifying"):
            break
        if RUN.get("stop"):  # Stop in the Ranking tab
            SESSION_MANAGER.stop_sim(sim_id)
        time.sleep(0.5 if RUN.get("stop") else 2.0)
    if sim is None:  # the session was dropped while it ran
        return {"status": "gone", "error": "the search was removed before it ended", "seconds": round(time.perf_counter() - t0, 1), "log": [],
                "config": cfg.model_dump(mode="json")}
    with sim.lock:
        variants = list(sim.variants)
        status, error = sim.status, sim.error
        log = [str(line) for line in list(sim.event_log)[-40:]]
    measured = [v for v in variants if v.real_items_per_sec is not None]
    good = [v for v in measured if reaches_rate(v.real_items_per_sec or 0.0, cfg.target_items_per_sec, cfg.target_recipe)]
    top = min(good, key=lambda v: v.area, default=None) or max(measured, key=lambda v: v.real_items_per_sec or 0.0, default=None)
    top = top or min(variants, key=lambda v: v.area, default=None)  # not measured: shown, but it does not win
    out: dict[str, Any] = {"status": status, "error": error or "", "seconds": round(time.perf_counter() - t0, 1), "log": log,
                           "config": cfg.model_dump(mode="json")}
    if top is not None:
        out.update(
            area=top.area, width=top.tile_width, height=top.tile_height, real=top.real_items_per_sec or 0.0,
            measured=top.real_items_per_sec is not None,
            estimated=round(top.items_per_sec, 3), machines=sum(1 for e in top.entities if e.recipe and e.role == "primary"),
            power_mw=round(top.power_mw, 2), reached=bool(top in good),
            raw_inputs=sorted(top.raw_inputs_per_sec), bp=export_blueprint_string(top, cfg),
        )
    return out


def _write(path: Path, text: str) -> None:
    """Whole or not at all: a file cut off in the middle (the program stopped while it wrote) would lose every result in it."""
    part = path.with_suffix(path.suffix + ".part")
    part.write_text(text, encoding="utf-8")
    os.replace(part, path)


def version_file(version: str = __version__) -> Path:
    return FOLDER / "versions" / f"{version}.json"


def ours(products: list[str] | None = None, max_time_sec: float = 300.0) -> dict[str, Any]:
    """Solve every case with this version. Cases that were not asked for keep their earlier result."""
    people_list = load_people()
    path = version_file()
    run = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {"version": __version__, "cases": []}
    cases = {c["product"]: c for c in run.get("cases") or []}
    watched = progress.Run("ranking", f"Ranking {__version__}", [{"id": p, "name": p, "group": p, "guess": max_time_sec + 60} for p in products or PRODUCTS], version=__version__)
    for i, product in enumerate(products or PRODUCTS):
        person = best_person(product, people_list)
        watched.begin(product)
        if person is None:
            watched.end(product, "skipped")
            print(product, "no person's layout measured", flush=True)
            continue
        task = task_for(person)
        seed = 1_000 + PRODUCTS.index(product) if product in PRODUCTS else 2_000 + i
        result = solve_fresh(task, seed, max_time_sec)
        if RUN.get("stop"):  # a case cut short would look worse than it is: the earlier result stays
            break
        if result.get("status") == "stopped":  # another search started in the app and ended this one
            RUN["error"] = f"{product}: stopped by another search, so the ranking stopped too; the earlier result stays."
            print(product, "stopped by another search", flush=True)
            break
        watched.end(product, "passed" if result.get("reached") else "failed", error=result.get("error") or "", planned=task.get("target_items_per_sec"),
                    **{k: result.get(k) for k in ("area", "width", "height", "real", "unit", "bp")})
        cases[product] = {"product": product, "person": person["id"], "task": task, "seed": seed, **result}
        print(product, {k: result.get(k) for k in ("area", "real", "reached", "seconds")}, "person:",
              person["measured"]["area"], person["measured"]["rate"], flush=True)
        run.update(version=__version__, date=datetime.now(timezone.utc).strftime("%Y-%m-%d"),
                   machine=f"{platform.processor() or platform.machine()}, {os.cpu_count()} threads",
                   cases=[cases[p] for p in PRODUCTS if p in cases])
        path.parent.mkdir(parents=True, exist_ok=True)
        _write(path, json.dumps(run, ensure_ascii=False, indent=1))
    else:
        watched.finish()
    watched.finish("stopped")
    return run


def table() -> dict[str, Any]:
    """Everything the Ranking tab shows: people's layouts, and the results of every version."""
    people_list = load_people()
    versions = []
    for p in (FOLDER / "versions").glob("*.json"):
        versions.append(json.loads(p.read_text(encoding="utf-8")))
    # by the day of the run, then the number: the public numbering starts again at 1.0.0 after 4.14 (2026-12-20)
    versions.sort(key=lambda v: (str(v.get("date", "")), [int(x) if x.isdigit() else 0 for x in str(v.get("version", "")).split(".")]))
    return {"products": PRODUCTS, "people": people_list, "versions": versions, "current": __version__, "run": dict(RUN)}


KINDS = (
    ("beacon", ("beacon",)), ("belt", ("belt", "splitter", "loader")), ("inserter", ("inserter",)),
    ("pole", ("pole", "substation")), ("pipe", ("pipe", "pump")),
)


def plan(bp_string: str) -> dict[str, Any]:
    """A plain drawing of any blueprint, ours or a person's, drawn the same way so they can stand side by side."""
    from bp_studio.rivals import RENAMED, _size, bounds

    data = decode(bp_string)
    bp = data.get("blueprint") or next(b for _l, b in blueprints(data))
    old = int(bp.get("version") or 0) < (2 << 48)
    x0, y0, x1, y1 = bounds(bp)
    rects = []
    for e in bp.get("entities") or []:
        name = RENAMED.get(e["name"], e["name"]) if old else e["name"]
        d = int(e.get("direction") or 0) * (2 if old else 1)
        w, h = _size(name, d)
        kind = "machine" if e.get("recipe") else next((k for k, parts in KINDS if any(p in name for p in parts)), "other")
        if name == "display-panel":
            continue
        rect = {"x": round(e["position"]["x"] - w / 2 - x0, 2), "y": round(e["position"]["y"] - h / 2 - y0, 2), "w": w, "h": h, "k": kind}
        if e.get("recipe"):
            rect["r"] = e["recipe"]
        if kind in ("belt", "inserter"):
            rect["d"] = d // 4  # 0 north, 1 east, 2 south, 3 west
        rects.append(rect)
    return {"width": round(x1 - x0), "height": round(y1 - y0), "rects": rects}


def drop_person(person_id: str) -> None:
    save_people([p for p in load_people() if p["id"] != person_id])


RUN: dict[str, Any] = {"running": False, "product": "", "left": [], "error": "", "done": [], "stop": False, "sim_id": ""}


def start_run(products: list[str], max_time_sec: float = 300.0) -> dict[str, Any]:
    """Solve cases in the background, one after another, while the app keeps working."""
    import threading

    if RUN["running"]:
        raise RuntimeError("The ranking is already running.")
    RUN.update(running=True, product="", left=list(products), error="", done=[], stop=False, sim_id="")

    def work() -> None:
        try:
            for product in products:
                if RUN.get("stop") or RUN["error"]:
                    break
                RUN["product"] = product
                RUN["left"] = [p for p in RUN["left"] if p != product]
                ours([product], max_time_sec)
                RUN["done"].append(product)
        except Exception as exc:  # noqa: BLE001 - shown in the tab
            RUN["error"] = str(exc)
        finally:
            RUN.update(running=False, product="", left=[] if RUN.get("stop") else RUN["left"], sim_id="")

    threading.Thread(target=work, daemon=True, name="ranking").start()
    return dict(RUN)


def stop_run() -> dict[str, Any]:
    """Stop the run of the Ranking tab: the case in progress ends at once and keeps its earlier result."""
    if RUN["running"]:
        RUN["stop"] = True
    return dict(RUN)


# The limits of the app's "Longest" setting, with its default patience of 40 s: (name, seconds without progress, smallest progress in %, limit)
PATIENCE = (("1 min", 40.0, 2.0, 60.0), ("2 min", 40.0, 2.0, 120.0), ("5 min", 40.0, 2.0, 300.0))
CURVE = FOLDER / "time-quality.json"


def one(product: str, stagnation: float, improve: float, seconds: float) -> dict[str, Any]:
    """One case of the ranking with the given patience. Run in its own process, so that no cells are kept from the run before."""
    person = best_person(product, load_people())
    if person is None:
        return {"error": "no person"}
    seed = 1_000 + PRODUCTS.index(product)
    out = solve(task_for(person), seed, seconds, stagnation_window_sec=stagnation, min_improve_pct=improve)
    out.pop("bp", None)
    out["person_area"] = person["measured"]["area"]
    return out


def curve(products: list[str] | None = None, patience: tuple = PATIENCE, dump: str = "") -> dict[str, Any]:
    """Area against search time: every case with every patience, each run in a new process with an empty cell store
    and a frozen copy of the engine. Results are written after every run, so a long measurement can be cut short."""
    import shutil
    import subprocess
    import sys
    import tempfile

    from bp_studio.vlsi_bridge import RUST_BIN

    data = json.loads(CURVE.read_text(encoding="utf-8")) if CURVE.is_file() else {"runs": []}
    done = {(r["product"], r["patience"]) for r in data["runs"] if r.get("version") == __version__}
    work = Path(tempfile.mkdtemp(prefix="bp-curve-"))
    engine = work / "factorio-vlsi.exe"
    shutil.copy2(RUST_BIN, engine)
    try:
        for product in products or PRODUCTS:
            for name, stagnation, improve, seconds in patience:
                if (product, name) in done:
                    continue
                cells = work / f"cells-{len(data['runs'])}"
                env = {**os.environ, "BP_STUDIO_ENGINE": str(engine), "BP_STUDIO_CELLS": str(cells)}
                if dump and seconds == 300.0:  # the puzzle tasks of the usual limit, for measuring the engine on them later
                    env["BP_STUDIO_DUMP_PUZZLES"] = str(Path(dump) / product)
                code = (f"import json, sys; from bp_studio.ranking import one; "
                        f"print('RESULT' + json.dumps(one({product!r}, {stagnation}, {improve}, {seconds})))")
                run = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=seconds * 3 + 900)
                line = next((x for x in run.stdout.splitlines() if x.startswith("RESULT")), "")
                result = json.loads(line[6:]) if line else {"error": (run.stderr or run.stdout)[-600:]}
                data["runs"].append({"version": __version__, "product": product, "patience": name, "stagnation_sec": stagnation,
                                     "improve_pct": improve, "max_sec": seconds, **result})
                print(product, name, {k: result.get(k) for k in ("area", "reached", "seconds", "error")}, flush=True)
                CURVE.write_text(json.dumps(data, indent=1), encoding="utf-8")
                shutil.rmtree(cells, ignore_errors=True)
    finally:
        remove_dir(work)
    return data


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", choices=("people", "ours", "curve"))
    ap.add_argument("--only", nargs="*", help="only these products")
    ap.add_argument("--seconds", type=float, default=300.0, help="longest search per case")
    ap.add_argument("--limits", nargs="*", help="curve: only these of " + ", ".join(p[0] for p in PATIENCE))
    ap.add_argument("--dump", default="", help="curve: keep the puzzle tasks of the 5-minute runs in this folder")
    a = ap.parse_args()
    if a.what == "people":
        people(a.only)
    elif a.what == "curve":
        curve(a.only, tuple(p for p in PATIENCE if not a.limits or p[0] in a.limits), a.dump)
    else:
        ours(a.only, a.seconds)


if __name__ == "__main__":
    main()
