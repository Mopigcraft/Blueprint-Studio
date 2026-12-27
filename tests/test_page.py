"""The page itself: small parts of its scripts are run with node, its words and its HTML are read as text."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from bp_studio import smelting
from bp_studio.graph import production_graph
from bp_studio.models import MachinePreferences, StudioConfig

STATIC = Path(__file__).resolve().parents[1] / "src" / "bp_studio" / "static"
LANGS = sorted(p.stem for p in (STATIC / "lang").glob("*.js"))


def _read(name: str) -> str:
    return (STATIC / name).read_text(encoding="utf-8")


def _words(lang: str) -> str:
    return _read(f"lang/{lang}.js")


def _node(code: str) -> object:
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    run = subprocess.run([node, "-"], input=code, capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


def _part(script: str, name: str) -> str:
    text = _read(script)
    found = re.search(rf"// ---- {name} ----\n(.*?)// ---- end of {name} ----", text, re.S)
    assert found, f"{script} has no part called {name!r}"
    return found.group(1)


def _has(lang: str, *keys: str) -> None:
    for key in keys:
        assert re.search(rf"^\s*{key}:", _words(lang), re.M), f"{lang} lacks {key}"


def test_a_layout_below_its_goal_is_called_so() -> None:
    code = _part("page.js", "what a layout makes") + """
const rd = {target_items_per_sec: 5, variants: []};
const v = (more) => ({variant_id: "a", items_per_sec: 5, ...more});
const report = {...rd, oracle_report: {ok: true, results: [{variant_id: "a", real_items_per_sec: 3.15}]}};
const book = {...rd, book: [{variant_id: "a", total: 4, copies: 2}]};  // a block: two copies, 2/s each
console.log(JSON.stringify([
  [measured(rd, v({real_items_per_sec: 3.52, simulated_items_per_sec: 5})), shortOf(rd, v({real_items_per_sec: 3.52, simulated_items_per_sec: 5}))],
  [measured(report, v({})), shortOf(report, v({}))],
  [measured(rd, v({simulated_items_per_sec: 4.95})), shortOf(rd, v({simulated_items_per_sec: 4.95}))],
  [measured(rd, v({})), shortOf(rd, v({}))],
  [measured(rd, v({real_items_per_sec: 0})), shortOf(rd, v({real_items_per_sec: 0}))],
  [shortOf(book, {variant_id: "a", items_per_sec: 2, real_items_per_sec: 2})],
]));
"""
    assert _node(code) == [
        [{"rate": 3.52, "game": True}, "slow"],
        [{"rate": 3.15, "game": True}, "slow"],
        [{"rate": 4.95, "game": False}, ""],
        [None, ""],
        [{"rate": 0, "game": True}, "none"],
        [""],
    ]


@pytest.mark.parametrize("lang", LANGS)
def test_every_language_can_say_that_a_layout_is_too_slow(lang: str) -> None:
    _has(lang, "seal_slow", "seal_none", "rate_of", "copied_slow", "copied_none", "c_result_slow", "c_result_none",
         "short_note", "stages_measured", "best_slow")


def test_the_page_knows_what_is_made_on_aquilo() -> None:
    from bp_studio.catalog import RECIPES
    from bp_studio.planner import ONLY_FROM, planets_for

    code = _part("page.js", "made on Aquilo") + """
const v = (recipe, ...inputs) => ({stages: [{recipe_name: recipe}], raw_inputs_per_sec: Object.fromEntries(inputs.map(x => [x, 1]))});
console.log(JSON.stringify({recipes: AQUILO_RECIPES, fluids: AQUILO_FLUIDS, got: [
  onAquilo(v("cryogenic-science-pack")), onAquilo(v("lithium-plate", "lithium-brine")), onAquilo(v("electronic-circuit", "iron-plate"))]}));
