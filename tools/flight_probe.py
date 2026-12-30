"""What a route throws at a ship: bare hulls fly it, several of each kind.

    python tools/flight_probe.py out.json [--route nauvis fulgora] [--trips 10] [--copies 3] [--level 5] kind...

A kind is width x height x thrusters x front guns x guns a side x rear guns x fill, as 20x30x2x4x2x2x0.5
"""
import argparse
import json
import sys

from bp_studio.flight_test import Hull, fly


def hull(text: str) -> Hull:
    w, h, t, f, s, r, fill = text.split("x")
    return Hull(int(w), int(h), int(t), front=int(f), side=int(s), rear=int(r), fill=float(fill), name=text)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("kinds", nargs="+")
    ap.add_argument("--route", nargs=2, default=["nauvis", "fulgora"])
    ap.add_argument("--trips", type=int, default=10)
    ap.add_argument("--copies", type=int, default=3)
    ap.add_argument("--level", type=int, default=5)
    a = ap.parse_args()
    kinds = [hull(k) for k in a.kinds]
    res = fly([k for k in kinds for _ in range(a.copies)], route=tuple(a.route), trips=a.trips, damage=a.level, speed=a.level)
    json.dump(res, open(a.out, "w", encoding="utf-8"), indent=1)
    if not res["ok"]:
        sys.exit(res["error"])
    print(a.route, "poziom", a.level, res["elapsed_sec"], "s")
    for i, k in enumerate(kinds):
        ships = res["ships"][i * a.copies:(i + 1) * a.copies]
        fl = [leg for s in ships for leg in s["legs"] if leg["kind"] == "flight"]
        every = [leg for s in ships for leg in s["legs"]]
        lost = {}
        for s in ships:
            for n, c in (s["lost"] or {}).items():
                lost[n] = lost.get(n, 0) + c
        n = max(1, len(fl))
        met = sum(c for leg in fl for name, c in (leg["met"] or {}).items() if name.startswith(("medium", "big", "huge")))
        print(f"{k.name:26} {k.tons:4.0f} t  loty {len(fl):3} po {sum(x['seconds'] for x in fl) / n:5.1f} s  {max([x['top'] for x in fl] or [0]):4.0f} km/s  mag/lot {sum(x['magazines'] for x in fl) / n:4.0f} "
              f"(max {max([x['magazines'] for x in fl] or [0])})  asteroid/lot {met / n:4.0f}  trafien {sum(x['hits'] for x in every):4}  pol {sum(x['tiles'] for x in every):4}  stracone {lost}  zywe {sum(s['alive'] for s in ships)}/{a.copies} {[s['failed'] for s in ships if s['failed']]}")
