"""Is a layout of a player a balancer, and how good a one? The arithmetic of `net` where it is exact, else the simulator."""

from __future__ import annotations

import random
from typing import Any

import numpy as np

from bp_studio import simulator
from bp_studio.balancers.known import Board, Known, NotABalancer, Part, Port, read, sided, write
from bp_studio.balancers.net import EXACT, Net, Verdict, _spread, flows, judge
from bp_studio.balancers.tiles import STEP
from bp_studio.catalog import BELTS

CLOSE = 0.03  # of one belt, as in `check`
ALL_SETS = 8  # entries and exits up to which every set of them is counted
SHUT = "deconstruction-planner"  # a filter for this shuts one side of a splitter
MOST_MIXED = 250  # splitters; above that only whole bases are left, not balancers
Case = tuple[str, tuple[int, ...], tuple[int, ...], int]  # name, fed entries, open exits, lane (0 both, 1 left, 2 right)


def _drawn(n: int, m: int) -> tuple[np.ndarray, np.ndarray]:
    """Entries fed and exits open: everything, each alone, and sets drawn by lot. For layouts too big to try every set."""
    rng = random.Random(1)
    fed, out = [[1] * n], [[1] * m]
    for i in range(min(n, 24)):
        fed.append([int(k == i) for k in range(n)]); out.append([1] * m)
    for j in range(min(m, 24)):
        fed.append([1] * n); out.append([int(k == j) for k in range(m)])
    for _ in range(300 if n * m < 300 else 60):
        k = rng.randint(1, min(n, m))
        a, b = set(rng.sample(range(n), k)), set(rng.sample(range(m), k))
        fed.append([int(i in a) for i in range(n)]); out.append([int(j in b) for j in range(m)])
    return np.array(fed, float), np.array(out, float)


def quick(net: Net) -> bool:
    """Equal exits with everything fed and with one entry at a time: most pieces that are no balancer fail here at once."""
    fed = np.vstack([np.ones((1, net.n)), np.eye(net.n)[:12]])
    _, got = flows(net, fed, np.ones((len(fed), net.m)), rounds=3000)
    return _spread(got, np.ones_like(got)) < EXACT and abs(got[0].sum() - min(net.n, net.m)) < EXACT


def verdict(net: Net) -> Verdict:
    if max(net.n, net.m) <= ALL_SETS:
        return judge(net)
    fed, out = _drawn(net.n, net.m)
    given, got = flows(net, fed, out, rounds=3000)
    everything_out, everything_in = out.all(axis=1), fed.all(axis=1)
    more, _ = _drawn(net.n, net.m)
    _, open_got = flows(net, more, np.ones((len(more), net.m)), rounds=3000)
    could = np.minimum(fed.sum(axis=1), out.sum(axis=1))
    worst = float((got.sum(axis=1) / could).min())
    return Verdict(_spread(open_got, np.ones_like(open_got)) < EXACT, _spread(given[everything_in], fed[everything_in]) < EXACT, _spread(got, out) < EXACT,
                   bool(abs(got[everything_out & everything_in].sum(axis=1)[0] - min(net.n, net.m)) < EXACT), worst > 1 - EXACT, round(min(1.0, worst), 4), True)


def padded(known: Known) -> tuple[list[Part], list[Port], list[Port]]:
    """One straight belt before every entry and behind every exit, where things can be put on and counted."""
    taken = {t for p in known.parts for t in p.tiles()}
    tier = known.parts[0].tier
    parts, ends = list(known.parts), ([], [])
    for side, ports in enumerate((known.ins, known.outs)):
        for p in ports:
            dx, dy = STEP[p.way]
            s = 1 if side else -1
            t = (p.x + dx * s, p.y + dy * s)
            if t in taken:
                raise NotABalancer("no room before an entry or behind an exit")
            taken.add(t)
            parts.append(Part(*t, "belt", p.way, tier))
            ends[side].append(Port(*t, p.way))
    before, after = Board(list(known.parts)), Board(parts)
    if any(after.next.get(t) != to for t, to in before.next.items()) or any(after.side(t) != before.side(t) for t in before.at):
        raise NotABalancer("no room before an entry or behind an exit")
    return parts, *ends


