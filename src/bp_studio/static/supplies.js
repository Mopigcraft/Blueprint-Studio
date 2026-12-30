// The language and the computer's load, the list of products, "Supplies and technology" with its notes,
// and the rate field.
// The banner above the drawing: the drawing, and the mall's line with its Stop, begin where it ends
function fitWarn() {
  const warn = el("gameWarn");
  document.documentElement.style.setProperty("--warn-h", warn.hidden ? "0px" : `${warn.offsetHeight}px`);
}
new ResizeObserver(fitWarn).observe(el("gameWarn"));
new MutationObserver(fitWarn).observe(el("gameWarn"), {attributes: true, attributeFilter: ["hidden"]});
function renderGameWarn() {
  const game = catalog && catalog.game_check || {};
  el("gameWarn").dataset.problem = game.problem || "";
  if (game.problem) el("gameWarnText").textContent = fill(t("gm_" + game.problem), {v: game.version});
}
// The words that stand in the page itself: no answer of the server is needed for them
function writeWords() {
  for (const n of document.querySelectorAll("[data-i18n]")) n.textContent = t(n.getAttribute("data-i18n"));
  for (const n of document.querySelectorAll("[data-i18n-placeholder]")) n.setAttribute("placeholder", t(n.getAttribute("data-i18n-placeholder")));
  for (const n of document.querySelectorAll("[data-i18n-title]")) n.title = t(n.getAttribute("data-i18n-title"));
  for (const n of document.querySelectorAll("[data-i18n-label]")) n.setAttribute("aria-label", t(n.getAttribute("data-i18n-label")));
}
async function setLang(lang) {
  currentLang = pickLang([lang]);
  try { localStorage.setItem("bp_studio_lang", currentLang); } catch { /* private window */ }  // for the page on GitHub Pages before the helper answers
  const pick = el("selLang");
  if (!pick.options.length) pick.replaceChildren(...LANGS.map(([code, name]) => new Option(name, code)));
  document.documentElement.lang = currentLang;
  if (el("selLang").value !== currentLang) el("selLang").value = currentLang;
  await loadGameNames();  // names of items from the game, in this language
  recipeNames = null;
  const shownRec = catalog && catalog.recipes.find(r => r.name === selectedRecipe);
  if (shownRec) setTargetBadge(shownRec.name, recName(shownRec));
  writeWords();
  if (!activeSimId && !currentSim) setStatus(t("idle_lbl"));
  if (catalog) {
    renderCatPills();
    fillSelect(el("selPlanetPreset"), catalog.planet_presets, "nauvis_main_bus", dict("presets"));
    fillLists(); renderSpeedPicks();
    renderPlanetNote(); renderGameWarn();
    if (shownSim()) renderActiveSim(false);
    renderAlgorithms();
    showSteps(currentSim && currentSim.steps);
    renderGearSets(); renderGame();
    renderRecipeGrid();
    refreshSupplyPreview(false);
    if (el("dlgChart").open && currentSim) drawGeekChart(currentSim);
    if (savedList.length) renderSaves();
  }
  // the mall's lists and names too (it may have drawn them before the game's names in this language arrived)
  if (typeof mlRender === "function" && typeof MALL !== "undefined" && MALL.options) { el("mlPresets").replaceChildren(); mlFillSelects(); mlRender(); }
  if (typeof ownWords === "function") ownWords();
  if (typeof powerWords === "function") powerWords();
  setRate(rateNow);
  if (catalog) renderProducts();
}

let liveWorkersTimer = null;
function pushLiveWorkers(w) {
  if (!activeSimId) return;
  clearTimeout(liveWorkersTimer);
  liveWorkersTimer = setTimeout(() => {
    if (!activeSimId) return;
    fetch(`/api/sim/${encodeURIComponent(activeSimId)}/workers`, {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({workers: parseInt(w, 10)}),
    }).catch(() => {});
  }, 60);
}
function setPower(frac) {
  const w = Math.max(1, Math.round(maxCpu * frac));
  el("rngWorkers").value = String(w);
  el("lblWorkers").textContent = `${w} / ${maxCpu}`;
  pushLiveWorkers(w);
}

