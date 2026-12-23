"""Records single inserters in Factorio tick by tick, for the rules of the simulator -> benchmarks/sim/arms.json

Each one stands alone: from a chest to a chest, from a belt to a chest (the belt moving or standing full, along or across
the arm) and from a chest to a belt. Kept: things moved a second and the ticks at which the hand got or lost something.
"""

from __future__ import annotations

import json
from pathlib import Path
import tempfile

from bp_studio.catalog import RESEARCH
from bp_studio.oracle import _to_lua_value, find_factorio_exe
from bp_studio.procs import GAMES, remove_dir, run_stoppable

OUT = Path(__file__).resolve().parents[1] / "benchmarks" / "sim" / "arms.json"
ARMS = ("inserter", "long-handed-inserter", "fast-inserter", "bulk-inserter", "stack-inserter")
BELTS = {"transport-belt": "loader", "fast-transport-belt": "fast-loader", "express-transport-belt": "express-loader", "turbo-transport-belt": "turbo-loader"}
START, END = 1_200, 8_400

LUA = """
local tests = require("tests")
local S = {start}
local E = {end}
script.on_init(function()
  local f = game.forces["player"]
  f.inserter_stack_size_bonus = {stack}
  f.bulk_inserter_capacity_bonus = {bulk}
  f.belt_stack_size_bonus = {belt_stack}
  local s = game.create_surface("arms", {width = 200, height = 2000, default_enable_all_autoplace_controls = false})
  s.always_day = true
  s.request_to_generate_chunks({0, 0}, 32)
  s.force_generate_chunk_requests()
  local tiles = {}
  for x = -12, 30 do for y = -12, #tests * 12 + 12 do tiles[#tiles + 1] = {name = "lab-dark-1", position = {x, y}} end end
  s.set_tiles(tiles)
  for _, e in pairs(s.find_entities_filtered{type = {"tree", "simple-entity", "cliff"}}) do e.destroy() end
  storage.t = {}
  for i, t in ipairs(tests) do
    local st = {id = t.id, log = {}, n = 0, last = 0}
    local y0 = i * 12
    s.create_entity{name = "electric-energy-interface", position = {-6, y0}, force = f}
    s.create_entity{name = "substation", position = {3, y0 - 5}, force = f}
    for _, e in ipairs(t.entities) do
      local ent = s.create_entity{name = e.name, position = {e.x + 0.5 + (e.sx or 0), y0 + e.y + 0.5 + (e.sy or 0)}, direction = e.direction or 0, type = e.type, force = f}
      if not ent then error("cannot place " .. e.name .. " in " .. t.id) end
      if e.fill then ent.set_infinity_container_filter(1, {name = "iron-plate", count = 1000, mode = "at-least"}) end
      if e.role == "arm" then st.arm = ent elseif e.role == "sink" then st.sink = ent end
    end
    if string.find(t.id, "|moving-chest|", 1, true) then
      st.belt = s.find_entities_filtered{position = {6.5, y0 + (string.find(t.id, "long", 1, true) and 2 or 1) + 0.5}, type = "transport-belt"}[1]
      st.path = {}
    end
    storage.t[i] = st
  end
end)
script.on_event(defines.events.on_tick, function(ev)
  for _, st in ipairs(storage.t or {}) do
    local inv = st.sink.get_inventory(defines.inventory.chest)
    if ev.tick % 60 == 0 then
      if ev.tick > S and ev.tick <= E then st.n = st.n + inv.get_item_count() end
      inv.clear()
    end
    if st.path and ev.tick > S and ev.tick <= S + 150 then
      local p, row = st.arm.held_stack_position, {}
      for l = 1, 2 do
        local here = {}
        for _, c in pairs(st.belt.get_transport_line(l).get_detailed_contents()) do here[#here + 1] = {c.unique_id, math.floor(c.position * 1000) / 1000} end
        row[l] = here
      end
      local h = st.arm.held_stack.valid_for_read and st.arm.held_stack.count or 0
      st.path[#st.path + 1] = {h, math.floor((p.x - st.arm.position.x) * 1000) / 1000, math.floor((p.y - st.arm.position.y) * 1000) / 1000, row}
    end
    if ev.tick > S and ev.tick <= S + 400 then
      local h = st.arm.held_stack.valid_for_read and st.arm.held_stack.count or 0
      if h ~= st.last then
        local p = st.arm.held_stack_position
        st.log[#st.log + 1] = {ev.tick - S, h, math.floor((p.x - st.arm.position.x) * 1000) / 1000, math.floor((p.y - st.arm.position.y) * 1000) / 1000}
        st.last = h
      end
    end
  end
  if ev.tick == E then
    local out = {}
    for _, st in ipairs(storage.t) do out[#out + 1] = {id = st.id, rate = st.n / ((E - S) / 60), log = st.log, path = st.path} end
    helpers.write_file("arms.json", helpers.table_to_json(out), false)
  end
end)
"""


