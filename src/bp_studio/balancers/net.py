"""A balancer as a network of splitters, and the exact arithmetic of what flows through it. Rules: docs/balancery.md.

A splitter is symmetric and works on each lane by itself: it shares what comes in evenly between its two sides and takes
evenly from both, and when one side has nothing to give or no room, the other one does all of it. Everything here is in
belts (1.0 = a full belt); one lane is the same arithmetic at half the size.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from functools import lru_cache
from itertools import combinations

import numpy as np

from bp_studio.balancers import clock


@dataclass(frozen=True)
class Net:
    """Links are numbers 0..links-1; `splitters` = (in, in, out, out), -1 for a side that is not used."""

    n: int
    m: int
    splitters: tuple[tuple[int, int, int, int], ...]
    inputs: tuple[int, ...]
    outputs: tuple[int, ...]
    links: int

    def reversed(self) -> Net:
        """The same network with everything running the other way: an n-m balancer becomes an m-n one."""
        return Net(self.m, self.n, tuple((c, d, a, b) for a, b, c, d in reversed(self.splitters)), self.outputs, self.inputs, self.links)


def flows(net: Net, supply: np.ndarray, demand: np.ndarray, rounds: int = 600) -> tuple[np.ndarray, np.ndarray]:
    """What every input gives and every output gets, for many cases at once.

    `supply` (cases x n): how much an input could give. `demand` (cases x m): how much an output could take.
    Every link knows what could come down it and what would be taken from it; the less of the two flows. It starts empty,
    as a freshly built one does, and is repeated until nothing changes (loops need several rounds).
    """
    clock.check()  # working out the networks of big pairs goes through here thousands of times
    cases = len(supply)
    nothing, no_room = net.links, net.links + 1
    have = np.zeros((cases, net.links + 2))
    want = np.ones((cases, net.links + 2))
    want[:, no_room] = 0.0
    for k, link in enumerate(net.inputs):
        have[:, link] = supply[:, k]
    for k, link in enumerate(net.outputs):
        want[:, link] = demand[:, k]
    split = [(a if a >= 0 else nothing, b if b >= 0 else nothing, c if c >= 0 else no_room, d if d >= 0 else no_room) for a, b, c, d in net.splitters]
    for turn in range(rounds):
        before = None if turn % 8 else (have.copy(), want.copy())
        for a, b, c, d in split:
            total = have[:, a] + have[:, b]
            left, right = want[:, c].copy(), want[:, d].copy()
            if c != no_room:
                have[:, c] = np.minimum(1.0, np.maximum(total / 2, total - right))
            if d != no_room:
                have[:, d] = np.minimum(1.0, np.maximum(total / 2, total - left))
        for a, b, c, d in reversed(split):
            total = want[:, c] + want[:, d]
            one, two = have[:, a].copy(), have[:, b].copy()
            if a != nothing:
                want[:, a] = np.minimum(1.0, np.maximum(total / 2, total - two))
            if b != nothing:
                want[:, b] = np.minimum(1.0, np.maximum(total / 2, total - one))
        if before is not None and np.abs(before[0] - have).max() < 1e-10 and np.abs(before[1] - want).max() < 1e-10:
            break
    used = np.minimum(have, want)
    return used[:, list(net.inputs)], used[:, list(net.outputs)]


def _sets(count: int) -> np.ndarray:
    """Every choice of at least one of `count` things, as rows of 0 and 1."""
    return ((np.arange(1, 2 ** count)[:, None] >> np.arange(count)) & 1).astype(float)


def _spread(values: np.ndarray, on: np.ndarray) -> float:
    """The largest difference, over all cases, between those that are on."""
    high = np.where(on > 0, values, -np.inf).max(axis=1)
    low = np.where(on > 0, values, np.inf).min(axis=1)
    return float((high - low).max())


EXACT = 1e-6
ALL_CASES = 70_000  # up to this many pairs of (fed inputs, open outputs) every one is counted


@dataclass(frozen=True)
class Verdict:
    out_equal: bool  # all outputs open, any set of inputs fed: every output gets the same
    in_equal: bool  # all inputs fed, any set of outputs open: every input gives the same
    out_equal_blocked: bool  # any set fed and open: the open outputs still get the same ("universal")
    full: bool  # everything fed and open: min(n, m) belts come through
    unlimited: bool  # the same for every set of fed inputs and open outputs
    worst: float  # the lowest share of what could have come through, over those sets
    sampled: bool  # too many sets to count all of them

    @property
    def balanced(self) -> bool:
        return self.out_equal and self.in_equal and self.full


def judge(net: Net, everything: bool = True) -> Verdict:
    """`everything=False`: only what `balanced` needs, much faster."""
    n, m = net.n, net.m
    # Most networks already fail with one entry or one exit at a time, which is quick to see: only the others get every set
    _, out = flows(net, np.vstack([np.eye(n), np.ones((1, n))]), np.ones((n + 1, m)))
    out_equal = _spread(out, np.ones_like(out)) < EXACT
    full = bool(abs(out[-1].sum() - min(n, m)) < EXACT)
    if not everything and not (out_equal and full):
        return Verdict(out_equal, False, False, full, False, 0.0, True)
    fed, opened = _sets(n), _sets(m)
    if out_equal:
        _, out = flows(net, fed, np.ones((len(fed), m)))
        out_equal = _spread(out, np.ones_like(out)) < EXACT
    given, _ = flows(net, np.ones((m, n)), np.eye(m))
    in_equal = _spread(given, np.ones_like(given)) < EXACT
    if in_equal:
        given, _ = flows(net, np.ones((len(opened), n)), opened)
        in_equal = _spread(given, np.ones_like(given)) < EXACT
    if not everything:
        return Verdict(out_equal, in_equal, False, full, False, 0.0, True)
    sampled = len(fed) * len(opened) > ALL_CASES
    if sampled:
        rng = random.Random(1)
        pick = [(rng.randrange(len(fed)), rng.randrange(len(opened))) for _ in range(20_000)]
        singles = [k for k, row in enumerate(fed) if row.sum() == 1], [k for k, row in enumerate(opened) if row.sum() == 1]
        pick += [(i, j) for i in singles[0] for j in singles[1]]
        supply, demand = fed[[i for i, _ in pick]], opened[[j for _, j in pick]]
    else:
        supply, demand = np.repeat(fed, len(opened), axis=0), np.tile(opened, (len(fed), 1))
    _, out = flows(net, supply, demand)
    could = np.minimum(supply.sum(axis=1), demand.sum(axis=1))
    worst = float((out.sum(axis=1) / could).min())
    return Verdict(out_equal, in_equal, _spread(out, demand) < EXACT, full, worst > 1 - EXACT, round(min(1.0, worst), 4), sampled)


# ---- building networks ------------------------------------------------------------------------------------------------


class _Build:
    """A network while it is being put together: links can be joined to one another."""

    def __init__(self) -> None:
        self.splitters: list[list[int]] = []
        self.count = 0

    def link(self) -> int:
        self.count += 1
        return self.count - 1

    def splitter(self, a: int = -1, b: int = -1) -> tuple[int, int]:
        c, d = self.link(), self.link()
        self.splitters.append([a, b, c, d])
        return c, d

    def add(self, net: Net, inputs: list[int]) -> list[int]:
        """Put a whole network behind the links `inputs` (-1: nothing comes there); gives the links of its outputs."""
        link = {l: inputs[k] for k, l in enumerate(net.inputs)}

        def own(l: int) -> int:
            if l < 0:
                return -1
            if l not in link:
                link[l] = self.link()
            return link[l]

        for s in net.splitters:
            self.splitters.append([own(l) for l in s])
        return [own(l) for l in net.outputs]

    def net(self, inputs: list[int], outputs: list[int]) -> Net | None:
        """Without the splitters nothing reaches, numbered anew. None when an output gets nothing."""
        live = set(inputs)
        for _ in range(len(self.splitters) + 1):
            for a, b, c, d in self.splitters:
                if a in live or b in live:
                    live.update(l for l in (c, d) if l >= 0)
        if any(o not in live for o in outputs):
            return None
        taken = set(outputs) | {l for a, b, _, _ in self.splitters if a in live or b in live for l in (a, b) if l >= 0}
        number: dict[int, int] = {}

        def own(l: int) -> int:
            if l < 0 or l not in live or l not in taken:
                return -1
            return number.setdefault(l, len(number))

        for l in inputs:
            number.setdefault(l, len(number))
        kept = [tuple(own(l) for l in s) for s in self.splitters if s[0] in live or s[1] in live]
        ins, outs = tuple(own(l) for l in inputs), tuple(own(l) for l in outputs)
        return Net(len(ins), len(outs), tuple(kept), ins, outs, len(number))  # type: ignore[arg-type]


def butterfly(n: int, m: int, ins: tuple[int, ...], outs: tuple[int, ...], there_and_back: bool = False) -> Net | None:
    """2^k lines, in stage j the lines that differ in bit j meet in a splitter: every line ends up in every other one.

    Inputs on the lines `ins`, outputs on `outs`; the other outputs go round and come back in on unused lines (only so
    can 3 or 5 outputs be equal). `there_and_back`: the stages once more in reverse (Benes), for any set of inputs to
    reach any set of outputs.
    """
    size = 1
    while size < max(n, m):
        size *= 2
    stages = [1 << j for j in range(size.bit_length() - 1)]
    if there_and_back:
        stages += stages[-2::-1]
    spare_out = [l for l in range(size) if l not in outs]
    spare_in = [l for l in range(size) if l not in ins]
    if len(spare_out) > len(spare_in):
        return None
    b = _Build()
    lines = [b.link() if l in ins else -1 for l in range(size)]
    first = list(lines)
    back = {}
    for l_out, l_in in zip(spare_out, spare_in):
        back[l_out] = first[l_in] = lines[l_in] = b.link()
    for bit in stages:
        new = list(lines)
        for i in range(size):
            if not i & bit:
                new[i], new[i | bit] = b.splitter(lines[i], lines[i | bit])
        lines = new
    # what goes round is the same link at both ends
    same = {lines[l_out]: link for l_out, link in back.items()}
    b.splitters = [[same.get(x, x) for x in s] for s in b.splitters]
    return b.net([first[l] for l in ins], [lines[l] for l in outs])


def _port_choices(n: int, m: int, limit: int = 300) -> list[tuple[tuple[int, ...], tuple[int, ...]]]:
    size = 1
    while size < max(n, m):
        size *= 2
    ins, outs = list(combinations(range(size), n)), list(combinations(range(size), m))
    every = [(i, o) for i in ins for o in outs] if len(ins) * len(outs) <= limit else []
    if not every:
        rng = random.Random(size * 100 + n * 11 + m)
        every = [(ins[0], outs[0]), (ins[0], outs[-1])] + [(rng.choice(ins), rng.choice(outs)) for _ in range(limit)]
    return every


def _chain(a: Net, then: list[Net], halves: bool) -> Net | None:
    """`halves`: n splitters in front of two equal networks (`then`), each gets one side of every splitter.
    Otherwise `a` and behind every output of it one of the networks of `then`."""
    b = _Build()
    ins = [b.link() for _ in range(a.n)]
    outs: list[int] = []
    if not halves:
        middle = b.add(a, ins)
        for link, net in zip(middle, then):
            outs += b.add(net, [link])
    else:
        h = then[0].n
        sides = [b.splitter(ins[i] if i < len(ins) else -1, ins[i + h] if i + h < len(ins) else -1) for i in range(h)]
        for k in range(2):
            outs += b.add(then[k], [s[k] for s in sides])
    return b.net(ins, outs)


@lru_cache(maxsize=None)
def candidates(n: int, m: int) -> tuple[Net, ...]:
    """Balanced networks for n-m, the ones with the fewest splitters first (a few different ones: one may be easier to lay
    out than another). Every one was counted: equal outputs, equal inputs, full."""
    if n > m:
        return tuple(net.reversed() for net in candidates(m, n))
    if m == 1:
        return (Net(1, 1, (), (0,), (0,), 1),) if n == 1 else ()
    found: dict[tuple, Net] = {}

    def offer(net: Net | None) -> None:
        if net is not None and judge(net, everything=False).balanced:
            found.setdefault((net.splitters, net.inputs, net.outputs), net)

    # one after another: n-h and behind every output a 1-f
    for f in range(2, m + 1):
        h = m // f
        if m % f == 0 and h >= n and h > 1 and f > 1 and candidates(n, h) and candidates(1, f):
            offer(_chain(candidates(n, h)[0], [candidates(1, f)[0]] * h, halves=False))
    # splitters first, then the same network twice
    if m % 2 == 0 and m > 2 and candidates(m // 2, m // 2):
        offer(_chain(Net(n, n, (), tuple(range(n)), tuple(range(n)), n), [candidates(m // 2, m // 2)[0]] * 2, halves=True))
    best = min((len(x.splitters) for x in found.values()), default=10 ** 9)
    by_count: dict[int, int] = {}
    for ins, outs in _port_choices(n, m):
        net = butterfly(n, m, ins, outs)
        if net is None or len(net.splitters) > best + 1 or by_count.get(len(net.splitters), 0) >= 3:
            continue
        before = len(found)
        offer(net)
        if len(found) > before:
            by_count[len(net.splitters)] = by_count.get(len(net.splitters), 0) + 1
            best = min(best, len(net.splitters))
    if not found and n < m:  # first a balancer n-n, which takes evenly whatever is asked of it, then one that only gives evenly
        front = candidates(n, n)[0]
        gives = []
        for ins, outs in _port_choices(n, m):
            net = butterfly(n, m, ins, outs)
            if net is None:
                continue
            v = judge(net, everything=False)
            if v.out_equal and v.full:
                gives.append(net)
        if gives:
            b = _Build()
            ins = [b.link() for _ in range(n)]
            net = b.net(ins, b.add(min(gives, key=lambda x: len(x.splitters)), b.add(front, ins)))
            offer(net)
    return tuple(sorted(found.values(), key=lambda x: len(x.splitters)))[:4]


@lru_cache(maxsize=None)
def unlimited(n: int, m: int) -> Net | None:
    """A network through which any k fed inputs reach any k open outputs in full, when one of our shapes does that."""
    if n > m:
        net = unlimited(m, n)
        return net.reversed() if net else None
    if m == 1:
        return None if n != 1 else candidates(1, 1)[0]
    best: Net | None = None
    for net in candidates(n, m):
        if judge(net).unlimited:
            best = net
            break
    tried = 0
    for ins, outs in _port_choices(n, m):
        net = butterfly(n, m, ins, outs, there_and_back=True)
        if net is None or (best and len(net.splitters) >= len(best.splitters)) or not judge(net, everything=False).balanced:
            continue
        if judge(net).unlimited:
            best = net
        tried += 1
        if tried >= 12:
            break
    return best
