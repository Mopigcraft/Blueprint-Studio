"""The examination of a balancer: the exact arithmetic on the network read from its tiles, and the simulator of the game."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from bp_studio import simulator
from bp_studio.balancers import game
from bp_studio.balancers.net import Net, flows
from bp_studio.balancers.tiles import TIERS, Layout, padded, sim_belts, sim_spec
from bp_studio.catalog import BELTS

# The simulator counts whole items over half a minute, so it is a little off the exact answer
CLOSE = 0.03  # of one belt


@dataclass(frozen=True)
class Case:
    name: str
    fed: tuple[int, ...]  # which entries
    open: tuple[int, ...]  # which exits
    lane: int = 0  # 0 both lanes, 1 only the left one, 2 only the right one


def cases(n: int, m: int) -> list[Case]:
    """The ones tried in the simulator: all, one at a time, half of each, one lane only."""
    ins, outs = tuple(range(n)), tuple(range(m))
    out = [Case("all", ins, outs), Case("left lane", ins, outs, 1), Case("right lane", ins, outs, 2)]
    out += [Case(f"in {i + 1}", (i,), outs) for i in ins] if n > 1 else []
    out += [Case(f"out {j + 1}", ins, (j,)) for j in outs] if m > 1 else []
    if n > 2 or m > 2:
        out.append(Case("half", ins[:(n + 1) // 2], outs[m // 2:]))
    out.append(Case("one of each, left", ins[:1], outs[-1:], 1))
    return out


@dataclass(frozen=True)
class Simulated:
    case: Case
    given: tuple[float, ...]  # belts, per entry
    got: tuple[float, ...]  # belts, per exit
    mixed: float  # how much came out on the lane that nothing was put on


def simulate(layout: Layout, todo: list[Case], tier: str = TIERS[0], threads: int = 4, warmup: int = 0) -> list[Simulated]:
    wide = padded(layout)
    belts = sim_belts(wide.entities(tier), tier)
    # Long ways and loops need time to fill up before anything is counted
    warmup = warmup or 9000 + 100 * layout.length
    specs = []
    for c in todo:
        feeds = [(0, layout.ins[i], c.lane) for i in c.fed]
        exits = [(wide.length - 1, layout.outs[j]) for j in c.open]
        specs.append(sim_spec(belts, feeds, exits, warmup=warmup, measure=3600))
    out = []
    full = BELTS[tier].items_per_sec
    for c, report in zip(todo, simulator.run(specs, threads=threads)):
        lanes = {(x, y): (left / full, right / full) for x, y, left, right, *_ in report["flow"]}
        given = tuple(sum(lanes.get((0, y), (0.0, 0.0))) for y in layout.ins)
        got = tuple(sum(lanes.get((wide.length - 1, y), (0.0, 0.0))) if j in c.open else 0.0 for j, y in enumerate(layout.outs))
        other = 0.0 if not c.lane else sum(lanes.get((wide.length - 1, y), (0.0, 0.0))[2 - c.lane] for y in layout.outs)
        out.append(Simulated(c, given, got, other))
    return out


def predicted(net: Net, c: Case) -> tuple[np.ndarray, np.ndarray]:
    """What the arithmetic says for the same case. One lane is the same thing at half the size."""
    supply = np.array([[1.0 if i in c.fed else 0.0 for i in range(net.n)]])
    demand = np.array([[1.0 if j in c.open else 0.0 for j in range(net.m)]])
    given, got = flows(net, supply, demand)
    share = 0.5 if c.lane else 1.0
    return given[0] * share, got[0] * share


LONG = 60_000  # ticks: a loop round a balancer can need ten minutes of game time until it gives its full (measured)


def in_game(layouts: list[Layout], warmup: int = LONG) -> list[list[str]]:
    """The same cases in Factorio itself, all layouts in one run. For every layout what differs from the arithmetic."""
    specs, wanted = [], []
    for k, layout in enumerate(layouts):
        net, wide = layout.network(), padded(layout)
        belts = sim_belts(wide.entities(TIERS[0]), TIERS[0])
        for c in cases(net.n, net.m):
            specs.append(sim_spec(belts, [(0, layout.ins[i], c.lane) for i in c.fed], [(wide.length - 1, layout.outs[j]) for j in c.open]))
            wanted.append((k, c, predicted(net, c), wide.length - 1))
    out: list[list[str]] = [[] for _ in layouts]
    for (k, c, (given, got), end), result in zip(wanted, game.measure(specs, warmup=warmup, timeout=3000.0)):
        def through(x: int, y: int) -> float:
            return result.get((x, y, 1), 0.0) + result.get((x, y, 2), 0.0)

        real_in = [through(0, y) for y in layouts[k].ins]
        real_out = [through(end, y) if j in c.open else 0.0 for j, y in enumerate(layouts[k].outs)]
        off = max(float(np.abs(given - real_in).max()), float(np.abs(got - real_out).max()))
        if off > CLOSE:
            out[k].append(f"{c.name}: off by {off:.3f}; in {np.round(real_in, 3).tolist()}, out {np.round(real_out, 3).tolist()}")
    return out


def disagreements(layout: Layout, tier: str = TIERS[0], threads: int = 4) -> list[str]:
    """Empty when the simulator says about this layout what the arithmetic says about its network."""
    net = layout.network()

    def differing(todo: list[Case], warmup: int = 0) -> list[tuple[Case, str]]:
        bad = []
        for s in simulate(layout, todo, tier, threads, warmup):
            given, got = predicted(net, s.case)
            off = max(float(np.abs(given - s.given).max()), float(np.abs(got - s.got).max()), s.mixed)
            if off > CLOSE:
                bad.append((s.case, f"{s.case.name}: off by {off:.3f} of a belt; in {np.round(s.given, 3).tolist()} (should be {np.round(given, 3).tolist()}), "
                                    f"out {np.round(s.got, 3).tolist()} (should be {np.round(got, 3).tolist()})"))
        return bad

    slow = [c for c, _ in differing(cases(net.n, net.m))]  # once more, with plenty of time to fill
    return [text for _, text in differing(slow, LONG)] if slow else []
