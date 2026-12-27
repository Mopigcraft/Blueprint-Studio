"""Mines, laboratories and the starter kit in the real game: real ore, real research, and what is counted is what the game counts.

A piece alone gets power and its items from outside. A kit is tried whole: what leaves one piece goes into the next (the
belts between them are the player's, here the test carries the items), and the only power is that of its own power plant,
started with a little coal in the boilers, as a player does.
"""

from __future__ import annotations

from collections.abc import Callable
import json
from pathlib import Path
import tempfile
import time
from typing import Any

from bp_studio.oracle import _settled, _to_lua_value, find_factorio_exe
from bp_studio import game_clock
from bp_studio.game_clock import run_game
from bp_studio.procs import remove_dir
from bp_studio.start_base import RED, RESEARCH_SEC, Block, blueprint_of

ENOUGH = 0.97  # of the plan has to come out
WARM, MEASURE = 36_000, 36_000

_CONTROL = """
local groups = require("base_data")
local WARM, MEASURE = %(warm)d, %(measure)d
local state = {}

local function build(s, p, left)
  local surf, force = s.surf, s.force
  local w, h = p.width, p.height
  surf.request_to_generate_chunks({left + w / 2, h / 2}, math.ceil(math.max(w, h) / 64) + 1)
  surf.force_generate_chunk_requests()
  local tiles = {}
  for x = left - 6, left + w + 6 do for y = -6, h + 6 do tiles[#tiles + 1] = {name = "refined-concrete", position = {x, y}} end end
  surf.set_tiles(tiles)
  for _, e in pairs(surf.find_entities_filtered{area = {{left - 7, -7}, {left + w + 7, h + 7}}, type = {"tree", "simple-entity", "cliff", "resource", "unit", "unit-spawner"}}) do e.destroy() end
  if p.ore then
    for x = left - 1, left + w do for y = -1, h do
      surf.create_entity{name = p.ore, position = {x + 0.5, y + 0.5}, amount = 1000000}
    end end
  end
  local bag = game.create_inventory(1)
  bag.insert{name = "blueprint", count = 1}
  if bag[1].import_stack(p.blueprint) ~= 0 then s.failed[#s.failed + 1] = "the string does not import cleanly" end
  local ghosts = bag[1].build_blueprint{surface = surf, force = force, position = {left + w / 2, h / 2}, build_mode = defines.build_mode.normal, skip_fog_of_war = false}
  if #ghosts ~= p.count then s.failed[#s.failed + 1] = p.name .. ": " .. #ghosts .. " of " .. p.count .. " fit on the ground" end
  local ox, oy, pole = 1e9, 1e9, nil
  for _, ghost in ipairs(ghosts) do
    local name = ghost.ghost_name
    local _, ent = ghost.revive{raise_revive = false}
    if ent then
      s.ents[#s.ents + 1] = ent
      if ent.type == "electric-pole" then pole = pole or ent end
      if ent.name == "boiler" and #groups[s.index].pieces > 1 then ent.insert{name = "coal", count = 10} end
      local ew, eh = ent.prototype.tile_width, ent.prototype.tile_height
      if ent.direction == 4 or ent.direction == 12 then ew, eh = eh, ew end
      ox, oy = math.min(ox, ent.position.x - ew / 2), math.min(oy, ent.position.y - eh / 2)
    else s.failed[#s.failed + 1] = name end
  end
  bag.destroy()
  for _, port in ipairs(p.ports) do
    local x, y = ox + port.x + 0.5, oy + port.y + 0.5
    if port.kind == "fluid" then
      local ip = surf.create_entity{name = "infinity-pipe", position = {x + port.dx, y + port.dy}, force = force}
      ip.set_infinity_pipe_filter{name = port.name, percentage = 1, mode = "at-least"}
    else
      local belt = surf.find_entities_filtered{position = {x, y}, type = "transport-belt"}[1]
      if not belt then s.failed[#s.failed + 1] = p.name .. ": no belt for " .. port.name
      else s.belts[#s.belts + 1] = {belt = belt, way = port.way, name = port.name, count = 0, start = 0,
        store = (port.way == "in" and p.name or p.to or p.name) .. "/" .. port.name} end
    end
  end
  if s.pole then
    s.pole.get_wire_connector(defines.wire_connector_id.pole_copper, true).connect_to(pole.get_wire_connector(defines.wire_connector_id.pole_copper, true), false, defines.wire_origin.script)
  end
  s.pole = s.pole or pole
end

script.on_init(function()
  for i, g in ipairs(groups) do
    local force = game.create_force("group" .. i)
    force.enable_all_recipes()
    force.add_research("bp-tech-" .. i)
    local surf = game.create_surface("base" .. i, {width = 2000, height = 2000, default_enable_all_autoplace_controls = false,
      autoplace_settings = {entity = {treat_missing_as_default = false}, decorative = {treat_missing_as_default = false}, tile = {treat_missing_as_default = false, settings = {["grass-1"] = {}}}},
      property_expression_names = {}, starting_area = 1})
    surf.peaceful_mode = true
    local s = {index = i, surf = surf, force = force, failed = {}, ents = {}, belts = {}, store = {}, start = {}}
    state[i] = s
    local left = 0
    for _, p in ipairs(g.pieces) do build(s, p, left); left = left + p.width + 14 end
    if #g.pieces == 1 then
      local far = surf.create_entity{name = "substation", position = {-8, -12}, force = force}
      far.get_wire_connector(defines.wire_connector_id.pole_copper, true).connect_to(s.pole.get_wire_connector(defines.wire_connector_id.pole_copper, true), false, defines.wire_origin.script)
      local gen = surf.create_entity{name = "electric-energy-interface", position = {-11, -12}, force = force}
      gen.electric_buffer_size, gen.power_usage, gen.power_production, gen.energy = 1e10, 0, 1e9 / 60, 1e10
    end
  end
end)

local function counts(s)
  local st, out = s.force.get_item_production_statistics(s.surf), {}
  for _, n in ipairs(groups[s.index].count) do out[n] = {made = st.get_input_count(n), used = st.get_output_count(n)} end
  return out
end

local function report()
  local out = {}
  for i, s in ipairs(state) do
    local nets, seen, statuses = 0, {}, {}
    for _, e in ipairs(s.ents) do
      if e.type == "electric-pole" and not seen[e.electric_network_id] then seen[e.electric_network_id] = true; nets = nets + 1 end
      if e.status and e.type ~= "transport-belt" and e.type ~= "inserter" and e.type ~= "electric-pole" then
        local key = e.name .. ": "
        for k, v in pairs(defines.entity_status) do if v == e.status then key = key .. k end end
        statuses[key] = (statuses[key] or 0) + 1
      end
    end
    local made, used, now = {}, {}, counts(s)
    for n, c in pairs(now) do made[n] = (c.made - s.start[n].made) * 60 / MEASURE; used[n] = (c.used - s.start[n].used) * 60 / MEASURE end
    local ports = {}
    for k, b in ipairs(s.belts) do ports[k] = {way = b.way, name = b.name, per_sec = (b.count - b.start) * 60 / MEASURE} end
    out[i] = {failed = s.failed, networks = nets, statuses = statuses, made = made, used = used, ports = ports}
  end
  helpers.write_file("base_result.json", helpers.table_to_json(out), false)
end

script.on_event(defines.events.on_tick, function(ev)
  local t = ev.tick
  for _, s in ipairs(state) do
    if t %% 60 == 0 and s.force.current_research then s.force.research_progress = 0 end
    local alone = #groups[s.index].pieces == 1
    for _, b in ipairs(s.belts) do
      for lane = 1, 2 do
        local line = b.belt.get_transport_line(lane)
        if b.way == "in" then
          if (alone or (s.store[b.store] or 0) >= 1) and line.insert_at_back{name = b.name, count = 1} then
            b.count = b.count + 1
            if not alone then s.store[b.store] = s.store[b.store] - 1 end
          end
        elseif t %% 4 == 0 and (alone or (s.store[b.store] or 0) < 200) then
          for _, item in pairs(line.get_contents()) do
            local n = line.remove_item{name = item.name, count = item.count}
            b.count = b.count + n
            s.store[b.store] = (s.store[b.store] or 0) + n
          end
        end
      end
    end
  end
  if t == WARM then for _, s in ipairs(state) do s.start = counts(s); for _, b in ipairs(s.belts) do b.start = b.count end end end
  if t == WARM + MEASURE then report() end
end)
"""


