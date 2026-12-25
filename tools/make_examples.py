"""Makes examples/: one layout of each kind, every one run and measured in the real game.

    python tools/make_examples.py run <id> [...]   search and measure these examples (Factorio is needed)
    python tools/make_examples.py                  write examples/README.md, book.txt and <id>.txt from measured.json

What the game measured is kept in examples/measured.json, so the pages can be written again without the game.
Searches take at most a minute on 4 threads. With BP_EXAMPLE_SAVE=1 the layouts are also kept in the saves folder
(set BP_STUDIO_SAVES to a temporary one), to draw their pictures in the page.
"""
from __future__ import annotations

import base64
import json
import os
import sys
import time
import zlib
from datetime import date
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "examples"
MEASURED = OUT / "measured.json"
SECONDS, THREADS = 60, 4

BEACONS = {"module_preset": "max_prod_speed_beacons", "beacon_strategy": "auto", "belt_tier": "express-transport-belt", "inserter_tier": "bulk-inserter"}
PLAIN = {"module_preset": "none", "beacon_strategy": "none", "belt_tier": "fast-transport-belt", "inserter_tier": "fast-inserter"}
AM3 = {"assembling": "assembling-machine-3", "electronics": "assembling-machine-3", "metallurgy": "assembling-machine-3"}
AM2 = {"assembling": "assembling-machine-2", "electronics": "assembling-machine-2", "metallurgy": "assembling-machine-2"}


def _exact(recipe: str, rate: float, inputs: list[str], machines: dict[str, str], extra: dict[str, Any]) -> dict[str, Any]:
    return {"target_recipe": recipe, "target_items_per_sec": rate, "supply": {"planet_preset": "exact", "external_items": inputs},
            "machines": machines, **extra}


# id -> (title, kind, settings in words, what is searched). The order is the order of the page.
EXAMPLES: dict[str, tuple[str, str, str, Any]] = {
    "furnace-rows": ("Furnace rows: iron plates", "furnaces", "5 rows of stone furnaces, yellow belts, plain inserters, small poles. Ore comes into every row, coal once at the top.", None),
    "bioflux": ("Bioflux on Gleba", "search", "Biochambers, no modules, blue belts, bulk inserters.",
                _exact("bioflux", 10, ["yumako-mash", "jelly"], {}, {**PLAIN, "belt_tier": "express-transport-belt", "inserter_tier": "bulk-inserter"})),
    "foundries": ("Foundries on Vulcanus: low density structure", "search", "Foundries, modules and beacons, turbo belts, bulk inserters; lava, calcite, coal and acid from the planet.",
                  {"target_recipe": "low-density-structure", "target_items_per_sec": 5, "supply": {"planet_preset": "vulcanus_molten_bus", "external_items": []},
                   "machines": {"metallurgy": "foundry"}, **BEACONS, "belt_tier": "turbo-transport-belt"}),
    "mall": ("Mall: 25 buildings and parts", "mall", "One machine per product, chests with a slot limit, fed by a bus.",
             ["transport-belt", "underground-belt", "splitter", "inserter", "long-handed-inserter", "fast-inserter", "medium-electric-pole", "pipe",
              "pipe-to-ground", "assembling-machine-1", "assembling-machine-2", "stone-furnace", "electric-mining-drill", "offshore-pump", "boiler",
              "steam-engine", "lab", "stone-wall", "gun-turret", "firearm-magazine", "repair-pack", "radar", "small-lamp", "iron-chest", "steel-chest"]),
    "big-factory": ("Big factory: chemical science from plates", "search", "Assembling machine 2, no modules, red belts, fast inserters.",
                    _exact("chemical-science-pack", 2, ["iron-plate", "copper-plate", "plastic-bar", "sulfur"], AM2, PLAIN)),
    "kovarex": ("Kovarex enrichment that feeds itself", "search", "Centrifuges, no modules, red belts, fast inserters. Only uranium-238 comes in; uranium-235 goes round inside and "
                "only what is over leaves. **Put 80 uranium-235 into every centrifuge by hand once**, then it runs on its own.",
                {"target_recipe": "kovarex-enrichment-process", "target_items_per_sec": 0.1, **PLAIN}),
    "rocket-silo": ("Rocket silo with ready ingredients", "search", "One silo, modules and beacons, blue belts, bulk inserters. The rate is rocket parts; a rocket takes 50. "
                    "Nothing leaves by belt, and rockets have to be launched or the silo stops.",
                    _exact("rocket-part", 1, ["processing-unit", "low-density-structure", "rocket-fuel"], {}, BEACONS)),
    "rocket-from-plates": ("Rocket parts from plates", "search", "The silo and everything it needs in one factory: modules and beacons, blue belts, bulk inserters. "
                           "The rate is rocket parts; a rocket takes 50.", {"target_recipe": "rocket-part", "target_items_per_sec": 1, **BEACONS}),
    "own-before-after": ("Your own blueprint, before and after", "own", "", None),
    "green-circuits": ("Small one: green circuits", "search", "Assembling machine 2, no modules, red belts, fast inserters.",
                       _exact("electronic-circuit", 30, ["iron-plate", "copper-plate"], AM2, PLAIN)),
}
# The blueprint that gets more production: a layout of this program (the green circuits below), never anybody else's
OWN_PARTS = {"top_belt": "express-transport-belt", "top_arm": "bulk-inserter", "top_machine": "assembling-machine-3", "modules": 3}
OWN_SOURCE = OUT / "own-before.txt"

