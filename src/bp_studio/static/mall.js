// Mall mode: a list of products, where every ingredient comes from, the buildings, then the book and a run in the game.
// The choice of mode comes first when the page opens; the production line mode is the rest of the page.

const MALL = {
  options: null, step: 1, rows: [], built: null, check: null, busy: false,
  products: [], sources: {}, auto: {}, touched: {},
  stands: null, kept: null, builtReq: null,  // new blocks beside a mall that stands (below), and the last one copied
  gear: {layout: "blocks", belt: "transport-belt", inserter: "inserter", machine: "assembling-machine-2", pole: "medium-electric-pole", chest: "iron-chest", fill_minutes: 10, search_sec: 15, target_minutes: 60},
};
const ML_LAYOUTS = new Set(["blocks", "strip", "wagon"]);
const ML_STEPS = 4;
const ML_DEFAULT_GEAR = {...MALL.gear};

// ---- What the player has in the game (PREFS.have, asked on the production line page) ----
// Gear that fits it, for every choice the player has not made in the mall himself
const ML_HAVE = {
  start: {machine: "assembling-machine-1", belt: "transport-belt", inserter: "inserter", pole: "small-electric-pole"},
  mid: {machine: "assembling-machine-2", belt: "fast-transport-belt", inserter: "fast-inserter", pole: "medium-electric-pole"},
  late: {machine: "assembling-machine-3", belt: "express-transport-belt", inserter: "bulk-inserter", pole: "medium-electric-pole"},
  space: {machine: "assembling-machine-3", belt: "turbo-transport-belt", inserter: "bulk-inserter", pole: "medium-electric-pole"},
};
const mlNoRobots = () => MALL.noRobots ?? (PREFS.have === "start" || PREFS.have === "mid");  // requester chests come later; a link brings its own answer (share.js)
// Of the ready lists, what needs more than red science (from the game's technology list, 2.1)
const ML_PAST_RED = new Set(("medium-electric-pole assembling-machine-2 fast-transport-belt fast-underground-belt fast-splitter express-transport-belt " +
  "express-underground-belt express-splitter bulk-inserter storage-tank passive-provider-chest active-provider-chest storage-chest buffer-chest " +
  "requester-chest rail train-stop rail-signal rail-chain-signal locomotive cargo-wagon fluid-wagon big-electric-pole substation power-switch " +
  "solar-panel accumulator steam-turbine heat-pipe heat-exchanger pump pumpjack chemical-plant oil-refinery assembling-machine-3 steel-furnace " +
  "electric-furnace beacon centrifuge arithmetic-combinator decider-combinator selector-combinator constant-combinator programmable-speaker " +
  "display-panel gate laser-turret flamethrower-turret piercing-rounds-magazine grenade land-mine roboport logistic-robot construction-robot " +
  "speed-module efficiency-module productivity-module " +
  "turbo-transport-belt turbo-underground-belt turbo-splitter concrete refined-concrete " +
  "lightning-collector teslagun tesla-ammo tesla-turret " +
  "railgun railgun-turret foundation ice-platform big-mining-drill flamethrower-ammo fusion-reactor fusion-generator").split(" "));

function mlApplyHave() {
  if (MALL.stands) return false;  // the gear of the standing mall, whatever the player has now
  const fits = ML_HAVE[PREFS.have];
  let changed = false;
  for (const [key, value] of Object.entries(fits || {})) {
    if (MALL.touched[key] || MALL.gear[key] === value) continue;
    MALL.gear[key] = value;
    changed = true;
  }
  return changed;
}

// Without robots, what would come into requester chests is asked for on a belt (or made here: cheap parts), unless the
// player chose otherwise in step 2. What still finds no lane is said in the result
async function mlAuto() {
  const auto = {};
  if (mlNoRobots()) {
    try {
      for (let round = 0; round < 3; round++) {
        const res = await mlPost("/api/mall/table", {...mlRequest(), sources: {...auto, ...MALL.sources}});
        let more = false;
        for (const r of res.rows) {
          if (r.source !== "chest" || MALL.sources[r.item] || auto[r.item]) continue;
          auto[r.item] = r.can_make && r.why === "cheap_once" ? "made" : "belt";
          more = true;
        }
        if (!more) break;
      }
    } catch (e) { /* the build says what is wrong */ }
  }
  MALL.auto = auto;
}
const mlName = n => GAME_NAMES[n] || (MALL.options && MALL.options.names[n]) || pretty(n);

// ---- undo of an answer ----
// The mall's gear from before the answer comes back with the undo; a choice made in the mall since then stays
const mlGearNow = () => Object.fromEntries(Object.keys(ML_HAVE.start).map(k => [k, MALL.gear[k]]));
function mlGearBack(was) {
  if (!MALL.stands) for (const [k, v] of Object.entries(was)) if (!MALL.touched[k]) MALL.gear[k] = v;
  MALL.built = null; MALL.check = null;
  if (MALL.options) mlFillSelects();
  if (document.body.classList.contains("mode-mall") && !document.body.classList.contains("mode-own")) mlOpen();
}
// ---- end of undo of an answer ----

// A saved state of «add to this mall» that is whole (see «New blocks beside a mall that stands»)
const mlState = s => !!(s && typeof s === "object" && s.add_to && s.add_to.lanes && s.add_to.width > 0 && Array.isArray(s.has) && s.gear && typeof s.gear === "object");
function mallPrefs() {
  return {products: MALL.products, sources: MALL.sources, gear: MALL.gear, touched: MALL.touched, stands: MALL.stands, kept: MALL.kept, mode: document.body.classList.contains("mode-power") ? "power" : document.body.classList.contains("mode-own") ? "own" : document.body.classList.contains("mode-mall") ? "mall" : "line"};
}
(() => {
  const kept = PREFS.mall;
  if (kept && typeof kept === "object") {
    if (Array.isArray(kept.products)) MALL.products = kept.products.filter(p => p && typeof p.recipe === "string").map(p => ({recipe: p.recipe, slots: Math.max(1, Math.min(48, parseInt(p.slots, 10) || 1))}));
    if (kept.sources && typeof kept.sources === "object") MALL.sources = kept.sources;
    if (kept.gear && typeof kept.gear === "object") { const {shape, rows, ...gear} = kept.gear; Object.assign(MALL.gear, gear); if (!ML_LAYOUTS.has(MALL.gear.layout)) MALL.gear.layout = "blocks"; }
    if (kept.touched && typeof kept.touched === "object") Object.assign(MALL.touched, kept.touched);
    else for (const key in kept.gear || {}) if (kept.gear[key] !== ML_DEFAULT_GEAR[key]) MALL.touched[key] = true;  // saved before this was kept
    if (mlState(kept.stands)) MALL.stands = kept.stands;
    if (mlState(kept.kept)) MALL.kept = kept.kept;
  }
})();

const mlLayout = () => MALL.stands ? "blocks" : ML_LAYOUTS.has(MALL.gear.layout) ? MALL.gear.layout : "blocks";
const mlRequest = () => ({products: MALL.stands ? MALL.products.filter(p => mlAllowed(p.recipe)) : MALL.products,
  sources: {...MALL.auto, ...MALL.sources}, ...MALL.gear,
  ...(MALL.stands ? MALL.stands.gear : {}),  // new blocks are built of what the old mall is built of
  layout: mlLayout(), rows: 3,
  fill_minutes: Number((MALL.stands ? MALL.stands.gear : MALL.gear).fill_minutes) || 10,
  search_sec: mlLayout() === "blocks" ? mlSearchSec() : 0,
  target_minutes: mlLayout() === "blocks" && !MALL.stands ? mlTarget() : 0,
  lang: currentLang, ...(MALL.stands ? {add_to: MALL.stands.add_to} : {})});
// Minutes after which the last chest should be full (4.14.8); 0 = no target
function mlTarget() {
  const v = Number(MALL.gear.target_minutes);
  return Number.isFinite(v) ? Math.max(0, Math.min(600, v)) : 60;
}
// Seconds the blocks are searched for a narrower layout (0: the first one found)
function mlSearchSec() {
  const v = Number(MALL.gear.search_sec);
  return Number.isFinite(v) ? Math.max(0, Math.min(60, v)) : 15;
}

const mlMinutes = x => x == null ? "?" : fmtNum(x, 1, 0);
// an estimate: no tenths from ten minutes on
const mlAbout = x => x >= 10 ? fmtNum(Math.round(x)) : mlMinutes(x);

async function mlPost(path, body, signal) {
  const r = await fetch(path, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body), signal});
  if (!r.ok) throw new Error(`${r.status} ${(await r.text()).slice(0, 200)}`);
  return r.json();
}

// ---- New blocks beside a mall that stands ----
// "Add to this mall" keeps what that mall is: how its belts go on (`stands` of the result, from the server), what it is
// built of and what it already makes. It is saved with the other settings: the player comes back hours later.
// `pieces` counts how many times blocks were added, `before` is what the ordinary form held
const ML_GEAR_OF_MALL = ["belt", "inserter", "machine", "pole", "chest", "fill_minutes"];
const mlAllowed = name => !MALL.stands || (!MALL.stands.has.includes(name) && !((MALL.options && MALL.options.stations) || []).includes(name));