def _technologies(groups: list[list[Block]]) -> str:
    """One endless technology for each group: with its science packs and the seconds it was planned with."""
    lines = []
    for i, blocks in enumerate(groups, 1):
        b = blocks[-1]
        packs = [n for n in b.makes if n.endswith("-science-pack")] or [RED]
        units = ", ".join(f'{{"{p}", 1}}' for p in packs)
        lines.append(f'data:extend{{{{type = "technology", name = "bp-tech-{i}", icon = "__base__/graphics/technology/automation-science-pack.png", icon_size = 256, '
                     f'unit = {{count = 10000000, time = {b.notes.get("research_sec", RESEARCH_SEC)}, ingredients = {{{units}}}}}}}}}')
    return "\n".join(lines) + "\n"


def measure_bases(groups: list[list[Block]], times: tuple[int, int] = (WARM, MEASURE), timeout_sec: float = 900.0,
                  stop: Callable[[], bool] | None = None) -> dict[str, Any]:
    """`groups`: a piece alone, or all pieces of one kit. `results`: planned and real rates per group, and what went wrong."""
    t0 = time.perf_counter()
    exe = find_factorio_exe()
    if exe is None:
        return {"ok": False, "elapsed_sec": 0.0, "results": [], "error": "Factorio.exe not found on this machine."}
    warm, measure = times
    payload = [{"count": sorted({n for b in blocks for n in b.makes}),
                "pieces": [{"name": b.name, "width": b.variant.tile_width, "height": b.variant.tile_height, "ports": b.ports, "blueprint": blueprint_of(b),
                            "count": len(b.variant.entities), **({"ore": next(iter(b.makes))} if "ore_needed" in b.notes else {}),
                            **({"to": b.notes["to"]} if "to" in b.notes else {})} for b in blocks]} for blocks in groups]
    sandbox = Path(tempfile.mkdtemp(prefix="bp_oracle_"))
    try:
        mod = sandbox / "mods" / "bp-research"
        mod.mkdir(parents=True)
        names = ("base", "elevated-rails", "quality", "space-age", "bp-research")
        (sandbox / "mods" / "mod-list.json").write_text(json.dumps({"mods": [{"name": n, "enabled": True} for n in names]}), encoding="utf-8")
        info = {"name": "bp-research", "version": "1.0.0", "title": "research", "author": "bp-studio", "factorio_version": "2.1", "dependencies": ["base", "space-age"]}
        (mod / "info.json").write_text(json.dumps(info), encoding="utf-8")
        (mod / "data.lua").write_text(_technologies(groups), encoding="utf-8")
        scenario = sandbox / "scenarios" / "bp_base"
        scenario.mkdir(parents=True)
        (scenario / "base_data.lua").write_text("return " + _to_lua_value(payload) + "\n", encoding="utf-8")
        (scenario / "control.lua").write_text(_CONTROL % {"warm": warm, "measure": measure} + game_clock.LUA, encoding="utf-8")
        ini = sandbox / "config.ini"
        ini.write_text(f"[path]\nread-data=__PATH__executable__\\..\\..\\data\nwrite-data={sandbox.as_posix()}\n", encoding="utf-8")
        out = sandbox / "script-output" / "base_result.json"
        cmd = [str(exe), "--config", str(ini), "--mod-directory", str(sandbox / "mods"), "--disable-audio", "--test-scenario", "bp_base",
               "--test-ticks", str(warm + measure + 5)]
        proc = run_game(cmd, sandbox, warm + measure, timeout_sec, lambda: (out.is_file() and _settled(out)) or bool(stop and stop()))
        if not out.is_file():
            tail = (proc.stdout or proc.stderr or "")[-1800:] if proc else "stopped"
            return {"ok": False, "elapsed_sec": round(time.perf_counter() - t0, 1), "results": [], "error": tail}
        results = [_judged(blocks, r) for blocks, r in zip(groups, json.loads(out.read_text(encoding="utf-8")), strict=True)]
        return {"ok": True, "elapsed_sec": round(time.perf_counter() - t0, 1), "results": results, "error": None}
    finally:
        remove_dir(sandbox)


