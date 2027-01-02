// The results: cards, details and the measure in Factorio; then moving over the drawing with the view and the keys.
// A book of heated pages for Aquilo, one for every step of a line (`aquilo_book.py`); its pages carry their heat
const heatedBook = sim => !!(sim && sim.book && sim.book[0].heat_mw != null);
// What a block of a book takes and gives, with the blocks it is joined to
function blockLines(b, heated) {
  const box = document.createElement("div"), takes = document.createElement("small"), gives = document.createElement("small");
  box.className = "block-io";
  const list = (row, label, items, where) => {
    row.append(`${t(label)} `);
    items.forEach((x, i) => {
      if (i) row.append(", ");
      const rate = x.need ?? (x.name === b.item ? b.total : x.per_copy * b.copies);
      row.append(makeIcon(x.name), ` ${fmtNum(rate, rate < .1 ? 3 : 1, 1)}/s ${where(x)}`);
    });
  };
  const outside = x => heated && x.missing ? t("aq_bring") : heated && PUMPED.includes(x.name) ? t("aq_pumps") : t("bk_out");
  list(takes, "bk_in", b.needs, x => x.from ? fill(t(heated ? "aq_from" : "bk_from"), {n: x.from}) : outside(x));
  list(gives, "bk_gives", b.gives, x => x.to.length ? fill(t(heated ? "aq_to" : "bk_to"), {n: x.to.join(", ")}) + (x.rest ? ` (${t("aq_rest")})` : "")
    : b.last && x.name === b.item ? t("bk_goal") : t(heated ? "aq_spare" : "bk_away"));
  box.append(takes, gives);
  return box;
}
// What the results below were made for. The settings at the top may already be different
// How many pieces fit side by side, and which belt is full first
function repeatNote(r) {
  const p = document.createElement("small"), [item, share] = Object.entries(r.shares).sort((a, b) => b[1] - a[1])[0] || [];
  const byBelt = share && Math.floor(1 / share + .01) <= r.most;
  p.className = "repeat-note";
  p.textContent = `${t("rep_fits")} ${r.most} ${t("rep_pieces")} ${t("rep_limit")}: ${byBelt ? `${itemName(item)} (${fmtNum(share * 100, 1)}% ${t("rep_belt")})` : t("rep_pipe")}.`;
  return p;
}
// A book of blocks: how to use it, and the whole book with its instructions in one copy
function bookNote(sim) {
  if (!sim.book) return [];
  if (heatedBook(sim)) return lineNote(sim.book);
  const how = document.createElement("p"), copy = document.createElement("button");
  how.className = "book-how"; how.textContent = fill(t("bk_how"), {n: sim.book.length});
  copy.type = "button"; copy.className = "btn soft"; copy.textContent = t("bk_copy");
  copy.onclick = () => copyText(copy, bookString, noteCopy);
  return [how, copy];
}
// The whole line at a glance: the pages, the room and the heat they take, and what has no page
function lineNote(book) {
  const line = (cls, text) => { const p = document.createElement("p"); p.className = cls; p.textContent = text; return p; };
  const tiles = book.reduce((n, b) => n + b.width * b.height * b.copies, 0), mw = book.reduce((n, b) => n + b.heat_mw, 0);
  const missing = [...new Set(book.flatMap(b => b.needs.filter(x => x.missing).map(x => x.name)))];
  return [line("book-how", fill(t("aq_how"), {n: book.length})),
    line("book-sum", fill(t("aq_all"), {tiles: fmtNum(tiles), mw: fmtNum(mw, 1), towers: Math.ceil(mw / 40 - 1e-9)})),
    ...(missing.length ? [line("book-how book-missing", fill(t("aq_missing"), {things: missing.map(itemName).join(", ")}))] : [])];
}
// A heated book is copied whole; the page that is shown can still be copied alone, from the menu
function labelCopy(heated) {
  const btn = el("btnCopyBp"), words = t(heated ? "aq_copy_book" : "btn_copy_bp");
  if (btn.usual === undefined) btn.textContent = words; else btn.usual = words;
  const one = el("copyMenu").querySelector('[data-copy="string"]');
  one.querySelector("span").textContent = t(heated ? "aq_copy_page" : "cp_string");
  one.querySelector("small").textContent = t(heated ? "aq_copy_page_d" : "cp_string_d");
  el("copyMenu").querySelector('[data-copy="book"]').classList.toggle("hidden", heated);
}
// One product of a line with several: what was planned and what was measured. `full` also says the goal
function goodLine(p, full) {
  const row = document.createElement("span"), name = document.createElement("b"), words = document.createElement("small"), goal = document.createElement("span"), got = document.createElement("span");
  row.className = `good g-${p.short || (p.game ? "proven" : p.rate !== null ? "simulated" : "none-yet")}`;
  name.textContent = nameOfRecipe(p.recipe);
  goal.className = "goal"; goal.textContent = `${t("result_goal")} ${perSec(p.planned)}`;
  got.className = "got";
  got.textContent = p.short === "none" ? t("seal_none") : p.rate === null ? t(bySim() ? "not_checked" : "unmeasured")
    : `${t(p.game ? p.short ? "seal_slow" : "proven" : p.short ? "seal_sim_slow" : "seal_sim")} ${perSec(p.rate)}`;
  words.append(...(full ? [goal] : []), got);
  row.append(makeIcon(p.recipe, "ico-sm"), name, words);
  return row;
}
// On a card there is room for the picture and the amount only; the head above says the rest
function goodChips(all) {
  const box = document.createElement("span"); box.className = "good-chips";
  box.append(...all.map(p => {
    const chip = document.createElement("span"), words = `${nameOfRecipe(p.recipe)}: ${p.short === "none" ? t("seal_none") : p.rate === null ? t(bySim() ? "not_checked" : "unmeasured") : `${perSec(p.rate)}, ${t("result_goal")} ${perSec(p.planned)}`}`;
    chip.className = `good-chip g-${p.short || (p.game ? "proven" : p.rate !== null ? "simulated" : "none-yet")}`;
    chip.title = words; chip.setAttribute("aria-label", words);
    chip.append(makeIcon(p.recipe, "ico-sm"), p.rate === null ? "?" : perSec(p.rate));
    return chip;
  }));
  return box;
}
// `searchedMore`: what the products of the last search were asked for, to say when the fields above say something else now
let searchedMore = "[]";
function renderResultHead() {
  const box = el("resultHead"), sim = shownSim();
  const shown = !!(sim && sim.target_recipe && sim.variants && sim.variants.length);
  box.classList.toggle("hidden", !shown);
  labelCopy(shown && heatedBook(sim));
  if (!shown) return;
  const rec = catalog && catalog.recipes.find(r => r.name === sim.target_recipe);
  const all = goods(sim, activeLayout() || sim.variants[0]);
  const name = document.createElement("b"); name.textContent = all.length ? fill(t("line_products"), {n: all.length}) : rec ? recName(rec) : sim.target_recipe;
  const goal = document.createElement("small"); goal.textContent = all.length ? "" : `${t("result_goal")} ${perSec(sim.target_items_per_sec)}`;
  const why = document.createElement("button");  // why a layout may make less than planned
  why.type = "button"; why.className = "btn icon why"; why.title = t(whyTitle(sim, activeLayout() || sim.variants[0])); why.setAttribute("aria-label", why.title);
  why.innerHTML = el("modTip").innerHTML;
  why.onclick = () => openTips("less_than_planned");
  box.replaceChildren(makeIcon(sim.target_recipe, "ico-md"), name, goal, why);
  if (all.length) {
    const list = document.createElement("div"); list.className = "goods";
    list.append(...all.map(p => goodLine(p, true)));
    box.append(list);
  }
  if (openedSave) {
    const what = document.createElement("small"), back = document.createElement("button");
    const own = saveName(openedSave.save);  // a name of the player's own; the program's own would repeat the list below
    if (!all.length || own === openedSave.save.name) name.textContent = own;
    goal.textContent = `${t("sv_opened")}, ${t("sv_version")} ${openedSave.save.version}`;
    back.type = "button"; back.className = "btn"; back.textContent = t("sv_back");
    back.onclick = closeSave;
    what.textContent = openedSave.save.note;
    box.append(...bookNote(sim), ...(sim.variants[0].repeat ? [repeatNote(sim.variants[0].repeat)] : []), ...(openedSave.save.note ? [what] : []), ...(currentSim && currentSim.variants && currentSim.variants.length ? [back] : []));
    return;
  }
  if (sim.variants[0].repeat) box.append(repeatNote(sim.variants[0].repeat));
  box.append(...bookNote(sim));
  const now = rateNow;
  if (sim.target_recipe !== selectedRecipe || Math.abs(now - sim.target_items_per_sec) > 1e-6 || searchedMore !== JSON.stringify(moreAsked(moreProducts))) {
    const old = document.createElement("p"); old.textContent = t("result_old");
    box.append(old);
  }
}