def tests() -> list[dict]:
    out = []
    for arm in ARMS:
        r = 2 if arm.startswith("long") else 1
        # The arm at (6, 0) takes from the south (direction 8) and gives to the north
        def add(kind: str, ents: list[dict]) -> None:
            out.append({"id": f"{arm}|{kind}", "entities": [{"name": arm, "x": 6, "y": 0, "direction": 8, "role": "arm"}, *ents]})

        source, sink = {"name": "infinity-chest", "x": 6, "y": r, "fill": True}, {"name": "steel-chest", "x": 6, "y": -r, "role": "sink"}
        add("chest-chest", [source, sink])
        for belt, loader in BELTS.items():
            def line(y: int, end: str | None) -> list[dict]:
                ents = [{"name": belt, "x": x, "y": y, "direction": 4} for x in range(3, 10)]
                if end:
                    ents += [{"name": loader, "x": 10, "y": y, "sx": 0.5, "direction": 4, "type": "input"}, {"name": "steel-chest", "x": 12, "y": y, "role": end}]
                return ents

            feed = lambda y: [{"name": "infinity-chest", "x": 0, "y": y, "fill": True}, {"name": loader, "x": 1, "y": y, "sx": 0.5, "direction": 4, "type": "output"}]  # noqa: E731
            void = {"name": "infinity-chest", "x": 12, "y": r}
            add(f"moving-chest|{belt}", [*feed(r), *line(r, None), {"name": loader, "x": 10, "y": r, "sx": 0.5, "direction": 4, "type": "input"}, {**void, "void": True}, sink])
            add(f"standing-chest|{belt}", [*feed(r), *line(r, None), sink])
            add(f"head-chest|{belt}", [*[{"name": "infinity-chest", "x": 6, "y": r + 7, "fill": True}, {"name": loader, "x": 6, "y": r + 5, "sy": 0.5, "direction": 0, "type": "output"}], *[{"name": belt, "x": 6, "y": y, "direction": 0} for y in range(r, r + 5)], sink])
            add(f"chest-belt|{belt}", [source, *line(-r, "sink")])
    return out


def record(stage: str) -> list[dict]:
    res = RESEARCH[stage]
    box = Path(tempfile.mkdtemp(prefix="bp_oracle_"))
    try:
        (box / "mods").mkdir()
        (box / "mods" / "mod-list.json").write_text(json.dumps({"mods": [{"name": n, "enabled": True} for n in ("base", "elevated-rails", "quality", "space-age")]}), encoding="utf-8")
        scen = box / "scenarios" / "arms"
        scen.mkdir(parents=True)
        (scen / "tests.lua").write_text("return " + _to_lua_value(tests()), encoding="utf-8")
        lua = LUA
        for k, x in {"start": START, "end": END, "stack": res.stack, "bulk": res.bulk, "belt_stack": res.belt_stack}.items():
            lua = lua.replace("{" + k + "}", str(x))
        # an infinity chest that swallows: everything that comes in goes
        lua = lua.replace("if e.fill then", "if e.void then ent.remove_unfiltered_items = true end\n      if e.fill then")
        (scen / "control.lua").write_text(lua, encoding="utf-8")
        (box / "config.ini").write_text("[path]\nread-data=__PATH__executable__\\..\\..\\data\nwrite-data=" + str(box).replace("\\", "/") + "\n", encoding="utf-8")
        got = box / "script-output" / "arms.json"

        def done() -> bool:
            try:
                return bool(json.loads(got.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                return False

        proc = run_stoppable([str(find_factorio_exe()), "--config", str(box / "config.ini"), "--mod-directory", str(box / "mods"), "--disable-audio", "--test-scenario", "arms", "--test-ticks", str(END + 5)], 240.0, done, limit=GAMES)
        if not got.is_file():
            raise RuntimeError(((proc.stdout or "") + (proc.stderr or ""))[-1800:] if proc else "stopped")
        return json.loads(got.read_text(encoding="utf-8"))
    finally:
        remove_dir(box)


if __name__ == "__main__":
    from concurrent.futures import ThreadPoolExecutor

    stages = ("early", "blue", "space")
    with ThreadPoolExecutor(3) as pool:
        OUT.write_text(json.dumps(dict(zip(stages, pool.map(record, stages)))), encoding="utf-8")