// The mall on the screen as a state to add to; null: nothing can be added to it
function mlStateOfBuilt() {
  const b = MALL.built, req = MALL.builtReq;
  if (!b || !b.ok || !b.stands || !req) return null;
  const base = req.add_to && MALL.stands ? MALL.stands : null;
  return {add_to: b.stands, gear: Object.fromEntries(ML_GEAR_OF_MALL.map(k => [k, req[k]])),
    has: [...new Set([...(base ? base.has : []), ...b.segments.flatMap(s => s.products)])], pieces: base ? (base.pieces || 0) + 1 : 0};
}

// The form asks for the new things only, with the gear of the standing mall
function mlEnterAdd(state) {
  const before = MALL.stands ? MALL.stands.before : structuredClone({products: MALL.products, sources: MALL.sources, gear: MALL.gear, touched: MALL.touched});
  MALL.stands = {...state, before};
  MALL.kept = {...state};
  Object.assign(MALL.gear, state.gear);
  MALL.products = []; MALL.sources = {}; MALL.auto = {};
  mlRestart();
}
// Back to the ordinary mall, as it was before
function mlLeaveAdd() {
  const before = MALL.stands && MALL.stands.before;
  MALL.stands = null;
  if (before) {
    Object.assign(MALL, {products: before.products, sources: before.sources, touched: before.touched, auto: {}});
    Object.assign(MALL.gear, before.gear);
  }
  mlRestart();
}
function mlRestart() {
  MALL.step = 1;
  mlStopJob();
  if (MALL.options) mlFillSelects();
  mlChanged();
  el("mlSearch").value = "";
  mlSuggest(false);
  keepSoon();
}

// Over step 1: either what stands already (and the way out), or the offer to go on with the last mall copied
function mlRenderAddBox() {
  const box = el("mlAddBox");
  const {stands, kept} = MALL;
  const newer = stands && kept && JSON.stringify(kept.add_to) !== JSON.stringify(stands.add_to);
  box.hidden = !stands && !kept;
  if (box.hidden) { box.replaceChildren(); box.dataset.sig = ""; return; }
  const sig = JSON.stringify([currentLang, stands && stands.has, kept && kept.has, newer]);
  if (box.dataset.sig === sig) return;
  box.dataset.sig = sig;
  const button = (key, onclick, kind = "btn") => {
    const b = document.createElement("button");
    b.type = "button"; b.className = kind; b.textContent = t(key); b.onclick = onclick;
    return b;
  };
  const row = document.createElement("div"); row.className = "ml-add-row";
  const p = document.createElement("p"); p.className = "ml-add-text";
  if (stands) {
    const h = document.createElement("h3"); h.textContent = t("ml_add_title");
    p.textContent = t("ml_add_d");
    const label = document.createElement("p"); label.className = "ml-muted";
    label.textContent = `${t("ml_stood")} (${stands.has.length}):`;
    const stood = document.createElement("div"); stood.className = "ml-stood";
    stood.append(...stands.has.map(x => chip(x)));
    row.append(button("ml_add_leave", mlLeaveAdd));
    if (newer) row.append(button("ml_add_newer", () => mlEnterAdd(kept), "btn soft"));
    box.replaceChildren(h, p, label, stood, row);
  } else {
    p.textContent = fill(t("ml_add_offer"), {n: kept.has.length});
    row.append(button("ml_add_offer_go", () => mlEnterAdd(kept), "btn soft"));
    box.replaceChildren(p, row);
  }
  move(box, [{opacity: 0, transform: "translateY(-6px)"}, {opacity: 1, transform: "none"}], 260);
}

// Beside the result of added blocks: where to put them, which poles to wire, what new to bring
function mlRenderHow(b) {
  const box = el("mlHow"), more = el("mlAddMore");
  const added = b && b.up !== undefined;
  more.classList.toggle("hidden", !b);
  if (b) {
    more.textContent = t(added ? "ml_add_built" : "ml_add_start");
    offFor(more, MALL.busy || MALL.checking ? "why_busy" : b.stands ? "" : b.no_add || "why_add_layout");
  }
  box.hidden = !added || !MALL.stands;
  if (box.hidden) { box.dataset.sig = ""; return; }
  const s = MALL.stands, up = b.up;
  const sig = JSON.stringify([currentLang, b.width, b.wire, b.new_lanes, up, b.chest_items]);
  if (box.dataset.sig === sig) return;
  box.dataset.sig = sig;
  const h = document.createElement("h3"); h.textContent = t("ml_how_title");
  const list = document.createElement("ol"); list.className = "ml-how";
  const step = text => { const li = document.createElement("li"); li.textContent = text; list.append(li); return li; };
  const old = t(s.pieces ? "ml_how_last" : "ml_how_old");
  step([fill(t("ml_how_place"), {o: old}), fill(t(up > 0 ? "ml_how_up" : up < 0 ? "ml_how_down" : "ml_how_level"), {n: Math.abs(up)})].join(" "));
  if (b.wire) {
    const [[ax, ay], [bx, by]] = b.wire;
    step(fill(t("ml_how_wire"), {o: old, x: s.add_to.width + ax + 1, y: ay - up + 1, nx: bx + 1, ny: by + 1}));
  } else step(t("ml_how_no_wire"));
  if (!b.new_lanes.length) step(t("ml_how_no_lanes"));
  for (const n of b.new_lanes) {
    const lane = t(n.lane === "north" ? "ml_how_north" : "ml_how_south");
    const li = step("");
    li.append(makeIcon(n.item), fill(t(n.belt_stands ? "ml_how_lane_old" : "ml_how_lane_new"),
      {p: mlName(n.item), l: lane, y: n.row + 1, o: old, side: t(n.row < b.height / 2 ? "ml_how_top" : "ml_how_bottom")}));
  }
  if (b.chest_items.length) step(fill(t("ml_how_chests"), {p: b.chest_items.map(mlName).join(", ")}));
  box.replaceChildren(h, list);
  move(box, [{opacity: 0, transform: "translateY(-6px)"}, {opacity: 1, transform: "none"}], 260);
}

// ---- Mode ----
function showModePick() {
  const box = el("modePick");
  box.classList.remove("hidden");
  requestAnimationFrame(() => box.classList.add("open"));
  box.querySelector(".mode-card").focus();
}
function hideModePick() {
  const box = el("modePick");
  // the focus goes back to the button that opens the window: hidden with its card, the keyboard would start over
  if (box.contains(document.activeElement)) el("btnMode").focus({preventScroll: true});
  box.classList.remove("open");
  setTimeout(() => box.classList.add("hidden"), calmMotion.matches ? 0 : 260);
}
// A click beside the window or Esc keeps the mode we were in; on the very first start that is the production line
function leaveModePick() {
  if (document.body.classList.contains("mode-picked")) hideModePick();
  else pickMode("line");
}
const modeName = () => t(document.body.classList.contains("mode-power") ? "md_power" : document.body.classList.contains("mode-own") ? "md_own" : document.body.classList.contains("mode-mall") ? "md_mall" : "md_line");
function pickMode(mode) {
  hideModePick();
  // windows of one mode (progress chart, algorithms, saved) do not belong over the other one
  for (const d of document.querySelectorAll("dialog[open]")) d.close();
  if (typeof FIND !== "undefined" && FIND.open) findClose();  // the search belongs to the drawing of the mode left behind
  const mall = mode === "mall", own = mode === "own", power = mode === "power";
  document.body.classList.add("mode-picked");
  mlStage(false);  // the drawing goes home first, whichever mode had it
  // "mode-mall": the bars of the production line are away; the player's own blueprint is shown that way too
  document.body.classList.toggle("mode-mall", mall || own || power);
  document.body.classList.toggle("mode-own", own || power);  // they have a panel on the left instead of the steps
  document.body.classList.toggle("mode-power", power);
  el("mallView").classList.toggle("hidden", !mall);
  el("ownView").classList.toggle("hidden", !own);
  el("powerView").classList.toggle("hidden", !power);
  el("btnModeName").textContent = modeName();
  if (mall) mlOpen();
  if (own && typeof ownOpen === "function") ownOpen();
  if (power && typeof powerOpen === "function") powerOpen();
  keepSoon();
}

async function mlOpen() {
  if (!MALL.options) {
    // The lists can take a few seconds (longer while a search runs): say so, and nothing leads on before they are here
    mlStatus(t("ml_loading"));
    offFor(el("mlNext"), "why_busy");
    offFor(el("mlBack"), "why_first");
    try {
      MALL.options = await (await fetch("/api/mall/options")).json();
    } catch (e) { mlStatus(t("ml_err") + " " + e.message, true); return; }
    mlApplyHave();
    mlFillSelects();
  } else if (mlApplyHave()) {
    MALL.built = null; MALL.check = null;
    mlFillSelects();
  }
  if (MALL.step === 4 && !MALL.built) mlBuild();
  mlRender();
}

