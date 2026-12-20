-- Runs blueprints made by people in Factorio, by the rules our own layouts are measured with.
-- Each one stands on its own surface. Belts that can be reached from outside get what the machines along them need,
-- fluids go into pipe systems that reach the edge, power reaches one network only, and the product is taken away
-- wherever a belt ends or a chest fills. The rate counts the parts of crafts made inside the window too.

local rivals = require("rivals_data")
local settings = require("rivals_settings")

local WARMUP = settings.warmup
local MEASURE = settings.measure
local END_TICK = WARMUP + MEASURE

local CONTAINERS = {["container"] = true, ["logistic-container"] = true}
local SAMPLE = 120
-- A mall: how often the watched chests are looked at, and whether the game ends once all of them are full (4.14.5)
local FILL_EVERY = settings.fill_every or 60
local STOP_WHEN_FULL = settings.stop_when_full or false

local function set_of(list)
  local s = {}
  for _, n in ipairs(list or {}) do s[n] = true end
  return s
end

local function status_name(st)
  for k, v in pairs(defines.entity_status) do
    if v == st then return k end
  end
  return tostring(st)
end

local STEP = {[defines.direction.north] = {0, -1}, [defines.direction.east] = {1, 0},
              [defines.direction.south] = {0, 1}, [defines.direction.west] = {-1, 0}}

-- The exit of an underground entry: the first one of its kind ahead, facing the same way
local function exit_of(e)
  local d = STEP[e.direction]
  if not d then return nil end
  for k = 1, (e.prototype.max_underground_distance or 10) do
    local found = e.surface.find_entities_filtered({position = {e.position.x + d[1] * k, e.position.y + d[2] * k},
      name = e.name, type = "underground-belt"})
    local u = found[1]
    if u and (u.direction == e.direction or u.direction == (e.direction + 8) % 16) then
      if u.belt_to_ground_type == "output" then return u end
      return nil
    end
  end
  return nil
end

