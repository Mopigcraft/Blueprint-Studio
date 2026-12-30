"""A link to the settings (share.js) and the text of a report (report.js): their pure parts, run with node."""

from __future__ import annotations

import json
from urllib.parse import parse_qs, urlsplit

from test_page import LANGS, _node, _part, _read

KNOWN = """
const known = {products: new Set(["electronic-circuit", "iron-plate"]), items: new Set(["iron-plate", "copper-cable"]),
  options: {belt: ["transport-belt", "turbo-transport-belt"], furnace: ["stone-furnace"], planet: ["nauvis_main_bus"]}, rate: [0.05, 240]};
"""


def _link(code: str) -> object:
    return _node(_part("share.js", "a link to the settings") + KNOWN + code)


def test_a_link_brings_back_what_was_put_into_it() -> None:
    said = _link("""
const values = {product: "iron-plate", rate: 7.5, belt: "turbo-transport-belt", furnace: "stone-furnace", planet: "nauvis_main_bus",
  weaving: true, book: false, outside: ["iron-plate", "copper-cable"], speed: []};
console.log(JSON.stringify([decodeLink("#" + encodeLink(values), known), values]));
""")
    got, values = said
    assert got == {"values": values, "skipped": 0}


def test_a_broken_link_changes_nothing_or_only_what_is_known() -> None:
    said = _link("""
const full = encodeLink({product: "iron-plate", rate: 12});
const d = h => decodeLink(h, known);
console.log(JSON.stringify({
  none: [d(""), d("#tab"), d(null)],
  cut: [d("#" + full.slice(0, -1)), d("#" + full.slice(0, full.indexOf("rate=") + 6)), d("#set=1")],
  bad: [d("#set=abc&end=1"), d("#set=0&end=1")],
  newer: d("#set=3&product=iron-plate&end=1"),
  long: d("#set=1&x=" + "a".repeat(5000) + "&end=1"),
  odd: d("#set=1&product=<img src=x onerror=alert(1)>&rate=1e99&belt=wooden-belt&__proto__=1&constructor=2&toString=3"
    + "&weaving=yes&outside=iron-plate,__proto__&inserter=inserter&end=1"),
  rates: ["-1", "0", "241", "NaN", "Infinity", "0x10", " 8", "8/2", ""].map(r => "rate" in d(`#set=1&rate=${encodeURIComponent(r)}&end=1`).values),
  junk: d("#set=1&product=%E0%A4%A&%=&&==&end=1"),
  clean: ({}).polluted === undefined,
}));
""")
    assert said["none"] == [None, None, None]
    assert said["cut"] == [{"error": "cut"}] * 3
    assert said["bad"] == [{"error": "bad"}] * 2
    assert said["newer"] == {"error": "newer"} and said["long"] == {"error": "long"}
    assert said["odd"] == {"values": {"outside": ["iron-plate"]}, "skipped": 9}
    assert not any(said["rates"])
    assert said["junk"]["values"] == {} and said["clean"]


MODES = """
known.mall = {products: new Set(["transport-belt", "inserter", "pipe"]), items: new Set(["iron-plate", "iron-gear-wheel"]),
  options: {belt: ["transport-belt", "fast-transport-belt"], inserter: ["inserter"], machine: ["assembling-machine-2"],
    pole: ["medium-electric-pole"], chest: ["iron-chest"]},
  limits: {slots: [1, 48], fill: [1, 120], search: [0, 60], target: [0, 600]}};
"""


def _modes(code: str) -> object:
    """The pure part of share.js, with the lists, limits and check of power.js itself."""
    power = _read("power.js")
    power = power[:power.index("\npwTake(PREFS.power);")]
    return _node("const PREFS = {};\n" + power + _part("share.js", "a link to the settings") + KNOWN + MODES + """
const start = structuredClone(POWER.gear);
known.power = {kinds: PW_KINDS, take: kept => pwTake(kept, {...structuredClone(start), row: 0})};
""" + code)