// A choice with an icon at every option (a plain select cannot show pictures)
function mlPick(id, list, key, onPick, name = mlName, icon = n => n) {
  const box = el(id);
  const btn = document.createElement("button");
  btn.type = "button"; btn.className = "btn ml-pick-btn";
  btn.setAttribute("aria-haspopup", "listbox"); btn.setAttribute("aria-expanded", "false");
  const label = box.previousElementSibling;
  if (label) btn.setAttribute("aria-label", label.textContent);
  const menu = document.createElement("div");
  menu.className = "menu down"; menu.setAttribute("role", "listbox");
  if (!list.includes(MALL.gear[key])) MALL.gear[key] = list[Math.min(1, list.length - 1)];
  const face = () => {
    const label = document.createElement("span"); label.className = "pick-name"; label.textContent = name(MALL.gear[key]);
    btn.replaceChildren(makeIcon(icon(MALL.gear[key])), label);
    const arrow = document.createElementNS(SVG_NS, "svg");
    for (const [k, v] of [["width", "12"], ["height", "8"], ["viewBox", "0 0 12 8"], ["aria-hidden", "true"]]) arrow.setAttribute(k, v);
    const path = document.createElementNS(SVG_NS, "path");
    for (const [k, v] of [["d", "M1 1l5 5 5-5"], ["fill", "none"], ["stroke", "currentColor"], ["stroke-width", "2"], ["stroke-linecap", "round"]]) path.setAttribute(k, v);
    arrow.append(path);
    btn.append(arrow);
    for (const o of menu.children) o.setAttribute("aria-checked", String(o.dataset.value === MALL.gear[key]));
  };
  let show = () => {};
  for (const n of list) {
    const o = document.createElement("button");
    o.type = "button"; o.dataset.value = n; o.setAttribute("role", "option");
    o.append(makeIcon(icon(n)), name(n));
    o.onclick = () => { MALL.gear[key] = n; MALL.touched[key] = true; face(); show(false); btn.focus(); onPick(); keepSoon(); };
    menu.append(o);
  }
  box.replaceChildren(btn, menu);
  show = wireMenu(btn, menu);
  face();
}

function mlRenderLayout(animate = false) {
  const lay = mlLayout();
  const box = el("mlLayout");
  if (box) {
    for (const b of box.querySelectorAll(".om-btn")) {
      const on = b.dataset.layout === lay;
      b.classList.toggle("active", on);
      b.setAttribute("aria-checked", String(on));
    }
  }
  const hint = el("mlLayoutHint");
  if (hint) {
    const next = t(`ml_lay_${lay}_d`);
    const changed = hint.textContent !== next;
    hint.textContent = next;
    if (animate && changed) move(hint, [{opacity: 0, transform: "translateY(-4px)"}, {opacity: 1, transform: "none"}], 220);
  }
  const notBlocks = lay !== "blocks" ? "why_blocks_only" : "";
  offFor(el("mlSearchSec"), notBlocks, "mlLayout");
  offFor(el("mlTarget"), MALL.stands ? "why_add_target" : notBlocks, "mlLayout");
  const locked = MALL.stands ? "why_add_gear" : "";
  for (const b of box ? box.querySelectorAll(".om-btn") : []) offFor(b, locked);
  for (const id of ["mlBelt", "mlInserter", "mlMachine", "mlPole", "mlChest"]) {
    const pick = el(id).querySelector("button");
    if (pick) offFor(pick, locked);
  }
  offFor(el("mlFill"), locked);
}

function mlSetLayout(next) {
  if (!ML_LAYOUTS.has(next) || mlLayout() === next) return;
  MALL.gear.layout = next;
  MALL.touched.layout = true;
  mlDropCheck();
  MALL.built = null; MALL.check = null; MALL.failed = null;
  mlDropStale();
  mlRenderLayout(true);
  mlRenderRail();
  mlLoadTable();
  keepSoon();
}

function mlFillSelects() {
  const o = MALL.options;
  const changed = key => () => { MALL.built = null; MALL.check = null; mlDropStale(); if (key === "machine") mlLoadTable(); };
  for (const [id, list, key] of [["mlBelt", o.belts, "belt"], ["mlInserter", o.inserters, "inserter"], ["mlMachine", o.machines, "machine"],
                                 ["mlPole", o.poles, "pole"], ["mlChest", o.chests, "chest"]]) mlPick(id, list, key, changed(key));
  numberField(el("mlSearchSec"), {low: 0, high: 60, step: 5, whole: true, now: mlSearchSec,
    take: n => { MALL.gear.search_sec = n; MALL.built = null; MALL.check = null; mlDropStale(); keepSoon(); }});
  numberField(el("mlFill"), {low: 1, high: 120, now: () => Number(MALL.gear.fill_minutes) || 10,
    take: n => { MALL.gear.fill_minutes = n; MALL.touched.fill_minutes = true; MALL.built = null; MALL.check = null; mlDropStale(); }});
  mlRenderLayout();
}

function mlStatus(text, bad = false) {
  const s = el("mlStatus");
  s.textContent = text || "";
  s.classList.toggle("bad", bad);
}

// What stands at the bottom under a finished mall
const mlBuiltText = b => fill(t(b.layout === "wagon" ? "ml_built_wagons" : "ml_built"), {n: b.segments.length, w: b.here_width ?? b.width, h: b.height});

// ---- Steps ----
function mlGo(step) {
  MALL.step = Math.max(1, Math.min(ML_STEPS, step));
  if (MALL.step !== 4 && typeof FIND !== "undefined" && FIND.open) findClose();  // no drawing on the other steps
  if (MALL.step === 2) mlLoadTable();
  if (MALL.step === 4 && !MALL.built) mlBuild();
  mlRender();
}

function mlRender() {
  if (MALL.step !== 4) mlDropStale();  // on the result the build loop sees it and starts again
  for (const b of document.querySelectorAll("#mlSteps .tab-btn")) {
    const n = Number(b.dataset.step);
    b.classList.toggle("active", n === MALL.step);
    b.setAttribute("aria-selected", String(n === MALL.step));
    b.tabIndex = n === MALL.step ? 0 : -1;  // one stop for Tab; the arrows move between the steps
    offFor(b, n > 1 && !MALL.products.length ? "why_product" : "");
  }
  for (const p of document.querySelectorAll(".mall-page")) p.classList.toggle("hidden", Number(p.dataset.page) !== MALL.step);
  offFor(el("mlBack"), MALL.step === 1 ? "why_first" : "");
  const next = el("mlNext");
  next.classList.toggle("hidden", MALL.step === ML_STEPS);
  next.textContent = t(MALL.step === 3 ? "ml_build" : "ml_next");
  offFor(next, !MALL.products.length ? "why_product" : MALL.busy ? "why_busy" : "");
  mlRenderAddBox();
  mlRenderPresets();
  mlRenderProducts();
  mlRenderLayout();
  if (MALL.step === 2) mlRenderTable();
  if (MALL.step === 4) mlRenderResult();
  else { if (!document.body.classList.contains("mode-own")) mlStage(false); mlRenderRail(); }  // a new language must not take the drawing away
  if (!MALL.busy) mlStatus(MALL.step === 4 && MALL.built && MALL.built.ok ? mlBuiltText(MALL.built) : MALL.products.length ? fill(t("ml_count"), {n: MALL.products.length}) : t(MALL.stands ? "ml_add_empty" : "ml_empty"));
}

// ---- The column next to steps 1-3: what the mall holds so far ----
function mlRenderRail() {
  const n = MALL.products.length;
  el("mlRailCount").textContent = n ? fill(t("ml_count"), {n}) : t("ml_empty");
  const icons = names => {
    const box = document.createElement("div"); box.className = "rail-icons";
    box.append(...names.map(x => { const i = makeIcon(x); i.title = mlName(x); return i; }));
    return box;
  };
  const group = (label, names) => {
    const g = document.createElement("div"); g.className = "rail-group";
    const s = document.createElement("span"); s.textContent = `${label} (${names.length})`;
    g.append(s, icons(names));
    return g;
  };
  const parts = [];
  if (n) parts.push(icons(MALL.products.map(p => p.recipe)));
  if (MALL.stands) parts.push(group(t("ml_stood"), MALL.stands.has));
  if (MALL.step === 2 && MALL.rows.length) {
    for (const s of ["belt", "made", "chest"]) {
      const items = MALL.rows.filter(r => r.source === s).map(r => r.item);
      if (items.length) parts.push(group(t("rail_src_" + s), items));
    }
  }
  if (MALL.step === 3 && MALL.options) {
    const g = document.createElement("div"); g.className = "rail-group rail-gear";
    const ls = document.createElement("span"); ls.textContent = t("ml_g_layout");
    const lb = document.createElement("b");
    if (mlLayout() === "wagon") lb.append(makeIcon("cargo-wagon"));
    lb.append(t(`ml_lay_${mlLayout()}`));
    g.append(ls, lb);
    for (const [k, label] of [["belt", "ml_g_belt"], ["inserter", "ml_g_inserter"], ["machine", "ml_g_machine"], ["pole", "ml_g_pole"], ["chest", "ml_g_chest"]]) {
      const s = document.createElement("span"); s.textContent = t(label).replace(/\s*\(.*\)$/, "");
      const b = document.createElement("b"); b.append(makeIcon(MALL.gear[k]), mlName(MALL.gear[k]));
      g.append(s, b);
    }
    parts.push(g);
  }
  el("mlRailBody").replaceChildren(...parts);
}

