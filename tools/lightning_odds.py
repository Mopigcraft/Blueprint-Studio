"""How many accumulators and attractors a steady load needs on Fulgora: a seeded Monte Carlo of the storms.

Not run by the page. It prints the table that `bp_studio.lightning` keeps.

    python tools/lightning_odds.py            # the table, rods and collectors (some minutes)
    python tools/lightning_odds.py --quick    # fewer days, for a look

The rules of the game, from its data and checked with a probe on Fulgora:
- day 180 s; strikes come with darkness: none from daytime 0.75 to 0.25, rising to 0.45, full to 0.55, falling to 0.75;
- full darkness: one strike a chunk (32 x 32) each 10 s;
- an attractor takes all strikes within 10 tiles + its own range: rod 25, collector 35 (a circle);
- a strike is 1000 MJ, the rod keeps 20% (200 MJ, holds 500), the collector 40% (400, holds 1000);
- a charged attractor loses 150 MW (2.5 MJ a tick) until the network has taken the rest;
- the network takes the load, plus 0.3 MW per accumulator while they are not full. All accumulators fill alike.

The page adds one rule that is not in the table: enough attractors that every accumulator is within the cover of one
(15 tiles of a rod, 25 of a collector), or lightning destroys it over time.
"""

from __future__ import annotations

import argparse
from bisect import insort
import math
import random

DAY = 180.0
DRAIN = 150.0  # MW each charged attractor loses
STORE, FLOW = 5.0, 0.3  # MJ and MW of one accumulator
STRIKES = 1 / (1024 * 10)  # per tile and second in full darkness
KINDS = {"rod": {"mj": 200.0, "hold": 500.0, "radius": 25, "apart": 36}, "collector": {"mj": 400.0, "hold": 1000.0, "radius": 35, "apart": 54}}
MARGIN = 1.08  # the load is simulated this much bigger than wished
SHORT_DAYS = 0.01  # the share of days that may run short
# Accumulators above what a sure supply would need. So little that 65% of them never do, so much that bad nights are carried over
SPARE = 1.25


def caught_tiles(attractors: int, radius: float, apart: float) -> float:
    """Ground the attractors of a field take strikes from: `apart` squared each, and a fringe around the whole field."""
    fringe = max(0.0, math.sqrt(math.pi) * radius - apart)
    return (math.sqrt(attractors) * apart + fringe) ** 2


def _darkness_times(rng: random.Random, per_day: float):
    """Moments of strikes, one day after another: a Poisson process thinned to the darkness of the game."""
    t = 0.0
    while True:
        t += rng.expovariate(per_day)
        x = (t / DAY) % 1.0
        dark = 0.0 if x < 0.25 or x >= 0.75 else (x - 0.25) / 0.2 if x < 0.45 else 1.0 if x < 0.55 else (0.75 - x) / 0.2
        if rng.random() < dark:
            yield t


def short_days(kind: str, mw: float, accumulators: int, attractors: int, days: int, seed: int = 1, warm: int = 3, stop_at: int | None = None) -> float:
    """The share of days on which the load of `mw` megawatts got less than it wished at some moment."""
    k = KINDS[kind]
    rng = random.Random(seed)
    per_sec = caught_tiles(attractors, k["radius"], k["apart"]) * STRIKES  # in full darkness
    room, inflow = accumulators * STORE, accumulators * FLOW
    if inflow < mw:
        return 1.0
    stored, now = room / 2, 0.0
    charged: list[float] = []  # MJ in each attractor that holds some, smallest first
    short: set[int] = set()
    strikes = _darkness_times(rng, per_sec)
    strike = next(strikes)
    end = (warm + days) * DAY
    while now < end:
        full = stored >= room - 1e-6
        if charged:
            take = mw + (0.0 if full else inflow)
            rate = take / len(charged) + DRAIN  # MW each of them loses
            step = min(strike - now, charged[0] / rate)
            stored = min(room, stored + (take - mw) * step)
            now += step
            gone = rate * step
            charged = [c - gone for c in charged if c - gone > 1e-9]
        else:
            step = strike - now
            if stored < mw * step:
                day = int((now + stored / mw) // DAY)
                last = int(strike // DAY)
                short.update(d for d in range(max(day, warm), min(last, warm + days - 1) + 1))
                if stop_at is not None and len(short) > stop_at:
                    return len(short) / days
            stored = max(0.0, stored - mw * step)
            now = strike
        if now >= strike - 1e-9:
            # one strike on one of the attractors; a second one into a charged one adds up to what it holds
            if charged and rng.random() < len(charged) / attractors:
                i = rng.randrange(len(charged))
                insort(charged, min(k["hold"], charged.pop(i) + k["mj"]))
            else:
                insort(charged, k["mj"])
            strike = next(strikes)
    return len(short) / days


def holds(kind: str, mw: float, accumulators: int, attractors: int, days: int) -> bool:
    most = int(SHORT_DAYS * days)
    return all(short_days(kind, mw * MARGIN, accumulators, attractors, days // 2, seed, stop_at=most // 2) <= SHORT_DAYS for seed in (1, 2))


def least(ok, low: int, high: int) -> int | None:
    """The smallest whole number that is `ok`, to about 2%."""
    if not ok(high):
        return None
    while high - low > max(0, high // 60):
        middle = (low + high) // 2
        if ok(middle):
            high = middle
        else:
            low = middle + 1
    return high


def sure_accumulators(mw: float) -> int:
    """What the night needs when there are plenty of strikes: half a day of load and a little of dusk and dawn."""
    return math.ceil(mw * MARGIN * 0.52 * DAY / STORE)


def best(kind: str, mw: float, days: int) -> tuple[int, int]:
    """The accumulators (the night, and `SPARE`) and the least attractors that keep them filled."""
    acc = math.ceil(sure_accumulators(mw) * SPARE)
    high = max(4, math.ceil(mw * 0.5))
    while not holds(kind, mw, acc, high, days):
        high *= 2
        if high > 20_000:
            raise RuntimeError(f"{kind} {mw} MW: nothing holds")
    n = least(lambda r: holds(kind, mw, acc, r, days), 1, high)
    assert n is not None
    return acc, n


SIZES = (0.5, 1, 2, 5, 10, 20, 50, 100, 200, 500, 1000)


def main() -> None:
    args = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    args.add_argument("--quick", action="store_true")
    quick = args.parse_args().quick
    for kind in KINDS:
        print(f"{kind}: MW, accumulators, attractors, per MW", flush=True)
        for mw in SIZES:
            days = 400 if quick else 2000 if mw <= 20 else 800 if mw <= 200 else 400
            acc, n = best(kind, mw, days)
            print(f"    ({mw:g}, {acc}, {n}),  # {acc / mw:.1f} acc/MW, {n / mw:.3f} attractors/MW", flush=True)


if __name__ == "__main__":
    main()
