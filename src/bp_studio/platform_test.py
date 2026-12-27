"""Space platforms in the real game: a platform over Nauvis, the blueprint string pasted on it, and the science counted.

Nothing is fed in: the chunks are the ones the game throws at the platform, and the power comes from the panels of the
drawing. The science is taken out of the hub every second, as a rocket would. Phases: run-up, free, then a hub that is
full of something else (nobody takes the science away), then free again, so a stuck belt would show.
"""

from __future__ import annotations

from collections.abc import Callable
import json
from pathlib import Path
import tempfile
import time
from typing import Any

from bp_studio import game_clock
from bp_studio.game_clock import run_game
from bp_studio.oracle import _settled, _to_lua_value, find_factorio_exe
from bp_studio.platforms import Platform, blueprint_of
from bp_studio.procs import remove_dir

ENOUGH = 0.97  # of the plan has to arrive
MINUTE = 3600
# (name, minutes, is the hub full)
PHASES: list[tuple[str, int, bool]] = [("run-up", 15, False), ("free", 60, False)]
# What the page runs; the full measurement of a new version is longer
LONG: list[tuple[str, int, bool]] = [("run-up", 15, False), ("free", 120, False), ("blocked", 20, True), ("clearing", 10, False), ("after", 60, False)]

_CONTROL = """
local data_ = require("platform_data")
local platforms, phases = data_.platforms, data_.phases
local SCIENCE = "space-science-pack"
local state, phase, at = {}, 1, 0

local function footprint(e)
  local w, h = e.ghost_prototype.tile_width, e.ghost_prototype.tile_height
  if e.direction == 4 or e.direction == 12 then w, h = h, w end
  return e.position.x - w / 2, e.position.y - h / 2
end

local function make(force, i, p)
  local platform = force.create_space_platform{name = "test" .. i, planet = "nauvis", starter_pack = "space-platform-starter-pack"}
  platform.apply_starter_pack(true)
  return platform
end

local function build(force, i, p)
  local s = {p = p, failed = {}, ents = {}, starved = {}, lost = 0, damaged = 0, got = 0, minutes = {}, low = 0, asked = 0, most_end = 0}
  local bag = game.create_inventory(1)
  bag.insert{name = "blueprint", count = 1}
  if bag[1].import_stack(p.blueprint) ~= 0 then s.failed[#s.failed + 1] = "the string does not import cleanly" end
  local platform = make(force, i, p)
  local surf = platform.surface
  local hub = platform.hub
  -- The blueprint has a hub, so the game lays it on the platform's own hub, wherever it is pasted
  local ox, oy = hub.position.x - (p.hub_x + 4), hub.position.y - (p.hub_y + 4)
  local ghosts = bag[1].build_blueprint{surface = surf, force = force, position = {0, 0}, build_mode = defines.build_mode.normal, skip_fog_of_war = false}
  local fx, fy = 1e9, 1e9
  for _, g in ipairs(ghosts) do
    if g.type == "entity-ghost" and g.ghost_name == "electric-furnace" then local x, y = footprint(g) fx, fy = math.min(fx, x), math.min(fy, y) end
  end
  if fx > 1e8 then error("nothing of the drawing was pasted, " .. #ghosts .. " ghosts") end
  if fx ~= ox + p.mark_x or fy ~= oy + p.mark_y then s.failed[#s.failed + 1] = "the drawing does not fall onto the hub" end
  bag.destroy()
  local entities, floor = {}, {}
  for _, g in ipairs(ghosts) do
    if g.type == "tile-ghost" then floor[#floor + 1] = {name = g.ghost_name, position = g.position}
    else
      entities[#entities + 1] = g
      if g.ghost_name == "space-platform-hub" then s.failed[#s.failed + 1] = "the hub of the drawing does not lie on the hub of the platform" end
    end
  end
  surf.set_tiles(floor)
  local bare = 0
  for _, t in ipairs(p.tiles) do
    if surf.get_tile(ox + t[1], oy + t[2]).name ~= "space-platform-foundation" then bare = bare + 1 end
  end
  if bare > 0 then s.failed[#s.failed + 1] = bare .. " tiles of the drawing have no foundation" end
  if #entities ~= p.count - 1 then s.failed[#s.failed + 1] = #entities .. " of " .. (p.count - 1) .. " fit on the platform" end
  for _, ghost in ipairs(entities) do
    local name = ghost.ghost_name
    local _, ent = ghost.revive{raise_revive = false}
    if ent then s.ents[#s.ents + 1] = ent else s.failed[#s.failed + 1] = name end
  end
  s.surf, s.platform, s.hub = surf, platform, hub
  s.inv = hub.get_inventory(defines.inventory.hub_main)
  s.tail = surf.find_entities_filtered{type = "transport-belt", position = {ox + p.tail_x + 0.5, oy + p.tail_y + 0.5}}[1]
  if not s.tail then s.failed[#s.failed + 1] = "no end of the chunk line" end
  return s
end

local function full(s, on)
  if on then
    for k = 1, #s.inv do
      if not s.inv[k].valid_for_read then s.inv[k].set_stack{name = "steel-plate", count = 100} end
    end
  else
    s.inv.remove{name = "steel-plate", count = 100 * #s.inv}
  end
end

script.on_init(function()
  local force = game.forces.player
  force.enable_all_recipes()
  force.unlock_space_platforms()
  for i, p in ipairs(platforms) do state[i] = build(force, i, p) end
end)

script.on_event(defines.events.on_entity_damaged, function(e)
  for _, s in ipairs(state) do if e.entity.valid and e.entity.surface == s.surf then s.damaged = s.damaged + 1 end end
end)

script.on_event(defines.events.on_tick, function(ev)
  local now = phases[phase]
  if not now then return end
  at = at + 1
  if at %% 60 == 0 then
    for _, s in ipairs(state) do
      if not now.blocked then
        local n = s.inv.get_item_count(SCIENCE)
        if n > 0 then s.got = s.got + s.inv.remove{name = SCIENCE, count = n} end
      end
      local short, asked = 0, 0
      for _, e in ipairs(s.ents) do
        if e.valid and (e.type == "assembling-machine" or e.type == "furnace" or e.type == "asteroid-collector" or e.type == "inserter") then
          asked = asked + 1
          if e.status == defines.entity_status.low_power or e.status == defines.entity_status.no_power then short = short + 1 end
        end
      end
      s.low, s.asked = s.low + short, s.asked + asked
      if now.name ~= "run-up" and not now.blocked then
        for _, e in ipairs(s.ents) do
          if e.valid and e.type == "assembling-machine" and e.status == defines.entity_status.item_ingredient_shortage then
            local inv = e.get_inventory(defines.inventory.crafter_input)
            for name, need in pairs({["iron-plate"] = 2, carbon = 1, ice = 1}) do
              if inv.get_item_count(name) < need then s.starved[name] = (s.starved[name] or 0) + 1 end
            end
          end
        end
      end
      if s.tail then
        local n = 0
        for lane = 1, 2 do n = n + s.tail.get_transport_line(lane).get_item_count() end
        s.most_end = math.max(s.most_end, n)
      end
    end
  end
  if at %% 3600 == 0 then
    for _, s in ipairs(state) do
      s.minutes[#s.minutes + 1] = {phase = now.name, got = s.got}
      s.got = 0
    end
  end
  if at >= now.ticks then
    at, phase = 0, phase + 1
    local then_ = phases[phase]
    for _, s in ipairs(state) do
      if then_ and then_.blocked then full(s, true) end
      if now.blocked and not (then_ and then_.blocked) then full(s, false) end
    end
    if not then_ then
      local out = {}
      for i, s in ipairs(state) do
        local lost, statuses, kinds = 0, {}, {}
        for _, e in ipairs(s.ents) do
          if not e.valid then lost = lost + 1
          elseif e.type == "assembling-machine" or e.type == "furnace" or e.type == "asteroid-collector" then
            for k, v in pairs(defines.entity_status) do
              if v == e.status then local key = e.name .. ": " .. k statuses[key] = (statuses[key] or 0) + 1 end
            end
          end
        end
        for _, it in pairs(s.inv.get_contents()) do kinds[it.name] = (kinds[it.name] or 0) + it.count end
        local crafts = {}
        for _, e in ipairs(s.ents) do if e.valid and e.name == "crusher" then crafts[e.get_recipe().name] = e.products_finished end end
        local weights = {}
        for _, e in ipairs(s.ents) do if e.valid then local item = e.prototype.items_to_place_this; if item then weights[item[1].name] = prototypes.item[item[1].name].weight end end end
        weights["space-platform-foundation"] = prototypes.item["space-platform-foundation"].weight
        out[i] = {failed = s.failed, minutes = s.minutes, lost = lost, damaged = s.damaged, statuses = statuses, hub = kinds, short = s.asked > 0 and s.low / s.asked or 0,
          starved = s.starved, crafts = crafts, most_end = s.most_end, asteroids = #s.surf.find_entities_filtered{type = "asteroid"}, weights = weights, weight_tons = s.platform.weight / 1000}
      end
      helpers.write_file("platform_result.json", helpers.table_to_json(out), false)
    end
  end
end)
"""


