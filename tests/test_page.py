"""The page itself: small parts of its scripts are run with node, its words and its HTML are read as text."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from bp_studio import smelting
from bp_studio.catalog import BELTS, INSERTERS, MODULE_PRESET_INFO, POLES
from bp_studio.models import QualityTier, TileMode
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
    """In the page's words; only English and Polish have to have them all, the page shows English for what another language lacks."""
    text = _words(lang) + ("" if lang in ("en", "pl") else _words("en"))
    for key in keys:
        assert re.search(rf"^\s*{key}:", text, re.M), f"{lang} lacks {key}"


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


@pytest.mark.parametrize("lang", LANGS)
def test_every_language_leads_to_the_generator_of_solid_fuel(lang: str) -> None:
    _has(lang, "ot_title", "ot_what", "ot_oil", "ot_stay", "ot_go")


def test_the_rate_goes_along_to_the_generator_of_solid_fuel() -> None:
    page = (STATIC / "power.js").read_text(encoding="utf-8")
    code = page[page.index("const OWN_TAB"):page.index('el("btnOwnTab")')] + """
const opened = []; const openDlg = id => opened.push(id); const moreProducts = [];
const PW_FULL = [1, 2, 3, 4, 6, 8], PW_BELTS = {slow: 15, fast: 30, express: 45};
const el = () => ({options: Object.keys(PW_BELTS).map(value => ({value}))});
offerOwnTab("solid-fuel-from-petroleum-gas"); offerOwnTab("solid-fuel-from-ammonia"); offerOwnTab("electronic-circuit");
console.log(JSON.stringify([opened, ...[8, 30, 31, 50, 9999].map(r => { const b = pwBeltsFor(r); return [b.belts, b.belt]; })]));
"""
    assert _node(code) == [["dlgOwnTab"], [1, "slow"], [1, "fast"], [1, "express"], [2, "fast"], [8, "express"]]


def test_a_product_brought_back_by_the_page_leads_to_its_generator_too() -> None:
    """The window opens on a click in the list; last time's product, a saved one or one from a link gets a note instead."""
    page = _read("power.js")
    code = page[page.index("const OWN_TAB"):page.index("// The fewest full belts")] + """
const moreProducts = []; const seen = {}; const el = id => ({classList: {toggle: (c, on) => { seen[id] = [c, on]; }}});
const out = ["solid-fuel-from-light-oil", "electronic-circuit"].map(r => { noteOwnTab(r); return seen.ownTabNote; });
console.log(JSON.stringify(out));
"""
    assert _node(code) == [["on", True], ["on", False]]
    badge = _read("page.js")
    assert "noteOwnTab(" in badge[badge.index("function setTargetBadge"):][:500]  # every way to choose a product goes through it


def test_every_endless_loop_stops_for_calm_motion() -> None:
    """The page's calm rule makes animations 1 ms long: an endless one then flickers, unless it is turned off."""
    css = re.sub(r"/\*.*?\*/", "", _read("app.css"), flags=re.S)
    looping = [s.strip() for s, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css) if re.search(r"animation[^;]*\binfinite\b", body)]
    assert looping
    def stopped(part: str) -> str:
        rules = re.findall(r"([^{}]+)\{[^{}]*\banimation: none\b[^{}]*\}", part)
        return " ".join(" ".join(r.split()) for r in rules)
    # by the setting, and by the system's wish for less motion
    calm = stopped("".join(line for line in css.splitlines(True) if "html.calm" in line))
    reduced = stopped("".join(re.findall(r"@media \(prefers-reduced-motion: reduce\) \{((?:[^{}]*\{[^{}]*\})*)\s*\}", css)))
    for selector in looping:
        # .cogs .small is a cog too
        name = ".cogs .cog" if selector == ".cogs .small" else selector
        assert name in calm, f"{selector} flickers under html.calm"
        assert name in reduced, f"{selector} flickers under prefers-reduced-motion"