def test_a_mall_link_brings_back_the_mall() -> None:
    said = _modes("""
const mall = {products: [{recipe: "inserter", slots: 4}, {recipe: "pipe", slots: 4}, {recipe: "transport-belt", slots: 2}],
  sources: {"iron-gear-wheel": "made", "iron-plate": "belt"}, touched: {fill_minutes: true},
  gear: {belt: "fast-transport-belt", inserter: "inserter", machine: "assembling-machine-2", pole: "medium-electric-pole",
    chest: "iron-chest", fill_minutes: 7.5, search_sec: 0, target_minutes: 90}};
const text = encodeLink(mallLink(mall, true), LINK_NEWEST);
console.log(JSON.stringify([decodeLink("#" + text, known), mall, text]));
""")
    got, mall, text = said
    assert got["mode"] == "mall" and got["skipped"] == 0
    assert got["values"] == {"products": mall["products"], "sources": mall["sources"], "gear": mall["gear"], "noRobots": True, "timed": True}
    assert text.startswith("set=2&mode=mall&p=inserter_pipe_transport-belt*2&s=4&") and "%" not in text


def test_a_mall_link_keeps_the_build_style() -> None:
    said = _modes("""
known.mall.options.layout = ["blocks", "strip", "wagon"];
const base = {products: [{recipe: "inserter", slots: 1}], sources: {}, touched: {},
  gear: {belt: "transport-belt", inserter: "inserter", machine: "assembling-machine-2", pole: "medium-electric-pole",
    chest: "iron-chest", fill_minutes: 10, search_sec: 0, target_minutes: 0}};
const round = layout => {
  const text = encodeLink(mallLink({...base, gear: {...base.gear, layout}}, false), LINK_NEWEST);
  return {text, got: decodeLink("#" + text, known)};
};
const bad = decodeLink("#set=2&mode=mall&p=inserter&layout=bogus&end=1", known);
console.log(JSON.stringify({wagon: round("wagon"), strip: round("strip"), blocks: round("blocks"), bad}));
""")
    assert "&layout=wagon&" in said["wagon"]["text"]
    assert said["wagon"]["got"]["skipped"] == 0 and said["wagon"]["got"]["values"]["gear"]["layout"] == "wagon"
    assert "&layout=strip&" in said["strip"]["text"]
    assert said["strip"]["got"]["skipped"] == 0 and said["strip"]["got"]["values"]["gear"]["layout"] == "strip"
    assert "layout=" not in said["blocks"]["text"]
    assert said["blocks"]["got"]["skipped"] == 0 and "layout" not in said["blocks"]["got"]["values"]["gear"]
    assert said["bad"]["skipped"] == 1 and "layout" not in said["bad"]["values"]["gear"]


def test_a_power_link_brings_back_every_kind() -> None:
    said = _modes("""
const changes = [
  {kind: "steam", mw: {steam: 55.5}, fuel: "solid-fuel", belt: "fast-transport-belt", row: 7,
    factory: {on: false, module: "speed-module", beacon: "speed-module-2", minutes: 30, own_power: false}},
  {kind: "steam", fuel: "coal", row: 0, longest: true},
  {kind: "solar", mw: {solar: 33}, planet: "vulcanus", block: 0, roboports: true},
  {kind: "solar", planet: "gleba", block: 4},
  {kind: "nuclear", mw: {nuclear: 320}},
  {kind: "fusion", mw: {fusion: 750}},
  {kind: "heating", mw: {heating: 80}, towerFuel: "rocket-fuel", belt: "express-transport-belt"},
  {kind: "heating", mw: {burn: 90}, burn: {on: true, top: true, fuel: "solid-fuel", items: {spoilage: 0.3333333333333333, jelly: 2}}},
  {kind: "heating", burn: {on: true, top: false, fuel: "rocket-fuel", items: {}}},
  {kind: "lightning", mw: {lightning: 12.34}, collector: true},
  {kind: "fuel", belts: 6, fullBelt: "turbo-transport-belt", factory: {module: "efficiency-module-3", beacon: "speed-module-3"}},
];
console.log(JSON.stringify(changes.map(change => {
  const g = structuredClone(start);
  for (const [k, v] of Object.entries(change)) g[k] = k === "mw" || k === "factory" ? {...g[k], ...v} : v;
  const sent = powerLink(g), got = decodeLink("#" + encodeLink(sent, LINK_NEWEST), known);
  // at the reader: other numbers everywhere, then the link
  const reader = {...structuredClone(start), row: 5};
  if (got.values.kind === "steam") reader.row = 0;
  pwTake(got.values, reader);
  return [got.skipped, sent, powerLink(reader)];
})));
""")
    for skipped, sent, back in said:
        assert skipped == 0 and back == sent, sent