"""
    said = _node(code)
    assert said["got"] == [True, True, False]
    # the two short lists of the page are the game's own facts
    assert sorted(said["recipes"]) == sorted(n for n, r in RECIPES.items() if r.listed and planets_for([n]) == ["aquilo"])
    there = {f for f, planet in ONLY_FROM.items() if planet == "aquilo"}
    for _ in range(3):  # and what nothing but those fluids gives (ammonia, from ammoniacal solution)
        for r in RECIPES.values():
            for name, *_, kind in r.results:
                makers = [m for m in RECIPES.values() if any(x[0] == name for x in m.results)]
                if kind == "fluid" and all(m.ingredients and all(i[0] in there for i in m.ingredients) for m in makers):
                    there.add(name)
    assert sorted(said["fluids"]) == sorted(there)


@pytest.mark.parametrize("lang", LANGS)
def test_every_language_warns_about_freezing(lang: str) -> None:
    _has(lang, "aquilo_cold")


def test_the_page_speaks_english_before_the_language_files_arrive() -> None:
    page, english = _read("index.html"), _words("en")
    for key, text in re.findall(r'data-i18n="(\w+)">([^<]+)<', page):
        word = re.search(rf'^\s*{key}: (".*"),?\s*$', english, re.M)
        assert word and json.loads(word[1]) == text, f"{key}: {text!r}"


# Words that speak of a test in the game, and so need other words where there is no game
GAME_WORDS = ["stage_3", "r_test", "rd_parts", "rd_cells", "rd_modules", "rd_test",
              "how_puzzle", "algo_winner", "n_too_slow", "sv_auto", "sv_empty", "op_book_d", "gain_bigger", "lg_line", "lg_test_ok",
              "lg_test_bad", "unmeasured"]


@pytest.mark.parametrize("lang", LANGS)
def test_every_language_has_words_for_a_page_without_the_game(lang: str) -> None:
    _has(lang, *(f"{k}_sim" for k in GAME_WORDS), "paste_how", "rate_changed")


def test_without_the_game_the_words_do_not_promise_it() -> None:
    code = _read("i18n.js").split("const MODULE_KIND")[0] + """
let catalog = null;
""" + _words("en") + """
const said = () => [t("r_test"), t("r_test") === I18N.en.r_test_sim, t("c_result") === I18N.en.c_result];
globalThis.window = {}; const desktop = said();
window.BP_WEB = {}; const browser = said();
console.log(JSON.stringify([desktop.slice(1), browser.slice(1)]));
"""
    code = 'globalThis.navigator = {language: "en"}; globalThis.document = {getElementById: () => null}; globalThis.localStorage = {getItem: () => null};\n' + code
    assert _node(code) == [[False, True], [True, True]]


def test_a_rate_that_will_not_be_taken_is_noticed() -> None:
    numbers = "const numLocale = () => 'pl-PL';\n" + _part("page.js", "numbers as people type them")
    code = numbers + _part("supplies.js", "a rate that is not taken") + """
console.log(JSON.stringify([["8", 1], ["2*3", 1], ["0", 1], ["abc", 1], ["100000", 1], ["3", 1 / 60], ["1", 1 / 60], ["0.01", 1 / 60]].map(([x, u]) => rateRefused(x, u))));
"""
    assert _node(code) == [False, False, True, True, True, False, False, True]


def test_numbers_can_be_typed_as_people_write_them() -> None:
    code = "let where = 'pl-PL'; const numLocale = () => where;\n" + _part("page.js", "numbers as people type them") + """
const all = xs => xs.map(x => calculate(x));
const polish = all(["5k", "20 K", "1,5k", "2M", "5 000", "5,000", "1,000,000", "3*1.2k", "1.1k", "10 000,5"]);
const power = ["5k", "5 GW", "2g", "500 kW", "500 MW"].map(x => calculate(x, MW_UNITS));
where = "en-US";
console.log(JSON.stringify([polish, power, all(["5,000", "1,5k", "0,125"]), all(["abc", "5q", "k", "", "0", "alert(1)"]), calculate("0", NUMBER_UNITS, true)]));
"""
    assert _node(code) == [[5000, 20000, 1500, 2e6, 5000, 5, 1e6, 3600, 1100, 10000.5], [5000, 5000, 2000, 0.5, 500], [5000, 1500, 0.125], [None] * 6, 0]


TOUCH_WORDS = ["empty_1", "ml_legend"]


@pytest.mark.parametrize("lang", LANGS)
def test_a_finger_is_not_told_of_a_wheel_or_keys(lang: str) -> None:
    _has(lang, *(f"{k}_touch" for k in TOUCH_WORDS))
    for key in TOUCH_WORDS:
        line = re.search(rf"^\s*{key}_touch: .*$", _words(lang), re.M)
        assert line and "W, A, S, D" not in line[0] and "W、A" not in line[0]


def test_touch_picks_the_words_for_a_finger() -> None:
    code = _read("i18n.js").split("const MODULE_KIND")[0] + """
let catalog = null;
""" + _words("en") + """
const said = () => t("empty_1") === I18N.en.empty_1_touch;
globalThis.window = {matchMedia: () => ({matches: false})}; const mouse = said();
window.matchMedia = () => ({matches: true});
console.log(JSON.stringify([mouse, said()]));
"""
    code = 'globalThis.navigator = {language: "en"}; globalThis.document = {getElementById: () => null}; globalThis.localStorage = {getItem: () => null};\n' + code
    assert _node(code) == [False, True]


def test_a_phone_leaves_the_drawing_most_of_its_width() -> None:
    code = _part("results.js", "the room beside a drawing") + """