@pytest.mark.parametrize("lang", ["en", "pl", "de", "fr", "es-ES", "pt-BR", "ja", "zh-CN"])
def test_every_choice_of_the_parameters_has_a_name_in_every_language(lang: str) -> None:
    """A choice with no entry in `lists` shows the server's English label."""
    block = re.search(r"(?m)^ *\"?lists\"?: \{(.*?)^ *\},?$", _read(f"lang/{lang}.js"), flags=re.S).group(1)
    named = set(re.findall(r'(?m)^\s*"?([\w-]+)"?:', block))
    offered = {entry["id"] for entry in MODULE_PRESET_INFO} | set(BELTS) | set(INSERTERS) | set(POLES) | {q.value for q in QualityTier}
    offered |= {"tile_none" if m.value == "none" else m.value for m in TileMode} | {"auto_substation"}
    offered |= set(re.findall(r'\{"id": "([a-z0-9-]+)", "label": "[^"]*\(\d×\d', (STATIC.parent / "server.py").read_text(encoding="utf-8")))
    assert not offered - named, sorted(offered - named)


def test_a_phone_is_not_told_that_the_game_was_not_found() -> None:
    assert '.game-warn[data-problem="no_game"] { display: none; }' in _read("app.css").split("/* ---- Low windows:")[1]
    assert 'el("gameWarn").dataset.problem = game.problem' in _read("supplies.js")


def test_polish_has_one_word_for_a_beacon_the_games_own() -> None:
    values = re.findall(r'(?<![\w])"(?:[^"\\\n]|\\.)*"(?!:)|`(?:[^`\\]|\\.)*`', _read("lang/pl.js"))
    other = [v for v in values if re.search(r"(?<![\w{.])([Bb]eacon|[Nn]adajnik)", v)]
    assert not other, other[:5]


@pytest.mark.parametrize(("box", "script"), [("owError", "own.js"), ("pwError", "power.js"), ("pfError", "platforms.js")])
def test_what_went_wrong_is_said_where_the_player_looks(box: str, script: str) -> None:
    """The grey line at the bottom was missed: a refusal is also written in an alert beside the controls."""
    assert f'<p id="{box}" class="say-error" role="alert"></p>' in _read("index.html")
    assert f'el("{box}"), text, bad)' in _read(script)


def test_whatever_cannot_be_used_says_why() -> None:
    """A greyed control without a reason is a riddle: `offFor` in page.js takes the reason together with the switch."""
    static = STATIC
    words = (static / "lang" / "en.js").read_text(encoding="utf-8")
    for name in ("own.js", "mall.js", "power.js", "platforms.js", "ships.js", "find.js", "factoriolab.js"):
        code = (static / name).read_text(encoding="utf-8")
        assert not re.findall(r"\w\)?\.disabled = (?!true|false|o\.value)", code), name
        for key in re.findall(r'"(why_\w+|ml_no_game|lab_pick_unit)"', code):
            assert f"  {key}:" in words, key


RECIPES_JS = """
const recipes = [{name: "gear", product: "gear"}, {name: "plate", product: "plate"}, {name: "cable", product: "cable"},
  {name: "fuel-light", product: "fuel"}, {name: "fuel-heavy", product: "fuel"}, {name: "locked", product: "locked", problem: "x"}];
"""


def test_a_line_takes_at_most_three_products_each_once() -> None:
    said = _node(_part("products.js", "more products") + RECIPES_JS + """
const ask = list => cleanMore(list, "fuel-light", recipes, [0.5, 240]).map(p => `${p.recipe}@${p.rate}`);
console.log(JSON.stringify([
  ask([{recipe: "gear", rate: 1000}, {recipe: "gear", rate: 1}, {recipe: "fuel-heavy", rate: 1}, {recipe: "plate", rate: 0.1}, {recipe: "cable", rate: 1}]),
  ask([{recipe: "locked", rate: 1}, {recipe: "nothing", rate: 1}, {recipe: "gear", rate: -1}, null]),
  ask(undefined),
  moreAsked(moreTaken([{recipe: "gear", items_per_sec: 1.5}])),
]));
""")
    assert said == [["gear@240", "plate@0.5"], [], [], [{"recipe": "gear", "items_per_sec": 1.5}]]


