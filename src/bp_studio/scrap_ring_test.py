"""The whole factory of a scrap order in Factorio, from its blueprint string.

The test adds only what a player brings: scrap on the belt at the left, heavy oil in its pipe, logistic robots in the
roboports and power from outside. It takes the product from the end of its belt. The storms of Fulgora strike.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import json
from pathlib import Path
import tempfile
import time
from typing import Any

from bp_studio import game_clock
from bp_studio.catalog import research_of
from bp_studio.exporter import export_blueprint_string
from bp_studio.game_clock import run_game
from bp_studio.models import StudioConfig
from bp_studio.oracle import _settled, _to_lua_value, find_factorio_exe
from bp_studio.procs import remove_dir
from bp_studio.scrap_ring import Factory

MINUTE = 3600

_CONTROL = """
local data_ = require("base_data")
local D, phases = data_.base, data_.phases
local s = {failed = {}, ents = {}, requesters = {}, chests = {}, roboports = {}, results = {}, phase = 1, at = 0,
  damaged = {}, died = {}}

local function at(tile, types)
  local e = s.surf.find_entities_filtered{position = {tile[1] + 0.5, tile[2] + 0.5}, type = types}[1]
  if not e then s.failed[#s.failed + 1] = "nothing at " .. tile[1] .. ", " .. tile[2] end
  return e
end

script.on_init(function()
  local force = game.forces.player
  force.enable_all_recipes()
  force.inserter_stack_size_bonus = D.stack
  force.bulk_inserter_capacity_bonus = D.bulk
  force.belt_stack_size_bonus = D.belt_stack - 1
  local surf = game.planets.fulgora.create_surface()
  s.surf = surf
  surf.request_to_generate_chunks({D.width / 2, D.height / 2}, math.ceil(math.max(D.width, D.height) / 64) + 2)
  surf.force_generate_chunk_requests()
  local tiles = {}
  for x = -40, D.width + 40 do for y = -40, D.height + 40 do tiles[#tiles + 1] = {name = "refined-concrete", position = {x, y}} end end
  surf.set_tiles(tiles)
  for _, e in pairs(surf.find_entities()) do if e.valid and e.type ~= "character" then e.destroy() end end
  surf.peaceful_mode = true
  local bag = game.create_inventory(1)
  bag.insert{name = "blueprint", count = 1}
  if bag[1].import_stack(D.blueprint) ~= 0 then s.failed[#s.failed + 1] = "the string does not import cleanly" end
  local ghosts = bag[1].build_blueprint{surface = surf, force = force, position = D.middle, build_mode = defines.build_mode.forced, skip_fog_of_war = false}
  if #ghosts ~= D.count then s.failed[#s.failed + 1] = #ghosts .. " of " .. D.count .. " fit" end
  local ox, oy = 1e9, 1e9
  local poles = {}
  for _, ghost in ipairs(ghosts) do
    local _, e = ghost.revive{raise_revive = false}
    if e then
      s.ents[#s.ents + 1] = e
      local w, h = e.prototype.tile_width, e.prototype.tile_height
      if e.direction == 4 or e.direction == 12 then w, h = h, w end
      ox, oy = math.min(ox, e.position.x - w / 2), math.min(oy, e.position.y - h / 2)
      if e.type == "electric-pole" then poles[#poles + 1] = e end
      if e.name == "requester-chest" then s.requesters[#s.requesters + 1] = {ent = e, empty = 0} end
      if e.name == "passive-provider-chest" then s.chests[#s.chests + 1] = e end
      if e.name == "roboport" then s.roboports[#s.roboports + 1] = e end
    else s.failed[#s.failed + 1] = "did not revive" end
  end
  bag.destroy()
  for _, p in ipairs(surf.find_entities_filtered{type = "item-request-proxy"}) do  -- modules, as construction robots would bring them
    local target = p.proxy_target
    if target and target.valid then
      for _, plan in ipairs(p.insert_plan or {}) do
        for _, place in ipairs((plan.items or {}).in_inventory or {}) do
          local slot = target.get_inventory(place.inventory)
          if slot and slot[place.stack + 1] then
            slot[place.stack + 1].set_stack{name = plan.id.name, quality = plan.id.quality or "normal", count = place.count or 1}
          end
        end
      end
    end
    p.destroy()
  end
  if math.abs(ox) > 0.01 or math.abs(oy) > 0.01 then s.failed[#s.failed + 1] = "pasted " .. ox .. ", " .. oy .. " off" end
  local networks = {}  -- as the blueprint leaves them, before the outside power
  for _, p in ipairs(poles) do networks[p.electric_network_id or 0] = true end
  s.networks = table_size(networks)
  local mine = surf.create_entity{name = "substation", position = {-20, 10}, force = force}
  local source = surf.create_entity{name = "electric-energy-interface", position = {-23, 10}, force = force}
  source.power_production, source.electric_buffer_size = 1e8, 1e10
  mine.destructible, source.destructible = false, false
  mine.get_wire_connector(defines.wire_connector_id.pole_copper, true).connect_to(poles[1].get_wire_connector(defines.wire_connector_id.pole_copper, true), false)
  s.pole = poles[1]
  local each = math.ceil(D.robots / #s.roboports)
  local put = 0
  for _, port in ipairs(s.roboports) do
    local n = math.min(each, D.robots - put)
    if n > 0 then put = put + port.get_inventory(defines.inventory.roboport_robot).insert{name = "logistic-robot", count = n} end
  end
  if put ~= D.robots then s.failed[#s.failed + 1] = "robots: " .. put .. " of " .. D.robots .. " fit" end
  s.scrap, s.debt = {}, {}
  for i, tile in ipairs(D.scrap) do s.scrap[i], s.debt[i] = at(tile, {"transport-belt"}), 0 end
  s.oil = D.oil and at(D.oil, {"pipe", "pipe-to-ground"})
  s.product = at(D.product, {"transport-belt", "underground-belt"})
  s.counter = s.surf.find_entities_filtered{name = "arithmetic-combinator"}[1]
  script.on_event(defines.events.on_entity_damaged, function(ev)
    if ev.entity.type ~= "character" then s.damaged[ev.entity.name] = (s.damaged[ev.entity.name] or 0) + 1 end
  end)
  script.on_event(defines.events.on_entity_died, function(ev)
    if ev.entity.type ~= "character" then s.died[ev.entity.name] = (s.died[ev.entity.name] or 0) + 1 end
  end)
end)

script.on_load(function() end)

local function used()
  local total = 0
  for name, v in pairs(s.pole.electric_network_statistics.input_counts) do total = total + v end
  return total
end

local function consumed()
  return game.forces.player.get_item_production_statistics(s.surf).get_output_count("scrap")
end

local function new_minute()
  s.minute = {product = 0, loop = 0, charging = 0, waiting = 0, busy = 0, empty = 0}
  s.used_at, s.scrap_at = used(), consumed()
end

local function sample()
  local m = s.minute
  local loop = s.counter.get_signal({type = "virtual", name = "signal-S"}, defines.wire_connector_id.combinator_output_red)
  m.loop = math.max(m.loop, loop)
  local network = s.surf.find_logistic_network_by_position(s.roboports[1].position, game.forces.player)
  if network then
    m.busy = math.max(m.busy, network.all_logistic_robots - network.available_logistic_robots)
  end
  local charging, waiting = 0, 0
  for _, port in ipairs(s.roboports) do
    local cell = port.logistic_cell
    charging, waiting = charging + cell.charging_robot_count, waiting + cell.to_charge_robot_count
  end
  m.charging, m.waiting = math.max(m.charging, charging), math.max(m.waiting, waiting)
  for _, r in ipairs(s.requesters) do
    if r.ent.valid and r.ent.get_inventory(defines.inventory.chest).is_empty() then m.empty = m.empty + 1 end
  end
end

local function close(phase)
  local chests, statuses, asked = {}, {}, {}
  for _, c in ipairs(s.chests) do
    if c.valid then
      for _, item in pairs(c.get_inventory(defines.inventory.chest).get_contents()) do
        chests[item.name] = (chests[item.name] or 0) + item.count
      end
    end
  end
  for _, r in ipairs(s.requesters) do
    for _, item in pairs(r.ent.get_inventory(defines.inventory.chest).get_contents()) do asked[item.name] = item.count end
  end
  local lost = 0
  for _, e in ipairs(s.ents) do
    if not e.valid then lost = lost + 1
    elseif e.type == "furnace" or e.type == "assembling-machine" then
      for k, v in pairs(defines.entity_status) do
        if v == e.status then statuses[e.name .. ": " .. k] = (statuses[e.name .. ": " .. k] or 0) + 1 end
      end
    end
  end
  s.results[#s.results + 1] = {name = phase.name, minutes = s.minutes, chests = chests, requesters = asked, statuses = statuses,
    lost = lost, damaged = s.damaged, died = s.died, networks = s.networks}
  s.damaged, s.died = {}, {}
end

script.on_event(defines.events.on_tick, function(ev)
  local phase = phases[s.phase]
  if not phase then return end
  if s.at == 0 then s.minutes = {}; new_minute() end
  for i, belt in ipairs(s.scrap) do
    s.debt[i] = math.min(s.debt[i] + D.scrap_rate / 60, 4)
    for lane = 1, 2 do
      if s.debt[i] >= 1 and belt.get_transport_line(lane).insert_at_back{name = "scrap", count = 1} then s.debt[i] = s.debt[i] - 1 end
    end
  end
  if ev.tick % 2 == 0 then
    if s.oil then s.oil.insert_fluid{name = "heavy-oil", amount = 100} end
    if not phase.hold_product then
      for lane = 1, 2 do
        local line = s.product.get_transport_line(lane)
        for _, item in pairs(line.get_contents()) do
          line.remove_item{name = item.name, count = item.count, quality = item.quality}
          s.minute.product = s.minute.product + item.count
        end
      end
    end
  end
  s.at = s.at + 1
  if s.at % 300 == 0 then sample() end
  if s.at % 3600 == 0 then
    s.minute.mw = (used() - s.used_at) / 60 / 1e6
    s.minute.scrap = consumed() - s.scrap_at
    s.minutes[#s.minutes + 1] = s.minute
    new_minute()
  end
  if s.at >= phase.ticks then
    close(phase)
    s.phase, s.at = s.phase + 1, 0
    helpers.write_file("base_result.json", helpers.table_to_json({failed = s.failed, phases = s.results, done = phases[s.phase] == nil}), false)
  end
end)
"""


@dataclass
class Phase:
    name: str
    minutes: int
    hold_product: bool = False


def whole_run(hours: int = 3) -> list[Phase]:
    return [Phase("from nothing", 30), *(Phase(f"hour {i + 1}", 60) for i in range(hours)), Phase("product backed up", 30, True), Phase("free again", 30)]


def payload(factory: Factory, config: StudioConfig, scrap: float, phases: list[Phase], robots: int | None = None) -> dict[str, Any]:
    research = research_of(config)
    v = factory.variant
    ports = {(p["way"], p["kind"]): [p["x"], p["y"]] for p in factory.ports}
    scraps = [[p["x"], p["y"]] for p in factory.ports if (p["way"], p["kind"]) == ("in", "item")]
    data = {
        "blueprint": export_blueprint_string(v, config), "count": len(v.entities), "width": v.tile_width, "height": v.tile_height,
        "middle": [v.tile_width / 2, v.tile_height / 2], "stack": research.stack, "bulk": research.bulk, "belt_stack": research.belt_stack,
        "scrap_rate": scrap, "robots": robots or factory.robots, "scrap": scraps, "oil": ports.get(("in", "fluid")),
        "product": ports["out", "item"],
    }
    return {"base": data, "phases": [{"name": p.name, "ticks": p.minutes * MINUTE, "hold_product": p.hold_product} for p in phases]}


def judge(want: float, scrap: float, phase: Phase, r: dict[str, Any], index: int) -> dict[str, Any]:
    """`want`: the product a minute."""
    minutes = r["minutes"]
    product = [m["product"] for m in minutes]
    mean = sum(product) / max(1, len(product))
    full = next((i + 1 for i in range(len(product) - 4) if sum(product[i:i + 5]) / 5 >= want), None)
    taken = sum(m["scrap"] for m in minutes) / (scrap * 60 * len(minutes))
    problems = []
    if index and not phase.hold_product and mean < want:
        problems.append(f"product: {mean:.1f} a minute of {want:g}")
    if r.get("damaged") or r.get("died") or r["lost"]:
        problems.append(f"lightning: {r.get('damaged') or {}} damaged, {r['lost']} lost")
    if r["networks"] != 1:
        problems.append(f"{r['networks']} power networks")
    if index and min(m["scrap"] for m in minutes) <= 0:
        problems.append("the loop stood still")
    return {"name": phase.name, "minutes": phase.minutes, "product_per_minute": round(mean, 2), "full_after_min": full,
            "scrap_share": round(taken, 4), "still_minutes": [i + 1 for i, m in enumerate(minutes) if m["scrap"] <= 0], "loop_most": max(m["loop"] for m in minutes),
            "robots_busy_most": max(m["busy"] for m in minutes), "charging_most": max(m["charging"] for m in minutes),
            "waiting_to_charge_most": max(m["waiting"] for m in minutes), "empty_requester_samples": sum(m["empty"] for m in minutes),
            "mw_mean": round(sum(m["mw"] for m in minutes) / len(minutes), 1),
            "mw_peak": round(max(m["mw"] for m in minutes), 1), "damaged": r.get("damaged") or {}, "lost": r["lost"],
            "chests": r.get("chests") or {}, "requesters": r.get("requesters") or {}, "statuses": r.get("statuses") or {}, "problems": problems}


def measure(factory: Factory, config: StudioConfig, scrap: float, phases: list[Phase], robots: int | None = None,
            timeout_sec: float = 3600.0, seed: int = 1, stop: Callable[[], bool] | None = None) -> dict[str, Any]:
    """`scrap`: what comes on each belt of scrap; `config` says the product of one loop. Several loops are judged together."""
    t0 = time.perf_counter()
    exe = find_factorio_exe()
    if exe is None:
        return {"ok": False, "elapsed_sec": 0.0, "phases": [], "error": "Factorio.exe not found on this machine."}
    ticks = sum(p.minutes for p in phases) * MINUTE
    sandbox = Path(tempfile.mkdtemp(prefix="bp_oracle_"))
    try:
        (sandbox / "mods").mkdir(parents=True)
        names = ("base", "elevated-rails", "quality", "space-age")
        (sandbox / "mods" / "mod-list.json").write_text(json.dumps({"mods": [{"name": n, "enabled": True} for n in names]}), encoding="utf-8")
        scenario = sandbox / "scenarios" / "bp_base"
        scenario.mkdir(parents=True)
        (scenario / "base_data.lua").write_text("return " + _to_lua_value(payload(factory, config, scrap, phases, robots)) + "\n", encoding="utf-8")
        (scenario / "control.lua").write_text(_CONTROL + game_clock.LUA, encoding="utf-8")
        ini = sandbox / "config.ini"
        ini.write_text(f"[path]\nread-data=__PATH__executable__\\..\\..\\data\nwrite-data={sandbox.as_posix()}\n", encoding="utf-8")
        out = sandbox / "script-output" / "base_result.json"
        cmd = [str(exe), "--config", str(ini), "--mod-directory", str(sandbox / "mods"), "--disable-audio", "--map-gen-seed", str(seed),
               "--test-scenario", "bp_base", "--test-ticks", str(ticks + 5)]

        def over() -> bool:
            try:
                return bool(json.loads(out.read_text(encoding="utf-8"))["done"]) and _settled(out)
            except (OSError, ValueError, KeyError):
                return False

        proc = run_game(cmd, sandbox, ticks, timeout_sec, lambda: over() or bool(stop and stop()))
        if not out.is_file():
            tail = (proc.stdout or proc.stderr or "")[-1800:] if proc else "stopped"
            return {"ok": False, "elapsed_sec": round(time.perf_counter() - t0, 1), "phases": [], "error": tail}
        raw = json.loads(out.read_text(encoding="utf-8"))
        loops = sum((p["way"], p["kind"]) == ("in", "item") for p in factory.ports)
        want = config.target_items_per_sec * 60 * loops
        judged = [judge(want, scrap * loops, p, r, i) for i, (p, r) in enumerate(zip(phases, raw["phases"]))]
        failed = list(raw.get("failed") or [])
        return {"ok": bool(raw["done"]), "elapsed_sec": round(time.perf_counter() - t0, 1), "phases": judged, "failed": failed,
                "passed": bool(raw["done"]) and not failed and not any(p["problems"] for p in judged), "error": None,
                "size": [factory.variant.tile_width, factory.variant.tile_height]}
    finally:
        remove_dir(sandbox)