console.log(JSON.stringify([360 - 2 * sideRoom(360), sideRoom(1024), sideRoom(1440)]));
"""
    left, mid, wide = _node(code)
    assert left >= 180 and mid == wide == 150


def test_on_a_phone_the_cards_scroll_and_the_copy_menu_is_not_cut() -> None:
    phone = _read("app.css").split("/* ---- Phones:")[1]
    assert re.search(r"#pathCards \{[^}]*overflow: auto", phone)
    assert re.search(r"#copyMenu \{ position: fixed", phone)
    assert re.search(r"min-height: 44px", phone)


def test_the_four_answers_hold_only_what_they_say() -> None:
    app = _read("gear.js")
    sets = re.search(r"const READY_SETS = (\{.*?\n\});", app, re.S)[1]
    code = f"const READY_SETS = {sets};\n" + _part("gear.js", "what the player has") + """
console.log(JSON.stringify(Object.fromEntries(Object.entries(HAVE).map(([k, h]) => [k, {gear: h.values || READY_SETS[h.set], rate: h.rate || null}]))));
"""
    have = _node(code)
    assert have["start"] == {"gear": ["none", "assembling-machine-1", "assembling-machine-1", "chemical-plant", "assembling-machine-1",
                                      "transport-belt", "inserter", "small-electric-pole", "normal", "stone-furnace"], "rate": 1}
    assert [have[k]["gear"][-1] for k in ("mid", "late", "space")] == ["steel-furnace", "electric-furnace", "electric-furnace"]
    space_age = {"foundry", "electromagnetic-plant", "cryogenic-plant", "turbo-transport-belt", "stack-inserter"}
    for key in ("start", "mid", "late"):
        assert not space_age & set(have[key]["gear"]), key
        assert have[key]["rate"] == (1 if key == "start" else None)
    assert {"foundry", "turbo-transport-belt", "stack-inserter"} <= set(have["space"]["gear"])


@pytest.mark.parametrize("lang", LANGS)
def test_every_language_can_speak_of_furnaces(lang: str) -> None:
    _has(lang, "furnace_lbl", "furnace_coal", "furnace_full", "furnace_more", "err_fuel")


def test_the_page_translates_what_the_furnace_rows_say() -> None:
    said = re.search(r"const fuel = /(.+?)/\.exec", _read("supplies.js"))[1]
    cfg = StudioConfig(target_recipe="iron-plate", target_items_per_sec=240, belt_tier="transport-belt",
                       machines=MachinePreferences(furnace="stone-furnace"))
    with pytest.raises(ValueError) as refused:
        smelting.rows_for(cfg)
    assert re.match(said, str(refused.value))


def test_the_diagram_shows_the_coal_of_the_furnaces() -> None:
    cfg = StudioConfig(target_recipe="iron-plate", target_items_per_sec=10, machines=MachinePreferences(furnace="stone-furnace"))
    v = smelting.rows_for(cfg)
    assert v is not None
    graph = production_graph(v)
    assert {(e["item"], e["rate"]) for e in graph["edges"]} == {(k, round(r, 3)) for k, r in v.raw_inputs_per_sec.items()}


def test_a_card_names_the_machine_and_belt_of_its_layout() -> None:
    code = _part("results.js", "the gear of a layout") + """
const m = name => ({name, role: "primary", recipe: "x"});
console.log(JSON.stringify(gearOf({entities: [m("assembling-machine-2"), m("assembling-machine-2"), m("foundry"),
  {name: "fast-underground-belt", role: "in_belt"}, {name: "fast-transport-belt", role: "in_belt"}]})));
"""
    assert _node(code) == ["assembling-machine-2", "fast-transport-belt"]


@pytest.mark.parametrize("lang", LANGS)
def test_every_language_asks_what_the_player_has(lang: str) -> None:
    _has(lang, "wl_have", "wl_start", "wl_start_d", "wl_mid", "wl_mid_d", "wl_late", "wl_late_d", "wl_space", "wl_space_d")


def test_a_result_is_held_to_the_goal_asked_for_not_to_a_rate_written_over_the_plan() -> None:
    code = _part("page.js", "what a layout makes") + """
