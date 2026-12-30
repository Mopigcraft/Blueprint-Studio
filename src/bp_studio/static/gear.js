// Machines, belts and modules: ready sets and the player's own, "what do you have in your game?", the furnaces,
// what a save of the game has unlocked, and the lists with pictures.
// Sets of machines, belts and modules: a few ready ones and the user's own
const GEAR = ["selModulePreset", "selMachElec", "selMachMetal", "selMachChem", "selMachAsm", "selBelt", "selInserter", "selPole", "selQuality", "selFurnace"];  // only ever add at the end: kept sets are lists in this order
const READY_SETS = {
  early: ["none", "assembling-machine-1", "assembling-machine-1", "chemical-plant", "assembling-machine-1", "transport-belt", "inserter", "small-electric-pole", "normal", "stone-furnace"],
  mid: ["nauvis_tier1", "assembling-machine-2", "assembling-machine-2", "chemical-plant", "assembling-machine-2", "fast-transport-belt", "bulk-inserter", "medium-electric-pole", "normal", "steel-furnace"],
  nauvis: ["midgame_tier2", "assembling-machine-3", "assembling-machine-3", "chemical-plant", "assembling-machine-3", "express-transport-belt", "bulk-inserter", "auto_substation", "normal", "electric-furnace"],
  planets: ["midgame_tier2", "electromagnetic-plant", "foundry", "chemical-plant", "assembling-machine-3", "turbo-transport-belt", "stack-inserter", "auto_substation", "normal", "electric-furnace"],
  end: ["max_prod_speed_beacons", "electromagnetic-plant", "foundry", "cryogenic-plant", "assembling-machine-3", "turbo-transport-belt", "stack-inserter", "auto_substation", "normal", "electric-furnace"],
  eco: ["eco_low_power", "electromagnetic-plant", "foundry", "chemical-plant", "assembling-machine-3", "turbo-transport-belt", "stack-inserter", "auto_substation", "normal", "electric-furnace"],
};
let ownSets = PREFS.gear_sets && typeof PREFS.gear_sets === "object" ? {...PREFS.gear_sets} : {};
const gearNow = () => GEAR.map(id => el(id).value);
function useGear(values) {
  GEAR.forEach((id, i) => { if ([...el(id).options].some(o => o.value === values[i])) el(id).value = values[i]; });
  appliedWhole.add("gear");
  gearChanged();
}
// ---- what the player has ----
// The four answers to "What do you have in your game?": a ready set each, and for a beginner a small goal
const HAVE = {
  start: {set: "early", rate: 1},
  mid: {set: "mid"},
  late: {set: "nauvis"},
  space: {values: ["midgame_tier2", "assembling-machine-3", "foundry", "chemical-plant", "assembling-machine-3", "turbo-transport-belt", "stack-inserter", "auto_substation", "normal", "electric-furnace"]},
};
// A beginner's set comes with 1/s; leaving that answer brings the earlier rate back, unless the player changed it since
function rateForHave(key, rate, kept) {
  if (HAVE[key].rate) return {rate: HAVE[key].rate, kept: rate === HAVE[key].rate ? kept : rate};
  return {rate: kept && rate === HAVE.start.rate ? kept : rate};
}
// Somebody new is asked until they answer or close the window; `ask` keeps that over a reload. Old players are not asked
const somebodyToAsk = prefs => !!(prefs.ask ?? (!prefs.gear && !prefs.product));
// ---- end of what the player has ----
// Icon panels need the circuit network (green science): off with the first set, back on with the next
let panelsTaken = !!PREFS.panels_taken;  // kept: otherwise a reload leaves them off for good
function useReady(id, values = READY_SETS[id]) {
  const panels = el("chkSignposts");
  if (id === "early" && panels.checked) { panels.checked = false; panelsTaken = true; }
  else if (id !== "early" && panelsTaken) { panels.checked = true; panelsTaken = false; }
  useGear(values);
}
async function chooseHave(key) {
  el("dlgWelcome").close();
  await ready;  // the lists are filled
  const have = HAVE[key], was = welcomeReplaces ? haveNow() : null;
  el("selPlanetPreset").value = "nauvis_main_bus";
  useReady(have.set, have.values);
  const {rate, kept} = rateForHave(key, rateNow, PREFS.have_rate);
  if (rate !== rateNow) setRate(rate);
  PREFS.have_rate = kept;
  PREFS.have = key;  // the mall reads it
  await refreshSupplyPreview(true);
  appliedWhole.add("sources");
  renderSpeedPicks();
  keepSoon();
  if (was) offerUndo(key, was);
}
// What an answer replaces, to put it back with one click
const haveNow = () => ({gear: gearNow(), planet: el("selPlanetPreset").value, sources: SOURCES.map(valueOf), outside: [...externalItemsSet],
  speed: [...speedSet], rate: rateNow, panels: el("chkSignposts").checked, taken: panelsTaken, have: PREFS.have, kept: PREFS.have_rate, mall: mlGearNow()});
