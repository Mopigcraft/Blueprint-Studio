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
  newer: d("#set=2&product=iron-plate&end=1"),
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
            "sh_busy", "rp_open", "rp_about", "rp_title", "rp_text", "rp_here", "rp_blueprint", "rp_cut", "rp_rest", "rp_copy", "rp_go"]
    assert "en" in LANGS and "pl" in LANGS
    for lang in ("en", "pl"):
        words = _read(f"lang/{lang}.js")
        assert not [k for k in keys if f"\n  {k}: " not in words], lang