function applyTelemetry(tel) {
  if (!tel) return;
  el("hwCpuCores").textContent = String(tel.cpu_count);
  const levelOf = p => p >= 90 ? "hot" : p >= 80 ? "warm" : "";  // amber from 80, red from 90: the computer may run out of memory or air
  const ram = tel.ram_percent, level = levelOf(ram), cpuLevel = levelOf(tel.cpu_percent);
  el("cpuMini").textContent = `CPU ${fmtNum(tel.cpu_percent)}%`; el("cpuMini").className = cpuLevel;
  el("ramMini").textContent = `RAM ${fmtNum(ram)}%`; el("ramMini").className = level;
  for (const n of document.querySelectorAll("[data-mini]")) { const cpu = n.dataset.mini === "CPU"; n.textContent = `${n.dataset.mini} ${fmtNum(cpu ? tel.cpu_percent : ram)}%`; n.className = cpu ? cpuLevel : level; }
  el("hwCpuVal").textContent = `${fmtNum(tel.cpu_percent)}%`; el("hwCpuVal").className = cpuLevel;
  el("hwRamVal").textContent = `${fmtNum(ram)}% (${fmtNum(tel.ram_used_gb, 1)} / ${fmtNum(tel.ram_total_gb, 1)} GB)`; el("hwRamVal").className = level;
  el("hwRamApp").textContent = `${fmtNum(tel.ram_app_gb, 1)} GB`;
  for (const n of document.querySelectorAll("[data-bar]")) {
    const cpu = n.dataset.bar === "cpu";
    n.style.width = `${Math.min(100, cpu ? tel.cpu_percent : ram)}%`;
    n.className = cpu ? cpuLevel : level;
  }
}
async function pollIdleTelemetry() {
  if (activeSimId) return;
  try { const r = await fetch("/api/telemetry"); if (r.ok) applyTelemetry(await r.json()); } catch (_) {}
}

function renderCatPills() {
  const cp = el("catPills");
  cp.textContent = "";
  for (const g of ["All", ...catalog.groups]) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "cat-pill" + (g === selectedGroup ? " active" : "");
    b.textContent = g === "All" ? t("all_cat") : (dict("groups")[g] || g);
    b.onclick = () => { selectedGroup = g; renderCatPills(); renderRecipeGrid(); };
    cp.appendChild(b);
  }
}

const fromInputs = r => r.name.startsWith("casting-");  // the Inputs window decides whether metal is cast
// ---- product search ----
const searched = (r, q) => [r.display_name, recName(r), r.name, r.product].some(x => x.toLowerCase().replace(/-/g, " ").includes(q));
// Another way to make a product waits behind the "+" of its card, but who types its name (Kovarex) finds it at once
function namedWay(r, q, recipes) {
  const main = recipes.find(x => x.name === r.main);
  return !!q && searched(r, q) && !(main && searched(main, q));
}
// ---- end of product search ----
function pickRecipe(r) {
  if (pickFor) { pickMore(r); return; }
  selectedRecipe = r.name;
  setTargetBadge(r.name, recName(r));
  renderResultHead();
  renderRecipeGrid();
  allIntermediatesCache = [];
  refreshSupplyPreview(true);
  el("dlgProduct").close();
  offerOwnTab(r.name);
}
const madeFrom = r => `${t("rp_from")} ${r.ingredients.map(x => itemName(x.name)).join(", ")}`;

// ---- the other ways to make a product: a menu at the "+" of its card, over the list, so that nothing on it moves ----
function waysOf(product) {
  const locked = r => fromGame && el("chkUnlocked").checked && !fromGame.recipes.includes(r.name);
  return [product, ...catalog.recipes.filter(x => x.main === product.name && !x.problem && !fromInputs(x) && !locked(x))];
}
let waysFrom = null;  // the "+" whose menu is open
function openWays(more, ways) {
  const menu = el("waysMenu");
  waysFrom = more;
  menu.replaceChildren(...ways.map(r => {
    const b = document.createElement("button"), text = document.createElement("span"), name = document.createElement("b"), why = document.createElement("small");
    b.type = "button"; b.setAttribute("role", "menuitemradio"); b.setAttribute("aria-checked", r.name === pickedName());
    offFor(b, takenHere(r) ? "why_chosen" : "");
    name.textContent = recName(r); why.textContent = madeFrom(r);
    text.append(name, why); b.append(makeIcon(r.name, "r-ico"), text);
    b.onclick = () => pickRecipe(r);
    return b;
  }));
  menu.showPopover();
  // Under the button, its right edge on the button's; above it when there is no room below
  const at = more.getBoundingClientRect(), w = menu.offsetWidth, h = menu.offsetHeight, gap = 4;
  const up = at.bottom + gap + h > innerHeight - 8 && at.top - gap - h >= 8;
  menu.classList.toggle("up", up);
  menu.style.left = `${Math.max(8, Math.min(at.right - w, innerWidth - w - 8))}px`;
  menu.style.top = `${up ? at.top - gap - h : Math.max(8, Math.min(at.bottom + gap, innerHeight - h - 8))}px`;
  more.setAttribute("aria-expanded", "true");
  (menu.querySelector('[aria-checked="true"]') || menu.firstChild).focus({preventScroll: true});
}
{
  const menu = el("waysMenu"), dlg = el("dlgProduct");
  menu.addEventListener("toggle", e => { if (e.newState === "closed" && !menu.matches(":popover-open")) { waysFrom?.setAttribute("aria-expanded", "false"); waysFrom = null; } });
  dlg.addEventListener("scroll", e => { if (waysFrom && e.target !== menu) menu.hidePopover(); }, {capture: true, passive: true});  // the list, or the window on a phone
  menu.addEventListener("keydown", e => {
    const all = [...menu.children], k = all.indexOf(document.activeElement);
    const to = {ArrowDown: k + 1, ArrowUp: k - 1, Home: 0, End: all.length - 1}[e.key];
    if (to === undefined) return;
    e.preventDefault(); all.at(to % all.length).focus();
  });
  // A click beside the open menu closes the menu only, not the window and not by picking what lies there
  let beside = false;
  dlg.addEventListener("pointerdown", e => { const more = e.target.closest(".r-more"); beside = menu.matches(":popover-open") && !menu.contains(e.target) && !(more && more !== waysFrom); }, true);
  dlg.addEventListener("click", e => { if (!beside) return; beside = false; e.stopImmediatePropagation(); e.preventDefault(); }, true);
}
// ---- end of the ways ----

