"""The solid fuel factory in the real game: how much leaves, and what its stock and its own power are worth.

run     Oil and water flow, and the boilers behind take exactly what they are planned to.
stock   They take nothing until the chests are full. Then the oil stops (with power of its own) or the power goes out
        (without), they take the planned amount again, and we count for how long it comes.
"""

from __future__ import annotations

from collections.abc import Callable
import json
import math
from pathlib import Path
import tempfile
import time
from typing import Any

from bp_studio import game_clock
from bp_studio.catalog import RESEARCH
from bp_studio.fuel_factory import FUEL, OIL, START_FUEL, FuelFactory, blueprint_of
from bp_studio.game_clock import run_game
from bp_studio.oracle import _settled, _to_lua_value, find_factorio_exe
from bp_studio.procs import remove_dir

ENOUGH = 0.97
WARM, RUN = 5 * 3600, 5 * 3600  # ticks

_CONTROL = """
local f = require("fuel_data")
local s = {failed = {}, ents = {}, supply = {}, debt = 0, taken = 0, chests = {}, wrong = 0}

script.on_init(function()
  local force = game.forces.player
  force.enable_all_recipes()
  force.inserter_stack_size_bonus, force.bulk_inserter_capacity_bonus = f.stack, f.bulk
  local surf = game.create_surface("fuel", {width = 2000, height = 2000, default_enable_all_autoplace_controls = false,
    autoplace_settings = {entity = {treat_missing_as_default = false}, decorative = {treat_missing_as_default = false}, tile = {treat_missing_as_default = false, settings = {["grass-1"] = {}}}},
    property_expression_names = {}, starting_area = 1})
  surf.peaceful_mode = true
  surf.request_to_generate_chunks({0, 0}, math.ceil(math.max(f.width, f.height) / 64) + 2)
  surf.force_generate_chunk_requests()
  local bag = game.create_inventory(1)
  bag.insert{name = "blueprint", count = 1}
  if bag[1].import_stack(f.blueprint) ~= 0 then s.failed[1] = "the string does not import cleanly" end
  local ghosts = bag[1].build_blueprint{surface = surf, force = force, position = {0, 0}, build_mode = defines.build_mode.normal, skip_fog_of_war = false}
  if #ghosts ~= f.count then s.failed[#s.failed + 1] = #ghosts .. " of " .. f.count .. " fit on the ground" end
  local ox, oy = 1e9, 1e9
  for _, ghost in ipairs(ghosts) do
    local name = ghost.ghost_name
    local _, ent = ghost.revive{raise_revive = false}
    if ent then
      s.ents[#s.ents + 1] = ent
      if ent.type == "electric-pole" then s.pole = s.pole or ent end
      if ent.type == "container" then s.chests[#s.chests + 1] = ent end
      if ent.type == "boiler" then ent.get_fuel_inventory().insert{name = "solid-fuel", count = f.start} end
      local w, h = ent.prototype.tile_width, ent.prototype.tile_height
      if ent.direction == 4 or ent.direction == 12 then w, h = h, w end
      ox, oy = math.min(ox, ent.position.x - w / 2), math.min(oy, ent.position.y - h / 2)
    else s.failed[#s.failed + 1] = name end
  end
  -- Modules come as requests: put them in
  for _, proxy in pairs(surf.find_entities_filtered{type = "item-request-proxy"}) do
    local target = proxy.proxy_target
    for _, item in pairs(proxy.item_requests) do target.get_module_inventory().insert{name = item.name, count = item.count} end
    proxy.destroy()
  end
  bag.destroy()
  for _, port in ipairs(f.ports) do
    local x, y = ox + port.x + 0.5, oy + port.y + 0.5
    if port.kind == "fluid" then
      local ip = surf.create_entity{name = "infinity-pipe", position = {x + port.dx, y + port.dy}, force = force}
      ip.set_infinity_pipe_filter{name = port.name, percentage = 1, mode = "at-least"}
      s.supply[port.name] = ip
    else s.out = surf.find_entities_filtered{position = {x, y}, type = "transport-belt"}[1] end
  end
  if not f.own then
    local out = surf.create_entity{name = "substation", position = {ox - 6, oy + 3}, force = force}
    out.get_wire_connector(defines.wire_connector_id.pole_copper, true).connect_to(s.pole.get_wire_connector(defines.wire_connector_id.pole_copper, true), false, defines.wire_origin.script)
    s.gen = surf.create_entity{name = "electric-energy-interface", position = {ox - 9, oy + 3}, force = force}
    s.gen.electric_buffer_size, s.gen.power_usage, s.gen.power_production, s.gen.energy = 1e10, 0, 1e9 / 60, 1e10
  end
end)

local function held()
  local n = 0
  for _, c in ipairs(s.chests) do n = n + c.get_item_count("solid-fuel") end
  return n
end

local function take()
  s.debt = math.min(s.debt + f.wanted / 60, 4)
  for lane = 1, 2 do
    local line = s.out.get_transport_line(lane)
    for _, item in pairs(line.get_contents()) do
      if item.name ~= "solid-fuel" then s.wrong = s.wrong + item.count end
      local n = math.min(item.count, math.floor(s.debt))
      if n > 0 then
        n = line.remove_item{name = item.name, count = n}
        s.debt, s.taken = s.debt - n, s.taken + n
      end
    end
  end
end

script.on_event(defines.events.on_tick, function(ev)
  local t = ev.tick
  local cut = f.warm + f.run + f.fill
  if t <= f.warm + f.run or t > cut then take() end
  if t == f.warm then s.taken = 0 end
  if t == f.warm + f.run then
    s.got = s.taken
    s.statuses, s.networks = {}, 0
    local seen = {}
    for _, e in ipairs(s.ents) do
      if e.type == "electric-pole" and not seen[e.electric_network_id] then seen[e.electric_network_id] = true; s.networks = s.networks + 1 end
      if e.type == "assembling-machine" or e.type == "beacon" or e.type == "generator" or e.type == "boiler" then
        for k, v in pairs(defines.entity_status) do if v == e.status then local key = e.name .. ": " .. k; s.statuses[key] = (s.statuses[key] or 0) + 1 end end
      end
    end
  end
  if t == cut then
    s.held = held()
    s.taken, s.debt = 0, 0
    if f.fill > 0 then
      if s.gen then s.gen.destroy() else
        s.supply["light-oil"].destroy()
        for _, e in ipairs(s.ents) do if e.type == "assembling-machine" then e.disabled_by_script = true end end
      end
    end
  end
  -- The stock is over when less than nine tenths of the wanted came in the last stretch (`window` ticks)
  if t > cut and (t - cut) %% f.window == 0 and not s.over then
    if s.taken < 0.9 * f.wanted * f.window / 60 then s.over = t - cut - f.window end
    s.taken = 0
  end
  if t == f.ticks or (t > cut and s.over) then
    if not s.done then
      s.done = true
      helpers.write_file("fuel_result.json", helpers.table_to_json({failed = s.failed, got = s.got, held = s.held or 0, lasted = (s.over or (f.ticks - cut)) / 60,
        left = held(), statuses = s.statuses, networks = s.networks, wrong = s.wrong}), false)
    end
  end
end)
"""


