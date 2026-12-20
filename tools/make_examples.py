"""Writes examples/: the layouts of the newest ranking, each measured in the real game.

python tools/make_examples.py  ->  examples/README.md, examples/book.txt, examples/<product>.txt
"""
from __future__ import annotations

import base64
import json
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "benchmarks" / "ranking" / "versions" / "1.0.0.json"
OUT = ROOT / "examples"


def decode(bp: str) -> dict:
    return json.loads(zlib.decompress(base64.b64decode(bp[1:])))


def encode(obj: dict) -> str:
    return "0" + base64.b64encode(zlib.compress(json.dumps(obj, separators=(",", ":")).encode(), 9)).decode()


def title(name: str) -> str:
    return name.replace("-", " ").capitalize()


def main() -> None:
    run = json.loads(SOURCE.read_text(encoding="utf-8"))
    cases = [c for c in run["cases"] if c.get("measured") and c.get("reached") and c.get("bp")]
    OUT.mkdir(exist_ok=True)
    pages, rows, blocks = [], [], []
    for i, c in enumerate(cases):
        bp = decode(c["bp"])["blueprint"]
        bp["label"] = f"{title(c['product'])} {c['real']:g}/s"
        bp["description"] = (f"Blueprint Studio {run['version']}. Measured in Factorio: {c['real']:g}/s "
                             f"(plan {c['estimated']:g}/s). Inputs: {', '.join(c['raw_inputs'])}.")
        one = encode({"blueprint": bp})
        (OUT / f"{c['product']}.txt").write_text(one + "\n", encoding="utf-8")
        pages.append({"index": i, "blueprint": bp})
        rows.append(f"| {title(c['product'])} | {c['real']:g}/s | {c['estimated']:g}/s | {c['width']}×{c['height']} "
                    f"({c['area']}) | {c['machines']} | {', '.join(c['raw_inputs'])} | [{c['product']}.txt]({c['product']}.txt) |")
        blocks.append(f"### {title(c['product'])}\n\n```\n{one}\n```\n")
    version = pages[0]["blueprint"].get("version", 0)
    book = encode({"blueprint_book": {"item": "blueprint-book", "label": f"Blueprint Studio {run['version']} examples",
                                      "blueprints": pages, "active_index": 0, "version": version}})
    (OUT / "book.txt").write_text(book + "\n", encoding="utf-8")
    task = cases[0]["task"]
    readme = f"""# Example blueprints

{len(cases)} layouts made by Blueprint Studio {run['version']} ({run['date'][:10]}). Each one was built and run in Factorio 2.1 + Space Age, and the rate below is what the game measured, not a plan.

**All of them in one book:** open [book.txt](book.txt), copy all of its text, then in the game click **Import string** (next to the blueprint library button) and paste it.

Settings used for all of them: {task['machines']['assembling'].replace('-', ' ')}, chemical plants, modules and beacons (`{task['module_preset']}`), {task['belt_tier'].replace('-', ' ')}s, {task['inserter_tier'].replace('-', ' ')}s, normal quality. Inputs come in on belts (and pipes) from the edge of the layout.

| Product | Measured in game | Plan | Size (tiles) | Machines | Inputs | String |
|---|---|---|---|---|---|---|
""" + "\n".join(rows) + """

These are the same layouts as in the [ranking](../README.md). Make your own for any product, rate and settings in the app.

## Strings

""" + "\n".join(blocks)
    (OUT / "README.md").write_text(readme, encoding="utf-8")
    print(f"{len(cases)} blueprints, book {len(book)} chars")


if __name__ == "__main__":
    main()
