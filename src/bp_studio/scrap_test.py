"""The scrap block on Fulgora in the real game: scrap comes in at the planned rate, and what leaves is counted.

The block is pasted from its blueprint string on a surface of the planet, so lightning falls on it; its own rods stand there.
Power comes from outside. A run has phases one after another; in each, some of the belts that leave may be left full.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import json
import math
from pathlib import Path
import tempfile
import time
from typing import Any

from bp_studio import game_clock
from bp_studio.catalog import RESEARCH as RESEARCHES
from bp_studio.game_clock import run_game
from bp_studio.models import BlueprintVariant
from bp_studio.oracle import _settled, _to_lua_value, find_factorio_exe
from bp_studio.procs import remove_dir
from bp_studio.scrap import HOLMIUM, ODDS, RESEARCH, SCRAP
from bp_studio.start_base import Block, blueprint_of

ENOUGH = 0.97  # of the planned scrap has to be recycled
MINUTE = 3600
WARM = 5 * MINUTE

_CONTROL = """
local data_ = require("scrap_data")
local block, phases = data_.block, data_.phases
local RATE = block.scrap
local s = {failed = {}, ents = {}, ins = {}, outs = {}, results = {}, phase = 1, debt = 0}

script.on_init(function()
  local force = game.forces.player
  force.enable_all_recipes()
  force.inserter_stack_size_bonus = %(stack)d
  force.bulk_inserter_capacity_bonus = %(bulk)d
  local surf = game.planets.fulgora.create_surface()
  s.surf = surf
  local w, h = block.width, block.height
  surf.request_to_generate_chunks({0, 0}, math.ceil(math.max(w, h) / 64) + 2)
  surf.force_generate_chunk_requests()
  local tiles = {}
  for x = -math.ceil(w / 2) - 20, math.ceil(w / 2) + 20 do for y = -math.ceil(h / 2) - 20, math.ceil(h / 2) + 20 do tiles[#tiles + 1] = {name = "refined-concrete", position = {x, y}} end end
  surf.set_tiles(tiles)
  for _, e in pairs(surf.find_entities()) do if e.valid and e.type ~= "character" then e.destroy() end end
  surf.peaceful_mode = true
  local bag = game.create_inventory(1)
  bag.insert{name = "blueprint", count = 1}
  if bag[1].import_stack(block.blueprint) ~= 0 then s.failed[#s.failed + 1] = "the string does not import cleanly" end
  local ghosts = bag[1].build_blueprint{surface = surf, force = force, position = {0, 0}, build_mode = defines.build_mode.normal, skip_fog_of_war = false}
  if #ghosts ~= block.count then s.failed[#s.failed + 1] = #ghosts .. " of " .. block.count .. " fit on the ground" end
  local ox, oy, pole = 1e9, 1e9, nil
  for _, ghost in ipairs(ghosts) do
    local name = ghost.ghost_name
    local _, ent = ghost.revive{raise_revive = false}
    if ent then
      s.ents[#s.ents + 1] = ent
      if ent.type == "electric-pole" then
        if not pole or ent.position.x < pole.position.x then pole = ent end
      end
      local ew, eh = ent.prototype.tile_width, ent.prototype.tile_height
      if ent.direction == 4 or ent.direction == 12 then ew, eh = eh, ew end
      ox, oy = math.min(ox, ent.position.x - ew / 2), math.min(oy, ent.position.y - eh / 2)
    else s.failed[#s.failed + 1] = name end
  end
  bag.destroy()
  for _, port in ipairs(block.ports) do
    local belt = surf.find_entities_filtered{position = {ox + port.x + 0.5, oy + port.y + 0.5}, type = "transport-belt"}[1]
    if not belt then s.failed[#s.failed + 1] = "no belt for " .. port.name
    elseif port.way == "in" then s.ins[#s.ins + 1] = belt
    else s.outs[#s.outs + 1] = {belt = belt, name = port.name, count = 0, wrong = 0} end
  end
  -- Power from outside: a substation beside the block, wired to its westmost pole
  local out = surf.create_entity{name = "substation", position = {ox - 6, oy + 6}, force = force}
  out.get_wire_connector(defines.wire_connector_id.pole_copper, true).connect_to(pole.get_wire_connector(defines.wire_connector_id.pole_copper, true), false, defines.wire_origin.script)
  local gen = surf.create_entity{name = "electric-energy-interface", position = {ox - 9, oy + 6}, force = force}
  gen.electric_buffer_size, gen.power_usage, gen.power_production, gen.energy = 1e10, 0, 1e9 / 60, 1e10
  out.destructible, gen.destructible = false, false
  s.fed, s.at = 0, 0
end)

local function begin()
  s.at_fed = s.fed
  for _, o in ipairs(s.outs) do o.count = 0 end
end

local function close(phase)
  local nets, seen, statuses, lost = 0, {}, {}, 0
  for _, e in ipairs(s.ents) do
    if not e.valid then lost = lost + 1
    else
      if e.type == "electric-pole" and e.name ~= "lightning-rod" and not seen[e.electric_network_id] then seen[e.electric_network_id] = true; nets = nets + 1 end
      if e.type == "furnace" or e.type == "assembling-machine" then
        local key = "?"
        for k, v in pairs(defines.entity_status) do if v == e.status then key = k end end
        statuses[e.name .. ": " .. key] = (statuses[e.name .. ": " .. key] or 0) + 1
      end
    end
  end
  local got, wrong = {}, {}
  for _, o in ipairs(s.outs) do got[o.name] = o.count; if o.wrong > 0 then wrong[o.name] = o.wrong end end
  -- What lies on belts, by kind: nothing may pile up
  local lying = {}
  for _, e in ipairs(s.ents) do
    if e.valid and (e.type == "transport-belt" or e.type == "splitter") then
      for i = 1, e.get_max_transport_line_index() do
        for _, c in pairs(e.get_transport_line(i).get_contents()) do lying[c.name] = (lying[c.name] or 0) + c.count end
      end
    end
  end
  s.results[#s.results + 1] = {name = phase.name, seconds = phase.ticks / 60, scrap = s.fed - s.at_fed, got = got, wrong = wrong,
    lying = lying, statuses = statuses, networks = nets, lost = lost}
end

script.on_event(defines.events.on_tick, function(ev)
  local t = ev.tick
  local phase = phases[s.phase]
  if not phase then return end
  -- Scrap comes at the planned rate, over both lanes; what does not fit is not made up for later
  s.debt = math.min(s.debt + RATE / 60, 4)
  for _, belt in ipairs(s.ins) do
    for lane = 1, 2 do
      if s.debt >= 1 and belt.get_transport_line(lane).insert_at_back{name = "scrap", count = 1} then s.debt, s.fed = s.debt - 1, s.fed + 1 end
    end
  end
  if t %% 4 == 0 then
    for _, o in ipairs(s.outs) do
      if not phase.blocked[o.name] then
        for lane = 1, 2 do
          local line = o.belt.get_transport_line(lane)
          for _, item in pairs(line.get_contents()) do
            local n = line.remove_item{name = item.name, count = item.count}
            if item.name == o.name then o.count = o.count + n else o.wrong = o.wrong + n end
          end
        end
      end
    end
  end
  s.at = s.at + 1
  if s.at >= phase.ticks then
    if phase.measure then close(phase) end
    s.phase, s.at = s.phase + 1, 0
    begin()
    if not phases[s.phase] then
      helpers.write_file("scrap_result.json", helpers.table_to_json({failed = s.failed, phases = s.results}), false)
    end
  end
end)
"""


@dataclass
class Phase:
    name: str
    ticks: int
    blocked: tuple[str, ...] = ()  # outputs that nobody takes
    measure: bool = True


def long_run(minutes: int = 60) -> list[Phase]:
    return [Phase("run-up", WARM, measure=False), Phase("free", minutes * MINUTE)]


def jam_run(outputs: list[str], minutes: int = 20) -> list[Phase]:
    """Every output but holmium left full in turn, then holmium, and then whether the block is back at its rate."""
    phases = [Phase("run-up", WARM, measure=False)]
    for name in outputs:
        if name != HOLMIUM:
            phases += [Phase(f"blocked {name}", minutes * MINUTE, (name,)), Phase("clearing", MINUTE, measure=False)]
    return phases + [Phase(f"blocked {HOLMIUM}", minutes * MINUTE, (HOLMIUM,)), Phase("clearing", 5 * MINUTE, measure=False), Phase("after holmium", 10 * MINUTE)]


def judge(scrap: float, outputs: list[str], phase: Phase, r: dict[str, Any]) -> dict[str, Any]:
    """One phase against the plan. Chance: from the scrap that went in, each output may be three deviations short."""
    share = r["scrap"] / (scrap * r["seconds"])
    got, short = r.get("got") or {}, []
    for name in outputs:
        if name in phase.blocked or HOLMIUM in phase.blocked:
            continue
        expected = scrap * ODDS[name] * r["seconds"]
        least = ENOUGH * expected - 3 * math.sqrt(expected)
        if got.get(name, 0) < least:
            short.append(f"{name}: {got.get(name, 0)} of {expected:.0f}")
    stops = HOLMIUM in phase.blocked  # the block may stop then
    problems = list(short)
    if not stops and share < ENOUGH:
        problems.append(f"{SCRAP}: {share:.1%} of the plan")
    problems += [f"wrong things on the {n} belt: {c}" for n, c in (r.get("wrong") or {}).items()]
    if r["lost"]:
        problems.append(f"{r['lost']} things destroyed")
    if r["networks"] != 1:
        problems.append(f"{r['networks']} power networks")
    return {"name": phase.name, "share": round(share, 4), "scrap_per_sec": round(r["scrap"] / r["seconds"], 3),
            "got_per_sec": {n: round(got.get(n, 0) / r["seconds"], 4) for n in outputs}, "problems": problems,
            "lying": r.get("lying") or {}, "statuses": r.get("statuses") or {}}


def measure_scrap(variant: BlueprintVariant, ports: list[dict[str, Any]], blueprint: str, scrap: float, outputs: list[str], phases: list[Phase],
                  timeout_sec: float = 3600.0, stop: Callable[[], bool] | None = None) -> dict[str, Any]:
    t0 = time.perf_counter()
    exe = find_factorio_exe()
    if exe is None:
        return {"ok": False, "elapsed_sec": 0.0, "phases": [], "error": "Factorio.exe not found on this machine."}
    research = RESEARCHES[RESEARCH]
    block = {"scrap": scrap, "width": variant.tile_width, "height": variant.tile_height, "ports": ports, "blueprint": blueprint, "count": len(variant.entities)}
    payload = {"block": block, "phases": [{"name": p.name, "ticks": p.ticks, "measure": p.measure, "blocked": {n: True for n in p.blocked}} for p in phases]}
    ticks = sum(p.ticks for p in phases)
    sandbox = Path(tempfile.mkdtemp(prefix="bp_oracle_"))
    try:
        (sandbox / "mods").mkdir(parents=True)
        names = ("base", "elevated-rails", "quality", "space-age")
        (sandbox / "mods" / "mod-list.json").write_text(json.dumps({"mods": [{"name": n, "enabled": True} for n in names]}), encoding="utf-8")
        scenario = sandbox / "scenarios" / "bp_scrap"
        scenario.mkdir(parents=True)
        (scenario / "scrap_data.lua").write_text("return " + _to_lua_value(payload) + "\n", encoding="utf-8")
        (scenario / "control.lua").write_text(_CONTROL % {"stack": research.stack, "bulk": research.bulk} + game_clock.LUA, encoding="utf-8")
        ini = sandbox / "config.ini"
        ini.write_text(f"[path]\nread-data=__PATH__executable__\\..\\..\\data\nwrite-data={sandbox.as_posix()}\n", encoding="utf-8")
        out = sandbox / "script-output" / "scrap_result.json"
        cmd = [str(exe), "--config", str(ini), "--mod-directory", str(sandbox / "mods"), "--disable-audio", "--test-scenario", "bp_scrap",
               "--test-ticks", str(ticks + 5)]
        proc = run_game(cmd, sandbox, ticks, timeout_sec, lambda: (out.is_file() and _settled(out)) or bool(stop and stop()))
        if not out.is_file():
            tail = (proc.stdout or proc.stderr or "")[-1800:] if proc else "stopped"
            return {"ok": False, "elapsed_sec": round(time.perf_counter() - t0, 1), "phases": [], "error": tail}
        result = json.loads(out.read_text(encoding="utf-8"))
        measured = [p for p in phases if p.measure]
        judged = [judge(scrap, outputs, p, r) for p, r in zip(measured, result["phases"], strict=True)]
        failed = list(result.get("failed") or [])
        return {"ok": True, "elapsed_sec": round(time.perf_counter() - t0, 1), "phases": judged, "failed": failed,
                "passed": not failed and not any(p["problems"] for p in judged), "error": None}
    finally:
        remove_dir(sandbox)


def measure_block(b: Block, minutes: int = 10, timeout_sec: float = 900.0, stop: Callable[[], bool] | None = None) -> dict[str, Any]:
    """The short check of the page, in the shape of the other pieces of the first base (`base_test.measure_bases`)."""
    scrap, outputs = b.variant.raw_inputs_per_sec[SCRAP], list(b.makes)
    r = measure_scrap(b.variant, b.ports, blueprint_of(b), scrap, outputs, long_run(minutes), timeout_sec, stop)
    if not r["ok"]:
        return {"ok": False, "elapsed_sec": r["elapsed_sec"], "results": [], "error": r["error"]}
    free = r["phases"][0]
    rates = [{"name": SCRAP, "planned": scrap, "real": free["scrap_per_sec"]}]
    rates += [{"name": n, "planned": b.makes[n], "real": free["got_per_sec"][n]} for n in outputs]
    result = {"name": b.name, "rates": rates, "failed": r["failed"] + free["problems"], "statuses": free["statuses"], "passed": r["passed"]}
    return {"ok": True, "elapsed_sec": r["elapsed_sec"], "results": [result], "error": None}
