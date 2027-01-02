"""Every balancer in a folder of blueprint books made by players, each one once, into a file of candidates.

    PYTHONPATH=src python tools/balancer_collect.py <folder> <out.json> [--workers 8]

The folder holds cloned repositories and the answers of Factorio Prints (fp/<id>.json); nothing in it is run. A piece of
belts is kept when the arithmetic (or, where lanes mix or a splitter has a priority, the simulator) says that every exit
gets the same with any entries fed. What is found still has to be seen working in Factorio (tools/balancer_known_game.py).
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
import time
import zlib
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from typing import Any
from urllib.parse import quote

import psutil

from bp_studio.balancers import known, known_book, known_check, store
from bp_studio.balancers.known_book import VERSION

STRING = re.compile(rb"0e[NFJnfj][A-Za-z0-9+/]{100,}={0,2}|0eNr[A-Za-z0-9+/]{100,}={0,2}")
MOST_PARTS = 40_000


def leaves(node: dict[str, Any], path: tuple[str, ...] = ()) -> list[tuple[str, dict[str, Any]]]:
    if "blueprint_book" in node:
        book = node["blueprint_book"]
        here = (*path, book.get("label") or "")
        return [x for b in book.get("blueprints") or [] for x in leaves(b, here)]
    if "blueprint" in node:
        return [(" / ".join([*path, node["blueprint"].get("label") or ""]), node["blueprint"])]
    return []


def one_file(job: tuple[str, str]) -> tuple[str, list[tuple[Any, dict[str, Any], str]], Counter]:
    """Source, [(key, record of the candidate, its label)], and what was left out and why."""
    path, source = job
    out, why, had = [], Counter(), set()
    data = Path(path).read_bytes()
    title = ""
    if source.startswith("https://factorioprints.com"):  # a blueprint without a name of its own goes by the one it was published under
        title = str((json.loads(data) or {}).get("title") or "")
    for text in {m.group() for m in STRING.finditer(data)}:
        try:
            raw = zlib.decompressobj().decompress(base64.b64decode(text[1:] + b"=" * (-len(text[1:]) % 4)), 400_000_000)
            node = json.loads(raw)
        except Exception:
            why["unreadable string"] += 1
            continue
        for label, bp in leaves(node, (title,) if title else ()):
            try:
                parts = known.parts_of(bp)
                if not parts or len(parts) > MOST_PARTS or not any(p.kind == "splitter" for p in parts):
                    continue
                board = known.Board(parts)
            except (known.NotABalancer, KeyError, TypeError, ValueError) as exc:
                why[str(exc)[:30]] += 1
                continue
            for piece in board.pieces():
                if not any(p.kind == "splitter" for p in piece):
                    continue
                try:
                    options = [known.upright(k) for k in known.readings(piece)]
                    if not options:
                        why["no entry or no exit"] += 1
                        continue
                    name = known.key(options[0])
                except known.NotABalancer as exc:
                    why[str(exc)] += 1
                    continue
                if name not in had:
                    had.add(name)
                    out.append((name, {"options": [known.write(k) for k in options], "size": options[0].along * options[0].across}, label))
    return source, out, why


def named(record: dict[str, Any]) -> bool:
    """Did anyone call it a balancer? One splitter in somebody's station shares evenly too, and there are hundreds."""
    for _, label in record["sources"]:
        last = label.rsplit(" / ", 1)[-1]
        if known_check.re_pair(last) == (record["n"], record["m"]) or re.search(r"balanc", last, re.I):
            return True
        if not last.strip() and re.search(r"balanc", label, re.I) or record["n"] + record["m"] > 8 and re.search(r"balanc", label, re.I):
            return True
    return False


def completed(records: list[dict[str, Any]], pool: ProcessPoolExecutor) -> list[dict[str, Any]]:
    """For sizes nobody published: the same turned end for end, and what the program itself has worked out (`base.json`)."""
    have = {(r["n"], r["m"]) for r in records}
    more: dict[Any, dict[str, Any]] = {}  # candidates

    def offer(k: known.Known, source: list[str]) -> None:
        k = known.upright(k)
        more.setdefault(known.key(k), {"options": [known.write(k)], "sources": [source]})

    for r in records:
        if r["plain"] and r["take"] and (r["m"], r["n"]) not in have:
            offer(known.backwards(known.read(r)), [r["sources"][0][0], f"{r['n']}-{r['m']} turned round: " + r["sources"][0][1].rsplit(" / ", 1)[-1]])
    for r in store.load()["layouts"]:
        layout = store.layout_of(r)
        for one in (layout, layout.mirrored()) if r["n"] != r["m"] else (layout,):
            if (len(one.ins), len(one.outs)) in have:
                continue
            tier = known.lowest_tier(one.gap)
            bp = {"version": VERSION, "entities": [
                {"name": e.name, "position": {"x": e.x + e.width / 2, "y": e.y + e.height / 2}, "direction": e.direction.value, "type": e.io_type} for e in one.entities(tier)]}
            offer(next(known.readings(known.parts_of(bp))), ["Blueprint Studio", "base.json"])
    return [got for got, _ in pool.map(known_check.first_look, more.values()) if got and got["take"]]