# Rows of furnaces measured by tools/smelting_check.py: the string of one row pasted 5 times, each copy under the one before
FURNACE_ROWS = 5
FURNACE_MEASURED = {"planned": 37.5, "real": 37.57, "after_fuel_cut": 37.47, "after_ore_cut": 37.40}


def decode(bp: str) -> dict:
    return json.loads(zlib.decompress(base64.b64decode(bp.strip()[1:])))


def encode(obj: dict) -> str:
    return "0" + base64.b64encode(zlib.compress(json.dumps(obj, separators=(",", ":")).encode(), 9)).decode()


def _keep(v: Any, config: dict[str, Any], name: str) -> None:
    if os.environ.get("BP_EXAMPLE_SAVE") != "1":
        return
    from bp_studio import saves

    saves.save(v, {"config": config}, [], name)


def _furnaces() -> dict[str, Any]:
    from bp_studio.exporter import export_blueprint_string
    from bp_studio.models import StudioConfig
    from bp_studio.smelting import full_row, stacked

    cfg = StudioConfig(target_recipe="iron-plate", target_items_per_sec=FURNACE_MEASURED["planned"], belt_tier="transport-belt", inserter_tier="inserter",
                       pole_type="small-electric-pole", module_preset="none", beacon_strategy="none")
    row = full_row("iron-plate", "stone-furnace", cfg)
    v = stacked(row, FURNACE_ROWS, cfg)
    v.real_items_per_sec = FURNACE_MEASURED["real"]
    _keep(v, cfg.model_dump(mode="json"), "furnace-rows")
    return {**FURNACE_MEASURED, "width": v.tile_width, "height": v.tile_height, "machines": row.furnaces * FURNACE_ROWS,
            "inputs": sorted(v.raw_inputs_per_sec), "bp": export_blueprint_string(v, cfg)}


