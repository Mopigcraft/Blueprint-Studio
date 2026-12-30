"""How evenly `assemble.mixer()` really shares, against a balancer of the same size. It changes nothing.

    python tools/balancer_mixer.py                 the arithmetic for n, m up to 8 (and 16-16), and the simulator
    python tools/balancer_mixer.py game            a few of the cases in Factorio (run it through watch/turn.py)
"""

from __future__ import annotations

import random
import sys

import numpy as np

from bp_studio import simulator
from bp_studio.assemble import MIXED_FULL, mixer
from bp_studio.balancers.net import Net, candidates, flows
from bp_studio.balancers.tiles import Layout, sim_belts, sim_spec
from bp_studio.models import Direction21, PlacedEntity


def network_of(into: int, out: int) -> tuple[Net, Layout]:
    """The mixer as tiles and as a network. A belt of it that nothing feeds stays empty; one that leads nowhere fills up."""
    piece = mixer("iron-plate", into, out, "transport-belt")
    ins = tuple(p.tile[1] for p in piece.inputs)
    outs = tuple(p.tile[1] for p in piece.outputs)
    links, at = 0, {}
    splitter_at = [{} for _ in range(piece.width)]
    for e in piece.entities:
        if e.name.endswith("splitter"):
            splitter_at[e.x][e.y] = True
    for k, y in enumerate(ins):
        at[y] = k
    links = len(ins)
    splitters = []
    for x in range(piece.width):
        for y in sorted(splitter_at[x]):
            a, b = at.get(y, -1), at.get(y + 1, -1)
            if a < 0 and b < 0:
                continue
            at[y], at[y + 1] = links, links + 1
            splitters.append((a, b, links, links + 1))
            links += 2
    outputs = tuple(at[y] for y in outs)
    used = set(outputs) | {l for s in splitters for l in s[:2]}
    splitters = [(a, b, c if c in used else -1, d if d in used else -1) for a, b, c, d in splitters]
    grid = [["."] * piece.width for _ in range(piece.height)]
    for e in piece.entities:
        if e.name.endswith("splitter"):
            grid[e.y][e.x], grid[e.y + 1][e.x] = "P", "p"
        else:
            grid[e.y][e.x] = ">"
    layout = Layout(tuple("".join(r) for r in grid), ins, outs)
    return Net(into, out, tuple(splitters), tuple(range(into)), outputs, links), layout


def measures(net: Net, rounds: int = 400, seed: int = 1) -> dict[str, float]:
    n, m = net.n, net.m
    out: dict[str, float] = {}
    # one entry at a time: the share of it that the best and the worst exit get (1 = fair)
    _, got = flows(net, np.eye(n), np.ones((n, m)))
    out["one entry: lowest"], out["one entry: highest"] = float(got.min() * m), float(got.max() * m)
    # as planned in a factory: equal suppliers, equal users who together want what the suppliers make
    each = MIXED_FULL * min(1.0, m / n)
    wanted = each * n / m
    _, got = flows(net, np.full((1, n), each), np.full((1, m), wanted))
    out["planned: poorest user"] = float(got.min() / wanted)
    # the same, but the suppliers give unevenly (each between 60% and 100% of the plan)
    rng = random.Random(seed)
    supply = np.array([[each * rng.uniform(0.6, 1.0) for _ in range(n)] for _ in range(rounds)])
    demand = np.full((rounds, m), wanted)
    _, got = flows(net, supply, demand)
    out["uneven suppliers: lost"] = float(1 - (got.sum(axis=1) / np.minimum(supply.sum(axis=1), demand.sum(axis=1))).min())
    out["uneven suppliers: poorest user"] = float((got / (supply.sum(axis=1, keepdims=True) / m).clip(max=wanted)).min())
    # one supplier stands still
    if n > 1:
        supply = np.full((n, n), each) * (1 - np.eye(n))
        _, got = flows(net, supply, np.full((n, m), wanted))
        could = np.minimum(supply.sum(axis=1), m * wanted)
        out["one supplier off: lost"] = float(1 - (got.sum(axis=1) / could).min())
        out["one supplier off: poorest user"] = float((got / (could[:, None] / m)).min())
    return out


