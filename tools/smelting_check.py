"""Rows of furnaces in the real game, the way a player builds them: the blueprint text of ONE row, pasted several times,
each copy right under the one before. Everything starts empty. Then the fuel stops for a while, later the ore. What is
left of the fuel is taken from belts and furnaces at once: to burn it up would take ten minutes and end in the same state.

    PYTHONPATH=src python tools/smelting_check.py [recipe] [furnace] [--rows 1 2 5] [--belt transport-belt] [--arm inserter] [--pole small-electric-pole]

Nothing is joined for the copies: when their poles do not find each other, or the fuel belt does not meet, it shows.
"""
from __future__ import annotations

import argparse
import json
import shutil
import tempfile
from pathlib import Path
from typing import Any

from bp_studio.catalog import research_of
from bp_studio.exporter import export_blueprint_string
from bp_studio.models import StudioConfig
from bp_studio.oracle import _to_lua_value, find_factorio_exe
from bp_studio.procs import GAMES, remove_dir, run_stoppable
from bp_studio.smelting import FUEL_X, full_row, stacked

MINUTE = 3_600
# name -> (ends at, what is cut off meanwhile); the last WINDOW ticks of each are measured
PHASES = [("cold start", 7 * MINUTE, ""), ("no fuel", 11 * MINUTE, "fuel"), ("fuel is back", 18 * MINUTE, ""),
          ("no ore", 21 * MINUTE, "ore"), ("ore is back", 25 * MINUTE, "")]
WINDOW = MINUTE