function renderRecipeGrid() {
  if (!catalog || !el("dlgProduct").open) return;  // hundreds of cards: made when the window opens, a phone needs a second for them
  const q = el("txtRecipeSearch").value.trim().toLowerCase().replace(/-/g, " ");
  const grid = el("recipeGrid");
  const current = pickedName();  // of the product that is being chosen: the first one or an added one
  const picked = catalog.recipes.find(r => r.name === current);
  const filtered = catalog.recipes.filter(r => {
    if (selectedGroup !== "All" && r.group !== selectedGroup) return false;
    if (fromGame && el("chkUnlocked").checked && r.name !== current && r.name !== picked?.main && !fromGame.recipes.includes(r.name)) return false;
    // The product is what counts. Other ways to make it are unfolded from its card
    if (r.main && (fromInputs(r) || !namedWay(r, q, catalog.recipes))) return false;
    return !q || searched(r, q);
  }).sort((a, b) => !!a.problem - !!b.problem);
  // Ways stand right behind their product
  for (const r of filtered.filter(x => x.main)) {
    filtered.splice(filtered.indexOf(r), 1);
    filtered.splice(filtered.findIndex(x => x.name === r.main) + 1 || filtered.length, 0, r);
  }
  const card = product => {
    // The card of a product shows the way to make it that is chosen; the others are behind its "+"
    const r = picked && picked.main === product.name ? picked : product;
    const item = document.createElement("div"); item.className = "rec-item";
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "rec-card" + (r.name === current ? " selected" : "");
    btn.appendChild(makeIcon(r.name, "r-ico"));
    const wrap = document.createElement("div"); wrap.className = "r-txt";
    const n1 = document.createElement("span"); n1.className = "r-name"; n1.textContent = recName(r);
    const n2 = document.createElement("span"); n2.className = "r-id"; n2.textContent = r.name;
    wrap.appendChild(n1); wrap.appendChild(n2); btn.appendChild(wrap);
    const say = r.problem ? t(`rp_${r.problem}`) : r.main ? madeFrom(r) : "";
    if (say) { const why = document.createElement("span"); why.className = "r-why"; why.textContent = say; wrap.append(why); }
    if (product.main) item.classList.add("way");
    item.dataset.key = product.name;
    item.append(btn);
    if (r.problem) { btn.setAttribute("aria-disabled", "true"); btn.tabIndex = -1; return item; }
    const ways = waysOf(product);
    if (ways.length > 1) {
      const more = document.createElement("button"); more.type = "button"; more.className = "r-more"; more.setAttribute("aria-haspopup", "menu"); more.setAttribute("aria-expanded", "false");
      more.textContent = `+${ways.length - 1}`; more.title = t("rp_ways"); more.setAttribute("aria-label", `${recName(r)}: ${t("rp_ways")}`);
      more.onclick = () => openWays(more, ways);
      offFor(more, takenHere(r) ? "why_chosen" : "");
      item.append(more);
    }
    offFor(btn, takenHere(r) ? "why_chosen" : "");
    btn.onclick = () => pickRecipe(r);
    return item;
  };
  glide(grid, () => grid.replaceChildren(...filtered.map(card)));
}