// Two cogs and a belt while a new search has nothing to show yet
for (const [g, teeth, r] of [[".big", 12, 24], [".small", 8, 15]]) {
  const step = Math.PI * 2 / teeth, at = (a, q) => `${(Math.cos(a) * q).toFixed(2)} ${(Math.sin(a) * q).toFixed(2)}`;
  for (const p of document.querySelectorAll(`.cogs ${g} path`)) p.setAttribute("d", "M" + Array.from({length: teeth}, (_, i) => [[-.3, r], [-.16, r + 7], [.16, r + 7], [.3, r]].map(([a, q]) => at((i + a) * step, q)).join("L")).join("L") + "Z");
}
function showWorking(on) {
  el("working").classList.toggle("hidden", !on);
  if (!on) return;
  showNote("copyNote", []);
  showNote("aquiloNote", []);
  showNote("apartNote", []);
  renderLoopNote();
  el("noResult").classList.add("hidden");
  document.body.classList.remove("bare");  // results will come here
  const rec = catalog && catalog.recipes.find(r => r.name === selectedRecipe);
  el("workingWhat").textContent = [`${rec ? recName(rec) : selectedRecipe}, ${perSec(rateNow)}`, ...moreProducts.map(p => `${nameOfRecipe(p.recipe)}, ${perSec(p.rate)}`)].join(" + ");
  bpState = null; lastDrawn = null;  // the old blueprint must not look like the new one
  el("tooltip").style.display = "none";
  el("railActions").classList.add("hidden");
  const wait = document.createElement("div"); wait.className = "rail-empty"; wait.textContent = t("rail_empty");
  el("pathCards").replaceChildren(wait);
  scheduleCanvasDraw();  // only the dots stay
}

// ---- the layout on screen ----
// The layout on screen: a result, or a step of the search when one is picked
function activeLayout() {
  const sim = shownSim();
  if (!sim) return null;
  if (openedSave) return sim.variants[activeVariantIdx] || sim.variants[0];
  if (activeSnap) return activeSnap.layout;
  const m = activeStep && (sim.milestones || []).find(x => x.name === activeStep);
  return (m && stepLayouts[m.variant_id]) || (sim.variants && sim.variants[activeVariantIdx]) || null;
}

// ---- end of the layout on screen ----

