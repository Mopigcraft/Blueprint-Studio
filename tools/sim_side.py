"""Belts that run into the side of another belt: how much flows on each lane? -> benchmarks/sim/side.json

    python tools/sim_side.py          compares the simulator with what was recorded
    python tools/sim_side.py record   records in Factorio
"""
from __future__ import annotations

import json
import sys

import sim_arms
from sim_arms import BELTS

from bp_studio.catalog import RESEARCH
from bp_studio.simulator import KINDS, _raw, run

OUT = sim_arms.OUT.with_name("side.json")
MEET = 7


def tests() -> list[dict]:
    out = []
    names = list(BELTS)
    for i, belt in enumerate(names):
        for j, side in enumerate(names[: i + 2]):
            if j > i or (j < i - 1):
                continue
            for behind in ("none", "slow", "full"):
                for ways in ("s", "sn"):
                    for what in ("belt", "in", "out"):
                        if what != "belt" and (behind == "full" or side != belt):
                            continue
                        back = {"none": belt, "full": belt, "slow": names[max(0, i - 1)]}[behind]
                        ents = []
                        if behind != "none":
                            ents += [{"name": "infinity-chest", "x": 0, "y": 0, "fill": True}, {"name": BELTS[back], "x": 1, "y": 0, "sx": 0.5, "direction": 4, "type": "output"}]
                        under = belt.replace("transport-belt", "underground-belt")
                        for x in range(3, 13):
                            e = {"name": back if x < 5 else belt, "x": x, "y": 0, "direction": 4}
                            if what == "in" and x in (MEET, MEET + 2) or what == "out" and x in (MEET - 2, MEET):
                                e |= {"name": under, "type": "input" if x == min(MEET + 2 * (what == "in"), MEET) - 2 * (what == "out") or (what == "in" and x == MEET) else "output"}
                            if (what == "in" and x == MEET + 1) or (what == "out" and x == MEET - 1):
                                continue
                            if x == 3:
                                e |= {"watch": "behind", "feed": behind != "none"}
                            if x == 12:
                                e["watch"] = "end"
                            ents.append(e)
                        ents += [{"name": BELTS[belt], "x": 13, "y": 0, "sx": 0.5, "direction": 4, "type": "input"}, {"name": "steel-chest", "x": 15, "y": 0, "role": "sink"}]
                        for w in ways:
                            up = w == "s"
                            for y in (1, 2, 3):
                                ents.append({"name": side, "x": MEET, "y": y if up else -y, "direction": 0 if up else 8, **({"watch": w} if y == 2 else {}), "feed": y == 3})
                            ents += [{"name": BELTS[side], "x": MEET, "y": 4 if up else -5, "sy": 0.5, "direction": 0 if up else 8, "type": "output"},
                                     {"name": "infinity-chest", "x": MEET, "y": 6 if up else -6, "fill": True}]
                        out.append({"id": f"{belt}|{side}|{behind}|{ways}|{what}", "entities": ents})
    return out


def spec(t: dict) -> dict:
    belts, feeds, exits = [], [], []
    for e in t["entities"]:
        if e["name"] not in KINDS:
            continue
        raw = _raw(e["name"])
        belts.append({"x": e["x"], "y": e["y"], "w": 1, "h": 1, "dir": e["direction"] // 4, "kind": KINDS[e["name"]], "enter": e.get("type") != "output", "speed": round(raw["speed"] * 256), "span": raw.get("max_distance", 0), "name": e["name"]})
        if e.get("feed"):
            feeds.append({"x": e["x"], "y": e["y"], "item": "iron-plate", "lane": 0})
        if e.get("watch") == "end":
            exits.append({"x": e["x"], "y": e["y"], "way": [1, 0]})
    return {"machines": [], "arms": [], "belts": belts, "feeds": feeds, "exits": exits, "product": "iron-plate", "warmup": 1200, "measure": 2400, "trace": True}


def main() -> None:
    if sys.argv[1:] == ["record"]:
        sim_arms.tests, sim_arms.END = tests, sim_arms.START + 2400
        lua = sim_arms.LUA.replace("(e.sy or 0)}, direction", "(e.sy or 0)}, direction").replace("      if e.role ==", "      if e.watch then st.w = st.w or {}; st.w[e.watch] = {b = ent, n = {0, 0}, seen = {{}, {}}} end\n      if e.role ==")
        lua = lua.replace("    if ev.tick % 60 == 0 then", """    for _, w in pairs(st.w) do for l = 1, 2 do
      local now = {}
      for _, c in pairs(w.b.get_transport_line(l).get_detailed_contents()) do now[c.unique_id] = true end
      if ev.tick > S and ev.tick <= E then for id in pairs(w.seen[l]) do if not now[id] then w.n[l] = w.n[l] + 1 end end end
      w.seen[l] = now
    end end
    if ev.tick % 60 == 0 then""", 1).replace("if st.path and", "if false and").replace("ev.tick <= S + 400", "false")
        lua = lua.replace("log = st.log", "flow = (function() local r = {}; for k, w in pairs(st.w) do r[k] = {w.n[1] / ((E - S) / 60), w.n[2] / ((E - S) / 60)} end; return r end)()")
        sim_arms.LUA = lua
        OUT.write_text(json.dumps({r["id"]: r["flow"] for r in sim_arms.record("blue")}), encoding="utf-8")
    truth = json.loads(OUT.read_text(encoding="utf-8"))
    ts = tests()
    off = []
    for t, o in zip(ts, run([spec(t) for t in ts])):
        flow = {(f[0], f[1]): f[2:4] for f in o["flow"]}
        where = {e["watch"]: (e["x"], e["y"]) for e in t["entities"] if e.get("watch")}
        game = truth[t["id"]]
        worst = max(abs(a - b) for k, p in where.items() for a, b in zip(game[k], flow[p]))
        off.append(worst)
        if worst > 0.3 or "-a" in sys.argv:
            print(f"{t['id'].replace('transport-belt', 'tb'):36}", *(f"{k} {game[k][0]:.1f}/{game[k][1]:.1f}:{flow[p][0]:.1f}/{flow[p][1]:.1f}" for k, p in where.items()), sep="  ")
    print(f"within 0.3 a second on every lane: {sum(w <= 0.3 for w in off)}/{len(off)}  worst {max(off):.2f}")


if __name__ == "__main__":
    main()