// ---- 1. Products ----
// New products get the slots set for all ("Slots for all" stays in force for what is added later)
const mlSlots = () => mlSlotsNow;
function mlFocusSearch() {
  if (MALL.step !== 1) mlGo(1);
  el("mlSearch").focus();
  el("mlSearch").select();
}
// A ready list is on when all its products are chosen. A click turns it on (adds what is missing) or off (takes away
// its products, except those another list that is on still holds; products added by hand stay)
function mlPresetLists() {
  const lists = Object.entries(MALL.options.presets);
  return [["all", [...new Set(lists.flatMap(([, list]) => list))]], ...lists];
}
function mlPresetOn(list) {
  const have = new Set(MALL.products.map(p => p.recipe));
  const open = list.filter(mlAllowed);
  return open.length > 0 && open.every(r => have.has(r));
}
function mlTogglePreset(key) {
  const lists = mlPresetLists(), list = new Map(lists).get(key);
  if (!mlPresetOn(list)) {
    const have = new Set(MALL.products.map(p => p.recipe));
    for (const r of list) if (!have.has(r) && mlAllowed(r)) MALL.products.push({recipe: r, slots: mlSlots()});
  } else {
    const kept = new Set(key === "all" ? [] : lists.filter(([k, l]) => k !== key && k !== "all" && mlPresetOn(l)).flatMap(([, l]) => l));
    const drop = new Set(list.filter(r => !kept.has(r)));
    MALL.products = MALL.products.filter(p => !drop.has(p.recipe));
  }
  mlChanged();
}
// A picture for every ready list, as the game shows its item groups
const ML_PRESET_ICON = {all: "blueprint-book", early: "burner-mining-drill", belts: "transport-belt", inserters: "inserter", chests: "iron-chest",
  trains: "locomotive", power: "medium-electric-pole", fluids: "pipe", production: "assembling-machine-2", circuits: "arithmetic-combinator",
  military: "gun-turret", space: "rocket-silo", robots: "construction-robot", modules: "speed-module", late: "fusion-reactor"};
function mlRenderPresets() {
  const box = el("mlPresets");
  if (!MALL.options) return;
  const lists = mlPresetLists();
  if (!box.childElementCount) {
    for (const [key, list] of lists) {
      const b = document.createElement("button");
      b.type = "button"; b.className = "ml-preset"; b.dataset.preset = key;
      const tick = document.createElementNS("http://www.w3.org/2000/svg", "svg");
      tick.setAttribute("viewBox", "0 0 16 16"); tick.setAttribute("aria-hidden", "true"); tick.classList.add("ml-tick");
      const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
      path.setAttribute("d", "M3.5 8.5l3 3 6-7");
      tick.append(path);
      const name = document.createElement("span");
      name.textContent = key === "all" ? t("ml_pre_every") : t(`ml_pre_${key}`);
      const n = document.createElement("small");
      n.textContent = list.length;
      b.append(tick, ...(ML_PRESET_ICON[key] ? [makeIcon(ML_PRESET_ICON[key])] : []), name, n);
      b.onclick = () => mlTogglePreset(key);
      box.append(b);
    }
  }
  for (const b of box.children) {
    const on = mlPresetOn(new Map(lists).get(b.dataset.preset));
    b.classList.toggle("on", on);
    b.setAttribute("aria-pressed", String(on));
    b.title = t(on ? "ml_pre_off" : "ml_pre_on");
    offFor(b, new Map(lists).get(b.dataset.preset).some(mlAllowed) ? "" : "why_preset_stands");
  }
}

// Search with icons: the list opens under the field, arrows move, Enter or a click adds
let mlHits = [], mlAt = 0;
function mlSuggest(open = true) {
  const input = el("mlSearch"), box = el("mlSuggest");
  const text = input.value.trim().toLowerCase();
  const have = new Set(MALL.products.map(p => p.recipe));
  const starts = r => mlName(r.name).toLowerCase().startsWith(text) ? 1 : 0;
  mlHits = !MALL.options ? [] : MALL.options.recipes
    .filter(r => !have.has(r.name) && mlAllowed(r.name) && (!text || mlName(r.name).toLowerCase().includes(text) || r.display_name.toLowerCase().includes(text) || r.name.includes(text)))
    .sort((a, b) => (starts(b) - starts(a)) || mlName(a.name).localeCompare(mlName(b.name), numLocale()))
    .slice(0, 80);
  mlAt = Math.min(mlAt, Math.max(0, mlHits.length - 1));
  box.replaceChildren(...mlHits.map((r, k) => {
    const o = document.createElement("button");
    o.type = "button"; o.tabIndex = -1; o.id = `mlHit${k}`; o.setAttribute("role", "option");
    o.setAttribute("aria-selected", String(k === mlAt));
    o.append(makeIcon(r.name), mlName(r.name));
    o.onmousedown = e => e.preventDefault();  // the field keeps the focus
    o.onclick = () => mlAdd(r.name);
    return o;
  }));
  const on = open && mlHits.length > 0;
  box.classList.toggle("open", on);
  input.setAttribute("aria-expanded", String(on));
  if (on) mlSuggestRoom();
  if (on) { input.setAttribute("aria-activedescendant", `mlHit${mlAt}`); box.children[mlAt].scrollIntoView({block: "nearest"}); }
  else input.removeAttribute("aria-activedescendant");
}
// The list ends above the foot. A keyboard on a phone leaves little room: then the field goes to the top of the page
function mlSuggestRoom() {
  const input = el("mlSearch"), box = el("mlSuggest");
  if (!box.classList.contains("open")) return;
  const foot = document.querySelector("#mallView .mall-foot").getBoundingClientRect().top;
  const room = () => foot - input.getBoundingClientRect().bottom - 12;
  if (room() < 180) input.scrollIntoView({block: "start"});
  box.style.maxHeight = `${Math.round(Math.max(96, Math.min(340, room())))}px`;
}
window.addEventListener("resize", mlSuggestRoom);
function mlAdd(name) {
  if (mlAllowed(name) && !MALL.products.some(p => p.recipe === name)) MALL.products.push({recipe: name, slots: mlSlots()});
  el("mlSearch").value = ""; mlAt = 0; markInvalid(el("mlSearch"), false);
  mlChanged();
  mlSuggest(document.activeElement === el("mlSearch"));
}
function mlAddFromSearch() {
  if (mlHits.length) mlAdd(mlHits[mlAt].name);
  else if (el("mlSearch").value.trim()) { mlStatus(t("ml_not_found"), true); markInvalid(el("mlSearch"), true); }
}

function mlChanged() {
  mlDropCheck();
  MALL.built = null; MALL.check = null; MALL.rows = []; MALL.failed = null;
  mlRender();
}

// The picture of the only planet where a thing can be made
function mlPlanetMark(planet) {
  const i = makeIcon(planet);
  i.title = i.alt = fill(t("ml_planet_only"), {w: dict("planet_on")[planet] || planet});
  return i;
}

function mlRenderProducts() {
  const box = el("mlProducts");
  glide(box, () => {
    box.replaceChildren(...MALL.products.map((p, k) => {
      const li = document.createElement("li");
      li.dataset.key = p.recipe;
      const name = document.createElement("span");
      name.className = "ml-name";
      name.append(makeIcon(p.recipe), mlName(p.recipe));
      const planet = MALL.options && (MALL.options.planets || {})[p.recipe];
      if (planet) name.append(" ", mlPlanetMark(planet));
      const slots = document.createElement("label");
      slots.className = "ml-slots";
      const input = document.createElement("input");
      input.setAttribute("aria-label", t("ml_slots") + " " + mlName(p.recipe));
      numberField(input, {low: 1, high: 48, whole: true, now: () => p.slots, take: n => { p.slots = n; MALL.built = null; mlDropStale(); }});
      slots.append(t("ml_slots"), input);
      const del = document.createElement("button");
      del.type = "button"; del.className = "btn square"; del.textContent = "×";
      del.setAttribute("aria-label", t("ml_remove") + " " + mlName(p.recipe));
      del.onclick = () => { MALL.products.splice(k, 1); mlChanged(); };
      li.append(name, slots, del);
      return li;
    }));
  });
}

// ---- 2. Where each ingredient comes from ----
async function mlLoadTable() {
  if (!MALL.products.length) return;
  mlDropStale();
  await mlAuto();
  try {
    const res = await mlPost("/api/mall/table", mlRequest());
    MALL.rows = res.rows;
    MALL.problems = res.problems || {};
  } catch (e) { mlStatus(t("ml_err") + " " + e.message, true); return; }
  if (MALL.step === 2) mlRenderTable();
}

function mlRenderTable() {
  const box = el("mlTable");
  const bad = Object.entries(MALL.problems || {});
  const warn = el("mlProblems");
  warn.classList.toggle("hidden", !bad.length);
  if (MALL.step === 2) mlRenderRail();
  warn.textContent = bad.length ? t("ml_problems") + " " + bad.map(([n, why]) => `${mlName(n)} (${t("ml_why_" + why)})`).join(", ") : "";
  mlRenderStations(warn);
  glide(box, () => {
    box.replaceChildren(...MALL.rows.map(r => {
      const row = document.createElement("div");
      row.className = "ml-row"; row.dataset.key = r.item; row.mlRow = r;
      const name = document.createElement("span");
      name.className = "ml-name";
      name.append(makeIcon(r.item), mlName(r.item));
      const uses = document.createElement("span");
      uses.className = "ml-muted";
      uses.textContent = fill(t(r.uses === 1 ? "ml_uses_one" : "ml_uses"), {n: r.uses});
      const seg = document.createElement("div");
      seg.className = "chips ml-src"; seg.setAttribute("role", "radiogroup"); seg.setAttribute("aria-label", mlName(r.item));
      for (const s of ["belt", "made", "chest"]) {
        const b = document.createElement("button");
        b.type = "button"; b.className = "om-btn"; b.textContent = t("ml_src_" + s); b.dataset.src = s;
        b.setAttribute("role", "radio"); b.setAttribute("aria-checked", String(r.source === s));
        b.classList.toggle("active", r.source === s);
        offFor(b, r.stands ? "why_add_stands" : s === "made" && !r.can_make ? MALL.stands ? "why_add_made" : "why_not_made" : "");
        b.onclick = () => {  // the keyboard; the mouse paints (mlPaint)
          if (ML_PAINT.done) { ML_PAINT.done = false; return; }
          mlSetSource(r, s); MALL.built = null; mlLoadTable();
        };
        seg.append(b);
      }
      const why = document.createElement("span");
      why.className = "ml-why";
      const own = !r.stands && MALL.sources[r.item] && MALL.sources[r.item] !== r.suggested;
      why.textContent = own ? fill(t("ml_own"), {s: t("ml_src_" + r.suggested).toLowerCase()})
        : !r.stands && MALL.auto[r.item] && !MALL.sources[r.item] ? t("ml_hint_no_robots") : t("ml_hint_" + r.why);
      row.append(name, uses, seg, why);
      return row;
    }));
  });
}