def spec(known: Known, cases: list[Case], warmup: int, measure: int = 3600, for_game: bool = False) -> tuple[list[dict[str, Any]], list[Port], list[Port]]:
    parts, ins, outs = padded(known)
    x0, y0 = min(p.x for p in parts), min(p.y for p in parts)
    move = lambda ports: [Port(p.x - x0, p.y - y0, p.way) for p in ports]  # noqa: E731
    ins, outs = move(ins), move(outs)
    belts = []
    for p in parts:
        b = BELTS[p.tier]
        quarter = (p.way + 1) % 4  # the simulator counts from north
        across = p.kind == "splitter"
        name = b.splitter_name if across else b.belt_name if p.kind == "belt" else b.underground_name
        rules = {k: v for k, v in (("input_priority", p.first_in), ("output_priority", p.first_out), ("filter", SHUT if p.shut else "")) if v}
        belts.append({"x": p.x - x0, "y": p.y - y0, "w": 2 if across and p.way % 2 else 1, "h": 2 if across and p.way % 2 == 0 else 1, "dir": quarter,
                      "kind": "splitter" if across else "belt" if p.kind == "belt" else "under", "enter": p.kind != "out", "speed": round(b.items_per_sec * 256 / 480),
                      "span": b.max_underground_gap + 1 if p.kind in ("in", "out") else 0, "name": name, **(rules if for_game else simulator.splitter_rules(rules, quarter) if rules else {})})
    specs = []
    for _, fed, opened, lane in cases:
        specs.append({"machines": [], "arms": [], "belts": belts, "product": "iron-plate", "trace": True, "warmup": warmup, "measure": measure,
                      "feeds": [{"x": ins[i].x, "y": ins[i].y, "item": "iron-plate", "lane": lane} for i in fed],
                      "exits": [{"x": outs[j].x, "y": outs[j].y, "way": list(STEP[outs[j].way])} for j in opened]})
    return specs, ins, outs


def simulate(known: Known, cases: list[Case], warmup: int = 0, threads: int = 1) -> list[tuple[np.ndarray, np.ndarray]]:
    """Per case what every entry gave and every exit got, per lane, in belts (a full lane is 0.5)."""
    specs, ins, outs = spec(known, cases, warmup or 9000 + 100 * (known.along + known.across))
    full = BELTS[known.parts[0].tier].items_per_sec
    answers = []
    for (_, fed, opened, _), report in zip(cases, simulator.run(specs, threads=threads)):
        if report.get("error"):
            raise NotABalancer(str(report["error"]))
        lanes = {(x, y): (left / full, right / full) for x, y, left, right, *_ in report["flow"]}
        none = (0.0, 0.0)
        answers.append((np.array([lanes.get((p.x, p.y), none) if i in fed else none for i, p in enumerate(ins)]),
                        np.array([lanes.get((p.x, p.y), none) if j in opened else none for j, p in enumerate(outs)])))
    return answers