const slow = {variant_id: "p", items_per_sec: 3.525, real_items_per_sec: 3.525};  // the engine writes the measured rate over the plan
const rd = {target_items_per_sec: 5, variants: [slow]};
const piece = {variant_id: "q", items_per_sec: 1, real_items_per_sec: 1, repeat: {most: 4}};
const step = {variant_id: "s", items_per_sec: 2.5, real_items_per_sec: 2.5};
console.log(JSON.stringify([shortOf(rd, slow), shortOf({...rd, variants: [piece]}, piece), shortOf(rd, step),
  shortOf({...rd, variants: [{variant_id: "r"}]}, {variant_id: "r", items_per_sec: 4.999, real_items_per_sec: 4.95})]));
"""
    assert _node(code) == ["slow", "", "", ""]


def test_the_algorithms_window_uses_the_same_threshold_as_the_cards() -> None:
    flow = _read("flow.js")
    assert "0.97" not in flow and "measured(sim, top)" in flow and "simPasses(made.rate, need)" in flow


@pytest.mark.parametrize("lang", LANGS)
def test_the_note_names_the_column_and_the_block(lang: str) -> None:
    _has(lang, "copied_slow_block", "copied_none_block")
    column = re.search(r'^\s*th_act: "(.*?)",', _words(lang), re.M)[1]
    assert column in re.search(r"^\s*stages_measured: .*$", _words(lang), re.M)[0]


def test_a_tab_writes_only_the_settings_it_changed_itself() -> None:
    code = _part("settings.js", "settings of two tabs") + """
const start = {rate: 8, gear_sets: {}, mall: {mode: "line", products: []}};
const other = {rate: 8, gear_sets: {Vulcanus: ["a"]}, mall: {mode: "line", products: ["x"]}};  // another tab wrote this
const mine = {rate: 12, gear_sets: {}, mall: {mode: "mall", products: []}};
console.log(JSON.stringify([
  mergePrefs(start, mine, other),
  mergePrefs(other, {...other, gear_sets: {}}, {...other, gear_sets: {Vulcanus: ["a"], Gleba: ["b"]}}).gear_sets,  // removed here
  mergePrefs(other, other, {rate: 8, gear_sets: {}}).gear_sets,  // removed in the other tab
  mergePrefs(other, {...other, gear_sets: {Vulcanus: ["a"], Gleba: ["b"]}}, {}).gear_sets,  // nothing kept yet
]));
"""
    merged, removed_here, removed_there, fresh = _node(code)
    assert merged == {"rate": 12, "gear_sets": {"Vulcanus": ["a"]}, "mall": {"mode": "mall", "products": ["x"]}}
    assert removed_here == {"Gleba": ["b"]}
    assert removed_there == {}
    assert fresh == {"Vulcanus": ["a"], "Gleba": ["b"]}


def test_a_saved_book_opens_on_the_block_that_was_shown() -> None:
    code = _part("results.js", "the layout on screen") + """
let activeVariantIdx = 2, activeSnap = null, activeStep = null, stepLayouts = {};
const openedSave = {variants: ["one", "two", "three"]};
const shownSim = () => openedSave;
const picked = activeLayout();
activeVariantIdx = 7;  // an old save, or a number that no longer fits
console.log(JSON.stringify([picked, activeLayout()]));
"""
    assert _node(code) == ["three", "one"]
    assert "savedBlocks[s.id] || 0" in _read("saves.js") and "save_blocks: savedBlocks" in _read("settings.js")


def test_the_test_copy_is_of_the_shown_layout() -> None:
    code = _part("saves.js", "where the test copy is made") + """
const a = {entities: [1]}, b = {entities: [2]}, sim = {sim_id: "s", version: 4, variants: [a, b]};
const save = {save: {id: "kept 1"}};
console.log(JSON.stringify([
  testPlace(null, sim, b, 1, "pl"),
  testPlace(null, sim, {entities: [2]}, 0, "en"),  // a step of the search that is the second result
  testPlace(null, sim, {entities: [3]}, 0, "en"),  // a step or a moment that is none of the results
  testPlace(save, sim, b, 1, "en"),
]));
"""
    assert _node(code) == ["/api/sim/s/test/1?version=4&lang=pl", "/api/sim/s/test/1?version=4&lang=en", "", "/api/saves/kept%201/test/1"]
    _has("en", "cp_test_later")
    _has("pl", "cp_test_later")


def test_a_save_that_fails_is_said() -> None:
    for lang in LANGS:
        _has(lang, "nosave_work", "nosave_settings", "nosave_change")
    assert 'id="saveWarn"' in _read("index.html")
    part = _part("settings.js", "a save that failed")
    code = """