def test_every_product_of_a_line_is_held_to_its_own_rate() -> None:
    said = _node(_part("page.js", "what a layout makes") + """
const p = (recipe, planned, more) => ({recipe, item: recipe, planned, measured: null, simulated: null, ...more});
const rd = {target_recipe: "a", target_items_per_sec: 8, variants: []};
const v = products => ({variant_id: "x", items_per_sec: 8, real_items_per_sec: 8, products});
const report = {...rd, oracle_report: {ok: true, results: [{variant_id: "x", real_items_per_sec: 4}]}};
console.log(JSON.stringify([
  shortOf(rd, v([p("a", 8, {measured: 8}), p("b", 2, {measured: 2})])),
  shortOf(rd, v([p("a", 8, {measured: 8}), p("b", 2, {measured: 1})])),
  shortOf(rd, v([p("a", 8, {measured: 0}), p("b", 2, {simulated: 0})])),
  shortOf(rd, v([])),
  goods(report, v([p("a", 8), p("b", 2, {simulated: 2})])).map(x => [x.rate, x.game, x.short]),
]));
""")
    assert said == ["", "slow", "none", "", [[4, True, "slow"], [2, False, ""]]]


@pytest.mark.parametrize("lang", LANGS)
def test_every_language_can_speak_of_several_products(lang: str) -> None:
    _has(lang, "add_product", "remove_product", "product_n", "why_three", "why_chosen", "line_products", "lab_also", "lab_use_many")


def test_the_reason_goes_when_the_control_can_be_used_under_the_pointer() -> None:
    """The mouse rests on Copy while the search ends: the bubble said "working" over a control that worked, until the
    pointer left it; and a new reason under the same pointer kept the old words."""
    page = _read("page.js")
    code = """
const cls = () => { const s = new Set(); return {add: c => s.add(c), remove: c => s.delete(c), has: c => s.has(c)}; };
const box = {classList: cls(), style: {}, textContent: "", offsetWidth: 100, offsetHeight: 20};
const el = id => box, t = w => "said " + w, innerWidth = 1000, innerHeight = 800;
const document = {body: {append: () => {}}, querySelectorAll: () => [], addEventListener: () => {}};
class Element {}
let said = "";
const node = {dataset: {}, disabled: false, setAttribute: (k, v) => { said = v; }, removeAttribute: () => { said = ""; }, closest: () => null, matches: () => true, getBoundingClientRect: () => ({left: 0, top: 0, bottom: 10})};
""" + page[page.index("const offByAria"):page.index("const whyOf")] + """
const seen = [];
offFor(node, "why_busy"); whyShow(node); seen.push([box.classList.has("on"), said]);
offFor(node, "why_no_layout"); seen.push([box.classList.has("on"), box.textContent]);
offFor(node, ""); seen.push([box.classList.has("on"), isOff({disabled: node.disabled, getAttribute: () => null})]);
console.log(JSON.stringify(seen));
"""
    assert _node(code) == [[True, "said why_busy"], [True, "said why_no_layout"], [False, False]]


def test_the_words_come_before_anything_is_asked_for() -> None:
    """Seen once on a phone: the start of the page got stuck and 396 of its 446 words stayed empty."""
    start = _read("app.js")
    start = start[start.index("async function init()"):]
    assert start.index("writeWords()") < start.index("await ")


def test_the_mall_says_that_its_lists_are_coming() -> None:
    """They can take seconds (longer while a search runs): an empty page with Next looking usable says nothing."""
    code = _read("mall.js")
    opening = code[code.index("async function mlOpen"):]
    before = opening[:opening.index('fetch("/api/mall/options")')]
    assert 'mlStatus(t("ml_loading"))' in before and 'offFor(el("mlNext"), "why_busy")' in before
    for lang in LANGS:
        _has(lang, "ml_loading")