let haveBefore = null;
function offerUndo(key, was) {
  haveBefore = was;
  el("haveUndo").firstElementChild.textContent = fill(t("wl_replaced"), {a: t(`wl_${key}`)});
  el("haveUndo").classList.add("open");
}
const dropUndo = () => { haveBefore = null; el("haveUndo").classList.remove("open"); };
async function undoHave() {
  const was = haveBefore;
  if (!was) return;
  dropUndo();
  el("selPlanetPreset").value = was.planet;
  useGear(was.gear);
  el("chkSignposts").checked = was.panels; panelsTaken = was.taken;
  setRate(was.rate);
  PREFS.have = was.have; PREFS.have_rate = was.kept;
  mlGearBack(was.mall);
  speedSet.clear(); was.speed.forEach(n => speedSet.add(n));
  await refreshSupplyPreview(true);
  SOURCES.forEach((id, i) => pick(id, was.sources[i]));
  was.outside.forEach(n => externalItemsSet.add(n));
  await refreshSupplyPreview(false);
  appliedWhole.add("sources");
  renderSpeedPicks();
  keepSoon();
}
el("chkSignposts").addEventListener("change", () => { panelsTaken = false; });  // the player's own tick
// A set chosen by hand: the notes about machines and modules must speak of the new gear
function gearPicked(use) {
  use();
  renderQualityNote();
  refreshSupplyPreview(false);
}
function gearChanged() {
  renderGearSets();
  renderFurnace();
}
// ---- the furnaces ----
// Asked about only for what comes straight out of a furnace (the server says which products those are)
let furnaces = [];
const burning = () => furnaces.length > 0 && el("selFurnace").value !== "electric-furnace";
function renderFurnace() {
  const box = el("furnacePicks"), sel = el("selFurnace");
  el("wrapFurnace").classList.toggle("on", furnaces.length > 0);  // the buttons stay while it closes
  el("furnaceFuel").classList.toggle("on", burning());
  if (!furnaces.length) return;
  if (box.children.length !== furnaces.length) {
    box.replaceChildren(...furnaces.map(id => {
      const b = document.createElement("button");
      b.type = "button"; b.className = "q-btn"; b.dataset.furnace = id;
      b.append(makeIcon(id, "ico-sm"), "");
      b.onclick = () => { sel.value = id; sel.dispatchEvent(new Event("change", {bubbles: true})); };
      return b;
    }));
  }
  for (const b of box.children) {
    b.lastChild.textContent = itemName(b.dataset.furnace);  // the game's names may arrive after the first drawing
    b.classList.toggle("active", b.dataset.furnace === sel.value);
    b.setAttribute("aria-pressed", b.dataset.furnace === sel.value);
  }
}
// ---- end of the furnaces ----
function renderGearSets() {
  const now = gearNow(), own = ownSets;
  const same = values => values.every((v, i) => v === now[i]);  // a set kept before furnaces could be chosen is shorter
  let note = t("setd_own");
  const chip = (text, values, about) => {
    const b = document.createElement("button");
    b.type = "button"; b.textContent = text; b.className = "q-btn";
    b.onclick = () => gearPicked(() => useGear(values));
    if (same(values)) { b.classList.add("active"); b.setAttribute("aria-pressed", "true"); note = about; }
    return b;
  };
  const chips = Object.entries(READY_SETS).map(([id, values]) => {
    const b = chip(t(`set_${id}`), values, t(`setd_${id}`));
    b.onclick = () => gearPicked(() => useReady(id));
    return b;
  });
  for (const [name, values] of Object.entries(own)) {
    const b = chip(name, values, t("set_mine")), x = document.createElement("button"), both = document.createElement("span");
    x.type = "button"; x.className = "q-btn"; x.textContent = "×"; x.title = `${t("set_del")}: ${name}`; x.setAttribute("aria-label", x.title);
    x.onclick = () => { delete ownSets[name]; renderGearSets(); };
    both.className = "own-set"; both.append(b, x); chips.push(both);
  }
  el("gearSets").replaceChildren(...chips);
  el("gearNote").textContent = note;
  // The same rule as `research_of` in catalog.py: the plan and the test in the game count with these bonuses
  const arm = el("selInserter").value, belt = el("selBelt").value;
  const stage = arm === "stack-inserter" ? "space" : arm !== "bulk-inserter" ? "early" : ["transport-belt", "fast-transport-belt"].includes(belt) ? "green" : "blue";
  el("researchNote").textContent = t(`research_${stage}`);
  offFor(el("chkStacked"), stage === "space" ? "" : "why_stacks", "selInserter");  // only they lay things on each other
}
// What the reader has unlocked in their own game: the server lets Factorio open a copy of the save
let fromGame = PREFS.game && Array.isArray(PREFS.game.recipes) ? PREFS.game : null, gameRead = 0, gameSays = "";
function renderGame() {
  const b = el("btnGameSave"), note = el("gameNote");
  b.disabled = !!gameRead;
  b.textContent = t("gs_read");
  const said = gameRead ? fill(t("gs_wait"), {n: Math.round((Date.now() - gameRead) / 1000)}) : gameSays ? t(gameSays)
    : fromGame ? [fill(t("gs_now"), {save: fromGame.save, recipes: fromGame.recipes.length, ...fromGame.bonus}), fromGame.held_back ? fill(t("gs_held"), {item: itemName(fromGame.held_back)}) : ""].join(" ").trim() : t("gs_hint");
  const ticking = gameRead && note.dataset.waits;
  if (note.textContent !== said) ticking ? note.textContent = said : glide(el("wrapGame"), () => { note.textContent = said; });
  if (gameRead) note.dataset.waits = "1"; else delete note.dataset.waits;
  el("wrapUnlocked").classList.toggle("hidden", !fromGame);
}
async function listGameSaves() {
  if (gameRead) return;
  let list = [];
  try { const r = await fetch("/api/game-saves"); if (r.ok) list = await r.json(); } catch (_) {}
  const sel = el("selGameSave"), was = sel.value;
  sel.replaceChildren(...list.map(g => new Option(`${g.name}, ${new Date(g.time).toLocaleString(numLocale(), {dateStyle: "medium", timeStyle: "short"})}`, g.name)));
  if (list.some(g => g.name === was)) sel.value = was;
  el("wrapGame").classList.toggle("hidden", !list.length);
  renderGame();
}
el("btnGameSave").onclick = async () => {
  gameSays = ""; gameRead = Date.now(); renderGame();
  const clock = setInterval(renderGame, 1000);
  try {
    const r = await fetch("/api/game-saves", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({name: el("selGameSave").value})});
    const got = await r.json();
    if (r.ok) {
      const {gear, ...rest} = got;
      fromGame = rest;
      gearPicked(() => useGear(GEAR.map(id => gear[id] || el(id).value)));
      renderRecipeGrid();
    } else gameSays = got.detail && I18N.en[got.detail.code] ? got.detail.code : "gs_failed";
  } catch (_) { gameSays = "gs_failed"; }
  clearInterval(clock); gameRead = 0; renderGame(); keepSoon();
};
el("gearSave").onsubmit = ev => {
  ev.preventDefault();
  const name = el("txtGearName").value.trim();
  if (!name) { el("txtGearName").focus(); return; }
  ownSets[name] = gearNow();
  el("txtGearName").value = "";
  renderGearSets();
};
for (const id of GEAR) el(id).addEventListener("change", gearChanged);
el("selFurnace").addEventListener("change", () => refreshSupplyPreview(false));