async function pickStep(m) {
  const sim = currentSim;
  if (!stepLayouts[m.variant_id]) {
    const r = await fetch(`/api/sim/${sim.sim_id}/milestone/${m.name}`).catch(() => null);
    if (!r || !r.ok) { setStatus(t("sim_gone"), true); return; }
    const v = await r.json();
    stepLayouts[v.variant_id] = v;
  }
  if (currentSim.sim_id !== sim.sim_id) return;
  activeStep = m.name; activeSnap = null;
  renderActiveSim(true);
}

let snapAsked = 0;
async function pickMoment(p) {
  const sim = currentSim, n = ++snapAsked;
  if (!sim || !sim.sim_id || !p.snap) return;
  const r = await fetch(`/api/sim/${sim.sim_id}/snap/${p.snap}`).catch(() => null);
  if (n !== snapAsked || currentSim.sim_id !== sim.sim_id) return;
  if (!r || !r.ok) { setStatus(t("sim_gone"), true); return; }
  openedSave = null; activeStep = null;
  activeSnap = {t: p.t, snap: p.snap, layout: await r.json()};
  renderActiveSim(true);
  drawGeekChart(currentSim);
}

function stepCards(sim) {
  const list = sim.milestones || [];
  if (!list.length) return [];
  const title = document.createElement("h2"); title.className = "rail-title"; title.textContent = t("steps_title");
  return [title, ...list.map((m, i) => {
    const c = document.createElement("button"); c.type = "button";
    c.dataset.key = `step ${m.name}`;
    c.className = "path-card step" + (activeStep === m.name ? " active" : "");
    c.setAttribute("aria-pressed", activeStep === m.name);
    const what = document.createElement("span"); what.className = "what"; what.textContent = `${i + 1}. ${t(m.name === "final" ? simKey("ms_final") : "ms_" + m.name)}`;
    const size = document.createElement("span"); size.className = "size"; size.textContent = fmtNum(m.area);
    const note = document.createElement("small");
    const loaded = stepLayouts[m.variant_id];
    const real = m.real_items_per_sec ?? (loaded && loaded.real_items_per_sec);
    const worked = real == null ? simRate(m) ?? simRate(loaded) : null;
    if (real != null) note.className = "proven";
    if (worked != null) note.className = "simulated";
    const short = shortOf(sim, {...loaded, ...m, real_items_per_sec: real, simulated_items_per_sec: worked, items_per_sec: loaded?.items_per_sec});
    if (short) note.className = short === "none" ? "broken" : "slow";
    const rate = short === "none" ? t("seal_none") : real != null ? `${t(short ? "seal_slow" : "proven")} ${perSec(real)}` : worked != null ? `${t(short ? "seal_sim_slow" : "seal_sim")} ${perSec(worked)}` : t(bySim() ? "not_checked" : "unmeasured");
    note.textContent = `${m.tile_width}×${m.tile_height}, ${rate}`;
    c.append(what, size, note);
    c.onclick = () => pickStep(m);
    return c;
  })];
}

// ---- the gear of a layout ----
// The machine there are most of (beacons aside) and the belt, read from the layout itself
function gearOf(v) {
  const most = pick => {
    const n = new Map();
    for (const e of v.entities || []) if (pick(e)) n.set(e.name, (n.get(e.name) || 0) + 1);
    return [...n].sort((a, b) => b[1] - a[1])[0]?.[0];
  };
  return [most(e => e.recipe), most(e => /(^|-)transport-belt$/.test(e.name))].filter(Boolean);
}
// ---- end of the gear of a layout ----
// Several products: what the lines of each alone take, beside the layout on the screen (only the space, not the speed)
function apartLines(rd, av, all) {
  const lines = rd.lines_apart;
  if (!all.length || !lines || !lines.length) return [];
  const sum = lines.reduce((n, l) => n + l.area, 0), area = av.tile_width * av.tile_height;
  const parts = lines.map(l => `${recipeName(l.recipe)} ${fmtCount(l.area)}`).join(" + ");
  const diff = Math.round((area - sum) / sum * 100);
  return [fill(t("apart_sum"), {sum: fmtCount(sum), parts}),
    fill(t(diff > 0 ? "apart_more" : diff < 0 ? "apart_less" : "apart_same"), {area: fmtCount(area), p: Math.abs(diff)}),
    t("apart_only_space")];
}