def measure_fuel(f: FuelFactory, stock: bool = True, timeout_sec: float = 900.0, stop: Callable[[], bool] | None = None) -> dict[str, Any]:
    """`stock`: also fill the chests and see how long they last (longer)."""
    t0 = time.perf_counter()
    exe = find_factorio_exe()
    if exe is None:
        return {"ok": False, "elapsed_sec": 0.0, "error": "Factorio.exe not found on this machine."}
    stock = stock and f.stock > 0
    spare = max(f.made, f.wanted)  # what goes into the chests while nobody takes any
    fill = math.ceil(f.stock / spare * 60 * 1.3) + 3600 if stock else 0
    ticks = WARM + RUN + fill + (math.ceil(f.stock / f.wanted * 60 * 1.5) + 1800 if stock else 5)
    research = RESEARCH["green" if "bulk-inserter" in f.counts else "early"]
    v = f.variant
    payload = {"width": v.tile_width, "height": v.tile_height, "ports": f.ports, "blueprint": blueprint_of(f), "count": len(v.entities), "wanted": f.wanted,
               "start": START_FUEL, "own": f.own_mw > 0, "warm": WARM, "run": RUN, "fill": fill, "window": max(600, math.ceil(30 / f.wanted) * 60), "ticks": ticks, "stack": research.stack, "bulk": research.bulk}
    sandbox = Path(tempfile.mkdtemp(prefix="bp_oracle_"))
    try:
        (sandbox / "mods").mkdir(parents=True)
        names = ("base", "elevated-rails", "quality", "space-age")
        (sandbox / "mods" / "mod-list.json").write_text(json.dumps({"mods": [{"name": n, "enabled": True} for n in names]}), encoding="utf-8")
        scenario = sandbox / "scenarios" / "bp_fuel"
        scenario.mkdir(parents=True)
        (scenario / "fuel_data.lua").write_text("return " + _to_lua_value(payload) + "\n", encoding="utf-8")
        (scenario / "control.lua").write_text(_CONTROL.replace("%%", "%") + game_clock.LUA, encoding="utf-8")
        ini = sandbox / "config.ini"
        ini.write_text(f"[path]\nread-data=__PATH__executable__\\..\\..\\data\nwrite-data={sandbox.as_posix()}\n", encoding="utf-8")
        out = sandbox / "script-output" / "fuel_result.json"
        cmd = [str(exe), "--config", str(ini), "--mod-directory", str(sandbox / "mods"), "--disable-audio", "--test-scenario", "bp_fuel", "--test-ticks", str(ticks + 5)]
        proc = run_game(cmd, sandbox, ticks, timeout_sec, lambda: (out.is_file() and _settled(out)) or bool(stop and stop()))
        if not out.is_file():
            tail = (proc.stdout or proc.stderr or "")[-1800:] if proc else "stopped"
            return {"ok": False, "elapsed_sec": round(time.perf_counter() - t0, 1), "error": tail}
        r = json.loads(out.read_text(encoding="utf-8"))
        real = r["got"] / (RUN / 60)
        problems = list(r["failed"] or [])
        if real < ENOUGH * f.wanted:
            problems.append(f"{FUEL}: {real:.3f} of {f.wanted:.3f} per second")
        if r["networks"] != 1:
            problems.append(f"{r['networks']} power networks")
        if r["wrong"]:
            problems.append("something else than solid fuel on the belt")
        if stock and r["lasted"] < 0.9 * f.stock / f.wanted:
            problems.append(f"the stock lasted {r['lasted'] / 60:.1f} of {f.stock_minutes:.1f} minutes")
        return {"ok": True, "elapsed_sec": round(time.perf_counter() - t0, 1), "planned": round(f.wanted, 3), "real": round(real, 3), "failed": problems, "passed": not problems,
                "stock": r["held"], "stock_minutes": round(r["lasted"] / 60, 1) if stock else None, "statuses": r["statuses"] or {}, "left": r["left"], "oil": OIL, "error": None}
    finally:
        remove_dir(sandbox)


def measure_block(b: Any, stop: Callable[[], bool] | None = None) -> dict[str, Any]:
    """A block of the first base that makes solid fuel from crude oil, in the shape of `base_test.measure_bases`."""
    r = measure_fuel(b.notes["plant"], stop=stop)
    if not r["ok"]:
        return {"ok": False, "elapsed_sec": r["elapsed_sec"], "results": [], "error": r["error"]}
    result = {"name": b.name, "rates": [{"name": FUEL, "planned": r["planned"], "real": r["real"]}], "failed": r["failed"], "statuses": r["statuses"], "passed": r["passed"]}
    return {"ok": True, "elapsed_sec": r["elapsed_sec"], "results": [result], "error": None}
