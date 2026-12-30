// The controls at the top, the copy buttons and the picture to show, and the saved blueprints.
el("txtRecipeSearch").oninput = renderRecipeGrid;
el("chkUnlocked").addEventListener("change", renderRecipeGrid);
el("selModulePreset").addEventListener("change", () => { renderSpeedPicks(); renderQualityNote(); });
for (const id of ["selMachElec", "selMachMetal", "selMachChem", "selMachAsm"]) el(id).addEventListener("change", () => refreshSupplyPreview(false));
el("selPlanetPreset").onchange = () => refreshSupplyPreview(true);
for (const id of ["selIron", "selCopper", "selWater", "selOil", "selPlastic"]) el(id).onchange = () => refreshSupplyPreview(false);
el("rngRate").oninput = e => setRate(sliderToRate(e.target.value), "slider");
el("numRate").oninput = () => { el("rateNote").classList.remove("on"); readRate(); };
el("numRate").onfocus = e => e.target.select();
el("numRate").onblur = takeRate;
el("numRate").onkeydown = e => rateKeys(e, unitNow(), rateNow, setRate, () => { takeRate(); e.target.select(); });
el("unitMenu").onclick = ev => {
  const b = ev.target.closest("[data-unit]");
  if (!b) return;
  if (b.getAttribute("aria-disabled")) { ev.stopPropagation(); return; }
  if (ev.detail === 0) el("btnUnit").focus();
  rateUnit = b.dataset.unit;
  setRate(rateNow);
  move(el("btnUnit"), [{opacity: .3, transform: "translateY(-4px)"}, {opacity: 1, transform: "none"}], 200);
};
setRate(8);
el("rngWorkers").oninput = e => {
  el("lblWorkers").textContent = `${e.target.value} / ${maxCpu}`;
  pushLiveWorkers(e.target.value);
};
window.addEventListener("resize", () => { if (currentSim && el("dlgChart").open) drawGeekChart(currentSim); });
// The drawing area has no fixed size, so the picture follows it
new ResizeObserver(() => { if (bpState) fitViewport(worldW, worldH); else scheduleCanvasDraw(); }).observe(el("bpCanvas"));
el("btnStart").onclick = () => { dropUndo(); startSimulation(); };
el("btnOn").onclick = () => { dropUndo(); startSimulation(true); };
el("btnStop").onclick = async () => {
  if (!activeSimId) return;
  el("btnStop").disabled = true;
  el("btnStop").textContent = t("btn_stopping");
  stopAsked = activeSimId;
  setStatus(t("st_stopping"));
  el("statusTxt").classList.remove("warn");
  await fetch(`/api/sim/${activeSimId}/stop`, {method: "POST"});
};
// The look of the drawing is the reader's choice and is remembered
const LOOK = ["ovPower", "ovBeacon", "lkArrows", "lkInserters", "lkFluids", "lkAmounts", "lkModules", "lkRequesters", "lkItems", "lkMove", "lkDots", "lkSimple", "lkStyle", "lkSize"];
const savedLook = PREFS.look || {};
for (const id of LOOK) {
  const n = el(id), key = n.type === "checkbox" ? "checked" : "value";
  if (id in savedLook) n[key] = savedLook[id];
  n.oninput = scheduleCanvasDraw;
}
// Things move on the belts only where they are drawn and motion is wanted
function moveOff() { offFor(el("lkMove"), calmMotion.matches ? "why_move_calm" : el("lkItems").checked ? "" : "why_move_items"); scheduleCanvasDraw(); }
el("lkItems").addEventListener("change", moveOff);
moveOff();
el("btnFit").onclick = () => { if (bpState) fitViewport(worldW, worldH, true); };
const shownString = async () => activeLayout().blueprint_string || loadBlueprintString(currentSim, activeVariantIdx);
// ---- where the test copy is made ----
// The server makes it from a result or a saved block. A step or a moment of the search has one only when it is one of
// the results; "" otherwise, so another layout is never given in its place
function testPlace(save, sim, shown, idx, lang) {
  if (save) return `/api/saves/${encodeURIComponent(save.save.id)}/test/${idx}`;
  const things = JSON.stringify(shown.entities);
  const at = sim.variants[idx] === shown ? idx : sim.variants.findIndex(v => JSON.stringify(v.entities) === things);
  return at < 0 ? "" : `/api/sim/${sim.sim_id}/test/${at}?version=${sim.version}&lang=${lang}`;
}
// ---- end of where the test copy is made ----
// The shown layout with endless chests on its inputs and outputs, to run it in the editor of Factorio
async function testString() {
  for (let tries = 0; tries < 20; tries++) {
    const url = testPlace(openedSave, currentSim, activeLayout(), activeVariantIdx, currentLang);
    if (!url) { showNote("copyNote", [t("cp_test_later")]); return ""; }
    const r = await fetch(url);
    if (r.ok) return (await r.json()).blueprint_string;
    if (r.status !== 409) break;
    await new Promise(ok => setTimeout(ok, 300));  // the search found a newer result: the page shows it in a moment
  }
  return "";
}
async function bookString() {
  if (openedSave) return openedSave.book_string || shownString();  // a saved blueprint is alone, unless it is a book
  const r = await fetch(`/api/sim/${currentSim.sim_id}/book?lang=${currentLang}`);
  return r.ok ? (await r.json()).book_string : "";
}
el("btnCopyBp").onclick = e => { if (activeLayout()) copyText(e.target, heatedBook(shownSim()) ? bookString : shownString, noteCopy); };
el("btnCopyBook").onclick = e => { if (activeLayout()) copyText(e.target, bookString, noteCopy); };
el("copyMenu").onclick = ev => {
  const what = ev.target.closest("[data-copy]"), btn = el("btnCopyBp");
  if (!what || !activeLayout()) return;
  if (ev.detail === 0) el("btnCopyMore").focus();
  if (what.dataset.copy === "card") saveCard(btn).catch(err => { console.error(err); tell(btn, t("copy_fail"), false); });
  else copyText(btn, {book: bookString, test: testString}[what.dataset.copy] || shownString, noteCopy);
};
document.addEventListener("keydown", ev => {
  if (ev.key !== "Escape") return;
  const look = document.querySelector(".layers");
  if (el("legend").classList.contains("open")) { showLegend(false); el("btnLegend").focus(); return; }
  const own = document.querySelector("#moreList .menu.open");  // the unit list of an added product
  if (own) { MENUS.get(own)(false); own.parentElement.querySelector(".unit").focus(); }
  else if (el("unitMenu").classList.contains("open")) { showUnitMenu(false); el("btnUnit").focus(); }
  else if (el("copyMenu").classList.contains("open")) { showCopyMenu(false); el("btnCopyMore").focus(); }
  else if (look.open) { look.open = false; look.querySelector("summary").focus(); }
  else if (el("dlgChart").open && !document.querySelector("dialog:modal")) el("dlgChart").close();
});