LUA = """
local D = require("data")
local function boxes(list)
  local x, y = math.huge, math.huge
  for _, e in ipairs(list) do x = math.min(x, e.bounding_box.left_top.x); y = math.min(y, e.bounding_box.left_top.y) end
  return math.floor(x), math.floor(y)
end
script.on_init(function()
  storage.t = {}
  local force = game.forces.player
  force.enable_all_recipes()
  force.inserter_stack_size_bonus, force.bulk_inserter_capacity_bonus, force.belt_stack_size_bonus = D.stack, D.bulk, D.belt_stack
  for i, n in ipairs(D.rows) do
    local s = game.create_surface("t" .. i, {width = 600, height = 400, default_enable_all_autoplace_controls = false})
    s.always_day = true
    s.request_to_generate_chunks({0, 0}, 8); s.force_generate_chunk_requests()
    local tiles = {}
    for x = -20, D.width + 20 do for y = -20, n * D.height + 20 do tiles[#tiles + 1] = {name = "lab-dark-1", position = {x, y}} end end
    s.set_tiles(tiles)
    local st = {name = n, surface = s.name, ore = {}, fuel = {}, sinks = {}, furnaces = {}, wrong = {}, built = {}, rates = {}, failed = 0}
    local x0, y0
    for k = 0, n - 1 do
      local inv = game.create_inventory(1)
      inv[1].import_stack(D.bp)
      local ghosts = inv[1].build_blueprint{surface = s, force = force, position = {40, 40 + k * D.height}, build_mode = defines.build_mode.forced}
      inv.destroy()
      local gx, gy = boxes(ghosts)
      if k == 0 then x0, y0 = gx, gy end
      st.built[#st.built + 1] = {gx - x0, gy - y0, #ghosts}
      for _, g in ipairs(ghosts) do
        if g.valid then local _, e = g.revive() if not e then st.failed = st.failed + 1 end end
      end
    end
    local function put(t) t.force = force; local e = s.create_entity(t); if not e then st.failed = st.failed + 1 end; return e end
    local function chest(list, x, y, item)
      local c = put{name = "infinity-chest", position = {x, y}}
      c.set_infinity_container_filter(1, {name = item, count = 200, mode = "at-least"})
      list[#list + 1] = c
    end
    if D.fuel ~= "" then
    chest(st.fuel, x0 + D.fuel_x + 0.5, y0 - 2.5, D.fuel)
    put{name = D.loader, position = {x0 + D.fuel_x + 0.5, y0 - 1}, direction = defines.direction.south, type = "output"}
    end
    for k = 0, n - 1 do
      local y = y0 + k * D.height + 4.5
      local out = y0 + k * D.height + D.height / 2 + 0.5
      chest(st.ore, x0 - 2.5, y, D.ore)
      put{name = D.loader, position = {x0 - 1, y}, direction = defines.direction.east, type = "output"}
      put{name = D.loader, position = {x0 + D.width + 1, out}, direction = defines.direction.east, type = "input"}
      st.sinks[#st.sinks + 1] = put{name = "steel-chest", position = {x0 + D.width + 2.5, out}}
    end
    -- power for ONE pole of the first copy: the others have it only when the copies are joined
    local poles = s.find_entities_filtered{type = "electric-pole"}
    put{name = "electric-energy-interface", position = {x0 - 8, y0 - 6}}
    local src = put{name = "medium-electric-pole", position = {x0 - 10.5, y0 - 6.5}}
    local grids, first = {}, nil
    for _, p in ipairs(poles) do
      grids[p.electric_network_id] = true
      if not first or p.position.y < first.position.y then first = p end
    end
    st.grids = table_size(grids)
    local w = defines.wire_connector_id.pole_copper
    src.get_wire_connector(w, true).connect_to(first.get_wire_connector(w, true), false)
    st.furnaces = s.find_entities_filtered{type = "furnace"}
    storage.t[i] = st
  end
end)
local function supply(list, item, on)
  for _, c in ipairs(list) do
    c.set_infinity_container_filter(1, on and {name = item, count = 200, mode = "at-least"} or nil)
    if not on then c.get_inventory(defines.inventory.chest).clear() end
  end
end
script.on_event(defines.events.on_tick, function(ev)
  local t = ev.tick
  for p, phase in ipairs(D.phases) do
    local from = p == 1 and 0 or D.phases[p - 1].till
    for _, st in ipairs(storage.t) do
      if t == from and p > 1 then
        supply(st.fuel, D.fuel, phase.cut ~= "fuel"); supply(st.ore, D.ore, phase.cut ~= "ore")
        if phase.cut == "fuel" then
          local s = game.surfaces[st.surface]
          for _, f in ipairs(st.furnaces) do f.get_fuel_inventory().clear(); f.burner.remaining_burning_fuel = 0 end
          for _, b in ipairs(s.find_entities_filtered{type = {"transport-belt", "underground-belt", "splitter", "loader"}}) do b.remove_item{name = D.fuel, count = 1000} end
        end
      end
      if t == phase.till - D.window then st.rows = {} for k = 1, st.name do st.rows[k] = 0 end end
      if t == phase.till then
        local r = {phase = phase.name, rows = st.rows, working = 0}
        for _, f in ipairs(st.furnaces) do if f.status == defines.entity_status.working then r.working = r.working + 1 end end
        st.rates[#st.rates + 1] = r
        st.rows = nil  -- nothing outside the window counts
      end
    end
  end
  if t % 30 == 0 then
    for _, st in ipairs(storage.t) do
      for k, c in ipairs(st.sinks) do
        local inv = c.get_inventory(defines.inventory.chest)
        for _, s in pairs(inv.get_contents()) do
          if s.name == D.product then if st.rows then st.rows[k] = st.rows[k] + s.count end
          else st.wrong[s.name] = (st.wrong[s.name] or 0) + s.count end
        end
        inv.clear()
      end
    end
  end
  if t == D.phases[#D.phases].till + 1 then
    local out = {}
    for _, st in ipairs(storage.t) do
      out[#out + 1] = {rows = st.name, built = st.built, failed = st.failed, grids = st.grids, furnaces = #st.furnaces, wrong = st.wrong, phases = st.rates}
    end
    helpers.write_file("smelting.json", helpers.table_to_json(out), false)
  end
end)
"""