// Over the table: what stands as a station of its own, so its ingredients are not in the table
function mlRenderStations(after) {
  let note = el("mlStationNote");
  if (!note) {
    note = document.createElement("p");
    note.id = "mlStationNote"; note.className = "ml-muted"; note.setAttribute("role", "status");
    after.after(note);
  }
  const own = MALL.products.map(p => p.recipe)
    .filter(r => (MALL.options && MALL.options.stations || []).includes(r) && !(r in (MALL.problems || {})));
  const text = own.length ? fill(t("ml_stations_note"), {p: own.map(mlName).join(", ")}) : "";
  const fresh = !note.textContent && text;
  note.textContent = text;
  note.hidden = !text;
  if (fresh) move(note, [{opacity: 0, transform: "translateY(-6px)"}, {opacity: 1, transform: "none"}], 260);
}

// Press on a choice and move down (or up) over other rows: every row passed takes the same choice, as in a paint
// program; the table asks the server once, when the button is let go
const ML_PAINT = {src: null, rows: new Set(), done: false, last: -1};
function mlSetSource(r, s) {
  // where the page chose for a game without robots, the player's word is kept even when it is the usual suggestion
  if (s === r.suggested && !MALL.auto[r.item]) delete MALL.sources[r.item]; else MALL.sources[r.item] = s;
}
function mlPaintRow(row) {
  const r = row.mlRow, s = ML_PAINT.src;
  if (!r || r.stands || ML_PAINT.rows.has(row) || (s === "made" && !r.can_make)) return;
  ML_PAINT.rows.add(row);
  for (const b of row.querySelectorAll(".om-btn")) {
    const on = b.dataset.src === s;
    b.classList.toggle("active", on); b.setAttribute("aria-checked", String(on));
  }
  row.classList.add("painted");
  mlSetSource(r, s);
}
el("mlTable").addEventListener("pointerdown", e => {
  const b = e.target.closest(".om-btn");
  if (!b || isOff(b) || e.button !== 0) return;
  if (e.pointerType === "touch") return;  // a finger scrolls the page; its tap is a click
  e.preventDefault();
  ML_PAINT.src = b.dataset.src; ML_PAINT.rows.clear();
  const row = b.closest(".ml-row");
  ML_PAINT.last = [...el("mlTable").children].indexOf(row);
  mlPaintRow(row);
});
// A quick move can jump over rows: every row between the last one and this one is painted too
el("mlTable").addEventListener("pointermove", e => {
  if (!ML_PAINT.src) return;
  const row = document.elementFromPoint(e.clientX, e.clientY)?.closest(".ml-row");
  const rows = [...el("mlTable").children], i = rows.indexOf(row);
  if (i < 0 || i === ML_PAINT.last) return;
  const step = i > ML_PAINT.last ? 1 : -1;
  for (let k = ML_PAINT.last + step; k !== i + step; k += step) mlPaintRow(rows[k]);
  ML_PAINT.last = i;
});
window.addEventListener("pointerup", () => {
  if (!ML_PAINT.src) return;
  ML_PAINT.src = null; ML_PAINT.done = true;  // the click that follows is this paint
  setTimeout(() => { ML_PAINT.done = false; }, 0);
  MALL.built = null; mlLoadTable();
});

// ---- 4. The result ----
// ---- Building, as the production line shows its search: cogs until the first layout, then the drawing gets narrower
const mlSleep = ms => new Promise(r => setTimeout(r, ms));
const esc = s => String(s).replace(/[&<>"]/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"})[c]);

// The bar under the steps: how much of the search time is used (share 0..1); null hides it
function mlProgress(share) {
  const box = el("mlProgress");
  box.hidden = share == null;
  if (share != null) box.querySelector("i").style.width = `${Math.round(Math.max(0, Math.min(1, share)) * 100)}%`;
}

// Safe DOM rendering for `{tpl, parts}` where a part may be `{b: text}` (bold) or plain text
function mlRenderLive(target, msg) {
  if (typeof msg === "string") { target.textContent = msg; return; }
  const nodes = [];
  const parts = msg.parts || {};
  const re = /\{(\w+)\}/g;
  let last = 0, m;
  while ((m = re.exec(msg.tpl)) !== null) {
    if (m.index > last) nodes.push(document.createTextNode(msg.tpl.slice(last, m.index)));
    const val = parts[m[1]];
    if (val && typeof val === "object" && "b" in val) {
      const b = document.createElement("b");
      b.textContent = String(val.b);
      nodes.push(b);
    } else if (val !== undefined) {
      nodes.push(document.createTextNode(String(val)));
    } else {
      nodes.push(document.createTextNode(m[0]));
    }
    last = re.lastIndex;
  }
  if (last < msg.tpl.length) nodes.push(document.createTextNode(msg.tpl.slice(last)));
  target.replaceChildren(...nodes);
}

// The card over the drawing (and the line under the cogs): what the search found so far; null hides it
function mlLive(text, canStop = false) {
  const card = el("mlLive");
  card.hidden = !text;
  if (text) {
    mlRenderLive(el("mlLiveText"), text);
    mlRenderLive(el("mlWorkingLive"), text);
  }
  const stop = el("mlStopSearch"), game = canStop === "game";
  stop.hidden = !canStop;
  stop.disabled = false;
  stop.textContent = t(game ? "ml_stop_check" : "ml_stop_search");
  stop.title = game ? "" : t("ml_stop_tip");
  // the line of the test is long: on a phone it wraps, so that the seconds stay in sight
  el("mlLive").style.whiteSpace = game ? "normal" : "";
  el("mlLive").style.width = game ? "max-content" : "";
}

function mlLiveSearch(s) {
  if (s.state !== "running") return "";
  if (s.width == null && s.trials) return {tpl: t(s.best_minutes == null ? "ml_try_first" : "ml_try"), parts: {n: {b: String(s.trials)}, m: mlMinutes(s.target), e: mlMinutes(s.best_minutes ?? 0), s: {b: String(Math.floor(s.seconds))}}};
  if (!s.search_sec || s.width == null) return {tpl: `${t("ml_building")} {s} s`, parts: {s: {b: String(Math.floor(s.seconds))}}};
  const left = Math.max(0, Math.ceil(s.search_sec * (1 - s.share)));
  return {tpl: t("ml_live"), parts: {w: {b: String(s.width ?? "?")}, n: fmtCount(s.tries || 0), s: String(left)}};
}

// What a search was asked for. The language is left out: it changes the words, not the mall
const mlSig = () => JSON.stringify({...mlRequest(), lang: undefined});

async function mlBuild() {
  if (mlNoRobots()) await mlAuto(); else MALL.auto = {};
  const req = mlRequest(), sig = mlSig();
  if ((MALL.job || MALL.starting) && MALL.jobSig === sig) return;  // this very mall is being built, or about to be
  MALL.jobSig = sig; MALL.starting = true;
  mlDropCheck();
  MALL.busy = true; MALL.check = null; MALL.built = null; MALL.failed = null;
  mlRender();
  let id;
  try {
    id = (await mlPost("/api/mall/start", req)).id;
  } catch (e) { MALL.busy = false; MALL.failed = e.message; mlRender(); mlStatus(t("ml_err") + " " + e.message, true); return; }
  finally { MALL.starting = false; }
  MALL.job = id;
  mlProgress(0);
  let have = -1, last = null, misses = 0;
  // The list or a setting changed meanwhile: the search is for a mall nobody asks for now. On the result a new one
  // starts at once, elsewhere the next visit of the result starts it
  const stale = () => {
    if (mlSig() === sig) return false;
    mlStopJob();
    if (MALL.step === 4 && MALL.products.length) mlBuild(); else mlRender();
    return true;
  };
  while (MALL.job === id) {
    if (stale()) return;
    try {
      const r = await fetch(`/api/mall/job/${id}?have=${have}`);
      if (!r.ok) throw new Error(`${r.status}`);
      last = await r.json();
      misses = 0;
    } catch (e) {
      if (++misses > 20) { last = {state: "error", error: e.message}; break; }
      await mlSleep(800); continue;
    }
    if (MALL.job !== id) return;  // a newer build took over
    if (stale()) return;
    if (last.result) { have = last.pictures; MALL.built = last.result; MALL.builtReq = req; mlRender(); }
    mlProgress(last.share);
    const text = mlLiveSearch(last);
    mlLive(text, last.state === "running" && last.search_sec > 0);
    if (text) mlStatus(el("mlLiveText").textContent);
    if (last.state !== "running") break;
    await mlSleep(450);
  }
  if (MALL.job !== id) return;
  MALL.job = null; MALL.busy = false;
  mlLive(null); mlProgress(null);
  if (last && last.state === "error") MALL.failed = last.code ? t("ml_" + last.code) : last.error;
  mlRender();
  if (last && last.state === "error") mlStatus(t("ml_err") + " " + MALL.failed, true);
  else if (MALL.built && MALL.built.ok) mlStatus(mlBuiltText(MALL.built));
}

