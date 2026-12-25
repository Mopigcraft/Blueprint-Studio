"""Small layouts for single rules: quality of machines, inserters, beacons and modules, splitters (joining, priority,
filter) and a stack inserter with a low hand limit -> benchmarks/sim/parts.json

    python tools/sim_parts.py                    compares the simulator with what was recorded
    python tools/sim_parts.py --held             ... on the third set aside; use it once the rules are final, never to tune them
    python tools/sim_parts.py record             records in Factorio

Kept for every exit: things a second by item on the left and the right lane, and the first arrivals in their order.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import tempfile

from bp_studio.catalog import RESEARCH
from bp_studio.models import BlueprintVariant, Direction21, PlacedEntity, StudioConfig
from bp_studio.oracle import _to_lua_value, find_factorio_exe
from bp_studio.procs import GAMES, remove_dir, run_stoppable
from bp_studio.simulator import KINDS, run, spec_of

OUT = Path(__file__).resolve().parents[1] / "benchmarks" / "sim" / "parts.json"
QUALITIES = ("normal", "uncommon", "rare", "epic", "legendary")
ARMS = ("inserter", "long-handed-inserter", "fast-inserter", "bulk-inserter", "stack-inserter")
TIERS = {"transport-belt": ("loader", "splitter"), "fast-transport-belt": ("fast-loader", "fast-splitter"),
         "express-transport-belt": ("express-loader", "express-splitter"), "turbo-transport-belt": ("turbo-loader", "turbo-splitter")}
Y, F, X, T = TIERS
SIZES = {"assembling-machine-2": 3, "assembling-machine-3": 3, "electromagnetic-plant": 4, "beacon": 3}
START, END = 3_600, 10_800


def held(test: str) -> bool:
    return int(hashlib.sha1(test.encode()).hexdigest(), 16) % 3 == 0


# -- the layouts ----------------------------------------------------------------------------------------------------

def ent(name: str, x: int, y: int, d: int = 0, **more) -> dict:
    return {"name": name, "x": x, "y": y, "dir": d, **more}


def line(belt: str, y: int, x0: int, x1: int) -> list[dict]:
    return [ent(belt, x, y, 4) for x in range(x0, x1)]


def works(test: str, group: str, *, recipe: str = "iron-gear-wheel", item: str = "iron-plate", machine: str = "assembling-machine-3", mq: str = "normal",
          arm: str = "stack-inserter", aq: str = "normal", beacons: int = 0, bq: str = "normal", modules: dict | None = None, hand: int = 0, out_arm: str = "") -> dict:
    """A belt, an inserter, a machine, an inserter, a belt."""
    reach = 2 if arm.startswith("long") else 1
    size = SIZES[machine]
    top, bottom = reach + 1, reach + 1 + size
    out = out_arm or arm
    reach_out = 2 if out.startswith("long") else 1
    exit_y = bottom + reach_out
    es = line(T, 0, 0, 5) + line(T, exit_y, 0, 8)
    es += [ent(arm, 2, reach, 0, quality=aq), ent(machine, 1, top, 0, quality=mq, recipe=recipe, modules=modules or {}),
           ent(out, 2, bottom, 0, quality=aq, **({"hand": hand} if hand else {}))]
    es += [ent("beacon", x, top, 0, quality=bq, modules={"speed-module-3": 2}) for x in (1 + size, -2)[:beacons]]
    return {"id": test, "group": group, "entities": es, "feeds": [{"x": 0, "y": 0, "item": item, "lane": 0}], "exits": [{"x": 7, "y": exit_y}]}


def split(test: str, group: str, ins: list, outs: list, belt: str = X, **settings) -> dict:
    """One splitter. `ins` and `outs` are its two sides, left (north) first. A way in: None, or (belt, item, lanes) with
    lanes 0 = both from a loader, 1 = left, 2 = right, or a pair of items, one for each lane. A way out: None, or the belt
    it goes on; "stop" for a belt that ends without anyone taking from it."""
    es, feeds, exits = [], [], []
    for y, way in enumerate(ins):
        if way is None:
            continue
        back, item, lanes = way
        es += line(back, y, 0, 3) + line(belt, y, 3, 4)
        if isinstance(item, tuple):
            feeds += [{"x": 0, "y": y, "item": i, "lane": k + 1} for k, i in enumerate(item)]
        else:
            feeds.append({"x": 0, "y": y, "item": item, "lane": lanes})
    es.append(ent(TIERS[belt][1], 4, 0, 4, **settings))
    for y, way in enumerate(outs):
        if way is None:
            continue
        es += line(belt, y, 5, 6) + line(belt if way == "stop" else way, y, 6, 10)
        if way != "stop":
            exits.append({"x": 9, "y": y})
    return {"id": test, "group": group, "entities": es, "feeds": feeds, "exits": exits}


def mixer(test: str, group: str, ways: list, out: str, belt: str = X) -> dict:
    """Three ways in, two splitters one after the other, one way out."""
    es, feeds = [], []
    for y, (back, item) in enumerate(ways):
        es += line(back, y, 0, 3) + (line(belt, y, 3, 4) if y < 2 else line(belt, y, 3, 7))
        feeds.append({"x": 0, "y": y, "item": item, "lane": 0})
    es += [ent(TIERS[belt][1], 4, 0, 4)] + line(belt, 1, 5, 7) + [ent(TIERS[belt][1], 7, 1, 4)] + line(out, 1, 8, 12)
    return {"id": test, "group": group, "entities": es, "feeds": feeds, "exits": [{"x": 11, "y": 1}]}


def tests() -> list[dict]:
    out = []
    for q in QUALITIES:
        for arm in ARMS:
            out.append(works(f"q/{arm}/{q}", "quality", arm=arm, mq=q, aq=q))
        out.append(works(f"q/machine-only/{q}", "quality", mq=q))
        out.append(works(f"q/arms-only/{q}", "quality", arm="fast-inserter", aq=q, mq="legendary"))
        out.append(works(f"q/am2/{q}", "quality", machine="assembling-machine-2", mq=q, aq="legendary"))
        out.append(works(f"q/emp/{q}", "quality", machine="electromagnetic-plant", recipe="copper-cable", item="copper-plate", mq=q, aq="legendary"))
        out.append(works(f"q/beacon2/{q}", "beacons", machine="assembling-machine-2", mq=q, aq="legendary", beacons=2, bq=q))
        out.append(works(f"q/beacon1-mixed/{q}", "beacons", mq="normal", aq="legendary", beacons=1, bq=q))
        out.append(works(f"q/prod3/{q}", "modules", machine="assembling-machine-2", mq=q, aq="legendary", modules={"productivity-module-3": 2}))
        out.append(works(f"q/speed2/{q}", "modules", machine="assembling-machine-2", mq=q, aq="legendary", modules={"speed-module-2": 2}))

    both = lambda belt, item: (belt, item, 0)  # noqa: E731
    for belt in (Y, F, X, T):
        s = belt.split("transport")[0] or "yellow-"
        out.append(split(f"s/{s}join-two", "join", [both(belt, "iron-plate"), both(belt, "copper-plate")], [belt, None], belt))
        out.append(split(f"s/{s}join-same", "join", [both(belt, "iron-plate"), both(belt, "iron-plate")], [belt, None], belt))
        out.append(split(f"s/{s}join-two-lower", "join", [both(belt, "iron-plate"), both(belt, "copper-plate")], [None, belt], belt))
    fe, cu, st = "iron-plate", "copper-plate", "steel-plate"
    cases = {
        "lane-left": [(X, fe, 1), (X, cu, 1)], "lane-right": [(X, fe, 2), (X, cu, 2)], "lanes-apart": [(X, fe, 1), (X, cu, 2)],
        "full-and-half": [(X, fe, 0), (X, cu, 1)], "half-and-full": [(X, fe, 2), (X, cu, 0)], "slow-lower": [(X, fe, 0), (Y, cu, 0)],
        "slow-upper": [(Y, fe, 0), (X, cu, 0)], "both-slow": [(Y, fe, 0), (Y, cu, 0)], "two-kinds-a-side": [(X, (fe, st), 0), (X, (cu, "plastic-bar"), 0)],
    }
    for name, ins in cases.items():
        out.append(split(f"s/{name}/one", "join", ins, [X, None]))
        out.append(split(f"s/{name}/two", "two", ins, [X, X]))
        out.append(split(f"s/{name}/narrow", "two", ins, [Y, "stop"]))
    out.append(split("s/one-to-two", "two", [(X, fe, 0), None], [X, X]))
    out.append(split("s/one-to-two-slow", "two", [(X, (fe, cu), 0), None], [Y, X]))
    out.append(split("s/two-slow-outs", "two", [(X, fe, 0), (X, cu, 0)], [Y, Y]))
    out.append(split("s/one-slow-out", "two", [(X, fe, 0), (X, cu, 0)], [Y, X]))
    out.append(split("s/other-slow-out", "two", [(X, fe, 0), (X, cu, 0)], [X, Y]))
    out.append(mixer("s/three", "join", [(X, fe), (X, cu), (X, st)], X))
    out.append(mixer("s/three-narrow", "join", [(X, fe), (X, cu), (X, st)], Y))

    for side in ("left", "right"):
        for name, ins in (("full", [(X, fe, 0), (X, cu, 0)]), ("lanes", [(X, fe, 0), (X, cu, 1)]), ("slow-first", [(Y, fe, 0), (X, cu, 0)]), ("slow-second", [(X, fe, 0), (Y, cu, 0)])):
            out.append(split(f"p/in-{side}/{name}", "priority", ins, [X, None], input_priority=side))
            out.append(split(f"p/out-{side}/{name}", "priority", ins, [X, X], output_priority=side))
        out.append(split(f"p/out-{side}/one-in", "priority", [(X, (fe, cu), 0), None], [X, X], output_priority=side))
        out.append(split(f"p/out-{side}/narrow", "priority", [(X, fe, 0), None], [Y, Y], output_priority=side))
        out.append(split(f"p/both-{side}", "priority", [(Y, fe, 0), (X, cu, 0)], [Y, X], input_priority=side, output_priority="right" if side == "left" else "left"))
        for name, ins in (("lanes-mixed", [(X, (fe, cu), 0), None]), ("two-in", [(X, fe, 0), (X, cu, 0)]), ("mixed-both", [(X, (fe, cu), 0), (X, (cu, st), 0)])):
            out.append(split(f"f/{side}/{name}", "filter", ins, [X, X], output_priority=side, filter="copper-plate"))
        out.append(split(f"f/{side}/blocked", "filter", [(X, (fe, cu), 0), None], ["stop", X] if side == "left" else [X, "stop"], output_priority=side, filter="copper-plate"))
        out.append(split(f"f/{side}/none-of-it", "filter", [(X, fe, 0), (X, st, 0)], [X, X], output_priority=side, filter="copper-plate"))
        out.append(split(f"f/{side}/priority-in", "filter", [(X, (fe, cu), 0), (X, (st, cu), 0)], [X, Y], output_priority=side, filter="copper-plate", input_priority=side))

    for hand in (1, 2, 3, 4, 5, 6, 7, 9, 11):
        out.append(works(f"h/out/{hand}", "hand", mq="legendary", recipe="copper-cable", item="copper-plate", aq="normal", arm="stack-inserter", hand=hand, out_arm="stack-inserter"))
    for hand in (1, 2, 3, 5):
        out.append(works(f"h/bulk/{hand}", "hand", mq="legendary", recipe="copper-cable", item="copper-plate", arm="bulk-inserter", hand=hand))
    return out


# -- Factorio -------------------------------------------------------------------------------------------------------

LUA = """
local tests = require("tests")
local S, E = {start}, {end}
local function facing(d) return ({[0] = {0, -1}, [4] = {1, 0}, [8] = {0, 1}, [12] = {-1, 0}})[d] end
script.on_init(function()
  local f = game.forces["player"]
  f.enable_all_recipes()
  f.inserter_stack_size_bonus = {stack}
  f.bulk_inserter_capacity_bonus = {bulk}
  f.belt_stack_size_bonus = {belt_stack}
  local s = game.create_surface("parts", {width = 200, height = #tests * 24 + 60, default_enable_all_autoplace_controls = false})
  s.always_day = true
  s.create_global_electric_network()
  local rows = #tests * 24
  s.request_to_generate_chunks({0, rows / 2}, math.ceil(rows / 64) + 3)
  s.force_generate_chunk_requests()
  local tiles = {}
  for x = -12, 30 do for y = -12, rows + 12 do tiles[#tiles + 1] = {name = "lab-dark-1", position = {x, y}} end end
  s.set_tiles(tiles)
  for _, e in pairs(s.find_entities_filtered{type = {"tree", "simple-entity", "cliff"}}) do e.destroy() end
  s.create_entity{name = "electric-energy-interface", position = {-10, -8}, force = f}
  storage.t = {}
  for i, t in ipairs(tests) do
    local y0 = i * 24 - 12
    local st = {id = t.id, machines = {}, arms = {}, exits = {}, lanes = {}, failed = 0}
    local at = {}
    local function place(spec)
      local e = s.create_entity(spec)
      if not e then st.failed = st.failed + 1 end
      return e
    end
    for _, e in ipairs(t.entities) do
      local spec = {name = e.name, position = {e.x + e.w / 2, y0 + e.y + e.h / 2}, direction = e.dir, force = f, quality = e.quality or "normal", recipe = e.recipe}
      if e.type then spec.type = e.type end
      local ent = place(spec)
      if ent then
        for name, n in pairs(e.modules or {}) do ent.get_module_inventory().insert({name = name, count = n, quality = e.quality or "normal"}) end
        if e.input_priority then ent.splitter_input_priority = e.input_priority end
        if e.output_priority then ent.splitter_output_priority = e.output_priority end
        if e.filter then ent.splitter_filter = {name = e.filter} end
        if e.hand then ent.inserter_stack_size_override = e.hand end
        if e.recipe then st.machines[#st.machines + 1] = ent end
        if ent.type == "inserter" then st.arms[#st.arms + 1] = ent end
        for dx = 0, e.w - 1 do for dy = 0, e.h - 1 do at[(e.x + dx) .. "," .. (e.y + dy)] = ent end end
      end
    end
    for _, p in ipairs(t.feeds) do
      local belt = at[p.x .. "," .. p.y]
      if p.lane > 0 then
        st.lanes[#st.lanes + 1] = {belt = belt, lane = p.lane, item = p.item}
      else
        local d = facing(belt.direction)
        local chest = place{name = "infinity-chest", position = {p.x + 0.5 - 3 * d[1], y0 + p.y + 0.5 - 3 * d[2]}, force = f}
        chest.set_infinity_container_filter(1, {name = p.item, count = 200, mode = "at-least"})
        place{name = p.loader, position = {p.x + 0.5 - 1.5 * d[1], y0 + p.y + 0.5 - 1.5 * d[2]}, direction = belt.direction, type = "output", force = f}
      end
    end
    for k, p in ipairs(t.exits) do
      local belt = at[p.x .. "," .. p.y]
      local d = facing(belt.direction)
      place{name = p.loader, position = {p.x + 0.5 + 1.5 * d[1], y0 + p.y + 0.5 + 1.5 * d[2]}, direction = belt.direction, type = "input", force = f}
      local chest = place{name = "steel-chest", position = {p.x + 0.5 + 3 * d[1], y0 + p.y + 0.5 + 3 * d[2]}, force = f}
      st.exits[k] = {belt = belt, chest = chest, got = {}, seen = {{}, {}}, count = {{}, {}}, order = {}}
    end
    storage.t[i] = st
  end
end)
script.on_event(defines.events.on_tick, function(ev)
  local on = ev.tick > S and ev.tick <= E
  for _, st in ipairs(storage.t or {}) do
    for _, l in ipairs(st.lanes) do
      local line = l.belt.get_transport_line(l.lane)
      if line.can_insert_at_back() then line.insert_at_back({name = l.item, count = 1}) end
    end
    for _, x in ipairs(st.exits) do
      for l = 1, 2 do
        local now = {}
        for _, c in pairs(x.belt.get_transport_line(l).get_detailed_contents()) do
          now[c.unique_id] = true
          if on and not x.seen[l][c.unique_id] then
            local name = c.stack.name
            x.count[l][name] = (x.count[l][name] or 0) + c.stack.count
            if #x.order < 60 then x.order[#x.order + 1] = {ev.tick - S, l, name, c.stack.count} end
          end
        end
        x.seen[l] = now
      end
      if ev.tick % 60 == 0 then
        local inv = x.chest.get_inventory(defines.inventory.chest)
        if on then for _, c in pairs(inv.get_contents()) do x.got[c.name] = (x.got[c.name] or 0) + c.count end end
        inv.clear()
      end
    end
  end
  if ev.tick == E then
    local out, sec = {}, (E - S) / 60
    local function per(t) local r = {}; for k, n in pairs(t) do r[k] = n / sec end; return r end
    for _, st in ipairs(storage.t) do
      local machines, arms, exits = {}, {}, {}
      for _, m in ipairs(st.machines) do machines[#machines + 1] = {speed = m.crafting_speed, prod = m.productivity_bonus} end
      for _, a in ipairs(st.arms) do
        arms[#arms + 1] = {turn = a.prototype.get_inserter_rotation_speed(a.quality), stretch = a.prototype.get_inserter_extension_speed(a.quality)}
      end
      for _, x in ipairs(st.exits) do exits[#exits + 1] = {got = per(x.got), lanes = {per(x.count[1]), per(x.count[2])}, order = x.order} end
      out[#out + 1] = {id = st.id, failed = st.failed, machines = machines, arms = arms, exits = exits}
    end
    local speeds = {}
    for _, p in pairs(prototypes.entity) do
      if p.type == "assembling-machine" or p.type == "furnace" or p.type == "rocket-silo" then
        local row = {}
        for _, q in ipairs({"normal", "uncommon", "rare", "epic", "legendary"}) do row[q] = p.get_crafting_speed(q) end
        speeds[p.name] = row
      end
    end
    helpers.write_file("parts.json", helpers.table_to_json({tests = out, speeds = speeds}), false)
  end
end)
"""


def size(e: dict) -> tuple[int, int]:
    if e["name"].endswith("splitter"):
        return (1, 2) if e["dir"] in (4, 12) else (2, 1)
    n = SIZES.get(e["name"], 1)
    return n, n


def record() -> dict:
    res = RESEARCH["space"]
    ts = []
    for t in tests():
        belts = {(e["x"], e["y"]): e["name"] for e in t["entities"] if e["name"] in TIERS}
        ends = {k: [{**p, "loader": TIERS[belts[p["x"], p["y"]]][0]} for p in t[k]] for k in ("feeds", "exits")}
        ts.append({"id": t["id"], **ends, "entities": [{**e, "w": size(e)[0], "h": size(e)[1]} for e in t["entities"]]})
    box = Path(tempfile.mkdtemp(prefix="bp_oracle_"))
    try:
        (box / "mods").mkdir()
        (box / "mods" / "mod-list.json").write_text(json.dumps({"mods": [{"name": n, "enabled": True} for n in ("base", "elevated-rails", "quality", "space-age")]}), encoding="utf-8")
        scen = box / "scenarios" / "parts"
        scen.mkdir(parents=True)
        (scen / "tests.lua").write_text("return " + _to_lua_value(ts), encoding="utf-8")
        lua = LUA
        for k, x in {"start": START, "end": END, "stack": res.stack, "bulk": res.bulk, "belt_stack": res.belt_stack}.items():
            lua = lua.replace("{" + k + "}", str(x))
        (scen / "control.lua").write_text(lua, encoding="utf-8")
        (box / "config.ini").write_text("[path]\nread-data=__PATH__executable__\\..\\..\\data\nwrite-data=" + str(box).replace("\\", "/") + "\n", encoding="utf-8")
        got = box / "script-output" / "parts.json"

        def done() -> bool:
            try:
                return bool(json.loads(got.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                return False

        proc = run_stoppable([str(find_factorio_exe()), "--config", str(box / "config.ini"), "--mod-directory", str(box / "mods"), "--disable-audio", "--test-scenario", "parts", "--test-ticks", str(END + 5)], 900.0, done, limit=GAMES)
        if not got.is_file():
            raise RuntimeError(((proc.stdout or "") + (proc.stderr or ""))[-1800:] if proc else "stopped")
        return json.loads(got.read_text(encoding="utf-8"))
    finally:
        remove_dir(box)


# -- the simulator --------------------------------------------------------------------------------------------------

class Part(PlacedEntity):
    splitter: dict | None = None


def spec(t: dict) -> dict:
    ents = []
    for e in t["entities"]:
        w, h = size(e)
        rules = {k: e[k] for k in ("input_priority", "output_priority", "filter") if k in e}
        ents.append(Part(name=e["name"], x=e["x"], y=e["y"], width=w, height=h, direction=Direction21(e["dir"]), quality=e.get("quality", "normal"),
                         recipe=e.get("recipe"), modules=e.get("modules") or {}, splitter=rules or None,
                         role="inserter" if e["name"].endswith("inserter") else "primary" if e.get("recipe") else "in_belt" if e["name"] in KINDS else "beacon"))
    v = BlueprintVariant(variant_id=t["id"], path_name="", path_tagline="", strategy_tag="bare", entities=ents, tile_width=16, tile_height=16,
                         occupied_tiles=1, items_per_sec=1.0, power_mw=0.0, beacons_avg=0.0, max_belt_load_pct=0.0)
    at = {(e["x"], e["y"]): e["dir"] for e in t["entities"] if e["name"] in TIERS}
    ways = {0: (0, -1), 4: (1, 0), 8: (0, 1), 12: (-1, 0)}
    ins = [{"x": p["x"], "y": p["y"], "kind": "item", "name": p["item"], **({"lane": p["lane"]} if p["lane"] else {})} for p in t["feeds"]]
    outs = [{"x": p["x"], "y": p["y"], "kind": "item", "name": "", "way": ways[at[p["x"], p["y"]]]} for p in t["exits"]]
    out = spec_of(v, StudioConfig(target_recipe="iron-gear-wheel", research="space"), RESEARCH["space"], START, END - START, ports=(ins, outs))
    for arm, e in zip(out["arms"], (e for e in t["entities"] if e["name"].endswith("inserter"))):
        if e.get("hand"):
            arm["hand"] = min(arm["hand"], e["hand"])
    return {**out, "trace": True}


def differences(t: dict, game: dict, sim: dict) -> list[tuple[str, float, float]]:
    """(what, game, simulator) for every exit, lane and item that either of them saw."""
    seen = {(x, y, lane, item): rate for x, y, lane, item, rate in sim.get("tally", [])}
    out = []
    for p, x in zip(t["exits"], game["exits"]):
        for lane in range(2):
            items = set(x["lanes"][lane] or {}) | {i for a, b, c, i in seen if (a, b, c) == (p["x"], p["y"], lane)}
            out += [(f"exit {p['y']} lane {lane + 1} {i}", (x["lanes"][lane] or {}).get(i, 0.0), seen.get((p["x"], p["y"], lane, i), 0.0)) for i in sorted(items)]
    return out


def off(rows: list[tuple[str, float, float]]) -> float:
    """The largest error of a layout: of the rate, as a share of what flows on that lane in the game (at least 1 a second)."""
    lane: dict[str, float] = {}
    for what, g, _ in rows:
        k = what.rsplit(" ", 1)[0]
        lane[k] = lane.get(k, 0.0) + g
    return max((abs(g - s) / max(lane[what.rsplit(" ", 1)[0]], 1.0) for what, g, s in rows), default=0.0)


def compare(ts: list[dict], truth: dict) -> list[tuple[dict, float, list]]:
    """Every layout with its error; None for one the simulator refuses."""
    by = {r["id"]: r for r in truth["tests"]}
    out = []
    specs = []
    for t in ts:
        try:
            specs.append((t, spec(t)))
        except ValueError:
            out.append((t, None, []))
    for (t, _), o in zip(specs, run([s for _, s in specs])):
        if "error" in o:
            out.append((t, None, []))
            continue
        rows = differences(t, by[t["id"]], o)
        out.append((t, off(rows), rows))
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("what", nargs="?", choices=("record",))
    ap.add_argument("--held", action="store_true")
    ap.add_argument("--worst", type=int, default=15)
    ap.add_argument("--group")
    a = ap.parse_args()
    if a.what == "record":
        OUT.write_text(json.dumps(record(), separators=(",", ":")), encoding="utf-8")
    truth = json.loads(OUT.read_text(encoding="utf-8"))
    if bad := [r["id"] for r in truth["tests"] if r["failed"]]:
        print("not placed in the game:", bad)
    ts = [t for t in tests() if held(t["id"]) == a.held and t["id"] not in bad and (not a.group or t["group"] == a.group)]
    got = compare(ts, truth)
    for group in ["", *sorted({t["group"] for t in ts})]:
        pick = [e for t, e, _ in got if t["group"] == group or not group]
        known = [e for e in pick if e is not None]
        print(f"{group or 'all':9} n {len(pick):3}  refused {len(pick) - len(known):2}  within 3% {sum(e <= 0.03 for e in known):3}  within 10% {sum(e <= 0.1 for e in known):3}  worst {max(known, default=0):.0%}")
    for t, e, rows in sorted((g for g in got if g[1] is not None and g[1] > 0.03), key=lambda g: -g[1])[: a.worst]:
        print(f"  {t['id']:32} {e:.0%}  " + "; ".join(f"{w}: {g:.2f}/{s:.2f}" for w, g, s in rows if abs(g - s) > 0.02))


if __name__ == "__main__":
    main()
