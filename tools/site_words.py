"""Plain pages beside the program on GitHub Pages: what search engines and assistants can read.

The program draws all of its words with JavaScript, and most crawlers (those of the AI assistants among them) do not run any.
`build_site.py` calls `add_words`, which writes, from words and numbers the program already has:
- the title, the description and a short text in index.html (shown to people only when JavaScript is off);
- guide/<language>/power.html and building.html: the tips about the game, with tables counted by the program;
- guide/en/examples.html: the example blueprints with what the game measured, ready to copy;
- guide/<language>/how.html: how a wish becomes a tested blueprint, with drawings (how_page.py);
- sitemap.xml and llms.txt.
"""

from __future__ import annotations

from html import escape
import json
from pathlib import Path
import re
import shutil

from bp_studio.catalog import BELTS
from bp_studio.power_plants import BOILER_MW, FUEL_MJ, solar_mw, solar_tiles
import how_page

ROOT = Path(__file__).resolve().parents[1]
LANG = ROOT / "src" / "bp_studio" / "static" / "lang"
SITE = "https://mopigcraft.github.io/Blueprint-Studio/"
REPO = "https://github.com/Mopigcraft/Blueprint-Studio"
TITLE = "Blueprint Studio: Factorio 2.1 and Space Age blueprint generator, free in the browser"
WHAT = ("Free, open-source blueprint generator for Factorio 2.1 with Space Age. Pick a product and a rate: it lays out the machines, belts, pipes and "
        "beacons, checks the output with a simulator and gives a blueprint string. Also malls, power plants and better versions of your own blueprints.")
CAN = [
    "Production lines for almost any recipe of Factorio 2.1 and Space Age, at the rate you ask for, on as little ground as it can find",
    "Malls: blocks of machines that keep chests of buildings full",
    "Power plants for a wanted number of megawatts: steam, solar, nuclear, fusion, heating towers, and full belts of solid fuel",
    "Your own blueprint: what it really makes, what holds it back, and a smaller or faster version",
    "Runs whole in the browser, nothing to install and no account; an MCP server lets AI assistants use it",
]
POWER = ["steam_row", "fuel_choice", "power_spiral", "reactor_shape"]
BUILDING = ["belts_first", "lanes", "sideload", "one_lane", "long", "direct", "beacons", "sandwich", "modules", "byproduct", "bulk", "under", "priority_stock", "scrap_jam", "mall_game"]
CSS = ("body{margin:0;background:#242220;color:#e8e2d8;font:17px/1.6 system-ui,sans-serif}main{max-width:820px;margin:auto;padding:24px 16px}"
       "a{color:#f0a13a}h1,h2{color:#ffe6c0;line-height:1.25}table{border-collapse:collapse;margin:12px 0}td,th{border-bottom:1px solid #5a544c;padding:4px 14px;text-align:right}"
       "th:first-child{text-align:left}textarea{width:100%;height:70px;background:#191715;color:#cfc8bc;border:1px solid #5a544c}img{max-width:100%}.go{display:inline-block;background:#f09a2c;color:#1d1a17;padding:10px 18px;text-decoration:none;font-weight:600}"
       "nav a{margin-right:14px}")


def words(code: str) -> dict[str, str]:
    """The plain texts of a language file (the few written as functions are not needed here), English for what it lacks."""
    text = (LANG / f"{code}.js").read_text(encoding="utf-8")
    return ({} if code == "en" else words("en")) | {k: json.loads(v) for k, v in re.findall(r'^  (\w+): ("(?:[^"\\]|\\.)*"),$', text, re.M)}


def _table(rows: list[list[str]]) -> str:
    out = []
    for i, row in enumerate(rows):
        cells = "".join(f"<{'th' if not i or not j else 'td'}>{escape(c)}</{'th' if not i or not j else 'td'}>" for j, c in enumerate(row))
        out.append(f"<tr>{cells}</tr>")
    return "<table>" + "".join(out) + "</table>"


def _tip(w: dict[str, str], tip: str) -> str:
    return f'<h2 id="{tip}">{escape(w[f"tip_{tip}_t"])}</h2>' + "".join(f"<p>{escape(p)}</p>" for p in w[f"tip_{tip}_b"].split("\n"))