const box = {dataset: {}, firstElementChild: {}, parentElement: null, classes: new Set(),
  classList: {add: c => box.classes.add(c), remove: c => box.classes.delete(c)}, offsetWidth: 1};
const document = {body: {append: () => { box.parentElement = document.body; }}, querySelector: () => null, addEventListener: () => {}};
const el = () => box, t = k => k, window = {};
""" + part + """
const seen = [], open = () => seen.push(box.classes.has("open") ? box.firstElementChild.textContent : "");
notSaved("nosave_work"); open();
savedAgain("nosave_settings"); open();  // another kind worked: this one is still not saved
savedAgain("nosave_work"); open();
notSaved("nosave_settings"); closeSaveWarn(); notSaved("nosave_settings"); open();  // closed by the reader: not again
savedAgain("nosave_settings"); notSaved("nosave_settings"); open();
console.log(JSON.stringify(seen));
"""
    assert _node(code) == ["nosave_work", "nosave_work", "", "", "nosave_settings"]


# ---- the browser version (web/) ----

def test_each_stop_in_the_browser_ends_only_its_own_search() -> None:
    code = _part("../../../web/bridge.js", "stop") + """
let current = null, pool = [], ended = [];
const run = kind => { pool = [{worker: {terminate: () => ended.push(kind)}}]; current = {kind, finish: () => { current = null; }}; };
const seen = [];
for (const [kind, path] of [["sim", "/api/mall/job/a/stop"], ["sim", "/api/own/job/a/stop"], ["mall", "/api/sim/x/stop"],
                            ["sim", "/api/sim/x/stop"], ["mall", "/api/mall/job/a/stop"], ["own", "/api/own/job/a/stop"]]) {
  run(kind); stopFor(path); seen.push(current === null);
}
console.log(JSON.stringify([seen, ended]));
"""
    assert _node(code) == [[False, False, False, True, True, True], ["sim", "mall", "own"]]
    assert "kind" in _read("../../../web/py-worker.js")


def test_files_the_browser_could_not_keep_are_told() -> None:
    part = _part("../../../web/bridge.js", "kept files")
    code = """
const told = [], window = {dispatchEvent: e => told.push(e.detail)};
class CustomEvent { constructor(type, o) { this.type = type; this.detail = o.detail; } }
let fails = false;
const indexedDB = {open: () => {
  const r = {};
  r.result = {transaction: () => { const tx = {objectStore: () => ({put: () => {}, delete: () => {}}), error: new Error("no room")};
    setTimeout(() => (fails ? tx.onabort : tx.oncomplete)(), 0); return tx; }};
  setTimeout(() => r.onsuccess(), 0); return r;
}};
console.warn = () => {};
""" + part + """
(async () => {
  const got = [await keep([["/home/web/saves/a.json", 1]], [])];
  fails = true;
  got.push(await keep([["/home/web/settings.json", 1]], []), await keep([["/home/web/saves/a.json", 1], ["/home/web/settings.json", 1]], []));
  console.log(JSON.stringify([got, told]));
})();
"""
    assert _node(code) == [[True, False, False], ["nosave_settings", "nosave_work"]]


def test_a_too_slow_block_of_a_book_is_not_green() -> None:
    # 8/s from two copies, the game measured 3/s a copy and the plan of the layout got that number written over it
    code = _part("page.js", "what a layout makes") + """
const rd = {target_items_per_sec: 5, variants: [{variant_id: "a"}], book: [{variant_id: "a", total: 8, copies: 2}]};
const v = real => ({variant_id: "a", items_per_sec: real, real_items_per_sec: real});
console.log(JSON.stringify([goalOf(rd, v(3)), shortOf(rd, v(3)), shortOf(rd, v(3.95)), goalOf({...rd, book: null}, v(3))]));
"""
    assert _node(code) == [4, "slow", "", 5]


def test_the_question_waits_until_answered_and_the_answer_is_kept() -> None:
    code = _part("gear.js", "what the player has") + """
console.log(JSON.stringify([
  rateForHave("start", 8, undefined),  // a beginner: 1/s, the old rate remembered
  rateForHave("mid", 1, 8),            // the answer changed: the rate comes back
  rateForHave("mid", 3, 8),            // the player chose a rate since: it stays
  rateForHave("late", 17, undefined),
  [somebodyToAsk({}), somebodyToAsk({ask: 1, gear: {}, product: "x"}), somebodyToAsk({gear: {}}), somebodyToAsk({ask: 0})],
]));
"""
    assert _node(code) == [{"rate": 1, "kept": 8}, {"rate": 8}, {"rate": 3}, {"rate": 17}, [True, True, False, False]]
    app = _read("settings.js")
    for kept in ("have: PREFS.have", "have_rate: PREFS.have_rate", "panels_taken:", "ask: PREFS.welcome ? undefined : PREFS.ask"):
        assert kept in app, kept
    for lang in LANGS:
        _has(lang, "wl_skip", "wl_replaces", "wl_replaced", "wl_undo")


def test_a_report_has_the_address_of_the_settings() -> None:
    # 1.5.6: report.js called a function that share.js no longer had, and the window never opened
    assert "${linkAddress()}" in _read("report.js")
    code = """
