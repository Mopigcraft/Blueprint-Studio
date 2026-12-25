const SVG_NS = "http://www.w3.org/2000/svg";
// Settings come with the page, from a file of the app. What older versions kept in this browser is taken over once
const prefsHere = (() => { try { return JSON.parse(document.getElementById("prefs").textContent); } catch { return {file: "", values: {}}; } })();
const PREFS = prefsHere.values;
if (!Object.keys(PREFS).length) {
  const old = key => { const text = localStorage.getItem(`bp_studio_${key}`); try { return JSON.parse(text) ?? undefined; } catch { return text ?? undefined; } };
  Object.assign(PREFS, {lang: old("lang"), unit: old("unit"), gear: old("gear"), gear_sets: old("sets"), modules: old("modules"), look: old("look"), auto_save: old("autosave") === undefined ? undefined : old("autosave") !== "off"});
}

// The languages of the page (1.0.0): English first, then Polish; codes as the folders of Factorio's own translations,
// so the names of items come from the game in the same language. [code, own name, locale for numbers and dates]
const LANGS = [
  ["en", "English", "en-GB"], ["pl", "Polski", "pl-PL"], ["de", "Deutsch", "de-DE"], ["fr", "Français", "fr-FR"],
  ["es-ES", "Español", "es-ES"], ["pt-BR", "Português (Brasil)", "pt-BR"], ["ja", "日本語", "ja-JP"], ["zh-CN", "简体中文", "zh-CN"],
];
// A language the player chose before, else the first of the browser's languages we have ("pt" finds pt-BR), else English
function pickLang(wanted) {
  const codes = LANGS.map(l => l[0]);
  for (const w of wanted.filter(Boolean)) {
    if (codes.includes(w)) return w;
    const base = String(w).split("-")[0].toLowerCase();
    const near = codes.find(c => c.split("-")[0].toLowerCase() === base);
    if (near) return near;
  }
  return "en";
}
let currentLang = pickLang([PREFS.lang, ...(navigator.languages || [navigator.language])]);
const numLocale = () => (LANGS.find(l => l[0] === currentLang) || LANGS[0])[2];

const I18N = {};  // filled by lang/<code>.js

// No game to test in: the browser version, or a computer without Factorio
const noGame = () => !!window.BP_WEB || (typeof catalog !== "undefined" && !!catalog && catalog.oracle_available === false);
// A finger and no mouse: there is no wheel and no W, A, S, D to speak of ("_touch" words)
const touchOnly = () => !!(globalThis.window && window.matchMedia && window.matchMedia("(pointer: coarse)").matches);
// A word of the page; a key the language lacks falls back to English, then to the key itself. Without the game the
// "_sim" words are said where there are any ("c_result_sim" is another message, not the same one said differently)
function t(k) { if (noGame() && k !== "c_result" && I18N.en && I18N.en[`${k}_sim`] != null) k = `${k}_sim`; if (touchOnly() && I18N.en && I18N.en[`${k}_touch`] != null) k = `${k}_touch`; return (I18N[currentLang] && I18N[currentLang][k]) ?? (I18N.en && I18N.en[k]) ?? k; }
// A table of words (lists, groups, presets...): English with the language's own words over it
const dict = name => ({...((I18N.en || {})[name] || {}), ...((I18N[currentLang] || {})[name] || {})});
// "{n} {belts}": the right form of a word for a count, by the rules of the language (one, few, many, other)
function plural(n, formsKey) {
  const forms = (I18N[currentLang] || {})[formsKey] || (I18N.en || {})[formsKey] || {};
  let kind = "other";
  try { kind = new Intl.PluralRules(numLocale()).select(n); } catch { /* other */ }
  return forms[kind] ?? forms.other ?? "";
}
// Server messages in English, said in the reader's language where the language file has them (dyn: English -> own)
function trDynamic(s) {
  if (!s) return s;
  for (const [a, b] of Object.entries((I18N[currentLang] || {}).dyn || {})) s = s.replace(a, b);
  return s;
}
const fill = (s, vars) => String(s).replace(/\{(\w+)\}/g, (m, k) => (k in vars ? vars[k] : m));

