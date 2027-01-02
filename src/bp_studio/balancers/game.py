"""Belts and splitters measured in Factorio itself, from the same description the simulator takes (`tiles.sim_spec`).

Many of them in one run, one below another. Entries get as much as the belt takes, the exits named are emptied all the
time, every other belt end just fills up. The answer is in belts per entry and exit, like `check.simulate` gives it.
"""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
from typing import Any

from bp_studio import game_clock
from bp_studio.catalog import BELTS
from bp_studio.game_clock import run_game
from bp_studio.oracle import _to_lua_value, find_factorio_exe
from bp_studio.procs import remove_dir

LUA = r"""
local data = require("balancer_data")
local WARMUP, MEASURE, EVERY = data.warmup, data.measure, data.every
local DIRS = {[0] = defines.direction.north, defines.direction.east, defines.direction.south, defines.direction.west}

local function setup()
  local surf = game.create_surface("belts", {default_enable_all_autoplace_controls = false})
  surf.generate_with_lab_tiles = true
  local y0 = 0
  storage.jobs = {}
  for j, job in ipairs(data.jobs) do
    surf.request_to_generate_chunks({job.width / 2, y0 + job.height / 2}, math.ceil(math.max(job.width, job.height) / 64) + 1)
    surf.force_generate_chunk_requests()
    -- Pasted as a player would: put down one by one, the game may turn an underground belt round
    local list = {}
    for i, b in ipairs(job.belts) do
      list[i] = {entity_number = i, name = b.name, position = {b.x + b.w / 2, b.y + b.h / 2}, direction = DIRS[b.dir],
        type = b.kind == "under" and (b.enter and "input" or "output") or nil, input_priority = b.input_priority, output_priority = b.output_priority,
        filter = b.filter and {name = b.filter, quality = "normal", comparator = "="} or nil}
    end
    local bag = game.create_inventory(1)
    bag.insert({name = "blueprint", count = 1})
    bag[1].set_blueprint_entities(list)
    local dx, dy = 0, y0
    local ghosts
    local ox, oy  -- where it landed: a paste moved by whole tiles can still land a tile aside, so this is read, not assumed
    for try = 1, 2 do  -- the first time only to see where it lands
      ghosts = bag[1].build_blueprint({surface = surf, force = "player", position = {dx, dy}, build_mode = defines.build_mode.forced, skip_fog_of_war = false})
      local x1, y1 = 1e9, 1e9
      for _, g in ipairs(ghosts) do x1, y1 = math.min(x1, g.bounding_box.left_top.x), math.min(y1, g.bounding_box.left_top.y) end
      ox, oy = math.floor(x1), math.floor(y1)
      dx, dy = dx - ox, dy + y0 - oy
      if try == 1 then for _, g in ipairs(ghosts) do g.destroy() end end
    end
    bag.destroy()
    assert(#ghosts == #job.belts, "pasted only " .. #ghosts .. " of " .. #job.belts)
    for _, g in ipairs(ghosts) do g.revive() end
    local at = {}
    for _, b in ipairs(job.belts) do
      local e = surf.find_entities_filtered({position = {ox + b.x + 0.5, oy + b.y + 0.5}, name = b.name})[1]
      assert(e, "cannot place " .. b.name)
      assert(b.kind ~= "under" or e.belt_to_ground_type == (b.enter and "input" or "output"), "the game turned an underground belt round")
      for x = b.x, b.x + b.w - 1 do
        for y = b.y, b.y + b.h - 1 do at[x .. "," .. y] = e end
      end
    end
    local state = {feeds = {}, exits = {}}
    for _, f in ipairs(job.feeds) do
      for lane = 1, 2 do
        if f.lane == 0 or f.lane == lane then
          table.insert(state.feeds, {e = at[f.x .. "," .. f.y], lane = lane, count = 0, x = f.x, y = f.y})
        end
      end
    end
    for _, x in ipairs(job.exits) do
      for lane = 1, 2 do table.insert(state.exits, {e = at[x.x .. "," .. x.y], lane = lane, count = 0, x = x.x, y = x.y}) end
    end
    storage.jobs[j] = state
    y0 = y0 + job.height + 12  -- further than any tunnel reaches, or one that stands open would join the next layout
  end
end

script.on_event(defines.events.on_tick, function(ev)
  if not storage.jobs then setup() end
  local counting, look, empty = ev.tick > WARMUP, ev.tick % EVERY == 0, ev.tick % (2 * EVERY) == 0 or EVERY == 1
  for _, job in ipairs(look and storage.jobs or {}) do
    for _, f in ipairs(job.feeds) do
      local line = f.e.get_transport_line(f.lane)
      if line.can_insert_at_back() then
        line.insert_at_back({name = "iron-plate", count = 1})
        if counting then f.count = f.count + 1 end
      end
    end
    for _, x in ipairs(empty and job.exits or {}) do
      local line = x.e.get_transport_line(x.lane)
      local n = #line
      if n > 0 then
        if counting then x.count = x.count + line.get_item_count() end
        line.clear()
      end
    end
  end
  if ev.tick == WARMUP + MEASURE then
    local out = {}
    for j, job in ipairs(storage.jobs) do
      local function plain(list)
        local r = {}
        for i, p in ipairs(list) do r[i] = {x = p.x, y = p.y, lane = p.lane, count = p.count} end
        return r
      end
      out[j] = {feeds = plain(job.feeds), exits = plain(job.exits)}
    end
    helpers.write_file("balancer_result.json", helpers.table_to_json(out), false)
  end
end)
"""