-- Where the belt hands its items on to, following undergrounds and splitters
local function next_belts(e)
  local out = {}
  if e.type == "underground-belt" and e.belt_to_ground_type == "input" then
    local u = exit_of(e)
    if u then out[#out + 1] = u end
  else
    for _, n in ipairs(e.belt_neighbours.outputs or {}) do out[#out + 1] = n end
  end
  return out
end

local function has_input(e)
  return #(e.belt_neighbours.inputs or {}) > 0
end

local function key(x, y) return tostring(x) .. "," .. tostring(y) end

-- A belt start can be fed from outside when nothing stands between it and the edge (4.14.2: before, a belt that
-- started in the middle of a layout was fed too, as if items appeared there). Behind it, or for a plain belt also from
-- either side: a belt that comes in from the side of a belt with nothing behind it turns into a curve and feeds it whole.
local function reachable(e, st)
  local d = STEP[e.direction]
  if not d then return false end
  local rays = {{e.position.x, e.position.y, d}}
  if e.type == "splitter" then  -- two tiles wide, across its direction
    rays = {{e.position.x - d[2] * 0.5, e.position.y - d[1] * 0.5, d}, {e.position.x + d[2] * 0.5, e.position.y + d[1] * 0.5, d}}
  elseif e.type == "transport-belt" then
    rays[#rays + 1] = {e.position.x, e.position.y, {d[2], -d[1]}}
    rays[#rays + 1] = {e.position.x, e.position.y, {-d[2], d[1]}}
  end
  for _, s in ipairs(rays) do
    local x, y, clear = s[1], s[2], true
    local d = s[3]
    for _ = 1, st.width + st.height do
      x, y = x - d[1], y - d[2]
      local tx, ty = math.floor(x) - st.x0, math.floor(y) - st.y0
      if tx < 0 or ty < 0 or tx >= st.width or ty >= st.height then break end
      local tile = {{math.floor(x) + 0.1, math.floor(y) + 0.1}, {math.floor(x) + 0.9, math.floor(y) + 0.9}}
      -- A constant combinator there is the sign people put at an entry (`hint`): it marks the way in, it does not block it
      local blocked = false
      for _, o in ipairs(e.surface.find_entities_filtered({area = tile})) do
        if o.type ~= "constant-combinator" then blocked = true end
      end
      if blocked then
        clear = false
        break
      end
    end
    if clear then return true end
  end
  return false
end

-- Parts of crafts of the product that are under way: counted at both ends of the window, so a short window does not
-- jump by whole crafts (12 machines of 32 s crafts measured 0.783/s in 2 minutes where 0.75/s is the most)
local function progress(st)
  local made = 0
  for _, m in ipairs(st.machines) do
    if m.ent.valid then
      local recipe = m.ent.get_recipe()
      for _, p in pairs(recipe and recipe.products or {}) do
        if p.name == st.target then
          local amount = (p.amount or ((p.amount_min or 0) + (p.amount_max or 0)) / 2) * (p.probability or 1)
          made = made + ((m.ent.crafting_progress or 0) + (m.ent.bonus_progress or 0)) * amount
        end
      end
    end
  end
  return made
end

-- What the machines along the belt from here need from outside, most wanted first.
-- A belt that something inside puts items on before any machine takes from it is not an entry.
local function wanted_along(start, pickers, droppers, external)
  local seen, queue, want = {}, {start}, {}
  local n, taken, inner = 0, false, false
  while #queue > 0 and n < 4000 do
    local e = table.remove(queue, 1)
    if e.valid and not seen[e.unit_number] then
      seen[e.unit_number] = true
      n = n + 1
      if droppers[e.unit_number] and not taken then inner = true end
      for _, ins in ipairs(pickers[e.unit_number] or {}) do
        taken = true
        local target = ins.surface.find_entities_filtered({position = ins.drop_position, type = {"assembling-machine", "furnace"}})[1]
        local recipe = target and target.valid and target.type ~= "furnace" and target.get_recipe()
        for _, ing in pairs(recipe and recipe.ingredients or {}) do
          if ing.type ~= "fluid" and external[ing.name] then want[ing.name] = (want[ing.name] or 0) + 1 end
        end
      end
      for _, nx in ipairs(next_belts(e)) do queue[#queue + 1] = nx end
    end
  end
  local list = {}
  for name, c in pairs(want) do list[#list + 1] = {name = name, count = c} end
  table.sort(list, function(a, b) return a.count > b.count or (a.count == b.count and a.name < b.name) end)
  return list, inner
end

-- Authors often mark an entry with a constant combinator next to it that shows the item
local function hint(e, external)
  local box = e.bounding_box
  local found = {}
  for _, cc in ipairs(e.surface.find_entities_filtered({type = "constant-combinator",
      area = {{box.left_top.x - 1, box.left_top.y - 1}, {box.right_bottom.x + 1, box.right_bottom.y + 1}}})) do
    local cb = cc.get_control_behavior()
    for _, section in ipairs(cb and cb.sections or {}) do
      for _, f in ipairs(section.filters or {}) do
        local name = f.value and f.value.name
        if name and external[name] and #found < 2 then found[#found + 1] = name end
      end
    end
  end
  if #found == 0 then return nil end
  return {found[1], found[2] or found[1]}
end

local function setup_one(idx, r, force)
  local half = math.ceil(math.max(r.width or 40, r.height or 40) / 2) + 24
  local surf = game.create_surface("rival_" .. idx, {width = half * 4, height = half * 4,
    autoplace_controls = {}, default_enable_all_autoplace_controls = false})
  surf.always_day = true
  for _, c in ipairs(r.conditions or {}) do surf.set_property(c.property, c.value) end
  surf.request_to_generate_chunks({0, 0}, math.ceil(half / 32) + 1)
  surf.force_generate_chunk_requests()
  local tiles = {}
  for ty = -half, half do
    for tx = -half, half do tiles[#tiles + 1] = {name = "lab-dark-1", position = {tx, ty}} end
  end
  surf.set_tiles(tiles)

  local st = {id = r.id, surface = surf.name, target = r.target, kind = r.kind or "item", failed = 0, failed_names = {},
              feeds = {}, sinks = {}, chests = {}, requesters = {}, machines = {}, wet = {}, dry = {}, samples = 0, c0 = 0}
  storage.state[idx] = st

  local inv = game.create_inventory(1)
  local stack = inv[1]
  if stack.import_stack(r.bp) ~= 0 and not stack.is_blueprint then
    st.error = "the string does not import"
    inv.destroy()
    return
  end
  local ghosts = stack.build_blueprint({surface = surf, force = force, position = {0, 0},
    build_mode = defines.build_mode.forced, skip_fog_of_war = false}) or {}
  inv.destroy()
  for _, g in ipairs(ghosts) do
    if g.valid then
      if g.type == "tile-ghost" then
        g.destroy()
      else
        local gname = g.ghost_name
        local _, ent = g.revive({raise_revive = false})
        if not ent then
          st.failed = st.failed + 1
          if #st.failed_names < 8 then st.failed_names[#st.failed_names + 1] = gname end
          if g.valid then g.destroy() end
        end
      end
    end
  end
  -- Modules and other things the blueprint asks to put in
  for _, p in ipairs(surf.find_entities_filtered({type = "item-request-proxy"})) do
    local target = p.proxy_target
    if target and target.valid then
      for _, plan in ipairs(p.insert_plan or {}) do
        for _, place in ipairs((plan.items or {}).in_inventory or {}) do
          local slot = target.get_inventory(place.inventory)
          if slot and slot[place.stack + 1] then
            slot[place.stack + 1].set_stack({name = plan.id.name, quality = plan.id.quality or "normal", count = place.count or 1})
          end
        end
      end
    end
    p.destroy()
  end

  -- Everything that stands, and the rectangle around it
  local all = surf.find_entities_filtered({force = force})
  local x0, y0, x1, y1 = math.huge, math.huge, -math.huge, -math.huge
  for _, e in ipairs(all) do
    local b = e.bounding_box
    x0, y0 = math.min(x0, b.left_top.x), math.min(y0, b.left_top.y)
    x1, y1 = math.max(x1, b.right_bottom.x), math.max(y1, b.right_bottom.y)
  end
  st.x0, st.y0 = math.floor(x0 + 0.01), math.floor(y0 + 0.01)
  st.width, st.height = math.ceil(x1 - 0.01) - st.x0, math.ceil(y1 - 0.01) - st.y0

  -- Chests to watch (a mall): the tick the first item came, the chest was half full and full (4.14.5)
  st.fill = {}
  for _, f in ipairs(r.fill or {}) do
    local found = surf.find_entities_filtered({position = {st.x0 + f.x + 0.5, st.y0 + f.y + 0.5}, type = {"container", "logistic-container"}})[1]
    st.fill[#st.fill + 1] = {ent = found, x = f.x, y = f.y, name = f.name, count = f.count, first = -1, half = -1, full = -1}
  end

  -- Power: one endless source, wired to the biggest network of poles. As in a real game, a group of poles that is not
  -- joined to the rest stays dark (4.14.2: before, every separate group got its own wire)
  local poles_of, sizes = {}, {}
  for _, e in ipairs(surf.find_entities_filtered({type = "electric-pole", force = force})) do
    local id = e.electric_network_id
    if id then
      sizes[id] = (sizes[id] or 0) + 1
      poles_of[id] = poles_of[id] or e
    end
  end
  local biggest, most, nets = nil, 0, 0
  for id, n in pairs(sizes) do
    nets = nets + 1
    if n > most then biggest, most = id, n end
  end
  st.dark_networks = math.max(0, nets - 1)
  local source = surf.create_entity({name = "electric-energy-interface", position = {st.x0 - 6, st.y0 - 6}, force = force})
  local pole = surf.create_entity({name = "medium-electric-pole", position = {st.x0 - 8.5, st.y0 - 8.5}, force = force})
  local copper = defines.wire_connector_id.pole_copper
  if biggest then
    pole.get_wire_connector(copper, true).connect_to(poles_of[biggest].get_wire_connector(copper, true), false)
  end
  local _ = source

  local external = set_of(r.external)
  local waste = set_of(r.waste)
  waste[r.target] = true
  -- Belts and chests hold items only: a fluid product (sulfuric acid) is taken from the machines instead (st.dry)
  st.waste = {}
  for name in pairs(waste) do
    if prototypes.item[name] then st.waste[name] = true end
  end
  local pickers, droppers = {}, {}
  local belt_kinds = {"transport-belt", "underground-belt", "splitter"}
  for _, e in ipairs(all) do
    if e.valid and e.type == "inserter" then
      -- Right after building an inserter does not know its targets yet, so look where its hand reaches
      local from = surf.find_entities_filtered({position = e.pickup_position, type = belt_kinds})[1]
      if from then
        local list = pickers[from.unit_number] or {}
        list[#list + 1] = e
        pickers[from.unit_number] = list
      end
      local to = surf.find_entities_filtered({position = e.drop_position, type = belt_kinds})[1]
      if to then droppers[to.unit_number] = true end
    end
  end
  local produced = {}
  for _, e in ipairs(all) do
    if e.valid and (e.type == "assembling-machine" or e.type == "furnace") then
      local recipe = e.get_recipe()
      st.machines[#st.machines + 1] = {ent = e, recipe = recipe and recipe.name or "", samples = {}, short = {}}
      if recipe then
        for _, p in pairs(recipe.products) do produced[p.name] = true end
      end
    end
  end
  -- Fluids from outside go into the machines whose pipe system reaches the edge of the layout (one fluid system of
  -- Factorio 2 shares its contents at once, so putting it into the machine is the same as into the pipe at the edge).
  -- A machine whose pipes do not reach out gets nothing, as in a real game (4.14.2: before, every machine got it)
  local edge_segments, checked = {}, true
  local function touches_edge(e)
    local b = e.bounding_box
    return b.left_top.x < st.x0 + 0.99 or b.left_top.y < st.y0 + 0.99
      or b.right_bottom.x > st.x0 + st.width - 0.99 or b.right_bottom.y > st.y0 + st.height - 0.99
  end
  local scanned, failed = 0, 0
  for _, e in ipairs(all) do
    -- Asking a belt or a chest for its fluidbox raises an error, so every entity is asked on its own
    local ok, boxes = pcall(function() return e.valid and touches_edge(e) and e.fluidbox or nil end)
    if ok and boxes and #boxes > 0 then
      for i = 1, #boxes do
        local good, seg = pcall(boxes.get_fluid_segment_id, i)
        if good then
          scanned = scanned + 1
          if seg then edge_segments[seg] = true end
        else
          failed = failed + 1
        end
      end
    end
  end
  if failed > 0 and scanned == 0 then checked = false end
  local function fed_from_edge(ent, name)
    if not checked then return true end
    if touches_edge(ent) then return true end
    local ok, found = pcall(function()
      for i = 1, #ent.fluidbox do
        local locked = ent.fluidbox.get_locked_fluid(i)
        local seg = ent.fluidbox.get_fluid_segment_id(i)
        if (locked == nil or locked == name) and seg and edge_segments[seg] then return true end
      end
      return false
    end)
    return (not ok) or found
  end
  st.fluid_check = checked and "edge" or "skipped"
  st.unfed = {}
  for _, m in ipairs(st.machines) do
    local recipe = m.ent.get_recipe()
    for _, ing in pairs(recipe and recipe.ingredients or {}) do
      if ing.type == "fluid" and not produced[ing.name] then
        if fed_from_edge(m.ent, ing.name) then
          st.wet[#st.wet + 1] = {ent = m.ent, name = ing.name}
        else
          st.unfed[#st.unfed + 1] = ing.name
        end
      end
    end
    for _, p in pairs(recipe and recipe.products or {}) do
      if p.type == "fluid" and waste[p.name] then st.dry[#st.dry + 1] = {ent = m.ent, name = p.name} end
    end
  end

  local overrides = r.overrides or {}
  for _, e in ipairs(all) do
    if e.valid and (e.type == "transport-belt" or e.type == "underground-belt" or e.type == "splitter") then
      local bx, by = math.floor(e.position.x) - st.x0, math.floor(e.position.y) - st.y0
      local edge = bx == 0 or by == 0 or bx == st.width - 1 or by == st.height - 1
      local starts = e.type ~= "underground-belt" or e.belt_to_ground_type == "input"
      -- A start set by hand (overrides) is fed wherever it is; the others only when a belt can reach them from outside
      if starts and not has_input(e) and (overrides[key(bx, by)] or edge or reachable(e, st)) then
        local want, inner = wanted_along(e, pickers, droppers, external)
        local fixed = overrides[key(bx, by)] or (#want > 0 and hint(e, external)) or nil
        local lanes, how = nil, "auto"
        if fixed then
          lanes = {fixed[1] ~= "" and fixed[1] or nil, fixed[2] ~= "" and fixed[2] or nil}
          how = overrides[key(bx, by)] and "set" or "sign"
        elseif not inner and #want == 1 then
          lanes = {want[1].name, want[1].name}
        elseif not inner and #want >= 2 then
          lanes = {want[1].name, want[2].name}
        end
        if lanes and (lanes[1] or lanes[2]) then
          local names = {}
          for _, w in ipairs(want) do names[#names + 1] = w.name .. ":" .. w.count end
          st.feeds[#st.feeds + 1] = {ent = e, x = bx, y = by, edge = edge, lanes = lanes, how = how, want = names}
        end
      end
      -- A mall keeps its belts: they stop where they end and back up, as in a real game
      if not r.keep_belts and #next_belts(e) == 0 and not (e.type == "underground-belt" and e.belt_to_ground_type == "input") then
        st.sinks[#st.sinks + 1] = e
      end
    elseif e.valid and CONTAINERS[e.type] then
      local requests = {}
      if e.type == "logistic-container" and e.get_requester_point then
        local point = e.get_requester_point()
        for _, section in ipairs(point and point.sections or {}) do
          for _, f in ipairs(section.filters or {}) do
            if f.value and f.value.name and (f.min or 0) > 0 then
              requests[#requests + 1] = {name = f.value.name, quality = f.value.quality or "normal", count = f.min}
            end
          end
        end
      end
      if #requests > 0 then st.requesters[#st.requesters + 1] = {ent = e, requests = requests} end
      st.chests[#st.chests + 1] = e
    end
  end
end

local function feed(st)
  for _, f in ipairs(st.feeds) do
    if f.ent.valid then
      for lane = 1, 2 do
        local item = f.lanes[lane]
        if item then
          -- A splitter takes in on its first four lines: two belts, two lanes each
          for _, i in ipairs(f.ent.type == "splitter" and {lane, lane + 2} or {lane}) do
            local line = f.ent.get_transport_line(i)
            if line.can_insert_at_back() then line.insert_at_back({name = item, count = 1}) end
          end
        end
      end
    end
  end
  for _, s in ipairs(st.sinks) do
    if s.valid then
      for lane = 1, s.get_max_transport_line_index() do
        local line = s.get_transport_line(lane)
        for name in pairs(st.waste) do
          local n = line.get_item_count(name)
          if n > 0 then line.remove_item({name = name, count = n}) end
        end
      end
    end
  end
end

-- Take a fluid product out of a machine. remove_fluid changed between game versions, so the ways are tried in turn and
-- the first that works is kept; the last resort empties the machine (its inputs come back right after, in refill)
local DRAIN = {
  function(e, name) return e.remove_fluid({name = name, amount = 100000}) end,
  function(e, name) return e:remove_fluid({name = name, amount = 100000}) end,
  function(e, name) return e.remove_fluid(name, 100000) end,
  function(e, name) e.clear_fluid_inside() return 0 end,
}

local function drain(st, e, name)
  for k = st.drain or 1, #DRAIN do
    if pcall(DRAIN[k], e, name) then
      st.drain = k
      return
    end
  end
end

local function refill(st)
  for _, d in ipairs(st.dry) do
    if d.ent.valid then drain(st, d.ent, d.name) end
  end
  for _, w in ipairs(st.wet) do
    if w.ent.valid then w.ent.insert_fluid({name = w.name, amount = 1000}) end
  end
  for _, rq in ipairs(st.requesters) do
    if rq.ent.valid then
      for _, q in ipairs(rq.requests) do
        local have = rq.ent.get_item_count({name = q.name, quality = q.quality})
        if have < q.count then rq.ent.insert({name = q.name, quality = q.quality, count = q.count - have}) end
      end
    end
  end
  for _, c in ipairs(st.chests) do
    if c.valid then
      local inv = c.get_inventory(defines.inventory.chest)
      if inv then
        for name in pairs(st.waste) do
          local n = inv.get_item_count(name)
          if n > 0 then inv.remove({name = name, count = n}) end
        end
      end
    end
  end
end

local function count(st)
  local surf = game.surfaces[st.surface]
  if not surf then return 0 end
  local force = game.forces["player"]
  if st.kind == "fluid" then return force.get_fluid_production_statistics(surf).get_input_count(st.target) end
  return force.get_item_production_statistics(surf).get_input_count(st.target)
end

local function setup_all()
  storage.state = {}
  local force = game.forces["player"]
  force.enable_all_recipes()
  force.inserter_stack_size_bonus = 2
  force.bulk_inserter_capacity_bonus = 10
  force.belt_stack_size_bonus = 3
  for idx, r in ipairs(rivals) do
    local ok, err = pcall(setup_one, idx, r, force)
    if not ok then
      storage.state[idx] = storage.state[idx] or {id = r.id, feeds = {}, sinks = {}, chests = {}, requesters = {}, machines = {}, wet = {}, dry = {}}
      storage.state[idx].error = tostring(err)
    end
  end
end

script.on_init(setup_all)

script.on_event(defines.events.on_tick, function(event)
  local tick = event.tick
  if not storage.state then setup_all() end
  for _, st in ipairs(storage.state) do
    if not st.error then
      feed(st)
      if tick % 30 == 0 then refill(st) end
      if tick % FILL_EVERY == 0 then
        for _, f in ipairs(st.fill or {}) do
          if f.full < 0 and f.ent and f.ent.valid then
            local n = f.ent.get_item_count(f.name)
            if n > 0 and f.first < 0 then f.first = tick end
            if n * 2 >= f.count and f.half < 0 then f.half = tick end
            if n >= f.count then f.full = tick end
          end
        end
      end
      if tick == WARMUP then
        st.c0 = count(st)
        st.p0 = progress(st)
      end
      if tick > WARMUP and tick <= END_TICK and tick % SAMPLE == 0 then
        st.samples = st.samples + 1
        for _, m in ipairs(st.machines) do
          if m.ent.valid then
            local sn = status_name(m.ent.status)
            m.samples[sn] = (m.samples[sn] or 0) + 1
            local recipe = m.ent.get_recipe()
            if recipe and (sn == "item_ingredient_shortage" or sn == "fluid_ingredient_shortage") then
              for _, ing in pairs(recipe.ingredients) do
                local have = ing.type == "fluid" and m.ent.get_fluid_count(ing.name) or m.ent.get_item_count(ing.name)
                if have < ing.amount then m.short[ing.name] = (m.short[ing.name] or 0) + 1 end
              end
            end
          end
        end
      end
    end
  end
  if storage.written then return end
  local all_full = false
  if STOP_WHEN_FULL and tick > 0 and tick % FILL_EVERY == 0 then
    -- every watched chest found and full (4.14.6: logistic chests were not found, so "all full" held at the start)
    all_full = true
    for _, st in ipairs(storage.state) do
      if st.error or #(st.fill or {}) == 0 then all_full = false end
      for _, f in ipairs(st.fill or {}) do
        if f.full < 0 or not f.ent then all_full = false end
      end
    end
  end
  if tick == END_TICK or all_full then
    storage.written = true
    local out = {}
    for _, st in ipairs(storage.state) do
      local feeds, machines = {}, {}
      for _, f in ipairs(st.feeds) do
        feeds[#feeds + 1] = {x = f.x, y = f.y, edge = f.edge, lanes = {f.lanes[1] or "", f.lanes[2] or ""}, how = f.how, want = f.want}
      end
      for _, m in ipairs(st.machines) do
        if m.ent.valid then
          machines[#machines + 1] = {
            x = math.floor(m.ent.position.x) - (st.x0 or 0), y = math.floor(m.ent.position.y) - (st.y0 or 0),
            recipe = m.recipe, working_pct = (m.samples["working"] or 0) / math.max(1, st.samples) * 100.0,
            samples = m.samples, short = m.short, made = m.ent.products_finished,
          }
        end
      end
      out[#out + 1] = {
        id = st.id, error = st.error or "",
        rate = (st.error or not st.c0) and 0 or (count(st) - st.c0 + progress(st) - (st.p0 or 0)) / (math.max(1, math.min(MEASURE, tick - WARMUP)) / 60.0),
        stopped_at = tick,
        dark_networks = st.dark_networks or 0, unfed = st.unfed or {}, fluid_check = st.fluid_check or "",
        width = st.width or 0, height = st.height or 0, failed = st.failed or 0, failed_names = st.failed_names or {},
        feeds = feeds, machines = machines, sinks = #(st.sinks or {}),
        fill = (function()
          local o = {}
          for _, f in ipairs(st.fill or {}) do
            o[#o + 1] = {x = f.x, y = f.y, name = f.name, count = f.count, found = f.ent ~= nil, first = f.first, half = f.half, full = f.full}
          end
          return o
        end)(),
      }
    end
    helpers.write_file("rival_result.json", helpers.table_to_json(out), false)
  end
end)