def simulated(into: int, out: int) -> tuple[float, float]:
    """Lowest and highest share of one entry that an exit gets, in the simulator."""
    _, layout = network_of(into, out)
    piece = mixer("iron-plate", into, out, "transport-belt")
    straight = [PlacedEntity(name="transport-belt", x=x, y=y, direction=Direction21.EAST, role="in_belt")
                for x, rows in ((-1, layout.ins), (piece.width, layout.outs)) for y in rows]
    belts = sim_belts([*piece.entities, *straight], "transport-belt")
    for b in belts:
        b["x"] += 1
    specs = [sim_spec(belts, [(0, y, 0)], [(piece.width + 1, o) for o in layout.outs], warmup=9000, measure=3600) for y in layout.ins]
    shares = []
    for report in simulator.run(specs, threads=4):
        got = {(x, y): (a + b) / 15.0 for x, y, a, b, *_ in report["flow"]}
        shares += [got.get((piece.width + 1, o), 0.0) * out for o in layout.outs]
    return min(shares), max(shares)


def game_check() -> None:
    """One entry fed at a time, a few sizes: Factorio beside the arithmetic."""
    from bp_studio.balancers import game

    specs, wanted = [], []
    for into, out in ((3, 3), (4, 4), (4, 2), (8, 8)):
        net, layout = network_of(into, out)
        piece = mixer("iron-plate", into, out, "transport-belt")
        straight = [PlacedEntity(name="transport-belt", x=x, y=y, direction=Direction21.EAST, role="in_belt")
                    for x, rows in ((-1, layout.ins), (piece.width, layout.outs)) for y in rows]
        belts = sim_belts([*piece.entities, *straight], "transport-belt")
        for b in belts:
            b["x"] += 1
        _, got = flows(net, np.eye(into), np.ones((into, out)))
        for i, y in enumerate(layout.ins):
            specs.append(sim_spec(belts, [(0, y, 0)], [(piece.width + 1, o) for o in layout.outs]))
            wanted.append((into, out, i, [(piece.width + 1, o) for o in layout.outs], got[i]))
    for (into, out, i, ends, model), result in zip(wanted, game.measure(specs)):
        real = [result.get((x, y, 1), 0.0) + result.get((x, y, 2), 0.0) for x, y in ends]
        print(f"{into}-{out} entry {i + 1}: game {np.round(real, 3).tolist()}  arithmetic {np.round(model, 3).tolist()}"
              f"  largest difference {np.abs(np.array(real) - model).max():.3f}", flush=True)


def main() -> None:
    if sys.argv[1:] == ["game"]:
        game_check()
        return
    sizes = [(n, m) for n in range(1, 9) for m in range(1, 9) if (n, m) != (1, 1)] + [(16, 16)]
    print("n-m | one entry: lowest..highest share (arithmetic / simulator) | planned: poorest user | uneven: lost, poorest | one off: lost, poorest | splitters: mixer / balancer")
    for n, m in sizes:
        net, _ = network_of(n, m)
        x = measures(net)
        low, high = simulated(n, m)
        best = len(candidates(n, m)[0].splitters) if n <= 8 and m <= 8 and candidates(n, m) else "-"
        print(f"{n}-{m} | {x['one entry: lowest']:.2f}..{x['one entry: highest']:.2f} / {low:.2f}..{high:.2f} | {x['planned: poorest user']:.3f} | "
              f"{x['uneven suppliers: lost']:.3f}, {x['uneven suppliers: poorest user']:.3f} | "
              f"{x.get('one supplier off: lost', 0):.3f}, {x.get('one supplier off: poorest user', 1):.3f} | {len(net.splitters)} / {best}", flush=True)


if __name__ == "__main__":
    main()