def _search(ident: str, task: dict[str, Any]) -> dict[str, Any]:
    from bp_studio.exporter import export_blueprint_string
    from bp_studio.models import StudioConfig
    from bp_studio.oracle import reaches_rate
    from bp_studio.sessions import SESSION_MANAGER, SimRequest

    cfg = StudioConfig(**task, cpu_workers=THREADS)
    req = SimRequest(config=cfg, max_time_sec=SECONDS, save_result=False, warm_start=False, seed=1000)
    sim_id = SESSION_MANAGER.start_simulation(req)
    while (sim := SESSION_MANAGER.get_sim(sim_id)) and sim.status in ("running", "verifying"):
        time.sleep(2)
    assert sim is not None
    with sim.lock:
        variants, error = list(sim.variants), sim.error
    measured = [v for v in variants if v.real_items_per_sec is not None]
    good = [v for v in measured if reaches_rate(v.real_items_per_sec or 0.0, cfg.target_items_per_sec)]
    top = min(good, key=lambda v: v.area, default=None) or max(measured, key=lambda v: v.real_items_per_sec or 0.0, default=None)
    if top is None:
        raise RuntimeError(f"{ident}: nothing measured ({error})")
    _keep(top, req.config.model_dump(mode="json"), ident)
    return {"planned": cfg.target_items_per_sec, "estimated": round(top.items_per_sec, 3), "real": round(top.real_items_per_sec or 0.0, 3),
            "reached": top in good, "width": top.tile_width, "height": top.tile_height,
            "machines": sum(1 for e in top.entities if e.recipe and e.role == "primary"),
            "inputs": sorted(top.raw_inputs_per_sec), "bp": export_blueprint_string(top, cfg)}


def _mall(products: list[str]) -> dict[str, Any]:
    from bp_studio.mall import MallProduct, MallRequest, build, verify

    req = MallRequest(products=[MallProduct(recipe=n) for n in products], search_sec=SECONDS)
    built = build(req)
    if not built.get("ok"):
        raise RuntimeError(f"mall: {built.get('error')}")
    res = verify(built, req.fill_minutes)
    return {"planned": sum(1 for p in products if p not in built["problems"]), "real": res.get("full_count"), "asked": len(products),
            "all_full_min": res.get("all_full_min"), "plan_full_min": built.get("fill_minutes"), "problems": built["problems"],
            "error": res.get("error"), "width": built["width"], "height": built["height"], "machines": len(built["machines"]),
            "inputs": [], "bp": built["whole"], "book": built.get("book")}


def _own() -> dict[str, Any]:
    from bp_studio import own
    from bp_studio.own_job import OwnJob, OwnRequest

    text = OWN_SOURCE.read_text(encoding="utf-8").strip()
    job = OwnJob(OwnRequest(text=text, goal="faster", seconds=SECONDS, **OWN_PARTS), "example", lambda v, cfg: {"entities": []})
    job.run()
    if job.error or job.refused:
        raise RuntimeError(f"own: {job.error or job.refused}")
    before, after = job.before, job.after
    if not after or after.get("none"):
        raise RuntimeError("own: nothing better was found")
    o = own.read(text)
    return {"planned": after["rate"], "before_real": before["real"], "real": after["real"], "before_count": before["rate"],
            "width": after["width"], "height": after["height"], "machines": sum(1 for e in o.entities if e.recipe and e.role == "primary"),
            "changes": after.get("changes"), "power_before_mw": before.get("power_mw"), "power_mw": after.get("power_mw"),
            "game_error": after.get("game_error"), "inputs": [], "bp": after["blueprint"]}


def run(ids: list[str]) -> None:
    OUT.mkdir(exist_ok=True)
    for ident in ids:
        _, kind, _, what = EXAMPLES[ident]
        start = time.monotonic()
        got = _furnaces() if kind == "furnaces" else _search(ident, what) if kind == "search" else _mall(what) if kind == "mall" else _own()
        got["date"] = date.today().isoformat()
        data = json.loads(MEASURED.read_text(encoding="utf-8")) if MEASURED.is_file() else {}
        data[ident] = got
        MEASURED.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")
        print(ident, {k: v for k, v in got.items() if k not in ("bp", "book")}, f"{time.monotonic() - start:.0f} s", flush=True)