function fillSelect(sel, items, def, labelMap = null) {
  const cur = sel.value || def;
  sel.textContent = "";
  for (const it of items) {
    const id = typeof it === "string" ? it : it.id;
    const own = dict("lists")[id === "none" && sel.id === "selTile" ? "tile_none" : id];
    const lbl = (labelMap && labelMap[id]) || own || (typeof it === "string" ? it : it.label);
    const o = document.createElement("option");
    o.value = id; o.textContent = lbl;
    if (id === cur) o.selected = true;
    sel.appendChild(o);
  }
}

// Every assembler may make circuits and metal parts too, so each of the three lists offers all of them
function withAssemblers(list) {
  return [...list, ...catalog.machine_options.assembling.filter(a => !list.some(x => x.id === a.id))];
}
function fillLists() {
  fillSelect(el("selModulePreset"), catalog.module_presets, "midgame_tier2");
  fillSelect(el("selMachElec"), withAssemblers(catalog.machine_options.electronics), "assembling-machine-3");
  fillSelect(el("selMachMetal"), withAssemblers(catalog.machine_options.metallurgy), "foundry");
  fillSelect(el("selMachChem"), catalog.machine_options.chemistry, "chemical-plant");
  fillSelect(el("selMachAsm"), catalog.machine_options.assembling, "assembling-machine-3");
  fillSelect(el("selFurnace"), catalog.machine_options.furnace, "electric-furnace");
  fillSelect(el("selQuality"), catalog.qualities, "normal");
  fillSelect(el("selTile"), catalog.tile_modes, "tile_x");
  fillSelect(el("selBelt"), catalog.belts, "turbo-transport-belt");
  fillSelect(el("selInserter"), catalog.inserters, "stack-inserter");
  fillSelect(el("selPole"), catalog.poles, "auto_substation");
  for (const [id, icon] of ICON_SELECTS) skinSelect(el(id), icon);
}