def test_the_focus_goes_back_when_the_window_of_modes_closes() -> None:
    """Hidden together with its card it fell to the body, and the keyboard started over from the top."""
    code = _read("mall.js")
    closing = code[code.index("function hideModePick"):][:500]
    assert 'box.contains(document.activeElement)) el("btnMode").focus(' in closing


def test_on_a_low_window_the_welcome_keeps_its_buttons_in_sight() -> None:
    css = _read("app.css")
    low = css[css.index("@media (max-height: 760px)"):][:300]
    assert ".welcome-act { position: sticky;" in low
    assert css.index("@media (max-height: 760px)") < css.index("/* ---- Phones:")  # the phone's own rule wins


def test_on_a_phone_the_line_of_a_running_mall_search_is_not_cut() -> None:
    css = _read("app.css")
    phones = css[css.index("/* ---- Phones:"):]
    assert ".ml-live { white-space: normal; width: max-content; }" in phones


def test_a_rate_that_cannot_be_taken_says_what_to_type() -> None:
    """"Not a number" was said for 0, which is one."""
    assert 'rate_bad: "type a number above 0"' in _words("en")
    assert 'rate_bad: "wpisz liczbę większą od 0"' in _words("pl")


def test_work_left_for_another_mode_stays_in_sight() -> None:
    """A search went on unseen after the change of mode, with no Stop."""
    said = _node(_part("running.js", "work in other modes") + """
const since = {}, jobs = [{key: "line", mode: "line", game: false, seconds: 12.7}, {key: "mall", mode: "mall", game: true, seconds: null}, {key: "own", mode: "own", seconds: null}];
const look = (mode, list, now) => workElsewhere(mode, list, since, now).map(j => [j.key, j.words, j.seconds]);
console.log(JSON.stringify([look("mall", jobs, 1000), look("mall", jobs, 6000), look("line", jobs.slice(2), 9000), Object.keys(since)]));
""")
    assert said == [[["line", "run_line", 12], ["own", "run_own", 0]], [["line", "run_line", 12], ["own", "run_own", 5]],
                    [["own", "run_own", 8]], ["own"]]  # the mode on the screen says it itself; what is over is forgotten
    for lang in LANGS:
        _has(lang, "run_lbl", "run_back", "run_line", "run_line_game", "run_mall", "run_mall_game", "run_own", "run_power", "run_platform")


def test_a_search_in_the_background_leaves_the_canvas_alone() -> None:
    """Its pictures pulled the one canvas into the hidden panel of another mode."""
    own = _read("own.js")
    assert 'el("ownView").classList.contains("hidden")' in own[own.index("function ownStage"):][:500]
    mall = _read("mall.js")
    result = mall[mall.index("if (!b || !b.ok) {  // never an empty page"):][:600]
    assert 'if (!document.body.classList.contains("mode-own")) mlStage(false);' in result


def test_after_stop_the_status_line_says_that_it_is_stopping() -> None:
    saves, search = _read("saves.js"), _read("search.js")
    handler = saves[saves.index('el("btnStop").onclick'):]
    assert handler.index('setStatus(t("st_stopping"))') < handler.index("await fetch")
    assert 'if (stopping) setStatus(t("st_stopping"));' in search and "if (isRun && !stopping) showLive" in search
    for lang in LANGS:
        _has(lang, "st_stopping")


def test_the_button_beside_a_result_says_less_only_when_it_is_less() -> None:
    """"Why it makes less than planned" over a layout that made 8.69 of 8."""
    said = _node(_part("page.js", "what a layout makes") + """
const rd = {target_recipe: "a", target_items_per_sec: 8, variants: []};
const one = rate => ({variant_id: "v", items_per_sec: 8, simulated_items_per_sec: rate});
const p = (recipe, simulated) => ({recipe, planned: 4, simulated});
const several = list => ({variant_id: "v", products: list});
console.log(JSON.stringify([one(8.69), one(8), one(5), one(0), one(null),
  several([p("a", 4), p("b", 4.5)]), several([p("a", 4), p("b", 1)]), several([p("a", 1), p("b", 0)])].map(v => whyTitle(rd, v))));
""")
    ok, less, some = "tip_can_be_less_t", "tip_less_than_planned_t", "tip_some_less_t"
    assert said == [ok, ok, less, less, ok, ok, some, less]
    assert "why.title = t(whyTitle(sim, " in _read("results.js")
    for lang in LANGS:
        _has(lang, ok, less, some)