// "Stop searching": the server ends the search and sends the narrowest layout found so far
async function mlStopSearch() {
  if (!MALL.job) return;
  el("mlStopSearch").disabled = true;
  try { await mlPost(`/api/mall/job/${MALL.job}/stop`, {}); } catch (e) { /* the search ends by itself */ }
}
// A change made a running build one nobody asks for: it stops at once, so that "Next" is free even while the page
// waits for an answer (in the browser that may take most of a minute)
function mlDropStale() {
  if (!MALL.job || mlSig() === MALL.jobSig) return;
  mlStopJob();
  offFor(el("mlNext"), !MALL.products.length ? "why_product" : "");
}
function mlStopJob() {
  if (!MALL.job) return;
  fetch(`/api/mall/job/${MALL.job}/stop`, {method: "POST"}).catch(() => {});
  MALL.job = null; MALL.busy = false;
  mlLive(null); mlProgress(null);
}

async function mlVerify() {
  if (!MALL.built || MALL.busy || MALL.checking) return;
  const run = new AbortController(), sig = mlSig(), built = MALL.built;
  MALL.checking = run; MALL.check = null;
  mlRender();
  const m0 = Math.ceil(built.test_minutes);
  mlStatus(fill(t("ml_checking_d"), {m: m0}));
  const still = gameClock("mall", (text, share) => {
    if (mlSig() !== sig) { mlDropCheck(); mlRender(); return; }  // the test is of a mall nobody asks for now
    mlLive({tpl: t("ml_live_game"), parts: {m: String(m0), s: {b: text}}}, "game");
    mlProgress(share);
  }, true);
  let check;
  try {
    check = await mlPost("/api/mall/verify", mlRequest(), run.signal);
  } catch (e) { check = {ok: false, error: e.message, machines: []}; }
  still();
  if (MALL.checking !== run) return;  // stopped, or the mall changed: nothing to show
  MALL.checking = null; MALL.check = check;
  mlLive(null); mlProgress(null);
  mlRender();
  const m = (MALL.check.machines || []).filter(x => !x.head && !x.helper);
  const c = MALL.check;
  // Times the game measured (blocks): when the last chest was full, or how many were full when the game ended
  const time = !c.timed ? "" : " " + (c.all_full_min != null
    ? fill(t("ml_check_time"), {t: mlMinutes(c.all_full_min), e: mlMinutes(c.estimate_min)})
    : fill(t("ml_check_time_part"), {k: c.full_count, n: m.length, g: mlMinutes(c.game_min)}));
  // Requester chests are filled by the game in the test, as robots would: said aloud, so a pass is not read as "all on belts"
  const asked = built.chest_items && built.chest_items.length ? " " + fill(t("ml_check_asks"), {n: built.chest_items.length}) : "";
  mlStatus(c.error === "timeout" ? t("ml_check_timeout") : c.error ? t("ml_err") + " " + c.error
    : fill(t(c.ok ? "ml_check_ok" : "ml_check_bad"), {ok: m.filter(x => x.ok).length, n: m.length, full: m.filter(x => x.full).length}) + time + asked, !c.ok);
}

// The page stops waiting for the test, and the server ends the game
function mlDropCheck() {
  if (!MALL.checking) return false;
  MALL.checking.abort();
  MALL.checking = null;
  mlPost("/api/mall/verify/stop", {}).catch(() => {});
  mlLive(null); mlProgress(null);
  return true;
}

function chip(item, extra = "") {
  const c = document.createElement("span");
  c.className = "ml-chip" + (item ? "" : " empty");
  if (item) c.append(makeIcon(item));
  c.append(item ? mlName(item) + extra : t("ml_lane_empty"));
  return c;
}

// Why the target time is not met: the plates, one slow product with its helper, or the parts
function mlLimitText(b) {
  const l = b.limit || {};
  const base = fill(t("ml_target_miss"), {m: b.target_minutes});
  if (l.kind === "machine") return base + " " + fill(t("ml_limit_machine"), {p: mlName(l.recipe), m: mlMinutes(l.work_min)});
  return base + " " + t(l.kind === "plates" ? "ml_limit_plates" : "ml_limit_parts");
}

// The long strip stands in for the blocks: said first, with what it had to leave out
function mlRenderFellBack(b) {
  let box = el("mlFellBack");
  if (!box) {
    box = document.createElement("article");
    box.id = "mlFellBack"; box.className = "ml-seg ml-kpi-warn"; box.setAttribute("role", "status");
    el("mlKpis").before(box);
  }
  box.hidden = !b.fell_back;
  if (!b.fell_back) return;
  const lines = [t("ml_strip_used")];
  const out = Object.entries(b.problems || {}).filter(([, why]) => why === "fluid").map(([n]) => mlName(n));
  if (out.length) lines.push(`${t("ml_left_out")} ${out.join(", ")}`);
  box.replaceChildren(...lines.map(x => { const p = document.createElement("p"); p.className = "ml-muted"; p.textContent = x; return p; }));
  box.style.borderColor = "var(--warn)";
}

// Above the copy buttons: what only logistic robots can bring, for which products and why
function mlRenderRobots(b) {
  let box = el("mlRobots");
  if (!box) {
    box = document.createElement("article");
    box.id = "mlRobots"; box.className = "ml-seg";
    el("mlSegments").before(box);
  }
  const list = b.by_robots || [];
  box.hidden = !list.length;
  if (!list.length) return;
  const fold = document.createElement("details"); fold.open = !!box.querySelector("details[open]");
  const h = document.createElement("summary"); h.style.fontWeight = "600"; h.textContent = `${t("ml_rob_t")} (${list.length})`;
  const d = document.createElement("p"); d.className = "ml-muted"; d.textContent = t("ml_rob_d");
  const ul = document.createElement("ul"); ul.className = "ml-made";
  for (const r of list) {
    const li = document.createElement("li");
    li.style.display = "block";
    const name = document.createElement("b"); name.className = "ml-name"; name.append(makeIcon(r.item), mlName(r.item));
    const why = document.createElement("div"); why.className = "ml-muted";
    const names = r.for.slice(0, 4).map(mlName).join(", ") + (r.for.length > 4 ? "…" : "");
    why.textContent = `${fill(t("ml_rob_for"), {p: names})} — ${fill(t("ml_rob_" + r.why), {n: r.used})}`;
    li.append(name, why);
    ul.append(li);
  }
  fold.append(h, d, ul);
  if (mlNoRobots()) {
    const p = document.createElement("p"); p.className = "ml-muted"; p.textContent = t("ml_rob_hand");
    d.after(p);
  }
  box.replaceChildren(fold);
}

// How much of every plate and fluid has to arrive each second: right under the Copy buttons
function mlRenderBring(b) {
  let box = el("mlBring");
  if (!box) {
    box = document.createElement("article");
    box.id = "mlBring"; box.className = "ml-seg";
    el("mlSegments").before(box);
  }
  box.hidden = !(b.bring && b.bring.length);
  if (box.hidden) return;
  const h = document.createElement("h3"); h.textContent = t(b.up !== undefined ? "ml_bring_new" : "ml_bring_t");
  const ul = document.createElement("ul"); ul.className = "ml-made ml-bring";
  for (const x of b.bring) {
    const li = document.createElement("li");
    const name = document.createElement("span"); name.className = "ml-name"; name.append(makeIcon(x.item), mlName(x.item));
    const how = document.createElement("span"); how.className = "ml-muted"; how.textContent = t("ml_bring_" + x.by);
    const n = document.createElement("b"); n.style.marginLeft = "auto"; n.textContent = fill(t("ml_per_sec"), {n: fmtNum(x.per_sec, x.per_sec < 0.1 ? 2 : 1, 0)});
    li.append(name, how, n);
    ul.append(li);
  }
  box.replaceChildren(h, ul);
}

// Products only one planet allows, as the server's planet note of the production line has it (no second list here)
const ML_PLANETS = new Map();  // product -> planets that allow it; null: any of several, or not known
function mlRenderPlanet() {
  const names = MALL.products.map(p => p.recipe);
  const ask = names.filter(n => !ML_PLANETS.has(n) && !(MALL.options.stations || []).includes(n));
  if (ask.length) {
    for (const n of ask) ML_PLANETS.set(n, null);
    Promise.all(ask.map(n => mlPost("/api/supply-preview", {recipe: n}).then(r => {
      const own = r.planet_note && r.planet_note.why.find(w => w.recipe === n);
      if (own && own.planets.length < 2) ML_PLANETS.set(n, own.planets);
    }).catch(() => ML_PLANETS.delete(n)))).then(() => {
      if (MALL.built && MALL.built.ok && ask.some(n => ML_PLANETS.get(n))) mlShowPlanet();
    });
  }
  mlShowPlanet();
}
function mlShowPlanet() {
  let box = el("mlPlanet");
  if (!box) {
    box = document.createElement("article");
    box.id = "mlPlanet"; box.className = "ml-seg"; box.setAttribute("role", "status");
    el("mlKpis").before(box);
  }
  const where = new Map();
  const away = new Map();  // planet -> its stations, on one page of the book
  for (const s of MALL.built && MALL.built.segments || []) if (s.planet) away.set(s.planet, [...away.get(s.planet) || [], s.station]);
  for (const p of MALL.products) {
    const planets = ML_PLANETS.get(p.recipe);
    if (planets) where.set(planets.join(), [...where.get(planets.join()) || [], p.recipe]);
  }
  box.hidden = !where.size && !away.size;
  if (box.hidden) return;
  box.style.borderColor = where.size ? "var(--warn)" : "";
  const pages = [...away].map(([planet, list]) => {
    const p = document.createElement("p"); p.className = "ml-muted";
    p.append(makeIcon(planet), " ", fill(t("ml_planet_page"), {w: dict("planet_on")[planet] || planet, p: list.map(mlName).join(", ")}) + (planet === "aquilo" ? " " + t("aquilo_cold") : ""));
    return p;
  });
  box.replaceChildren(...pages, ...[...where].map(([planet, list]) => {
    const p = document.createElement("p"); p.className = "ml-muted";
    const names = list.map(mlName).join(", ");
    p.textContent = !planet ? fill(t("ml_planet_space"), {p: names})
      : fill(t("ml_planet"), {w: dict("planet_on")[planet] || planet, p: names}) + (planet === "nauvis" ? "" : " " + t("ml_planet_test"));
    return p;
  }));
}