def check(recipe: str, furnace: str, cfg: StudioConfig, rows: list[int], fuel: str = "coal") -> dict[str, Any]:
    row = full_row(recipe, furnace, cfg, fuel)
    v = stacked(row, 1, cfg)
    r = research_of(cfg)
    phases = PHASES if row.fuel else [PHASES[0], *((n, t - PHASES[2][1] + PHASES[0][1], c) for n, t, c in PHASES[3:])]
    loader = {"transport-belt": "loader", "fast-transport-belt": "fast-loader", "express-transport-belt": "express-loader"}.get(cfg.belt_tier, "turbo-loader")
    data = {
        "bp": export_blueprint_string(v, cfg), "rows": rows, "width": v.tile_width, "height": row.height, "fuel_x": FUEL_X, "fuel": row.fuel,
        "ore": row.recipe.ingredients[0][0], "product": row.recipe.results[0][0], "loader": loader, "stack": r.stack, "bulk": r.bulk, "belt_stack": r.belt_stack,
        "window": WINDOW, "phases": [{"name": n, "till": t, "cut": c} for n, t, c in phases],
    }
    # without fuel only the ore can stop: the same steps, without the two about fuel
    exe = find_factorio_exe()
    if exe is None:
        raise RuntimeError("Factorio is not installed")
    box = Path(tempfile.mkdtemp(prefix="bp_smelt_"))
    try:
        (box / "mods").mkdir()
        (box / "mods" / "mod-list.json").write_text(json.dumps({"mods": [{"name": n, "enabled": True} for n in ("base", "elevated-rails", "quality", "space-age")]}), encoding="utf-8")
        scen = box / "scenarios" / "smelt"
        scen.mkdir(parents=True)
        (scen / "data.lua").write_text("return " + _to_lua_value(data) + "\n", encoding="utf-8")
        (scen / "control.lua").write_text(LUA, encoding="utf-8")
        ini = box / "config.ini"
        ini.write_text(f"[path]\nread-data=__PATH__executable__\\..\\..\\data\nwrite-data={str(box).replace(chr(92), '/')}\n", encoding="utf-8")
        proc = run_stoppable([str(exe), "--config", str(ini), "--mod-directory", str(box / "mods"), "--disable-audio", "--test-scenario", "smelt",
                              "--test-ticks", str(phases[-1][1] + 10)], 900.0, None, limit=GAMES)
        got = box / "script-output" / "smelting.json"
        if not got.is_file():
            raise RuntimeError(((proc.stdout or "") + (proc.stderr or ""))[-3000:] if proc else "stopped")
        results = json.loads(got.read_text(encoding="utf-8"))
    finally:
        remove_dir(box)
    seconds = WINDOW / 60
    for one in results:
        for p in one["phases"]:
            p["rows"] = [round(n / seconds, 3) for n in p["rows"]]
            p["rate"] = round(sum(p["rows"]), 3)
        one["plan"] = round(row.per_sec * one["rows"], 3)
    return {"recipe": recipe, "furnace": furnace, "per_row": row.furnaces, "size": [v.tile_width, row.height], "results": results}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("recipe", nargs="?", default="iron-plate")
    ap.add_argument("furnace", nargs="?", default="stone-furnace")
    ap.add_argument("--rows", type=int, nargs="*", default=[1, 2, 5])
    ap.add_argument("--belt", default="transport-belt")
    ap.add_argument("--arm", default="inserter")
    ap.add_argument("--pole", default="small-electric-pole")
    a = ap.parse_args()
    cfg = StudioConfig(target_recipe=a.recipe, belt_tier=a.belt, inserter_tier=a.arm, pole_type=a.pole, module_preset="none", beacon_strategy="none")
    out = check(a.recipe, a.furnace, cfg, a.rows)
    print(f"{out['recipe']} in {out['furnace']}: {out['per_row']} furnaces a row, {out['size'][0]}x{out['size'][1]}")
    for r in out["results"]:
        print(f"-- {r['rows']} rows, plan {r['plan']}/s; furnaces {r['furnaces']}, not built {r['failed']}, power grids {r['grids']}, wrong things out: {r['wrong'] or 'none'}, copies at {r['built']}")
        for p in r["phases"]:
            print(f"   {p['phase']:13} {p['rate']:7}/s  {p['working']} working  by row {p['rows']}")


if __name__ == "__main__":
    main()