let externalItemsSet = new Set();
let allIntermediatesCache = [];

function getSupplyChoices() {
  return {
    planet_preset: el("selPlanetPreset").value,
    iron_source: el("wrapIron").classList.contains("hidden") ? "auto" : el("selIron").value,
    copper_source: el("wrapCopper").classList.contains("hidden") ? "auto" : el("selCopper").value,
    water_source: el("wrapWater").classList.contains("hidden") ? "auto" : el("selWater").value,
    oil_source: el("wrapOil").classList.contains("hidden") ? "auto" : el("selOil").value,
    plastic_source: el("wrapPlastic").classList.contains("hidden") ? "auto" : el("selPlastic").value,
    external_items: Array.from(externalItemsSet),
  };
}

// Where speed modules may replace productivity: everything made here that takes productivity modules
const speedSet = new Set();
let madeHere = [];
const speedChoices = () => ["nauvis_tier1", "midgame_tier2", "max_prod_speed_beacons"].includes(el("selModulePreset").value)
  && !burning()
  ? [...new Set([selectedRecipe, ...moreProducts.map(p => p.recipe), ...madeHere].map(n => catalog.recipes.find(r => r.name === n || r.product === n && !r.main)))].filter(r => r && r.allow_productivity) : [];
function renderSpeedPicks() {
  const box = el("speedPicks"), list = speedChoices();
  box.textContent = "";
  el("wrapSpeed").classList.toggle("hidden", !list.length);
  for (const r of list) {
    const b = document.createElement("button");
    b.type = "button"; b.className = "site-pill"; b.setAttribute("aria-pressed", speedSet.has(r.name));
    b.append(makeIcon(r.name, "ico-sm"), recName(r));
    b.onclick = () => { if (!speedSet.delete(r.name)) speedSet.add(r.name); b.setAttribute("aria-pressed", speedSet.has(r.name)); };
    box.append(b);
  }
  renderNoProd();
}
// The game takes productivity in intermediate products only: a chosen product that is none gets speed modules, and that is said
function renderNoProd() {
  const on = ["nauvis_tier1", "midgame_tier2", "max_prod_speed_beacons"].includes(el("selModulePreset").value) && !burning();
  const none = on ? [selectedRecipe, ...moreProducts.map(p => p.recipe)].map(n => catalog.recipes.find(r => r.name === n)).filter(r => r && !r.allow_productivity) : [];
  el("noProdNote").classList.toggle("on", none.length > 0);
  if (none.length) el("noProdNote").querySelector("p").textContent = fill(t("no_prod_here"), {items: listOf([...new Set(none.map(recName))])});
}
// Where the factory can stand: the chosen sources do not fit the product, or a recipe works on some planets only
let planetConflict = null, planetPlace = null;
const listOf = (items, type = "conjunction") => new Intl.ListFormat(numLocale(), {type}).format(items);
const recipeName = n => { const rec = catalog && catalog.recipes.find(r => r.name === n); return rec ? recName(rec) : itemName(n); };
function planetWords(c, note) {
  const on = list => listOf(list.map(p => dict("planet_on")[p] || pretty(p)), "disjunction");
  if (c) return fill(t(c.vulcanus_sources ? "planet_away" : "planet_only"),
    {name: recipeName(c.recipe), where: on(c.vulcanus_sources ? c.missing_from : c.planets), what: listOf(c.missing.map(itemName))});
  const names = [...new Set(note.why.map(w => recipeName(w.recipe)))];
  if (!note.planets.length) return fill(t(note.space ? "planet_space" : "planet_none"), {recipes: listOf(names)});
  return fill(t(note.here ? "planet_stand" : "planet_feed"), {recipes: listOf(names), where: on(note.planets)});
}
function renderPlanetNote() {
  const c = planetConflict, place = planetPlace, note = el("planetNote"), wrong = !!c || !!place && !place.here;
  note.classList.toggle("on", !!(c || place));  // the words stay while it closes
  el("stagePreviewBadge").parentElement.classList.toggle("warn-mark", wrong);
  if (!c && !place) return;
  note.classList.toggle("quiet", !wrong);
  el("planetNoteText").textContent = planetWords(c, place);
  const fix = el("btnPlanetFix"), preset = (c || place).preset;
  fix.classList.toggle("hidden", !preset);
  if (!preset) return;
  fix.textContent = fill(t("planet_fix"), {preset: dict("presets")[preset] || pretty(preset)});
  fix.onclick = () => {
    const sel = el("selPlanetPreset");
    sel.value = preset;
    sel.dispatchEvent(new Event("change", {bubbles: true}));  // as if picked by hand, so it is remembered too
  };
}
// Machines chosen here that cannot make some recipe: which one stands there
let machineSwaps = [];
function renderMachineNote() {
  const pairs = new Map();
  for (const s of machineSwaps) {
    const key = `${s.wanted} ${s.used}`;
    if (!pairs.has(key)) pairs.set(key, {...s, recipes: []});
    pairs.get(key).recipes.push(recipeName(s.recipe));
  }
  el("machineNote").classList.toggle("on", pairs.size > 0);
  if (pairs.size) el("machineNoteText").replaceChildren(...[...pairs.values()].map(p => {
    const line = document.createElement("span");
    line.textContent = fill(t("machine_swap"), {wanted: itemName(p.wanted), used: itemName(p.used), recipe: listOf(p.recipes)});
    return line;
  }));
}
const machinesNow = () => ({electronics: el("selMachElec").value, metallurgy: el("selMachMetal").value,
  chemistry: el("selMachChem").value, assembling: el("selMachAsm").value, furnace: el("selFurnace").value});
