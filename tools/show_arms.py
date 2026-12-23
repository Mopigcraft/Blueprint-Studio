"""Shows what tools/sim_arms.py recorded: all rates, or the ticks of some tests ("early:inserter|chest-chest")."""
import json
import sys

d = json.load(open("benchmarks/sim/arms.json", encoding="utf-8"))
if len(sys.argv) == 1:
    for i in range(len(d["early"])):
        print(d["early"][i]["id"].ljust(52), *[f"{d[s][i]['rate']:7.3f}" for s in d])
for q in sys.argv[1:]:
    s, i = q.split(":")
    print(s, i, list(next(t for t in d[s] if t["id"] == i)["log"])[:24])