// Buildings are easier to find by their picture: these lists show one beside every name. The <select> stays underneath
// (its value, its change event and every place that sets it keep working); a button with a menu stands in front of it.
const POLE_ICON = {auto_substation: "substation", substation: "substation"};
const ICON_SELECTS = [
  ["selMachElec", n => n], ["selMachMetal", n => n], ["selMachChem", n => n], ["selMachAsm", n => n],
  ["selBelt", n => n], ["selInserter", n => n], ["selPole", n => POLE_ICON[n] || n],
];
function skinSelect(sel, icon) {
  let skin = sel.nextElementSibling && sel.nextElementSibling.classList.contains("pick-skin") ? sel.nextElementSibling : null;
  if (!skin) {
    skin = document.createElement("div");
    skin.className = "ml-pick pick-skin";
    sel.after(skin);
    sel.classList.add("skinned");
    sel.tabIndex = -1;
    sel.setAttribute("aria-hidden", "true");
    // Whoever sets the value (a preset, a saved set, a read save) also turns the face of the button
    const own = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value");
    Object.defineProperty(sel, "value", {get() { return own.get.call(this); }, set(v) { own.set.call(this, v); if (sel.pickFace) sel.pickFace(); }, configurable: true});
    sel.addEventListener("change", () => sel.pickFace && sel.pickFace());
  }
  const btn = document.createElement("button");
  btn.type = "button"; btn.className = "btn ml-pick-btn";
  btn.setAttribute("aria-haspopup", "listbox"); btn.setAttribute("aria-expanded", "false");
  const label = sel.previousElementSibling;
  if (label) btn.setAttribute("aria-label", label.textContent);
  const menu = document.createElement("div");
  menu.className = "menu down"; menu.setAttribute("role", "listbox");
  const arrow = () => {
    const a = document.createElementNS(SVG_NS, "svg");
    for (const [k, v] of [["width", "12"], ["height", "8"], ["viewBox", "0 0 12 8"], ["aria-hidden", "true"]]) a.setAttribute(k, v);
    const p = document.createElementNS(SVG_NS, "path");
    for (const [k, v] of [["d", "M1 1l5 5 5-5"], ["fill", "none"], ["stroke", "currentColor"], ["stroke-width", "2"], ["stroke-linecap", "round"]]) p.setAttribute(k, v);
    a.append(p);
    return a;
  };
  let show = () => {};
  const picture = n => { const at = icon(n); return at ? makeIcon(at) : Object.assign(document.createElement("i"), {className: "ico-sm"}); };  // no picture: its place stays empty
  for (const o of sel.options) {
    if (o.hidden) continue;
    const b = document.createElement("button"); b.disabled = o.disabled;
    b.type = "button"; b.dataset.value = o.value; b.setAttribute("role", "option");
    const name = document.createElement("span"); name.textContent = o.textContent;
    b.append(picture(o.value), name);
    b.onclick = () => {
      show(false); btn.focus();
      if (sel.value === o.value) return;
      sel.value = o.value;
      sel.dispatchEvent(new Event("change", {bubbles: true}));
    };
    menu.append(b);
  }
  let face = null;  // what the button shows now
  sel.pickFace = () => {
    const o = sel.selectedOptions[0], words = o ? o.textContent : "", at = icon(sel.value), now = `${at}|${words}`;
    for (const b of menu.children) b.setAttribute("aria-checked", String(b.dataset.value === sel.value));
    if (now === face) return;  // set to what it was: a new picture would only blink
    face = now;
    const name = document.createElement("span"); name.className = "pick-name"; name.textContent = words;
    const img = at ? makeIcon(at) : null;
    if (img) { img.loading = "eager"; img.onerror = () => { img.style.visibility = "hidden"; }; }  // a missing picture keeps its place
    btn.replaceChildren(...(img ? [img] : []), name, arrow());
  };
  skin.replaceChildren(btn, menu);
  show = wireMenu(btn, menu);
  sel.pickFace();
}
