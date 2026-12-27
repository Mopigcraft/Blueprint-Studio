"""The row of crushers (`crushers.py`) on a real space platform: chunks come in as fast as the belt takes them.

A crusher works only in space, so the scenario makes a platform over Nauvis and pastes the blueprint string on it.
Power comes from outside. Phases: free, the product left on the belt, and then whether the row is back at its rate.
"""

from __future__ import annotations

from collections.abc import Callable
import json
from pathlib import Path
import tempfile
import time
from typing import Any

from bp_studio import game_clock
from bp_studio.catalog import RESEARCH
from bp_studio.game_clock import run_game
from bp_studio.oracle import _settled, _to_lua_value, find_factorio_exe
from bp_studio.procs import remove_dir
from bp_studio.start_base import Block, blueprint_of

ENOUGH = 0.97
MINUTE = 3600

_CONTROL = """
local data_ = require("crusher_data")
local block, phases = data_.block, data_.phases
local s = {failed = {}, ents = {}, results = {}, phase = 1, at = 0, fed = 0, got = 0, wrong = 0}

script.on_init(function()
  local force = game.forces.player
  force.enable_all_recipes()
  force.unlock_space_platforms()
  force.inserter_stack_size_bonus = %(stack)d
  force.bulk_inserter_capacity_bonus = %(bulk)d
  local platform = force.create_space_platform{name = "test", planet = "nauvis", starter_pack = "space-platform-starter-pack"}
  platform.apply_starter_pack()
  local surf = platform.surface
  local tiles = {}
  local w, h = math.ceil(block.width / 2) + 20, math.ceil(block.height / 2) + 6
  for x = -w, w do for y = 0, 30 + h do tiles[#tiles + 1] = {name = "space-platform-foundation", position = {x, y}} end end
  surf.set_tiles(tiles)
  local bag = game.create_inventory(1)
  bag.insert{name = "blueprint", count = 1}
  if bag[1].import_stack(block.blueprint) ~= 0 then s.failed[#s.failed + 1] = "the string does not import cleanly" end
  local ghosts = bag[1].build_blueprint{surface = surf, force = force, position = {0, 30}, build_mode = defines.build_mode.normal, skip_fog_of_war = false}
  if #ghosts ~= block.count then s.failed[#s.failed + 1] = #ghosts .. " of " .. block.count .. " fit on the platform" end
  local ox, oy, pole = 1e9, 1e9, nil
  for _, ghost in ipairs(ghosts) do
    local name = ghost.ghost_name
    local _, ent = ghost.revive{raise_revive = false}
    if ent then
      s.ents[#s.ents + 1] = ent
      if ent.type == "electric-pole" and (not pole or ent.position.x < pole.position.x) then pole = ent end
      local ew, eh = ent.prototype.tile_width, ent.prototype.tile_height
      if ent.direction == 4 or ent.direction == 12 then ew, eh = eh, ew end
      ox, oy = math.min(ox, ent.position.x - ew / 2), math.min(oy, ent.position.y - eh / 2)
    else s.failed[#s.failed + 1] = name end
  end
  bag.destroy()
  for _, port in ipairs(block.ports) do
    local belt = surf.find_entities_filtered{position = {ox + port.x + 0.5, oy + port.y + 0.5}, type = "transport-belt"}[1]
    if not belt then s.failed[#s.failed + 1] = "no belt for " .. port.name
    elseif port.way == "in" then s.inp, s.chunk = belt, port.name
    else s.out, s.product = belt, port.name end
  end
  local sub = surf.create_entity{name = "substation", position = {ox - 6, oy + 5}, force = force}
  sub.get_wire_connector(defines.wire_connector_id.pole_copper, true).connect_to(pole.get_wire_connector(defines.wire_connector_id.pole_copper, true), false, defines.wire_origin.script)
  local gen = surf.create_entity{name = "electric-energy-interface", position = {ox - 9, oy + 5}, force = force}
  gen.electric_buffer_size, gen.power_usage, gen.power_production, gen.energy = 1e10, 0, 1e9 / 60, 1e10
  sub.destructible, gen.destructible = false, false
end)

script.on_event(defines.events.on_tick, function()
  local phase = phases[s.phase]
  if not phase then return end
  for lane = 1, 2 do
    if s.inp.get_transport_line(lane).insert_at_back{name = s.chunk, count = 1} then s.fed = s.fed + 1 end
  end
  if not phase.blocked then
    for lane = 1, 2 do
      local line = s.out.get_transport_line(lane)
      for _, item in pairs(line.get_contents()) do
        local n = line.remove_item{name = item.name, count = item.count}
        if item.name == s.product then s.got = s.got + n else s.wrong = s.wrong + n end
      end
    end
  end
  s.at = s.at + 1
  if s.at >= phase.ticks then
    local statuses, lost = {}, 0
    for _, e in ipairs(s.ents) do
      if not e.valid then lost = lost + 1
      elseif e.name == "crusher" then
        for k, v in pairs(defines.entity_status) do if v == e.status then statuses[k] = (statuses[k] or 0) + 1 end end
      end
    end
    s.results[#s.results + 1] = {name = phase.name, seconds = phase.ticks / 60, got = s.got, chunks = s.fed, wrong = s.wrong, lost = lost, statuses = statuses}
    s.phase, s.at, s.fed, s.got = s.phase + 1, 0, 0, 0
    if not phases[s.phase] then helpers.write_file("crusher_result.json", helpers.table_to_json({failed = s.failed, phases = s.results}), false) end
  end
end)
"""