const LINK = "https://example.org/", linkPage = () => LINK, linkText = () => "set=1&end=1", location = {};
""" + re.search(r"^const linkAddress = .*$", _read("share.js"), re.M)[0] + "\nconsole.log(JSON.stringify(linkAddress()));"
    assert _node(code) == "https://example.org/#set=1&end=1"


def test_on_a_phone_a_finger_scrolls_and_no_window_leaves_the_screen() -> None:
    css = _read("app.css")
    assert re.search(r"body\.mode-mall #bpCanvas \{ touch-action: pan-y", css)
    assert re.search(r"@media \(pointer: coarse\) \{ \.ml-src \{ touch-action: pan-y", css)
    assert re.search(r'pointerType === "touch"\) return;', _read("mall.js"))  # a swipe must not paint the sources
    low = css.split("@media (max-width: 760px), (max-height: 520px) {\n    .layers")[1].split("\n  }")[0]
    assert "overflow-y: auto" in low and "#dlgChart { max-height: calc(100dvh - 72px)" in low
    assert re.search(r"@media \(max-height: 460px\) and \(max-width: 760px\) \{\s*\.stage \.view \{ opacity: 0", css)
    assert re.search(r"html \{ height: 100%; overflow: hidden", css)


def test_a_phone_lying_down_and_a_small_tablet() -> None:
    css = _read("app.css")
    low = css.split("/* ---- Low windows:")[1]
    assert re.search(r"@media \(max-height: 520px\)", low)
    assert re.search(r"\.rail \{[^}]*overflow-y: auto", low)  # the panel scrolls as one, so the cards keep their height
    assert re.search(r"#copyMenu \{ position: fixed", low)
    phone = css.split("/* ---- Phones:")[1]
    assert re.search(r"\.split > \.btn:first-child \{[^}]*white-space: normal", phone)  # "Copied" is not cut
    assert ".notes { max-height" not in phone and re.search(r"\.rail-actions \{ position: sticky", phone)  # notes are read whole: the panel scrolls, its buttons stay
    code = _part("results.js", "the room beside a drawing") + """
console.log(JSON.stringify([414 < NARROW_PX, 528 < NARROW_PX]));
"""
    assert _node(code) == [True, False]  # at 768 px the drawing is 528 wide and keeps the belt shares


def test_undo_of_an_answer_takes_the_mall_back_too() -> None:
    part = _part("mall.js", "undo of an answer")
    code = """
const MALL = {gear: {machine: "assembling-machine-2", belt: "transport-belt", chest: "iron-chest"}, touched: {belt: true}, built: 1, check: 1};
const ML_HAVE = {start: {machine: "assembling-machine-1", belt: "transport-belt"}};
const document = {body: {classList: {contains: () => false}}};
""" + part + """
const was = mlGearNow();
MALL.gear = {machine: "assembling-machine-1", belt: "fast-transport-belt", chest: "steel-chest"};  // the answer, then own picks
mlGearBack(was);
console.log(JSON.stringify([MALL.gear, MALL.built]));
"""
    assert _node(code) == [{"machine": "assembling-machine-2", "belt": "fast-transport-belt", "chest": "steel-chest"}, None]
    assert "mall: mlGearNow()" in _read("gear.js") and "mlGearBack(was.mall)" in _read("gear.js")


def test_two_tabs_that_change_different_fields_of_gear_keep_both() -> None:
    code = _part("settings.js", "settings of two tabs") + """