function renderActiveSim(autoFit = true) {
  const rd = shownSim();
  if (!rd || !rd.variants || !rd.variants.length) return;
  showWorking(false);
  document.body.classList.remove("bare");
  el("emptyHint").classList.add("hidden");
  el("noResult").classList.add("hidden");
  el("railActions").classList.remove("hidden");

  renderResultHead();
  const cards = el("pathCards");
  const before = new Map([...cards.children].map(c => [c.dataset.key, c.offsetTop]));
  cards.textContent = "";
  const oById = {};
  if (rd.oracle_report && rd.oracle_report.ok && Array.isArray(rd.oracle_report.results)) {
    for (const r of rd.oracle_report.results) oById[r.variant_id] = r;
  }
  const btnOr = el("btnVerifyOracle");
  if (btnOr && catalog && catalog.oracle_available) btnOr.classList.toggle("hidden", !!openedSave);
  el("btnSave").classList.toggle("hidden", !!openedSave);

  if (activeVariantIdx >= rd.variants.length) activeVariantIdx = 0;
  if (activeSnap && !openedSave) {
    const c = document.createElement("button"), what = document.createElement("strong"), size = document.createElement("small"), back = document.createElement("small");
    c.type = "button"; c.className = "path-card active"; c.dataset.key = "snap";
    what.textContent = fieldsOf(activeSnap.layout.area); size.textContent = `${t("snap_title")}: ${fmtNum(activeSnap.t)} s`; back.textContent = t("snap_back");
    c.append(what, size, back); c.onclick = () => { activeSnap = null; renderActiveSim(true); if (el("dlgChart").open) drawGeekChart(currentSim); };
    cards.append(c);
  }

  // Drafts that do not work are shown only until something works
  const works = v => ((oById[v.variant_id] || {}).real_items_per_sec ?? v.real_items_per_sec ?? v.simulated_items_per_sec ?? v.items_per_sec) > 0;
  const anyWorks = rd.variants.some(works);
  rd.variants.forEach((v, idx) => {
    if (anyWorks && !works(v) && idx !== activeVariantIdx) return;
    const c = document.createElement("button"); c.type = "button";
    c.dataset.key = v.variant_id;
    c.className = "path-card" + (idx === activeVariantIdx && !activeStep && (!activeSnap || openedSave) ? " active" : "");
    const head = document.createElement("strong"); head.textContent = fieldsOf(v.area);
    const short = shortOf(rd, v), m = measured(rd, v), all = goods(rd, v);
    const sub = document.createElement("small"); sub.textContent = all.length ? `${v.tile_width}×${v.tile_height}` : `${v.tile_width}×${v.tile_height}, ${short ? ofGoal(rd, v) : `${perSec(rateOf(rd, v))}`}`;
    const block = (rd.book || []).find(b => b.variant_id === v.variant_id);
    if (block) {  // a block of a book: its number, product and copies come first
      head.replaceChildren(`${block.number}. `, makeIcon(block.item), ` ${itemName(block.item)}`);
      sub.textContent = `${block.copies > 1 ? `${block.copies}× ` : ""}${v.tile_width}×${v.tile_height}, ${perSec(m ? m.rate * block.copies : block.total)} ${t("bk_total")}`;
    }
    c.append(head, sub);
    if (block) c.append(blockLines(block, heatedBook(rd)));
    if (v.algorithm && !v.heat_inputs?.length) c.append(algoLabel(v.algorithm));  // heated rows are made by rule, by no search
    // With several products the seal speaks for all of them: the game's only when it has seen every one
    const real = all.length ? (all.every(p => p.game) ? all[0].rate : null) : oById[v.variant_id] ? oById[v.variant_id].real_items_per_sec : v.real_items_per_sec;
    // What the real game measured stands out; a rate the program only worked out does not look the same
    // a shortfall seen in the game is the game's word, even while another product waits for its test
    const slowInGame = all.some(p => p.short && p.game);
    const seal = document.createElement("span"), worked = real != null ? null : all.length ? (all.every(p => p.rate !== null) ? all[0].rate : null) : v.simulated_items_per_sec;
    const sealWords = (key, rate) => all.length ? t(key).replace(/\s*[:：]$/, "") : `${t(key)} ${perSec(rate)}`;  // each product says its rate below
    const each = block && block.copies > 1 ? ` ${t("bk_each")}` : "";
    if (!works(v)) { seal.className = "seal bad"; seal.textContent = t(short === "none" ? "seal_none" : "broken"); }
    else if (real != null || slowInGame) {
      seal.className = short ? "seal slow" : "seal ok";
      seal.textContent = `${sealWords(short ? "seal_slow" : "seal_ok", real)}${each}`; seal.title = t("seal_ok_d");
    }
    else if (worked != null) {
      seal.className = short ? "seal slow" : "seal sim";
      seal.textContent = `${sealWords(short ? "seal_sim_slow" : "seal_sim", worked)}${each}`; seal.title = t("seal_sim_d");
    }
    else if (rd.checker === "simulator" && rd.status !== "running" && rd.status !== "verifying") {
      seal.className = "seal guess"; seal.textContent = `${t("seal_unchecked")} ${perSec(v.items_per_sec)}`; seal.title = t("seal_unchecked_d");
    }
    else { seal.className = "seal guess"; seal.textContent = `${t("seal_guess")} ${perSec(v.items_per_sec)}`; seal.title = t("unmeasured"); }
    c.append(seal, ...(all.length ? [goodChips(all)] : []));
    const gear = gearOf(v);
    if (gear.length) {
      const line = document.createElement("small"); line.className = "gear";
      line.textContent = gear.map(n => /belt$/.test(n) ? t(`unit_${n}`) : entName(n)).join(", ");  // belts by their colour
      c.append(line);
    }
    // Something that spoils: the nutrients to bring and the belt that takes spoilage out, said in words
    const fed = (v.raw_inputs_per_sec || {}).nutrients;
    for (const say of [fed && t("nutrients_in").replace("{n}", fmtNum(fed, 2)), (v.byproducts_per_sec || {}).spoilage && t(v.entities.some(e => (e.filters || []).some(f => f.endsWith("-seed"))) ? "spoil_seeds" : "spoil_out")]) {
      if (!say) continue;
      const note = document.createElement("small"); note.className = "waste"; note.textContent = say;
      c.append(note);
    }
    const waste = Object.entries(v.byproducts_per_sec || {}).filter(([name]) => name !== "spoilage");
    if (waste.length) {
      const note = document.createElement("small"); note.className = "waste";
      note.textContent = `${t("take_away")} ${waste.map(([name, rate]) => `${itemName(name)} ${fmtNum(rate, 1)}/s`).join(", ")}`;
      c.append(note);
    }
    // Rows of furnaces are never cut short, so they may make more than asked
    const rows = String(v.variant_id).startsWith("Furnace rows") && v.stages[0];
    if (rows && rows.actual_per_sec > rd.target_items_per_sec + 0.005) {
      const note = document.createElement("small"); note.className = "waste";
      note.textContent = fill(t("furnace_more"), {n: rows.parallel_rows, r: fmtNum(rows.actual_per_sec, 2), g: fmtNum(rd.target_items_per_sec, 2)});
      c.append(note);
    }
    if (v.joining_share > 0.4) {
      const note = document.createElement("small"); note.className = "waste";
      note.textContent = t("joining").replace("{n}", Math.round(v.joining_share * 100));
      c.append(note);
    }
    c.onclick = () => { activeVariantIdx = idx; activeStep = null; activeSnap = null; if (openedSave && openedSave.book) savedBlocks[openedSave.save.id] = idx; renderActiveSim(true); };
    cards.appendChild(c);
  });
  if (activeStep && !(rd.milestones || []).some(m => m.name === activeStep && stepLayouts[m.variant_id])) activeStep = null;
  cards.append(...stepCards(rd));
  // New results slide in, the others move to their new place
  for (const c of cards.children) {
    const old = before.get(c.dataset.key);
    if (old === undefined) move(c, [{opacity: 0, transform: "translateX(16px)"}, {opacity: 1, transform: "none"}], 300);
    else if (old !== c.offsetTop) move(c, [{transform: `translateY(${old - c.offsetTop}px)`}, {transform: "none"}], 300);
  }

  const av = activeLayout();
  const avOracle = oById[av.variant_id];

  const made = measured(rd, av), short = shortOf(rd, av);
  // the OUT badges of the drawing say what was measured, not what was planned
  const product = (rd.book || []).find(b => b.variant_id === av.variant_id)?.item || catalog?.recipes.find(r => r.name === rd.target_recipe)?.product;
  const all = goods(rd, av), seen = all.filter(p => p.rate !== null).map(p => ({rate: p.rate, item: p.item, short: p.short}));
  av.made = all.length ? (seen.length ? {...seen[0], more: seen.slice(1)} : null) : made ? {rate: made.rate, item: product, short} : null;
  if (notedFor !== `${av.variant_id} ${short}` && !(rd.book && rd.variants.some(x => `${x.variant_id} ${shortOf(rd, x)}` === notedFor))) showNote("copyNote", []);
  const page = heatedBook(rd) && rd.book.find(b => b.variant_id === av.variant_id);
  const heatWords = {mw: fmtNum(av.heat_mw, 1), towers: Math.ceil(av.heat_mw / 40), rows: (av.heat_inputs || []).map(h => h[1] + 1).join(", ")};
  showNote("aquiloNote", av.heat_inputs?.length
    ? [page ? fill(t("aq_page"), {...heatWords, n: page.number, of: rd.book.length}) : fill(t("aquilo_heated"), heatWords),
       ...(av.path_tagline.includes("without modules") ? [t("aquilo_no_modules")] : [])]
    : rd.no_heating ? [t(`aquilo_${rd.no_heating}`), t("aquilo_cold")]
    : onAquilo(av) ? [t("aquilo_cold")] : []);
  renderLoopNote();
  showNote("apartNote", apartLines(rd, av, all));
  renderMadeBy(av);
  renderGraph(av);
  el("kpiDim").textContent = `${av.tile_width}×${av.tile_height}`;
  el("kpiRate").parentElement.classList.toggle("kpi-wide", all.length > 0);
  if (all.length) el("kpiRate").replaceChildren(...all.map(p => goodLine(p, true)));
  else el("kpiRate").textContent = short === "none" ? t("seal_none") : short ? ofGoal(rd, av) : `${perSec(rateOf(rd, av))}`;
  el("kpiRate").className = all.length ? "" : {slow: "warn", none: "bad"}[short] || "";
  el("kpiPower").textContent = `${fmtNum(av.power_mw, 2)} MW`;
  el("kpiBelt").textContent = `${fmtNum(av.max_belt_load_pct)}%`;
  el("kpiDens").textContent = `${fmtNum(av.packing_density * 100, 1)}%`;
  el("kpiAudit").textContent = `${av.audit.score_pct} / 100`;

  el("txtBlueprint").value = av.blueprint_string || "";
  if (!av.blueprint_string && rd.status !== "running") {
    loadBlueprintString(rd, activeVariantIdx).then(() => {
      if (activeLayout() === av) el("txtBlueprint").value = av.blueprint_string || "";
    });
  }

  // AI Diagnosis + Real Factorio 2.1 Oracle + Audit Tab
  renderScoreBreakdown(av.score_breakdown);
  const diag = el("aiDiagList"); diag.textContent = "";
  const slow = all.length ? all.filter(p => p.short) : short ? [{rate: made.rate, planned: goalOf(rd, av)}] : [];
  for (const p of slow) {
    const box = document.createElement("div"); box.className = "diag-box short";
    box.textContent = (p.item ? `${itemName(p.item)}. ` : "") + fill(t("short_note"), {r: fmtNum(p.rate, 2), g: fmtNum(p.planned, 2)});
    diag.appendChild(box);
  }
  if (avOracle) {
    const ob = document.createElement("div");
    ob.className = "diag-box";
    const stTxt = Object.entries(avOracle.status_breakdown || {}).map(([k, val]) => `${statusName(k)}: ${val}`).join(", ");
    ob.textContent = `${t("oracle_verified")} (${fmtNum(rd.oracle_report.elapsed_sec, 2, 0)} s): ${t("or_line").replace("{real}", fmtNum(avOracle.real_items_per_sec, 2)).replace("{est}", fmtNum(avOracle.estimated_items_per_sec, 2)).replace("{pct}", fmtNum(avOracle.target_achievement_pct, 1, 0)).replace("{work}", fmtNum(avOracle.working_pct, 1, 0)).replace("{bad}", avOracle.failed_placements).replace("{status}", stTxt)}`;
    diag.appendChild(ob);
  }
  for (const [i, d] of (av.ai_diagnosis || []).entries()) {
    const box = document.createElement("div"); box.className = "diag-box";
    box.textContent = said((av.ai_diagnosis_say || [])[i], d)[0];
    diag.appendChild(box);
  }
  const aList = el("auditList"); aList.textContent = "";
  for (const f of av.audit.findings) {
    const row = document.createElement("div"); row.className = "find-box";
    const [msg, gain] = said(f.say, f.message, f.gain);
    const sp = document.createElement("span"); sp.textContent = msg;
    const bd = document.createElement("span"); bd.className = "badge"; bd.textContent = gain;
    row.appendChild(sp); row.appendChild(bd); aList.appendChild(row);
  }
  for (const [i, p] of av.audit.passed.entries()) {
    const row = document.createElement("div");
    row.className = "passed";
    row.textContent = said((av.audit.passed_say || [])[i], p)[0];
    aList.appendChild(row);
  }

  // Materials list: what it takes to build this layout by hand
  const matBox = el("materialsBox");
  if (matBox) {
    const counts = new Map();
    for (const e of av.entities || []) {
      counts.set(e.name, (counts.get(e.name) || 0) + 1);
      for (const [m, c] of Object.entries(e.modules || {})) if (c > 0) counts.set(m, (counts.get(m) || 0) + c);
    }
    const items = [...counts.entries()].sort((a, b) => b[1] - a[1]);
    if (items.length) {
      const pills = items.map(([name, cnt]) => {
        const chip = document.createElement("span"); chip.className = "pill";
        const label = /-module(?:-\d)?$/.test(name) ? moduleName(name) : entName(name);
        chip.append(makeIcon(name), `${fmtNum(cnt)}× ${label}`);
        return chip;
      });
      matBox.replaceChildren(t("materials_lbl"), ...pills);
      matBox.classList.remove("hidden");
    } else {
      matBox.replaceChildren();
      matBox.classList.add("hidden");
    }
  }

  // Stages Table
  const tb = el("stagesTbody"); tb.textContent = "";
  // Only the product itself is measured: its row says so, the others stay the plan
  const lastItem = (rd.book || []).find(b => b.variant_id === av.variant_id)?.item || rd.target_recipe;
  // ... or each of the products, when there are several
  const seenAs = name => all.length ? all.find(p => p.recipe === name && p.rate !== null) : made && name === lastItem ? {rate: made.rate, short} : null;
  el("stagesNote").classList.toggle("hidden", !av.stages.some(s => seenAs(s.recipe_name)));
  for (const s of av.stages) {
    const tr = document.createElement("tr");
    const cells = [
      {t: `#${s.stage_index}`},
      {t: itemName(s.recipe_name), icon: s.recipe_name},
      {t: entName(s.machine_name), icon: s.machine_name},
      {t: fmtNum(s.required_per_sec, 2)},
      seenAs(s.recipe_name) ? {t: fmtNum(seenAs(s.recipe_name).rate, 2), cls: {slow: "warn", none: "bad"}[seenAs(s.recipe_name).short] || "measured"} : {t: fmtNum(s.actual_per_sec, 2)},
      {t: `${s.machine_count} (${s.parallel_rows}×)`},
      {t: `${fmtNum(s.max_belt_load_pct)}%${s.dual_lane_output ? " ⇄" : ""}`},
      {t: `${s.inserter_out_count}× ${s.inserter_status}`},
      {t: s.power_mw ? `${fmtNum(s.power_mw, 1)} MW` : "—"},
    ];
    for (const c of cells) {
      const td = document.createElement("td");
      if (c.cls) td.className = c.cls;
      if (c.icon) { td.style.whiteSpace = "nowrap"; td.appendChild(makeIcon(c.icon, "ico-md")); }
      td.appendChild(document.createTextNode(c.t));
      tr.appendChild(td);
    }
    tb.appendChild(tr);
  }
  const rawS = Object.entries(av.raw_inputs_per_sec || {}).map(([k, v]) => `${itemName(k)}: ${fmtNum(v, 2, 0)}/s`).join(" | ");
  el("busSummary").textContent = rawS;

  drawSvg(av, autoFit);
}