PHASES = [("run-up", 2, False), ("free", 10, False), ("blocked", 5, True), ("clearing", 2, False), ("after", 5, False)]


def measure_crushers(b: Block, phases: list[tuple[str, int, bool]] = PHASES, timeout_sec: float = 240.0,
                     stop: Callable[[], bool] | None = None) -> dict[str, Any]:
    """Rates of each phase. `passed`: built whole, at least the planned rate both free and after a full output."""
    t0 = time.perf_counter()
    exe = find_factorio_exe()
    if exe is None:
        return {"ok": False, "phases": [], "error": "Factorio.exe not found on this machine."}
    research = RESEARCH["green"]
    v = b.variant
    block = {"width": v.tile_width, "height": v.tile_height, "ports": b.ports, "blueprint": blueprint_of(b), "count": len(v.entities)}
    payload = {"block": block, "phases": [{"name": n, "ticks": m * MINUTE, "blocked": full} for n, m, full in phases]}
    ticks = sum(m * MINUTE for _, m, _ in phases)
    sandbox = Path(tempfile.mkdtemp(prefix="bp_oracle_"))
    try:
        (sandbox / "mods").mkdir(parents=True)
        names = ("base", "elevated-rails", "quality", "space-age")
        (sandbox / "mods" / "mod-list.json").write_text(json.dumps({"mods": [{"name": n, "enabled": True} for n in names]}), encoding="utf-8")
        scenario = sandbox / "scenarios" / "bp_crushers"
        scenario.mkdir(parents=True)
        (scenario / "crusher_data.lua").write_text("return " + _to_lua_value(payload) + "\n", encoding="utf-8")
        (scenario / "control.lua").write_text(_CONTROL % {"stack": research.stack, "bulk": research.bulk} + game_clock.LUA, encoding="utf-8")
        ini = sandbox / "config.ini"
        ini.write_text(f"[path]\nread-data=__PATH__executable__\\..\\..\\data\nwrite-data={sandbox.as_posix()}\n", encoding="utf-8")
        out = sandbox / "script-output" / "crusher_result.json"
        cmd = [str(exe), "--config", str(ini), "--mod-directory", str(sandbox / "mods"), "--disable-audio", "--test-scenario", "bp_crushers",
               "--test-ticks", str(ticks + 5)]
        proc = run_game(cmd, sandbox, ticks, timeout_sec, lambda: (out.is_file() and _settled(out)) or bool(stop and stop()))
        if not out.is_file():
            tail = (proc.stdout or proc.stderr or "")[-1800:] if proc else "stopped"
            return {"ok": False, "phases": [], "error": tail}
        result = json.loads(out.read_text(encoding="utf-8"))
        product, planned = next(iter(b.makes.items()))
        for r in result["phases"]:
            r["per_sec"], r["chunks_per_sec"] = round(r["got"] / r["seconds"], 3), round(r["chunks"] / r["seconds"], 4)
        failed = list(result.get("failed") or [])
        good = all(r["per_sec"] >= ENOUGH * planned for r in result["phases"] if r["name"] in ("free", "after"))
        clean = all(not r["wrong"] and not r["lost"] for r in result["phases"])
        return {"ok": True, "elapsed_sec": round(time.perf_counter() - t0, 1), "product": product, "planned": planned, "phases": result["phases"],
                "failed": failed, "passed": good and clean and not failed, "error": None}
    finally:
        remove_dir(sandbox)


def measure_block(b: Block, stop: Callable[[], bool] | None = None) -> dict[str, Any]:
    """The check of the page, in the shape of the other pieces of the first base (`base_test.measure_bases`)."""
    r = measure_crushers(b, stop=stop)
    if not r["ok"]:
        return {"ok": False, "elapsed_sec": 0.0, "results": [], "error": r["error"]}
    real = min(p["per_sec"] for p in r["phases"] if p["name"] in ("free", "after"))
    result = {"name": b.name, "rates": [{"name": r["product"], "planned": r["planned"], "real": real}], "failed": r["failed"], "passed": r["passed"]}
    return {"ok": True, "elapsed_sec": r["elapsed_sec"], "results": [result], "error": None}