def _judged(blocks: list[Block], r: dict[str, Any]) -> dict[str, Any]:
    """Of a kit only the research counts (its mines stop when the belts are full); of a mine what leaves it."""
    last, rates = blocks[-1], []
    if "ore_needed" in last.notes:
        name, plan = next(iter(last.makes.items()))
        rates.append({"name": name, "planned": plan, "real": round(sum(p["per_sec"] for p in r["ports"]), 4)})
    else:
        for name, plan in last.makes.items():
            real = [r["used"][name]] + ([r["made"][name]] if last.name == "first base" else [])
            rates.append({"name": name, "planned": plan, "real": round(min(real), 4)})
    failed = list(r["failed"] or [])
    return {"name": last.name, "rates": rates, "failed": failed, "networks": r["networks"], "statuses": r["statuses"] or {}, "ports": r["ports"] or [],
            "passed": not failed and r["networks"] == 1 and all(q["real"] >= ENOUGH * q["planned"] for q in rates)}


def measure_kind(kind: str, blocks: list[Block], stop: Callable[[], bool] | None = None) -> dict[str, Any]:
    """The check of the page and the assistants: every kind with its own test."""
    from bp_studio import crushers_test, fuel_test, scrap_test

    one = {"scrap": scrap_test, "crushers": crushers_test, "oilfuel": fuel_test}.get(kind)
    return one.measure_block(blocks[0], stop=stop) if one else measure_bases([blocks], stop=stop)