def test_a_platform_link_brings_back_its_size() -> None:
    said = _modes("""
const sizes = {...known, platform: {sizes: [45, 75]}};
const back = h => decodeLink("#" + h, sizes);
console.log(JSON.stringify([back(encodeLink({mode: "platform", spm: 75}, LINK_NEWEST)), back("set=2&mode=platform&spm=60&end=1"), back("set=2&mode=platform&spm=75&x=1&end=1")]));
""")
    assert said == [{"mode": "platform", "values": {"spm": 75}, "skipped": 0}, {"error": "bad"}, {"mode": "platform", "values": {"spm": 75}, "skipped": 1}]


def test_a_hostile_link_of_a_mode_is_cut_down_to_what_is_known() -> None:
    said = _modes("""
const d = h => decodeLink("#set=2&" + h + "&end=1", known);
console.log(JSON.stringify({
  none: [d("x=1"), d("mode=own"), d("mode=__proto__"), d("mode=mall"), d("mode=power&kind=coal"), d("mode=power")],
  mall: d("mode=mall&p=inserter*49_<img>_pipe*2_pipe_constructor_transport-belt*1*1&sb=__proto___iron-plate&belt=rail"
    + "&shape=9&fill=0&search=1e1&target=601&bots=yes&s=0&__proto__=1"),
  power: d("mode=power&kind=solar&mw=1e9&planet=__proto__&block=3&roboports=2&fuel=uranium&row=501&__proto__=1&burn.items=nothing*1_jelly*999_x"),
  old: decodeLink("#set=1&product=iron-plate&mode=mall&end=1", known),
  cut: decodeLink("#set=2&mode=mall&p=pipe", known),
  clean: ({}).on === undefined,
}));
""")
    assert said["none"] == [{"error": "bad"}] * 6
    mall = said["mall"]["values"]
    assert mall["products"] == [{"recipe": "pipe", "slots": 2}] and mall["sources"] == {"iron-plate": "belt"} and mall["gear"] == {}
    assert said["mall"]["skipped"] == 13  # a shape in an old link is passed over in silence
    assert said["power"]["skipped"] == 9
    assert said["old"] == {"values": {"product": "iron-plate"}, "skipped": 1}
    assert said["cut"] == {"error": "cut"} and said["clean"]


def test_every_setting_of_a_search_has_its_place_in_a_link() -> None:
    page, share = _read("index.html"), _part("share.js", "a link to the settings")
    for field in ("selModulePreset", "selBelt", "selInserter", "selPole", "selQuality", "selTile", "selModules", "selLimit",
                  "selPatience", "chkWeaving", "chkSignposts", "chkLong", "chkBook", "chkLamps", "chkRoboports"):
        assert f'"{field}"' in share and f'id="{field}"' in page, field