def test_a_control_that_is_off_stays_in_reach_of_the_keyboard() -> None:
    """A disabled button was skipped by Tab, so its reason could never be read without a mouse."""
    page = _read("page.js")
    code = """
const t = w => "said " + w, WHY = {node: null}, seen = [];
const make = (kind, label) => { const at = {}; const n = {kind, dataset: {}, disabled: false, at,
  matches: () => kind !== "select", closest: () => label || null,
  setAttribute: (k, v) => { at[k] = v; }, removeAttribute: k => { delete at[k]; }, getAttribute: k => at[k] ?? null}; return n; };
""" + page[page.index("const offByAria"):page.index("const WHY")] + """
const button = make("button"), label = make("label"), list = make("select", label);
label.matches = () => false;
for (const n of [button, list]) offFor(n, "why_busy");
seen.push([button.disabled, button.at["aria-disabled"], isOff(button), list.disabled, list.at["aria-disabled"] ?? null, label.tabIndex, "whyHold" in label.dataset]);
for (const n of [button, list]) offFor(n, "");
seen.push([isOff(button), isOff(list), Object.keys(label.at), Object.keys(button.at)]);
const own = make("button"); own.at["aria-disabled"] = "true"; offFor(own, ""); seen.push(own.at["aria-disabled"]);  // off for another reason
console.log(JSON.stringify(seen));
"""
    assert _node(code) == [[False, "true", True, True, None, 0, True], [False, False, [], []], "true"]


def test_using_a_control_that_is_off_does_nothing() -> None:
    code = """
class Element { constructor(off) { this.off = off; } closest() { return this.off ? this : null; } }
const heard = {}, window = {addEventListener: (type, fn, capture) => { heard[type] = [fn, capture]; }};
const shown = [], whyShow = () => shown.push(1);
""" + _part("page.js", "using a control that is off") + """
const use = (type, off, key) => { const done = []; heard[type][0]({type, key, target: new Element(off), preventDefault: () => done.push("p"), stopImmediatePropagation: () => done.push("s")}); return done.join(""); };
console.log(JSON.stringify([Object.values(heard).every(h => h[1] === true),
  ["click", "change", "input", "dragstart"].map(type => use(type, true)), use("click", false),
  ["Enter", " ", "Tab", "Escape", "ArrowDown"].map(key => use("keydown", true, key)), shown.length]));
"""
    assert _node(code) == [True, ["ps", "ps", "ps", "ps"], "", ["ps", "ps", "", "", ""], 3]


def test_the_looks_and_the_code_know_both_kinds_of_off() -> None:
    css, mall, own = _read("app.css"), _read("mall.js"), _read("own.js")
    assert ":not(:disabled)" not in css
    assert "b.disabled" not in mall
    wrapped = own[own.index("function ownWays"):]
    assert wrapped.index("label.append(s)") < wrapped.index("offFor(s,")  # the label must be there to take the focus