// A picture to show to others: the whole layout, and below it what it is
async function saveCard(btn) {
  const v = activeLayout(), sim = shownSim(), rec = catalog.recipes.find(r => r.name === sim.target_recipe);
  for (let i = 0; i < 40 && [...iconCache.values()].includes("loading"); i++) await new Promise(ok => setTimeout(ok, 100));
  const { cols, rows } = bpState, px = Math.max(8, Math.min(40, 4200 / Math.max(cols, rows)));
  // Writing keeps its share of the picture, however big the factory is
  const k = Math.max(1, Math.max(cols, rows) * px / 1100), foot = 108, all = goods(sim, v);
  const W = Math.max(760, cols * px / k + 280), H = rows * px / k + 48 + foot + 26 * all.length, left = (W - cols * px / k) / 2;
  const c = document.createElement("canvas"), ctx = c.getContext("2d");
  c.width = Math.round(W * k); c.height = Math.round(H * k);
  ctx.scale(k, k);
  ctx.fillStyle = skin("d-ground"); ctx.fillRect(0, 0, W, H);
  ctx.save(); ctx.translate(left, 24); ctx.scale(px / k / BP_CELL, px / k / BP_CELL); ctx.imageSmoothingQuality = "high";
  drawWorld(ctx, px / BP_CELL, 0, cols, 0, rows);
  ctx.restore();
  drawPorts(ctx, left, 24, px / k, W, H - foot - 26 * all.length, true);
  const y = H - foot - 26 * all.length, real = (sim.oracle_report && (sim.oracle_report.results || []).find(r => r.variant_id === v.variant_id) || v).real_items_per_sec;
  ctx.fillStyle = skin("panel"); ctx.fillRect(0, y, W, foot + 26 * all.length); ctx.fillStyle = skin("line"); ctx.fillRect(0, y, W, 1);
  const icon = getCachedIcon(sim.target_recipe);
  if (icon) ctx.drawImage(icon, 24, y + 26, 56, 56);
  ctx.textBaseline = "alphabetic"; ctx.textAlign = "left";
  ctx.fillStyle = skin("text"); ctx.font = '600 24px "Segoe UI", system-ui, sans-serif';
  ctx.fillText(all.length ? fill(t("line_products"), {n: all.length}) : `${rec ? recName(rec) : sim.target_recipe}, ${perSec(sim.target_items_per_sec)}`, 98, y + 46);
  ctx.font = '17px "Segoe UI", system-ui, sans-serif'; ctx.fillStyle = skin("muted");
  const facts = `${fieldsOf(v.area)}, ${v.tile_width}×${v.tile_height}${all.length ? "" : ", "}`;
  ctx.fillText(facts, 98, y + 76);
  const x = 98 + ctx.measureText(facts).width;
  const worked = real == null ? v.simulated_items_per_sec : null;
  const short = shortOf(sim, v);
  ctx.fillStyle = short ? skin("warn") : real != null ? skin("ok") : worked != null ? skin("info") : skin("muted");
  if (!all.length) ctx.fillText(short === "none" ? t("seal_none") : short ? `${t(real != null ? "seal_slow" : "seal_sim_slow")} ${perSec(real ?? worked)}` : real != null ? `${t("proven")} ${perSec(real)}` : worked != null ? `${t("seal_sim")} ${perSec(worked)}` : t(bySim() ? "not_checked" : "unmeasured"), x, y + 76);
  all.forEach((p, i) => {  // one line a product, under the size of the whole
    const row = y + 104 + 26 * i, words = `${nameOfRecipe(p.recipe)}: ${t("result_goal")} ${perSec(p.planned)}, `;
    ctx.fillStyle = skin("text"); ctx.fillText(words, 98, row);
    ctx.fillStyle = p.short ? skin("warn") : p.game ? skin("ok") : p.rate !== null ? skin("info") : skin("muted");
    ctx.fillText(p.short === "none" ? t("seal_none") : p.rate === null ? t(bySim() ? "not_checked" : "unmeasured")
      : `${t(p.game ? p.short ? "seal_slow" : "proven" : p.short ? "seal_sim_slow" : "seal_sim")} ${perSec(p.rate)}`, 98 + ctx.measureText(words).width, row);
  });
  ctx.textAlign = "right"; ctx.fillStyle = skin("muted"); ctx.font = '14px "Segoe UI", system-ui, sans-serif';
  ctx.fillText(`Blueprint Studio ${catalog.version}`, W - 24, y + 46);
  const blob = await new Promise(ok => c.toBlob(ok, "image/png")), a = document.createElement("a");
  a.href = URL.createObjectURL(blob); a.download = `${sim.target_recipe}_${v.tile_width}x${v.tile_height}.png`; a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 10000);
  tell(btn, `✓ ${t("card_done")}`);
  return c;
}