def _words(ident: str, c: dict[str, Any]) -> tuple[str, str, str]:
    """(plan, measured in Factorio, size) as the table says them."""
    size = f"{c['width']}×{c['height']} ({c['width'] * c['height']})"
    if ident == "mall":
        return f"{c['planned']} of {c['asked']} products", f"{c['real']} chests full" + (f" after {c['all_full_min']:g} min" if c.get("all_full_min") else ""), size
    if ident == "own-before-after":
        return f"{c['planned']:g}/s after", f"{c['before_real']:g}/s before, {c['real']:g}/s after", size
    return f"{c['planned']:g}/s", f"{c['real']:g}/s", size


def write() -> None:
    data = json.loads(MEASURED.read_text(encoding="utf-8"))
    have = [i for i in EXAMPLES if i in data]
    pages, rows, parts = [], [], []
    for n, ident in enumerate(have):
        title, _, settings, _ = EXAMPLES[ident]
        c = data[ident]
        plan, real, size = _words(ident, c)
        bp = decode(c["bp"])["blueprint"]
        bp["label"] = title
        bp["description"] = f"Blueprint Studio example. Plan: {plan}. Measured in Factorio: {real}."
        one = encode({"blueprint": bp})
        (OUT / f"{ident}.txt").write_text(one + "\n", encoding="utf-8")
        pages.append({"index": n, "blueprint": bp})
        rows.append(f"| {title} | {plan} | {real} | {size} | [{ident}.txt]({ident}.txt) |")
        more = ""
        if ident == "furnace-rows":
            more = ("\n\nMeasured as the string of one row pasted 5 times, each copy under the one before. "
                    f"{c['real']:g}/s from a cold start, {c['after_fuel_cut']:g}/s after the coal stopped for a while, {c['after_ore_cut']:g}/s after the ore stopped.")
        if ident == "own-before-after":
            settings = ("The small green circuits from the end of this page, pasted back as your own blueprint ([own-before.txt](own-before.txt)) and asked for more production: "
                        "blue belts, bulk inserters, assembling machine 3 and level 3 modules allowed. Everything stays in its place; "
                        f"it changed {' and '.join(str(x['count']) + ' ' + ('belt pieces' if x['kind'] == 'belt' else x['kind'] + 's') for x in c['changes'])}, "
                        f"and the power went from {c['power_before_mw']:g} to {c['power_mw']:g} MW.")
        picture = "".join(f"\n\n![{title}](../screenshots/{name})" for name in (
            [f"example-{ident}.jpg"] if ident != "own-before-after" else ["example-own-before.jpg", "example-own-after.jpg"])
            if (ROOT / "screenshots" / name).is_file())
        parts.append(f"## {title}\n\n{settings} Plan: {plan}. Measured in Factorio: {real}. Size: {size}.{more}{picture}\n\n"
                     f"Blueprint: [{ident}.txt]({ident}.txt)\n")
    version = pages[0]["blueprint"].get("version", 0)
    book = encode({"blueprint_book": {"item": "blueprint-book", "label": "Blueprint Studio examples", "blueprints": pages, "active_index": 0, "version": version}})
    (OUT / "book.txt").write_text(book + "\n", encoding="utf-8")
    readme = ("# Example blueprints\n\n"
              f"{len(have)} layouts made by Blueprint Studio. Each was built and run in Factorio 2.1 + Space Age; "
              "\"measured\" is what the game counted, not a plan.\n\n"
              "**All of them in one book:** open [book.txt](book.txt), copy all of its text, then in the game click **Import string** "
              "(next to the blueprint library button) and paste it. A single example works the same way.\n\n"
              "| Example | Plan | Measured in Factorio | Size in tiles | String |\n|---|---|---|---|---|\n" + "\n".join(rows) +
              "\n\n" + "\n".join(parts))
    (OUT / "README.md").write_text(readme, encoding="utf-8", newline="\n")
    print(f"{len(have)} examples, book {len(book)} chars")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "run":
        run(sys.argv[2:] or list(EXAMPLES))
    else:
        write()
