"""Every layout of the file of balancers, and its turned-round form, tried in Factorio itself.

The answer is written into base.json ("game" and "game_back": true when what the game gives is what the arithmetic says),
so the page offers only what was seen working. Stopping is safe: what has an answer is not tried again.

    PYTHONPATH=src python tools/balancer_verify.py [--batch 10]
"""

from __future__ import annotations

import argparse
import time

from bp_studio.balancers import check, store

AGAIN = 150_000  # ticks: what still differs is given much longer to fill before it is called wrong


def todo(data: dict) -> list[tuple[dict, str]]:
    out = []
    for record in data["layouts"]:
        out += [(record, "game")] if "game" not in record else []
        out += [(record, "game_back")] if record["n"] != record["m"] and "game_back" not in record else []
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", type=int, default=10)
    args = parser.parse_args()
    data = store.load()
    waiting = todo(data)
    print(f"{len(waiting)} to try", flush=True)
    for start in range(0, len(waiting), args.batch):
        part = waiting[start:start + args.batch]
        layouts = [store.layout_of(r).mirrored() if key == "game_back" else store.layout_of(r) for r, key in part]
        began = time.time()
        found = check.in_game(layouts)
        slow = [i for i, differ in enumerate(found) if differ]
        if slow:
            for i, differ in zip(slow, check.in_game([layouts[i] for i in slow], AGAIN)):
                found[i] = differ
        for (record, key), layout, differ in zip(part, layouts, found):
            record[key] = not differ
            if differ:
                print(f"WRONG {len(layout.ins)}-{len(layout.outs)} {layout.width}x{layout.length}: {differ[0]}", flush=True)
        store.save(data)
        print(f"{start + len(part)}/{len(waiting)}  {time.time() - began:.0f} s", flush=True)
    print("all done", flush=True)


if __name__ == "__main__":
    main()