def cases_for(n: int, m: int) -> list[Case]:
    """The same choice as `check.cases`, one way in or out at a time only for the first and last few of a big one."""
    def some(count: int) -> list[int]:
        return list(range(count)) if count <= 10 else [0, 1, count // 2, count - 2, count - 1]

    ins, outs = tuple(range(n)), tuple(range(m))
    out: list[Case] = [("all", ins, outs, 0), ("left lane", ins, outs, 1), ("right lane", ins, outs, 2)]
    if n > 1:
        out += [(f"in {i + 1}", (i,), outs, 0) for i in some(n)]
        out.append(("half in", ins[:(n + 1) // 2], outs, 0))
    if m > 1:
        out += [(f"out {j + 1}", ins, (j,), 0) for j in some(m)]
        out.append(("half out", ins, outs[m // 2:], 0))
    return out


def measured(known: Known, answers: list[tuple[np.ndarray, np.ndarray]], cases: list[Case]) -> dict[str, Any]:
    """What a run says: equal exits, equal entries, all through, lanes evened out, the worst share of a case."""
    n, m = len(known.ins), len(known.outs)
    even = take = full = lanes_out = lanes_in = True
    worst = 1.0
    for (name, fed, opened, lane), (given, got) in zip(cases, answers):
        a, b = given.sum(axis=1)[list(fed)], got.sum(axis=1)[list(opened)]
        supply = len(fed) * (0.5 if lane else 1.0)
        worst = min(worst, float(b.sum()) / min(supply, len(opened)))
        if len(opened) == m and np.ptp(b) > CLOSE:
            even = False
        if len(fed) == n and not lane and np.ptp(a) > CLOSE:
            take = False
        if name == "all" and b.sum() < min(n, m) * (1 - CLOSE):
            full = False
        if lane and len(opened) == m and np.abs(got[:, 0] - got[:, 1]).max() > CLOSE:
            lanes_out = False
        if len(fed) == n and not lane and np.abs(given[:, 0] - given[:, 1]).max() > CLOSE:
            lanes_in = False
    return {"even": even, "take": take, "full": full, "lanes": lanes_out, "lanes_in": lanes_in, "worst": round(min(1.0, worst), 3)}


def first_look(candidate: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    """The reading of its ends under which it is a balancer, with what is known of it; or why it is none."""
    reason = "?"
    said = [re_pair(label) for _, label in candidate["sources"]]
    options = [read(o) for o in candidate["options"]]
    options.sort(key=lambda k: (len(k.ins), len(k.outs)) not in said)
    for k in options:
        n, m = len(k.ins), len(k.outs)
        try:
            padded(k)
            plain = k.plain
            if plain:
                net = k.net()
                if not quick(net):
                    reason = "exits not equal"
                    continue
                v = verdict(net)
                facts = {"even": v.out_equal, "take": v.in_equal, "full": v.full, "lanes": False, "lanes_in": False, "unlimited": v.unlimited, "universal": v.out_equal_blocked, "worst": v.worst}
            else:
                if k.splitters > MOST_MIXED:
                    reason = "too big to try with lanes mixing"
                    continue
                few: list[Case] = [("all", tuple(range(n)), tuple(range(m)), 0), ("in 1", (0,), tuple(range(m)), 0)]
                start = measured(k, simulate(k, few), few)
                if not start["even"] or not start["full"]:
                    reason = "exits not equal" if not start["even"] else "not all comes through"
                    continue
                cases = cases_for(n, m)
                facts = {**measured(k, simulate(k, cases), cases), "unlimited": None, "universal": None}
        except (NotABalancer, KeyError, RuntimeError, ValueError) as exc:
            reason = str(exc)[:40]
            continue
        if facts["even"] and facts["full"] and (n + m > 2 or facts["lanes"]):
            one = k.one_colour()
            return {**write(k), "along": k.along, "across": k.across, "splitters": k.splitters, "one_colour": one, "plain": plain,
                    **facts, "sources": candidate["sources"]}, ""
        reason = "exits not equal" if not facts["even"] else "not all comes through" if not facts["full"] else "one belt, lanes not evened"
    return None, reason


def offered(record: dict[str, Any]) -> dict[str, Any] | None:
    """The record as the program offers it, entries on the left and exits on the right (`known.sided`); None when it cannot be."""
    old = read(record)
    k = sided(old)
    if k is None:
        return None
    new = {**record, **write(k), "along": k.along, "across": k.across}
    if len(k.parts) != len(old.parts):
        new.pop("game", None)  # belts were added: the game has not seen it like this
    return new


def re_pair(label: str) -> tuple[int, int]:
    import re

    found = re.findall(r"(\d+)\s*(?:-|to|x|:|→|->|_|by)+\s*(\d+)", label.rsplit(" / ", 1)[-1], re.I)
    return (int(found[0][0]), int(found[0][1])) if found else (0, 0)