// "Just started": products of the list that red science does not unlock yet, said before copying
function mlRenderTooSoon() {
  let box = el("mlTooSoon");
  if (!box) {
    box = document.createElement("article");
    box.id = "mlTooSoon"; box.className = "ml-seg"; box.setAttribute("role", "status");
    el("mlKpis").before(box);
  }
  const soon = PREFS.have === "start" ? MALL.products.map(p => p.recipe).filter(r => ML_PAST_RED.has(r)) : [];
  box.hidden = !soon.length;
  if (!soon.length) return;
  const p = document.createElement("p"); p.className = "ml-muted";
  p.textContent = `${t("ml_too_soon")} ${soon.map(mlName).join(", ")}`;
  box.style.borderColor = "var(--warn)";
  box.replaceChildren(p);
}

function mlRenderResult() {
  const b = MALL.built;
  const box = el("mlResult");
  const empty = el("mlNoResult");
  empty.classList.toggle("hidden", !!(b && b.ok) || MALL.busy);
  el("mlWorking").classList.toggle("hidden", !(MALL.busy && !(b && b.ok)));
  box.classList.toggle("hidden", !(b && b.ok));
  for (const id of ["mlVerify", "mlRebuild"]) offFor(el(id), MALL.busy || MALL.checking ? "why_busy" : "");
  mlRenderHow(b && b.ok ? b : null);
  el("mlVerify").textContent = t(MALL.checking ? "ml_checking" : "btn_verify_oracle");
  el("mlWorkingWhat").textContent = fill(t("ml_working_what"), {n: MALL.products.length});
  if (!b || !b.ok) {  // never an empty page: the search (the cogs above), or here why there is no layout
    const bad = Object.entries(b && b.problems || {}).map(([n, why]) => `${mlName(n)} (${t("ml_why_" + why)})`);
    empty.textContent = b ? [t("ml_nothing"), bad.join(", ")].join(" ").trim() : MALL.failed ? t("ml_err") + " " + MALL.failed : t("ml_wait");
    if (!document.body.classList.contains("mode-own")) mlStage(false);
    return;
  }
  const added = b.up !== undefined;  // only the new blocks of a mall that stands
  el("mlKpis").replaceChildren(...[
    ["ml_k_products", added ? b.segments.reduce((n, s) => n + s.products.length, 0) : MALL.products.length - Object.keys(b.problems || {}).length],
    [b.layout === "wagon" ? "ml_k_wagons" : "ml_k_segments", b.segments.length],
    ["ml_k_size", `${b.here_width ?? b.width} × ${b.height}`],
    // the time of a chest is not said for added blocks: the estimate does not know when the old mall sends its parts
    ...(added ? [["ml_k_new_lanes", b.new_lanes.length]] : [["ml_k_entries", Object.keys(b.entries).length],
      ["ml_k_fill", fill(t("ml_about"), {m: mlAbout(b.fill_minutes)})]]),
    ...(b.target_minutes && !b.target_reached ? [["ml_k_target", mlLimitText(b)]] : []),
    // the time set for a chest, when the whole mall takes clearly longer: said, not left to be noticed
    ...(!added && MALL.touched.fill_minutes && b.fill_minutes > (Number(MALL.gear.fill_minutes) || 10) * 1.2 ? [["ml_k_set", fill(t("ml_set_miss"), {s: mlMinutes(Number(MALL.gear.fill_minutes) || 10), m: mlAbout(b.fill_minutes)})]] : []),
    ...(b.pace ? [["ml_k_pace", fill(t("ml_pace"), {m: mlMinutes(b.pace.planned), a: mlMinutes(b.pace.asked)})]] : []),
  ].map(([k, v]) => {
    const d = document.createElement("div"); const s = document.createElement("span"); s.textContent = t(k); const n = document.createElement("b"); n.textContent = v; d.append(s, n);
    if (k === "ml_k_target" || k === "ml_k_pace" || k === "ml_k_set") d.className = "ml-kpi-wide";
    if (k === "ml_k_target" || k === "ml_k_set") d.classList.add("ml-kpi-warn");
    return d;
  }));
  mlRenderTooSoon();
  mlRenderPlanet();
  mlRenderFellBack(b);
  mlRenderBring(b);
  mlRenderRobots(b);
  if (el("mlPasteHow")) el("mlPasteHow").textContent = "";
  offFor(el("mlVerify"), !MALL.options.game ? "ml_no_game" : added ? "why_add_verify" : MALL.busy || MALL.checking ? "why_busy" : "");
  el("mlCopyWhole").textContent = t(added ? "ml_copy_added" : "ml_copy_whole");
  const verdict = new Map((MALL.check && MALL.check.machines || []).filter(m => !m.head && !m.helper).map(m => [m.recipe, m]));
  // The bus once, belt by belt from the top: what comes in from the west, ★ what the mall makes itself
  const bus = document.createElement("article");
  bus.className = "ml-seg ml-bus";
  const bh = document.createElement("h3");
  bh.textContent = t(added ? "ml_bus_old" : "ml_bus_title");
  const lanes = document.createElement("div");
  lanes.className = "ml-lanes";
  b.bus.forEach((belt, k) => {
    const row = document.createElement("div");
    const lbl = document.createElement("b"); lbl.textContent = fill(t("ml_belt"), {b: k + 1});
    lbl.className = "ml-belt-name";
    row.append(lbl, ...belt.lanes.map((item, j) => chip(item, item && belt.made[j] ? " ★" : "")));
    lanes.append(row);
  });
  if (b.bus.length) bus.append(bh, lanes);
  if (b.chest_items.length) {
    const p = document.createElement("p");
    p.className = "ml-muted";
    p.textContent = t("ml_chests") + " " + b.chest_items.map(mlName).join(", ");
    bus.append(p);
  }
  for (const fl of b.fluids || []) {  // lubricant for the express belts, or the port of a station
    const p = document.createElement("p");
    p.className = "ml-muted ml-fluid";
    const words = {south: "ml_fluid_south", station: "ml_fluid_station", joined: "ml_fluid_joined"}[fl.edge] || "ml_fluid_in";
    const served = (fl.stations || (fl.for ? [fl.for] : [])).map(mlName).join(", ");
    p.append(makeIcon(fl.name), fill(t(words), {f: mlName(fl.name), x: fl.x + 1, y: fl.y + 1, p: served}));
    bus.append(p);
  }
  const segs = el("mlSegments");
  const blockCount = b.segments.filter(s => !s.station).length;
  segs.replaceChildren(...(b.bus.length || b.chest_items.length || (b.fluids || []).length ? [bus] : []), ...b.segments.map((s, k) => {
    const card = document.createElement("article");
    card.className = "ml-seg";
    const h = document.createElement("h3");
    h.textContent = s.wagon ? fill(t("ml_wagon_seg"), {n: s.wagon.index, w: s.width})
      : s.station ? fill(t("ml_station"), {n: k + 1 - blockCount, p: mlName(s.station)})
      : fill(t("ml_seg"), {n: k + 1, w: s.width});
    if (s.planet) h.append(" ", mlPlanetMark(s.planet));
    const list = document.createElement("ul");
    list.className = "ml-made";
    for (const name of s.products) {
      const li = document.createElement("li");
      const find = document.createElement("button");
      find.type = "button"; find.className = "ml-find"; find.title = t("ml_find");
      find.append(makeIcon(name), mlName(name));
      find.onclick = () => mlFind(name);
      li.append(find);
      const v = verdict.get(name);
      if (v) {
        const tag = document.createElement("span");
        tag.className = "ml-tag " + (v.ok ? "ok" : "bad");
        const full = v.full_min != null ? ", " + fill(t("ml_v_full_at"), {t: mlMinutes(v.full_min)}) : v.full ? ", " + t("ml_v_full") : "";
        // the chest holds what its slots allow; pieces made over that wait in the machine and in the inserter's hand
        tag.textContent = v.ok ? fill(t(v.in_chest != null ? "ml_v_chest" : "ml_v_ok"), {n: v.in_chest != null ? v.in_chest : v.made}) + full : fill(t("ml_v_bad"), {n: v.made, s: v.short.map(mlName).join(", ") || "?"});
        tag.title = fill(t("ml_v_tip"), {n: v.made, c: v.in_chest != null ? v.in_chest : v.made});
        li.append(tag);
      }
      list.append(li);
    }
    card.append(h);
    if (s.wagon) {
      const w = s.wagon;
      const meta = document.createElement("p");
      meta.className = "ml-wagon-meta";
      if (!w.distinct) meta.append(t("ml_wagon_none"));
      else meta.append(makeIcon("cargo-wagon"), fill(t("ml_wagon_items"), {n: w.distinct, m: w.max_slots}), " · ", fill(t("ml_wagon_slots_used"), {u: w.used_slots, m: w.max_slots}));
      const slotsBox = document.createElement("div");
      slotsBox.className = "ml-wagon-slots";
      slotsBox.setAttribute("aria-label", t("ml_wagon_slots_t"));
      for (const sl of w.slots || []) {
        const c = document.createElement("span");
        c.className = "ml-slot-chip";
        c.append(makeIcon(sl.item), mlName(sl.item), ` ×${sl.slots}`);
        slotsBox.append(c);
      }
      const barred = w.max_slots - w.used_slots;
      if (barred > 0 && w.distinct) {
        const c = document.createElement("span");
        c.className = "ml-slot-chip barred";
        c.textContent = fill(t("ml_wagon_barred"), {n: barred});
        slotsBox.append(c);
      }
      card.append(meta, slotsBox);
    }
    card.append(list);
    for (const [key, items] of [["ml_heads", s.heads], ["ml_beside", s.helpers]]) {
      if (!items.length) continue;
      const p = document.createElement("p");
      p.className = "ml-muted ml-beside";
      p.append(t(key) + " ");
      for (const item of items) p.append(makeIcon(item), mlName(item) + " ");
      card.append(p);
    }
    return card;
  }));
  if (!document.body.classList.contains("mode-own")) mlStage(MALL.step === 4 && document.body.classList.contains("mode-mall"));
}

