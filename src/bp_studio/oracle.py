"""True Factorio 2.1 Headless Batch Oracle (Option 4B).

Runs up to N blueprints simultaneously inside the user's real local Factorio 2.1 + Space Age
engine (`factorio.exe --test-scenario`) in a 100% isolated temporary `--config` sandbox
(NEVER touches `%APPDATA%/Factorio`), measuring ground-truth steady-state items/s,
per-machine working status, power grid connectivity, and entity placement validity.
"""

from __future__ import annotations

from collections.abc import Callable
import json
import math
import os
from pathlib import Path
import tempfile
import time
from typing import Any

from bp_studio.catalog import SILO, SILO_CYCLE, STAYS, rocket_parts_required, BELTS, MODULES, Research, get_recipe, research_of, spoil_ticks, stack_in
from bp_studio.models import BlueprintVariant, Direction21, PlacedEntity, StudioConfig
from bp_studio.multi import all_reach, is_multi, orders_of, planned_rates, target_items
from bp_studio.chance import one_throw
from bp_studio.planner import WASTE, _short
from bp_studio import game_clock
from bp_studio.game_clock import run_game
from bp_studio.procs import remove_dir

UNDERGROUND_NAMES = {s.underground_name for s in BELTS.values()}
BELT_NAMES = {s.belt_name for s in BELTS.values()}

DEFAULT_FACTORIO_PATHS = [
    Path(r"C:\Program Files (x86)\Steam\steamapps\common\Factorio\bin\x64\factorio.exe"),
    Path(r"C:\Program Files\Steam\steamapps\common\Factorio\bin\x64\factorio.exe"),
    Path(r"C:\Program Files\Factorio\bin\x64\factorio.exe"),
]


def find_factorio_exe() -> Path | None:
    if os.environ.get("BP_STUDIO_NO_GAME"):  # everything is then told by the simulator (`mcp_server --no-game`)
        return None
    env_p = os.environ.get("FACTORIO_EXE")
    if env_p and Path(env_p).is_file():
        return Path(env_p)
    for p in DEFAULT_FACTORIO_PATHS:
        if p.is_file():
            return p
    # Steam libraries on other drives (libraryfolders.vdf) and the game from factorio.com: next to the data the icons use
    from bp_studio.icons import _detect_factorio_data_dir

    data = _detect_factorio_data_dir()
    for p in ([data.parent / "bin" / "x64" / "factorio.exe"] if data else []) + [Path(r"C:\Program Files\Factorio\bin\x64\factorio.exe")]:
        if p.is_file():
            return p
    return None


def oracle_available() -> bool:
    return find_factorio_exe() is not None


def game_check() -> dict[str, Any]:
    """What the player has (1.0.0): the game's version and whether Space Age is there, so the page can say what will not
    work instead of failing later. problem: None, "no_game", "version" (not 2.1) or "no_space_age"."""
    exe = find_factorio_exe()
    if exe is None:
        return {"found": False, "version": "", "space_age": False, "problem": "no_game"}
    data = exe.parents[2] / "data"
    version = ""
    try:
        version = str(json.loads((data / "base" / "info.json").read_text(encoding="utf-8")).get("version", ""))
    except (OSError, ValueError):
        pass
    space_age = (data / "space-age" / "info.json").is_file()
    problem = None
    if version and not version.startswith("2.1."):
        problem = "version"
    elif not space_age:
        problem = "no_space_age"
    return {"found": True, "version": version, "space_age": space_age, "problem": problem}


def over_tunnel(sign: PlacedEntity, at: dict[tuple[int, int], PlacedEntity]) -> bool:
    """Does this panel stand over the tunnel through which its line comes in? Then the entry is on its left, on the edge."""
    ends = [at.get((sign.x + dx, sign.y)) for dx in (-1, 1)]
    if sign.x != 1 or any(e is None or e.name not in {*UNDERGROUND_NAMES, "pipe-to-ground"} for e in ends):
        return False
    a, b = ends
    if a.name == "pipe-to-ground":
        return a.direction == Direction21.WEST and b.direction == Direction21.EAST
    return a.direction == b.direction == Direction21.EAST and a.io_type == "input" and b.io_type == "output"


