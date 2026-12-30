"""Fills `base.json` in the background. Stop it at any time (Ctrl+C, or a file `base.stop` beside it): it goes on
from there the next time.

    python -m bp_studio.balancers [--hours 2] [--max 10] [--workers 8]     up to 8 jobs at once, 6 GB together
    python -m bp_studio.balancers table        what is in the file
    python -m bp_studio.balancers show 3 4     one layout, drawn with letters
    python -m bp_studio.balancers game 3 4 8 8 these pairs in Factorio beside the arithmetic (through watch/turn.py)
"""

from __future__ import annotations

import argparse
from collections.abc import Callable
import json
from pathlib import Path
import sys

import psutil

from bp_studio.balancers import check, clock, farm, place as placing, store
from bp_studio.balancers.columns import build as in_columns
from bp_studio.balancers.net import Net, candidates, judge, unlimited
from bp_studio.balancers.place import place
from bp_studio.balancers.tiles import Layout

SMALL = 14  # splitters: up to here splitters and belts are placed together; above, in columns


class Builder:
    """Does one job. What it keeps it hands to `keep`; it writes no file."""

    def __init__(self, data: dict, threads: int = 1, keep: Callable[[dict], None] = lambda record: None) -> None:
        self.data, self.threads, self.keep = data, threads, keep
        self.patient = False  # a job that already had its short turn: roomier columns and longer tries

    def offer(self, layout: Layout) -> bool:
        """Examined, and written down when it passes and is not already covered."""
        with clock.limit(None):  # something found is not thrown away for want of a few seconds
            return self._offer(layout)

    def _offer(self, layout: Layout) -> bool:
        net = layout.network()
        try:  # the same layout turned round serves m-n: it has to be whole too
            turned = layout.mirrored()
            turned.network()
        except ValueError as bad:
            print(f"  refused, broken when turned round: {bad}", flush=True)
            return False
        verdict = judge(net)
        if not verdict.balanced:
            return False
        record = store.record_of(layout, splitters=len(net.splitters), unlimited=verdict.unlimited, universal=verdict.out_equal_blocked,
                                 worst=verdict.worst, back=True)
        if any(store._covers(x, record) for x in self.data["layouts"] if (x["n"], x["m"]) == (net.n, net.m)):
            return False
        if bad := check.disagreements(layout, threads=self.threads):
            print(f"  refused, the simulator differs: {bad[0]}", flush=True)
            return False
        if net.n != net.m:
            record["back"] = not check.disagreements(turned, threads=self.threads)
        if store.add(self.data, record):
            self.keep(record)
            print(f"  kept {net.n}-{net.m}: {layout.width} across, {layout.length} along, tunnels up to {layout.gap}, {len(net.splitters)} splitters"
                  f"{', unlimited' if verdict.unlimited else ''}", flush=True)
            return True
        return False

    # ---- the two ways of finding one

    def columns(self, net: Net, reach: int, spares: tuple[int, ...] = (0, 1, 2, 4), seconds: float = 5.0) -> Layout | None:
        for spare in spares:
            clock.check()
            if layout := in_columns(net, reach, spare=spare, seconds=seconds, workers=self.threads):
                return layout
        return None

    def placed(self, net: Net, width: int, length: int, reach: int) -> Layout | None:
        clock.check()
        seconds = 10.0 if len(net.splitters) <= 4 else 25.0 if len(net.splitters) <= 8 else 60.0
        try:
            return place(net, width, length, reach, seconds=seconds, workers=self.threads)
        except ValueError as bad:
            print(f"  {width}x{length}: {bad}", flush=True)
            return None

    def narrowest(self, net: Net, reach: int) -> None:
        """For several widths the shortest layout: from the narrow and long to the wide and short."""
        deepest = 2 * len(net.splitters) + 8
        low_width = max(net.n, net.m, 2)
        longest = min(24, deepest + 4)
        for width in range(low_width, low_width + 5):
            best = self.placed(net, width, longest, reach)
            if best is None:
                continue
            self.offer(best)
            low, high = 1, best.length
            while low < high:
                length = (low + high) // 2
                found = self.placed(net, width, length, reach)
                if found is None:
                    low = length + 1
                else:
                    self.offer(found)
                    high = min(length, found.length)
            longest = min(longest, high)  # a wider one need not be longer
            if longest <= 3:
                break

    # ---- what to do, in order

    def first(self, n: int, m: int, reach: int = 4) -> None:
        for net in candidates(n, m)[:3]:
            if len(net.splitters) <= 6:
                layout = self.placed(net, max(n, m, 2) + 1, 2 * len(net.splitters) + 6, reach)
                if layout is not None and self.offer(layout):
                    return
            for spare in (2, 5, 8) if self.patient else (0, 1, 2, 4):  # one that is refused is followed by a roomier one
                layout = self.columns(net, reach, (spare,), 30.0 if self.patient else 5.0)
                if layout is not None and self.offer(layout):
                    return

    def full_reach(self, n: int, m: int) -> None:
        """A network through which any k entries reach any k exits."""
        net = unlimited(n, m)
        if net is None or any(x["unlimited"] for x in self.data["layouts"] if (x["n"], x["m"]) == (n, m)):
            return
        if layout := self.columns(net, 4):
            self.offer(layout)
        if len(net.splitters) <= 8:
            self.narrowest(net, 4)

    def job(self, name: str) -> None:
        """A job by its name; one that does not apply to the pair (too many splitters for it) does nothing."""
        n, m = farm.pair_of(name)
        kind = name.split()[0]
        if kind == "first":
            self.first(n, m)
        elif kind == "unlimited":
            self.full_reach(n, m)
        elif candidates(n, m):
            net = candidates(n, m)[0]
            count = len(net.splitters)
            if kind == "turbo":
                if count > 8 and (layout := self.columns(net, 10)):
                    self.offer(layout)
            else:
                reach = int(name.split()[-1])
                if count <= {4: SMALL, 10: 8}.get(reach, 6):
                    self.narrowest(net, reach)