const start = {gear: {belt: "a", arm: "a"}, sources: {iron: "auto", oil: "auto"}};
const theirs = {gear: {belt: "b", arm: "a"}, sources: {iron: "ore", oil: "auto"}};  // the other tab wrote this
const mine = {gear: {belt: "a", arm: "c"}, sources: {iron: "auto", oil: "pipe"}};
const set = {gear: {belt: "a", arm: "c"}, sources: {iron: "auto", oil: "auto"}};
console.log(JSON.stringify([mergePrefs(start, mine, theirs), mergeWhole(mergePrefs(start, set, theirs), set, ["gear"])]));
"""
    both, applied = _node(code)
    assert both == {"gear": {"belt": "b", "arm": "c"}, "sources": {"iron": "ore", "oil": "pipe"}}
    assert applied == {"gear": {"belt": "a", "arm": "c"}, "sources": {"iron": "ore", "oil": "auto"}}


def test_a_set_of_gear_picked_by_hand_renews_the_notes_about_it():
    """The notes about machines and quality modules stayed as they were for the gear before the click."""
    app = "".join(_read(n) for n in ("page.js", "gear.js", "supplies.js", "search.js", "results.js", "settings.js", "saves.js", "app.js"))
    picked = app[app.index("function gearPicked("):app.index("function gearChanged(")]
    assert "refreshSupplyPreview(false)" in picked and "renderQualityNote()" in picked
    assert "onclick = () => useGear(" not in app and "onclick = () => useReady(" not in app


def test_the_arrow_of_an_exit_on_the_left_points_out() -> None:
    """The surplus of a Kovarex block leaves on the left; it was drawn as something the player has to bring."""
    from bp_studio.models import StudioConfig
    from bp_studio.module_search import whole_patterns
    from bp_studio.server import _serialize_variant

    ends = []
    for recipe, rate in (("kovarex-enrichment-process", 0.1), ("coal-liquefaction", 60)):
        cfg = StudioConfig(target_recipe=recipe, target_items_per_sec=rate, beacon_strategy="none")
        v = _serialize_variant(whole_patterns(cfg)[0], cfg)
        ends.append({"v": {k: v[k] for k in ("stages", "raw_inputs_per_sec", "byproducts_per_sec")}, "items": [*v["raw_inputs_per_sec"], "|".join(v["raw_inputs_per_sec"]), v["stages"][-1]["item_name"], *v["byproducts_per_sec"]]})
    code = _part("canvas.js", "what leaves") + f"""
const plain = {{raw_inputs_per_sec: {{nutrients: 1}}, stages: [{{item_name: "nutrients"}}]}};
console.log(JSON.stringify([...{json.dumps(ends)}.map(b => b.items.map(i => leavesHere(b.v, i, true))),
  [leavesHere(plain, "nutrients", true), leavesHere(plain, "nutrients", false), leavesHere({{}}, "x", true), leavesHere({{}}, "x", false)]]));
"""
    assert _node(code) == [[False, False, True], [False, False, False, True, True, True], [False, True, False, True]]


def test_who_types_kovarex_finds_it() -> None:
    """It is one more way to uranium-235, hidden behind that card: the search for its name showed an empty list."""
    code = 'const recName = r => ({"kovarex": "Wzbogacanie", "uranium": "Uran-235"})[r.name] || r.name;\n' + _part("supplies.js", "product search") + """
