// A link to the settings of a search. They stand after "#", which a browser never sends to a server.
// A link is text from a stranger: only the names listed here are read, every value is checked against what the page
// offers, nothing of it is put into the page as HTML, and nothing is searched for by opening it.

// ---- a link to the settings ----
// 1: the production line. 2: the mall, the power plants and the space platform ("mode" says which); an older page calls such a link newer
const LINK_VERSION = 1, LINK_NEWEST = 2, LINK_MOST = 4000;  // characters after "#"
// name in the link -> the field of the page; its options say which values exist
const LINK_PICKS = {
  preset: "selModulePreset", quality: "selQuality", belt: "selBelt", inserter: "selInserter", pole: "selPole",
  elec: "selMachElec", metal: "selMachMetal", chem: "selMachChem", asm: "selMachAsm", furnace: "selFurnace",
  tile: "selTile", layout: "selModules", planet: "selPlanetPreset", iron: "selIron", copper: "selCopper", water: "selWater",
  oil: "selOil", plastic: "selPlastic", limit: "selLimit", patience: "selPatience", heat: "selHeating",
};
const LINK_TICKS = {weaving: "chkWeaving", stacked: "chkStacked", panels: "chkSignposts", lamps: "chkLamps", roboports: "chkRoboports", long: "chkLong", book: "chkBook"};
const LINK_LISTS = {speed: "products", outside: "items"};  // name -> which known names it may hold
// "more": the products besides the first one, "recipe*rate_recipe*rate" (rates per second), at most two
function decodeMore(text, first, known) {
  const out = [];
  let skipped = 0;
  for (const part of text.split("_").filter(Boolean)) {
    const [recipe, rate, extra] = part.split("*"), n = Number(rate);
    if (out.length < 2 && extra === undefined && known.products.has(recipe) && recipe !== first && !out.some(p => p.recipe === recipe)
      && /^\d{1,4}(\.\d{1,9})?$/.test(rate) && n >= known.rate[0] && n <= known.rate[1]) out.push({recipe, rate: n});
    else skipped++;
  }
  return {out, skipped};
}

// The text after "#": the version first and "end" last, so that a cut off address is seen as one
function encodeLink(values, version = LINK_VERSION) {
  const p = new URLSearchParams({set: version});
  for (const [key, v] of Object.entries(values)) {
    if (v !== undefined && v !== null) p.set(key, Array.isArray(v) ? v.join(",") : typeof v === "boolean" ? (v ? "1" : "0") : String(v));
  }
  p.set("end", "1");
  return p.toString();
}

// ---- the mall and the power plants in a link ----
// Lists are joined with "_" and amounts with "*": an address keeps both as they are, so a long mall fits
const LINK_MALL_PICKS = ["belt", "inserter", "machine", "pole", "chest"];
const LINK_MALL_NUMBERS = {fill: "fill_minutes", search: "search_sec", target: "target_minutes"};
const LINK_MALL_SOURCES = {sb: "belt", sm: "made", sc: "chest"};
// name in the link (a path into the settings of the power plants) -> what it holds
const LINK_POWER = {fuel: "word", belt: "word", row: "number", longest: "bool", planet: "word", block: "number", roboports: "bool",
  collector: "bool", towerFuel: "word", belts: "number", fullBelt: "word", "burn.on": "bool", "burn.top": "bool", "burn.fuel": "word",
  "burn.items": "amounts", "factory.on": "bool", "factory.module": "word", "factory.beacon": "word", "factory.minutes": "number",
  "factory.own_power": "bool"};

// The settings of a mall under the names of the link
function mallLink({products, sources, gear, touched}, noRobots) {
  const counts = {};
  for (const p of products) counts[p.slots] = (counts[p.slots] || 0) + 1;
  const common = Number(Object.keys(counts).sort((a, b) => counts[b] - counts[a])[0] || 1);  // said once for all
  const v = {mode: "mall", p: products.map(p => p.slots === common ? p.recipe : `${p.recipe}*${p.slots}`).join("_")};
  if (common !== 1) v.s = common;
  for (const [key, source] of Object.entries(LINK_MALL_SOURCES)) {
    const items = Object.keys(sources).filter(n => sources[n] === source);
    if (items.length) v[key] = items.join("_");
  }
  for (const key of LINK_MALL_PICKS) v[key] = gear[key];
  if (gear.layout && gear.layout !== "blocks") v.layout = gear.layout;
  for (const [key, name] of Object.entries(LINK_MALL_NUMBERS)) v[key] = gear[name];
  return Object.assign(v, {bots: !noRobots, timed: !!touched.fill_minutes});  // timed: the minutes per chest were set by hand
}