def keep(records: list[dict[str, Any]], out: Path, others: Path) -> None:
    """Into `out` those with their entries side by side on the left and their exits on the right, the neatest of each size
    and shape; the rest into `others`."""
    good, other = [], []
    for r in records:
        mine = known_check.offered(r) if r.get("game") is not False else None
        (other if mine is None else good).append(mine or r)
    best = {id(r) for r in known_book.neatest(good)}
    other += [r for r in good if id(r) not in best]
    good = [r for r in good if id(r) in best]
    good.sort(key=lambda r: (r["n"], r["m"], known_book.shape(r)))
    for path, some in ((out, good), (others, other)):
        path.write_text("[\n" + ",\n".join(json.dumps(r, separators=(",", ":"), ensure_ascii=False) for r in some) + "\n]\n", encoding="utf-8", newline="\n")
    print(f"{len(good)} offered, {len(other)} with entries or exits elsewhere, wrong in the game or less neat: {others}")


def source_of(path: Path, root: Path) -> str:
    """The address where players can find it: the folders are named after the site (`gh_<owner>` is a clone from GitHub)."""
    top, _, rest = path.relative_to(root).as_posix().partition("/")
    if top == "fp":
        return "https://factorioprints.com/view/" + path.stem
    if top.startswith("fp-"):
        return "https://factorioprints.com/view/" + Path(top).stem[2:]
    if top.startswith("gh_"):
        found = re.search(r"url = (https://github\.com/\S+?)(?:\.git)?$", (root / top / ".git" / "config").read_text(encoding="utf-8"), re.M)
        return f"{found[1]}/blob/HEAD/{quote(rest)}" if found else top
    if rest.startswith("bin_"):
        return "https://factoriobin.com/post/" + Path(rest).stem[4:]
    if rest.startswith("fborg__belt-balancers_"):
        return f"https://www.factorioblueprints.org/belt-balancers/{Path(rest).stem.split('balancers_')[1].strip('_')}/"
    if rest.startswith("forum"):
        return "https://forums.factorio.com/viewtopic.php?t=" + re.match(r"forum(\d+)", rest)[1]
    return f"{top}/{rest}"


def polite() -> None:
    """Leave the computer to whoever uses it: lowest priority, and only the last eight threads (the slow cores of a
    processor that has two kinds), so that a game keeps the fast ones."""
    me = psutil.Process()
    me.nice(psutil.IDLE_PRIORITY_CLASS if hasattr(psutil, "IDLE_PRIORITY_CLASS") else 10)
    if hasattr(me, "cpu_affinity"):
        me.cpu_affinity(list(range(psutil.cpu_count() or 1))[-8:])


def main() -> None:
    polite()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--workers", type=int, default=8)
    args = parser.parse_args()
    files = [p for p in sorted(args.folder.rglob("*")) if p.is_file() and ".git" not in p.parts and p.suffix in (".txt", ".json", ".md", ".py", ".html", ".js", ".ts", ".rs", "")]
    found: dict[Any, dict[str, Any]] = {}
    why: Counter = Counter()
    with ProcessPoolExecutor(args.workers, initializer=polite) as pool:
        for source, some, left in pool.map(one_file, [(str(p), source_of(p, args.folder)) for p in files], chunksize=4):
            why += left
            for name, record, label in some:
                mine = found.setdefault(name, {**record, "sources": []})
                if record["size"] < mine["size"]:
                    mine.update(record)
                mine["sources"].append([source, label])
        print(f"{len(files)} files, {len(found)} different pieces; left out: {dict(why.most_common(12))}", flush=True)
        # What was worked out is kept beside the answer, so that a new source costs only its own balancers
        memory = args.out.with_suffix(".seen.jsonl")
        seen = {k: v for k, v in map(json.loads, memory.read_text(encoding="utf-8").splitlines())} if memory.is_file() else {}
        names = {name: hashlib.sha1(repr(name).encode()).hexdigest() for name in found}
        todo = sorted((name for name in found if names[name] not in seen), key=lambda name: found[name]["size"])
        begun = time.time()
        with memory.open("a", encoding="utf-8") as kept:
            jobs = {pool.submit(known_check.first_look, found[name]): name for name in todo}
            for k, job in enumerate(as_completed(jobs)):
                seen[names[jobs[job]]] = job.result()
                kept.write(json.dumps([names[jobs[job]], job.result()], separators=(",", ":")) + "\n")
                if k % 250 == 249:
                    kept.flush()
                    print(f"{k + 1}/{len(todo)}  {time.time() - begun:.0f} s", flush=True)
        records, no = [], Counter()
        for name, candidate in found.items():
            got, reason = seen[names[name]]
            if got:
                records.append({**got, "sources": candidate["sources"]})
            else:
                no[reason] += 1
        print(f"{len(records)} balancers; not balancers: {dict(no.most_common(12))}", flush=True)
        published = [r for r in records if named(r)]
        added = completed(published, pool)
    print(f"{len(published)} called a balancer by somebody; {len(added)} added for sizes nobody published")
    once: dict[Any, dict[str, Any]] = {}  # the same layout may have been read from two sides
    for r in sorted(published + added, key=lambda r: r["along"] * r["across"]):
        mine = once.setdefault(known.key(known.read(r)), r)
        if mine is not r:
            mine["sources"] += r["sources"]
    published, added = list(once.values()), []
    records = sorted(published + added, key=lambda r: (r["n"], r["m"], known_book.shape(r)))
    for r in records:
        r["sources"] = sorted(r["sources"], key=lambda s: (known_check.re_pair(s[1]) != (r["n"], r["m"]), len(s[1])))[:3]
    keep(records, args.out, args.out.with_suffix(".other.json"))


if __name__ == "__main__":
    main()