def measure(specs: list[dict[str, Any]], tier: str = "transport-belt", warmup: int = 9000, ticks: int = 3600, timeout: float = 600.0,
            every: int = 1) -> list[dict[tuple[int, int, int], float]]:
    """For every spec: (x, y, lane 1 or 2) of its entries and exits -> belts that went in or out there.

    `every`: ticks between two looks at the entries; with turbo belts 2 is exactly one thing on a lane, and half the work."""
    jobs = [{
        "belts": s["belts"], "feeds": s["feeds"], "exits": s["exits"],
        "width": max(b["x"] + b["w"] for b in s["belts"]), "height": max(b["y"] + b["h"] for b in s["belts"]),
    } for s in specs]
    sandbox = Path(tempfile.mkdtemp(prefix="bp_balancer_"))
    try:
        mods = sandbox / "mods"
        mods.mkdir()
        (mods / "mod-list.json").write_text(json.dumps({"mods": [{"name": n, "enabled": True} for n in ("base", "elevated-rails", "quality", "space-age")]}), encoding="utf-8")
        scenario = sandbox / "scenarios" / "bp_balancer"
        scenario.mkdir(parents=True)
        (scenario / "balancer_data.lua").write_text("return " + _to_lua_value({"warmup": warmup, "measure": ticks, "every": every, "jobs": jobs}) + "\n", encoding="utf-8")
        (scenario / "control.lua").write_text(LUA + game_clock.LUA, encoding="utf-8")
        ini = sandbox / "config.ini"
        ini.write_text(f"[path]\nread-data=__PATH__executable__\\..\\..\\data\nwrite-data={str(sandbox).replace(chr(92), '/')}\n", encoding="utf-8")
        total = warmup + ticks + 5
        cmd = [str(find_factorio_exe()), "--config", str(ini), "--mod-directory", str(mods), "--disable-audio", "--test-scenario", "bp_balancer", "--test-ticks", str(total)]
        result = sandbox / "script-output" / "balancer_result.json"

        def written() -> bool:
            try:
                json.loads(result.read_text(encoding="utf-8"))
                return True
            except (OSError, ValueError):
                return False

        done = run_game(cmd, sandbox, total, timeout, written)
        if not written():
            raise RuntimeError("Factorio gave no answer: " + ((done.stdout or "")[-1500:] if done else "stopped"))
        raw = json.loads(result.read_text(encoding="utf-8"))
    finally:
        remove_dir(sandbox)
    lane = BELTS[tier].items_per_sec * ticks / 60
    return [{(p["x"], p["y"], p["lane"]): p["count"] / lane for side in ("feeds", "exits") for p in job[side]} for job in raw]