def one_job() -> None:
    """The process of one job (`farm.py`): the job comes on the input, what is kept goes out as it is found."""
    asked = json.loads(sys.stdin.read())
    placing.MEMORY_MB = 500

    def say(message: dict) -> None:
        print("@" + json.dumps(message, separators=(",", ":")), flush=True)

    builder = Builder({"layouts": asked["layouts"]}, asked["threads"], keep=lambda record: say({"kept": record}))
    builder.patient = asked["patient"]
    try:
        with clock.limit(asked["limit"]):
            builder.job(asked["name"])
    except clock.Slow:
        say({"end": "late"})
    else:
        say({"end": "done"})


def table(data: dict) -> str:
    rows = []
    for x in sorted(data["layouts"], key=lambda x: (x["m"], x["n"], len(x["rows"]))):
        rows.append((x["n"], x["m"], f"{len(x['rows'])}x{len(x['rows'][0])}" + ("*" if x["unlimited"] else "") + (f"(g{x['gap']})" if x["gap"] > 4 else "")))
    by: dict[tuple[int, int], list[str]] = {}
    for n, m, size in rows:
        by.setdefault((n, m), []).append(size)
    lines = [f"{n}-{m}: {', '.join(s)}" for (n, m), s in by.items()]
    return "\n".join(lines + [f"pairs with n <= m: {len(by)}, layouts: {len(rows)}   (across x along; * unlimited; g = tunnel longer than yellow)"])


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m bp_studio.balancers", description=__doc__)
    parser.add_argument("what", nargs="?", default="build", choices=("build", "table", "show", "game", "job"))
    parser.add_argument("pair", nargs="*", type=int)
    parser.add_argument("--hours", type=float, default=2.0)
    parser.add_argument("--max", type=int, default=10)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--later", type=float, default=farm.LATER, help="seconds for a pair that needs more than the first turn")
    parser.add_argument("--base", type=Path, default=store.BASE, help="another file, for trying things out")
    args = parser.parse_args()
    if args.what == "job":
        one_job()
        return
    data = store.load(args.base)
    if args.what == "table":
        print(table(data))
    elif args.what == "show":
        layout = store.find(*args.pair)
        print("\n".join(layout.rows) if layout else "not in the file yet")
    elif args.what == "game":
        pairs = list(zip(args.pair[::2], args.pair[1::2]))
        layouts = [x for p in pairs if (x := store.find(*p)) is not None]
        for layout, differ in zip(layouts, check.in_game(layouts)):
            net = layout.network()
            print(f"{net.n}-{net.m} {layout.width}x{layout.length}: {len(check.cases(net.n, net.m))} cases, "
                  f"{'as the arithmetic says' if not differ else f'{len(differ)} differ'}", flush=True)
            for line in differ[:4]:
                print("   ", line)
    else:
        me = psutil.Process()
        me.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS if psutil.WINDOWS else 10)  # other work comes first
        farm.run(args.base, args.max, max(1, min(args.workers, 8)), args.hours, args.later)
        print(table(store.load(args.base)), flush=True)


if __name__ == "__main__":
    main()
