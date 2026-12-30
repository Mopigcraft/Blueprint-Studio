// Shared by the whole page: its state, what a layout makes, windows, menus and the status line;
// then what a search is doing: its steps, the Algorithms window and the production diagram.
let catalog = null, selectedGroup = "All", selectedRecipe = "electronic-circuit", maxCpu = 20;
let activeSimId = null, currentSim = null, lastSimVersion = -1, activeVariantIdx = 0;
let moreProducts = [];  // the products besides the first one, on the same line: {recipe, rate per second, unit} (products.js)
let openedSave = null;  // a saved blueprint on screen, in the shape of a finished search; the real search goes on behind it
const shownSim = () => openedSave || currentSim;
let savedBlocks = {...PREFS.save_blocks};  // saved book -> the block that was shown last (0 is block 1)
// Without a game the program's simulator says what a layout makes; such a rate is never shown as measured
const simRate = v => v && v.real_items_per_sec == null ? v.simulated_items_per_sec ?? null : null;
// ---- what a layout makes ----
const simPasses = (rate, goal) => rate > 0 && rate >= goal * 0.98;
// What was measured: the game first, then the simulator; null when neither has seen the layout
function measured(rd, v) {
  const rep = rd.oracle_report && rd.oracle_report.ok && (rd.oracle_report.results || []).find(r => r.variant_id === v.variant_id);
  const real = rep ? rep.real_items_per_sec : v.real_items_per_sec;
  if (real != null) return {rate: real, game: true};
  return v.simulated_items_per_sec != null ? {rate: v.simulated_items_per_sec, game: false} : null;
}
// What it has to reach: the goal the player asked for. A block of a book has its own amount, and a layout that is not one
// of the results (a step or a moment of the search) or a piece to repeat may be meant to make only a part of the goal.
// The planned rate of a result is not used: a puzzle that is too slow gets its measured rate written there
function goalOf(rd, v) {
  const goal = rd.target_items_per_sec, block = (rd.book || []).find(b => b.variant_id === v.variant_id);
  if (block) return block.total / block.copies;  // what every copy of the block has to make
  if (v.items_per_sec == null) return goal;
  const whole = !v.repeat && (rd.variants || []).some(x => x.variant_id === v.variant_id);
  return whole ? goal : Math.min(goal, v.items_per_sec);
}
// Every product of a line with several: what it was planned for and what was measured; [] with one product
function goods(rd, v) {
  const rep = rd.oracle_report && rd.oracle_report.ok && (rd.oracle_report.results || []).find(r => r.variant_id === v.variant_id);
  return (v.products || []).map(p => {
    const again = rep && (rep.products || []).find(x => x.recipe === p.recipe);  // measured on request, after the search
    const real = again?.measured ?? (rep && p.recipe === rd.target_recipe ? rep.real_items_per_sec : null) ?? p.measured ?? null;
    const rate = real ?? p.simulated ?? null;
    return {...p, rate, game: real != null, short: rate === null ? "" : !(rate > 0) ? "none" : simPasses(rate, p.planned) ? "" : "slow"};
  });
}
// "none": it makes nothing, "slow": under its goal, "": fine or not measured
function shortOf(rd, v) {
  const all = goods(rd, v);
  if (all.length) return all.every(p => p.short === "none") ? "none" : all.some(p => p.short) ? "slow" : "";
  const m = measured(rd, v);
  return !m ? "" : !(m.rate > 0) ? "none" : simPasses(m.rate, goalOf(rd, v)) ? "" : "slow";
}
// The title of the button beside a result: "less than planned" only when something is measured and falls short
function whyTitle(rd, v) {
  const short = shortOf(rd, v), all = goods(rd, v);
  if (!short) return "tip_can_be_less_t";
  return all.length && !all.every(p => p.short) ? "tip_some_less_t" : "tip_less_than_planned_t";
}
// ---- end of what a layout makes ----
// The measured rate, or what it was planned for when nothing has measured it
const rateOf = (rd, v) => measured(rd, v)?.rate ?? v.items_per_sec;
const ofGoal = (rd, v) => fill(t("rate_of"), {r: fmtNum(rateOf(rd, v), 2), g: fmtNum(goalOf(rd, v), 2)});
// ---- made on Aquilo ----
// From the game's data: the recipes only Aquilo's pressure allows, and the fluids only Aquilo has or only its fluids give
const AQUILO_RECIPES = ["fusion-reactor", "fusion-generator", "cryogenic-plant", "quantum-processor", "cryogenic-science-pack"];
const AQUILO_FLUIDS = ["ammoniacal-solution", "lithium-brine", "fluorine", "ammonia"];
const PUMPED = [...AQUILO_FLUIDS, "crude-oil"];  // what Aquilo gives at a pump
const onAquilo = v => (v.stages || []).some(s => AQUILO_RECIPES.includes(s.recipe_name)) || Object.keys(v.raw_inputs_per_sec || {}).some(f => AQUILO_FLUIDS.includes(f));
// ---- end of made on Aquilo ----
// Under the copy buttons: what the reader has to know about the string just copied
let notedFor = "";
function sayCopied(sim, v) {
  const short = shortOf(sim, v), lines = [];
  const block = (sim.book || []).find(b => b.variant_id === v.variant_id);
  const bad = goods(sim, v).find(p => p.short);
  if (short) lines.push((bad ? `${itemName(bad.item)}. ` : "") + fill(t(`copied_${short}${block ? "_block" : ""}`), {n: block && block.number, r: fmtNum(bad ? bad.rate : rateOf(sim, v), 2), g: fmtNum(bad ? bad.planned : goalOf(sim, v), 2)}));
  lines.push(t("paste_how"));
  notedFor = `${v.variant_id} ${short}`;
  showNote("copyNote", lines);
}
// A note that opens and closes smoothly; the words stay while it closes
function showNote(id, lines) {
  if (lines.length) el(`${id}Text`).replaceChildren(...lines.map(x => { const s = document.createElement("span"); s.textContent = x; return s; }));
  el(id).classList.toggle("on", !!lines.length);
}
// After a copy from the panel: a book answers for its first block that falls short
const noteCopy = () => {
  const sim = shownSim(), av = activeLayout();
  if (sim && av) sayCopied(sim, (sim.book && sim.variants.find(x => shortOf(sim, x))) || av);
};
const bySim = () => { const s = shownSim(); return !!s && (s.checker === "simulator" || (s.variants || []).some(v => simRate(v) != null)); };
const simKey = key => bySim() ? `${key}_sim` : key;  // the words of the simulator where the game's would claim a test
let activeSnap = null;  // {t, layout}: a moment picked on the chart
let activeStep = null, stepLayouts = {};  // a step of the search picked in the side panel, and the layouts loaded so far
let panX = 24, panY = 24, scale = 1.0, isPanning = false, sx0 = 0, sy0 = 0;

