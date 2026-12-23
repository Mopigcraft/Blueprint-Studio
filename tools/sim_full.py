"""Two inserters lay things on one belt that stands and moves in steps: which of them gets how much? -> benchmarks/sim/full.json

An inserter at the end of the belt takes from it. The belt is plain, or goes under the ground right under one of the two.
(Seen on the way: on a lane that is full and flows a hand never lays anything, 48 of 48 tests.)

    python tools/sim_full.py          compares the simulator with what was recorded
    python tools/sim_full.py record   records in Factorio
"""
from __future__ import annotations

import json
import sys

import sim_arms
from sim_arms import BELTS

from bp_studio.catalog import RESEARCH
from bp_studio.simulator import KINDS, _raw, run

OUT = sim_arms.OUT.with_name("full.json")
WAYS = {"plain": {}, "first": {4: "input", 6: "output"}, "second": {8: "input", 10: "output"}, "both": {4: "input", 7: "output", 8: "input", 10: "output"}}
LAST = 11


def tests() -> list[dict]:
    out = []
    for drain in ("inserter", "fast-inserter"):
        for arm in ("fast-inserter",):
            for belt in ("transport-belt", "express-transport-belt", "turbo-transport-belt"):
                for way, under in WAYS.items():
                    ents = [{"name": "steel-chest", "x": 18, "y": 3, "role": "sink"}]
                    for x in (4, 8):
                        ents += [{"name": arm, "x": x, "y": 0, "direction": 8, "role": f"arm{x}"}, {"name": "infinity-chest", "x": x, "y": 1, "fill": True}]
                    hidden = {x for a, b in zip(sorted(under)[::2], sorted(under)[1::2]) for x in range(a + 1, b)}
                    for x in range(3, LAST + 1):
                        if x not in hidden:
                            ents.append({"name": belt.replace("transport-belt", "underground-belt") if x in under else belt, "x": x, "y": -1, "direction": 4, **({"type": under[x]} if x in under else {})})
                    ents += [{"name": drain, "x": LAST, "y": -2, "direction": 8, "role": "drain"}, {"name": "infinity-chest", "x": LAST, "y": -3, "void": True}]
                    for who in (4, 8):
                        out.append({"id": f"{drain}|{arm}|{belt}|{way}|{who}", "entities": [{**e, "role": "arm"} if e.get("role") == f"arm{who}" else e for e in ents]})
    return out


def spec(t: dict, stage: str) -> dict:
    res = RESEARCH[stage]
    arms, belts, machines = [], [], []
    for e in t["entities"]:
        raw = _raw(e["name"]) if e["name"] in KINDS or e["name"].endswith("inserter") else {}
        if e["name"].endswith("inserter"):
            bulk = bool(raw.get("bulk"))
            arms.append({"x": e["x"], "y": e["y"], "dir": e["direction"] // 4, "reach": 1, "turn": raw["rotation_speed"], "stretch": raw["extension_speed"],
                         "hand": 1 + (raw.get("stack_size_bonus") or 0) + (res.bulk if bulk else res.stack), "stack": 1, "full": False})
        elif e["name"] in KINDS:
            belts.append({"x": e["x"], "y": e["y"], "w": 1, "h": 1, "dir": 1, "kind": KINDS[e["name"]], "enter": e.get("type") != "output", "speed": round(raw["speed"] * 256), "span": raw.get("max_distance", 0), "name": e["name"]})
        elif e.get("fill"):
            machines.append({"x": e["x"], "y": e["y"], "w": 1, "h": 1, "speed": 1.0, "energy": 1 / 60, "prod": 0.0, "needs": [], "makes": [["iron-plate", 100.0]]})
        elif e.get("void"):
            machines.append({"x": e["x"], "y": e["y"], "w": 1, "h": 1, "speed": 1.0, "energy": 1 / 2400, "prod": 0.0, "needs": [["iron-plate", 1]], "makes": []})
    return {"machines": machines, "arms": arms, "belts": belts, "feeds": [], "exits": [], "product": "iron-plate", "warmup": 1200, "measure": 7200}


def main() -> None:
    if sys.argv[1:] == ["record"]:
        sim_arms.tests = tests
        # how much the hand laid in the whole time, and no detailed log
        sim_arms.LUA = sim_arms.LUA.replace("local inv = st.sink", "local now = st.arm.held_stack.valid_for_read and st.arm.held_stack.count or 0\n    if ev.tick > S and ev.tick <= E and now < (st.was or 0) then st.laid = (st.laid or 0) + st.was - now end\n    st.was = now\n    local inv = st.sink").replace("log = st.log", "laid = st.laid or 0, log = {}")
        OUT.write_text(json.dumps({s: {r["id"]: r["laid"] / 120 for r in sim_arms.record(s)} for s in ("early", "blue")}), encoding="utf-8")
    truth = json.loads(OUT.read_text(encoding="utf-8"))
    for stage, rates in truth.items():  # upstream, downstream
        ts = [t for t in tests() if t["id"].endswith("|4")]
        for t, o in zip(ts, run([spec(t, stage) for t in ts])):
            a, b = rates[t["id"]], rates[t["id"][:-1] + "8"]
            print(f"{stage:5} {t['id'][:-2]:62} game {a:6.3f} {b:6.3f}   sim {o['moved'][0]:6.3f} {o['moved'][1]:6.3f}")


if __name__ == "__main__":
    main()