async function loadBlueprintString(sim, idx) {
  const v = sim.variants[idx];
  if (v.blueprint_string) return v.blueprint_string;
  const r = await fetch(`/api/sim/${sim.sim_id}/blueprint/${idx}?version=${sim.version}&lang=${currentLang}`);
  if (r.ok) v.blueprint_string = (await r.json()).blueprint_string;
  return v.blueprint_string;
}

function renderScoreBreakdown(b) {
  const box = el("scoreBox"); box.textContent = "";
  if (!b) return;
  const measured = {
    area: v => fmtNum(v), aspect: v => `${fmtNum(v, 2)}:1`, transport: v => fmtNum(v),
    power: v => `${fmtNum(v, 1)} MW`, shortfall: v => `${fmtNum(v * 100, 1)}%`, belts: v => fmtNum(v),
  };
  const tbl = document.createElement("table"); tbl.className = "score-tbl";
  const addRow = (cells, tag, cls) => {
    const tr = document.createElement("tr"); if (cls) tr.className = cls;
    for (const c of cells) { const td = document.createElement(tag); td.textContent = c; tr.appendChild(td); }
    tbl.appendChild(tr);
  };
  addRow([t("sc_title"), t("sc_measured"), t("sc_tiles")], "th");
  for (const x of b.terms) addRow([t("sc_" + x.key), measured[x.key](x.value), fmtNum(x.tiles, 1)], "td");
  addRow([t("sc_total"), "", fmtNum(b.total_tiles, 1)], "td", "total");
  addRow([t(b.rate_exponent === 2 ? "sc_score2" : "sc_score"), `${fmtNum(b.counted_per_sec, 2)} /s`, fmtNum(b.score, 2)], "td", "total");
  const note = document.createElement("div"); note.className = "score-note";
  note.textContent = `${t(b.capped ? "sc_capped" : "sc_uncapped")} ${fmtNum(b.counted_per_sec, 2)} /s (${t("sc_target")} ${fmtNum(b.target_per_sec, 2)} /s).`;
  box.appendChild(tbl); box.appendChild(note);
}