const R = [{name: "uranium", product: "uranium-235", display_name: "Uranium 235"}, {name: "kovarex", product: "uranium-235", display_name: "Kovarex Enrichment", main: "uranium"}];
console.log(JSON.stringify(["kovarex", "wzbog", "uran", "", "iron"].map(q => namedWay(R[1], q, R))));
"""
    assert _node(code) == [True, True, False, False, False]


@pytest.mark.parametrize("lang", LANGS)
def test_every_language_has_rocket_unit_and_materials_label(lang: str) -> None:
    _has(lang, "unit_rocket", "materials_lbl")


@pytest.mark.parametrize("lang", LANGS)
def test_every_language_has_lamps_option_and_mall_has_no_innerhtml(lang: str) -> None:
    _has(lang, "add_lamps", "add_lamps_tip")
    assert "innerHTML" not in _read("mall.js")


@pytest.mark.parametrize("lang", LANGS)
def test_every_language_has_the_words_of_1_4_2(lang: str) -> None:
    import re

    _has(lang, "add_roboports", "add_roboports_tip", "opt_iron_melt", "opt_copper_melt", "nauvis_molten_bus", "md_power", "md_power_d",
         *(f"pw_{kind}{end}" for kind in ("steam", "solar", "nuclear", "fusion") for end in ("", "_d", "_note") if kind + end != "solar_note"))
    used = set(re.findall(r'"(pw_\w+)"', _read("power.js") + _read("index.html")))
    assert len(used) > 12
    _has(lang, *used)
    assert "innerHTML" not in _read("power.js")
    more = re.search(r"const FL_MORE = \[(.*?)\]", _read("flow.js"))
    assert more
    names = re.findall(r'"(\w+)"', more[1])
    _has(lang, "fm_title", *(f"fm_{n}{end}" for n in names for end in ("", "_d")))


def test_settings_keep_own_prefs_and_saves_restore_furnace() -> None:
    settings = _read("settings.js")
    saves = _read("saves.js")
    assert "ownPrefs" in settings
    assert "c.machines.furnace" in saves


def test_web_service_worker_caches_and_bridge_versions_workers() -> None:
    root = STATIC.parents[2]
    sw = (root / "web" / "sw.js").read_text(encoding="utf-8")
    bridge = (root / "web" / "bridge.js").read_text(encoding="utf-8")
    assert "caches.open" in sw and "[a-z0-9_-]+" in sw
    assert "web/engine-worker.js?v=" in bridge and "web/py-worker.js?v=" in bridge
    assert "setInterval(pump" not in bridge


def test_results_and_graph_localize_item_and_machine_names() -> None:
    page = _read("page.js")
    results = _read("results.js")
    assert "itemName(n.item)" in page and "entName(n.machine)" in page
    assert "itemName(s.recipe_name)" in results and "entName(s.machine_name)" in results
    assert "materialsBox" in results


def test_heat_pipes_join_where_the_game_does_and_pictures_keep_their_shape() -> None:
    """The heat pipes of a plant end at the machines they feed, and a long machine's picture was stretched to its size."""
    from bp_studio.power_plants import build_plant

    plant = [e.model_dump(mode="json") for e in build_plant("nuclear", 480).variant.entities]
    code = "const DIR_VEC = {0: [0, -1], 4: [1, 0], 8: [0, 1], 12: [-1, 0]};\n" + _part("canvas.js", "heat and long machines") + f"""
const plant = {json.dumps(plant)}, pipes = new Set(plant.filter(e => e.name === "heat-pipe").map(e => `${{e.x}},${{e.y}}`));
const met = e => heatOpenings(e).filter(([x, y, dx, dy]) => pipes.has(`${{x + dx}},${{y + dy}}`)).length;
const least = name => Math.min(...plant.filter(e => e.name === name).map(met));
const turned = [0, 4, 8, 12].map(direction => heatOpenings({{name: "heat-exchanger", x: 0, y: 0, width: direction % 8 ? 2 : 3, height: direction % 8 ? 3 : 2, direction}})[0]);
console.log(JSON.stringify([least("heat-exchanger"), least("nuclear-reactor"), turned, iconBox(0, 0, 90, 150, 4), iconBox(0, 0, 90, 90, 4)]));
"""
    exchanger, reactor, turned, long, square = _node(code)
    assert exchanger == 1 and reactor > 0
    assert turned == [[1, 1, 0, 1], [0, 1, -1, 0], [1, 0, 0, -1], [1, 1, 1, 0]]  # the middle of the back, whichever way it stands
    assert long == [4, 34, 82, 82] and square == [4, 4, 82, 82]


@pytest.mark.parametrize(("kept", "opens"), [("base", "choice"), ("power", "power")])
def test_a_kept_mode_that_is_gone_shows_the_choice(kept: str, opens: str) -> None:
    """A browser that was left in the first base, a mode until 1.5.4, keeps its name in the settings."""
    code = f"""
const PREFS = {{mall: {{mode: "{kept}"}}, base: {{kind: "kit"}}}};
let opened = "";
const el = () => ({{}}), t = k => k, pickMode = mode => opened = mode, showModePick = () => opened = "choice";
""" + _read("start.js") + "console.log(JSON.stringify(opened));"
    assert _node(code) == opens


def test_picture_of_a_long_machine_is_turned_the_way_it_stands() -> None:
    """The picture of a fusion generator already lies (in at the left, out at the right): it is turned when the machine stands."""
    code = "const DIR_VEC = {0: [0, -1], 4: [1, 0], 8: [0, 1], 12: [-1, 0]};\n" + _part("canvas.js", "heat and long machines") + """
const turns = (name, w, h) => [0, 4, 8, 12].map(direction => Math.round(2 * iconTurn({name, direction, width: direction % 8 ? h : w, height: direction % 8 ? w : h}) / Math.PI));
console.log(JSON.stringify([turns("fusion-generator", 3, 5), turns("steam-turbine", 3, 5), turns("boiler", 3, 2), turns("fusion-reactor", 6, 6)]));
"""
    generator, turbine, boiler, square = _node(code)
    assert generator == [-1, 0, 1, 0]  # quarters of a turn: plasma comes in from behind
    assert turbine == [0, 1, 0, 3] and boiler == [0, 1, 0, 3] and square == [0, 0, 0, 0]