// A recipe that feeds itself (Kovarex): said before the search, and with the numbers of the layout after it
function renderLoopNote() {
  const f = (activeLayout() || {}).self_feeding, r = catalog && catalog.recipes.find(x => x.name === selectedRecipe);
  const before = !activeLayout() && r && r.self_feeding ? [fill(t("loop_before"), {item: itemName(r.self_feeding), recipe: recipeName(r.name)})] : [];
  showNote("loopFirst", before);  // before the first result there is no panel for it, only the empty screen
  if (f) showNote("loopNote", [fill(t(f.farm ? "loop_layout_farm" : f.fluid ? "loop_layout_fluid" : "loop_layout"), {nutrients: f.nutrients_each, feeders: f.feeders, item: itemName(f.item), each: f.each, machine: itemName(f.machine), total: fmtCount(f.total), min: f.minutes})]);
  else showNote("loopNote", before);
}
const renderQualityNote = () => el("qualityNote").classList.toggle("on", el("selModulePreset").value === "quality_grind");
// Messages of the search the server writes in English
function searchError(text) {
  const pole = /^No layout was found that the chosen power pole \((.+)\) can power/.exec(text || "");
  if (/^This block needs fast/.test(text || "")) return t("err_loop_fast");
  if (/^This block needs long-handed/.test(text || "")) return t("err_loop_parts");
  if (/^No block with a loop holds/.test(text || "")) return t("err_loop_much");
  if (pole) return fill(t("err_pole"), {pole: itemName(pole[1])});
  if (/^No factory of long rows/.test(text || "")) return t("err_long_rows");
  const fuel = /^One belt of fuel feeds (\d+) rows of furnaces, ([\d.]+) a second\./.exec(text || "");
  return fuel ? fill(t("err_fuel"), {n: fuel[1], r: fmtNum(Number(fuel[2]), 2)}) : text;
}
async function refreshSupplyPreview(resetIntermediates = false) {
  if (resetIntermediates) {
    externalItemsSet.clear();
    for (const id of ["selIron", "selCopper", "selWater", "selOil", "selPlastic"]) el(id).value = "auto";
  }
  const supply = getSupplyChoices();
  const resp = await fetch("/api/supply-preview", {
    method: "POST", headers: {"Content-Type": "application/json"},
    body: JSON.stringify({recipe: selectedRecipe, supply, machines: machinesNow(), ...(moreProducts.length ? {more_products: moreAsked(moreProducts)} : {})}),
  });
  if (!resp.ok) return;
  const info = await resp.json();
  planetConflict = info.planet_conflict && {...info.planet_conflict, recipe: info.recipe};
  planetPlace = info.planet_note;
  machineSwaps = info.machine_swaps || [];
  furnaces = moreProducts.length ? [] : info.furnaces || [];  // furnaces that burn coal are for a single smelted product
  renderFurnace();
  renderPlanetNote(); renderMachineNote(); renderQualityNote(); renderLoopNote();
  // Furnaces that burn coal take the ore (or plates) as it is: there is no source to choose
  const isDirect = el("selPlanetPreset").value === "direct_only" || burning();
  el("wrapIron").classList.toggle("hidden", isDirect || !info.lineages.iron);
  el("wrapCopper").classList.toggle("hidden", isDirect || !info.lineages.copper);
  el("wrapWater").classList.toggle("hidden", isDirect || !info.lineages.water);
  el("wrapOil").classList.toggle("hidden", isDirect || !info.lineages.oil);
  el("wrapPlastic").classList.toggle("hidden", isDirect || !info.lineages.plastic);

  if (resetIntermediates || allIntermediatesCache.length === 0) {
    allIntermediatesCache = info.intermediates || [];
  } else {
    // Keep known intermediates + any newly revealed ones
    const byName = new Map(allIntermediatesCache.map(x => [x.name, x]));
    for (const it of (info.intermediates || [])) byName.set(it.name, it);
    allIntermediatesCache = Array.from(byName.values());
  }

  // Render clickable Craft on-site pills (ONLY items currently crafted on-site!)
  const ic = el("interChecks"); ic.textContent = "";
  const activeOnSite = (info.intermediates || []).filter(it => !externalItemsSet.has(it.name));
  madeHere = isDirect ? [] : activeOnSite.map(it => it.name); renderSpeedPicks();
  el("wrapIntermediates").classList.toggle("hidden", isDirect || activeOnSite.length === 0);
  for (const it of activeOnSite) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "site-pill";
    btn.title = t("in_to_external");
    btn.appendChild(makeIcon(it.name, "ico-sm"));
    btn.appendChild(document.createTextNode(GAME_NAMES[it.name] || it.display_name));
    btn.onclick = () => {
      externalItemsSet.add(it.name);
      refreshSupplyPreview(false);
    };
    ic.appendChild(btn);
  }

  const sc = info.preview_stage_count;
  el("stagePreviewBadge").textContent = `(${info.preview_external_inputs.length})`;

  // Render external input pills:
  //   1) RAW resources (solid amber + RAW/SUR)
  //   2) Preset PROCESSED inputs (solid emerald/teal + PROC)
  //   3) User-moved intermediates (vibrant violet + X button to return to Craft on-site)
  const RAW_RESOURCES = new Set([
    "iron-ore", "copper-ore", "coal", "stone", "uranium-ore", "wood", "water", "steam",
    "crude-oil", "heavy-oil", "light-oil", "petroleum-gas", "sulfuric-acid", "lava",
    "calcite", "tungsten-ore", "scrap", "holmium-ore", "holmium-solution",
    "ammoniacal-solution", "lithium-brine", "fluorine", "ice", "yumako", "jellynut",
    "spoilage", "raw-fish", "molten-iron", "molten-copper", "nutrients"
  ]);
  const pills = el("externalPreviewPills"); pills.textContent = "";
  const rankOf = inp => (externalItemsSet.has(inp) ? 2 : (RAW_RESOURCES.has(inp) ? 0 : 1));
  const sortedInputs = [...info.preview_external_inputs].sort((a, b) => {
    const ra = rankOf(a), rb = rankOf(b);
    return ra !== rb ? ra - rb : a.localeCompare(b);
  });
  for (const inp of sortedInputs) {
    const isMovedInter = externalItemsSet.has(inp);
    const isRaw = RAW_RESOURCES.has(inp) && !isMovedInter;
    const sp = document.createElement(isMovedInter ? "button" : "span");
    if (isMovedInter) {
      sp.type = "button";
      sp.className = "pill moved";
      sp.title = t("in_processed_tip");
      sp.onclick = () => {
        externalItemsSet.delete(inp);
        refreshSupplyPreview(false);
      };
    } else {
      sp.className = isRaw ? "pill raw" : "pill proc";
      sp.title = isRaw
        ? t("in_raw")
        : t("in_external");
    }
    sp.appendChild(makeIcon(inp, "ico-sm"));
    sp.appendChild(document.createTextNode(itemName(inp)));
    if (isMovedInter) {
      const xBtn = document.createElement("span");
      xBtn.className = "pill-x";
      xBtn.textContent = "✕";
      sp.appendChild(xBtn);
    } else {
      const tag = document.createElement("span");
      tag.className = "pill-tag";
      tag.textContent = t(isRaw ? "pill_raw" : "pill_proc");
      sp.appendChild(tag);
    }
    pills.appendChild(sp);
  }
}