def _detect_io_ports(
    variant: BlueprintVariant,
    cfg: StudioConfig,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Identify raw input entry tiles (top edge / left of signpost) and East output exit tiles."""
    raw_inputs: list[dict[str, Any]] = []
    outputs: list[dict[str, Any]] = []

    raw_set = set(variant.raw_inputs_per_sec.keys())
    rec = get_recipe(cfg.target_recipe)
    target_item = rec.results[0][0] if rec.results else cfg.target_recipe
    target_type = rec.results[0][2] if rec.results else "item"
    out_set = set(target_items(cfg)) | set(variant.byproducts_per_sec.keys())

    # Index belts/pipes by (x, y)
    belt_at: dict[tuple[int, int], PlacedEntity] = {}
    pipe_at: dict[tuple[int, int], PlacedEntity] = {}
    for e in variant.entities:
        if e.name in BELT_NAMES or e.name in UNDERGROUND_NAMES:
            belt_at[(e.x, e.y)] = e
        elif e.name in ("pipe", "pipe-to-ground"):
            pipe_at[(e.x, e.y)] = e

    used_in_tiles: set[tuple[int, int]] = set()
    used_out_tiles: set[tuple[int, int]] = set()

    # 1. Match signposts (`display-panel` with icon_name) to their adjacent belt or pipe!
    signposts = [e for e in variant.entities if e.name == "display-panel" and e.icon_name]
    for sp in signposts:
        iname = sp.icon_name or ""
        itype = sp.icon_type or "item"
        lookup = pipe_at if itype == "fluid" else belt_at

        # Classify raw input vs output based on position & DAG sets
        # nutrients can be both what comes in (fuel) and what goes out: then the side tells them apart
        is_raw = iname in raw_set and (sp.y <= 2 and iname not in out_set or sp.x < variant.tile_width // 2)
        is_out = iname in out_set and not is_raw

        # Search 4 orthogonal neighbors (E first for top-left raw header, then S, W, N)
        # A panel on the left wall stands right above its entry.
        below = lookup.get((sp.x, sp.y + 1))
        enters = below is not None and below.direction == Direction21.EAST
        sides = ((0, 1), (1, 0), (-1, 0), (0, -1)) if sp.x == 0 and (sp.y > 0 or enters) else ((1, 0), (0, 1), (-1, 0), (0, -1))
        around = [(sp.x + dx, sp.y + dy) for dx, dy in sides]
        if is_raw and over_tunnel(sp, lookup):
            around = [(sp.x - 1, sp.y)]
        around = [c for c in around if c in lookup and (itype != "fluid" or lookup[c].fluid_name in (None, iname))]
        if not around:
            continue
        # An output leaves on the East edge; a neighbor further west, or one not going east, can be another item's belt.
        if is_out and sp.x == variant.tile_width - 1 and (sp.x, sp.y + 1) in around and (sp.x, sp.y + 1) not in used_out_tiles:
            adj_tile = (sp.x, sp.y + 1)
        else:
            adj_tile = max(around, key=lambda c: (c[0], lookup[c].direction == Direction21.EAST)) if is_out else around[0]
        if is_raw and adj_tile not in used_in_tiles:
            used_in_tiles.add(adj_tile)
            raw_inputs.append({"x": adj_tile[0], "y": adj_tile[1], "name": iname, "kind": itype, "flow": sp.flow_per_sec or 0.0})
        elif is_out and adj_tile not in used_out_tiles:
            used_out_tiles.add(adj_tile)
            outputs.append({"x": adj_tile[0], "y": adj_tile[1], "name": iname, "kind": itype})

    # A layout without room for a panel has the item written on the belt or pipe itself
    for e in variant.entities:
        if e.icon_name and e.name != "display-panel" and LANES in e.icon_name:
            # An entry belt with one thing on each lane
            names = e.icon_name.split(LANES)
            if all(n in raw_set for n in names if n) and (e.x, e.y) not in used_in_tiles:
                used_in_tiles.add((e.x, e.y))
                many = sum(1 for n in names if n)
                raw_inputs += [{"x": e.x, "y": e.y, "name": n, "kind": "item", "flow": (e.flow_per_sec or 0.0) / many, "lane": k + 1} for k, n in enumerate(names) if n]
            continue
        if e.icon_name and e.name != "display-panel":
            tile = (e.x, e.y)
            end = {"x": e.x, "y": e.y, "name": e.icon_name, "kind": e.icon_type, "flow": e.flow_per_sec or 0.0}
            if e.icon_name in raw_set and e.role != "out_belt" and tile not in used_in_tiles:
                used_in_tiles.add(tile)
                raw_inputs.append(end)
            elif e.icon_name in out_set and (e.x > 0 or "bare" in variant.strategy_tag.split("|")) and tile not in used_out_tiles:
                used_out_tiles.add(tile)
                outputs.append(end)

    # 2. Fallback: if add_io_signposts was False, detect outputs on East edge (x == tile_width - 1)
    # A silo's parts stay inside: belts on that edge are the factory's own, and a loader there would take from them
    if not outputs and target_item not in STAYS:
        max_x = max((e.x for e in variant.entities if e.role in ("out_belt", "pipe")), default=variant.tile_width - 1)
        for (bx, by), ent in belt_at.items():
            if bx == max_x and ent.role == "out_belt" and (bx, by) not in used_out_tiles:
                used_out_tiles.add((bx, by))
                outputs.append({"x": bx, "y": by, "name": target_item, "kind": target_type})

    return raw_inputs, outputs


def _lua_escape(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "\\r")


def _to_lua_value(val: Any) -> str:
    if val is None:
        return "nil"
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, (int, float)):
        return str(val)
    if isinstance(val, str):
        return f'"{_lua_escape(val)}"'
    if isinstance(val, list):
        return "{" + ",".join(_to_lua_value(x) for x in val) + "}"
    if isinstance(val, dict):
        parts = []
        for k, v in val.items():
            parts.append(f'["{_lua_escape(str(k))}"]={_to_lua_value(v)}')
        return "{" + ",".join(parts) + "}"
    return "nil"


# The standstill test: after the measurement the product is no longer taken away, so belts and machines fill up and stop;
# halfway everything perishable is set to all but spoiled (hours of game time in one step), then the way out is opened again.
RECOVERY_TICKS = 18_000  # five minutes to get going again before the second measurement
STANDSTILL_TICKS = 7_200  # how long the block lasts when nobody says otherwise
EGG_STANDSTILL_TICKS = 72_000  # an egg hatches after 15 minutes, and that is waited for in real time

# A layout that is to be heated (`planet` "aquilo") is tested on the planet itself, where what has no heat next to it
# freezes. Its heat pipes start a little above the 30 degrees they need, once; after that the heat comes in only through
# the layout's own heat inputs, from a source of the test standing just outside them.
PREHEATED = 40.0
SOURCE_HEAT = 200.0  # about what a heating tower that is not fed more than it needs gives
# Heat spreads slowly: 4 minutes after the start the far end of a long row was still under 30 degrees and rising. A heated
# layout is measured after 20 minutes at the least, also when it makes its plan sooner.
HEATED_WARMUP = 72_000


def _build_control_lua(warmup_ticks: int, measure_ticks: int, research: Research, block_ticks: int = 0, quality: bool = False,
                       partial: bool = False) -> str:
    return f"""
local variants = require("variants_data")

local WARMUP_TICKS = {warmup_ticks}
local MEASURE_TICKS = {measure_ticks}
local END_TICK = WARMUP_TICKS + MEASURE_TICKS
local BLOCK_TICKS = {block_ticks}
local RECOVERY_TICKS = {RECOVERY_TICKS if block_ticks else 0}
local QUALITY = {str(quality).lower()}  -- quality modules are in the layout: without the research they would do nothing
local PARTIAL = {str(partial).lower()}  -- write the layouts that are done while others still run: the caller may need no more
-- With a standstill test a second measurement follows the block and the recovery
local AFTER = BLOCK_TICKS + RECOVERY_TICKS  -- from the end of the first measurement to the start of the second
local END_AFTER = MEASURE_TICKS + (BLOCK_TICKS > 0 and AFTER + MEASURE_TICKS or 0)

-- Every perishable thing on the ground of this test is brought to the end of its life
local function rot(surf)
  local function stack(s)
    if s and s.valid_for_read and s.prototype.get_spoil_ticks() > 0 then s.spoil_percent = 0.999 end
  end
  for _, e in ipairs(surf.find_entities_filtered({{force = "player"}})) do
    if e.type == "transport-belt" or e.type == "underground-belt" or e.type == "splitter" or e.type == "loader-1x1" or e.type == "loader" then
      for i = 1, e.get_max_transport_line_index() do
        for _, item in pairs(e.get_transport_line(i).get_detailed_contents()) do stack(item.stack) end
      end
    elseif e.type == "inserter" then
      stack(e.held_stack)
    elseif e.type ~= "infinity-container" then
      for i = 1, e.get_max_inventory_index() do
        local inv = e.get_inventory(i)
        if inv then for k = 1, #inv do stack(inv[k]) end end
      end
    end
  end
end
-- The oldest egg of a layout: how much of its 15 minutes is gone, and where it lies
local function oldest_egg(surf)
  local most, where = 0, ""
  for _, e in ipairs(surf.find_entities_filtered({{force = "player"}})) do
    local function look(s, place)
      if s and s.valid_for_read and s.name == "pentapod-egg" and s.spoil_percent > most then
        most, where = s.spoil_percent, place .. " " .. e.name .. "@(" .. math.floor(e.position.x) .. "," .. math.floor(e.position.y) .. ")"
      end
    end
    if e.type == "transport-belt" or e.type == "underground-belt" or e.type == "splitter" then
      for i = 1, e.get_max_transport_line_index() do
        for _, item in pairs(e.get_transport_line(i).get_detailed_contents()) do look(item.stack, "on") end
      end
    elseif e.type == "inserter" then
      look(e.held_stack, "in the hand of")
    else
      for i = 1, e.get_max_inventory_index() do
        local inv = e.get_inventory(i)
        if inv then for k = 1, #inv do look(inv[k], "in slot " .. i .. " of") end end
      end
    end
  end
  return most, where
end
-- A factory that makes its planned amount in two windows in a row is warm: it is measured right away. Others get all of WARMUP_TICKS.

-- How many of an item, in every quality the layout can make: asked by name only, the game counts the normal ones
local QUALITIES = QUALITY and {{"normal", "uncommon", "rare", "epic", "legendary"}} or {{"normal"}}
local function of_any_quality(count, name)
  local n = 0
  for _, q in ipairs(QUALITIES) do n = n + count({{name = name, quality = q}}) end
  return n
end

local function get_prod_count(force, surface, name, kind)
  if kind == "fluid" then
    local stats = force.get_fluid_production_statistics(surface)
    return stats.get_input_count(name)
  else
    local stats = force.get_item_production_statistics(surface)
    return of_any_quality(stats.get_input_count, name)
  end
end

local function get_net_fluid(force, surface, name)
  local stats = force.get_fluid_production_statistics(surface)
  return stats.get_input_count(name) - stats.get_output_count(name)
end

-- The game leaves some products out of its statistics, cooled fluoroketone for one. Then finished crafts are counted.
local function uncounted(st)
  local sum, found = 0, false
  for _, rec in ipairs(st.machines) do
    local recipe = rec.ent.valid and rec.ent.get_recipe()
    for _, p in pairs(recipe and recipe.products or {{}}) do
      if p.name == st.target_item and (p.ignored_by_stats or 0) >= (p.amount or 1) then
        found = true
        sum = sum + rec.ent.products_finished * (p.amount or 1)
      end
    end
  end
  return found and sum or nil
end

-- A product that comes by chance is too rare to count: all products of the throw are counted, times its chance
local function thrown(st, force, surf)
  if not st.throw then return nil end
  local sum = 0
  for _, name in ipairs(st.throw) do sum = sum + get_prod_count(force, surf, name, "item") end
  return sum * st.chance
end

-- A rocket silo: what it made is the rockets it has started (`products_finished`) and the parts of the next one
local function in_silos(st)
  if st.target_item ~= "rocket-part" then return nil end
  local sum = 0
  for _, rec in ipairs(st.machines) do
    if rec.ent.valid and rec.ent.type == "rocket-silo" then sum = sum + rec.ent.products_finished * {rocket_parts_required()} + rec.ent.rocket_parts end
  end
  return sum
end

local function counted(st, force, surf)
  return in_silos(st) or thrown(st, force, surf) or uncounted(st) or get_prod_count(force, surf, st.target_item, st.target_kind)
end

-- Is anything of the layout frozen, and how cold is its coldest heat pipe
local function check_heat(st)
  local lowest = nil
  for _, p in ipairs(st.parts) do
    if p.ent.valid then
      if p.ent.frozen then st.frozen[p.name .. "@(" .. p.x .. "," .. p.y .. ")"] = true end
      if p.ent.type == "heat-pipe" and (not lowest or p.ent.temperature < lowest) then lowest = p.ent.temperature end
    end
  end
  if lowest and (not st.heat_min or lowest < st.heat_min) then st.heat_min = lowest end
  return lowest
end

local function status_name(st)
  if not st then return "unknown" end
  for k, v in pairs(defines.entity_status) do
    if v == st then return k end
  end
  return tostring(st)
end

local function setup_all()
  storage.state = {{}}
  local force = game.forces["player"]
  -- Enable all vanilla + Space Age recipes (without infinite productivity research inflation!)
  force.enable_all_recipes()
  if QUALITY then
    for _, q in ipairs({{"uncommon", "rare", "epic", "legendary"}}) do force.unlock_quality(q) end
  end
  -- What the chosen stage of the game has researched for inserters and belts
  force.inserter_stack_size_bonus = {research.stack}
  force.bulk_inserter_capacity_bonus = {research.bulk}
  force.belt_stack_size_bonus = {research.belt_stack}

  for idx, v in ipairs(variants) do
    local sname = "bp_oracle_" .. tostring(idx)
    local w = math.max(32, (v.tile_width or 32) + 24)
    local h = math.max(32, (v.tile_height or 32) + 24)
    local surf
    if v.planet then  -- the planet itself: it has one surface only, so every such layout gets a test of its own
      surf = game.planets[v.planet].surface or game.planets[v.planet].create_surface()
    else
      surf = game.create_surface(sname, {{
        width = w * 2,
        height = h * 2,
        autoplace_controls = {{}},
        default_enable_all_autoplace_controls = false,
      }})
    end
    surf.always_day = true
    -- Some recipes run on one planet only, so the test ground gets the conditions of that planet
    if not v.planet then
      for _, c in ipairs(v.conditions or {{}}) do
        surf.set_property(c.property, c.value)
      end
    end
    surf.request_to_generate_chunks({{0, 0}}, math.ceil(math.max(w, h) / 32) + 2)
    surf.force_generate_chunk_requests()

    if v.planet then
      local area = {{{{-12, -12}}, {{(v.tile_width or 20) + 12, (v.tile_height or 20) + 12}}}}
      for _, e in ipairs(surf.find_entities_filtered({{area = area, force = "neutral"}})) do e.destroy() end
    end
    -- Paint clean lab tiles across the workspace so water/cliffs never interfere; on a planet, the concrete it needs
    local ground = v.planet and "concrete" or "lab-dark-1"
    local tiles = {{}}
    for ty = -10, (v.tile_height or 20) + 10 do
      for tx = -10, (v.tile_width or 20) + 10 do
        tiles[#tiles + 1] = {{name = ground, position = {{tx, ty}}}}
      end
    end
    surf.set_tiles(tiles)

    local failed = 0
    local failed_names = {{}}
    local machines = {{}}
    local first_pole = nil
    local primes = {{}}
    local gates = {{}}  -- pumps that wait for their tank
    local wires = {{}}  -- inserters that a chest switches
    local ports = {{}}  -- roboports
    -- Just what a player pastes: the string says where everything goes, its filters, wires and hands. Only what goes in by hand is ours
    if v.paste then
      local bag = game.create_inventory(1)
      bag.insert({{name = "blueprint", count = 1}})
      if bag[1].import_stack(v.paste) ~= 0 then failed = failed + 1; failed_names[1] = "the string does not import cleanly" end
      local left, top = 1e9, 1e9
      for _, e in ipairs(v.entities) do left, top = math.min(left, e.x), math.min(top, e.y) end
      local dx, dy = 0, 0
      for try = 1, 2 do  -- the first time only to see where it lands
        local ghosts = bag[1].build_blueprint({{surface = surf, force = force, position = {{dx, dy}}, build_mode = defines.build_mode.forced, skip_fog_of_war = false}})
        local x0, y0 = 1e9, 1e9
        for _, g in ipairs(ghosts) do
          if g.ghost_name ~= "display-panel" then x0, y0 = math.min(x0, g.bounding_box.left_top.x), math.min(y0, g.bounding_box.left_top.y) end
        end
        dx, dy = dx + left - math.floor(x0), dy + top - math.floor(y0)
        for _, g in ipairs(ghosts) do
          if try == 1 or g.ghost_name == "display-panel" then g.destroy() else g.revive({{raise_revive = false}}) end
        end
      end
      for _, p in ipairs(surf.find_entities_filtered({{name = "item-request-proxy"}})) do p.destroy() end
      bag.destroy()
    end
    local parts = {{}}  -- everything of the layout, for the heat check

    for _, e in ipairs(v.entities) do
      local cx = e.x + (e.width or 1) * 0.5
      local cy = e.y + (e.height or 1) * 0.5
      local spec = {{
        name = e.name,
        position = {{cx, cy}},
        direction = e.direction or 0,
        force = force,
        quality = e.quality or "normal",
        raise_built = false,
      }}
      if e.io_type then
        spec.type = e.io_type
      end
      if e.recipe and e.role == "primary" then
        spec.recipe = e.recipe
      end
      local ent
      if v.paste then
        ent = surf.find_entities_filtered({{name = e.name, position = spec.position}})[1]
        e.filters, e.hand, e.condition, e.splitter = nil, nil, nil, nil
      else
        ent = surf.create_entity(spec)
      end
      if not ent then
        failed = failed + 1
        if #failed_names < 8 then
          failed_names[#failed_names + 1] = e.name .. "@(" .. tostring(e.x) .. "," .. tostring(e.y) .. ")"
        end
      else
        if e.modules then
          local inv = ent.get_module_inventory()
          if inv then
            for mname, cnt in pairs(e.modules) do
              if cnt > 0 then
                inv.insert({{name = mname, count = cnt, quality = e.quality or "normal"}})
              end
            end
          end
        end
        if e.filters and #e.filters > 0 then
          ent.use_filters = true
          for i, name in ipairs(e.filters) do ent.set_filter(i, name) end
        end
        for name, count in pairs(e.recipe and e.start or {{}}) do  -- what the player puts in by hand
          local inside = ent.get_inventory(defines.inventory.crafter_input)
          local put = inside and inside.insert({{name = name, count = count}}) or 0
          if put == 0 then ent.insert({{name = name, count = count}}) end  -- fuel has a slot of its own
        end
        if e.hand then ent.inserter_stack_size_override = e.hand end
        if e.condition and e.condition.wire then
          for _, w in ipairs(e.condition.wire) do
            wires[#wires + 1] = {{ent = ent, c = e.condition, x = e.x + w[1], y = e.y + w[2]}}
          end
        elseif e.condition then  -- wired up after everything stands
          gates[#gates + 1] = {{ent = ent, c = e.condition, x = e.x + e.condition.tank[1], y = e.y + e.condition.tank[2]}}
        end
        if e.start and ent.type == "storage-tank" then  -- poured in once by hand
          for name, count in pairs(e.start) do ent.insert_fluid({{name = name, amount = count}}) end
        elseif e.start and not e.recipe then  -- a loop that takes hours to fill: filled here during the first half of the run-up
          for name, _ in pairs(e.start) do
            for lane = 1, 2 do primes[#primes + 1] = {{ent = ent, lane = lane, name = name, prime = true}} end
          end
        end
        if e.splitter then
          if e.splitter.input_priority then ent.splitter_input_priority = e.splitter.input_priority end
          if e.splitter.output_priority then ent.splitter_output_priority = e.splitter.output_priority end
          if e.splitter.filter then ent.splitter_filter = {{name = e.splitter.filter}} end
        end
        if ent.type == "roboport" then ports[#ports + 1] = ent end
        if v.planet then
          parts[#parts + 1] = {{ent = ent, name = e.name, x = e.x, y = e.y}}
          if ent.type == "heat-pipe" then ent.temperature = {PREHEATED} end
        end
        if e.role == "primary" then
          machines[#machines + 1] = {{ent = ent, x = e.x, y = e.y, recipe = e.recipe, samples = {{}}, short = {{}}}}
        elseif e.role == "pole" and not first_pole then
          first_pole = ent
        end
      end
    end

    for _, g in ipairs(gates) do
      local tank = surf.find_entities_filtered({{position = {{g.x + 0.5, g.y + 0.5}}, name = "storage-tank"}})[1]
      if tank then
        local red = defines.wire_connector_id.circuit_red
        tank.get_wire_connector(red, true).connect_to(g.ent.get_wire_connector(red, true), false)
        local rule = g.ent.get_or_create_control_behavior()
        rule.circuit_enable_disable = true
        rule.circuit_condition = {{first_signal = {{type = "fluid", name = g.c.fluid}}, comparator = ">", constant = g.c.above}}
      end
    end

    for _, g in ipairs(wires) do
      local to = surf.find_entities_filtered({{position = {{g.x + 0.5, g.y + 0.5}}, type = {{"container", "inserter"}}}})[1]
      if to then
        local red = defines.wire_connector_id.circuit_red
        to.get_wire_connector(red, true).connect_to(g.ent.get_wire_connector(red, true), false)
        local rule = g.ent.get_or_create_control_behavior()
        rule.circuit_enable_disable = true
        rule.circuit_condition = {{first_signal = {{type = "virtual", name = "signal-everything"}}, comparator = "<", constant = g.c.below}}
      else
        failed = failed + 1
        failed_names[#failed_names + 1] = "wire@(" .. tostring(g.x) .. "," .. tostring(g.y) .. ")"
      end
    end

    -- Power injection: connect ONLY ONE infinite power source to the blueprint's own power grid!
    -- (This also verifies that the blueprint's internal power grid is 100% unified!)
    -- The source stands clear of the blueprint and is wired to its first pole, so it cannot power anything by proximity.
    surf.create_entity({{name = "electric-energy-interface", position = {{-6.0, -8.0}}, force = force}})
    local source = surf.create_entity({{name = "medium-electric-pole", position = {{-8.5, -8.5}}, force = force}})
    if first_pole then
      local copper = defines.wire_connector_id.pole_copper
      source.get_wire_connector(copper, true).connect_to(first_pole.get_wire_connector(copper, true), false)
    end

    -- Attach Raw Input Feeders (infinity-chest + loader for items, infinity-pipe for fluids)
    -- The test's own feeders and sinks: one that cannot be placed (a pole or beacon of the layout stands there) used to leave
    -- the layout without an input and give a silent 0/s; now it counts as a failed placement and is named
    local function feed(t)
      local e = surf.create_entity(t)
      if not e then
        failed = failed + 1
        if #failed_names < 8 then
          failed_names[#failed_names + 1] = "test " .. t.name .. "@(" .. tostring(t.position[1]) .. "," .. tostring(t.position[2]) .. ")"
        end
      end
      return e
    end
    local function facing(dx, dy)
      if dx == 1 then return defines.direction.east elseif dx == -1 then return defines.direction.west
      elseif dy == 1 then return defines.direction.south else return defines.direction.north end
    end
    local lane_feeds = {{}}
    for _, inp in ipairs(v.raw_inputs) do
      -- Entries sit on the top edge, or on the left wall in assembled factories
      local west = inp.west
      if inp.lane then
        -- Two things on one entry belt, one on each lane, as people feed many of their layouts: put on the belt itself
        local found = surf.find_entities_filtered({{position = {{inp.x + 0.5, inp.y + 0.5}}, type = {{"transport-belt", "underground-belt", "splitter"}}}})
        if found[1] then lane_feeds[#lane_feeds + 1] = {{ent = found[1], lane = inp.lane, name = inp.name, stack = inp.stack}} end
      elseif inp.stack and inp.kind == "item" then
        -- A loader lays single things, so stacks are put on both lanes of the entry itself
        local found = surf.find_entities_filtered({{position = {{inp.x + 0.5, inp.y + 0.5}}, type = {{"transport-belt", "underground-belt", "splitter"}}}})
        if found[1] then
          for lane = 1, 2 do lane_feeds[#lane_feeds + 1] = {{ent = found[1], lane = lane, name = inp.name, stack = inp.stack}} end
        end
      elseif inp.dx then
        -- A factory with its ends on its own edge: the feeder stands behind the entry, outside
        local cx, cy = inp.x + 0.5 - inp.dx, inp.y + 0.5 - inp.dy
        if inp.kind == "fluid" then
          local ip = feed({{name = "infinity-pipe", position = {{cx, cy}}, force = force}})
          if ip then ip.set_infinity_pipe_filter({{name = inp.name, percentage = 1.0, mode = "at-least"}}) end
        else
          local chest = feed({{name = "infinity-chest", position = {{inp.x + 0.5 - 3 * inp.dx, inp.y + 0.5 - 3 * inp.dy}}, force = force}})
          if chest then chest.set_infinity_container_filter(1, {{name = inp.name, count = 200, mode = inp.rots and "exactly" or "at-least"}}) end
          feed({{
            name = v.loader_name or "turbo-loader", position = {{inp.x + 0.5 - 1.5 * inp.dx, inp.y + 0.5 - 1.5 * inp.dy}},
            direction = facing(inp.dx, inp.dy), type = "output", force = force,
          }})
        end
      elseif inp.kind == "fluid" then
        local ip = feed({{
          name = "infinity-pipe",
          position = west and {{-0.5, inp.y + 0.5}} or {{inp.x + 0.5, inp.y - 0.5}},
          force = force,
        }})
        if ip then
          ip.set_infinity_pipe_filter({{name = inp.name, percentage = 1.0, mode = "at-least"}})
        end
      else
        -- Place turbo-loader (1x2) immediately North of (inp.x, inp.y), fed by infinity-chest North of loader!
        -- Loader facing SOUTH with type="output" occupies (inp.x, inp.y-2) & (inp.x, inp.y-1) and drops onto (inp.x, inp.y)!
        local chest = feed({{
          name = "infinity-chest",
          position = west and {{-2.5, inp.y + 0.5}} or {{inp.x + 0.5, inp.y - 2.5}},
          force = force,
        }})
        if chest then
          -- "exactly" also throws out what has spoiled in the chest
          chest.set_infinity_container_filter(1, {{name = inp.name, count = 200, mode = inp.rots and "exactly" or "at-least"}})
        end
        local ldr = feed({{
          name = v.loader_name or "turbo-loader",
          position = west and {{-1.0, inp.y + 0.5}} or {{inp.x + 0.5, inp.y - 1.0}},
          direction = west and defines.direction.east or defines.direction.south,
          type = "output",
          force = force,
        }})
        -- Connect loader to power (loaders don't need power in vanilla, but just in case!)
        local _ = ldr
      end
    end

    -- Attach sinks, so that nothing backs up. What falls into the chests is counted and taken away.
    local sinks = {{}}
    local drains = {{}}  -- pipes that take a fluid product away
    for _, outp in ipairs(v.outputs) do
      if outp.dx then
        if outp.kind == "fluid" then
          local ip = feed({{name = "infinity-pipe", position = {{outp.x + 0.5 + outp.dx, outp.y + 0.5 + outp.dy}}, force = force}})
          if ip then
            ip.set_infinity_pipe_filter({{name = outp.name, percentage = 0.0, mode = "at-most"}})
            drains[#drains + 1] = {{ent = ip, name = outp.name}}
          end
        else
          feed({{
            name = v.loader_name or "turbo-loader", position = {{outp.x + 0.5 + 1.5 * outp.dx, outp.y + 0.5 + 1.5 * outp.dy}},
            direction = facing(outp.dx, outp.dy), type = "input", force = force,
          }})
          local chest = feed({{name = "steel-chest", position = {{outp.x + 0.5 + 3 * outp.dx, outp.y + 0.5 + 3 * outp.dy}}, force = force}})
          if chest then sinks[#sinks + 1] = {{ent = chest, name = outp.name, count = 0}} end
        end
      elseif outp.kind == "fluid" then
        local ip = feed({{
          name = "infinity-pipe",
          position = {{outp.x + 1.5, outp.y + 0.5}},
          force = force,
        }})
        if ip then
          ip.set_infinity_pipe_filter({{name = outp.name, percentage = 0.0, mode = "at-most"}})
          drains[#drains + 1] = {{ent = ip, name = outp.name}}
        end
      else
        -- Place loader (2x1 facing EAST, type="input") at (outp.x + 2.0, outp.y + 0.5)
        -- occupying (outp.x+1, outp.y) & (outp.x+2, outp.y), dumping into infinity-chest at (outp.x+3.5, outp.y+0.5)!
        local ldr = feed({{
          name = v.loader_name or "turbo-loader",
          position = {{outp.x + 2.0, outp.y + 0.5}},
          direction = defines.direction.east,
          type = "input",
          force = force,
        }})
        local chest = feed({{name = "steel-chest", position = {{outp.x + 3.5, outp.y + 0.5}}, force = force}})
        if chest then
          sinks[#sinks + 1] = {{ent = chest, name = outp.name, count = 0}}
        end
        local _ = ldr
      end
    end

    for _, h in ipairs(v.heat or {{}}) do
      local source = feed({{name = "heat-interface", position = {{h.x + 0.5, h.y + 0.5}}, force = force}})
      if source then source.set_heat_setting({{temperature = {SOURCE_HEAT}, mode = "at-least"}}) end
    end

    if v.block_target then
      for _, s in ipairs(sinks) do
        if s.ent.valid and s.name == v.block_target then s.ent.get_inventory(defines.inventory.chest).set_bar(1) end
      end
      for _, s in ipairs(drains) do
        if s.ent.valid and s.name == v.block_target then s.ent.set_infinity_pipe_filter(nil) end
      end
    end

    for _, f in ipairs(primes) do lane_feeds[#lane_feeds + 1] = f end
    storage.state[idx] = {{
      not_before = #primes > 0 and WARMUP_TICKS or (v.block_target and math.min(WARMUP_TICKS, 14400) or 0),
      lane_feeds = lane_feeds,
      variant_id = v.variant_id,
      surface_name = surf.name,
      parts = parts, frozen = {{}}, heat_log = {{}},
      target_item = v.target_item,
      target_kind = v.target_kind,
      targets = v.targets,
      block_target = v.block_target,
      t_f0 = {{}}, t_f1 = {{}}, t_flast = {{}},
      failed_placements = failed,
      failed_names = failed_names,
      machines = machines,
      sinks = sinks,
      drains = drains,
      wants = v.wants,
      plan = v.plan or 0,
      ports = ports,
      window = v.window,
      throw = v.throw, chance = v.chance,
      eggs = v.eggs, oldest = 0, hatched = 0, hatched_at = {{}}, seen = {{}},
      last = 0, good = 0, start = nil, done = false,
      c0 = 0,
      c1 = 0,
      status_samples = {{}},
      sample_count = 0,
    }}
  end
end

-- What one layout made, once it is measured
local function report(st)
  local c1 = st.c1_first
  local produced = c1 - st.c0
  local real_ips = produced / (MEASURE_TICKS / 60.0)

  local delivered = {{}}
  for _, name in ipairs(st.wants) do delivered[name] = 0 end
  for _, s in ipairs(st.sinks) do delivered[s.name] = (delivered[s.name] or 0) + s.count end
  local total_m_samples = 0
  local working_samples = 0
  for k, cnt in pairs(st.status_samples) do
    total_m_samples = total_m_samples + cnt
    if k == "working" then
      working_samples = working_samples + cnt
    end
  end
  local working_pct = 0.0
  if total_m_samples > 0 then
    working_pct = (working_samples / total_m_samples) * 100.0
  end

  local detail = {{}}
  for _, rec in ipairs(st.machines) do
    detail[#detail + 1] = {{
      x = rec.x, y = rec.y, recipe = rec.recipe,
      working_pct = (rec.samples["working"] or 0) / math.max(1, st.sample_count) * 100.0,
      samples = rec.samples, short = rec.short,
    }}
  end

  local after = nil
  if BLOCK_TICKS > 0 then
    local arrived, waste = 0, 0
    for _, s in ipairs(st.sinks) do
      if s.name == st.target_item then arrived = arrived + (s.after or 0) end
      if s.name == "spoilage" then waste = waste + (s.after or 0) end
    end
    after = {{
      made = (st.c3 - st.c2) / (MEASURE_TICKS / 60.0), arrived = arrived / (MEASURE_TICKS / 60.0),
      spoilage_in_product = st.fouled or 0, spoilage_out = st.cleared or 0,
    }}
  end
  local frozen = {{}}
  for name in pairs(st.frozen) do frozen[#frozen + 1] = name end
  table.sort(frozen)
  local networks, powered, seen = 0, 0, {{}}
  for _, p in ipairs(st.ports) do
    if p.valid then
      if p.is_connected_to_electric_network() and p.energy > 0 then powered = powered + 1 end
      local net = p.logistic_network
      if net and not seen[net.network_id] then seen[net.network_id] = true; networks = networks + 1 end
    end
  end
  local fluid_rates = nil
  if st.targets then
    fluid_rates = {{}}
    for _, t in ipairs(st.targets) do
      if t.kind == "fluid" then
        fluid_rates[t.name] = ((st.t_f1[t.name] or 0) - (st.t_f0[t.name] or 0)) / (MEASURE_TICKS / 60.0)
      end
    end
  end
  return {{
    roboports = #st.ports > 0 and {{count = #st.ports, networks = networks, powered = powered}} or nil,
    after = after,
    hatched = st.eggs and st.hatched or nil, hatched_at = st.eggs and st.hatched_at or nil,
    oldest_egg = st.eggs and st.oldest or nil, oldest_egg_where = st.oldest_where,
    delivered = delivered,
    fluid_rates = fluid_rates,
    block_target = st.block_target,
    variant_id = st.variant_id,
    target_item = st.target_item,
    produced_in_window = produced,
    better_quality = st.better,  -- of the product that arrived, how much is above normal
    measure_seconds = MEASURE_TICKS / 60.0,
    real_items_per_sec = real_ips,
    machine_count = #st.machines,
    machines = detail,
    working_pct = working_pct,
    status_breakdown = st.status_samples,
    warm_ticks = st.start,
    failed_placements = st.failed_placements,
    failed_names = st.failed_names,
    heat = #st.parts > 0 and {{frozen = #frozen, frozen_names = {{table.unpack(frozen, 1, 8)}}, min = st.heat_min, log = st.heat_log}} or nil,
  }}
end

script.on_init(function()
  setup_all()
end)

script.on_event(defines.events.on_tick, function(event)
  local tick = event.tick
  if not storage.state then
    setup_all()
  end
  local force = game.forces["player"]

  for _, st in ipairs(storage.state) do
    for _, f in ipairs(st.lane_feeds or {{}}) do
      if f.ent.valid and not (f.prime and tick > WARMUP_TICKS / 2) then
        local line = f.ent.get_transport_line(f.lane)
        if line.can_insert_at_back() then line.insert_at_back({{name = f.name, count = f.stack or 1}}, f.stack or 1) end
      end
    end
  end

  -- A silo with a rocket ready waits to be told (or for a space platform that wants cargo): it is told at once
  for _, st in ipairs(storage.state) do
    for _, rec in ipairs(st.machines) do
      local m = rec.ent
      if m.valid and m.type == "rocket-silo" and m.rocket_silo_status == defines.rocket_silo_status.rocket_ready then m.launch_rocket() end
    end
  end

  if tick % 1800 == 0 then
    for _, st in ipairs(storage.state) do
      if st.eggs then
        local age, where = oldest_egg(game.surfaces[st.surface_name])
        if age > st.oldest then st.oldest, st.oldest_where = age, where .. " at tick " .. tick end
      end
    end
  end
  -- Eggs that hatched: the creatures lose health and vanish after a while, so they are looked for often
  if tick % 20 == 0 then
    for _, st in ipairs(storage.state) do
      if st.eggs then
        for _, u in ipairs(game.surfaces[st.surface_name].find_entities_filtered({{force = "enemy"}})) do
          local id = u.unit_number or (u.name .. u.position.x .. u.position.y)
          if not st.seen[id] then
            st.seen[id] = true
            st.hatched = st.hatched + 1
            if #st.hatched_at < 12 then st.hatched_at[#st.hatched_at + 1] = {{tick = tick, x = u.position.x, y = u.position.y, name = u.name}} end
          end
        end
      end
    end
  end

  if BLOCK_TICKS > 0 then
    for _, st in ipairs(storage.state) do
      local at = st.start and tick - st.start - MEASURE_TICKS
      if at == 0 then  -- the product stays: no room in its chests
        for _, s in ipairs(st.sinks) do
          if s.ent.valid and s.name == st.target_item then s.ent.get_inventory(defines.inventory.chest).set_bar(1) end
        end
        for _, s in ipairs(st.drains or {{}}) do  -- without a filter it is a pipe with no way out: it fills up
          if s.ent.valid and s.name == st.target_item then s.ent.set_infinity_pipe_filter(nil) end
        end
      elseif at == math.floor(BLOCK_TICKS / 2) or at == math.floor(BLOCK_TICKS * 3 / 4) then
        -- not where eggs are: they would hatch, and in truth such a farm never stands still. It waits in real time
        if not st.eggs then rot(game.surfaces[st.surface_name]) end
      elseif at == BLOCK_TICKS then
        for _, s in ipairs(st.drains or {{}}) do
          if s.ent.valid then s.ent.set_infinity_pipe_filter({{name = s.name, percentage = 0.0, mode = "at-most"}}) end
        end
        for _, s in ipairs(st.sinks) do
          if s.ent.valid then  -- what spoiled in the chest itself says nothing about the layout
            local inside = s.ent.get_inventory(defines.inventory.chest)
            inside.clear()
            inside.set_bar()
          end
        end
      elseif at == AFTER then
        st.c2 = counted(st, force, game.surfaces[st.surface_name])
      elseif at == AFTER + MEASURE_TICKS then
        st.c3 = counted(st, force, game.surfaces[st.surface_name])
      end
    end
  end

  if tick % 60 == 0 then
    for _, st in ipairs(storage.state) do
      local at = st.start and tick - st.start - MEASURE_TICKS
      if at and BLOCK_TICKS > 0 and at >= 0 and at < BLOCK_TICKS then goto full end
      for _, s in ipairs(st.sinks) do
        if st.block_target and s.name == st.block_target then goto next_sink end
        if s.ent.valid then
          local inside = s.ent.get_inventory(defines.inventory.chest)
          if st.start and tick > st.start and tick <= st.start + MEASURE_TICKS then
            local n = of_any_quality(inside.get_item_count, s.name)
            s.count = s.count + n
            if QUALITY and s.name == st.target_item then st.better = (st.better or 0) + n - inside.get_item_count(s.name) end
          elseif not st.start and st.targets then
            s.win = (s.win or 0) + of_any_quality(inside.get_item_count, s.name)
          end
          if at and BLOCK_TICKS > 0 then
            -- spoilage that leaves by the product exit
            if s.name == st.target_item then st.fouled = (st.fouled or 0) + inside.get_item_count("spoilage") end
            if s.name == "spoilage" then st.cleared = (st.cleared or 0) + inside.get_item_count("spoilage") end
            if at > AFTER and at <= AFTER + MEASURE_TICKS then s.after = (s.after or 0) + of_any_quality(inside.get_item_count, s.name) end
          end
          inside.clear()
        end
        ::next_sink::
      end
      ::full::
    end
  end

  -- heat of a layout on a planet, while it is measured; a note of the temperature once a minute
  if tick % 120 == 0 then
    for _, st in ipairs(storage.state) do
      if #st.parts > 0 and st.start and tick > st.start and tick <= st.start + MEASURE_TICKS then
        local lowest = check_heat(st)
        if lowest and (tick - st.start) % 3600 < 120 then st.heat_log[#st.heat_log + 1] = math.floor(lowest * 10) / 10 end
      end
    end
  end

  -- at the end of its own window: a factory that warmed early would else be counted until the last one is done
  for _, st in ipairs(storage.state) do
    if st.start and tick == st.start + MEASURE_TICKS then
      local surf = game.surfaces[st.surface_name]
      st.c1_first = counted(st, force, surf)
      if st.targets then
        for _, t in ipairs(st.targets) do
          if t.kind == "fluid" then st.t_f1[t.name] = get_net_fluid(force, surf, t.name) end
        end
      end
    end
  end

  if tick % 60 == 0 then
    for _, st in ipairs(storage.state) do
      local surf = game.surfaces[st.surface_name]
      if not st.start and surf then
        if st.targets then
          if tick % st.window == 0 then
            local all_ok = true
            local win_sec = st.window / 60.0
            local by_name = {{}}
            for _, s in ipairs(st.sinks) do
              by_name[s.name] = (by_name[s.name] or 0) + (s.win or 0)
              s.win = 0
            end
            for _, t in ipairs(st.targets) do
              if t.name ~= st.block_target then
                local rate
                if t.kind == "fluid" then
                  local now_f = get_net_fluid(force, surf, t.name)
                  rate = (now_f - (st.t_flast[t.name] or 0)) / win_sec
                  st.t_flast[t.name] = now_f
                else
                  rate = (by_name[t.name] or 0) / win_sec
                end
                if t.plan <= 0 or rate < t.plan * 0.97 then all_ok = false end
              end
            end
            st.good = all_ok and (st.good + 1) or 0
          end
          if st.good >= 2 and tick >= st.not_before or tick >= WARMUP_TICKS then
            st.start = tick
            st.c0 = counted(st, force, surf)
            for _, t in ipairs(st.targets) do
              if t.kind == "fluid" then st.t_f0[t.name] = get_net_fluid(force, surf, t.name) end
            end
          end
        else
          local now = counted(st, force, surf)
          if tick % st.window == 0 then
            st.good = (st.plan > 0 and (now - st.last) / (st.window / 60.0) >= st.plan * 0.97) and st.good + 1 or 0
            st.last = now
          end
          if st.good >= 2 and tick >= st.not_before or tick >= WARMUP_TICKS then
            st.start = tick
            st.c0 = now
          end
        end
      end
    end
  end

  -- Sample machine statuses every 120 ticks during measurement window to get accurate duty cycle!
  if tick % 120 == 0 then
    for _, st in ipairs(storage.state) do
      if st.start and tick > st.start and tick <= st.start + MEASURE_TICKS then
      st.sample_count = st.sample_count + 1
      for _, rec in ipairs(st.machines) do
        local m = rec.ent
        if m.valid then
          local sn = status_name(m.status)
          -- a silo crafts on while its rocket leaves, as long as the next one has not all its parts
          if m.type == "rocket-silo" and (sn == "preparing_rocket_for_launch" or sn == "launching_rocket" or sn == "waiting_to_launch_rocket") then
            sn = m.rocket_parts < {rocket_parts_required()} and m.is_crafting() and "working" or sn
          end
          st.status_samples[sn] = (st.status_samples[sn] or 0) + 1
          rec.samples[sn] = (rec.samples[sn] or 0) + 1
          -- Name the ingredient a stalled machine is waiting for
          local recipe = m.get_recipe()
          if recipe and (sn == "item_ingredient_shortage" or sn == "fluid_ingredient_shortage") then
            for _, ing in pairs(recipe.ingredients) do
              local have = ing.type == "fluid" and m.get_fluid_count(ing.name) or m.get_item_count(ing.name)
              if have < ing.amount then rec.short[ing.name] = (rec.short[ing.name] or 0) + 1 end
            end
          end
        end
      end
      end
    end
  end

  local all_done, news = true, false
  for _, st in ipairs(storage.state) do
    if not (st.start and tick >= st.start + END_AFTER) then
      all_done = false
    elseif PARTIAL and not st.reported then
      st.reported, news = true, true
    end
  end
  if news and not all_done then
    local some = {{}}
    for _, st in ipairs(storage.state) do
      if st.reported then some[#some + 1] = report(st) end
    end
    helpers.write_file("oracle_partial.json", helpers.table_to_json(some), false)
  end
  if all_done and not storage.written then
    storage.written = true
    local out = {{}}
    for _, st in ipairs(storage.state) do out[#out + 1] = report(st) end
    helpers.write_file("oracle_result.json", helpers.table_to_json(out), false)
  end
end)
"""


WINDOW_TICKS = 1_800  # a shorter window would not hold enough items; None = always the whole warm-up
FAST_WARMUP = True


def _window(rate: float, fast: bool = True) -> int:
    """Long enough for about 100 items, in whole windows of 30 seconds: slow products come in lumps."""
    return WINDOW_TICKS * max(1, math.ceil(6_000 / max(0.01, rate) / WINDOW_TICKS)) if FAST_WARMUP and fast else 10**9


def _settled(f: Path) -> bool:
    """The game has finished writing the result."""
    try:
        json.loads(f.read_text(encoding="utf-8"))
        return True
    except (OSError, ValueError):
        return False


def has_quality_modules(variants: list[BlueprintVariant]) -> bool:
    return any(MODULES[m].quality for v in variants for e in v.entities for m, n in e.modules.items() if n and m in MODULES)


def surface_for(v: BlueprintVariant) -> list[dict[str, Any]]:
    """Surface properties (pressure, magnetic field...) that every recipe and machine of this factory accepts."""
    from draftsman.data import entities, recipes

    nauvis = {"pressure": 1000.0, "magnetic-field": 90.0, "gravity": 10.0}
    limits: dict[str, tuple[float, float]] = {}
    for proto in [recipes.raw.get(r, {}) for r in {e.recipe for e in v.entities if e.recipe}] + [
        entities.raw.get(n, {}) for n in {e.name for e in v.entities}
    ]:
        for c in proto.get("surface_conditions") or []:
            low, high = limits.get(c["property"], (-math.inf, math.inf))
            limits[c["property"]] = max(low, c.get("min", -math.inf)), min(high, c.get("max", math.inf))
    return [
        {"property": name, "value": min(max(nauvis.get(name, 0.0), low), high)} for name, (low, high) in sorted(limits.items())
    ]


ARRIVES = 0.9  # of what is made has to come out in the measured time; the rest can lie on belts


def ticks_for_rate(items_per_sec: float) -> int:
    """Measure long enough to count about 100 items, so a single one does not decide the result."""
    return int(min(36_000, max(3_600, 6_000 / max(0.01, items_per_sec))))


# A block with a loop gives its things in waves, one a minute, and its belts take long to settle: with 4 minutes of run-up a
# good block of 0.318/s measured 0.204/s, and the search made it 1.6 times as big
LOOP_WARMUP, LOOP_WINDOW = 108_000, 72_000


def loop_times(variants: list[BlueprintVariant], warmup: int, measure: int) -> tuple[int, int]:
    """The run-up and the window, longer when one of these layouts feeds itself."""
    if any(e.start and e.recipe for v in variants for e in v.entities):
        return max(warmup, LOOP_WARMUP), max(measure, LOOP_WINDOW)
    return warmup, measure


def reaches_rate(real: float, needed: float, recipe: str = "") -> bool:
    """Is the measured rate good enough? One or two items more or less in the measured time are only chance.

    `recipe`: needed where the product comes by chance (`chance.one_throw`). Its rate is counted from all the products, so
    what is only chance is that much smaller too: without this 0.003/s passed for 0.005/s."""
    seconds = ticks_for_rate(needed) / 60.0
    one = one_throw(recipe) if recipe else None
    return real > 0 and real >= needed * 0.97 - 1.5 * (one[1] if one else 1.0) / seconds


def _from_the_left(v: BlueprintVariant, port: dict[str, Any]) -> bool:
    """Does this entry come through the left wall? In the corner it could as well come from above."""
    if port["x"] != 0:
        return False
    here = next((e for e in v.entities if (e.x, e.y) == (port["x"], port["y"]) and e.name != "display-panel"), None)
    if port["y"] > 0 or here is None:
        return bool(port["y"] > 0)
    return here.direction == (Direction21.WEST if here.name == "pipe-to-ground" else Direction21.EAST) and here.name != "pipe"


_STEP = {0: (0, -1), 4: (1, 0), 8: (0, 1), 12: (-1, 0)}
LANES = "|"  # between the two things of an entry belt that carries one on each lane


def _way(v: BlueprintVariant, port: dict[str, Any], out: bool) -> tuple[int, int]:
    """For a factory with its ends on its own edge (`assemble.BARE`): the way things move through this end, so that the
    feeder stands behind it and the sink in front of it, outside the blueprint."""
    x, y = port["x"], port["y"]
    here = next((e for e in v.entities if (e.x, e.y) == (x, y) and e.name != "display-panel"), None)
    ways = []
    if here is not None and here.name != "pipe":
        d = here.direction.value
        if here.name == "pipe-to-ground" and not out:
            d = (d + 8) % 16  # its open side looks out
        ways.append(_STEP[d])
    ways += [(1, 0), (0, 1), (0, -1), (-1, 0)] if out else [(0, 1), (1, 0), (0, -1), (-1, 0)]
    for dx, dy in ways:
        t = (x + dx, y + dy) if out else (x - dx, y - dy)
        if not (0 <= t[0] < v.tile_width and 0 <= t[1] < v.tile_height):
            return dx, dy
    return ways[0]


def _item_products(v: BlueprintVariant, target: str, kind: str) -> list[str]:
    """The items that have to come out of a factory: its product and what else its machines make."""
    fluids = {name for e in v.entities if e.recipe for name, _, k in get_recipe(e.recipe).results if k == "fluid"}
    return [name for name in dict.fromkeys((*([target] if kind == "item" else []), *v.byproducts_per_sec)) if name not in fluids and name not in STAYS]


def _delivered_rate(result: dict[str, Any], v: BlueprintVariant | None, target: str, seconds: float) -> tuple[float, list[str]]:
    """What the factory really gives, and which byproducts do not come out.

    Machines can go on for many minutes while a belt without an exit fills up, so made is not enough: it has to arrive.
    """
    made = _short(float(result.get("real_items_per_sec", 0.0)))
    out = result.get("delivered") or {}
    out = {k: n / seconds for k, n in out.items()} if isinstance(out, dict) else {}
    one = one_throw(v.stages[-1].recipe_name) if v and v.stages else None
    if one and target in out:  # did the products arrive: all of them together, as they are counted
        arrived = sum(out.get(n, 0.0) for n in one[0]) * one[1]
        if made and arrived < made * ARRIVES:
            made = _short(arrived)
    elif made and target in out and out[target] < made * ARRIVES:
        made = _short(out[target])
    share = made / v.items_per_sec if v and v.items_per_sec else 0.0
    # spoilage comes out only when something has spoiled, so its exit is not judged by its amount
    blocked = [k for k, rate in (v.byproducts_per_sec if v else {}).items() if k != "spoilage" and k in out and out[k] < rate * share * 0.5]
    return (0.0 if blocked else made), blocked


def _outside(v: BlueprintVariant, tile: tuple[int, int]) -> dict[str, int]:
    """The tile just beyond the edge next to a heat input."""
    x, y = tile
    if x == 0:
        return {"x": -1, "y": y}
    if x == v.tile_width - 1:
        return {"x": x + 1, "y": y}
    return {"x": x, "y": -1 if y == 0 else y + 1}


def _one_at_a_time(variants: list[BlueprintVariant], reports: list[dict[str, Any]]) -> dict[str, Any]:
    """The reports of several launches as one, in the order of the layouts."""
    failed = next((r for r in reports if not r["ok"]), None)
    if failed:
        return failed
    by_id = {r["variant_id"]: r for rep in reports for r in rep["results"]}
    return {**reports[0], "elapsed_sec": round(sum(r["elapsed_sec"] for r in reports), 2),
            "results": [by_id[v.variant_id] for v in variants if v.variant_id in by_id]}


def best_known(order: list[str], passes: Callable[[str, float], bool]) -> Callable[[dict[str, float]], bool]:
    """For `enough` of `verify_variants_in_factorio`. `order`: variant ids, the one that would be chosen first first;
    `passes(id, rate)`: would this one be chosen with that rate? True once nothing still unmeasured can come before it."""
    def enough(rates: dict[str, float]) -> bool:
        for vid in order:
            if vid not in rates:
                return False
            if passes(vid, rates[vid]):
                return True
        return False
    return enough


def verify_variants_in_factorio(
    variants: list[BlueprintVariant],
    cfg: StudioConfig,
    measure_ticks: int = 3_600,
    timeout_sec: float = 300.0,
    warmup: int | None = None,
    stop: Callable[[], bool] | None = None,
    own: dict[str, StudioConfig] | None = None,
    standstill: int = 0,
    pasted: bool = False,
    enough: Callable[[dict[str, float]], bool] | None = None,
) -> dict[str, Any]:
    """`enough`: asked with the rates of the layouts measured so far (by id). Once it says yes the game is closed, and
    the layouts that were not measured have no result at all (`best_known`).

    `pasted`: built from the blueprint string, as a player does it, instead of thing by thing.

    A factory that reached its plan early is measured right away. When it then measures less than its plan, the warm-up
    may have been too short, so it is measured once more with the whole warm-up. `own`: a plan of its own for some of the
    variants (blocks of one factory, each making another product), by variant id; the others follow `cfg`.

    A factory in which something spoils always gets the standstill test: one that does not come back to its rate is
    reported with the rate it has afterwards, so that no caller takes it for working."""
    planets = [v for v in variants if v.planet]
    if planets and len(variants) > 1:  # a planet has one surface: each of these gets the game to itself
        rest = [v for v in variants if not v.planet]
        groups = [[v] for v in planets] + ([rest] if rest else [])
        return _one_at_a_time(variants, [verify_variants_in_factorio(g, cfg, measure_ticks, timeout_sec, warmup, stop, own, standstill, pasted) for g in groups])
    if not standstill and any(map(spoils, variants)):
        standstill = EGG_STANDSTILL_TICKS if any(map(has_eggs, variants)) else STANDSTILL_TICKS
    if enough and (any(map(has_eggs, variants)) or any(is_multi((own or {}).get(v.variant_id, cfg)) for v in variants)):
        enough = None  # an egg can hatch late, and one rate says nothing about the other products: watched to the end
    early = {"enough": enough} if enough else {}
    rep = _verify_once(variants, cfg, measure_ticks, timeout_sec, warmup, stop, True, own, standstill, pasted, **early)
    by_id = {v.variant_id: v for v in variants}

    def _missed(r: dict[str, Any], v: BlueprintVariant, c: StudioConfig) -> bool:
        if is_multi(c) and r.get("real_products"):
            return not all_reach(r["real_products"], c)
        return r["real_items_per_sec"] < v.items_per_sec * 0.97

    again = [
        by_id[r["variant_id"]] for r in rep["results"]
        if r["variant_id"] in by_id and r.get("warm_ticks") is not None
        and _missed(r, by_id[r["variant_id"]], (own or {}).get(r["variant_id"], cfg))
        and not r.get("frozen")  # a frozen building does not thaw by waiting longer
        and r["warm_ticks"] < _whole_warmup([by_id[r["variant_id"]]], warmup) and _window(by_id[r["variant_id"]].items_per_sec) < 10**9
    ]  # fmt: skip
    if again and rep["ok"] and not (stop and stop()):
        redo = {v.variant_id for v in again}
        final = _rates([r for r in rep["results"] if r["variant_id"] not in redo], by_id)
        if enough and enough(final):  # none of those can be chosen: what the short run saw of them is not their rate
            rep["results"] = [r for r in rep["results"] if r["variant_id"] not in redo]
            again = []
    if again and rep["ok"] and not (stop and stop()):
        if enough:
            early = {"enough": lambda got: enough({**final, **got})}
        second = _verify_once(again, cfg, measure_ticks, timeout_sec, warmup, stop, False, own, standstill, pasted, **early)
        if second["ok"]:
            new = {r["variant_id"]: r for r in second["results"]}
            rep["results"] = [new.get(r["variant_id"], r) for r in rep["results"] if r["variant_id"] in new or r["variant_id"] not in redo or not enough]
            rep["elapsed_sec"] = round(rep["elapsed_sec"] + second["elapsed_sec"], 2)
    _judge(rep["results"], by_id)
    return rep


def _judge(results: list[dict[str, Any]], by_id: dict[str, BlueprintVariant]) -> None:
    """What eggs and a standstill leave of the measured rates."""
    for r in results:
        if r.get("hatched"):  # whatever it makes, nobody wants to stand beside it
            r.update(before_hatching_per_sec=r["real_items_per_sec"], real_items_per_sec=0.0, passed=False)
        elif r["variant_id"] in by_id:
            _count_standstill(r, by_id[r["variant_id"]].items_per_sec)


def _rates(results: list[dict[str, Any]], by_id: dict[str, BlueprintVariant]) -> dict[str, float]:
    """The rate of every result as it will count, the results themselves left as they are."""
    judged = [dict(r) for r in results]
    _judge(judged, by_id)
    return {r["variant_id"]: r["real_items_per_sec"] for r in judged}


def _whole_warmup(variants: list[BlueprintVariant], warmup: int | None) -> int:
    """Belts, machine buffers and inserter hands must fill up first; a shorter run understates the output.
    4 in-game minutes settle a small factory, one with dozens of machines needs about 20."""
    ticks = warmup or (14_400 if max((sum(1 for e in v.entities if e.recipe) for v in variants), default=0) <= 18 else 72_000)
    return max(ticks, HEATED_WARMUP) if any(v.planet for v in variants) else ticks


def spoils(v: BlueprintVariant) -> bool:
    """Something in this factory can spoil: it has arms that take spoilage out."""
    return any(WASTE in e.filters for e in v.entities)


def has_eggs(v: BlueprintVariant) -> bool:
    """Eggs of pentapods are made or used in this layout: they do not rot, they hatch."""
    return any(e.recipe and any(n == "pentapod-egg" for n, _, _ in get_recipe(e.recipe).ingredients) for e in v.entities)


def _count_standstill(r: dict[str, Any], planned: float) -> None:
    """A layout that does not come back after a standstill counts with the rate it has then."""
    after, before = r.get("after_standstill_per_sec"), r["real_items_per_sec"]
    if after is None or not before or reaches_rate(after, min(planned, before)):
        return
    r.update(before_standstill_per_sec=before, real_items_per_sec=after, passed=False)


def game_notes(report: dict[str, Any]) -> list[str]:
    """What to tell the user about layouts that did not come back after a standstill, recipes that the game refused and
    buildings that froze."""
    refused = sorted({m["recipe"] for r in report["results"] for m in r.get("machines", []) if m.get("recipe") and "no_recipe" in (m.get("samples") or {})})
    return [f"The game refused a recipe: {', '.join(refused)}. It does not work on the planet of this factory, so the layout stops."] * bool(refused) + [
        f"A layout made {r['before_standstill_per_sec']}/s, but only {r['real_items_per_sec']}/s after a standstill in which "
        "things spoiled: it is not counted as working."
        for r in report["results"] if "before_standstill_per_sec" in r
    ] + [f"{r['hatched']} eggs hatched in the test: this layout is not counted as working." for r in report["results"] if r.get("hatched")] + [
        f"Not passed: {r['frozen']} buildings froze on Aquilo ({', '.join(r['frozen_names'])}{', ...' if r['frozen'] > len(r['frozen_names']) else ''}). "
        "Everything there needs a heat pipe within one tile, fed with heat."
        for r in report["results"] if r.get("frozen")
    ]


def _verify_once(
    variants: list[BlueprintVariant],
    cfg: StudioConfig,
    measure_ticks: int,
    timeout_sec: float,
    warmup: int | None,
    stop: Callable[[], bool] | None,
    fast: bool,
    own: dict[str, StudioConfig] | None = None,
    standstill: int = 0,
    pasted: bool = False,
    enough: Callable[[dict[str, float]], bool] | None = None,
    block_targets: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Run up to N blueprint variants in ONE headless Factorio 2.1 batch launch.

    When `stop` says yes, the game is killed within a moment: `ok` is False, `stopped` True and `results` empty.

    Returns dict with:
      - ok: bool
      - elapsed_sec: float
      - factorio_exe: str
      - results: list[dict] (1 per variant, ordered matching input `variants`)
      - error: str | None

    `standstill`: ticks for which the product is not taken away after the measurement; what is perishable is spoiled
    halfway and the rate is measured again afterwards (`after_standstill_per_sec`, what arrived, and `spoilage_in_product`).
    """
    t0 = time.perf_counter()
    if any(e.name == SILO for v in variants for e in v.entities):
        # rockets start in turns: ten of them, so that the moment the count begins does not decide the result
        measure_ticks = max(measure_ticks, 10 * max(SILO_CYCLE.values()))
    warmup_ticks = _whole_warmup(variants, warmup)
    warmup_ticks, measure_ticks = loop_times(variants, warmup_ticks, measure_ticks)
    from bp_studio.exporter import export_blueprint_string  # it builds on this module

    exe = find_factorio_exe()
    if exe is None:
        return {
            "ok": False,
            "elapsed_sec": 0.0,
            "factorio_exe": "",
            "results": [],
            "error": "Factorio.exe not found on this machine.",
        }
    if not variants:
        return {
            "ok": True,
            "elapsed_sec": 0.0,
            "factorio_exe": str(exe),
            "results": [],
            "error": None,
        }

    rec = get_recipe(cfg.target_recipe)
    target_item = rec.results[0][0] if rec.results else cfg.target_recipe
    target_kind = rec.results[0][2] if rec.results else "item"

    # Pick matching vanilla loader tier for belt tier
    loader_map = {
        "transport-belt": "loader",
        "fast-transport-belt": "fast-loader",
        "express-transport-belt": "express-loader",
        "turbo-transport-belt": "turbo-loader",
    }
    loader_name = loader_map.get(cfg.belt_tier, "turbo-loader")

    payload: list[dict[str, Any]] = []
    def made(c: StudioConfig) -> tuple[str, str]:
        rec = get_recipe(c.target_recipe)
        return (rec.results[0][0], rec.results[0][2]) if rec.results else (c.target_recipe, "item")

    for v in variants:
        c = (own or {}).get(v.variant_id, cfg)
        target_item, target_kind = made(c)
        raw_ins, outs = _detect_io_ports(v, c)
        raw_ins = [{**p, "west": _from_the_left(v, p)} for p in raw_ins]
        shared: dict[tuple[int, int], int] = {}
        for p in raw_ins:
            if p["kind"] == "item":
                shared[(p["x"], p["y"])] = shared.get((p["x"], p["y"]), 0) + 1
        seen: dict[tuple[int, int], int] = {}
        for p in raw_ins:
            t = (p["x"], p["y"])
            if p["kind"] == "item" and shared.get(t, 0) == 2 and "lane" not in p:
                seen[t] = seen.get(t, 0) + 1
                p["lane"] = seen[t]
        raw_ins = [{**p, "rots": spoil_ticks(p["name"]) > 0} for p in raw_ins]
        raw_ins = [{**p, "stack": stack_in(c, p["name"])} if stack_in(c, p["name"]) > 1 else p for p in raw_ins]
        if "bare" in v.strategy_tag.split("|"):
            raw_ins = [{**p, **dict(zip(("dx", "dy"), _way(v, p, False)))} for p in raw_ins]
            outs = [{**p, **dict(zip(("dx", "dy"), _way(v, p, True)))} for p in outs]
        ents_lua = [
            {
                "name": e.name,
                "x": e.x,
                "y": e.y,
                "width": e.width,
                "height": e.height,
                "direction": e.direction.value,
                "quality": e.quality.value,
                "recipe": e.recipe,
                "modules": e.modules,
                "io_type": e.io_type,
                "role": e.role,
                "filters": e.filters,
                "splitter": e.splitter,
                "start": e.start or None,
                "condition": e.condition,
                "hand": e.hand,
            }
            for e in v.entities
            if e.name != "display-panel"
        ]
        one = one_throw(c.target_recipe)
        multi = is_multi(c)
        multi_targets = None
        if multi:
            multi_targets = [
                {"name": get_recipe(o.recipe).results[0][0], "kind": get_recipe(o.recipe).results[0][2], "plan": o.items_per_sec}
                for o in orders_of(c)
            ]
        wants = (
            list(dict.fromkeys([*(t["name"] for t in multi_targets if t["kind"] == "item"), *v.byproducts_per_sec]))
            if multi_targets
            else _item_products(v, target_item, target_kind)
        )
        win_rate = min((t["plan"] for t in multi_targets), default=v.items_per_sec) if multi_targets else (v.items_per_sec / (one[1] if one else 1.0))
        blk = (block_targets or {}).get(v.variant_id)
        payload.append(
            {
                **({"throw": one[0], "chance": one[1]} if one else {}),
                **({"planet": v.planet, "heat": [_outside(v, t) for t in v.heat_inputs]} if v.planet else {}),
                **({"targets": multi_targets} if multi_targets else {}),
                **({"block_target": blk} if blk else {}),
                "variant_id": v.variant_id,
                "tile_width": v.tile_width,
                "tile_height": v.tile_height,
                "target_item": target_item,
                "target_kind": target_kind,
                "loader_name": loader_name,
                "entities": ents_lua,
                "raw_inputs": raw_ins,
                "outputs": outs,
                "wants": wants,
                "plan": v.items_per_sec,
                "window": _window(win_rate, fast and not v.planet),
                "conditions": surface_for(v),
                "eggs": has_eggs(v),
                **({"paste": export_blueprint_string(v, c)} if pasted else {}),
            }
        )

    sandbox = Path(tempfile.mkdtemp(prefix="bp_oracle_"))
    try:
        mods_dir = sandbox / "mods"
        mods_dir.mkdir(parents=True, exist_ok=True)
        # Enable ONLY official Factorio 2.1 + Space Age DLC built-ins (zero third-party mods!)
        mod_list = {
            "mods": [
                {"name": "base", "enabled": True},
                {"name": "elevated-rails", "enabled": True},
                {"name": "quality", "enabled": True},
                {"name": "space-age", "enabled": True},
            ]
        }
        (mods_dir / "mod-list.json").write_text(json.dumps(mod_list, indent=2), encoding="utf-8")

        scen_dir = sandbox / "scenarios" / "bp_oracle"
        scen_dir.mkdir(parents=True, exist_ok=True)
        (scen_dir / "variants_data.lua").write_text("return " + _to_lua_value(payload) + "\n", encoding="utf-8")
        (scen_dir / "control.lua").write_text(_build_control_lua(warmup_ticks, measure_ticks, research_of(cfg), standstill, has_quality_modules(variants), partial=enough is not None) + game_clock.LUA, encoding="utf-8")

        cfg_ini = sandbox / "config.ini"
        write_data_fwd = str(sandbox).replace("\\", "/")
        cfg_ini.write_text(
            "[path]\n"
            "read-data=__PATH__executable__\\..\\..\\data\n"
            f"write-data={write_data_fwd}\n",
            encoding="utf-8",
        )

        def enrich(raw_res: list[dict[str, Any]]) -> list[dict[str, Any]]:
            """The game's answer with each layout compared to its plan."""
            by_id = {v.variant_id: v for v in variants}
            enriched: list[dict[str, Any]] = []
            for r in raw_res:
                vid = r["variant_id"]
                v = by_id.get(vid)
                c = (own or {}).get(vid, cfg)
                target_item = made(c)[0]
                sec = measure_ticks / 60.0
                real_products: dict[str, float] | None = None
                if is_multi(c):
                    deliv = r.get("delivered") or {}
                    frates = r.get("fluid_rates") or {}
                    real_products = {}
                    for o in orders_of(c):
                        it, _, kd = get_recipe(o.recipe).results[0]
                        val = float(frates.get(it, 0.0)) if kd == "fluid" else float(deliv.get(it, 0.0)) / sec
                        real_products[it] = _short(val)
                    blk = r.get("block_target")
                    # Check non-spoilage byproducts are not blocked
                    out_map = {k: float(n) / sec for k, n in deliv.items()} if isinstance(deliv, dict) else {}
                    non_blocked_shares = [
                        real_products[it] / max(1e-9, rate) for it, rate in planned_rates(c).items() if it != blk
                    ]
                    share = min(non_blocked_shares, default=0.0)
                    blocked = [
                        k for k, rate in (v.byproducts_per_sec if v else {}).items()
                        if k != "spoilage" and k in out_map and out_map[k] < rate * share * 0.5
                    ]
                    if blocked:
                        real_products = {k: 0.0 for k in real_products}
                    real_ips = real_products[target_item]
                else:
                    real_ips, blocked = _delivered_rate(r, v, target_item, sec)
                heat = r.get("heat") or {}
                frozen = int(heat.get("frozen") or 0)
                thawed = {}
                if heat:  # one frozen building and the layout does not count, whatever it still made
                    thawed = {"frozen": frozen, "frozen_names": heat["frozen_names"] if isinstance(heat.get("frozen_names"), list) else [],
                              "heat_min": round(float(heat["min"]), 1) if heat.get("min") is not None else None,
                              "heat_log": heat["log"] if isinstance(heat.get("log"), list) else []}
                    if frozen:
                        thawed["rate_while_frozen_per_sec"], real_ips = real_ips, 0.0
                        if real_products is not None:
                            real_products = {k: 0.0 for k in real_products}
                est_ips = round(v.items_per_sec, 3) if v else c.target_items_per_sec
                target_pct = round((real_ips / max(0.001, c.target_items_per_sec)) * 100.0, 1)
                passed_ok = (
                    (all_reach(real_products, c) if real_products is not None else real_ips >= c.target_items_per_sec * 0.85)
                    and int(r.get("failed_placements", 0)) == 0
                    and not frozen
                )
                enriched.append(
                    {
                        "variant_id": vid,
                        "target_item": r.get("target_item", target_item),
                        "real_items_per_sec": real_ips,
                        **(
                            {
                                "real_products": real_products,
                                "products": [
                                    {
                                        "recipe": o.recipe,
                                        "item": get_recipe(o.recipe).results[0][0],
                                        "planned": o.items_per_sec,
                                        "measured": real_products.get(get_recipe(o.recipe).results[0][0], 0.0),
                                        "simulated": None,
                                    }
                                    for o in orders_of(c)
                                ],
                            }
                            if real_products is not None
                            else {}
                        ),
                        **({"block_target": r["block_target"]} if r.get("block_target") else {}),
                        "estimated_items_per_sec": est_ips,
                        "target_items_per_sec": c.target_items_per_sec,
                        "target_achievement_pct": target_pct,
                        "produced_in_window": r.get("produced_in_window", 0),
                        "measure_seconds": r.get("measure_seconds", measure_ticks / 60.0),
                        "machine_count": r.get("machine_count", 0),
                        "machines": r.get("machines") if isinstance(r.get("machines"), list) else [],
                        "working_pct": round(float(r.get("working_pct", 0.0)), 1),
                        "status_breakdown": r.get("status_breakdown", {}),
                        "warm_ticks": r.get("warm_ticks"),
                        "blocked": blocked,
                        "delivered": r.get("delivered") or {},  # items that came out in the measured time, by name
                        **({"better_quality_per_sec": round(r["better_quality"] / (measure_ticks / 60.0), 3)} if r.get("better_quality") else {}),
                        **({"roboports": r["roboports"]} if r.get("roboports") else {}),
                        **({"hatched": int(r["hatched"]), "hatched_at": r["hatched_at"] or [], "oldest_egg": round(r.get("oldest_egg") or 0.0, 3), "oldest_egg_where": r.get("oldest_egg_where", "")} if "hatched" in r else {}),
                        "failed_placements": int(r.get("failed_placements", 0)),
                        "failed_names": r.get("failed_names") if isinstance(r.get("failed_names"), list) else [],
                        "passed": passed_ok,
                        **thawed,
                        **({"after_standstill_per_sec": round(r["after"]["made"] if get_recipe(c.target_recipe).results[0][2] == "fluid" else min(r["after"]["made"], r["after"]["arrived"] / ARRIVES), 3),  # a fluid leaves by a pipe: nothing arrives in a chest
                            "spoilage_in_product": int(r["after"]["spoilage_in_product"]), "spoilage_out": int(r["after"]["spoilage_out"])} if r.get("after") else {}),
                    }
                )
            return enriched

        part_json = sandbox / "script-output" / "oracle_partial.json"
        early: list[list[dict[str, Any]]] = []  # the partial answer that was enough

        def enough_is_measured() -> bool:
            if not enough or not part_json.is_file():
                return False
            try:
                raw = json.loads(part_json.read_text(encoding="utf-8"))
            except (OSError, ValueError):  # being written at this moment
                return False
            if not enough(_rates(enrich(raw), {v.variant_id: v for v in variants})):
                return False
            early.append(raw)
            return True

        total_ticks = warmup_ticks + measure_ticks + 5 + (standstill + RECOVERY_TICKS + measure_ticks if standstill else 0)
        cmd = [
            str(exe),
            "--config",
            str(cfg_ini),
            "--mod-directory",
            str(mods_dir),
            "--disable-audio",
            "--test-scenario",
            "bp_oracle",
            "--test-ticks",
            str(total_ticks),
        ]
        out_json = sandbox / "script-output" / "oracle_result.json"
        # The game is ended as soon as everything is measured, mostly long before the last tick
        proc = run_game(cmd, sandbox, total_ticks, timeout_sec, lambda: out_json.is_file() and _settled(out_json) or bool(stop and stop()) or enough_is_measured())
        if proc is None and not out_json.is_file() and not early:
            return {
                "ok": False,
                "stopped": True,
                "elapsed_sec": round(time.perf_counter() - t0, 2),
                "factorio_exe": str(exe),
                "results": [],
                "error": "stopped",
            }
        if not out_json.is_file() and not early:
            err_tail = (proc.stderr or proc.stdout or "")[-1500:] if proc else ""
            return {
                "ok": False,
                "elapsed_sec": round(time.perf_counter() - t0, 2),
                "factorio_exe": str(exe),
                "results": [],
                "error": f"Factorio oracle did not produce output (exit {proc.returncode}): {err_tail}",
            }

        enriched = enrich(early[0] if early and not out_json.is_file() else json.loads(out_json.read_text(encoding="utf-8")))

        return {
            "ok": True,
            "elapsed_sec": round(time.perf_counter() - t0, 2),
            "factorio_exe": str(exe),
            "results": enriched,
            "error": None,
        }
    finally:
        remove_dir(sandbox)


def verify_backup_isolation(
    variant: BlueprintVariant,
    cfg: StudioConfig,
    measure_ticks: int = 14_400,
    warmup: int | None = None,
    timeout_sec: float = 300.0,
    stop: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """Run one batched Factorio test blocking each product exit in turn and measuring all other products.

    Every non-blocked product must still reach >= 97% of its planned rate (`reaches_rate`).
    """
    orders = orders_of(cfg)
    if len(orders) < 2:
        return {"ok": True, "passed": True, "elapsed_sec": 0.0, "cases": [], "failures": []}
    clones: list[BlueprintVariant] = []
    blocks: dict[str, str] = {}
    for o in orders:
        item = get_recipe(o.recipe).results[0][0]
        vid = f"{variant.variant_id}__block_{item}"
        clones.append(variant.model_copy(update={"variant_id": vid}))
        blocks[vid] = item
    rep = _verify_once(clones, cfg, measure_ticks, timeout_sec, warmup, stop, True, block_targets=blocks)
    if not rep["ok"]:
        return {"ok": False, "passed": False, "elapsed_sec": rep["elapsed_sec"], "error": rep.get("error"), "cases": [], "failures": [rep.get("error") or "Factorio failed"]}
    cases: list[dict[str, Any]] = []
    failures: list[str] = []
    by_vid = {r["variant_id"]: r for r in rep["results"]}
    # Retry with full warmup any case that warmed early yet fell short
    retry_clones: list[BlueprintVariant] = []
    for clone in clones:
        r = by_vid.get(clone.variant_id)
        if not r:
            continue
        blk = blocks[clone.variant_id]
        rp = r.get("real_products") or {}
        short = [
            o for o in orders
            if (it := get_recipe(o.recipe).results[0][0]) != blk and not reaches_rate(rp.get(it, 0.0), o.items_per_sec, o.recipe)
        ]
        if short and r.get("warm_ticks") is not None and r["warm_ticks"] < _whole_warmup([clone], warmup):
            retry_clones.append(clone)
    if retry_clones and not (stop and stop()):
        second = _verify_once(retry_clones, cfg, measure_ticks, timeout_sec, warmup, stop, False, block_targets=blocks)
        if second["ok"]:
            for r in second["results"]:
                by_vid[r["variant_id"]] = r
            rep["elapsed_sec"] = round(rep["elapsed_sec"] + second["elapsed_sec"], 2)

    for clone in clones:
        blk = blocks[clone.variant_id]
        r = by_vid.get(clone.variant_id)
        rp = (r.get("real_products") or {}) if r else {}
        others: dict[str, float] = {}
        short_msgs: list[str] = []
        failed_place = int(r.get("failed_placements", 0)) if r else 1
        for o in orders:
            it = get_recipe(o.recipe).results[0][0]
            if it == blk:
                continue
            got = float(rp.get(it, 0.0))
            others[it] = got
            if not reaches_rate(got, o.items_per_sec, o.recipe):
                pct = round(got / max(1e-9, o.items_per_sec) * 100.0, 1)
                msg = f"When {blk} backs up, {it} drops to {got}/s ({pct}% of {o.items_per_sec}/s)"
                short_msgs.append(msg)
                failures.append(msg)
        if failed_place:
            msg = f"When {blk} backs up, {failed_place} placement(s) failed"
            short_msgs.append(msg)
            failures.append(msg)
        cases.append({"blocked": blk, "others": others, "passed": not short_msgs, "short": short_msgs})
    return {
        "ok": True,
        "passed": not failures and len(cases) == len(orders),
        "elapsed_sec": rep["elapsed_sec"],
        "cases": cases,
        "failures": failures,
    }