let lineMeasuring = false;
async function verifyInFactorioOracle() {
  if (!currentSim || !currentSim.sim_id) return;
  const btn = el("btnVerifyOracle");
  btn.disabled = true;
  lineMeasuring = true;
  btn.textContent = t("verifying_oracle");
  const still = gameClock("line", text => { btn.textContent = `${t("verifying_oracle")} ${text}`; }, true);
  try {
    if (activeSnap) { activeSnap = null; renderActiveSim(true); }
    const step = activeStep, shown = activeLayout();
    const r = await fetch(`/api/sim/${encodeURIComponent(currentSim.sim_id)}${step ? `/milestone/${step}` : ""}/verify-oracle`, { method: "POST" });
    const rep = await r.json();
    if (!r.ok || !rep.ok) {
      setStatus(`${t("oracle_fail")}: ${rep.error || rep.detail || r.status}`, true);
    } else {
      if (step) shown.real_items_per_sec = rep.results[0].real_items_per_sec; else currentSim.oracle_report = rep;
      renderActiveSim(false);
    }
  } catch (err) {
    setStatus(`${t("oracle_fail")}: ${err}`, true);
  } finally {
    still();
    lineMeasuring = false;
    btn.disabled = false;
    btn.textContent = t("btn_verify_oracle");
  }
}