function sliderToRate(pos) {
  const p = Math.max(0, Math.min(1000, Number(pos)));
  let r;
  if (p <= 400) r = 0.1 + (p / 400) * 4.9;        // 0.10 .. 5.00 /s (high precision!)
  else if (p <= 750) r = 5.0 + ((p - 400) / 350) * 25.0; // 5.0 .. 30.0 /s
  else r = 30.0 + ((p - 750) / 250) * 90.0;       // 30.0 .. 120.0 /s
  if (r < 2.0) return Math.round(r * 20) / 20;    // 0.05 /s step
  if (r < 10.0) return Math.round(r * 10) / 10;   // 0.1 /s step
  if (r < 30.0) return Math.round(r * 4) / 4;     // 0.25 /s step
  return Math.round(r * 2) / 2;                   // 0.5 /s step
}
function rateToSlider(r) {
  const v = Math.max(0.1, Math.min(120, Number(r) || 1));
  if (v <= 5.0) return Math.round(((v - 0.1) / 4.9) * 400);
  if (v <= 30.0) return Math.round(400 + ((v - 5.0) / 25.0) * 350);
  return Math.round(750 + ((v - 30.0) / 90.0) * 250);
}
// The rate is kept per second. The field shows it in the unit the reader has picked and can do sums.
let rateNow = 8, rateUnit = PREFS.unit || "s";
const BELT_RATES = {"transport-belt": 15, "fast-transport-belt": 30, "express-transport-belt": 45, "turbo-transport-belt": 60};
const ROCKET_RATE = 50 / 60;  // 50 rocket parts per rocket -> parts/s for 1 rocket/min
const UNITS = ["s", "min", "rocket", ...Object.keys(BELT_RATES)];
if (!UNITS.includes(rateUnit)) rateUnit = "s";  // "full belts" of the past did not say which ones
const makesFluid = (recipe = selectedRecipe) => !!(catalog && (catalog.recipes.find(r => r.name === recipe) || {}).fluid);
const isRocket = (recipe = selectedRecipe) => recipe === "rocket-part";
// A fluid does not travel on belts; rockets/min applies only to rocket parts
const unitOf = (unit, recipe) => !UNITS.includes(unit) || (BELT_RATES[unit] && makesFluid(recipe)) || (unit === "rocket" && !isRocket(recipe)) ? "s" : unit;
const unitNow = () => unitOf(rateUnit, selectedRecipe);
const unitSize = u => u === "s" ? 1 : u === "min" ? 1 / 60 : u === "rocket" ? ROCKET_RATE : BELT_RATES[u];
const unitName = u => BELT_RATES[u] || u === "rocket" ? t(`unit_${u}`) : `/${u}`;
// What the button of the unit shows, and the lines of its menu, for the product of one row
const unitFace = unit => [...(BELT_RATES[unit] ? [makeIcon(unit)] : unit === "rocket" ? [makeIcon("rocket-silo")] : []), unitName(unit)];
function unitButtons(unit, recipe) {
  const fluid = makesFluid(recipe), rocket = isRocket(recipe);
  return UNITS.filter(u => u !== "rocket" || rocket).map(u => {
    const b = document.createElement("button"), name = document.createElement("span"), what = document.createElement("span");
    b.type = "button"; b.dataset.unit = u; b.setAttribute("role", "menuitemradio"); b.setAttribute("aria-checked", u === unit);
    if (fluid && BELT_RATES[u]) { b.setAttribute("aria-disabled", "true"); b.dataset.why = "only_items"; }
    name.textContent = t(`unit_${u}`);
    what.textContent = BELT_RATES[u] ? `${BELT_RATES[u]}/s` : u === "rocket" ? "50/min" : `/${u}`;
    b.append(...(BELT_RATES[u] ? [makeIcon(u)] : u === "rocket" ? [makeIcon("rocket-silo")] : []), name, what);
    return b;
  });
}
function renderUnit() {
  const unit = unitNow();
  el("btnUnit").replaceChildren(...unitFace(unit));
  el("unitMenu").replaceChildren(...unitButtons(unit, selectedRecipe));
}
const clampRate = v => Math.max(RATE_LEAST, Math.min(RATE_MOST, v));
const tidy = v => String(v < 0.1 ? Math.round(v * 10000) / 10000 : Math.round(v * 1000) / 1000).replace(".", (1.5).toLocaleString(numLocale()).charAt(1));
// The same precision for text the reader only reads; `tidy` is for the field, which has to stay a plain number
const shownRate = v => fmtNum(v, v < 0.1 ? 4 : 3, 0);
// ---- a rate that is not taken ----
const RATE_LEAST = 0.0005, RATE_MOST = 240;  // per second
// Will what stands in the field be replaced? `perUnit`: how many per second one of its unit is
function rateRefused(text, perUnit) {
  const v = calculate(text);
  return v === null || v * perUnit < RATE_LEAST - 1e-9 || v * perUnit > RATE_MOST + 1e-9;
}
// ---- end of a rate that is not taken ----
// What could not be taken is said under the field, then fades
function sayRefused(note, typed, refused, unit, rate) {
  clearTimeout(note.timer);
  const said = v => `${shownRate(v / unitSize(unit))} ${unitName(unit)}`;
  if (refused) note.textContent = fill(t("rate_changed"), {x: typed.slice(0, 20), a: said(RATE_LEAST), b: said(RATE_MOST), r: said(rate)});
  note.classList.toggle("on", refused);
  if (refused) note.timer = setTimeout(() => note.classList.remove("on"), 6000);
}
// Enter takes the number, the arrows step it (Shift: five times as far)
function rateKeys(e, unit, rate, put, take) {
  if (e.key === "Enter") take();
  else if (e.key === "ArrowUp" || e.key === "ArrowDown") {
    e.preventDefault();
    const by = (BELT_RATES[unit] ? .1 : unit === "min" ? 10 : 1) * (e.shiftKey ? 5 : 1) * (e.key === "ArrowUp" ? 1 : -1);
    const next = rate / unitSize(unit) + by;
    if (next > 0) put(next * unitSize(unit));
  }
}
// Leaving the field
function takeRate() {
  const typed = el("numRate").value.trim(), refused = typed !== "" && rateRefused(typed, unitSize(unitNow()));  // an emptied field just gets its rate back
  setRate(rateNow);  // the sum is replaced by its result, nonsense by the last good rate
  sayRefused(el("rateNote"), typed, refused, unitNow(), rateNow);
}
function setRate(perSec, from = "") {
  rateNow = clampRate(perSec);
  if (from !== "field") { el("numRate").value = tidy(rateNow / unitSize(unitNow())); el("numRate").removeAttribute("aria-invalid"); }
  if (from !== "slider") el("rngRate").value = String(rateToSlider(rateNow));
  const units = [unitNow(), currentLang, makesFluid(), isRocket()].join();
  if (el("btnUnit").dataset.shown !== units) { el("btnUnit").dataset.shown = units; renderUnit(); }
  el("outRate").textContent = el("rngRate").ariaValueText = `${shownRate(rateNow / unitSize(unitNow()))} ${unitName(unitNow())}`;
  el("lblRateMin").classList.toggle("live", from === "field" && /[-+*/():x×÷]/i.test(el("numRate").value));
  el("lblRateMin").textContent = from === "field" && el("lblRateMin").classList.contains("live") ? `= ${shownRate(rateNow / unitSize(unitNow()))} ${unitName(unitNow())}`
    : unitNow() === "s" ? `(${shownRate(rateNow * 60)} /min)` : `(${shownRate(rateNow)} /s)`;
  renderResultHead();
}
function readRate() {
  const v = calculate(el("numRate").value);
  el("numRate").toggleAttribute("aria-invalid", false);
  if (v === null) { el("numRate").setAttribute("aria-invalid", "true"); el("lblRateMin").classList.remove("live"); el("lblRateMin").textContent = t("rate_bad"); }
  else setRate(v * unitSize(unitNow()), "field");
}

