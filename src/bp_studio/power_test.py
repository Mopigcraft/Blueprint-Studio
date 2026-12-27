"""Power plants in the real game: a load takes exactly the planned power, and we count how much of it arrives.

The load and the starter are `electric-energy-interface`s. The game's own one only takes what is left over, like an
accumulator, so a tiny mod in the test's own mods folder adds one that takes power like any machine; nothing else is added.
"""

from __future__ import annotations

from collections.abc import Callable
import json
from pathlib import Path
import tempfile
import time
from typing import Any

from bp_studio.oracle import _settled, _to_lua_value, find_factorio_exe
from bp_studio.power_plants import PLANET_SUN, PowerPlant, blueprint_of
from bp_studio import game_clock
from bp_studio.game_clock import run_game
from bp_studio.procs import remove_dir

ENOUGH = 0.97  # of the plan has to arrive
# run-up and measured time in ticks, and for how long the starter gives power; solar: one day, then two whole ones, of its planet
TIMES = {"steam": (14_400, 7_200, 0), "nuclear": (36_000, 36_000, 1_800), "fusion": (60_000, 18_000, 3_600),
         "heating": (36_000, 18_000, 24_000), "lightning": (21_600, 108_000, 0)}  # fusion: longer than the first filling of coolant lasts, or a dead cooler would not show

_MOD_DATA = """
local load = table.deepcopy(data.raw["electric-energy-interface"]["electric-energy-interface"])
load.name = "bp-load"
load.minable = nil
load.energy_source = {type = "electric", usage_priority = "secondary-input", buffer_capacity = "10GJ"}
data:extend{load}
"""