// Saved blueprints: files in the `saves` folder, the same for every browser and every version
let savedList = [];
// Filters: one row for every group of tags. Values of one group add up, different groups narrow the list down
const savePicks = new Map();
const TAG_GROUPS = ["kind", "way", "size", "modules", "belt", "supply", "extra", "version", "own"];
const tagsOf = s => [...Object.entries(s.auto_tags || {}), ...(s.version ? [["version", s.version]] : []), ...s.tags.map(x => ["own", x])];
function tagText(group, value) {
  const lists = {kind: dict("groups"), supply: dict("presets"), modules: dict("tag_modules")};
  const belt = group === "belt" && catalog && catalog.belts.find(b => b.id === value);
  return (lists[group] || {})[value] || (belt ? t(`tg_${value}`) : ["way", "size", "extra"].includes(group) ? t(`tg_${value}`) : value);
}
function pickTag(group, value) {
  const set = savePicks.get(group) || new Set();
  if (!set.delete(value)) set.add(value);
  if (set.size) savePicks.set(group, set); else savePicks.delete(group);
  renderSaves();
}
const passes = (s, but) => [...savePicks].every(([g, set]) => g === but || tagsOf(s).some(([a, b]) => a === g && set.has(b)));
function renderSaveFilters(list) {
  const rows = [];
  for (const g of TAG_GROUPS) {
    const counts = new Map();
    for (const s of list) if (passes(s, g)) for (const [a, b] of tagsOf(s)) if (a === g) counts.set(b, (counts.get(b) || 0) + 1);
    for (const v of savePicks.get(g) || []) if (!counts.has(v)) counts.set(v, 0);
    if (counts.size < 2 && !savePicks.has(g) && g !== "own") continue;  // nothing to choose from
    if (!counts.size) continue;
    const row = document.createElement("div"), name = document.createElement("span"), chips = document.createElement("div");
    name.textContent = t(`tg_g_${g}`); chips.className = "chips";
    for (const [v, n] of [...counts].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))) {
      const b = document.createElement("button"), i = document.createElement("i"), on = !!(savePicks.get(g) || new Set()).has(v);
      b.type = "button"; b.className = "q-btn" + (on ? " active" : ""); b.setAttribute("aria-pressed", on);
      i.textContent = n; b.append(tagText(g, v), i); b.onclick = () => pickTag(g, v);
      chips.append(b);
    }
    row.append(name, chips); rows.push(row);
  }
  const n = [...savePicks.values()].reduce((a, set) => a + set.size, 0);
  el("filterCount").textContent = n || "";
  el("filterBox").classList.toggle("hidden", !rows.length);
  el("saveFilters").replaceChildren(...rows);
}
async function savesCall(path, method = "GET", body) {
  const r = await fetch(`/api/saves${path}`, {method, ...(body ? {headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)} : {})});
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  return r.json();
}
async function loadSaves() {
  try {
    const trash = el("chkSaveTrash").checked, got = await savesCall(trash ? "?trash=true" : "");
    savedList = got.saves;
    if (!trash) el("savesCount").textContent = savedList.length ? `(${savedList.length})` : "";
    el("saveFolder").textContent = `${t("sv_folder")} ${got.folder}`;
    renderSaves();
  } catch (err) {
    el("saveList").textContent = `${t("sv_fail")}: ${err.message}`;
  }
}
// The name the server gives by itself ("iron-plate 8/s") is shown with the product's name in the page's language. The
// file keeps it as it is, and a name of the player's own is left alone
function saveName(s) {
  if (s.name !== `${s.recipe} ${Number(Number(s.goal).toPrecision(6))}/s`) return s.name;
  const one = (recipe, rate) => `${recName(catalog && catalog.recipes.find(r => r.name === recipe)) || recipe} ${fmtNum(Number(rate), 3, 0)}/s`;
  return s.products?.length ? s.products.map(p => one(p.recipe, p.planned)).join(" + ") : one(s.recipe, s.goal);
}
function renderSaves() {
  const q = el("txtSaveSearch").value.trim().toLowerCase(), trash = el("chkSaveTrash").checked;
  const order = {
    new: (a, b) => String(b.created).localeCompare(String(a.created)), area: (a, b) => (a.area || 0) - (b.area || 0),
    rate: (a, b) => (b.real || b.goal || 0) - (a.real || a.goal || 0), name: (a, b) => saveName(a).localeCompare(saveName(b)),
  }[el("selSaveSort").value];
  const open = new Set([...el("saveList").querySelectorAll("details[open]")].map(d => d.dataset.id));
  const titleOf = s => recName(catalog && catalog.recipes.find(r => r.name === s.recipe)) || s.recipe;
  // Every word has to be somewhere: in the name, product, note or any tag
  const words = q.split(/\s+/).filter(Boolean), star = el("chkSaveStar").checked;
  const found = savedList.filter(s => {
    const text = [saveName(s), s.name, s.recipe, titleOf(s), ...(s.products || []).flatMap(p => [p.recipe, nameOfRecipe(p.recipe)]), s.note, ...tagsOf(s).map(([g, v]) => tagText(g, v))].join(" ").toLowerCase();
    return (!star || s.star) && words.every(w => text.includes(w));
  });
  renderSaveFilters(found);
  const shown = found.filter(s => passes(s))
    .sort((a, b) => (b.star ? 1 : 0) - (a.star ? 1 : 0) || order(a, b));
  const list = el("saveList"), narrowed = shown.length < savedList.length;
  el("saveFound").textContent = savedList.length ? `${t("sv_found")} ${shown.length}${narrowed ? ` / ${savedList.length}` : ""}` : "";
  el("btnSaveClear").classList.toggle("hidden", !(q || star || savePicks.size));
  if (!shown.length) { list.textContent = t(savedList.length ? "sv_none" : trash ? "sv_no_trash" : "sv_empty"); return; }
  glide(list, () => list.replaceChildren(...shown.map(s => saveRow(s, trash, open.has(s.id), titleOf(s)))));
}
function saveRow(s, trash, open, title) {
  const row = document.createElement("div"); row.className = "save"; row.dataset.key = s.id;
  const make = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text != null) n.textContent = text; return n; };
  const button = (text, act, cls = "btn") => { const b = make("button", cls, text); b.type = "button"; b.onclick = () => act(b).catch(err => setStatus(`${t("sv_fail")}: ${err.message}`, true)); return b; };
  const change = async what => {
    try { Object.assign(s, await savesCall(`/${encodeURIComponent(s.id)}`, "PATCH", what)); savedAgain("nosave_change"); }
    catch (err) { notSaved("nosave_change"); throw err; }
  };
  const name = make("input", "save-name"); name.type = "text"; name.maxLength = 120; name.value = saveName(s); name.setAttribute("aria-label", t("sv_label")); name.disabled = trash;
  name.onchange = () => { if (name.value.trim()) change({name: name.value.trim()}).catch(() => {}); else name.value = saveName(s); };  // not kept: what was typed stays
  name.onkeydown = ev => { if (ev.key === "Enter") name.blur(); };
  const worked = s.real == null ? s.simulated : null;
  const all = goods({target_recipe: s.recipe}, s);
  const got = s.real ?? worked, short = all.length ? "" : s.book || got == null || !s.goal ? "" : !(got > 0) ? "none" : simPasses(got, s.goal) ? "" : "slow";
  const facts = make("div", "facts"), real = make("span", short ? "slow" : s.real != null ? "proven" : worked != null ? "simulated" : "",
    short === "none" ? t("seal_none") : short ? `${t(s.real != null ? "seal_slow" : "seal_sim_slow")} ${perSec(got)}` : s.real != null ? `${t("proven")} ${perSec(s.real)}` : worked != null ? `${t("seal_sim")} ${perSec(worked)}` : t("unmeasured"));
  if (all.length) facts.append(`${fieldsOf(s.area || 0)} (${s.width}×${s.height}), ${String(s.created).slice(0, 16).replace("T", " ")}, ${t("sv_version")} ${s.version}`, ...all.map(p => goodLine(p, true)));
  else facts.append(`${title}, ${fieldsOf(s.area || 0)} (${s.width}×${s.height}), `, real, `, ${String(s.created).slice(0, 16).replace("T", " ")}, ${t("sv_version")} ${s.version}`);
  const acts = make("div", "acts");
  if (trash) acts.append(button(t("sv_restore"), async () => { await savesCall(`/${encodeURIComponent(s.id)}/restore`, "POST"); await loadSaves(); }));
  else {
    const star = button(s.star ? "★" : "☆", async b => { await change({star: !s.star}); renderSaves(); }, "btn star");
    star.setAttribute("aria-pressed", !!s.star); star.title = t("sv_star"); star.setAttribute("aria-label", t("sv_star"));
    acts.append(star, button(t("sv_open"), () => openSave(s), "btn soft"));
  }
  const marks = make("div", "marks");
  for (const [g, v] of tagsOf(s)) if (g !== "version" && g !== "supply") {
    const b = make("button", g === "own" ? "own" : "", tagText(g, v)); b.type = "button"; b.title = t("sv_only"); b.onclick = () => { if (!(savePicks.get(g) || new Set()).has(v)) pickTag(g, v); };
    marks.append(b);
  }
  row.append(makeIcon(s.recipe, ""), name, facts, acts, marks);
  if (trash) return row;
  const more = make("details"); more.dataset.id = s.id; more.open = open;
  const body = make("div", "more"), note = make("textarea"), tags = make("input"), noteBox = make("label", "field"), tagBox = make("label", "field");
  note.value = s.note; note.maxLength = 4000; note.onchange = () => change({note: note.value}).catch(err => setStatus(`${t("sv_fail")}: ${err.message}`, true));
  tags.type = "text"; tags.value = s.tags.join(", ");
  tags.onchange = () => change({tags: tags.value.split(",").map(x => x.trim()).filter(Boolean).slice(0, 20)}).then(renderSaves).catch(err => setStatus(`${t("sv_fail")}: ${err.message}`, true));
  noteBox.append(make("span", "", t("sv_note")), note); tagBox.append(make("span", "", t("sv_tags")), tags);
  const foot = make("div");
  foot.append(
    button(t("sv_settings"), async () => { await applySettings(s.settings); el("dlgSaves").close(); setStatus(t("sv_settings_done")); }),
    button(t("btn_copy_bp"), b => copyText(b, async () => { const got = await savesCall(`/${encodeURIComponent(s.id)}`); return got.book_string || got.layout.blueprint_string; })),
    button(t("sv_delete"), async () => { await savesCall(`/${encodeURIComponent(s.id)}`, "DELETE"); if (openedSave && openedSave.save.id === s.id) closeSave(); await loadSaves(); }),
  );
  body.append(noteBox, tagBox, make("span", "hint", t("sv_log")), make("pre", "log", s.log.join("\n")), foot);
  more.append(make("summary", "", t("sv_more")), body);
  row.append(more);
  return row;
}
async function openSave(s) {
  const got = await savesCall(`/${encodeURIComponent(s.id)}`);
  openedSave = {sim_id: "", save: got.save, status: "converged", target_recipe: got.save.recipe, target_items_per_sec: got.save.goal, variants: got.layouts || [got.layout], milestones: [],
    book: got.save.book || null, book_string: got.book_string || ""};  // a book of blocks comes back whole
  activeVariantIdx = savedBlocks[s.id] || 0;
  activeStep = null;
  el("dlgSaves").close();
  renderActiveSim(true);
}
function closeSave() {
  openedSave = null; activeVariantIdx = 0;
  if (currentSim && currentSim.variants && currentSim.variants.length) renderActiveSim(true);
  else {  // nothing behind the save: its cards, notes and drawing leave with it
    renderResultHead(); showWorking(true); showWorking(!!activeSimId);
    if (!activeSimId) { document.body.classList.add("bare"); el("emptyHint").classList.remove("hidden"); }
  }
}
// Everything at the top and in the windows as it was for this search
async function applySettings(req) {
  const c = req.config, rec = catalog.recipes.find(r => r.name === c.target_recipe), has = (id, v) => [...el(id).options].some(o => o.value === v);
  selectedRecipe = c.target_recipe;
  moreProducts = cleanMore(moreTaken(c.more_products), selectedRecipe, catalog.recipes, [RATE_LEAST, RATE_MOST]);  // none in older saves
  renderProducts();
  setTargetBadge(c.target_recipe, rec ? recName(rec) : c.target_recipe);
  const rate = c.target_items_per_sec;
  useGear([c.module_preset, c.machines.electronics, c.machines.metallurgy, c.machines.chemistry, c.machines.assembling, c.belt_tier, c.inserter_tier, c.pole_type, c.quality, c.machines.furnace]);
  setRate(rate);
  speedSet.clear(); (c.speed_recipes || []).forEach(n => speedSet.add(n));
  if (has("selTile", c.tile_mode)) el("selTile").value = c.tile_mode;
  el("selHeating").value = c.aquilo_heating || "auto";  // saved before 1.5.6: there was no such setting
  if (has("selModules", req.modules)) el("selModules").value = req.modules;
  const ores = c.supply.planet_preset === "nauvis_raw_ores";  // an older choice: the same as the main bus with ores as the source
  el("selPlanetPreset").value = ores ? "nauvis_main_bus" : c.supply.planet_preset;
  allIntermediatesCache = [];
  await refreshSupplyPreview(true);
  for (const [id, key] of [["selIron", "iron_source"], ["selCopper", "copper_source"], ["selWater", "water_source"], ["selOil", "oil_source"], ["selPlastic", "plastic_source"]]) {
    const from = ores && c.supply[key] === "auto" && has(id, "ores") ? "ores" : c.supply[key];
    if (has(id, from)) el(id).value = from;
  }
  for (const item of c.supply.external_items) externalItemsSet.add(item);
  await refreshSupplyPreview(false);
  renderRecipeGrid();
}
el("txtSaveSearch").oninput = el("selSaveSort").onchange = renderSaves;
el("chkSaveTrash").onchange = loadSaves;
el("chkSaveStar").onchange = renderSaves;
el("btnSaveClear").onclick = () => { savePicks.clear(); el("txtSaveSearch").value = ""; el("chkSaveStar").checked = false; renderSaves(); };
el("btnSave").onclick = async e => {
  if (!currentSim || !currentSim.sim_id) return;
  const block = currentSim.book && !activeStep && !activeSnap ? activeVariantIdx : -1;  // as shown when pressed: saving takes a moment
  try {
    const got = await savesCall("", "POST", {sim_id: currentSim.sim_id, milestone: activeStep || "", snap: activeSnap ? activeSnap.snap : 0, index: activeVariantIdx, lang: currentLang});
    if (block >= 0) { savedBlocks[got.id] = block; keepSoon(); }
    tell(e.target, t(got.existed ? "sv_existed" : "sv_saved"));
    savedAgain("nosave_work");
    loadSaves();
  } catch (err) { console.error(err); saveWarnShut = ""; notSaved("nosave_work"); }  // every press of Save gets an answer
};