// The view glides to its goal. Every change starts from the goal, so fast wheel steps add up.
let camGoal = null, camFrame = 0, camLast = 0;
function glideTo(x, y, s) {
  if (calmMotion.matches || document.hidden) { stopGlide(); panX = x; panY = y; scale = s; scheduleCanvasDraw(); return; }
  camGoal = {x, y, s};
  if (!camFrame) { camLast = performance.now(); camFrame = requestAnimationFrame(glideStep); }
}
function stopGlide() { cancelAnimationFrame(camFrame); camFrame = 0; camGoal = null; }
function glideStep(now) {
  const part = 1 - Math.exp(-Math.min(50, Math.max(1, now - camLast)) / 55), g = camGoal;
  camLast = now;
  // One share for place and scale keeps the point under the cursor still
  panX += (g.x - panX) * part; panY += (g.y - panY) * part; scale += (g.s - scale) * part;
  const there = Math.abs(g.x - panX) < 0.3 && Math.abs(g.y - panY) < 0.3 && Math.abs(g.s / scale - 1) < 0.001;
  if (there) { panX = g.x; panY = g.y; scale = g.s; camGoal = null; }
  camFrame = there ? 0 : requestAnimationFrame(glideStep);
  scheduleCanvasDraw();
}
// ---- the room beside a drawing ----
const NARROW_PX = 500;  // a phone: short badges, and the layout takes what they leave
const sideRoom = width => width < NARROW_PX ? 86 : 150;
// ---- end of the room beside a drawing ----
function fitViewport(w, h, glide = false) {
  const b = el("bpCanvas").getBoundingClientRect();
  const high = b.height - (el("dlgChart").open ? el("dlgChart").offsetHeight + 8 : 0);  // the chart covers the lower part
  // The badges with amounts stand beside the layout; a longer word than "OUT" needs that much more (a phone keeps them on screen itself)
  const side = sideRoom(b.width) + (b.width < NARROW_PX ? 0 : Math.max(0, outSignWidth(el("bpCanvas").getContext("2d")) - 34));
  // In a room of this width, with these margins above and below: the scale and where the layout lies
  const ctx = el("bpCanvas").getContext("2d"), amounts = el("lkAmounts").checked && bpState && w === bpState.cols * BP_CELL;
  const place = (width, top, bottom) => {
    const s = Math.min(1.6, Math.max(0.01, Math.min((width - side * 2) / Math.max(1, w), (high - top - bottom) / Math.max(1, h))));
    const x = (width - w * s) / 2, middle = top + (high - top - bottom - h * s) / 2;
    // Badges of a low, long layout (a mall) reach far above and below it: they have to fit in the room as well
    const badges = amounts ? portBadges(ctx, bpState.v, bpState.cols, s * BP_CELL).filter(k => k.side !== "top") : [];
    const up = Math.min(0, ...badges.map(k => k.p - BADGE_H / 2)), down = Math.max(h * s, ...badges.map(k => k.p + BADGE_H / 2));
    return {s, x, y: Math.min(Math.max(middle, top - up), high - bottom - down), badges};
  };
  // The view buttons must not lie on the layout or its badges: it goes above them or left of them, whichever leaves it bigger
  const seen = document.querySelector(".stage .view").getBoundingClientRect();
  const from = seen.left - b.left - 6, below = seen.top - b.top - 6;
  const covered = p => seen.width > 0 && (p.x + w * p.s > from && p.y + h * p.s > below || p.badges.some(k => {
    const at = p.x + (k.x + (k.side === "left" ? 0 : 1)) * p.s * BP_CELL + (k.side === "left" ? -k.wide - 4 : 4);
    const shown = b.width < NARROW_PX ? Math.max(1, Math.min(b.width - k.wide - 1, at)) : at;  // as `drawPorts` puts it
    return shown + k.wide > from && p.y + k.p + BADGE_H / 2 > below;
  }));
  const above = place(b.width, 24, Math.max(24, high - below));
  const {s, x, y} = [place(b.width, 24, 24), above, place(Math.max(120, from), 24, 24)].filter(p => !covered(p)).sort((p, q) => q.s - p.s)[0] || above;
  if (glide) { glideTo(x, y, s); return; }
  stopGlide();
  panX = x; panY = y; scale = s;
  scheduleCanvasDraw();
}
// Zoom around a point of the canvas. The view moves only as much as the scale really changed, and never loses the blueprint.
let worldW = 1, worldH = 1;
function zoomAt(x, y, factor) {
  const b = el("bpCanvas").getBoundingClientRect();
  const fit = Math.min(b.width / worldW, b.height / worldH);
  const from = camGoal || {x: panX, y: panY, s: scale};
  const next = Math.max(fit * 0.6, Math.min(4.0, from.s * factor));
  const real = next / from.s;
  const [gx, gy] = inView(x - (x - from.x) * real, y - (y - from.y) * real, next);
  glideTo(gx, gy, next);
}
function inView(x, y, s) {
  const b = el("bpCanvas").getBoundingClientRect(), keep = 80;
  return [Math.min(b.width - keep, Math.max(keep - worldW * s, x)), Math.min(b.height - keep, Math.max(keep - worldH * s, y))];
}
function keepInView() {
  [panX, panY] = inView(panX, panY, scale);
  scheduleCanvasDraw();
}
function applyTransform() { scheduleCanvasDraw(); }