// The drawing of the mall is the drawing of the production line: its canvas, its look panel, zoom and moving, tips,
// belts as ribbons, inserter arrows and power. While the result of the mall is shown, the stage of the production line
// stands in the mall and draws the mall (`view` of `mall.py`, in the same form); it goes back when the mall is left.
// What the production line draws meanwhile (a running search) waits and comes back with it.
const MALL_STAGE = {on: false, saved: null, pending: null, shown: null, home: null};

function mlStage(on) {
  const stage = document.querySelector("main.stage");
  if (!MALL_STAGE.home) MALL_STAGE.home = {parent: stage.parentElement, next: stage.nextElementSibling};
  if (on && MALL.built && MALL.built.ok) {
    if (!MALL_STAGE.on) {
      MALL_STAGE.saved = {bpState, panX, panY, scale, worldW, worldH};
      MALL_STAGE.on = true;
      el("mlStageSlot").append(stage);
      MALL_STAGE.shown = null;
    }
    if (MALL_STAGE.shown !== MALL.built.view) {
      MALL_STAGE.shown = MALL.built.view;
      drawSvg(MALL.built.view, true);
    } else scheduleCanvasDraw();
    mlBeltColors();
    return;
  }
  if (!MALL_STAGE.on) return;
  MALL_STAGE.on = false;
  MALL_STAGE.shown = null;
  MALL_STAGE.home.parent.insertBefore(stage, MALL_STAGE.home.next);
  const back = MALL_STAGE.pending, s = MALL_STAGE.saved;
  MALL_STAGE.pending = null;
  if (back) { drawSvg(...back); return; }
  bpState = s.bpState; panX = s.panX; panY = s.panY; scale = s.scale; worldW = s.worldW; worldH = s.worldH;
  lastDrawn = bpState ? bpState.v : null;
  scheduleCanvasDraw();
}

// The list of the bus uses the colours the drawing gave its belts
function mlBeltColors() {
  if (!bpState || !MALL.built) return;
  const labels = document.querySelectorAll(".ml-bus .ml-belt-name");
  MALL.built.bus.forEach((belt, k) => {
    const e = bpState.entityGrid.get(`0,${belt.row}`);
    if (e && labels[k] && isBelt(e)) labels[k].style.setProperty("--belt", bpState.belts.colorOf(e));
  });
}

// A click on a product in a segment glides to its machine
function mlFind(recipe) {
  if (!MALL_STAGE.on || !bpState) return;
  const m = bpState.v.entities.find(e => e.recipe === recipe);
  if (!m) return;
  const r = el("bpCanvas").getBoundingClientRect(), s = Math.max(scale, 1.1);
  glideTo(r.width / 2 - (m.x + m.width / 2) * BP_CELL * s, r.height / 2 - (m.y + m.height / 2) * BP_CELL * s, s);
}

// ---- Wiring ----
el("mlBack").onclick = () => mlGo(MALL.step - 1);
el("mlNext").onclick = () => mlGo(MALL.step + 1);
for (const b of document.querySelectorAll("#mlLayout .om-btn")) b.onclick = () => mlSetLayout(b.dataset.layout);
for (const b of document.querySelectorAll("#mlSteps .tab-btn")) b.onclick = () => mlGo(Number(b.dataset.step));
el("mlSteps").addEventListener("keydown", e => {
  const tabs = [...document.querySelectorAll("#mlSteps .tab-btn")].filter(b => !isOff(b));
  const at = tabs.indexOf(document.activeElement);
  const to = {ArrowRight: at + 1, ArrowLeft: at - 1, Home: 0, End: tabs.length - 1}[e.key];
  if (at < 0 || to === undefined) return;
  e.preventDefault();
  const b = tabs[(to + tabs.length) % tabs.length];
  mlGo(Number(b.dataset.step));
  b.focus();
});
// The window of modes keeps Tab inside it while it is open
el("modePick").addEventListener("keydown", e => {
  if (e.key !== "Tab") return;
  const cards = [...el("modePick").querySelectorAll(".mode-card")];
  const at = cards.indexOf(document.activeElement);
  e.preventDefault();
  cards[(at + (e.shiftKey ? -1 : 1) + cards.length) % cards.length].focus();
});
el("mlAdd").onclick = () => { if (el("mlSearch").value.trim()) mlAddFromSearch(); else el("mlSearch").focus(); };
el("mlSearch").addEventListener("keydown", e => {
  if (e.key === "Enter") { e.preventDefault(); mlAddFromSearch(); return; }
  if (e.key === "Escape") { mlSuggest(false); return; }
  const step = {ArrowDown: 1, ArrowUp: -1}[e.key];
  if (!step) return;
  e.preventDefault();
  if (!el("mlSuggest").classList.contains("open")) { mlSuggest(true); return; }
  mlAt = (mlAt + step + mlHits.length) % Math.max(1, mlHits.length);
  mlSuggest(true);
});
el("mlSearch").addEventListener("input", () => { markInvalid(el("mlSearch"), false); mlAt = 0; mlSuggest(true); });
el("mlSearch").addEventListener("focus", () => mlSuggest(true));
el("mlSearch").addEventListener("blur", () => mlSuggest(false));
el("mlClear").onclick = () => { MALL.products = []; MALL.sources = {}; mlChanged(); };
numberField(el("mlTarget"), {low: 0, high: 600, step: 5, now: mlTarget, take: n => { MALL.gear.target_minutes = n; mlChanged(); }});
let mlSlotsNow = 1;
numberField(el("mlSlotsAll"), {low: 1, high: 48, whole: true, now: () => mlSlotsNow, take: n => {
  mlSlotsNow = n;
  for (const p of MALL.products) p.slots = n;
  mlChanged();
}});
el("mlRebuild").onclick = mlBuild;
el("mlStopSearch").onclick = () => {
  if (!mlDropCheck()) { mlStopSearch(); return; }
  mlRender();
  mlStatus(t("ml_check_stopped"));
};
el("mlVerify").onclick = mlVerify;
// After a copy: how to paste it in the game, under the buttons
function mlCopy(btn, get) {
  copyText(btn, get).then(() => {
    if (!btn.classList.contains("good")) return;  // the button says that the copy failed
    const state = mlStateOfBuilt();  // what the player takes to the game: offered again after the page is opened anew
    if (state) { MALL.kept = state; keepSoon(); }
    let note = el("mlPasteHow");
    if (!note) {
      note = document.createElement("p");
      note.id = "mlPasteHow"; note.className = "ml-muted"; note.setAttribute("role", "status");
      btn.parentElement.after(note);
    }
    const open = !note.textContent;
    note.textContent = t("paste_how");
    note.dataset.on = "1";
    if (open) move(note, [{opacity: 0, transform: "translateY(-6px)"}, {opacity: 1, transform: "none"}], 260);
  });
}
el("mlCopyBook").onclick = () => mlCopy(el("mlCopyBook"), () => MALL.built && MALL.built.book);
el("mlCopyWhole").onclick = () => mlCopy(el("mlCopyWhole"), () => MALL.built && MALL.built.whole);
el("mlAddMore").onclick = () => {
  const state = mlStateOfBuilt();
  if (state) mlEnterAdd(state);
};
for (const c of document.querySelectorAll(".mode-card")) c.onclick = () => pickMode(c.dataset.mode);
el("btnMode").onclick = showModePick;
el("modePick").addEventListener("click", e => { if (e.target === el("modePick")) leaveModePick(); });
document.addEventListener("keydown", e => { if (e.key === "Escape" && el("modePick").classList.contains("open")) leaveModePick(); });

// The language changes the texts drawn here too
{
  const before = setLang;
  setLang = async function (lang) {
    await before(lang);
    el("btnModeName").textContent = modeName();
    if (typeof ownWords === "function") ownWords();
    if (typeof powerWords === "function") powerWords();
    if (MALL.options) {
      el("mlPresets").replaceChildren();
      mlFillSelects();
      mlRender();
    }
  };
}