function el(id) { return document.getElementById(id); }
const systemCalm = matchMedia("(prefers-reduced-motion: reduce)");
const calmMotion = {get matches() { const m = el("selMotion").value; return m === "calm" || (m === "system" && systemCalm.matches); }};
const showMotion = () => { document.documentElement.classList.toggle("calm", calmMotion.matches); if (typeof moveOff === "function") moveOff(); };
systemCalm.addEventListener("change", showMotion);
function openDlg(id) {
  const d = el(id), from = document.activeElement && document.activeElement.getBoundingClientRect();
  d.showModal();
  if (id === "dlgProduct") { facePicker(); renderRecipeGrid(); }
  for (const part of d.querySelectorAll(".dlg-body")) part.scrollTop = 0;  // every window starts with its heading
  if (from && from.width) {
    // Layout size, not the scaled one that the opening animation shows
    const left = (innerWidth - d.offsetWidth) / 2, top = (innerHeight - d.offsetHeight) / 2;
    d.style.setProperty("--from", `${from.left + from.width / 2 - left}px ${from.top + from.height / 2 - top}px`);
  }
  if (id === "dlgProduct" && !touchOnly()) el("txtRecipeSearch").select();  // on a phone the keyboard would cover the list
  if (id === "dlgAlgo") renderAlgorithms();
  if (id === "dlgSaves") loadSaves();
  if (id === "dlgInputs") listGameSaves();
}
for (const d of document.querySelectorAll("dialog")) {
  // A click on the dark area around the window lands on the dialog element itself
  d.addEventListener("click", ev => { if (ev.target === d || ev.target.closest("[data-close]")) d.close(); });
}
// A window whose contents change glides to its new height. The observer speaks before the new size is painted.
const sizeWatch = new ResizeObserver(list => {
  for (const {target: d} of list) {
    if (d.growing) continue;
    const to = d.offsetHeight, from = d.lastHeight;
    d.lastHeight = d.open ? to : 0;
    if (!d.open || !from || Math.abs(to - from) < 3 || calmMotion.matches) continue;
    d.growing = d.animate({height: [`${from}px`, `${to}px`]}, {duration: 260, easing: "cubic-bezier(.2, .8, .2, 1)"});
    d.growing.onfinish = d.growing.oncancel = () => { d.growing = null; };
  }
});
for (const d of document.querySelectorAll("dialog")) sizeWatch.observe(d);
// Rows that stay move to their new place, new ones fade in. `id` names a row; rows out of sight are not worth the work.
function glide(box, update, id = n => n.dataset.key) {
  const seen = n => { const r = n.getBoundingClientRect(); return r.bottom > -200 && r.top < innerHeight + 200 && r.height ? r : null; };
  const before = new Map(calmMotion.matches ? [] : [...box.children].map(n => [id(n), seen(n)]).filter(x => x[0] && x[1]));
  update();
  if (calmMotion.matches) return;
  const now = [...box.children].map(n => [n, before.get(id(n)), seen(n)]).filter(x => x[2]);
  for (const [n, old, r] of now) {
    if (!old) move(n, [{opacity: 0, transform: "translateY(8px)"}, {opacity: 1, transform: "none"}], 240);
    else if (Math.abs(old.top - r.top) + Math.abs(old.left - r.left) > 1) move(n, [{transform: `translate(${old.left - r.left}px, ${old.top - r.top}px)`}, {transform: "none"}], 260);
  }
}
// The button itself says that it worked
async function tell(btn, text, good = true) {
  btn.usual ??= btn.textContent;
  clearTimeout(btn.back);
  btn.textContent = text; btn.classList.toggle("good", good); btn.classList.toggle("stop", !good);
  btn.back = setTimeout(() => { btn.textContent = btn.usual; btn.usual = undefined; btn.classList.remove("good", "stop"); move(btn, [{opacity: .4}, {opacity: 1}], 200); }, 1800);
  move(btn, [{transform: "scale(.97)"}, {transform: "none"}], 220);
}
async function copyText(btn, get, done) {
  try {
    const text = await get();
    if (!text) throw new Error("empty");
    await navigator.clipboard.writeText(text);
    done?.();
    tell(btn, `✓ ${t("copied")} • ${fmtNum(Math.max(1, Math.round(text.length / 1024)))} KB`);
  } catch (err) { console.error(err); tell(btn, t("copy_fail"), false); }
}
document.addEventListener("click", ev => {
  if (!ev.target.closest("#btnCopyMore")) showCopyMenu(false);
  if (!ev.target.closest("#btnUnit")) showUnitMenu(false);
  const l = document.querySelector(".layers");
  if (l.open && !l.contains(ev.target)) l.open = false;
});
// A menu under or over its button: mouse, arrows, Home, End and Tab. Escape is handled for the whole page
// One list open at a time: a press anywhere outside closes it, also a press on the button of another one
const MENUS = new WeakMap();
function closeMenus(but) { for (const m of document.querySelectorAll(".menu.open")) if (m !== but) MENUS.get(m)?.(false); }
document.addEventListener("pointerdown", ev => {
  for (const m of document.querySelectorAll(".menu.open")) if (!m.contains(ev.target) && !m.parentElement.contains(ev.target)) MENUS.get(m)?.(false);
}, true);
function wireMenu(btn, menu) {
  const show = (on, focusFirst = false) => {
    if (on) closeMenus(menu);
    menu.classList.toggle("open", on);
    btn.setAttribute("aria-expanded", on);
    if (on && focusFirst) (menu.querySelector('[aria-checked="true"]') || menu.querySelector("button")).focus();
  };
  btn.addEventListener("click", ev => show(!menu.classList.contains("open"), ev.detail === 0));  // detail 0: opened from the keyboard
  btn.addEventListener("keydown", ev => {
    if (ev.key !== "ArrowDown" && ev.key !== "ArrowUp") return;
    ev.preventDefault();
    show(true, true);
  });
  menu.addEventListener("keydown", ev => {
    const items = [...menu.querySelectorAll("button")], at = items.indexOf(document.activeElement);
    const to = {ArrowDown: (at + 1) % items.length, ArrowUp: (at - 1 + items.length) % items.length, Home: 0, End: items.length - 1}[ev.key];
    if (to === undefined) return;
    ev.preventDefault();
    items[to].focus();
  });
  menu.addEventListener("focusout", ev => {  // Tab out of the menu closes it
    if (!ev.relatedTarget || (!menu.contains(ev.relatedTarget) && ev.relatedTarget !== btn)) show(false);
  });
  MENUS.set(menu, show);
  return show;
}
const showCopyMenu = wireMenu(el("btnCopyMore"), el("copyMenu")), showUnitMenu = wireMenu(el("btnUnit"), el("unitMenu"));
function toggleChart() {
  const d = el("dlgChart");
  if (d.open) { d.close(); return; }
  d.show();
  if (currentSim) drawGeekChart(currentSim);
  if (bpState) fitViewport(worldW, worldH, true);
}
function setStatus(text, bad = false) {
  el("statusTxt").textContent = text; el("statusTxt").title = text;
  el("statusTxt").classList.toggle("bad", bad);
}
// Draft, cells, puzzle and test run one after another; small products may finish without a puzzle
let pollFailures = 0;
const FOOT_STEPS = ["parts", "join", "whole", "block", "cells", "puzzle", "tighten", "modules", "rows", "test", "test_sim", "scrap", "scrap_game"];
function showSteps(steps, box = el("steps")) {
  const list = (steps || ["cells", "puzzle", "tighten", "modules", "test"].map(name => ({name, state: "waiting"}))).filter(x => FOOT_STEPS.includes(x.name) && x.state !== "skipped")
    .filter(x => x.state !== "waiting" || !["parts", "join", "block", "whole", "rows"].includes(x.name));  // these are not for every factory
  // A step that runs counts its seconds, a finished one shows how long it took
  const time = x => x.state === "running" || (x.state === "done" && x.seconds >= 0.1) ? `${fmtNum(x.seconds, x.seconds < 10 ? 1 : 0)} s` : "";
  const key = list.map(x => x.name + x.state + time(x)).join() + currentLang;
  if (box.dataset.key === key) return;
  box.dataset.key = key;
  const had = new Set([...box.children].map(li => li.dataset.name + li.className));
  box.replaceChildren(...list.map(x => {
    const li = document.createElement("li"), mark = document.createElement("i"), name = document.createElement("span"), took = document.createElement("small");
    li.dataset.name = x.name;
    li.className = {running: "now", done: "done"}[x.state] || "";
    mark.className = "mark"; mark.setAttribute("aria-hidden", "true");
    name.textContent = t(x.name === "test" ? simKey("r_test") : `r_${x.name}`); took.textContent = time(x);
    li.append(mark, name, took);
    if (li.className && !had.has(x.name + li.className)) move(mark, [{transform: "scale(.4)", opacity: 0}, {transform: "none", opacity: 1}], 260);
    return li;
  }));
}
// The smallest layout so far, over time, in the Chart button: the search at a glance
function renderSpark(sim) {
  const spark = el("spark");
  let best = Infinity;
  const pts = ((sim && sim.history) || []).filter(p => p.area > 0).map(p => [p.t, best = Math.min(best, p.area)]);
  spark.classList.toggle("hidden", pts.length < 2);
  if (pts.length < 2) return;
  const t0 = pts[0][0], t1 = Math.max(t0 + 1, pts[pts.length - 1][0], (sim && sim.elapsed_sec) || 0);
  const hi = pts[0][1], lo = Math.min(hi - 1, pts[pts.length - 1][1]);
  const xy = ([t, a]) => `${(2 + (t - t0) / (t1 - t0) * 44).toFixed(1)},${(2 + (hi - a) / (hi - lo) * 12).toFixed(1)}`;
  pts.push([t1, pts[pts.length - 1][1]]);
  spark.querySelector("polyline").setAttribute("points", pts.map(xy).join(" "));
  spark.querySelector("title").textContent = `${fieldsOf(hi)} → ${fieldsOf(pts[pts.length - 1][1])}`;
}
// A rate as people read it: 0.005/s of uranium-235 is 0.3 a minute, not "0.01/s"
function perSec(v) { return v > 0 && v < 0.1 ? `${fmtNum(v * 60, 2)}/min` : `${fmtNum(v, 2)}/s`; }
// Every number the reader sees goes through here, so all of them are written the same way. `least` below `digits`
// drops the trailing zeros. Fields, blueprint text and what goes to the server stay plain.
// ---- numbers as people type them ----
// 5k = 5000, 1.5M, 2G; 1,5 and 1.5; 5 000; a sum such as 3*1.2k. Worked out by hand: nothing typed is ever run as code
const NUMBER_UNITS = {k: 1e3, tys: 1e3, m: 1e6, mln: 1e6, g: 1e9, b: 1e9, bn: 1e9, mld: 1e9};
const MW_UNITS = {...NUMBER_UNITS, m: 1, g: 1000, w: 1e-6, kw: 1e-3, mw: 1, gw: 1000};  // in a field of megawatts 2G is 2 GW
function calculate(text, units = NUMBER_UNITS, zero = false) {
  const plain = String(text).trim().replace(/(\d)[\s'_\u00a0\u202f](?=\d{3}(?!\d))/g, "$1")  // spaces between thousands
    .replace(/(?<![\d.,])[1-9]\d{0,2}(?:([.,])\d{3})(?:\1\d{3})+(?![\d.,])/g, n => n.replace(/[.,]/g, ""))  // 1,000,000
    .replace(/(?<![\d.,])[1-9]\d{0,2}(,\d{3})(?![\d.,])/g, n => commaIsThousands() ? n.replace(",", "") : n);
  const parts = plain.replace(/,/g, ".").replace(/[×]|x(?![a-z])/gi, "*").replace(/[÷:]/g, "/").match(/(?:\d+\.?\d*|\.\d+)\s*[a-z]*|[-+*/()]|\S/gi) || [];
  let i = 0;
  const atom = () => {
    const p = parts[i++];
    if (p === "-") return -atom();
    if (p === "+") return atom();
    if (p === "(") { const v = sum(); if (parts[i++] !== ")") return NaN; return v; }
    const m = /^([\d.]+)\s*([a-z]*)$/i.exec(p || ""), unit = m && m[2].toLowerCase();
    return !m || (unit && !Object.hasOwn(units, unit)) ? NaN : parseFloat(m[1]) * (unit ? units[unit] : 1);
  };
  const product = () => { let v = atom(); while (parts[i] === "*" || parts[i] === "/") v = parts[i++] === "*" ? v * atom() : v / atom(); return v; };
  const sum = () => { let v = product(); while (parts[i] === "+" || parts[i] === "-") v = parts[i++] === "+" ? v + product() : v - product(); return v; };
  const v = Math.round(sum() * 1e9) / 1e9;  // 1.1k is 1100, not 1100.0000000000002
  return i === parts.length && Number.isFinite(v) && (v > 0 || zero && v === 0) ? v : null;
}
// 5,000 is five thousand to an English reader and exactly five to a Polish one
const commaIsThousands = () => (1000).toLocaleString(numLocale(), {useGrouping: "always"}).charAt(1) === ",";
// ---- end of numbers as people type them ----
// A small field with limits: the number is taken when the reader leaves it; nonsense brings the last one back
function numberField(box, {low, high, step = 1, whole = false, now, take}) {
  box.type = "text"; box.inputMode = "decimal"; box.autocomplete = "off"; box.spellcheck = false;
  box.dataset.low = low; box.dataset.high = high;  // a link is checked against the same limits (share.js)
  const put = v => { const n = Math.max(low, Math.min(high, whole ? Math.round(v) : v)); box.value = n; if (n !== now()) take(n); };
  box.value = now();
  box.onchange = () => { const v = calculate(box.value, NUMBER_UNITS, low <= 0); if (v === null) box.value = now(); else put(v); };
  box.onkeydown = e => {
    if (e.key !== "ArrowUp" && e.key !== "ArrowDown") return;
    e.preventDefault();
    put((calculate(box.value, NUMBER_UNITS, true) ?? now()) + (e.key === "ArrowUp" ? step : -step));
  };
}

// A test in Factorio: `tell(text, share)` hears four times in three seconds how long it runs and how much is left
const clockTime = s => s < 120 ? fill(t("gc_sec"), {s: Math.round(s)}) : fill(t("gc_min"), {m: Math.floor(Math.round(s) / 60), s: Math.round(s) % 60});
function clockWords(c, early) {
  const s = clockTime(c.elapsed);
  if (c.left === null || c.left === undefined) return fill(t("gc_starts"), {s});
  return fill(t(early ? "gc_most" : "gc_left"), {s, r: clockTime(Math.max(1, c.left))}) + (c.games > 1 ? ` (${fill(t("gc_again"), {n: c.games})})` : "");
}
function gameClock(name, tell, early = false) {
  const t0 = performance.now();
  let over = false;
  (async () => {
    while (!over) {
      let c = {running: false};
      try { c = await (await fetch(`/api/game-clock/${name}`)).json(); } catch { /* the next look */ }
      if (over) return;
      tell(clockWords({left: null, games: 1, ...c, elapsed: (performance.now() - t0) / 1000}, early), c.share || 0);
      await new Promise(ok => setTimeout(ok, 750));
    }
  })();
  return () => { over = true; };
}
// An entry that cannot be taken: said to screen readers, and the frame turns red (app.css)
function markInvalid(field, bad) { if (bad) field.setAttribute("aria-invalid", "true"); else field.removeAttribute("aria-invalid"); }
// A control that cannot be used says why, under the pointer or after a tap, and what has to be changed first lights up.
// `why` is a word of the language files ("" = it can be used), `at` the control that unlocks it.
// A button, checkbox or radio stays in reach of Tab (aria-disabled) and is kept from doing anything further down. A list
// or a slider can still be changed by the browser's own picker, so it is really disabled and its label takes the focus
const offByAria = node => node.matches("button, input[type=checkbox], input[type=radio]");
const isOff = node => node.disabled || node.getAttribute("aria-disabled") === "true";
function offFor(node, why, at = "") {
  const old = WHY.node === node && (node.dataset.why !== (why || undefined) || node.dataset.whyAt !== at);  // its bubble is open
  const aria = offByAria(node);
  node.disabled = !aria && !!why;
  if (aria && why) node.setAttribute("aria-disabled", "true"); else if (node.dataset.off === "aria") node.removeAttribute("aria-disabled");
  const label = aria ? null : node.closest("label");
  if (why) node.dataset.off = aria ? "aria" : "native"; else delete node.dataset.off;
  if (label && why) { label.tabIndex = 0; label.setAttribute("role", "group"); label.dataset.whyHold = ""; label.setAttribute("aria-description", t(why)); }
  else if (label && "whyHold" in label.dataset) { for (const a of ["tabindex", "role", "aria-description", "data-why-hold"]) label.removeAttribute(a); }
  if (why) { node.dataset.why = why; node.dataset.whyAt = at; } else { delete node.dataset.why; delete node.dataset.whyAt; }
  if (why) node.setAttribute("aria-description", t(why)); else node.removeAttribute("aria-description");  // no pointer: a screen reader says it
  if (!old) return;
  const touch = WHY.touch;
  whyHide();
  if (why) whyShow(node, touch);  // another reason under the same pointer; none when it can be used now
}
const WHY = {node: null, timer: 0, touch: false};
function whyHide() {
  clearTimeout(WHY.timer);
  if (!WHY.node) return;
  WHY.node = null;
  el("whyNot").classList.remove("on");
  for (const n of document.querySelectorAll(".why-at")) n.classList.remove("why-at");
}
function whyShow(node, touch) {
  if (WHY.node === node) return;
  whyHide();
  const box = el("whyNot");
  (node.closest("dialog[open]") || document.body).append(box);  // a window lies above everything else on the page
  box.textContent = t(node.dataset.why);
  whyPlace(node, box);
  void box.offsetWidth;
  box.classList.add("on");
  WHY.node = node; WHY.touch = !!touch;
  const at = node.dataset.whyAt && el(node.dataset.whyAt);
  if (at) (at.closest(".ow-field") || at).classList.add("why-at");
  if (touch) WHY.timer = setTimeout(whyHide, 5000);
}
function whyPlace(node, box) {
  const r = node.getBoundingClientRect(), line = (node.closest("label") || node).getBoundingClientRect();
  const wide = Math.min(320, innerWidth - 24);
  box.style.maxWidth = `${wide}px`;
  box.style.left = `${Math.max(12, Math.min(line.left, innerWidth - 12 - Math.min(wide, box.offsetWidth)))}px`;
  const under = r.bottom + 6, room = innerHeight - under;
  box.style.top = `${room > box.offsetHeight + 12 ? under : Math.max(12, r.top - 6 - box.offsetHeight)}px`;
}
const whyOf = target => {
  if (!(target instanceof Element)) return null;
  const own = target.closest("[data-why]"), holder = own ? null : target.closest("label, [data-why-hold]");
  return own || (holder && holder.querySelector("[data-off]"));
};
document.addEventListener("pointerover", e => { if (e.pointerType === "touch") return; const n = whyOf(e.target); if (n) whyShow(n); else whyHide(); }, true);
document.addEventListener("pointerdown", e => { const n = whyOf(e.target); if (n) whyShow(n, e.pointerType === "touch"); else whyHide(); }, true);
// The keyboard: the reason comes with the focus and goes with it
document.addEventListener("focusin", e => { const n = whyOf(e.target); if (n && e.target.matches(":focus-visible")) whyShow(n); });
document.addEventListener("focusout", e => { if (WHY.node && whyOf(e.target) === WHY.node) whyHide(); });
// Tab may scroll the control into sight: its bubble follows instead of going
document.addEventListener("scroll", () => {
  if (WHY.node && whyOf(document.activeElement) === WHY.node) whyPlace(WHY.node, el("whyNot")); else whyHide();
}, true);
document.addEventListener("keydown", e => { if (e.key === "Escape" || !whyOf(e.target)) whyHide(); }, true);
// ---- using a control that is off ----
// Nothing happens: stopped on the window, before any handler of the page hears of it
const offTarget = e => e.target instanceof Element ? e.target.closest('[data-off="aria"]') : null;
function offStop(e) {
  const node = offTarget(e);
  if (!node || e.type === "keydown" && e.key !== "Enter" && e.key !== " ") return;
  e.preventDefault();
  e.stopImmediatePropagation();
  if (e.type === "click" || e.type === "keydown") whyShow(node, e.pointerType === "touch");
}
for (const type of ["click", "auxclick", "dblclick", "keydown", "input", "change", "dragstart"]) window.addEventListener(type, offStop, true);
// ---- end of using a control that is off ----

// A line of news under a mode that went wrong is also written where the player looks: beside the field, or on top of
// the panel. The line itself is then left out of what a screen reader says, so it is not heard twice
function sayError(line, box, text, bad) {
  line.textContent = text; line.classList.toggle("bad", bad); line.setAttribute("aria-hidden", String(bad));
  if (box.textContent === (bad ? text : "")) return;
  box.textContent = bad ? text : "";
  if (bad) box.scrollIntoView({block: "nearest", behavior: document.documentElement.classList.contains("calm") ? "auto" : "smooth"});
}
function fmtNum(v, digits = 0, least = digits) { return v.toLocaleString(numLocale(), {minimumFractionDigits: least, maximumFractionDigits: digits, useGrouping: "always"}); }
const ALGO_ICONS = {
  block: "M3 3h18v18H3z",
  puzzle: "M3 3h10v6H9v6H3zM15 3h6v10H11v-2h4zM3 17h8v-2h10v6H3z",
  rows: "M3 3h18v4H3zM3 10h18v4H3zM3 17h18v4H3z",
};
function algoLabel(name) {
  const s = document.createElement("span"); s.className = "algo";
  const svg = svgEl("svg", {viewBox: "0 0 24 24", "aria-hidden": "true"});
  svg.appendChild(svgEl("path", {d: ALGO_ICONS[name]}));
  s.append(svg, t(`a_${name}`));
  return s;
}
function renderAlgorithms() {
  const limits = catalog && catalog.algorithm_limits;
  el("btnAlgo").classList.toggle("hidden", !limits);
  if (!limits) return;
  const runs = (currentSim && currentSim.algorithms) || [];
  const now = runs.find(r => r.state === "running");
  el("btnAlgo").classList.toggle("running", !!now);
  el("btnAlgo").replaceChildren(...(now ? [t("working"), algoLabel(now.name)] : [t("algorithms")]));
  if (!el("dlgAlgo").open) return;
  if (typeof renderFlow === "function") renderFlow();
  renderRoute();
  const top = currentSim && currentSim.variants && currentSim.variants[0];
  const add = (row, tag, cls, text) => { const n = document.createElement(tag); n.className = cls; n.textContent = text; row.append(n); };
  const num = (_, k) => limits[k].toLocaleString(numLocale());
  el("algoRule").textContent = t("algo_winner").replace(/\{(\w+)\}/g, num);
  el("algoList").replaceChildren(...Object.keys(ALGO_ICONS).map(name => {
    const run = runs.find(r => r.name === name);
    const row = document.createElement("div"); row.className = `algo-row ${run ? run.state : ""}`;
    row.append(algoLabel(name));
    let state = run ? t(`s_${run.state}`) : "";
    if (run && run.seconds) state += `, ${fmtNum(run.seconds)} s, ${run.best_area ? `${t("best_lbl")} ${fieldsOf(run.best_area)}` : t("no_working")}`;
    add(row, "span", "state", state);
    add(row, "p", "", t(`how_${name}`));
    add(row, "p", "when", t(`when_${name}`).replace(/\{(\w+)\}/g, num));
    if (run && run.note) add(row, "p", "", t(`n_${run.note}`));
    if (run && run.best_area && currentSim.status !== "running" && top && top.algorithm === name) add(row, "p", "won", t("winner"));
    return row;
  }));
}
// The way of the search, step by step, with what every tool of the second stage has done
function renderRoute() {
  const steps = currentSim && currentSim.steps;
  const make = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text !== undefined) n.textContent = text; return n; };
  if (!steps) { el("route").replaceChildren(make("p", "hint", t("no_search"))); return; }
  el("route").replaceChildren(...steps.map(x => {
    const li = make("li", x.state), head = make("div", "r-head");
    head.append(make("b", "", t(x.name === "test" ? simKey("r_test") : `r_${x.name}`)), make("span", "", x.state === "waiting" || x.state === "skipped" ? t(`s_${x.state}`) : `${fmtNum(x.seconds, 0)} s`));
    li.append(head, make("p", "", t(`rd_${x.name}`)));
    const facts = Object.entries(x.detail || {}).filter(([k]) => k !== "modules" || x.detail.modules > 1).map(([k, n]) => `${t(`f_${k}`)} ${k === "tries" ? fmtCount(n) : fmtNum(n)}`);
    if (facts.length) li.append(make("p", "facts", facts.join(", ")));
    if (x.name === "tighten" && x.state !== "waiting" && x.state !== "skipped") li.append(toolTable(make));
    return li;
  }));
}
function toolTable(make) {
  const box = make("div", "tools");
  const best = Math.max(1, ...Object.values(currentSim.tools).map(x => x.gains));
  for (const [name, x] of Object.entries(currentSim.tools)) {
    const part = /^Second stage: (.*)/.exec(currentSim.engine_used || "")?.[1];
    const doing = part && name !== "clean" && name === ({ "tighter cells": "cells", "pulling together": "pull" }[part] || (/cells|pull/.test(name) ? "" : name));
    const row = make("div", `tool${doing ? " doing" : ""}`);
    const bar = make("i"); bar.style.transform = `scaleX(${x.gains / best})`;
    const gain = name === "cells" ? (x.gains ? `${t("t_found")} ${x.gains}` : "")
      : [x.tiles ? `${x.tiles > 0 ? "−" : "+"}${fieldsOf(Math.abs(x.tiles))}` : "", x.belts ? `${x.belts > 0 ? "−" : "+"}${fmtNum(Math.abs(x.belts))} ${t("t_belts")}` : ""].filter(Boolean).join(", ");
    row.append(make("b", "", t(`t_${name}`)), make("span", "", `${t("f_tries")} ${fmtCount(x.tries)}`), make("em", "", gain), make("small", "", t(`td_${name}`)), bar);
    box.append(row);
  }
  if (currentSim.gains.length) {
    box.append(make("b", "gains-head", t("last_gains")));
    for (const g of currentSim.gains.slice(0, 5)) {
      box.append(make("p", "", `${t(`t_${g.tool}`)}: ${g.before[0]}×${g.before[1]} → ${g.after[0]}×${g.after[1]}, ${t("t_belts")} ${g.before[2]} → ${g.after[2]}`));
    }
  }
  return box;
}