def test_a_clicked_machine_shows_where_it_takes_from_and_gives_to():
    """Belts, pipes also under the ground, and the machines at their other end; a pole or a machine nothing leads to: nothing."""
    code = _read("reading.js")
    flow = code[code.index("function flowOf("):code.index("// Fades in and out;")]
    ends = code[code.index("function inserterEnds("):code.index("// ---- what the belts carry ----")]
    script = """
const DIR_VEC = {0: [0, -1], 4: [1, 0], 8: [0, 1], 12: [-1, 0]}, skin = n => n, isBelt = e => e.role === "belt";
const R = {cable: [["copper"], ["cable"]], circuit: [["cable"], ["circuit"]], board: [["circuit"], ["board"]], gear: [["iron"], ["gear"]]};
const takenBy = r => R[r][0], madeBy = (v, r) => R[r][1];
""" + ends + flow + """
const box = (id, x, y, recipe, more = {}) => ({id, name: id, role: "primary", x, y, width: 1, height: 1, recipe, ...more});
const arm = (x, takes) => ({id: "arm" + x, name: "inserter", role: "inserter", x, y: 0, width: 1, height: 1, direction: takes});
const belt = (id, x) => ({id, name: "transport-belt", role: "belt", x, y: 0, width: 1, height: 1});
const pipe = (id, x, y, more = {}) => ({id, name: "pipe", role: "pipe", x, y, fluid_name: "water", ...more});
// cable -> A -> circuit -> B -> board; a gear machine puts its own things on the belt A too
const E = [box("cable", 0, 0, "cable"), arm(1, 12), belt("A", 2), arm(3, 12),
  box("circuit", 4, 0, "circuit", {fluids: [{x: 4, y: 1, d: 8, item: "water", out: false}]}), arm(5, 12), belt("B", 6), arm(7, 12), box("board", 8, 0, "board"),
  {...arm(2, 0), id: "side", y: 1, direction: 8}, box("gear", 2, 2, "gear"),
  pipe("p1", 4, 1), pipe("u1", 4, 2, {name: "pipe-to-ground", direction: 0}), pipe("u2", 4, 6, {name: "pipe-to-ground", direction: 8}), pipe("p2", 4, 7), pipe("oil", 5, 7, {fluid_name: "oil"}),
  box("well", 4, 8, null, {fluids: [{x: 4, y: 7, d: 0, item: "water", out: true}]}), {id: "pole", name: "pole", role: "pole", x: 9, y: 9, width: 1, height: 1}, box("alone", 11, 11, "gear")];
const by = id => E.find(e => e.id === id), entityGrid = new Map(E.map(e => [`${e.x},${e.y}`, e]));
const pipeMap = new Map(E.filter(e => e.role === "pipe").map(e => [`${e.x},${e.y}`, e]));
const bpState = {v: {entities: E}, belts: {netOf: e => e.id}, entityGrid, pipeMap, pipePartner: new Map([[by("u1"), by("u2")], [by("u2"), by("u1")]])};
const f = flowOf(by("circuit"));
console.log(JSON.stringify({edge: Object.fromEntries(f.edge), rings: Object.fromEntries(f.machines.map(m => [m.e.id, m.ring])), arms: f.arms.map(a => a.id),
  under: f.pipes[0].parts.filter(p => p[4]).length, parts: f.pipes[0].parts.length, none: [flowOf(by("pole")), flowOf(by("alone"))]}));
"""
    got = json.loads(subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True, encoding="utf-8").stdout)
    assert got["edge"] == {"A": "d-in", "B": "ok"}
    assert got["rings"] == {"cable": "d-in", "board": "ok", "well": "d-in", "circuit": "text"}  # not the gears on the same belt
    assert got["arms"] == ["arm3", "arm5"]
    assert got["under"] == 1 and got["parts"] == 5  # three joints and the ends at both machines, no oil
    assert got["none"] == [None, None]


def test_disabled_mall_fields_live_inside_labels_so_off_for_explains_them() -> None:
    """Native disabled inputs suppress pointer/focus events; offFor attaches [data-why-hold] to their enclosing <label>."""
    page = _read("index.html")
    for field_id in ("mlSearchSec", "mlTarget"):
        assert re.search(rf"<label\b[^>]*>[^<]*(?:<[^>]+>[^<]*)*<input\b[^>]*id=\"{field_id}\"", page), field_id



def test_balancers_are_hidden_and_the_scrap_page_says_it_is_a_demo() -> None:
    page = (STATIC / "index.html").read_text(encoding="utf-8")
    assert 'class="mode-card hidden" type="button" data-mode="balancers"' in page
    assert '"balancers"' not in (STATIC / "start.js").read_text(encoding="utf-8").split("pickMode")[0]
    assert 'id="dlgScrapDemo"' in page and 'openDlg("dlgScrapDemo")' in (STATIC / "scrap.js").read_text(encoding="utf-8")