def _page(code: str, codes: list[str], name: str, title: str, about: str, body: str) -> str:
    here = f"{SITE}guide/{code}/{name}.html"
    others = "".join(f'<link rel="alternate" hreflang="{c}" href="{SITE}guide/{c}/{name}.html"/>' for c in codes)
    data = {"@context": "https://schema.org", "@type": "TechArticle", "headline": title, "description": about, "inLanguage": code, "url": here,
            "isPartOf": {"@type": "WebSite", "name": "Blueprint Studio", "url": SITE}}
    return (f'<!DOCTYPE html>\n<html lang="{code}"><head><meta charset="utf-8"/><meta name="viewport" content="width=device-width, initial-scale=1"/>'
            f'<title>{escape(title)}</title><meta name="description" content="{escape(about)}"/><link rel="canonical" href="{here}"/>{others}'
            f'<script type="application/ld+json">{_json(data)}</script><style>{CSS}</style></head><body><main>'
            f'<nav><a href="../../">Blueprint Studio</a>' + ("" if name == "how" else f'<a href="how.html">{escape(how_page.load(code)["link"])}</a>')
            + "".join(f'<a href="../{c}/{name}.html">{c}</a>' for c in codes if c != code) + "</nav>"
            f'<h1>{escape(title)}</h1>{body}<p><a class="go" href="../../">Blueprint Studio</a></p></main></body></html>\n')


def _json(data: object) -> str:
    return json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")  # no text can close the script it stands in


def _power(w: dict[str, str], names: dict[str, str]) -> str:
    belts = [b for b in BELTS if b != "turbo-transport-belt"]
    fuels = ["wood", "coal", "solid-fuel", "rocket-fuel", "nuclear-fuel"]
    boilers = [[f"{names['boiler']} (1.8 MW)", *(names[b] for b in belts)]]
    boilers += [[names[f], *(f"{int(BELTS[b].items_per_sec * FUEL_MJ[f] / BOILER_MW + 1e-9)}" for b in belts)] for f in fuels]
    sun = [[w["pw_planet"], w["pw_tip_mix"], w["pw_tip_gives"]]]
    for planet in ("nauvis", "vulcanus", "gleba", "fulgora"):
        block = solar_tiles()[planet]["block"]  # type: ignore[index]
        sun.append([names.get(planet, planet.capitalize()), f"100 : {round(100 * len(block['accumulator']) / len(block['solar-panel']))}", f"{solar_mw(planet, 'block'):.1f} MW"])
    reactors = [[names["nuclear-reactor"], "MW"]] + [[str(n), str(160 * (n - 1))] for n in range(2, 17, 2)]  # two rows, every neighbour counted
    first, *rest = (_tip(w, t) for t in POWER)
    solar = f'<h2 id="solar">{escape(w["pw_tip"])}</h2>{_table(sun)}<p>{escape(w["pw_tip_all"])}</p>' + "".join(
        f"<p><b>{escape(names.get(p, p.capitalize()))}.</b> {escape(w[f'pw_worth_{p}'])}</p>" for p in ("nauvis", "vulcanus", "gleba", "fulgora"))
    return _table(boilers) + first + "".join(rest[:-1]) + rest[-1] + _table(reactors) + solar