// Production diagram: what is made from what. Columns go from raw inputs on the left to the product on the right.
function renderGraph(v) {
  const g = v.graph, box = el("graphBox");
  if (!g || !g.nodes.length) { box.textContent = ""; return; }
  const nw = 178, nh = 62, gapX = 74, gapY = 16;
  const cols = [], nodes = [...g.nodes], links = [];
  // A line that passes a column gets a thin place of its own there, so it does not run behind the boxes
  for (const x of g.edges) {
    const from = g.nodes.find(n => n.id === x.from), to = g.nodes.find(n => n.id === x.to), way = [x.from];
    for (let c = from.column + 1; c < to.column; c++) {
      const id = `pass:${x.from}:${c}`;
      if (!nodes.some(n => n.id === id)) nodes.push({id, kind: "pass", column: c, item: x.item});
      way.push(id);
    }
    way.push(x.to);
    way.slice(1).forEach((id, i) => links.push({from: way[i], to: id}));
    x.way = way;
  }
  for (const n of nodes) (cols[n.column] ||= []).push(n);
  const tall = n => n.kind === "pass" ? 12 : nh + gapY;
  const at = new Map();
  // Every column is sorted by where its inputs come from, so fewer lines cross
  const total = c => c.reduce((a, n) => a + tall(n), 0);
  const height = Math.max(...cols.filter(Boolean).map(total));
  const put = c => { let y = (height - total(c)) / 2; for (const n of c) { at.set(n.id, {x: n.column * (nw + gapX), y, mid: y + (n.kind === "pass" ? 6 : nh / 2), n}); y += tall(n); } };
  cols.filter(Boolean).forEach(put);
  for (let pass = 0; pass < 6; pass++) {
    const order = cols.filter(Boolean); if (pass % 2) order.reverse();
    for (const c of order) {
      const mid = n => { const ys = links.filter(x => x.from === n.id || x.to === n.id).map(x => at.get(x.from === n.id ? x.to : x.from).mid); return ys.reduce((a, b) => a + b, 0) / (ys.length || 1); };
      const m = new Map(c.map(n => [n, mid(n)]));
      c.sort((a, b) => m.get(a) - m.get(b)); put(c);
    }
  }
  const W = cols.length * (nw + gapX) - gapX, svg = svgEl("svg", {viewBox: `-2 -2 ${W + 4} ${height + 4}`, role: "img", "aria-label": t("tab_graph")});
  svg.style.width = `${Math.max(W, 300)}px`;
  const max = {}, hues = ["#6db0ff", "#7fd19b", "#f0b866", "#c9a2ff", "#ff9db0", "#7adbd3", "#d9c86a", "#9fb4ff"];
  const items = [...new Set(g.edges.map(x => x.item))], color = item => hues[items.indexOf(item) % hues.length];
  for (const x of g.edges) max.all = Math.max(max.all || 0, x.rate);
  const lines = g.edges.map(x => {
    let d = "";
    x.way.slice(1).forEach((id, i) => {
      const a = at.get(x.way[i]), b = at.get(id), x1 = a.x + nw, c = gapX / 2;
      d += `${i ? `L ${x1} ${a.mid}` : `M ${x1} ${a.mid}`} C ${x1 + c} ${a.mid} ${b.x - c} ${b.mid} ${b.x} ${b.mid} `;
    });
    const line = svgEl("path", {d, fill: "none", stroke: color(x.item), "stroke-width": 1.5 + 5 * Math.sqrt(x.rate / max.all), class: "g-line"});
    const title = svgEl("title", {}); title.textContent = `${itemName(x.item)}: ${perSec(x.rate)}`; line.append(title);
    svg.append(line);
    return [x, line];
  });
  for (const {x, y, n} of at.values()) {
    if (n.kind === "pass") continue;
    const group = svgEl("g", {transform: `translate(${x} ${y})`, class: `g-node ${n.kind}`, tabindex: 0});
    group.append(svgEl("rect", {width: nw, height: nh, rx: 7}), svgEl("image", {href: API + `/api/icon/${encodeURIComponent(n.item)}`, x: 9, y: 13, width: 36, height: 36}));
    // the product says what was measured, the other boxes are the plan
    const made = v.made && n.kind === "stage" ? [v.made, ...(v.made.more || [])].find(m => m.item === n.item) : null, own = !!made;
    const name = itemName(n.item), line2 = `${perSec(own ? made.rate : n.rate)}`;
    const line3 = n.kind === "stage" ? `${fmtNum(n.machines)}× ${entName(n.machine)}` : t(n.kind === "input" ? "g_input" : "g_waste");
    [[name, 18, "g-name"], [line2, 35, "g-rate"], [line3, 51, "g-more"]].forEach(([str, ty, cls]) => {
      const tx = svgEl("text", {x: 53, y: ty, class: cls});
      if (own && cls === "g-rate" && made.short) tx.style.fill = made.short === "none" ? "var(--danger)" : "var(--warn)";
      tx.textContent = str.length > 20 ? `${str.slice(0, 19)}…` : str; group.append(tx);
    });
    const title = svgEl("title", {}); title.textContent = name; group.append(title);
    const focus = on => {
      svg.classList.toggle("focus", on);
      for (const [edge, path] of lines) path.classList.toggle("on", on && (edge.from === n.id || edge.to === n.id));
    };
    group.onmouseenter = group.onfocus = () => focus(true); group.onmouseleave = group.onblur = () => focus(false);
    svg.append(group);
  }
  box.replaceChildren(svg);
}
function renderMadeBy(v) {
  if (!v.algorithm) return;
  const cells = (v.cells || []).map(c => {
    const chip = document.createElement("span"); chip.className = "pill";
    chip.append(makeIcon(c.item_name), `${c.copies}× ${itemName(c.item_name)}, ${t("n_machines")} ${c.machine_count}, ${t(c.made_by === "strip" ? "a_strip" : "a_block").toLowerCase()}`);
    return chip;
  });
  const modules = v.copies > 1 ? [`${t("n_modules")} ${v.copies} `] : [];
  el("madeBy").replaceChildren(t("made_by"), algoLabel(v.algorithm), ...modules, ...cells);
}
function openTab(tabId, btn) {
  for (const id of ["tabGraph", "tabStages", "tabAi", "tabBp"]) el(id).classList.toggle("hidden", id !== tabId);
  for (const b of btn.parentElement.children) b.classList.toggle("active", b === btn);
}
function makeIcon(name, cls = "ico-sm") {
  const img = document.createElement("img");
  img.alt = ""; img.className = cls; img.loading = "lazy";  // before src: set after it, every icon of a closed window loads at once
  img.src = API + `/api/icon/${encodeURIComponent(name)}`;
  img.onerror = () => { img.style.display = "none"; };
  return img;
}
function setTargetBadge(recipeName, displayName) {
  const b = el("selectedTargetBadge");
  b.textContent = "";
  b.appendChild(makeIcon(recipeName, "ico-sm"));
  b.appendChild(document.createTextNode(displayName));
  setRate(rateNow);  // belts are no unit for a fluid
  noteOwnTab(recipeName);
}