_CONTROL = """
local plants = require("plants_data")
local WARM, MEASURE, KICK = %(warm)d, %(measure)d, %(kick)d
local state = {}
local GAP = 60

local function build(p, index)
  -- On Fulgora on the planet itself, for its lightning; elsewhere its properties are enough (light, length of the day)
  local real = p.planet == "fulgora"
  local surf = real and game.planets.fulgora.create_surface() or game.create_surface("plant" .. index, {width = 2000, height = 2000, default_enable_all_autoplace_controls = false,
    autoplace_settings = {entity = {treat_missing_as_default = false}, decorative = {treat_missing_as_default = false}, tile = {treat_missing_as_default = false, settings = {["grass-1"] = {}}}},
    property_expression_names = {}, starting_area = 1})
  if p.planet ~= "nauvis" and not real then
    for what, much in pairs(game.planets[p.planet].prototype.surface_properties) do surf.set_property(what, much) end
  end
  surf.solar_power_multiplier = 1
  surf.daytime = 0
  surf.wind_speed = 0
  surf.peaceful_mode = true
  local ox, oy = -math.floor(p.width / 2), -math.floor(p.height / 2)
  local tiles = {}
  -- A blueprint with a grid of its own lands up to one size away
  local wide, high = p.grid and p.width + 14 or 14, p.grid and p.height + 14 or 14
  for x = ox - wide, ox + p.width + wide do for y = oy - high, oy + p.height + high do tiles[#tiles + 1] = {name = "refined-concrete", position = {x, y}} end end
  surf.request_to_generate_chunks({0, 0}, math.ceil(math.max(p.width + 2 * wide, p.height + 2 * high) / 64) + 1)
  surf.force_generate_chunk_requests()
  surf.set_tiles(tiles)
  for _, e in pairs(surf.find_entities_filtered{type = {"tree", "simple-entity", "cliff", "resource", "unit", "unit-spawner"}}) do e.destroy() end
  if real then for _, e in pairs(surf.find_entities()) do if e.valid and e.type ~= "character" then e.destroy() end end end
  local s = {plant = p, surf = surf, failed = {}, ents = {}, belts = {}, mixed = {}, supply = {}}
  -- Exactly what a player pastes: the blueprint string, not our list
  local bag = game.create_inventory(1)
  bag.insert{name = "blueprint", count = 1}
  if bag[1].import_stack(p.blueprint) ~= 0 then s.failed[1] = "the string does not import cleanly" end
  local ghosts = bag[1].build_blueprint{surface = surf, force = "player", position = {0, 0}, build_mode = defines.build_mode.normal, skip_fog_of_war = false}
  if #ghosts ~= p.count then s.failed[#s.failed + 1] = #ghosts .. " of " .. p.count .. " fit on the ground" end
  ox, oy = 1e9, 1e9
  local pole
  for _, ghost in ipairs(ghosts) do
    local name = ghost.ghost_name
    local _, ent = ghost.revive{raise_revive = false}
    if ent then
      s.ents[#s.ents + 1] = ent
      if ent.type == "electric-pole" then pole = pole or ent end
      local w, h = ent.prototype.tile_width, ent.prototype.tile_height
      if ent.direction == 4 or ent.direction == 12 then w, h = h, w end
      ox, oy = math.min(ox, ent.position.x - w / 2), math.min(oy, ent.position.y - h / 2)
    else s.failed[#s.failed + 1] = name end
  end
  bag.destroy()
  for _, port in ipairs(p.ports) do
    local x, y = ox + port.x + 0.5, oy + port.y + 0.5
    if port.kind == "fluid" then
      if port.once then  -- poured in once: no more than the page says
        s.pour = {pipe = surf.find_entities_filtered{position = {x, y}, type = {"pipe", "pipe-to-ground"}}[1], name = port.name, left = port.once}
      else
        local ip = surf.create_entity{name = "infinity-pipe", position = {x + port.dx, y + port.dy}, force = "player"}
        ip.set_infinity_pipe_filter{name = port.name, percentage = 1, mode = "at-least"}
        if port.per_sec == 0 then s.supply[#s.supply + 1] = ip end
      end
    else
      local belt = surf.find_entities_filtered{position = {x, y}, type = "transport-belt"}[1]
      if port.mix then  -- each thing comes at its own rate; what finds no room on the belt waits and is counted
        for name, rate in pairs(port.mix) do s.mixed[#s.mixed + 1] = {belt = belt, name = name, rate = rate, due = 0, count = 0} end
      else s.belts[#s.belts + 1] = {belt = belt, way = port.way, name = port.name, count = 0} end
    end
  end
  s.pole = pole
  local px, py = pole.position.x, oy - 6
  -- A pole outside the plant, joined to it by wire, feeds the load and takes the starter's power
  local out = surf.create_entity{name = "substation", position = {ox - 8, oy - 8}, force = "player"}
  local a = out.get_wire_connector(defines.wire_connector_id.pole_copper, true)
  a.connect_to(pole.get_wire_connector(defines.wire_connector_id.pole_copper, true), false, defines.wire_origin.script)
  s.out = out
  s.load = surf.create_entity{name = "bp-load", position = {ox - 11, oy - 8}, force = "player"}
  s.load.power_production, s.load.power_usage = 0, 0
  s.load.destructible, out.destructible = false, false  -- they stand outside the plant, where nothing guards them from lightning
  s.load.electric_buffer_size = math.max(p.watts / 60, 1)
  if KICK > 0 then
    s.kick = surf.create_entity{name = "electric-energy-interface", position = {ox - 8, oy - 11}, force = "player"}
    s.kick.electric_buffer_size = 1e10
    s.kick.power_usage = 0
    s.kick.power_production = 1e9 / 60
    s.kick.energy = 0
  end
  return s
end

local function flow(s, name, input)
  local st = s.pole.electric_network_statistics
  return (input and st.get_input_count(name) or st.get_output_count(name))
end

script.on_init(function()
  game.forces.player.enable_all_recipes()
  for i, p in ipairs(plants) do state[i] = build(p, i) end
end)

local function report()
  local out = {}
  for i, s in ipairs(state) do
    local nets, seen, statuses, temps, dark = 0, {}, {}, {}, 0
    local lost, robots, robot_nets = 0, {}, 0
    for _, e in ipairs(s.ents) do
      if not e.valid then lost = lost + 1; goto next end
      if e.type == "roboport" and e.logistic_network and not robots[e.logistic_network.network_id] then robots[e.logistic_network.network_id] = true; robot_nets = robot_nets + 1 end
      if e.type == "electric-pole" and not seen[e.electric_network_id] then seen[e.electric_network_id] = true; nets = nets + 1 end
      if e.type ~= "pipe" and e.type ~= "heat-pipe" and e.type ~= "transport-belt" and e.type ~= "electric-pole" and e.type ~= "pipe-to-ground" and e.type ~= "underground-belt" and e.status then
        local key = e.name .. ": "
        for k, v in pairs(defines.entity_status) do if v == e.status then key = key .. k end end
        statuses[key] = (statuses[key] or 0) + 1
      end
      if e.temperature then
        local t = temps[e.name] or {1e9, -1e9}
        temps[e.name] = {math.min(t[1], e.temperature), math.max(t[2], e.temperature)}
      end
      ::next::
    end
    local fuel = {}
    for _, b in ipairs(s.belts) do fuel[b.way .. " " .. b.name] = (fuel[b.way .. " " .. b.name] or 0) + b.count end
    local waiting = 0
    for _, m in ipairs(s.mixed) do waiting = waiting + m.due end
    for _, b in ipairs(s.belts) do if b.way == "in" then fuel["bought"] = (fuel["bought"] or 0) + b.count - (b.before or 0) end end
    out[i] = {waiting = waiting, failed = s.failed, networks = nets, statuses = statuses, temperatures = temps, items = fuel, worst = s.worst, lost = lost, robot_networks = robot_nets,
      joules_in = flow(s, "bp-load", true) - s.start_in, joules_out = flow(s, "bp-load", false) - s.start_out, seconds = MEASURE / 60}
  end
  helpers.write_file("power_result.json", helpers.table_to_json(out), false)
end

script.on_event(defines.events.on_tick, function(ev)
  local t = ev.tick
  -- Every tick: with pauses a fast belt would get gaps, and the plant would look too weak
  for _, s in ipairs(state) do
    if s.pour and s.pour.left > 0 then s.pour.left = s.pour.left - s.pour.pipe.insert_fluid{name = s.pour.name, amount = s.pour.left} end
    for _, m in ipairs(s.mixed) do
      m.due = m.due + m.rate / 60
      for lane = 1, 2 do
        if m.due >= 1 and m.belt.get_transport_line(lane).insert_at_back{name = m.name, count = 1} then m.due, m.count = m.due - 1, m.count + 1 end
      end
    end
    for _, b in ipairs(s.belts) do
      for lane = 1, 2 do
        local line = b.belt.get_transport_line(lane)
        if b.way == "in" then
          if line.insert_at_back{name = b.name, count = 1} then b.count = b.count + 1 end
        elseif t %% 4 == 0 then
          for _, item in pairs(line.get_contents()) do b.count = b.count + line.remove_item{name = item.name, count = item.count} end
        end
      end
    end
  end
  if t == math.max(60, KICK) then
    for _, s in ipairs(state) do
      s.load.power_usage = s.plant.watts / 60
      if s.kick then s.kick.destroy() end
      for _, ip in ipairs(s.supply) do ip.destroy() end
    end
  end
  if t == WARM then for _, s in ipairs(state) do s.start_in, s.start_out, s.worst = flow(s, "bp-load", true), flow(s, "bp-load", false), 1
    for _, b in ipairs(s.belts) do b.before = b.count end end end
  if t > WARM and t %% 30 == 0 then
    for _, s in ipairs(state) do s.worst = math.min(s.worst, s.load.energy / s.load.electric_buffer_size) end
  end
  if t == WARM + MEASURE then report() end
end)
"""


