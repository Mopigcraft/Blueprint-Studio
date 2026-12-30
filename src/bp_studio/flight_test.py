"""Ships in the real game: a platform flies its route again and again, and every leg is written down.

Two uses. `Hull` is a bare hull (hub, guns, thrusters) that is fuelled and loaded by the script: it tells what the route
throws at a ship, how fast it goes and what it burns, without a factory on board that could hide the answer. `Pasted` is a
finished ship: its materials are put in the hub as if rockets had brought them, the blueprint is pasted, the platform
builds itself, and nothing is fed in ever after. It leaves each stop when its hub holds what the schedule asks for.

Per leg: seconds, top speed, magazines and fuel used, asteroids met and shot, buildings hit and lost, and the damage the
guns did at the bow, on the sides and at the stern. For a pasted ship also what it made and the fewest magazines it had.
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
from bp_studio.game_clock import run_game
from bp_studio.oracle import _settled, _to_lua_value, find_factorio_exe
from bp_studio.procs import remove_dir

GUN, THRUSTER, HUB, NET = "gun-turret", "thruster", "space-platform-hub", "asteroid-collector"
SECOND = 60


@dataclass(frozen=True)
class Hull:
    """A full rectangle of foundation. Guns are 2x2, thrusters 4x5 in one row at the stern."""

    width: int
    height: int
    thrusters: int
    front: int  # guns along the bow
    side: int = 2  # guns on each side
    rear: int = 2  # guns at the stern, above the thrusters
    fill: float = 0.5  # how full the thrusters are kept: half gives 84% of the push for 59% of the fuel
    name: str = ""
    nets: int = 0  # collectors along the bow; the front guns then stand behind them
    side_nets: int = 0  # collectors on each side
    side_step: int = 0  # rows from the bow guns to the first side gun and on to the next; 0: evenly down the side

    @property
    def tons(self) -> float:
        return 40 + 0.2 * self.width * self.height

    def places(self) -> list[dict[str, Any]]:
        """Everything that stands on it besides the hub, by its centre; the hub's middle is 0, 0."""
        if self.thrusters * 4 > self.width:
            raise ValueError("the thrusters do not fit side by side")
        left, top = -(self.width // 2), -(self.height // 2)
        right, stern = left + self.width, top + self.height

        def along(n: int, a: int, b: int) -> list[int]:
            return [a + round((b - a - 2) * k / (n - 1)) for k in range(n)] if n > 1 else [(a + b) // 2 - 1] * n

        out: list[dict[str, Any]] = [{"name": GUN, "zone": "front", "x": x + 1, "y": top + (3 if self.nets else 1)} for x in along(self.front, left, right)]
        rows = [top + (2 if self.nets else 0) + self.side_step * (k + 1) for k in range(self.side)] if self.side_step else along(self.side + 2, top, stern - 5)[1:-1]
        for k, y in enumerate(rows):
            out += [{"name": GUN, "zone": "side", "x": left + 1, "y": y + 1, "row": k}, {"name": GUN, "zone": "side", "x": right - 1, "y": y + 1, "row": k}]
        out += [{"name": GUN, "zone": "rear", "x": x + 1, "y": stern - 6} for x in along(self.rear, left, right)]
        for k in range(self.nets):  # the back two rows on the hull, the front one over space
            x = left + 1 + round((self.width - 3) * (k + 0.5) / self.nets)
            out.append({"name": NET, "zone": "front", "x": x + 0.5, "y": top + 0.5, "way": 0})
        for k in range(self.side_nets):
            y = top + 9 + 9 * k
            out += [{"name": NET, "zone": "side", "x": left + 0.5, "y": y + 0.5, "way": 12}, {"name": NET, "zone": "side", "x": right - 0.5, "y": y + 0.5, "way": 4}]
        if self.nets or self.side_nets:
            out.append({"name": "electric-energy-interface", "x": 6, "y": 6})
        start = left + (self.width - 4 * self.thrusters) // 2
        out += [{"name": THRUSTER, "x": start + 4 * k + 2, "y": stern - 2.5} for k in range(self.thrusters)]
        return out

    def payload(self) -> dict[str, Any]:
        return {"left": -(self.width // 2), "top": -(self.height // 2), "width": self.width, "height": self.height,
                "fill": self.fill, "things": self.places()}


@dataclass(frozen=True)
class Pasted:
    """A finished ship: the blueprint string, what the rockets bring, and what the hub must hold before it leaves.

    With `start` the ship is put together over that planet and goes to the route from there, as a temporary stop of its
    schedule (which the game strikes out once the ship has left)."""

    blueprint: str
    materials: dict[str, int]
    leaves_with: dict[str, int]
    start: str = ""
    cargo: int = 0  # hub slots filled with steel once the ship stands: the player's load, and nothing else is put in

    def payload(self) -> dict[str, Any]:
        return {"blueprint": self.blueprint, "materials": self.materials, "leaves_with": self.leaves_with, "start": self.start, "cargo": self.cargo}


_CONTROL = """
local data_ = require("flight_data")
local ships, route, legs, wait, levels, last_tick = data_.ships, data_.route, data_.legs, data_.wait, data_.levels, data_.last_tick
local state, done = {}, false
local STATE = {}
for k, v in pairs(defines.space_platform_state) do STATE[v] = k end

local function build(force, i, p)
  local platform = force.create_space_platform{name = "ship" .. i, planet = route[1], starter_pack = "space-platform-starter-pack"}
  platform.apply_starter_pack(true)
  local surf = platform.surface
  local s = {p = p, platform = platform, surf = surf, failed = {}, guns = {}, zones = {}, dealt = {}, thrusters = {}, nets = {}, legs = {}, seen = {}, lost = {}, tons = 0}
  local floor = {}
  for x = p.left, p.left + p.width - 1 do for y = p.top, p.top + p.height - 1 do floor[#floor + 1] = {name = "space-platform-foundation", position = {x, y}} end end
  surf.set_tiles(floor)
  for _, t in ipairs(p.things) do
    local e = surf.create_entity{name = t.name, position = {t.x, t.y}, direction = t.way, force = force, raise_built = false}
    if not e then s.failed[#s.failed + 1] = t.name .. " at " .. t.x .. "," .. t.y
    elseif t.name == "thruster" then s.thrusters[#s.thrusters + 1] = e
    elseif t.name == "asteroid-collector" then s.nets[#s.nets + 1] = {ent = e, zone = t.zone}
    elseif t.name == "electric-energy-interface" then e.power_production = 1e6 e.electric_buffer_size = 1e8 e.energy = 1e8
    else s.guns[#s.guns + 1] = e s.zones[#s.guns] = t.zone .. (t.row and (t.row + 1) or "") s.dealt[#s.guns] = 0 end
  end
  s.tons = platform.weight / 1000
  local plan = platform.get_schedule()
  for _, place in ipairs(route) do plan.add_record{station = place, wait_conditions = {{type = "time", compare_type = "and", ticks = wait}}} end
  plan.go_to_station(2)
  return s
end

local MAG = "firearm-magazine"

local function paste(force, i, p)
  local start = p.start ~= "" and p.start or route[1]
  force.unlock_space_location(start)
  local platform = force.create_space_platform{name = "ship" .. i, planet = start, starter_pack = "space-platform-starter-pack"}
  platform.apply_starter_pack(true)
  local surf = platform.surface
  local hub = platform.hub
  local s = {p = p, platform = platform, surf = surf, failed = {}, guns = {}, zones = {}, dealt = {}, thrusters = {}, nets = {}, legs = {}, seen = {}, lost = {}, tons = 0,
    timeline = {}, built = false, total = {made = 0, fuel = 0, oxidizer = 0}}
  local inv = hub.get_inventory(defines.inventory.hub_main)
  for name, n in pairs(p.materials) do
    local put = inv.insert{name = name, count = n}
    if put < n then s.failed[#s.failed + 1] = "the hub holds only " .. put .. " of " .. n .. " " .. name end
  end
  local bag = game.create_inventory(1)
  bag.insert{name = "blueprint", count = 1}
  if bag[1].import_stack(p.blueprint) ~= 0 then s.failed[#s.failed + 1] = "the string does not import cleanly" end
  local ghosts = bag[1].build_blueprint{surface = surf, force = force, position = {0, 0}, build_mode = defines.build_mode.normal, skip_fog_of_war = false}
  s.ghosts = #ghosts
  bag.destroy()
  local plan = platform.get_schedule()
  local conditions = {}
  for name, n in pairs(p.leaves_with) do
    conditions[#conditions + 1] = {type = "item_count", compare_type = "and", condition = {first_signal = {type = "item", name = name}, comparator = ">=", constant = n}}
  end
  -- a schedule that came with the paste is kept as it is when it is the one asked for
  s.from_blueprint = plan.get_record_count()
  if start ~= route[1] or s.from_blueprint ~= #route then
    plan.clear_records()
    if start ~= route[1] then plan.add_record{station = start, temporary = true, wait_conditions = conditions} end
    for _, place in ipairs(route) do plan.add_record{station = place, wait_conditions = conditions} end
  end
  plan.go_to_station(1)
  return s
end

local function contents(inv)
  local out = {}
  for _, it in ipairs(inv.get_contents()) do out[it.name] = (out[it.name] or 0) + it.count end
  return out
end

-- Every magazine that exists on board: hub, belts, arms, guns and the assemblers' output
local function stock(s)
  local n, guns, low = 0, 0, nil
  n = n + s.platform.hub.get_inventory(defines.inventory.hub_main).get_item_count(MAG)
  for _, e in ipairs(s.surf.find_entities_filtered{type = {"transport-belt", "underground-belt"}}) do
    for k = 1, e.get_max_transport_line_index() do n = n + e.get_transport_line(k).get_item_count(MAG) end
  end
  for _, e in ipairs(s.surf.find_entities_filtered{type = "inserter"}) do
    if e.held_stack.valid_for_read and e.held_stack.name == MAG then n = n + e.held_stack.count end
  end
  for _, e in ipairs(s.surf.find_entities_filtered{type = "assembling-machine"}) do
    local out = e.get_inventory(defines.inventory.crafter_output)
    if out then n = n + out.get_item_count(MAG) end
  end
  for _, g in ipairs(s.surf.find_entities_filtered{type = "ammo-turret"}) do
    local has = g.get_inventory(defines.inventory.turret_ammo).get_item_count(MAG)
    guns = guns + has
    low = math.min(low or has, has)
  end
  return n + guns, guns, low or 0
end

local function made(s)
  local out = {made = 0, fuel = 0, oxidizer = 0}
  for _, e in ipairs(s.surf.find_entities_filtered{type = "assembling-machine"}) do
    local recipe = e.get_recipe()
    local name = recipe and recipe.name
    if name == MAG then out.made = out.made + e.products_finished
    elseif name == "thruster-fuel" then out.fuel = out.fuel + 75 * e.products_finished
    elseif name == "thruster-oxidizer" then out.oxidizer = out.oxidizer + 75 * e.products_finished end
  end
  return out
end

local function statuses(s)
  local names = {}
  for k, v in pairs(defines.entity_status) do names[v] = k end
  local out = {}
  for _, e in ipairs(s.surf.find_entities_filtered{type = {"assembling-machine", "furnace", "asteroid-collector", "thruster", "inserter"}}) do
    local key = e.name .. ": " .. tostring(names[e.status])
    if e.type == "assembling-machine" then local r = e.get_recipe() key = (r and r.name or e.name) .. ": " .. tostring(names[e.status]) end
    out[key] = (out[key] or 0) + 1
  end
  return out
end

-- What the machines drew in the last minute and what the panels could give, in kilowatts, by kind
local function power(s)
  local net = s.surf.global_electric_network_statistics
  local out = {}
  if not net then return out end
  for name in pairs(net.input_counts) do
    out[name] = math.floor(net.get_flow_count{name = name, category = "input", precision_index = defines.flow_precision_index.one_minute, count = false} * 60 / 1000)
  end
  local made = 0
  for name in pairs(net.output_counts) do
    made = made + net.get_flow_count{name = name, category = "output", precision_index = defines.flow_precision_index.one_minute, count = false} * 60 / 1000
  end
  out.given = math.floor(made)
  return out
end

local function zone_of(s, g)
  local y = g.position.y
  if y < s.bow + 4 then return "front" elseif y > s.stern - 6 then return "rear" end
  return "side"
end

local function watch(s, tick)
  local hub = s.platform.hub
  if not hub then return end
  if not s.built then
    if tick %% 60 ~= 0 then return end
    local left = s.surf.count_entities_filtered{name = {"entity-ghost", "tile-ghost", "item-request-proxy"}}
    if left == 0 then
      s.built, s.left, s.missing = tick / 60, 0, nil
      if s.p.cargo > 0 then s.cargo = s.platform.hub.get_inventory(defines.inventory.hub_main).insert{name = "steel-plate", count = 100 * s.p.cargo} / 100 end
      s.tons = s.platform.weight / 1000
      s.thrusters = s.surf.find_entities_filtered{type = "thruster"}
      local ys = {}
      for _, g in ipairs(s.surf.find_entities_filtered{type = "ammo-turret"}) do ys[#ys + 1] = g.position.y end
      table.sort(ys)
      s.bow, s.stern = ys[1] or 0, ys[#ys] or 0
    else
      s.left, s.missing = left, {}
      for _, g in ipairs(s.surf.find_entities_filtered{name = {"entity-ghost", "tile-ghost", "item-request-proxy"}}) do
        local key = g.name == "item-request-proxy" and "modules" or g.ghost_name
        s.missing[key] = (s.missing[key] or 0) + 1
      end
    end
  end
  if tick %% 60 ~= 0 then return end
  local all, guns, low = stock(s)
  local now_ = made(s)
  local in_hub = hub.get_inventory(defines.inventory.hub_main).get_item_count(MAG)
  local leg = s.leg
  if leg and s.built then
    if not leg.from_stock then leg.from_stock, leg.from_made = all, now_ end
    leg.magazines = now_.made - leg.from_made.made + leg.from_stock - all
    leg.made = now_.made - leg.from_made.made
    leg.fuel = now_.fuel - leg.from_made.fuel
    leg.oxidizer = now_.oxidizer - leg.from_made.oxidizer
    leg.low_guns = math.min(leg.low_guns or guns, guns)
    leg.low_gun = math.min(leg.low_gun or low, low)
    leg.low_hub = math.min(leg.low_hub or in_hub, in_hub)
    local room = hub.get_inventory(defines.inventory.hub_main).count_empty_stacks()
    leg.low_room = math.min(leg.low_room or room, room)
    for _, g in ipairs(s.surf.find_entities_filtered{type = "ammo-turret"}) do
      local id, z = g.unit_number, zone_of(s, g)
      local d = g.damage_dealt - (s.dealt[id] or 0)
      s.dealt[id] = g.damage_dealt
      leg.dealt[z] = (leg.dealt[z] or 0) + d
    end
    for _, a in ipairs(s.surf.find_entities_filtered{type = "asteroid"}) do
      local id = script.register_on_object_destroyed(a)
      if not s.seen[id] then s.seen[id] = true leg.met[a.name] = (leg.met[a.name] or 0) + 1 end
    end
  end
  if tick %% 1800 == 0 then
    local fill = {}
    for _, t in ipairs(s.thrusters) do
      for k = 1, 2 do local has = t.get_fluid(k) fill[k] = math.floor(has and has.amount or 0) end
    end
    s.timeline[#s.timeline + 1] = {t = tick / 60, state = STATE[s.platform.state], at = s.platform.space_location and s.platform.space_location.name or "",
      left = s.left, missing = s.missing, built = s.built, hub = contents(hub.get_inventory(defines.inventory.hub_main)), guns = guns, magazines = all, made = now_, fill = fill,
      speed = math.abs(s.platform.speed) * 60, statuses = statuses(s), power = power(s)}
  end
end

local function fresh(kind, tick) return {kind = kind, from = tick, magazines = 0, fuel = 0, top = 0, met = {}, shot = {}, hits = 0, damage = 0, tiles = 0, dead = 0, dealt = {}, peak = {}, caught = {}} end

script.on_init(function()
  local force = game.forces.player
  force.enable_all_recipes()
  force.unlock_space_platforms()
  -- whoever can make a bulk inserter has this research, and with it the arm takes two at a time
  for _, s in ipairs(ships) do if s.materials and s.materials["bulk-inserter"] then force.technologies["bulk-inserter"].researched = true end end
  for _, place in ipairs(route) do force.unlock_space_location(place) end
  for name, level in pairs(levels) do
    for k = 1, level do local t = force.technologies[name .. "-" .. k] if t then t.researched = true end end
  end
  for i, p in ipairs(ships) do state[i] = p.blueprint and paste(force, i, p) or build(force, i, p) end
end)

local function ship_of(surf) for _, s in ipairs(state) do if s.surf == surf then return s end end end

script.on_event(defines.events.on_entity_damaged, function(e)
  if not e.entity.valid or e.entity.type == "asteroid" then return end
  local s = ship_of(e.entity.surface)
  if s and s.leg then s.leg.hits = s.leg.hits + 1 s.leg.damage = s.leg.damage + e.final_damage_amount end
end)

script.on_event(defines.events.on_entity_died, function(e)
  local s = ship_of(e.entity.surface)
  if not s or not s.leg then return end
  local n = e.entity.name
  if e.entity.type == "asteroid" then
    if e.cause and e.cause.valid and e.cause.type == "ammo-turret" then s.leg.shot[n] = (s.leg.shot[n] or 0) + 1 end
  else
    s.leg.dead = s.leg.dead + 1 s.lost[n] = (s.lost[n] or 0) + 1
    if s.p.blueprint and #(s.deaths or {}) < 60 then
      s.deaths = s.deaths or {}
      local ammo = {}
      for _, g in ipairs(s.surf.find_entities_filtered{type = "ammo-turret"}) do ammo[#ammo + 1] = math.floor(g.position.x) .. "," .. math.floor(g.position.y) .. ":" .. g.get_inventory(defines.inventory.turret_ammo).get_item_count("firearm-magazine") end
      s.deaths[#s.deaths + 1] = string.format("%%.0f %%s %%.1f,%%.1f by %%s guns %%s", (game.tick - s.leg.from) / 60, n, e.entity.position.x, e.entity.position.y, e.cause and e.cause.valid and e.cause.name or "?", table.concat(ammo, " "))
    end
  end
end)

local function finish()
  done = true
  local out = {}
  for i, s in ipairs(state) do
    if s.p.blueprint and s.leg then s.leg.seconds = (game.tick - s.leg.from) / 60 end
    out[i] = {failed = s.failed, legs = s.legs, lost = s.lost, tons = s.tons, alive = s.platform.valid and s.platform.hub ~= nil,
      built = s.built, left = s.left, from_blueprint = s.from_blueprint, cargo = s.cargo, map_seed = game.surfaces[1].map_gen_settings.seed, deaths = s.deaths, timeline = s.timeline, unfinished = s.p.blueprint and s.leg or nil}
  end
  helpers.write_file("flight_result.json", helpers.table_to_json(out), false)
end

script.on_event(defines.events.on_tick, function(ev)
  if done or ev.tick == 0 then return end
  local flying = 0
  for _, s in ipairs(state) do
    if s.platform.valid and #s.legs < legs then
      flying = flying + 1
      local now = STATE[s.platform.state]
      local kind = now == "on_the_path" and "flight" or "orbit"
      if not s.leg or s.leg.kind ~= kind then
        if s.leg then s.leg.seconds = (ev.tick - s.leg.from) / 60 s.leg.tiles = #s.platform.damaged_tiles - (s.tiles or 0) s.tiles = #s.platform.damaged_tiles s.legs[#s.legs + 1] = s.leg end
        s.leg = fresh(kind, ev.tick)
        s.leg.at = s.platform.space_location and s.platform.space_location.name or ""
        s.leg.state = now
      end
      s.leg.top = math.max(s.leg.top, math.abs(s.platform.speed) * 60)
      if s.p.blueprint then watch(s, ev.tick) end
      if not s.p.blueprint and ev.tick %% 5 == 0 then
        for _, t in ipairs(s.thrusters) do
          if t.valid then
            for k, fluid in ipairs({"thruster-fuel", "thruster-oxidizer"}) do
              local has = t.get_fluid(k)
              local want = s.p.fill * 1000
              if not has or has.amount < want then
                if k == 1 then s.leg.fuel = s.leg.fuel + want - (has and has.amount or 0) end
                t.set_fluid(k, {name = fluid, amount = want})
              end
            end
          end
        end
      end
      if not s.p.blueprint and ev.tick %% 60 == 0 then
        local now_ = {}
        for k, g in ipairs(s.guns) do
          if g.valid then
            local z, d = s.zones[k], g.damage_dealt - s.dealt[k]
            s.dealt[k] = g.damage_dealt
            s.leg.dealt[z] = (s.leg.dealt[z] or 0) + d
            now_[z] = (now_[z] or 0) + d
            local inv = g.get_inventory(defines.inventory.turret_ammo)
            local short = 10 - inv.get_item_count("firearm-magazine")
            if short > 0 then s.leg.magazines = s.leg.magazines + inv.insert{name = "firearm-magazine", count = short} end
          end
        end
        for z, d in pairs(now_) do s.leg.peak[z] = math.max(s.leg.peak[z] or 0, d) end  -- the busiest second
        for _, n in ipairs(s.nets) do
          if n.ent.valid then
            local inv = n.ent.get_inventory(defines.inventory.asteroid_collector_output)
            for _, it in ipairs(inv.get_contents()) do local key = n.zone .. " " .. it.name s.leg.caught[key] = (s.leg.caught[key] or 0) + it.count end
            inv.clear()
          end
        end
        for _, a in ipairs(s.surf.find_entities_filtered{type = "asteroid"}) do
          local id = script.register_on_object_destroyed(a)
          if not s.seen[id] then s.seen[id] = true s.leg.met[a.name] = (s.leg.met[a.name] or 0) + 1 end
        end
      end
    end
  end
  if flying == 0 or ev.tick >= last_tick then finish() end
end)
"""


def fly(ships: list[Hull | Pasted], route: tuple[str, str] = ("nauvis", "fulgora"), trips: int = 4, wait_sec: int = 30, damage: int = 5, speed: int = 5,
        seed: int | None = None, timeout_sec: float = 1200.0, stop: Callable[[], bool] | None = None, game_sec: float | None = None) -> dict[str, Any]:
    """All ships at once in one game, each on a surface of its own, so each meets asteroids of its own.

    `trips` flights one way; `damage` and `speed` are the levels of physical damage and shooting speed. A game writes its
    result when every ship is through or destroyed, or after `game_sec` seconds of game time (for pasted ships, which
    stand still for ever when their factory does not fill them)."""
    exe = find_factorio_exe()
    if exe is None:
        return {"ok": False, "ships": [], "error": "Factorio.exe not found on this machine."}
    t0 = time.perf_counter()
    payload = {"ships": [s.payload() for s in ships], "route": list(route), "legs": 2 * trips, "wait": wait_sec * SECOND,
               "levels": {"physical-projectile-damage": damage, "weapon-shooting-speed": speed}}
    # a ship that never gets there must not run for ever
    ticks = int(game_sec * SECOND) if game_sec else trips * (400 + wait_sec) * SECOND
    payload["last_tick"] = ticks
    sandbox = Path(tempfile.mkdtemp(prefix="bp_oracle_"))
    try:
        (sandbox / "mods").mkdir(parents=True)
        names = ("base", "elevated-rails", "quality", "space-age")
        (sandbox / "mods" / "mod-list.json").write_text(json.dumps({"mods": [{"name": n, "enabled": True} for n in names]}), encoding="utf-8")
        scenario = sandbox / "scenarios" / "bp_flight"
        scenario.mkdir(parents=True)
        (scenario / "flight_data.lua").write_text("return " + _to_lua_value(payload) + "\n", encoding="utf-8")
        (scenario / "control.lua").write_text(_CONTROL % {} + game_clock.LUA, encoding="utf-8")
        ini = sandbox / "config.ini"
        ini.write_text(f"[path]\nread-data=__PATH__executable__\\..\\..\\data\nwrite-data={sandbox.as_posix()}\n", encoding="utf-8")
        out = sandbox / "script-output" / "flight_result.json"
        cmd = [str(exe), "--config", str(ini), "--mod-directory", str(sandbox / "mods"), "--disable-audio", "--test-scenario", "bp_flight",
               "--test-ticks", str(ticks + 5)]
        if seed is not None:  # the map's seed also drives which asteroids come
            cmd += ["--map-gen-seed", str(seed)]
        proc = run_game(cmd, sandbox, ticks, timeout_sec, lambda: (out.is_file() and _settled(out)) or bool(stop and stop()))
        if not out.is_file():
            tail = (proc.stdout or proc.stderr or "")[-2500:] if proc else "stopped"
            return {"ok": False, "ships": [], "error": tail, "elapsed_sec": round(time.perf_counter() - t0, 1)}
        return {"ok": True, "ships": json.loads(out.read_text(encoding="utf-8")), "error": None, "elapsed_sec": round(time.perf_counter() - t0, 1)}
    finally:
        remove_dir(sandbox)