def _payload(p: Platform) -> dict[str, Any]:
    furnace = (min(e.x for e in p.variant.entities if e.name == "electric-furnace"), min(e.y for e in p.variant.entities if e.name == "electric-furnace"))
    hub = next(e for e in p.variant.entities if e.name == "space-platform-hub")
    return {"blueprint": blueprint_of(p), "count": len(p.variant.entities), "hub_x": hub.x, "hub_y": hub.y, "mark_x": furnace[0], "mark_y": furnace[1],
            "tail_x": p.tail[0], "tail_y": p.tail[1], "tiles": [list(t) for t in p.tiles]}


def measure_platforms(platforms: list[Platform], phases: list[tuple[str, int, bool]] = PHASES, timeout_sec: float = 1800.0,
                      stop: Callable[[], bool] | None = None) -> dict[str, Any]:
    """All platforms side by side in one game. Per platform the rate a minute in every phase, and what went wrong."""
    t0 = time.perf_counter()
    exe = find_factorio_exe()
    if exe is None:
        return {"ok": False, "elapsed_sec": 0.0, "results": [], "error": "Factorio.exe not found on this machine."}
    payload = {"platforms": [_payload(p) for p in platforms], "phases": [{"name": n, "ticks": m * MINUTE, "blocked": b} for n, m, b in phases]}
    ticks = sum(m * MINUTE for _, m, _ in phases)
    sandbox = Path(tempfile.mkdtemp(prefix="bp_oracle_"))
    try:
        (sandbox / "mods").mkdir(parents=True)
        names = ("base", "elevated-rails", "quality", "space-age")
        (sandbox / "mods" / "mod-list.json").write_text(json.dumps({"mods": [{"name": n, "enabled": True} for n in names]}), encoding="utf-8")
        scenario = sandbox / "scenarios" / "bp_platform"
        scenario.mkdir(parents=True)
        (scenario / "platform_data.lua").write_text("return " + _to_lua_value(payload) + "\n", encoding="utf-8")
        (scenario / "control.lua").write_text(_CONTROL % {} + game_clock.LUA, encoding="utf-8")
        ini = sandbox / "config.ini"
        ini.write_text(f"[path]\nread-data=__PATH__executable__\\..\\..\\data\nwrite-data={sandbox.as_posix()}\n", encoding="utf-8")
        out = sandbox / "script-output" / "platform_result.json"
        cmd = [str(exe), "--config", str(ini), "--mod-directory", str(sandbox / "mods"), "--disable-audio", "--test-scenario", "bp_platform",
               "--test-ticks", str(ticks + 5)]
        proc = run_game(cmd, sandbox, ticks, timeout_sec, lambda: (out.is_file() and _settled(out)) or bool(stop and stop()))
        if not out.is_file():
            tail = (proc.stdout or proc.stderr or "")[-2500:] if proc else "stopped"
            return {"ok": False, "elapsed_sec": round(time.perf_counter() - t0, 1), "results": [], "error": tail}
        results = []
        for p, r in zip(platforms, json.loads(out.read_text(encoding="utf-8")), strict=True):
            results.append(_judge(p, r, phases))
        return {"ok": True, "elapsed_sec": round(time.perf_counter() - t0, 1), "results": results, "error": None}
    finally:
        remove_dir(sandbox)


