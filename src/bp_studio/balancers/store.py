"""The file of balancers (`base.json`): what is in it, and how one is picked.

Only n-m with n <= m is stored: the other way round is the same layout turned end for end. Format 1:
  {"format": 1, "done": [...jobs the builder has finished...], "seconds": {job: time spent on it, all tries},
   "running": [pairs the builder counts right now], "layouts": [
     {"n", "m", "rows": [...], "ins": [...], "outs": [...],      the tiles, see tiles.py
      "gap": longest tunnel, "splitters": count,
      "unlimited": any k entries reach any k exits in full, "universal": equal exits also when some are blocked,
      "worst": lowest share of the possible that comes through, "back": false when the simulator does not agree
      about the turned-round layout (the game does: docs/balancery.md)}]}
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import time
from typing import Any

from bp_studio.balancers.tiles import TIERS, Layout
from bp_studio.catalog import BELTS

FORMAT = 1
BASE = Path(__file__).with_name("base.json")


def load(path: Path = BASE) -> dict[str, Any]:
    if not path.is_file():
        return {"format": FORMAT, "done": [], "seconds": {}, "layouts": []}
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("format") != FORMAT:
        raise ValueError(f"{path.name}: format {data.get('format')}, this program reads {FORMAT}")
    data.setdefault("seconds", {})
    return data


def save(data: dict[str, Any], path: Path = BASE) -> None:
    """One layout to a line, so that changes can be read; written aside first, so that stopping never leaves half a file."""
    lines = ",\n".join(json.dumps(x, separators=(",", ":")) for x in sorted(data["layouts"], key=lambda x: (x["m"], x["n"], len(x["rows"]), len(x["rows"][0]), x["gap"])))
    text = f'{{"format":{FORMAT},\n"done":{json.dumps(sorted(data["done"]), separators=(",", ":"))},\n"seconds":{json.dumps(data.get("seconds", {}), separators=(",", ":"))},\n"running":{json.dumps(data.get("running", []), separators=(",", ":"))},\n"layouts":[\n{lines}\n]}}\n'
    aside = path.with_suffix(".tmp")
    aside.write_text(text, encoding="utf-8", newline="\n")
    for _ in range(50):  # Windows refuses while somebody reads the file, as the page that shows it does
        try:
            os.replace(aside, path)
            return
        except PermissionError:
            time.sleep(0.1)
    os.replace(aside, path)


def layout_of(record: dict[str, Any]) -> Layout:
    return Layout(tuple(record["rows"]), tuple(record["ins"]), tuple(record["outs"]))


def record_of(layout: Layout, **facts: Any) -> dict[str, Any]:
    return {"n": len(layout.ins), "m": len(layout.outs), "rows": list(layout.rows), "ins": list(layout.ins), "outs": list(layout.outs),
            "gap": layout.gap, **facts}


def _size(record: dict[str, Any]) -> tuple[int, int, int]:
    return len(record["rows"]), len(record["rows"][0]), record["gap"]


def _covers(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """`a` is at least as good as `b` in every way, so `b` need not be kept."""
    return (all(x <= y for x, y in zip(_size(a), _size(b))) and a["unlimited"] >= b["unlimited"] and a["universal"] >= b["universal"]
            and a["splitters"] <= b["splitters"])


def add(data: dict[str, Any], record: dict[str, Any]) -> bool:
    same = [x for x in data["layouts"] if (x["n"], x["m"]) == (record["n"], record["m"])]
    if any(_covers(x, record) for x in same):
        return False
    data["layouts"] = [x for x in data["layouts"] if x not in same or not _covers(record, x)]
    data["layouts"].append(record)
    return True


GOALS = {
    "area": lambda w, l: (w * l, w),
    "narrow": lambda w, l: (w, l),
    "short": lambda w, l: (l, w),
}


def pick(n: int, m: int, tier: str = TIERS[0], goal: str = "area", unlimited: bool = False, width: int | None = None,
         length: int | None = None, path: Path = BASE, seen: bool = False) -> tuple[Layout, dict[str, Any]] | None:
    """The layout for n belts in and m out that can be built with belts of `tier`, with its record; None when the file has none.

    `width` / `length`: at most so much across / along. `goal`: what to make small among those that fit.
    `seen`: only what Factorio itself has been seen doing right (`tools/balancer_verify.py`), in the way round asked for.
    """
    reach = BELTS[tier].max_underground_gap
    turned = n > m
    fits = []
    for record in load(path)["layouts"]:
        w, l, gap = _size(record)
        if (record["n"], record["m"]) != ((m, n) if turned else (n, m)) or gap > reach or unlimited and not record["unlimited"]:
            continue
        if seen and record.get("game_back" if turned else "game") is not True:
            continue
        if width is not None and w > width or length is not None and l > length:
            continue
        fits.append(record)
    if not fits:
        return None
    best = min(fits, key=lambda x: (*GOALS[goal](len(x["rows"]), len(x["rows"][0])), x["splitters"]))
    layout = layout_of(best)
    return (layout.mirrored() if turned else layout), best


def find(n: int, m: int, tier: str = TIERS[0], goal: str = "area", unlimited: bool = False, width: int | None = None,
         length: int | None = None, path: Path = BASE) -> Layout | None:
    """`pick` without the record."""
    got = pick(n, m, tier, goal, unlimited, width, length, path)
    return got[0] if got else None