function buildStudioConfig() {
  return {
    target_recipe: selectedRecipe,
    target_items_per_sec: Math.round(rateNow * 1e6) / 1e6,
    ...(moreProducts.length ? {more_products: moreAsked(moreProducts)} : {}),
    supply: getSupplyChoices(),
    machines: machinesNow(),
    speed_recipes: speedChoices().filter(r => speedSet.has(r.name)).map(r => r.name),
    module_preset: el("selModulePreset").value, quality: el("selQuality").value,
    beacon_strategy: "auto", belt_tier: el("selBelt").value, inserter_tier: el("selInserter").value,
    pole_type: el("selPole").value, tile_mode: el("selTile").value,
    allow_long_inserters: true, allow_direct_insertion: true,
    allow_belt_weaving: el("chkWeaving").checked,
    stacked_inputs: el("chkStacked").checked && !isOff(el("chkStacked")),
    add_io_signposts: el("chkSignposts").checked,
    add_lamps: el("chkLamps").checked,
    add_roboports: el("chkRoboports").checked,
    aquilo_heating: el("selHeating").value,
    time_limit_sec: 120.0, cpu_workers: parseInt(el("rngWorkers").value, 10),
  };
}

function fmtCount(n) {
  if (n >= 1e6) return `${fmtNum(n / 1e6, 2)}M`;
  if (n >= 1e3) return `${fmtNum(n / 1e3, 1)}k`;
  return fmtNum(Math.round(n));
}