def test_a_report_holds_no_paths_of_the_disk() -> None:
    paths = [r"C:\Users\Jan Kowalski\AppData\Roaming\Factorio\x.zip", r"d:/games/O'Brien/f.txt", r"'C:\\Users\\jan\\a.py'",
             r"\\server\jan\share", "/home/jan kowalski/.factorio/saves/a.zip", "/Users/jan/Library/x", "/tmp/bp-jan/run",
             "file:///C:/Users/jan/x.html", r"%APPDATA%\Factorio\jan.log", "~/jan/saves", "$HOME/jan", r"..\Users\jan\x",
             "[Errno 2] no file: '/var/lib/jan/x'"]
    said = _node(_part("report.js", "the text of a report") + f"""
const paths = {json.dumps(paths)};
console.log(JSON.stringify([paths.map(p => withoutPaths("could not open " + p)),
  withoutPaths('File "C:\\\\Users\\\\jan\\\\a.py", line 5, in run'),
  ["POST /api/sim/start gave 500", "8/s of 9/min", "https://github.com/Mopigcraft/Blueprint-Studio", "HTTP 404: not found"].map(withoutPaths)]));
""")
    cleaned, traceback, kept = said
    for path, out in zip(paths, cleaned):
        assert "jan" not in out.lower() and "brien" not in out.lower() and "[path]" in out, (path, out)
    assert traceback == 'File "[path]", line 5, in run'
    assert kept == ["POST /api/sim/start gave 500", "8/s of 9/min", "https://github.com/Mopigcraft/Blueprint-Studio", "HTTP 404: not found"]


def test_the_address_of_a_report_stays_short_enough() -> None:
    said = _node(_part("report.js", "the text of a report") + """
const short = issueAddress("A title & more", "line one\\n#two");
const long = "zażółć 🚂 ".repeat(3000);
console.log(JSON.stringify([short, issueAddress("t", long), long, issueAddress("x".repeat(5000), "half \\ud800 pair")]));
""")
    short, cut, long, odd = said
    query = parse_qs(urlsplit(short["url"]).query)
    assert urlsplit(short["url"]).path == "/Mopigcraft/Blueprint-Studio/issues/new"
    assert query == {"title": ["A title & more"], "body": ["line one\n#two"]} and short["rest"] == ""
    body = parse_qs(urlsplit(cut["url"]).query)["body"][0]
    note = "\n\n[Cut here"
    assert 6500 < len(cut["url"]) <= 7000 and note in body
    assert body.split(note)[0] + cut["rest"] == long
    assert len(odd["url"]) <= 7000


def test_the_scripts_are_served_and_worded_in_english_and_polish() -> None:
    from bp_studio.server import PAGE_FILES

    page = _read("index.html")
    for name in ("share.js", "report.js"):
        assert name in PAGE_FILES and f'src="/static/{name}?v=__V__"' in page
    keys = ["sh_copy", "sh_copied", "sh_copy_fail", "sh_ask", "sh_keep", "sh_skipped", "sh_bad", "sh_cut", "sh_long", "sh_newer",
            "sh_busy", "sh_ask_other", "sh_too_big", "rp_open", "rp_about", "rp_title", "rp_text", "rp_here", "rp_blueprint", "rp_cut", "rp_rest", "rp_copy", "rp_go"]
    assert "en" in LANGS and "pl" in LANGS
    for lang in ("en", "pl"):
        words = _read(f"lang/{lang}.js")
        assert not [k for k in keys if f"\n  {k}: " not in words], lang


def test_a_link_carries_every_product_of_the_line() -> None:
    said = _link("""
const d = more => decodeLink("#set=1&product=iron-plate&rate=8" + more + "&end=1", known).values;
const values = {product: "iron-plate", rate: 8, more: "electronic-circuit*2.5"};
console.log(JSON.stringify([
  decodeLink("#" + encodeLink(values), known), d(""), d("&more=iron-plate*2"), d("&more=electronic-circuit*999_x*1_electronic-circuit*3*4"),
]));
""")
    assert said[0] == {"values": {"product": "iron-plate", "rate": 8, "more": [{"recipe": "electronic-circuit", "rate": 2.5}]}, "skipped": 0}
    # an older link, and a second product that is the first one or nonsense: a line with one product
    assert said[1] == said[2] == said[3] == {"product": "iron-plate", "rate": 8}