def _judge(p: Platform, r: dict[str, Any], phases: list[tuple[str, int, bool]]) -> dict[str, Any]:
    minutes = r["minutes"] or []
    rates: dict[str, float] = {}
    worst: dict[str, float] = {}
    for name, length, _ in phases:
        got = [m["got"] for m in minutes if m["phase"] == name]
        rates[name] = round(sum(got) / length, 2) if got else 0.0
        # the lowest ten minutes in a row: one bad stretch must not hide in the average
        tens = [sum(got[i:i + 10]) / 10 for i in range(0, len(got) - 9, 10)]
        worst[name] = round(min(tens), 2) if tens else rates[name]
    measured = [rates[n] for n, _, blocked in phases if n in ("free", "after") and not blocked]
    real = min(measured) if measured else 0.0
    failed = list(r.get("failed") or [])
    return {
        "spm": p.spm, "planned": p.spm, "real": real, "share": round(real / p.spm, 4), "rates": rates, "worst_ten_minutes": worst,
        "minutes": sum(m for _, m, _ in phases), "failed": failed, "lost": r["lost"], "damaged": r["damaged"], "asteroids": r["asteroids"],
        "low_power": round(r["short"], 4), "most_on_end": r["most_end"], "statuses": r.get("statuses") or {}, "hub": r.get("hub") or {},
        "starved": r.get("starved") or {}, "crafts": r.get("crafts") or {}, "weights": r.get("weights") or {}, "weight_tons": r.get("weight_tons"),
        "passed": real >= ENOUGH * p.spm and not failed and not r["lost"] and not r["damaged"],
    }