// The settings of a power plant under the names of the link: only what matters for its kind
function powerLink(g) {
  const v = {mode: "power", kind: g.kind}, burn = g.kind === "heating" && g.burn.on;
  const put = (...paths) => { for (const path of paths) v[path] = path.split(".").reduce((o, k) => o[k], g); };
  const factory = ["on", "module", "beacon", "minutes", "own_power"].map(k => `factory.${k}`);
  if (g.kind === "fuel") put("belts", "fullBelt", "factory.module", "factory.beacon");
  else v.mw = g.mw[burn ? "burn" : g.kind];
  if (g.kind === "steam") { put("fuel", "belt", "row", "longest"); if (g.fuel === "solid-fuel") put(...factory); }
  if (g.kind === "solar") { put("planet", "block"); if (!g.block) put("roboports"); }
  if (g.kind === "lightning") put("collector");
  if (g.kind === "heating") {
    put("burn.on");
    if (burn) {
      put("burn.top", "burn.fuel");
      v["burn.items"] = Object.entries(g.burn.items).map(([n, a]) => `${n}*${a}`).join("_");
    } else put("towerFuel", "belt");
  }
  return v;
}

// A number written plainly, within [least, most]; null: anything else
function linkNumber(text, [least, most] = [0, 1e6], whole = false) {
  const n = Number(text);
  return (whole ? /^\d{1,6}$/ : /^\d{1,6}(\.\d{1,20})?$/).test(text) && n >= least && n <= most ? n : null;
}

// known: {products: Set, items: Set, options: {name: [values]}, limits: {slots, fill, search, target}}
function decodeMall(p, known) {
  if (!p.has("p")) return {error: "bad"};
  const values = {products: [], sources: {}, gear: {}, noRobots: false, timed: false};
  let skipped = 0;
  const common = p.has("s") ? linkNumber(p.get("s"), known.limits.slots, true) : 1;
  for (const key of new Set(p.keys())) {
    if (["set", "end", "mode", "shape"].includes(key)) continue;  // a link of 1.5.6 being made could name a shape; there is one now
    const v = p.get(key);
    if (key === "p") {
      const seen = new Set();
      for (const part of v.split("_").filter(Boolean)) {
        const [recipe, own, more] = part.split("*");
        const slots = own === undefined ? common ?? 1 : linkNumber(own, known.limits.slots, true);
        if (more !== undefined || slots === null || !known.products.has(recipe) || seen.has(recipe)) { skipped++; continue; }
        seen.add(recipe);
        values.products.push({recipe, slots});
      }
    } else if (key === "s") {
      if (common === null) skipped++;
    } else if (Object.hasOwn(LINK_MALL_SOURCES, key)) {
      for (const item of v.split("_").filter(Boolean)) {
        if (known.items.has(item)) values.sources[item] = LINK_MALL_SOURCES[key]; else skipped++;
      }
    } else if (LINK_MALL_PICKS.includes(key)) {
      if (known.options[key].includes(v)) values.gear[key] = v; else skipped++;
    } else if (key === "layout") {
      if ((known.options.layout || ["blocks", "strip", "wagon"]).includes(v)) values.gear.layout = v; else skipped++;
    } else if (Object.hasOwn(LINK_MALL_NUMBERS, key)) {
      const n = linkNumber(v, known.limits[key]);
      if (n !== null) values.gear[LINK_MALL_NUMBERS[key]] = n; else skipped++;
    } else if ((key === "bots" || key === "timed") && (v === "0" || v === "1")) {
      if (key === "bots") values.noRobots = v === "0"; else values.timed = v === "1";
    } else skipped++;
  }
  return {mode: "mall", values, skipped};
}

