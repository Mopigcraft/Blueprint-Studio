"""The balancers of players (`known.json`) tried in Factorio itself; "game" in a record: true when it does what was worked out.

    python watch/turn.py "Balancery graczy w grze" -- python tools/balancer_known_game.py <known.json> [--batch 300]

Pasted as blueprints, all with turbo belts: they fill four times as fast as yellow ones, an exact number of ticks lies between
two things on them, and splitters share the same way whatever their colour. Stopping is safe: what has an answer is not tried again.
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Any

import numpy as np

from bp_studio.balancers import game, known, known_check
from bp_studio.balancers.net import flows

FIRST, AGAIN = 6_000, 40_000  # ticks to fill; a loop may need minutes, so what still differs is given much longer
TIER = "turbo-transport-belt"  # what those of one colour are tried on


# How full the entries may be: a thing often goes on a blue belt every third tick, which would take one every 2 2/3, but not always
FED = {"express-transport-belt": (8 / 9, 1.0)}


def careful(records: list[dict[str, Any]], warmup: int) -> list[str]:
    """`run`, and when one of them cannot even be pasted the others still get their answer."""
    try:
        return run(records, warmup)
    except RuntimeError as exc:
        if len(records) == 1:
            said = [line for line in str(exc).splitlines() if "control.lua:" in line]
            return [said[0] if said else "the game stopped"]
        half = len(records) // 2
        return careful(records[:half], warmup) + careful(records[half:], warmup)


def cases(n: int, m: int) -> list[known_check.Case]:
    ins, outs = tuple(range(n)), tuple(range(m))
    return [("all", ins, outs, 0), ("first in", ins[:1], outs, 0), ("half in", ins[n // 2:], outs, 0), ("last out", ins, outs[-1:], 0), ("left lane", ins, outs, 1)]


def wrong(record: dict[str, Any], k: known.Known, case: known_check.Case, given: np.ndarray, got: np.ndarray) -> str:
    """What the game does other than it should: (ports x lanes) in belts."""
    name, fed, opened, lane = case
    out = got.sum(axis=1)
    if record["plain"]:
        net = k.net()
        a, b = flows(net, np.array([[float(i in fed) for i in range(net.n)]]), np.array([[float(j in opened) for j in range(net.m)]]), rounds=3000)
        off = max(float(np.abs(a[0] * (0.5 if lane else 1) - given.sum(axis=1)).max()), float(np.abs(b[0] * (0.5 if lane else 1) - out).max()))
        return f"{name}: off by {off:.3f}" if off > known_check.CLOSE else ""
    if len(opened) == net_m(record) and np.ptp(out) > known_check.CLOSE:
        return f"{name}: exits differ by {np.ptp(out):.3f}"
    if name == "all" and out.sum() < min(record["n"], record["m"]) * (1 - known_check.CLOSE):
        return f"{name}: only {out.sum():.2f} belts"
    if lane and record["lanes"] and np.abs(got[:, 0] - got[:, 1]).max() > known_check.CLOSE:
        return f"{name}: lanes differ"
    return ""


def net_m(record: dict[str, Any]) -> int:
    return record["m"]


def run(records: list[dict[str, Any]], warmup: int) -> list[str]:
    """For every record: what is wrong, "" when nothing is."""
    tier = TIER if records[0]["one_colour"] else known.read(records[0]).parts[0].tier
    specs, back = [], []
    for i, record in enumerate(records):
        k = known.read(record)
        k = k.in_tier(tier) if record["one_colour"] else k
        todo = cases(record["n"], record["m"])
        made, ins, outs = known_check.spec(k, todo, 0, for_game=True)
        for case, s in zip(todo, made):
            specs.append(s)
            back.append((i, k, case, ins, outs))
    answer = [""] * len(records)
    full = FED.get(tier, (1.0,))
    for (i, k, case, ins, outs), result in zip(back, game.measure(specs, tier, warmup=warmup, timeout=1500.0, every=2 if "turbo" in tier else 1)):
        given, got = (np.array([[result.get((p.x, p.y, lane), 0.0) for lane in (1, 2)] for p in side]) for side in (ins, outs))
        said = [wrong(records[i], k, case, given / fed, got / fed) for fed in full]  # one measure for all the ports of a case
        answer[i] = answer[i] or ("" if "" in said else said[0])
    return answer


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    parser.add_argument("--batch", type=int, default=60, help="balancers in one run of the game")
    parser.add_argument("--most", type=int, default=10 ** 9)
    args = parser.parse_args()
    data = json.loads(args.file.read_text(encoding="utf-8"))
    groups: dict[tuple, list[dict[str, Any]]] = {}
    for record in data:
        if "game" not in record:
            # big ones by themselves, mixed colours apart (their ends may be of another colour)
            groups.setdefault((record["splitters"] > 300, "" if record["one_colour"] else known.read(record).parts[0].tier), []).append(record)
    print({k: len(v) for k, v in groups.items()}, flush=True)
    tried = 0
    for (big, _), records in sorted(groups.items(), key=lambda g: g[0]):
        size = 2 if big else args.batch
        for start in range(0, len(records), size):
            if tried >= args.most:
                return
            part, began = records[start:start + size], time.time()
            tried += len(part)
            answers = careful(part, FIRST if part[0]["one_colour"] else 4 * FIRST)
            slow = [i for i, a in enumerate(answers) if a]
            if slow:
                for i, a in zip(slow, careful([part[i] for i in slow], AGAIN)):
                    answers[i] = a
            for record, a in zip(part, answers):
                record["game"] = not a
                if a:
                    record["game_says"] = a
                    print(f"WRONG {record['n']}-{record['m']} {record['across']}x{record['along']}: {a}  {record['sources'][0]}", flush=True)
            args.file.write_text("[\n" + ",\n".join(json.dumps(r, separators=(",", ":"), ensure_ascii=False) for r in data) + "\n]\n", encoding="utf-8", newline="\n")
            print(f"{start + len(part)}/{len(records)}  {time.time() - began:.0f} s, {len(slow)} tried longer", flush=True)
    print("all done", flush=True)


if __name__ == "__main__":
    main()
