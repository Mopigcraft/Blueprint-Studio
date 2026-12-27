"""The page "How it works" (guide/<language>/how.html): the way from a wish to a tested blueprint, for players.

The words are in how_words/<language>.json, the drawings and the order of things are here, so every language gets the same page.
The numbers are the program's own (tests/test_site_words.py checks them): the machines for 8 green circuits a second from the
planner, the measured examples from examples/README.md, the simulator's record from docs/symulator.md.
"""

from __future__ import annotations

from html import escape
import json
from pathlib import Path

WORDS = Path(__file__).resolve().parent / "how_words"
# Plan and measured of the examples shown in the table, in things a second; the mall: minutes until its chests are full
MEASURED = [("green-circuits", 30.0, 30.0), ("big-factory", 2.0, 2.2), ("own-before-after", 45.0, 44.5)]
MALL_MINUTES = (16.0, 19.2)
# 8 green circuits a second with assembling machine 2 and no modules
CIRCUIT_MACHINES, CABLE_MACHINES, IRON_PER_SEC, COPPER_PER_SEC = 6, 8, 8, 12

CSS = ("figure{margin:22px 0}figure svg{display:block;width:100%;max-width:560px;height:auto;margin:auto}"
       "svg text{fill:#e8e2d8;font:13px system-ui,sans-serif;text-anchor:middle}"
       ".box{fill:#322f2a;stroke:#8a8174;stroke-width:1.5}.cell{fill:none;stroke:#f0a13a;stroke-width:1.5;stroke-dasharray:6 4}"
       ".m{fill:#4d463b;stroke:#c9bda8}.a{fill:#f0a13a;stroke:none}.belt{fill:none;stroke:#f0a13a;stroke-width:3}"
       "td,th{vertical-align:top}td{white-space:nowrap}")


def load(code: str) -> dict:
    return json.loads((WORDS / f"{code}.json").read_text(encoding="utf-8"))


def _text(x: float, y: float, words: str) -> str:
    return f'<text x="{x}" y="{y}">{escape(words)}</text>'


def _rect(cls: str, x: float, y: float, w: float, h: float) -> str:
    return f'<rect class="{cls}" x="{x}" y="{y}" width="{w}" height="{h}" rx="4"/>'