// "/" looks for a product, Ctrl+F looks through the saved blueprints instead of the text on the page
window.addEventListener("keydown", e => {
  if (e.altKey) return;
  const ctrl = e.ctrlKey || e.metaKey, typing = e.target.closest && e.target.closest("input:not([type=checkbox], [type=range]), textarea, [contenteditable]");
  // With a drawing on screen Ctrl+F finds machines on it (find.js); the saved blueprints can be searched from there
  if (ctrl && !e.shiftKey && e.code === "KeyF" && typeof findHasDrawing === "function" && findHasDrawing()) { e.preventDefault(); findOpen(); return; }
  const [id, box] = ctrl && !e.shiftKey && e.code === "KeyF" ? ["dlgSaves", "txtSaveSearch"] : e.key === "/" && !ctrl && !typing ? ["dlgProduct", "txtRecipeSearch"] : [];
  if (!id) return;
  // In the mall "/" looks for a product of the mall; the saved blueprints and Ctrl+F belong to the production line
  if (document.body.classList.contains("mode-mall")) {
    if (id === "dlgProduct" && typeof mlFocusSearch === "function") { e.preventDefault(); mlFocusSearch(); }
    return;
  }
  e.preventDefault();
  if (!el(id).open) {
    for (const d of document.querySelectorAll("dialog[open]")) d.close();
    openDlg(id);
  }
  el(box).select();
});

// W, A, S, D (or the arrows) move the map while they are held, with Shift faster. The place on the keyboard counts, not the letter.
const MOVES = {KeyW: [0, 1], KeyS: [0, -1], KeyA: [1, 0], KeyD: [-1, 0], ArrowUp: [0, 1], ArrowDown: [0, -1], ArrowLeft: [1, 0], ArrowRight: [-1, 0]};
const held = new Set();
let moveFrame = 0, moveLast = 0, moveFast = false;
function canMoveMap(target) {
  return !!bpState && !document.querySelector("dialog[open]") && !(target.closest && target.closest("input, select, textarea, [contenteditable]"));
}
function moveStep(now) {
  moveFrame = 0;
  if (!held.size) return;
  const step = Math.min(50, now - moveLast) * (moveFast ? 2.2 : 0.9);
  moveLast = now;
  let dx = 0, dy = 0;
  for (const code of held) { dx += MOVES[code][0]; dy += MOVES[code][1]; }
  dx = Math.sign(dx); dy = Math.sign(dy);
  const slant = dx && dy ? Math.SQRT1_2 : 1;
  [panX, panY] = inView(panX + dx * step * slant, panY + dy * step * slant, scale);
  scheduleCanvasDraw();
  moveFrame = requestAnimationFrame(moveStep);
}
const ZOOM_KEYS = {"+": 1.25, "=": 1.25, "-": 0.8, "_": 0.8};
window.addEventListener("keydown", e => {
  moveFast = e.shiftKey;
  if (ZOOM_KEYS[e.key] && !e.ctrlKey && !e.metaKey && !e.altKey && canMoveMap(e.target)) { e.preventDefault(); zoomCanvas(ZOOM_KEYS[e.key]); return; }
  if (!MOVES[e.code] || e.ctrlKey || e.metaKey || e.altKey || !canMoveMap(e.target)) return;
  e.preventDefault();
  held.add(e.code);
  if (!moveFrame) { stopGlide(); moveLast = performance.now(); moveFrame = requestAnimationFrame(moveStep); }
});
window.addEventListener("keyup", e => { moveFast = e.shiftKey; held.delete(e.code); });
window.addEventListener("blur", () => held.clear());

if (touchOnly()) document.querySelector("#emptyHint span").textContent = t("empty_1");  // already while the page loads