def _plain(line: str) -> str:
    """One line of Markdown as text: links keep their words."""
    return escape(re.sub(r"[*`]", "", re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", line)))


def _examples() -> str:
    text = (ROOT / "examples" / "README.md").read_text(encoding="utf-8")
    out = []
    for part in text.split("\n## ")[1:]:
        title, _, body = part.partition("\n")
        key = re.search(r"\]\(([\w-]+)\.txt\)", body)
        shot = re.search(r"!\[[^\]]*\]\(\.\./screenshots/([\w.-]+)\)", body)
        lines = [ln for ln in body.split("\n") if ln.strip() and not ln.startswith(("![", "Blueprint:", "|"))]
        out.append(f"<h2>{escape(title.strip())}</h2>" + "".join(f"<p>{_plain(ln)}</p>" for ln in lines)
                   + (f'<img loading="lazy" src="../img/{shot[1]}" alt="Factorio blueprint: {escape(title.strip())}"/>' if shot else "")
                   + (f'<p><a href="../blueprints/{key[1]}.txt">Blueprint string</a></p>' if key else ""))
    return "".join(out)


def head(page: str) -> str:
    """The title, what the program is, and a text for those who run no JavaScript."""
    data = {"@context": "https://schema.org", "@type": "SoftwareApplication", "name": "Blueprint Studio", "applicationCategory": "GameApplication",
            "operatingSystem": "Any (browser), Windows", "url": SITE, "description": WHAT, "isAccessibleForFree": True, "license": "https://www.gnu.org/licenses/agpl-3.0.html",
            "offers": {"@type": "Offer", "price": "0", "priceCurrency": "USD"}, "sameAs": REPO, "featureList": CAN}
    metas = (f'<title>{TITLE}</title>\n<meta name="description" content="{escape(WHAT)}"/>\n<link rel="canonical" href="{SITE}"/>\n'
             f'<meta property="og:type" content="website"/><meta property="og:title" content="{TITLE}"/><meta property="og:description" content="{escape(WHAT)}"/>'
             f'<meta property="og:url" content="{SITE}"/><meta property="og:image" content="{SITE}guide/img/app.jpg"/><meta name="twitter:card" content="summary_large_image"/>\n'
             f'<script type="application/ld+json">{_json(data)}</script>')
    assert "<title>Blueprint Studio</title>" in page
    page = page.replace("<title>Blueprint Studio</title>", metas, 1)
    text = (f"<noscript><h1>{TITLE}</h1><p>{escape(WHAT)}</p><ul>" + "".join(f"<li>{escape(c)}</li>" for c in CAN)
            + '</ul><p><a href="guide/en/how.html">How it works</a>, <a href="guide/en/power.html">Power guide: boilers per belt, solar ratios, reactors</a>, <a href="guide/en/building.html">belts, inserters, modules and beacons</a>, '
            f'<a href="guide/en/examples.html">example blueprints measured in the game</a>, <a href="{REPO}">source code</a>. The program itself needs JavaScript.</p></noscript>\n')
    return re.sub(r"(<body[^>]*>\n?)", lambda m: m[1] + text, page, count=1)


GOOGLE = "google55598478e2e6e93b.html"  # Google Search Console looks for this file to see whose page it is; it has to stay


def add_words(out: Path) -> list[str]:
    """Writes the plain pages into the folder of the site; answers with their addresses."""
    codes = sorted((p.stem for p in LANG.glob("*.js")), key=lambda c: (c != "en", c))
    pages = []
    guide = out / "guide"
    for sub in ("img", "blueprints"):
        (guide / sub).mkdir(parents=True)
    for p in (ROOT / "screenshots").glob("*.jpg"):
        shutil.copy2(p, guide / "img" / p.name)
    for p in (ROOT / "examples").glob("*.txt"):
        shutil.copy2(p, guide / "blueprints" / p.name)

    def put(code: str, langs: list[str], name: str, title: str, about: str, body: str) -> None:
        (guide / code).mkdir(exist_ok=True)
        (guide / code / f"{name}.html").write_text(_page(code, langs, name, title, about, body), encoding="utf-8")
        pages.append(f"{SITE}guide/{code}/{name}.html")

    for code in codes:
        w, names = words(code), json.loads((ROOT / "web" / "data" / "names" / f"{code}.json").read_text(encoding="utf-8"))
        power = "Factorio power guide: boilers per belt, solar panel ratio, reactor layout" if code == "en" else f"Factorio 2.1 Space Age: {w['md_power']}"
        put(code, codes, "power", power, f"{w['tip_steam_row_t']}. {w['pw_tip']}. {w['tip_reactor_shape_t']}.", _power(w, names))
        build = "Factorio building guide: belts, inserters, modules and beacons" if code == "en" else f"Factorio 2.1 Space Age: {w['tips_g_prod']}"
        put(code, codes, "building", build, ". ".join(w[f"tip_{t}_t"] for t in BUILDING[:6]) + ".", "".join(_tip(w, t) for t in BUILDING))
        how = how_page.load(code)
        put(code, codes, "how", how["title"], how["about"], how_page.body(how, REPO))
    put("en", ["en"], "examples", "Factorio 2.1 Space Age example blueprints, each measured in the game",
        "Furnace rows, bioflux, foundries, Kovarex, a rocket silo and a mall: blueprint strings with the planned and the measured rate.", _examples())
    addresses = [SITE, *pages]
    (out / GOOGLE).write_text(f"google-site-verification: {GOOGLE}", encoding="utf-8")
    (out / "sitemap.xml").write_text('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
                                     + "".join(f"<url><loc>{a}</loc></url>\n" for a in addresses) + "</urlset>\n", encoding="utf-8")
    (out / "llms.txt").write_text(f"# Blueprint Studio\n\n> {WHAT}\n\n" + "".join(f"- {c}\n" for c in CAN) + f"\n## Pages\n- [The program]({SITE})\n- [How it works: from a wish to a tested blueprint]({SITE}guide/en/how.html)\n- [Power guide]({SITE}guide/en/power.html)\n"
                                  f"- [Building guide]({SITE}guide/en/building.html)\n- [Example blueprints with measured rates]({SITE}guide/en/examples.html)\n- [Source code, desktop version and MCP server]({REPO})\n", encoding="utf-8")
    return addresses