def measure_plants(
    plants: list[PowerPlant], times: tuple[int, int, int] | None = None, timeout_sec: float = 900.0, stop: Callable[[], bool] | None = None
) -> dict[str, Any]:
    """All plants must be of one kind, and solar ones on one planet (they share the run-up). `results`: megawatts that arrived and what went wrong, per plant."""
    t0 = time.perf_counter()
    exe = find_factorio_exe()
    if exe is None:
        return {"ok": False, "elapsed_sec": 0.0, "results": [], "error": "Factorio.exe not found on this machine."}
    if plants[0].kind == "lightning":  # one tile and how often it is pasted: the game gets all of them
        from bp_studio import lightning

        plants = [lightning.field(p) if p.copies > 1 else p for p in plants]
    if plants[0].planet == "fulgora" and len(plants) > 1:  # there is one Fulgora in a game: one after another
        runs = [measure_plants([p], times, timeout_sec, stop) for p in plants]
        return {"ok": all(r["ok"] for r in runs), "elapsed_sec": round(sum(r["elapsed_sec"] for r in runs), 1),
                "results": [x for r in runs for x in r["results"]], "error": next((r["error"] for r in runs if not r["ok"]), None)}
    if times is None and plants[0].kind == "solar":
        day = round(60 * PLANET_SUN[plants[0].planet][1])
        times = (day, 2 * day, 0)
    warm, measure, kick = times or TIMES[plants[0].kind]
    if times is None and plants[0].kind == "steam":
        from bp_studio.power_plants import fill_seconds

        warm += int(max(map(fill_seconds, plants)) * 60 * 1.2)
    if times is None and (slow := max((getattr(p, "warm_minutes", 0.0) for p in plants if getattr(p, "surplus", None)), default=0.0)):
        kick = int(slow * 1.35 * 3600) + 3600  # a small surplus heats a plant for half an hour
        warm = kick + 3600
    if times is None and kick:  # the starter has to last until the first fuel has come along the whole belt (1.875 tiles per second)
        late = max(0, int(max(p.variant.tile_width for p in plants) / 1.875 * 60 * 1.2) - kick)
        warm, kick = warm + late, kick + late
    payload = [
        {
            "width": p.variant.tile_width, "height": p.variant.tile_height, "watts": p.planned_mw * 1e6,
            "ports": [{**q, "once": p.first_start[q["name"]]} if q["kind"] == "fluid" and q["name"] in p.first_start else q for q in p.ports],
            "blueprint": blueprint_of(p), "count": len(p.variant.entities), "planet": p.planet, "grid": bool(p.block),
        }
        for p in plants
    ]
    sandbox = Path(tempfile.mkdtemp(prefix="bp_oracle_"))
    try:
        mod = sandbox / "mods" / "bp-load"
        mod.mkdir(parents=True)
        names = ("base", "elevated-rails", "quality", "space-age", "bp-load")
        (sandbox / "mods" / "mod-list.json").write_text(json.dumps({"mods": [{"name": n, "enabled": True} for n in names]}), encoding="utf-8")
        info = {"name": "bp-load", "version": "1.0.0", "title": "load", "author": "bp-studio", "factorio_version": "2.1", "dependencies": ["base", "space-age"]}
        (mod / "info.json").write_text(json.dumps(info), encoding="utf-8")
        (mod / "data.lua").write_text(_MOD_DATA, encoding="utf-8")
        scenario = sandbox / "scenarios" / "bp_power"
        scenario.mkdir(parents=True)
        (scenario / "plants_data.lua").write_text("return " + _to_lua_value(payload) + "\n", encoding="utf-8")
        (scenario / "control.lua").write_text(_CONTROL % {"warm": warm, "measure": measure, "kick": kick} + game_clock.LUA, encoding="utf-8")
        ini = sandbox / "config.ini"
        ini.write_text(f"[path]\nread-data=__PATH__executable__\\..\\..\\data\nwrite-data={sandbox.as_posix()}\n", encoding="utf-8")
        out = sandbox / "script-output" / "power_result.json"
        cmd = [str(exe), "--config", str(ini), "--mod-directory", str(sandbox / "mods"), "--disable-audio", "--test-scenario", "bp_power",
               "--test-ticks", str(warm + measure + 5)]
        proc = run_game(cmd, sandbox, warm + measure, timeout_sec, lambda: (out.is_file() and _settled(out)) or bool(stop and stop()))
        if not out.is_file():
            tail = (proc.stdout or proc.stderr or "")[-1800:] if proc else "stopped"
            return {"ok": False, "elapsed_sec": round(time.perf_counter() - t0, 1), "results": [], "error": tail}
        results = []
        for p, r in zip(plants, json.loads(out.read_text(encoding="utf-8")), strict=True):
            real = max(r["joules_in"], r["joules_out"]) / r["seconds"] / 1e6
            failed = r["failed"] or []
            results.append({
                "kind": p.kind, "planned_mw": p.planned_mw, "real_mw": round(real, 3), "share": round(real / p.planned_mw, 4),
                "worst_moment": round(r["worst"], 3), "failed": list(failed), "networks": r["networks"],
                "lost": r["lost"], "robot_networks": r["robot_networks"], "statuses": r["statuses"] or {},
                "waiting": round(r.get("waiting") or 0.0, 1), "temperatures": r["temperatures"] or {}, "items": r["items"] or {},
                "passed": real >= ENOUGH * p.planned_mw and not failed and r["networks"] == 1 and not r["lost"] and (r.get("waiting") or 0) <= 10 and (not p.block or r["robot_networks"] == 1),
            })
        return {"ok": True, "elapsed_sec": round(time.perf_counter() - t0, 1), "results": results, "error": None}
    finally:
        remove_dir(sandbox)