// Polish counts: 1 pole, 2 pola, 5 pól, 12 pól, 22 pola (the words of the Polish file use it)
const pluralPl = (n, one, few, many) => n === 1 ? one : n % 10 >= 2 && n % 10 <= 4 && (n % 100 < 12 || n % 100 > 14) ? few : many;
function fieldsOf(n) {
  n = Math.round(n);
  return `${fmtNum(n)} ${plural(n, "tile_forms")}`;
}
// Names for the reader: from the installed game in the reader's language (the app reads its translations), else the
// catalog's English name, else the id without hyphens
const pretty = n => { const s = String(n).replace(/-/g, " "); return s.charAt(0).toUpperCase() + s.slice(1); };
let GAME_NAMES = {}, gameNamesLang = "";
async function loadGameNames() {
  if (gameNamesLang === currentLang) return;
  gameNamesLang = currentLang;
  GAME_NAMES = {};
  if (currentLang === "en") return;
  try { GAME_NAMES = await (await fetch(`/api/names?lang=${encodeURIComponent(currentLang)}`)).json(); } catch { /* English names stay */ }
}
let recipeNames = null;
function itemName(n) {
  if (GAME_NAMES[n]) return GAME_NAMES[n];
  if (!recipeNames && catalog) recipeNames = new Map(catalog.recipes.map(r => [r.name, r.display_name]));
  return (recipeNames && recipeNames.get(n)) || pretty(n);
}
// A recipe's name for the reader: the game's own (recipe, else its product), else the catalog's English name
const recName = r => (r && (GAME_NAMES[r.name] || GAME_NAMES[r.product] || r.display_name)) || "";
const NAMED = ["electromagnetic-plant", "foundry", "electric-furnace", "chemical-plant", "cryogenic-plant", "assembling-machine-1", "assembling-machine-2", "assembling-machine-3", "substation", "medium-electric-pole", "small-electric-pole"];
const entName = n => (NAMED.includes(n) && (I18N[currentLang] || {}).lists && I18N[currentLang].lists[n]) || dict("ents")[n] || GAME_NAMES[n] || pretty(n);
const listName = id => dict("lists")[id] || pretty(id);
const MODULE_KIND = {speed: "prędkości", productivity: "produktywności", efficiency: "wydajności", quality: "jakości"};
function moduleName(n) {
  const m = /^([a-z]+)-module(?:-(\d))?$/.exec(n);
  if (currentLang === "pl" && m && MODULE_KIND[m[1]]) return `Moduł ${MODULE_KIND[m[1]]} ${m[2] || 1}`;
  return GAME_NAMES[n] || pretty(n);
}
// What the layout checks say about a machine or a pipe (the server says it in English)
function flowText(s) {
  const names = list => list.split(", ").map(itemName).join(", ");
  return String(s)
    .replace(/^(\d+)x (.+?) never receives (.+)$/, (_, n, r, m) => fill(t("flow_never"), {n, r: itemName(r), m: names(m)}))
    .replace(/^(\d+)x (.+?) has an output that leads nowhere$/, (_, n, r) => fill(t("flow_nowhere"), {n, r: itemName(r)}))
    .replace(/^(\d+)x machines never receive (.+)$/, (_, n, f) => fill(t("flow_machines_never"), {n, f: itemName(f)}))
    .replace(/^a pipe mixes (.+) and (.+)$/, (_, a, b) => fill(t("flow_pipe_mix"), {a: itemName(a), b: itemName(b)}))
    .replace(/^Fluid mix between (.+) and (.+) at \((.+)\)$/, (_, a, b, c) => fill(t("flow_mix_at"), {a: itemName(a), b: itemName(b), c}));
}
// A message that comes with a code is said in the reader's language when its file has it; otherwise the server's English
function said(say, text, gain = "") {
  const f = say && ((I18N[currentLang] || {}).say || {})[say.code];
  return f ? f(say.args) : [trDynamic(text), gain];
}
const statusName = k => dict("status")[k] || pretty(k.replaceAll("_", " ")).toLowerCase();