def _machines(x: int, y: int, columns: int, count: int) -> str:
    return "".join(_rect("m", x + 22 * (i % columns), y + 22 * (i // columns), 18, 18) for i in range(count))


def _head(x: float, y: float, down: bool = True) -> str:
    """The point of a belt, pointing down or to the right, with its tip at (x, y)."""
    return f'<path class="a" d="M{x} {y}{"l-6 -10h12z" if down else "l-10 -6v12z"}"/>'


def _belt(path: str) -> str:
    return f'<path class="belt" d="{path}"/>'


def _svg(alt: str, height: int, body: str) -> str:
    return f'<figure><svg viewBox="0 0 360 {height}" role="img" aria-label="{escape(alt)}">{body}</svg></figure>'


def _wish(d: dict) -> str:
    body = _rect("box", 110, 4, 140, 40) + _text(180, 29, d["want"]) + _belt("M150 44L90 74M210 44L270 74")
    for x, count, label, raw in ((28, CIRCUIT_MACHINES, d["circuits"], d["iron"]), (208, CABLE_MACHINES, d["cable"], d["copper"])):
        body += _rect("box", x, 76, 124, 100) + _text(x + 62, 96, label) + _machines(x + 19, 106, 4, count) + _text(x + 62, 167, f"× {count}")
        body += _belt(f"M{x + 62} 214V186") + f'<path class="a" d="M{x + 62} 177l-6 10h12z"/>' + _text(x + 62, 232, raw)
    return _svg(d["alt_wish"], 240, body)


def _cells(d: dict) -> str:
    body = _rect("cell", 8, 26, 144, 90) + _text(80, 18, d["cell_cable"]) + _machines(37, 48, 4, CABLE_MACHINES)
    body += _rect("cell", 208, 26, 144, 90) + _text(280, 18, d["cell_circuits"]) + _machines(248, 48, 3, CIRCUIT_MACHINES)
    body += _belt("M152 71H200") + _head(208, 71, False) + _text(180, 136, d["by_belt"])
    return _svg(d["alt_cells"], 144, body)


def _fill(d: dict) -> str:
    body = _text(85, 16, d["rows"]) + _text(275, 16, d["free"])
    body += _machines(31, 28, 5, 5) + '<path class="belt" d="M20 58H150M20 70H150"/>' + _machines(31, 82, 5, 5)
    body += "".join(_rect("m", x, y, 18, 18) for x, y in ((206, 30), (250, 44), (318, 28), (222, 84), (282, 80), (326, 100)))
    body += '<path class="belt" d="M190 66H242V72H268V89H282M259 62V72M300 89H312V46H318M240 93H262V89H268M312 89V109H326"/>'
    return _svg(d["alt_fill"], 128, body)


def _puzzle(d: dict) -> str:
    body = _text(78, 16, d["pieces"]) + _text(284, 16, d["tight"])
    body += _rect("box", 8, 30, 60, 40) + _rect("box", 90, 44, 56, 56) + _rect("box", 24, 100, 44, 30)
    body += '<path class="belt" d="M68 50H90M46 70V100M68 115H118V100"/>' + _belt("M164 78H192") + _head(200, 78, False)
    body += _rect("box", 222, 40, 60, 40) + _rect("box", 290, 40, 56, 56) + _rect("box", 238, 86, 44, 30)
    body += '<path class="belt" d="M282 60H290M260 80V86M282 100H318V96"/>'
    return _svg(d["alt_puzzle"], 140, body)


def _funnel(d: dict) -> str:
    body = "".join(_rect("m", 100 + 27 * (i % 6), 4 + 22 * (i // 6), 20, 16) for i in range(12)) + _text(48, 28, d["many"])
    for y, label in ((66, d["sim"]), (140, "Factorio")):
        body += f'<path class="a" d="M180 {y - 4}l-6 -9h12z"/>' + _rect("box", 90, y, 180, 36) + _text(180, y + 23, label)
    body += '<path class="belt" d="M180 48V54M180 102V128M180 176V190"/>' + _rect("m", 100, 108, 20, 16) + _rect("m", 126, 108, 20, 16)
    body += '<path class="a" d="M180 204l-6 -10h12z"/>' + _rect("cell", 90, 208, 180, 34) + _text(180, 230, d["best"])
    return _svg(d["alt_funnel"], 248, body)


DRAWINGS = {"wish": _wish, "cells": _cells, "fill": _fill, "puzzle": _puzzle, "sim": _funnel}


def _number(value: float, comma: str) -> str:
    return f"{value:g}".replace(".", comma)


def _measured(t: dict) -> str:
    rows = [t["columns"]]
    rows += [[t["examples"][name], f"{_number(plan, t['comma'])}/s", f"{_number(got, t['comma'])}/s"] for name, plan, got in MEASURED]
    rows.append([t["examples"]["mall"], *(t["minutes"].replace("{n}", _number(n, t["comma"])) for n in MALL_MINUTES)])
    out = []
    for i, row in enumerate(rows):
        out.append("<tr>" + "".join(f"<{tag}>{escape(c)}</{tag}>" for c, tag in ((c, "th" if not i or not j else "td") for j, c in enumerate(row))) + "</tr>")
    return "<table>" + "".join(out) + "</table>"


def body(t: dict, repo: str) -> str:
    """Everything under the heading of the page."""
    out = [f"<style>{CSS}</style>", f"<p>{escape(t['lead'])}</p>"]
    for key, section in t["sections"].items():
        out.append(f'<h2 id="{key}">{escape(section["h"])}</h2>' + "".join(f"<p>{escape(p)}</p>" for p in section["p"]))
        if key in DRAWINGS:
            out.append(DRAWINGS[key](t["drawings"]))
        if key == "game":
            out.append(_measured(t) + "".join(f"<p>{escape(p)}</p>" for p in section["after"]))
        if key == "made":
            out.append(f'<p><a href="{repo}">{escape(t["source"])}</a></p>')
    out.append(f'<p><a href="power.html">{escape(t["more_power"])}</a> · <a href="building.html">{escape(t["more_building"])}</a></p>')
    return "".join(out)