// known: {kinds: [names], take(kept): the settings after the page's own check of them (pwTake)}
function decodePower(p, known) {
  const kind = p.get("kind");
  if (!known.kinds.includes(kind)) return {error: "bad"};
  const kept = {kind}, asked = [];
  let skipped = 0;
  const put = (path, value) => {
    const keys = path.split("."), last = keys.pop();
    keys.reduce((o, k) => o[k] ??= {}, kept)[last] = value;
    asked.push(path);
  };
  const read = {
    word: v => v, number: v => linkNumber(v), bool: v => v === "0" || v === "1" ? v === "1" : null,
    amounts: v => {
      const parts = v.split("_").filter(Boolean).map(part => part.split("*"));
      const good = parts.filter(x => x.length === 2 && linkNumber(x[1]) !== null);
      skipped += parts.length - good.length;
      return Object.fromEntries(good.map(([n, a]) => [n, Number(a)]));
    },
  };
  for (const key of new Set(p.keys())) {
    if (["set", "end", "mode", "kind", "mw"].includes(key)) continue;
    const value = Object.hasOwn(LINK_POWER, key) ? read[LINK_POWER[key]](p.get(key)) : null;
    if (value === null) skipped++; else put(key, value);
  }
  if (p.has("mw")) {  // whose megawatts: the surplus of Gleba has its own
    const n = linkNumber(p.get("mw"));
    if (n === null) skipped++; else put(`mw.${kind === "heating" && kept.burn?.on ? "burn" : kind}`, n);
  }
  // what the page itself does not take over was not understood
  const at = (o, path) => JSON.stringify(path.split(".").reduce((x, k) => x?.[k], o));
  const got = known.take(kept);
  const same = path => path === "burn.items"
    ? Object.keys(kept.burn.items).length === Object.keys(got.burn.items).length && Object.entries(kept.burn.items).every(([n, a]) => got.burn.items[n] === a)
    : at(got, path) === at(kept, path);
  skipped += asked.filter(path => !same(path)).length;
  return {mode: "power", values: kept, skipped};
}
// known: {sizes: [science a minute]}
function decodePlatform(p, known) {
  const spm = linkNumber(p.get("spm"), [0, 1e6], true);
  if (!known.sizes.includes(spm)) return {error: "bad"};
  return {mode: "platform", values: {spm}, skipped: [...new Set(p.keys())].filter(k => !["set", "end", "mode", "spm"].includes(k)).length};
}
// The rules of an upgrade planner in a link: "from~fq~comp~to~tq" joined by "_"
const UP_COMP_OUT = {"=": "eq", "<": "lt", "<=": "le", ">": "gt", ">=": "ge", "!=": "ne"};
const UP_COMP_IN = Object.fromEntries(Object.entries(UP_COMP_OUT).map(([k, v]) => [v, k]));
function upgradesLink(u) {
  const v = {
    mode: "upgrades",
    r: (u.rules || []).map(x => [x.from_name, x.from_quality || "any", UP_COMP_OUT[x.from_comparator || "="] || "eq", x.to_name, x.to_quality || "normal"].join("~")).join("_"),
  };
  if (u.label) v.l = u.label.slice(0, 64);
  if (u.description) v.d = u.description.slice(0, 200);
  return v;
}
// known: {targets: {name: [valid targets]}, qualities: [names]}
function decodeUpgrades(p, known) {
  if (!p.has("r")) return {error: "bad"};
  const rules = [], qs = new Set(["any", ...known.qualities]), tqs = new Set(["keep", ...known.qualities]);
  let skipped = 0;
  for (const key of new Set(p.keys())) {
    if (["set", "end", "mode", "r", "l", "d"].includes(key)) continue;
    skipped++;
  }
  for (const part of (p.get("r") || "").split("_").filter(Boolean)) {
    const bits = part.split("~");
    if (bits.length !== 5) { skipped++; continue; }
    const [from_name, fq, compCode, to_name, tq] = bits;
    const targets = Object.hasOwn(known.targets, from_name) ? known.targets[from_name] : null;
    const from_comparator = Object.hasOwn(UP_COMP_IN, compCode) ? UP_COMP_IN[compCode] : null;
    if (!targets || !targets.includes(to_name) || !qs.has(fq) || !tqs.has(tq) || !from_comparator || (from_name === to_name && tq === "keep")) {
      skipped++;
      continue;
    }
    rules.push({from_name, from_quality: fq, from_comparator, to_name, to_quality: tq});
  }
  const values = {rules, label: (p.get("l") || "").slice(0, 64), description: (p.get("d") || "").slice(0, 200)};
  return {mode: "upgrades", values, skipped};
}
// ---- end of the mall and the power plants in a link ----

// null: not such a link. {error}: nothing of it is used. {values, skipped}: what was understood and how much was not
// (with "mode" for the mall and the power plants).
// known: {products: Set, items: Set, options: {name: [values]}, rate: [least, most], mall, power}
function decodeLink(hash, known) {
  const text = String(hash || "").replace(/^#/, "");
  if (!text.startsWith("set=")) return null;
  if (text.length > LINK_MOST) return {error: "long"};
  const p = new URLSearchParams(text);
  const version = p.get("set");
  if (/^\d{1,4}$/.test(version) && Number(version) > LINK_NEWEST) return {error: "newer"};
  if (version !== String(LINK_VERSION) && version !== String(LINK_NEWEST)) return {error: "bad"};
  if (!text.endsWith("&end=1")) return {error: "cut"};
  if (version === String(LINK_NEWEST)) {
    if (p.get("mode") === "mall" && known.mall) return decodeMall(p, known.mall);
    if (p.get("mode") === "power" && known.power) return decodePower(p, known.power);
    if (p.get("mode") === "platform" && known.platform) return decodePlatform(p, known.platform);
    if (p.get("mode") === "upgrades" && known.upgrades) return decodeUpgrades(p, known.upgrades);
    return {error: "bad"};
  }
  const values = {};
  let skipped = 0;
  for (const key of new Set(p.keys())) {
    if (key === "set" || key === "end") continue;
    const v = p.get(key);
    // hasOwn: a name like "constructor" is not one of ours
    if (key === "product") {
      if (known.products.has(v)) values.product = v; else skipped++;
    } else if (key === "more") {
      const got = decodeMore(v, p.get("product"), known);
      if (got.out.length) values.more = got.out;
      skipped += got.skipped;
    } else if (key === "rate") {
      const n = Number(v);
      if (/^\d{1,4}(\.\d{1,9})?$/.test(v) && n >= known.rate[0] && n <= known.rate[1]) values.rate = n; else skipped++;
    } else if (Object.hasOwn(LINK_PICKS, key)) {
      if ((known.options[key] || []).includes(v)) values[key] = v; else skipped++;
    } else if (Object.hasOwn(LINK_TICKS, key)) {
      if (v === "0" || v === "1") values[key] = v === "1"; else skipped++;
    } else if (Object.hasOwn(LINK_LISTS, key)) {
      const names = [...new Set(v.split(",").filter(Boolean))];
      values[key] = names.filter(n => known[LINK_LISTS[key]].has(n));
      skipped += names.length - values[key].length;
    } else skipped++;
  }
  return {values, skipped};
}
// ---- end of a link to the settings ----

// What the page is set to now, under the names of the link
function linkValues() {
  const supply = getSupplyChoices(), v = {product: selectedRecipe, rate: Math.round(rateNow * 1e6) / 1e6};
  if (moreProducts.length) v.more = moreAsked(moreProducts).map(p => `${p.recipe}*${p.items_per_sec}`).join("_");
  for (const [key, id] of Object.entries(LINK_PICKS)) if (el(id)) v[key] = el(id).value;
  for (const [key, id] of Object.entries(LINK_TICKS)) v[key] = el(id).checked;
  // a source that does not concern this product is not a choice
  Object.assign(v, {planet: supply.planet_preset, iron: supply.iron_source, copper: supply.copper_source, water: supply.water_source,
    oil: supply.oil_source, plastic: supply.plastic_source, outside: supply.external_items});
  v.speed = speedChoices().filter(r => speedSet.has(r.name)).map(r => r.name);
  if (v.heat === "auto") delete v.heat;  // as before: an older page does not know the word
  return v;
}
// The address of the program on a player's own computer opens for nobody else: such a link leads to the public page
const PUBLIC_PAGE = "https://mopigcraft.github.io/Blueprint-Studio/";
const linkPage = ({hostname, origin, pathname}) => /^(localhost|127\.0\.0\.1|\[::1\])$/.test(hostname) ? PUBLIC_PAGE : origin + pathname;
// The whole address with the settings on the screen: for the button of the link and for a report
const linkAddress = () => `${linkPage(location)}#${linkText()}`;
// What follows "#" for the mode on the screen
function linkText() {
  const mode = mallPrefs().mode;
  if (mode === "mall") return encodeLink(mallLink({...mallPrefs(), gear: mlRequest()}, mlNoRobots()), LINK_NEWEST);
  if (mode === "power") return encodeLink(powerLink(POWER.gear), LINK_NEWEST);
  if (mode === "platform") return encodeLink({mode, ...PLATFORM.gear}, LINK_NEWEST);
  if (mode === "upgrades") return encodeLink(upgradesLink(upgradesPrefs()), LINK_NEWEST);
  return encodeLink(linkValues());
}

function linkKnown() {
  const listed = catalog.recipes.filter(r => !r.problem);
  const items = new Set(catalog.recipes.flatMap(r => [r.name, r.product]).filter(Boolean));
  const o = MALL.options, limits = id => [Number(el(id).dataset.low), Number(el(id).dataset.high)];
  return {
    products: new Set(listed.map(r => r.name)),
    items,
    options: Object.fromEntries(Object.entries(LINK_PICKS).filter(([, id]) => el(id)).map(([key, id]) => [key, [...el(id).options].map(o => o.value)])),
    rate: [RATE_LEAST, RATE_MOST],
    mall: o && {
      products: new Set(o.recipes.map(r => r.name)),
      items: new Set([...items, ...Object.keys(o.names)]),
      options: {layout: [...ML_LAYOUTS], belt: o.belts, inserter: o.inserters, machine: o.machines, pole: o.poles, chest: o.chests},
      limits: {slots: limits("mlSlotsAll"), fill: limits("mlFill"), search: limits("mlSearchSec"), target: limits("mlTarget")},
    },
    power: {kinds: PW_KINDS, take: kept => pwTake(kept, {...structuredClone(POWER.gear), row: 0})},
    platform: {sizes: PF_SIZES},
    upgrades: UPGRADES.options && {
      targets: Object.fromEntries(Object.entries(UPGRADES.byName).map(([k, v]) => [k, v.targets])),
      qualities: UPGRADES.options.qualities,
    },
  };
}

async function setFromValues(v) {
  // A link says the whole line: one without "more" (every older one) is a line with one product
  if (v.product) {
    moreProducts = cleanMore(typeof v.more === "string" ? decodeMore(v.more, v.product, {products: new Set(catalog.recipes.map(r => r.name)), rate: [RATE_LEAST, RATE_MOST]}).out : v.more,
      v.product, catalog.recipes, [RATE_LEAST, RATE_MOST]);
    renderProducts();
    selectedRecipe = v.product;
    const rec = catalog.recipes.find(r => r.name === v.product);
    setTargetBadge(rec.name, recName(rec));
  }
  el("selHeating").value = "auto";  // a link that says nothing about it means this
  for (const [key, id] of Object.entries(LINK_PICKS)) if (key in v && el(id)) el(id).value = v[key];
  for (const [key, id] of Object.entries(LINK_TICKS)) if (key in v) el(id).checked = v[key];
  panelsTaken = false;
  appliedWhole.add("gear");
  gearChanged();
  if (v.rate) setRate(v.rate);
  allIntermediatesCache = [];
  await refreshSupplyPreview(true);  // puts the sources back to "auto"
  for (const [key, id] of [["iron", "selIron"], ["copper", "selCopper"], ["water", "selWater"], ["oil", "selOil"], ["plastic", "selPlastic"]]) {
    if (key in v) el(id).value = v[key];
  }
  for (const item of v.outside || []) externalItemsSet.add(item);
  await refreshSupplyPreview(false);
  appliedWhole.add("sources");
  if (v.speed) { speedSet.clear(); v.speed.forEach(n => speedSet.add(n)); }
  renderSpeedPicks();
  renderQualityNote();
  renderRecipeGrid();
}

// The lists of the mall come from the server; a link is checked against them
async function linkMallOptions() {
  if (MALL.options) return;
  try { MALL.options = await (await fetch("/api/mall/options")).json(); } catch { return; }
  mlFillSelects();
}
// The mall as a link or the undo says it; the drawing follows when the mode is opened
function setMall({products, sources, gear, touched, noRobots, stands = null}) {  // a link is of an ordinary mall
  mlDropCheck(); mlStopJob();
  Object.assign(MALL, {products, sources, noRobots, stands, auto: {}, touched, built: null, check: null, failed: null, rows: [], step: 1});
  MALL.gear.layout = "blocks";
  Object.assign(MALL.gear, gear);
  if (MALL.options) mlFillSelects();
  el("mlTarget").value = mlTarget();
}
function setPower(kept) {
  if (POWER.busy) powerStop();
  if (kept.kind === "steam") POWER.gear.row = 0;  // 0, "as many as the belt feeds", is not taken over by pwTake
  pwTake(kept);
  pwFit();
  Object.assign(POWER, {part: "plant", built: null, check: null});
  el("pwRange").classList.remove("bad");
}
function setPlatform(gear) {
  if (PLATFORM.busy) platformStop();
  Object.assign(PLATFORM, {gear, built: null, check: null});
}
function setUpgrades({rules, label, description}) {
  UPGRADES.rules = (rules || []).map(r => upMakeRule(r));
  UPGRADES.label = label || "";
  UPGRADES.description = description || "";
  UPGRADES.preset = "";
  UPGRADES.family = "all";
  UPGRADES.built = null;
}
// Shows the mode and builds what its form says now
function showLinked(mode) {
  pickMode(mode);
  if (mode === "mall" && MALL.products.length) mlGo(ML_STEPS);
}

// Until the player keeps the link's settings (or presses Start), the settings file holds their own ones:
// settings.js writes the settings through this
const HELD = ["product", "rate", "more", "planet", "sources", "outside", "gear", "speed", "tile", "modules", "panels", "weaving", "stacked", "long_shapes", "patience", "limit", "book", "heating"];
let linkHeld = null;  // {mode, ask, line, mall, power, platform}: how it was before the links, only of what they changed
function shareKept(now) {
  if (!linkHeld) return now;
  const {line, mall, power, platform, upgrades, mode} = linkHeld;
  return {...now, ...line?.prefs, mall: now.mall && {...now.mall, ...mall, mode}, power: power || now.power, platform: platform || now.platform, upgrades: upgrades || now.upgrades};
}

const linkNote = () => el("linkNote");
let linkNoteTimer = 0;
// actions: "ask" (Undo and Keep), "address" (a field to copy by hand); anything else closes by itself
function sayLink(text, actions = "") {
  clearTimeout(linkNoteTimer);
  const note = linkNote();
  note.querySelector("span").textContent = text;
  el("linkUndo").hidden = el("linkKeep").hidden = actions !== "ask";
  el("linkField").hidden = actions !== "address";
  el("linkClose").hidden = actions === "ask";
  note.style.setProperty("--under-top", `${Math.round(document.querySelector(".top").getBoundingClientRect().bottom) + 8}px`);  // on a phone it stands there
  note.classList.add("open");
  if (!actions) linkNoteTimer = setTimeout(closeLinkNote, 6000);
}
function closeLinkNote() {
  // a question that waits for an answer comes back instead of going away
  if (linkHeld && !el("linkUndo").hidden) return;
  linkNote().classList.remove("open");
  if (linkHeld) sayLink(t(linkHeld.ask), "ask");
}

async function openLink(hash) {
  if (!String(hash).startsWith("#set=")) return;
  history.replaceState(null, "", location.pathname + location.search);  // a reload does not apply it again
  await ready;
  const to = new URLSearchParams(String(hash).slice(1)).get("mode");
  if (to === "mall" && String(hash).length <= LINK_MOST) await linkMallOptions();
  if (to === "upgrades" && String(hash).length <= LINK_MOST) await upLoadOptions();
  const got = decodeLink(hash, linkKnown());
  if (!got) return;
  if (got.error || !Object.keys(got.values).length) { sayLink(t(`sh_${got.error || "bad"}`)); return; }
  if (!got.mode && activeSimId) { sayLink(t("sh_busy")); return; }
  const mode = got.mode || "line";
  linkHeld ??= {mode: mallPrefs().mode};
  if (mode === "line" && !linkHeld.line) {
    const prefs = prefsNow();
    linkHeld.line = {prefs: Object.fromEntries(HELD.map(k => [k, prefs[k]])), values: linkValues(), speed: [...speedSet], more: moreProducts.map(p => ({...p}))};
  }
  if (mode === "mall") linkHeld.mall ??= structuredClone({products: MALL.products, sources: MALL.sources, gear: MALL.gear, touched: MALL.touched, stands: MALL.stands});
  if (mode === "power") linkHeld.power ??= structuredClone(POWER.gear);
  if (mode === "platform") linkHeld.platform ??= {...PLATFORM.gear};
  if (mode === "upgrades") linkHeld.upgrades ??= structuredClone(upgradesPrefs());
  linkHeld.ask = got.mode ? "sh_ask_other" : "sh_ask";
  dropUndo();
  if (mode === "line") {
    if (mallPrefs().mode !== "line" || !document.body.classList.contains("mode-picked")) pickMode("line");
    await setFromValues(got.values);
  } else {
    if (mode === "mall") {
      const {products, sources, gear, noRobots, timed} = got.values;
      // the gear of the link is a choice: what the reader has in the game does not replace it
      setMall({products, sources, gear, noRobots, touched: {...MALL.touched, belt: true, inserter: true, machine: true, pole: true, fill_minutes: timed}});
    } else if (mode === "platform") setPlatform(got.values);
    else if (mode === "upgrades") setUpgrades(got.values);
    else setPower(got.values);
    showLinked(mode);
  }
  sayLink([t(linkHeld.ask), got.skipped ? fill(t("sh_skipped"), {n: got.skipped}) : ""].filter(Boolean).join(" "), "ask");
}

function keepLink() {
  if (!linkHeld) return;
  linkHeld = null;
  MALL.noRobots = undefined;  // from now on the player's own game decides again
  linkNote().classList.remove("open");
  keepSoon();
}
async function undoLink() {
  const was = linkHeld;
  if (!was || was.line && activeSimId) return;
  linkNote().classList.remove("open");
  if (was.line) {
    await setFromValues(was.line.values);
    moreProducts = was.line.more;  // with the unit of each row, which a link does not carry
    renderProducts();
    speedSet.clear(); was.line.speed.forEach(n => speedSet.add(n));
    renderSpeedPicks();
  }
  if (was.mall) setMall(structuredClone(was.mall));
  if (was.power) {
    if (POWER.busy) powerStop();
    Object.assign(POWER, {gear: structuredClone(was.power), part: "plant", built: null, check: null});
  }
  if (was.platform) setPlatform({...was.platform});
  if (was.upgrades) setUpgrades(structuredClone(was.upgrades));
  if (was.mall || was.power || was.platform || was.upgrades || was.mode !== mallPrefs().mode) showLinked(was.mode);
  linkHeld = null;
  keepSoon();
}

el("linkUndo").onclick = undoLink;
el("linkKeep").onclick = keepLink;
el("linkClose").onclick = closeLinkNote;
el("btnStart").addEventListener("click", () => { if (linkHeld?.line) keepLink(); });
el("btnShare").onclick = async () => {
  await ready;
  if (linkText().length > LINK_MOST) { sayLink(t("sh_too_big"), linkHeld ? "ask" : ""); return; }
  const address = linkAddress();
  try {
    await navigator.clipboard.writeText(address);
    sayLink(t("sh_copied"), linkHeld ? "ask" : "");
  } catch {
    el("linkField").value = address;
    sayLink(t("sh_copy_fail"), "address");
    el("linkField").select();
  }
};
window.addEventListener("hashchange", () => openLink(location.hash));
openLink(location.hash);
