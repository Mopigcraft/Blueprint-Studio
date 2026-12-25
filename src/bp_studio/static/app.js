let catalog = null, selectedGroup = "All", selectedRecipe = "electronic-circuit", maxCpu = 20;
let activeSimId = null, currentSim = null, lastSimVersion = -1, activeVariantIdx = 0;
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
// "none": it makes nothing, "slow": under its goal, "": fine or not measured
function shortOf(rd, v) {
  const m = measured(rd, v);
  return !m ? "" : !(m.rate > 0) ? "none" : simPasses(m.rate, goalOf(rd, v)) ? "" : "slow";
}
// ---- end of what a layout makes ----
// The measured rate, or what it was planned for when nothing has measured it
const rateOf = (rd, v) => measured(rd, v)?.rate ?? v.items_per_sec;
const ofGoal = (rd, v) => fill(t("rate_of"), {r: fmtNum(rateOf(rd, v), 2), g: fmtNum(goalOf(rd, v), 2)});
// ---- made on Aquilo ----
// From the game's data: the recipes only Aquilo's pressure allows, and the fluids only Aquilo has or only its fluids give
const AQUILO_RECIPES = ["fusion-reactor", "fusion-generator", "cryogenic-plant", "quantum-processor", "cryogenic-science-pack"];
const AQUILO_FLUIDS = ["ammoniacal-solution", "lithium-brine", "fluorine", "ammonia"];
const onAquilo = v => (v.stages || []).some(s => AQUILO_RECIPES.includes(s.recipe_name)) || Object.keys(v.raw_inputs_per_sec || {}).some(f => AQUILO_FLUIDS.includes(f));
// ---- end of made on Aquilo ----
// Under the copy buttons: what the reader has to know about the string just copied
let notedFor = "";
function sayCopied(sim, v) {
  const short = shortOf(sim, v), lines = [];
  const block = (sim.book || []).find(b => b.variant_id === v.variant_id);
  if (short) lines.push(fill(t(`copied_${short}${block ? "_block" : ""}`), {n: block && block.number, r: fmtNum(rateOf(sim, v), 2), g: fmtNum(goalOf(sim, v), 2)}));
  lines.push(t("paste_how"));
  notedFor = `${v.variant_id} ${short}`;
  showNote("copyNote", lines);
}
// A note that opens and closes smoothly; the words stay while it closes
function showNote(id, lines) {
  if (lines.length) el(`${id}Text`).replaceChildren(...lines.map(x => { const s = document.createElement("span"); s.textContent = x; return s; }));
  el(id).classList.toggle("on", !!lines.length);
  el(id).classList.remove("open");  // a new note starts folded (on a phone)
}
// On a phone a note takes two lines until it is tapped
el("notes").addEventListener("click", e => { const note = e.target.closest(".planet-note"); if (note) note.classList.toggle("open"); });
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
const showMotion = () => document.documentElement.classList.toggle("calm", calmMotion.matches);
systemCalm.addEventListener("change", showMotion);
function openDlg(id) {
  const d = el(id), from = document.activeElement && document.activeElement.getBoundingClientRect();
  d.showModal();
  if (from && from.width) {
    // Layout size, not the scaled one that the opening animation shows
    const left = (innerWidth - d.offsetWidth) / 2, top = (innerHeight - d.offsetHeight) / 2;
    d.style.setProperty("--from", `${from.left + from.width / 2 - left}px ${from.top + from.height / 2 - top}px`);
  }
  if (id === "dlgProduct") el("txtRecipeSearch").select();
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
function wireMenu(btn, menu) {
  const show = (on, focusFirst = false) => {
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
const FOOT_STEPS = ["parts", "join", "block", "whole", "cells", "puzzle", "tighten", "modules", "rows", "test"];
function showSteps(steps) {
  const list = (steps || ["cells", "puzzle", "tighten", "modules", "test"].map(name => ({name, state: "waiting"}))).filter(x => FOOT_STEPS.includes(x.name) && x.state !== "skipped")
    .filter(x => x.state !== "waiting" || !["parts", "join", "block", "whole", "rows"].includes(x.name));  // these are not for every factory
  // A step that runs counts its seconds, a finished one shows how long it took
  const time = x => x.state === "running" || (x.state === "done" && x.seconds >= 0.1) ? `${fmtNum(x.seconds, x.seconds < 10 ? 1 : 0)} s` : "";
  const key = list.map(x => x.name + x.state + time(x)).join() + currentLang;
  if (el("steps").dataset.key === key) return;
  el("steps").dataset.key = key;
  const had = new Set([...el("steps").children].map(li => li.dataset.name + li.className));
  el("steps").replaceChildren(...list.map(x => {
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
function fmtNum(v, digits = 0) { return v.toLocaleString(numLocale(), {minimumFractionDigits: digits, maximumFractionDigits: digits, useGrouping: "always"}); }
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
    if (run && run.seconds) state += `, ${run.seconds.toFixed(0)} s, ${run.best_area ? `${t("best_lbl")} ${fieldsOf(run.best_area)}` : t("no_working")}`;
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
  if (!steps) { el("route").replaceChildren(make("p", "count", t("no_search"))); return; }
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
    const title = svgEl("title", {}); title.textContent = `${x.item}: ${fmtNum(x.rate, 2)}/s`; line.append(title);
    svg.append(line);
    return [x, line];
  });
  for (const {x, y, n} of at.values()) {
    if (n.kind === "pass") continue;
    const group = svgEl("g", {transform: `translate(${x} ${y})`, class: `g-node ${n.kind}`, tabindex: 0});
    group.append(svgEl("rect", {width: nw, height: nh, rx: 7}), svgEl("image", {href: API + `/api/icon/${encodeURIComponent(n.item)}`, x: 9, y: 13, width: 36, height: 36}));
    // the product says what was measured, the other boxes are the plan
    const own = v.made && n.kind === "stage" && n.item === v.made.item;
    const name = n.item.replaceAll("-", " "), line2 = `${fmtNum(own ? v.made.rate : n.rate, 2)}/s`;
    const line3 = n.kind === "stage" ? `${fmtNum(n.machines)}× ${n.machine.replaceAll("-", " ")}` : t(n.kind === "input" ? "g_input" : "g_waste");
    [[name, 18, "g-name"], [line2, 35, "g-rate"], [line3, 51, "g-more"]].forEach(([str, ty, cls]) => {
      const tx = svgEl("text", {x: 53, y: ty, class: cls});
      if (own && cls === "g-rate" && v.made.short) tx.style.fill = v.made.short === "none" ? "var(--danger)" : "var(--warn)";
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
    chip.append(makeIcon(c.item_name), `${c.copies}× ${c.item_name}, ${t("n_machines")} ${c.machine_count}, ${t(c.made_by === "strip" ? "a_strip" : "a_block").toLowerCase()}`);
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
  img.src = API + `/api/icon/${encodeURIComponent(name)}`;
  img.alt = ""; img.className = cls; img.loading = "lazy";
  img.onerror = () => { img.style.display = "none"; };
  return img;
}
function setTargetBadge(recipeName, displayName) {
  const b = el("selectedTargetBadge");
  b.textContent = "";
  b.appendChild(makeIcon(recipeName, "ico-sm"));
  b.appendChild(document.createTextNode(displayName));
  setRate(rateNow);  // belts are no unit for a fluid
}
// Sets of machines, belts and modules: a few ready ones and the user's own
const GEAR = ["selModulePreset", "selMachElec", "selMachMetal", "selMachChem", "selMachAsm", "selBelt", "selInserter", "selPole", "selQuality"];
const READY_SETS = {
  early: ["none", "assembling-machine-1", "assembling-machine-1", "chemical-plant", "assembling-machine-1", "transport-belt", "inserter", "small-electric-pole", "normal"],
  mid: ["nauvis_tier1", "assembling-machine-2", "assembling-machine-2", "chemical-plant", "assembling-machine-2", "fast-transport-belt", "bulk-inserter", "medium-electric-pole", "normal"],
  nauvis: ["midgame_tier2", "assembling-machine-3", "assembling-machine-3", "chemical-plant", "assembling-machine-3", "express-transport-belt", "bulk-inserter", "auto_substation", "normal"],
  planets: ["midgame_tier2", "electromagnetic-plant", "foundry", "chemical-plant", "assembling-machine-3", "turbo-transport-belt", "stack-inserter", "auto_substation", "normal"],
  end: ["max_prod_speed_beacons", "electromagnetic-plant", "foundry", "cryogenic-plant", "assembling-machine-3", "turbo-transport-belt", "stack-inserter", "auto_substation", "normal"],
  eco: ["eco_low_power", "electromagnetic-plant", "foundry", "chemical-plant", "assembling-machine-3", "turbo-transport-belt", "stack-inserter", "auto_substation", "normal"],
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
  space: {values: ["midgame_tier2", "assembling-machine-3", "foundry", "chemical-plant", "assembling-machine-3", "turbo-transport-belt", "stack-inserter", "auto_substation", "normal"]},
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
}
function renderGearSets() {
  const now = gearNow().join(), own = ownSets;
  let note = t("setd_own");
  const chip = (text, values, about) => {
    const b = document.createElement("button");
    b.type = "button"; b.textContent = text; b.className = "q-btn";
    b.onclick = () => gearPicked(() => useGear(values));
    if (values.join() === now) { b.classList.add("active"); b.setAttribute("aria-pressed", "true"); note = about; }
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
  for (const o of sel.options) {
    const b = document.createElement("button");
    b.type = "button"; b.dataset.value = o.value; b.setAttribute("role", "option");
    const name = document.createElement("span"); name.textContent = o.textContent;
    b.append(makeIcon(icon(o.value)), name);
    b.onclick = () => {
      show(false); btn.focus();
      if (sel.value === o.value) return;
      sel.value = o.value;
      sel.dispatchEvent(new Event("change", {bubbles: true}));
    };
    menu.append(b);
  }
  sel.pickFace = () => {
    const o = sel.selectedOptions[0];
    const name = document.createElement("span"); name.className = "pick-name"; name.textContent = o ? o.textContent : "";
    btn.replaceChildren(makeIcon(icon(sel.value)), name, arrow());
    for (const b of menu.children) b.setAttribute("aria-checked", String(b.dataset.value === sel.value));
  };
  skin.replaceChildren(btn, menu);
  show = wireMenu(btn, menu);
  sel.pickFace();
}
// The banner above the drawing: the drawing, and the mall's line with its Stop, begin where it ends
function fitWarn() {
  const warn = el("gameWarn");
  document.documentElement.style.setProperty("--warn-h", warn.hidden ? "0px" : `${warn.offsetHeight}px`);
}
new ResizeObserver(fitWarn).observe(el("gameWarn"));
new MutationObserver(fitWarn).observe(el("gameWarn"), {attributes: true, attributeFilter: ["hidden"]});
function renderGameWarn() {
  const game = catalog && catalog.game_check || {};
  if (game.problem) el("gameWarnText").textContent = fill(t("gm_" + game.problem), {v: game.version});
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
  for (const n of document.querySelectorAll("[data-i18n]")) n.textContent = t(n.getAttribute("data-i18n"));
  for (const n of document.querySelectorAll("[data-i18n-placeholder]")) n.setAttribute("placeholder", t(n.getAttribute("data-i18n-placeholder")));
  for (const n of document.querySelectorAll("[data-i18n-title]")) n.title = t(n.getAttribute("data-i18n-title"));
  for (const n of document.querySelectorAll("[data-i18n-label]")) n.setAttribute("aria-label", t(n.getAttribute("data-i18n-label")));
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
  setRate(rateNow);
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
  el("cpuMini").textContent = `CPU ${tel.cpu_percent.toFixed(0)}%`; el("cpuMini").className = cpuLevel;
  el("ramMini").textContent = `RAM ${ram.toFixed(0)}%`; el("ramMini").className = level;
  el("hwCpuVal").textContent = `${tel.cpu_percent.toFixed(0)}%`; el("hwCpuVal").className = cpuLevel;
  el("hwRamVal").textContent = `${ram.toFixed(0)}% (${fmtNum(tel.ram_used_gb, 1)} / ${fmtNum(tel.ram_total_gb, 1)} GB)`; el("hwRamVal").className = level;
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
const openWays = new Set();  // products whose other recipes are on the list, too
function renderRecipeGrid() {
  if (!catalog) return;
  const q = el("txtRecipeSearch").value.trim().toLowerCase();
  const grid = el("recipeGrid");
  const filtered = catalog.recipes.filter(r => {
    if (selectedGroup !== "All" && r.group !== selectedGroup) return false;
    if (fromGame && el("chkUnlocked").checked && r.name !== selectedRecipe && !fromGame.recipes.includes(r.name)) return false;
    // The product is what counts. Other ways to make it are unfolded from its card
    if (r.main && r.name !== selectedRecipe && (!openWays.has(r.main) || fromInputs(r))) return false;
    return !q || [r.display_name, recName(r), r.name, r.product].some(x => x.toLowerCase().replace(/-/g, " ").includes(q.replace(/-/g, " ")));
  }).sort((a, b) => !!a.problem - !!b.problem);
  // Ways stand right behind their product
  for (const r of filtered.filter(x => x.main)) {
    filtered.splice(filtered.indexOf(r), 1);
    filtered.splice(filtered.findIndex(x => x.name === r.main) + 1 || filtered.length, 0, r);
  }
  const card = r => {
    const item = document.createElement("div"); item.className = "rec-item";
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "rec-card" + (r.name === selectedRecipe ? " selected" : "");
    btn.appendChild(makeIcon(r.name, "r-ico"));
    const wrap = document.createElement("div"); wrap.className = "r-txt";
    const n1 = document.createElement("span"); n1.className = "r-name"; n1.textContent = recName(r);
    const n2 = document.createElement("span"); n2.className = "r-id"; n2.textContent = r.name;
    wrap.appendChild(n1); wrap.appendChild(n2); btn.appendChild(wrap);
    const say = r.problem ? t(`rp_${r.problem}`) : r.main ? `${t("rp_from")} ${r.ingredients.map(x => itemName(x.name)).join(", ")}` : "";
    if (say) { const why = document.createElement("span"); why.className = "r-why"; why.textContent = say; wrap.append(why); }
    if (r.main) item.classList.add("way");
    item.dataset.key = r.name;
    item.append(btn);
    if (r.problem) { btn.setAttribute("aria-disabled", "true"); btn.tabIndex = -1; return item; }
    const ways = catalog.recipes.filter(x => x.main === r.name && !x.problem && !fromInputs(x)).length;
    if (ways) {
      const more = document.createElement("button"); more.type = "button"; more.className = "r-more"; more.setAttribute("aria-expanded", openWays.has(r.name));
      more.textContent = `+${ways}`; more.title = t("rp_ways"); more.setAttribute("aria-label", `${recName(r)}: ${t("rp_ways")}`);
      more.onclick = () => { if (!openWays.delete(r.name)) openWays.add(r.name); renderRecipeGrid(); grid.querySelector(`[data-key="${r.name}"] .r-more`)?.focus({preventScroll: true}); };
      item.append(more);
    }
    btn.onclick = () => {
      selectedRecipe = r.name;
      setTargetBadge(r.name, recName(r));
      renderResultHead();
      renderRecipeGrid();
      refreshSupplyPreview(true);
      el("dlgProduct").close();
    };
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
  ? [...new Set([selectedRecipe, ...madeHere])].map(n => catalog.recipes.find(r => r.name === n || r.product === n && !r.main)).filter(r => r && r.allow_productivity) : [];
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
  chemistry: el("selMachChem").value, assembling: el("selMachAsm").value});
const renderQualityNote = () => el("qualityNote").classList.toggle("on", el("selModulePreset").value === "quality_grind");
// Messages of the search the server writes in English
function searchError(text) {
  const pole = /^No layout was found that the chosen power pole \((.+)\) can power/.exec(text || "");
  return pole ? fill(t("err_pole"), {pole: itemName(pole[1])}) : text;
}
async function refreshSupplyPreview(resetIntermediates = false) {
  if (resetIntermediates) {
    externalItemsSet.clear();
    for (const id of ["selIron", "selCopper", "selWater", "selOil", "selPlastic"]) el(id).value = "auto";
  }
  const supply = getSupplyChoices();
  const resp = await fetch("/api/supply-preview", {
    method: "POST", headers: {"Content-Type": "application/json"},
    body: JSON.stringify({recipe: selectedRecipe, supply, machines: machinesNow()}),
  });
  if (!resp.ok) return;
  const info = await resp.json();
  planetConflict = info.planet_conflict && {...info.planet_conflict, recipe: info.recipe};
  planetPlace = info.planet_note;
  machineSwaps = info.machine_swaps || [];
  renderPlanetNote(); renderMachineNote(); renderQualityNote();
  const isDirect = el("selPlanetPreset").value === "direct_only";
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
const UNITS = ["s", "min", ...Object.keys(BELT_RATES)];
if (!UNITS.includes(rateUnit)) rateUnit = "s";  // "full belts" of the past did not say which ones
const makesFluid = () => !!(catalog && (catalog.recipes.find(r => r.name === selectedRecipe) || {}).fluid);
// A fluid does not travel on belts. The chosen belt comes back with the next product that does
const unitNow = () => BELT_RATES[rateUnit] && makesFluid() ? "s" : rateUnit;
const unitSize = u => u === "s" ? 1 : u === "min" ? 1 / 60 : BELT_RATES[u];
const unitName = u => BELT_RATES[u] ? t(`unit_${u}`) : `/${u}`;
function renderUnit() {
  const btn = el("btnUnit"), unit = unitNow(), belt = BELT_RATES[unit], fluid = makesFluid();
  btn.replaceChildren(...(belt ? [makeIcon(unit)] : []), unitName(unit));
  el("unitMenu").replaceChildren(...UNITS.map(u => {
    const b = document.createElement("button"), name = document.createElement("span"), what = document.createElement("span");
    b.type = "button"; b.dataset.unit = u; b.setAttribute("role", "menuitemradio"); b.setAttribute("aria-checked", u === unit);
    if (fluid && BELT_RATES[u]) { b.setAttribute("aria-disabled", "true"); b.title = t("only_items"); }
    name.textContent = t(`unit_${u}`);
    what.textContent = BELT_RATES[u] ? `${BELT_RATES[u]}/s` : `/${u}`;
    b.append(...(BELT_RATES[u] ? [makeIcon(u)] : []), name, what);
    return b;
  }));
}
const clampRate = v => Math.max(RATE_LEAST, Math.min(RATE_MOST, v));
const tidy = v => String(Math.round(v * 1000) / 1000).replace(".", (1.5).toLocaleString(numLocale()).charAt(1));
// ---- a rate that is not taken ----
// + - * / and brackets, worked out by hand: nothing typed here is ever run as code
function calculate(text) {
  const parts = text.replace(/,/g, ".").replace(/[×x]/gi, "*").replace(/[÷:]/g, "/").match(/\d+\.?\d*|\.\d+|[-+*/()]|\S/g) || [];
  let i = 0;
  const atom = () => {
    const p = parts[i++];
    if (p === "-") return -atom();
    if (p === "+") return atom();
    if (p === "(") { const v = sum(); if (parts[i++] !== ")") return NaN; return v; }
    return /^[\d.]+$/.test(p || "") ? parseFloat(p) : NaN;
  };
  const product = () => { let v = atom(); while (parts[i] === "*" || parts[i] === "/") v = parts[i++] === "*" ? v * atom() : v / atom(); return v; };
  const sum = () => { let v = product(); while (parts[i] === "+" || parts[i] === "-") v = parts[i++] === "+" ? v + product() : v - product(); return v; };
  const v = sum();
  return i === parts.length && Number.isFinite(v) && v > 0 ? v : null;
}
const RATE_LEAST = 0.05, RATE_MOST = 240;  // per second
// Will what stands in the field be replaced? `perUnit`: how many per second one of its unit is
function rateRefused(text, perUnit) {
  const v = calculate(text);
  return v === null || v * perUnit < RATE_LEAST - 1e-9 || v * perUnit > RATE_MOST + 1e-9;
}
// ---- end of a rate that is not taken ----
let rateNoteTimer = 0;
// Leaving the field: what could not be taken is said under it, then fades
function takeRate() {
  const typed = el("numRate").value.trim(), refused = typed !== "" && rateRefused(typed, unitSize(unitNow()));  // an emptied field just gets its rate back
  setRate(rateNow);  // the sum is replaced by its result, nonsense by the last good rate
  clearTimeout(rateNoteTimer);
  const note = el("rateNote"), said = v => `${tidy(v / unitSize(unitNow()))} ${unitName(unitNow())}`;
  if (refused) note.textContent = fill(t("rate_changed"), {x: typed.slice(0, 20), a: said(RATE_LEAST), b: said(RATE_MOST), r: said(rateNow)});
  note.classList.toggle("on", refused);
  if (refused) rateNoteTimer = setTimeout(() => note.classList.remove("on"), 6000);
}
function setRate(perSec, from = "") {
  rateNow = clampRate(perSec);
  if (from !== "field") { el("numRate").value = tidy(rateNow / unitSize(unitNow())); el("numRate").removeAttribute("aria-invalid"); }
  if (from !== "slider") el("rngRate").value = String(rateToSlider(rateNow));
  const units = [unitNow(), currentLang, makesFluid()].join();
  if (el("btnUnit").dataset.shown !== units) { el("btnUnit").dataset.shown = units; renderUnit(); }
  el("outRate").textContent = el("rngRate").ariaValueText = `${tidy(rateNow / unitSize(unitNow()))} ${unitName(unitNow())}`;
  el("lblRateMin").classList.toggle("live", from === "field" && /[-+*/():x×÷]/i.test(el("numRate").value));
  el("lblRateMin").textContent = from === "field" && el("lblRateMin").classList.contains("live") ? `= ${tidy(rateNow / unitSize(unitNow()))} ${unitName(unitNow())}`
    : unitNow() === "s" ? `(${tidy(rateNow * 60)} /min)` : `(${tidy(rateNow)} /s)`;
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
    supply: getSupplyChoices(),
    machines: machinesNow(),
    speed_recipes: speedChoices().filter(r => speedSet.has(r.name)).map(r => r.name),
    module_preset: el("selModulePreset").value, quality: el("selQuality").value,
    beacon_strategy: "auto", belt_tier: el("selBelt").value, inserter_tier: el("selInserter").value,
    pole_type: el("selPole").value, tile_mode: el("selTile").value,
    allow_long_inserters: true, allow_direct_insertion: true,
    allow_belt_weaving: el("chkWeaving").checked,
    add_io_signposts: el("chkSignposts").checked,
    time_limit_sec: 120.0, cpu_workers: parseInt(el("rngWorkers").value, 10),
  };
}

function fmtCount(n) {
  if (n >= 1e6) return `${(n / 1e6).toFixed(2)}M`;
  if (n >= 1e3) return `${(n / 1e3).toFixed(1)}k`;
  return String(Math.round(n));
}

let chartWinSec = 0; // 0 = All, >0 = visible time span in seconds
let chartPanEnd = null; // null = follow live right edge, number = custom right-edge timestamp
let chartHoverT = null;  // moment under the pointer
let chartDragging = false, chartDragX0 = 0, chartDragEnd0 = 0;
let simClientStartMs = 0;
let chartLiveTimer = null;

function startChartTicker() {
  stopChartTicker();
  chartLiveTimer = setInterval(() => {
    if (!activeSimId || !currentSim || currentSim.status !== "running") {
      if (!activeSimId) stopChartTicker();
      return;
    }
    const liveT = Math.max(currentSim.elapsed_sec || 0, (performance.now() - simClientStartMs) / 1000);
    el("etaLbl").textContent = `${liveT.toFixed(0)} s`;
    if (el("dlgChart").open) drawGeekChart(currentSim);
  }, 120);
}
function stopChartTicker() {
  if (chartLiveTimer) { clearInterval(chartLiveTimer); chartLiveTimer = null; }
}

function setChartWindow(sec, btn) {
  chartWinSec = sec;
  chartPanEnd = null;
  if (btn) {
    for (const b of el("chartWindows").children) b.classList.toggle("active", b === btn);
  }
  if (currentSim) drawGeekChart(currentSim);
}

function drawGeekChart(sim) {
  const svg = el("svgGeekChart");
  svg.textContent = "";
  const allHist = sim.history || [];
  const rect = svg.getBoundingClientRect();
  const W = Math.max(340, Math.round(rect.width || 800));
  const H = Math.max(110, Math.round(rect.height || 300));
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  const padL = 56, padR = 20, padT = 28, padB = 26;
  const cw = W - padL - padR, ch = H - padT - padB;

  const waiting = !allHist.some(p => p.area > 0);
  if (waiting) {  // hairlines of an empty chart; with results they follow the scale below
    for (let i = 0; i <= 3; i++) {
      const gy = padT + (ch * i) / 3;
      svg.appendChild(svgEl("line", {x1: padL, y1: gy, x2: W - padR, y2: gy, stroke: i === 3 ? "#344255" : "#283342", "stroke-width": 1}));
    }
  }

  const isRunning = sim.status === "running";
  const liveNowT = isRunning && simClientStartMs > 0
    ? Math.max(sim.elapsed_sec || 0, (performance.now() - simClientStartMs) / 1000)
    : (sim.elapsed_sec || 0);

  el("chartScan").classList.toggle("hidden", !waiting || !isRunning);
  if (waiting) {
    const t0Lbl = svgEl("text", {x: padL, y: H - 5, fill: "#a3b0c2", "font-size": 12, "text-anchor": "start"});
    t0Lbl.textContent = "0.0s";
    svg.appendChild(t0Lbl);
    const t1Lbl = svgEl("text", {x: W - padR, y: H - 5, fill: "#a3b0c2", "font-size": 12, "text-anchor": "end"});
    t1Lbl.textContent = `${liveNowT.toFixed(1)}s`;
    svg.appendChild(t1Lbl);
    const txt = svgEl("text", {x: W / 2, y: H / 2 + 4, fill: "#a3b0c2", "font-size": 14, "text-anchor": "middle"});
    txt.textContent = isRunning ? `${t("scanning")}, ${liveNowT.toFixed(0)} s` : "";
    svg.appendChild(txt);
    el("chartTip").style.display = "none";
    return;
  }

  // Compute time window [tStart, tEnd] — strictly clamped to [0, fullMaxT] so zoom/pan NEVER vanishes or collapses!
  // The time runs to the last test in the game too: it comes after the last change of the line
  const lastHistT = Math.max(allHist[allHist.length - 1].t, ...(sim.tests || []).map(x => x.t));
  const fullMaxT = Math.max(0.5, lastHistT, isRunning ? liveNowT : 0);
  const effWin = (chartWinSec > 0 && chartWinSec < fullMaxT * 0.99) ? Math.max(0.5, chartWinSec) : fullMaxT;
  let tEnd = chartPanEnd !== null ? Math.min(fullMaxT, Math.max(effWin, chartPanEnd)) : fullMaxT;
  let tStart = Math.max(0, tEnd - effWin);
  tEnd = Math.min(fullMaxT, tStart + effWin);
  const tSpan = Math.max(0.25, tEnd - tStart);

  // The last point before the window stays, so the line never starts in the air
  const inside = allHist.filter(p => p.area > 0 && p.t <= tEnd + 0.05);
  const before = inside.findLastIndex(p => p.t < tStart);
  // Time only goes forward on the chart: a point stamped a moment before the one ahead of it would draw a stub backwards
  let latest = 0;
  const vis = inside.slice(Math.max(0, before)).map(p => (latest = Math.max(latest, p.t), p.t < latest ? {...p, t: latest} : p));
  svg._fullMaxT = fullMaxT;

  const tests = (sim.tests || []).filter(x => x.area > 0 && x.t >= tStart - 0.05 && x.t <= tEnd + 0.05);
  const sizes = [...vis.map(p => p.area), ...tests.map(x => x.area)];
  const low = Math.min(...sizes), high = Math.max(...sizes), room = Math.max(4, (high - low) * 0.16, low * 0.01);
  // Round values on the scale (100, 150, 200), and the line kept off the edges, so its first and last points stand free
  const raw = (high - low + 2 * room) / 3, pow = 10 ** Math.floor(Math.log10(raw)), f = raw / pow;
  const step = (f <= 1 ? 1 : f <= 2 ? 2 : f <= 2.5 ? 2.5 : f <= 5 ? 5 : 10) * pow;
  const minA = Math.max(0, Math.floor((low - room) / step) * step), maxA = Math.ceil((high + room) / step) * step;
  const inset = 10, px = t => padL + inset + ((t - tStart) / tSpan) * (cw - 2 * inset);
  const py = a => padT + ch - ((a - minA) / (maxA - minA)) * ch;  // smaller is lower

  const defs = svgEl("defs", {}), clip = svgEl("clipPath", {id: "omClip"});
  clip.append(svgEl("rect", {x: padL, y: padT, width: cw, height: ch}));
  defs.append(clip);
  const plot = svgEl("g", {"clip-path": "url(#omClip)"});
  const addTxt = (x, y, str, fill, anchor = "start", size = 12) => {
    const tx = svgEl("text", {x, y, fill, "font-size": size, "text-anchor": anchor});
    tx.textContent = str; svg.append(tx); return tx;
  };

  for (const [node, key] of [[el("dlgChart").querySelector(".chart-note"), "chart_hint"], [el("dlgChart").querySelector('[data-i18n^="lg_up"]'), "lg_up"]]) {
    if (!node || node.dataset.i18n === simKey(key)) continue;
    node.dataset.i18n = simKey(key);
    node.textContent = t(node.dataset.i18n);
  }

  // 1. Hairlines of the scale
  for (let a = minA; a <= maxA + step / 2; a += step) {
    const gy = py(a);
    svg.append(svgEl("line", {x1: padL, y1: gy, x2: W - padR, y2: gy, stroke: a === minA ? "#344255" : "#283342", "stroke-width": 1}));
  }
  const marks = svgEl("g", {});  // points are not cut by the edge of the chart
  svg.append(defs, plot);

  // 2. The scale: tiles on the left, time below
  for (let a = minA; a <= maxA + step / 2; a += step) addTxt(padL - 8, py(a) + 4, fmtNum(a), "#a3b0c2", "end");
  addTxt(padL, H - 6, `${fmtNum(tStart, 0)} s`, "#a3b0c2");
  addTxt(padL + cw, H - 6, `${fmtNum(tEnd, 0)} s`, "#a3b0c2", "end");

  // 3. Area of the smallest sketch: blue until a test in the game says more
  let d = "";
  vis.forEach((p, i) => { d += i ? ` H ${px(p.t).toFixed(1)} V ${py(p.area).toFixed(1)}` : `M ${px(p.t).toFixed(1)} ${py(p.area).toFixed(1)}`; });
  // the line runs on to now, or after the search to its last test in the game
  const last = vis[vis.length - 1], tipX = px(isRunning && chartPanEnd === null ? Math.max(last.t, liveNowT) : Math.min(tEnd, Math.max(last.t, lastHistT))), tipY = py(last.area);
  d += ` H ${tipX.toFixed(1)}`;
  plot.append(svgEl("path", {d: `${d} V ${padT + ch} H ${px(vis[0].t).toFixed(1)} Z`, fill: "#6db0ff", opacity: 0.08}));
  plot.append(svgEl("path", {d, fill: "none", stroke: "#6db0ff", "stroke-width": 2.2, "stroke-linejoin": "round"}));

  // 4. Every jump is a dot; what made it is told under the pointer
  const jumps = vis.slice(1).map((p, i) => ({p, from: vis[i].area, diff: p.area - vis[i].area})).filter(j => j.diff && j.p.t >= tStart);
  for (const j of jumps) marks.append(svgEl("circle", {cx: px(j.p.t), cy: py(j.p.area), r: 3.6, fill: j.diff < 0 ? "#6db0ff" : "#f0b866", stroke: "#0d1117", "stroke-width": 1.4}));
  // Every layout measured in Factorio: a tick when it made its rate, a cross when it made too little
  for (const x of tests) {
    const g = svgEl("g", {transform: `translate(${px(x.t).toFixed(1)} ${py(x.area).toFixed(1)})`});
    g.append(svgEl("circle", {r: 7.5, fill: x.ok ? "#7fd19b" : "#f0b866", stroke: "#0d1117", "stroke-width": 1.6}),
      svgEl("path", {d: x.ok ? "M-3.4 0.2l2.3 2.4 4.5-5" : "M-2.8-2.8l5.6 5.6M2.8-2.8l-5.6 5.6", fill: "none", stroke: "#0c1a2b", "stroke-width": 2, "stroke-linecap": "round", "stroke-linejoin": "round"}));
    marks.append(g);
  }
  // A jump up says why: the smallest sketch made too little in the game, so a bigger layout that works took its place
  const up = jumps.filter(j => j.diff > 0).pop();
  if (up) {
    const ux = px(up.p.t), uy = py(up.p.area), fy = py(up.from);
    marks.append(svgEl("line", {x1: ux, y1: fy, x2: ux, y2: uy, stroke: "#f0b866", "stroke-width": 1.4, "stroke-dasharray": "3 3"}));
    const txt = t(up.p.step === "test" ? simKey("c_up_test") : "c_up");
    const right = ux + txt.length * 6.4 + 16 < W - padR;
    const lbl = svgEl("text", {x: right ? ux + 9 : ux - 9, y: Math.max(padT + 12, uy - 8), fill: "#f0b866", "font-size": 12, "text-anchor": right ? "start" : "end"});
    lbl.textContent = `${txt} (+${fmtNum(up.diff)})`;
    marks.append(lbl);
  }
  if (isRunning) marks.append(svgEl("circle", {cx: tipX, cy: tipY, r: 5 + 2 * Math.sin(performance.now() / 220), fill: "#6db0ff", opacity: 0.25}));
  marks.append(svgEl("circle", {cx: tipX, cy: tipY, r: 4, fill: "#e6ebf2", stroke: "#0d1117", "stroke-width": 1.4}));
  // The end of the search: what won, and whether the game has confirmed it
  const top = !isRunning && sim.status !== "verifying" && sim.variants && sim.variants[0];
  if (top && chartPanEnd === null) {
    const short = shortOf(sim, top), sim_rate = simRate(top), bySimulator = sim_rate != null && !short;
    const proven = !!measured(sim, top)?.game && !short;
    const below = tipY + 22 < padT + ch - 2;  // under the end of the line, where the jumps above it do not reach
    const lbl = svgEl("text", {x: tipX - 10, y: below ? tipY + 22 : Math.max(padT + 12, tipY - 12), fill: proven ? "#7fd19b" : "#e6ebf2", "font-size": 12.5, "font-weight": 600, "text-anchor": "end"});
    if (bySimulator) lbl.setAttribute("fill", "#9fd0ff");
    if (short) lbl.setAttribute("fill", short === "none" ? "#ff8a80" : "#f0b866");
    lbl.textContent = fill(t(short ? `c_result_${short}` : proven ? "c_result_ok" : bySimulator ? "c_result_sim" : "c_result"), {a: fieldsOf(top.area)});
    marks.append(lbl);
  }
  svg.append(marks);

  // 5. The pointer: a line through the whole chart and what was true at that moment
  const tip = el("chartTip"), mark = (t, color) => plot.append(svgEl("line", {x1: px(t), y1: padT, x2: px(t), y2: padT + ch, stroke: color, "stroke-width": 1.2}));
  if (activeSnap && activeSnap.t >= tStart) {
    mark(activeSnap.t, "#f0b866");
    plot.append(svgEl("circle", {cx: px(activeSnap.t), cy: py(activeSnap.layout.area), r: 5, fill: "#f0b866", stroke: "#0d1117", "stroke-width": 1.5}));
  }
  const at = chartHoverT === null ? -1 : allHist.findLastIndex(p => p.t <= chartHoverT && p.area > 0);
  if (at >= 0 && chartHoverT >= tStart && chartHoverT <= tEnd) {
    const p = allHist[at], first = allHist.findLastIndex((q, i) => i < at && q.area > 0 && q.area !== p.area), jump = first >= 0 ? p.area - allHist[first].area : 0;
    // Speed over the last few seconds before the pointer
    const from = allHist.findLast(q => q.t <= p.t - 2) || allHist[0], speed = p.t > from.t ? (p.evals - from.evals) / (p.t - from.t) : 0;
    const by = allHist.slice(first + 1, at + 1).find(q => q.by), who = by ? t(`t_${by.by}`) : p.step ? t(p.step === "test" ? simKey("r_test") : `r_${p.step}`) : "";
    mark(chartHoverT, "#a3b0c2");
    plot.append(svgEl("circle", {cx: px(chartHoverT), cy: py(p.area), r: 4.5, fill: "#e6ebf2", stroke: "#0d1117", "stroke-width": 1.5}));
    const tries = p.evals ? `\n${fmtCount(p.evals)} ${t("c_tries")}${speed > 0 ? `, ${fmtCount(speed)} ${t("c_tries")}/s` : ""}` : "";
    const near = (sim.tests || []).filter(x => Math.abs(x.t - chartHoverT) <= tSpan * 0.015);
    const tested = near.map(x => `\n${fill(t(simKey(x.ok ? "c_test_ok" : "c_test_bad")), {a: fieldsOf(x.area), r: fmtNum(x.real, 2), g: fmtNum(x.goal, 2)})}`).join("");
    tip.textContent = `${fmtNum(chartHoverT, 1)} s, ${fieldsOf(p.area)}${who ? `, ${who}` : ""}${jump ? `\n${t("c_change")} ${jump < 0 ? "−" : "+"}${fmtNum(Math.abs(jump))}` : ""}${tries}${tested}`;
    tip.style.display = "block";
    const x = px(chartHoverT), wide = tip.offsetWidth;
    tip.style.transform = `translateX(${Math.round(x + wide + 18 > W ? x - wide - 12 : x + 12)}px)`;
    svg._at = p;
  } else { tip.style.display = "none"; svg._at = null; }
  svg._vis = vis; svg._tStart = tStart; svg._tEnd = tEnd; svg._padL = padL; svg._cw = cw;
}

async function resetWarmStart() {
  await fetch("/api/sim/reset-warm", {method: "POST"}).catch(() => {});
  el("btnResetWarm").classList.add("hidden");
  el("warmBadge").classList.add("hidden");
}

async function startSimulation() {
  const cfg = buildStudioConfig();
  const autoOracle = el("chkAutoOracle").checked;

  el("btnStart").classList.add("hidden");
  el("btnStop").disabled = false;
  el("btnStop").textContent = t("btn_stop");
  el("btnStop").classList.remove("hidden");
  el("emptyHint").classList.add("hidden");
  showWorking(true);
  setStatus(t("btn_running"));
  showSteps(null);
  renderSpark(null);
  el("etaLbl").textContent = "0 s";
  lastSimVersion = -1;
  activeVariantIdx = 0;
  activeStep = null; stepLayouts = {}; openedSave = null; activeSnap = null;
  el("resultHead").classList.add("hidden");
  simClientStartMs = performance.now();
  chartPanEnd = null;
  currentSim = { status: "running", elapsed_sec: 0, placement_evals: 0, history: [], engine_used: "" };
  drawGeekChart(currentSim);
  startChartTicker();

  const resp = await fetch("/api/sim/start", {
    method: "POST", headers: {"Content-Type": "application/json"},
    body: JSON.stringify({
      config: cfg,
      max_time_sec: parseFloat(el("selLimit").value),
      stagnation_window_sec: parseFloat(el("selPatience").value),
      auto_verify_oracle: autoOracle,
      modules: el("selModules").value,
      save_result: el("chkAutoSave").checked,
      book: el("chkBook").checked,
      allow_long_shapes: el("chkLong").checked,
      // A case from the ranking runs with its own seed and without the memory of earlier searches, as the ranking does
      ...(window.rankingSeed != null ? {seed: window.rankingSeed, warm_start: false} : {}),
    }),
  });
  window.rankingSeed = null;  // the ranking's seed is for this one search; later searches are the user's own
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok || !data.sim_id) { endSearch(); setStatus(`${t("search_failed")} ${resp.status}`, true); return; }
  activeSimId = data.sim_id;
  pollSimulation();
}

function endSearch() {
  activeSimId = null;
  if (!bpState) { showWorking(false); el("emptyHint").classList.remove("hidden"); }
  stopChartTicker();
  el("btnStart").classList.remove("hidden");
  el("btnStop").classList.add("hidden");
}

async function pollSimulation() {
  if (!activeSimId) return;
  try {
    const resp = await fetch(`/api/sim/${activeSimId}?known_version=${lastSimVersion}`);
    if (resp.status === 404) { endSearch(); setStatus(t("sim_gone"), true); return; }
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    const data = await resp.json();
    pollFailures = 0;
    if (data.telemetry) applyTelemetry(data.telemetry);

    // Preserve cached variants if backend omitted them on non-mutating tick
    if (!data.variants && currentSim && currentSim.sim_id === data.sim_id && currentSim.variants) {
      data.variants = currentSim.variants;
    }
    const versionChanged = data.version !== lastSimVersion;
    if (versionChanged) lastSimVersion = data.version;
    currentSim = data;
    renderAlgorithms();

    // Update Geek Telemetry Strip + Convergence Chart
    const isRun = data.status === "running" || data.status === "verifying";
    const wb = el("warmBadge");
    if (data.warm_started) {
      wb.textContent = `warm 50/50 #${data.warm_run_number || 2}`;
      wb.classList.remove("hidden");
    } else {
      wb.classList.add("hidden");
    }
    const areas = (data.history || []).filter(p => p.area > 0);
    if (areas.length) {
      const first = areas[0].area, now = areas[areas.length - 1].area, pct = (now - first) / first * 100;
      el("chartArea").textContent = fieldsOf(now);
      // fewer tiles is better: a minus is a smaller factory; a plus means a bigger layout won because it really works
      el("chartGain").textContent = pct ? `${pct > 0 ? "+" : "−"}${fmtNum(Math.abs(pct), 1)}%` : "0%";
      if (pct) { const why = document.createElement("small"); why.textContent = t(pct < 0 ? "gain_smaller" : "gain_bigger"); el("chartGain").append(why); }
      el("chartGain").className = pct < 0 ? "good" : pct > 0 ? "warn" : "";
    } else { el("chartArea").textContent = el("chartGain").textContent = "—"; }
    el("geekAttemptsTxt").textContent = fmtCount(data.placement_evals);

    const stagLim = data.stagnation_limit_sec || 0;
    el("stagTxt").textContent = stagLim > 0 ? `${data.stagnation_sec.toFixed(0)} / ${stagLim.toFixed(0)} s` : `${data.stagnation_sec.toFixed(0)} s`;
    showSteps(data.steps);
    renderSpark(data);
    const nowStep = (data.steps || []).find(x => x.state === "running");
    const parts = /^Parts (\d+\/\d+)/.exec(data.engine_used || "");
    if (isRun && nowStep && parts) setStatus(`${t("st_parts")} ${parts[1]}`);
    else if (isRun && nowStep) setStatus(t({parts: "st_parts", join: "st_join", rows: "st_long_rows", plan: "stage_1", block: "one_block", cells: "stage_1", puzzle: "stage_2", tighten: "st_tighten", modules: "st_modules", test: "stage_3"}[nowStep.name]));
    el("etaLbl").textContent = `${data.elapsed_sec.toFixed(0)} s`;
    if (isRun) showLive(data, nowStep); else el("statusTxt").classList.remove("warn");

    if (el("dlgChart").open) drawGeekChart(data);
    // Always follow #1 (highest efficiency) live on the center blueprint canvas while running!
    if (versionChanged && data.variants && data.variants.length && !openedSave) {
      if (isRun) activeVariantIdx = 0;
      renderActiveSim(!activeSnap && (el("chkAutoFit").checked || !bpState));
    }

    if (isRun) {
      tabTitle(`${data.elapsed_sec.toFixed(0)} s`);
      setTimeout(pollSimulation, 250);
      return;
    }

    endSearch();
    if ((data.event_log || []).some(line => line.includes("could not be saved"))) notSaved("nosave_work");  // the automatic save
    if (data.variants && data.variants.length) {
      el("btnResetWarm").classList.remove("hidden");
      if (!openedSave) { activeVariantIdx = 0; renderActiveSim(!activeSnap && (el("chkAutoFit").checked || !bpState)); }
    }
    loadSaves();
    if (data.status === "error") { searchOver(t("search_failed")); setStatus(`${t("search_failed")} ${searchError(data.error)}`, true); showNoResult(data); return; }
    const top = data.variants && data.variants[0];
    if (!top && data.status !== "stopped") {  // over without anything: say so, never "done"
      searchOver(t("none_title"));
      setStatus(`${t("none_status")} ${data.elapsed_sec.toFixed(0)} s.`, true);
      showNoResult(data);
      return;
    }
    const short = top ? shortOf(data, top) : "";
    const result = top ? ` ${t("sim_done_best")} ${fieldsOf(top.area)}, ${short === "none" ? t("seal_none") : `${fmtNum(rateOf(data, top), 2)}/s${short ? ` (${fill(t("best_slow"), {g: fmtNum(goalOf(data, top), 2)})})` : ""}`}.` : "";
    const blocks = data.book ? ` ${fill(t("bk_done"), {n: data.book.length})}` : "";
    if (data.status === "stopped") tabTitle(); else searchOver(`${t("title_ready")}${blocks ? `:${blocks}` : top ? `: ${fieldsOf(top.area)}` : ""}`);
    setStatus(`${t(data.status === "stopped" ? "sim_done_stop" : "sim_done_conv")} ${data.elapsed_sec.toFixed(0)} s.${blocks || result}`);
  } catch (err) {
    console.error(err);
    if (!activeSimId) { setStatus(String(err), true); return; }
    // The computer may have just woken up or be busy; the search itself goes on in the app
    if (++pollFailures < 30) { setStatus(t("reconnecting")); setTimeout(pollSimulation, 1000); return; }
    endSearch();
    setStatus(t("lost"), true);
  }
}

// What a block of a book takes and gives, with the blocks it is joined to
function blockLines(b) {
  const box = document.createElement("div"), takes = document.createElement("small"), gives = document.createElement("small");
  box.className = "block-io";
  const list = (row, label, items, where) => {
    row.append(`${t(label)} `);
    items.forEach((x, i) => {
      if (i) row.append(", ");
      const rate = x.need ?? (x.name === b.item ? b.total : x.per_copy * b.copies);
      row.append(makeIcon(x.name), ` ${fmtNum(rate, 1)}/s ${where(x)}`);
    });
  };
  list(takes, "bk_in", b.needs, x => x.from ? fill(t("bk_from"), {n: x.from}) : t("bk_out"));
  list(gives, "bk_gives", b.gives, x => x.to.length ? fill(t("bk_to"), {n: x.to.join(", ")}) : b.last && x.name === b.item ? t("bk_goal") : t("bk_away"));
  box.append(takes, gives);
  return box;
}
// What the results below were made for. The settings at the top may already be different
// How many pieces fit side by side, and which belt is full first
function repeatNote(r) {
  const p = document.createElement("small"), [item, share] = Object.entries(r.shares).sort((a, b) => b[1] - a[1])[0] || [];
  const byBelt = share && Math.floor(1 / share + .01) <= r.most;
  p.className = "repeat-note";
  p.textContent = `${t("rep_fits")} ${r.most} ${t("rep_pieces")} ${t("rep_limit")}: ${byBelt ? `${item.replace(/-/g, " ")} (${fmtNum(share * 100, 1)}% ${t("rep_belt")})` : t("rep_pipe")}.`;
  return p;
}
// A book of blocks: how to use it, and the whole book with its instructions in one copy
function bookNote(sim) {
  if (!sim.book) return [];
  const how = document.createElement("p"), copy = document.createElement("button");
  how.className = "book-how"; how.textContent = fill(t("bk_how"), {n: sim.book.length});
  copy.type = "button"; copy.className = "btn soft"; copy.textContent = t("bk_copy");
  copy.onclick = () => copyText(copy, bookString, noteCopy);
  return [how, copy];
}
function renderResultHead() {
  const box = el("resultHead"), sim = shownSim();
  const shown = !!(sim && sim.target_recipe && sim.variants && sim.variants.length);
  box.classList.toggle("hidden", !shown);
  if (!shown) return;
  const rec = catalog && catalog.recipes.find(r => r.name === sim.target_recipe);
  const name = document.createElement("b"); name.textContent = rec ? recName(rec) : sim.target_recipe;
  const goal = document.createElement("small"); goal.textContent = `${t("result_goal")} ${fmtNum(sim.target_items_per_sec, 2)}/s`;
  box.replaceChildren(makeIcon(sim.target_recipe, "ico-md"), name, goal);
  if (openedSave) {
    const what = document.createElement("small"), back = document.createElement("button");
    name.textContent = openedSave.save.name;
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
  if (sim.target_recipe !== selectedRecipe || Math.abs(now - sim.target_items_per_sec) > 1e-6) {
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
  el("noResult").classList.add("hidden");
  document.body.classList.remove("bare");  // results will come here
  const rec = catalog && catalog.recipes.find(r => r.name === selectedRecipe);
  el("workingWhat").textContent = `${rec ? recName(rec) : selectedRecipe}, ${fmtNum(rateNow, 2)}/s`;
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
    const rate = short === "none" ? t("seal_none") : real != null ? `${t(short ? "seal_slow" : "proven")} ${fmtNum(real, 2)}/s` : worked != null ? `${t(short ? "seal_sim_slow" : "seal_sim")} ${fmtNum(worked, 2)}/s` : t(bySim() ? "not_checked" : "unmeasured");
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
    const short = shortOf(rd, v), m = measured(rd, v);
    const sub = document.createElement("small"); sub.textContent = `${v.tile_width}×${v.tile_height}, ${short ? ofGoal(rd, v) : `${fmtNum(rateOf(rd, v), 2)}/s`}`;
    const block = (rd.book || []).find(b => b.variant_id === v.variant_id);
    if (block) {  // a block of a book: its number, product and copies come first
      head.replaceChildren(`${block.number}. `, makeIcon(block.item), ` ${itemName(block.item)}`);
      sub.textContent = `${block.copies > 1 ? `${block.copies}× ` : ""}${v.tile_width}×${v.tile_height}, ${fmtNum(m ? m.rate * block.copies : block.total, 2)}/s ${t("bk_total")}`;
    }
    c.append(head, sub);
    if (block) c.append(blockLines(block));
    if (v.algorithm) c.append(algoLabel(v.algorithm));
    const real = oById[v.variant_id] ? oById[v.variant_id].real_items_per_sec : v.real_items_per_sec;
    // What the real game measured stands out; a rate the program only worked out does not look the same
    const seal = document.createElement("span"), worked = real == null ? v.simulated_items_per_sec : null;
    const each = block && block.copies > 1 ? ` ${t("bk_each")}` : "";
    if (!works(v)) { seal.className = "seal bad"; seal.textContent = t(short === "none" ? "seal_none" : "broken"); }
    else if (real != null) {
      seal.className = short ? "seal slow" : "seal ok";
      seal.textContent = `${t(short ? "seal_slow" : "seal_ok")} ${fmtNum(real, 2)}/s${each}`; seal.title = t("seal_ok_d");
    }
    else if (worked != null) {
      seal.className = short ? "seal slow" : "seal sim";
      seal.textContent = `${t(short ? "seal_sim_slow" : "seal_sim")} ${fmtNum(worked, 2)}/s${each}`; seal.title = t("seal_sim_d");
    }
    else if (rd.checker === "simulator" && rd.status !== "running" && rd.status !== "verifying") {
      seal.className = "seal guess"; seal.textContent = `${t("seal_unchecked")} ${fmtNum(v.items_per_sec, 2)}/s`; seal.title = t("seal_unchecked_d");
    }
    else { seal.className = "seal guess"; seal.textContent = `${t("seal_guess")} ${fmtNum(v.items_per_sec, 2)}/s`; seal.title = t("unmeasured"); }
    c.append(seal);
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
  av.made = made ? {rate: made.rate, item: product, short} : null;
  if (notedFor !== `${av.variant_id} ${short}` && !(rd.book && rd.variants.some(x => `${x.variant_id} ${shortOf(rd, x)}` === notedFor))) showNote("copyNote", []);
  showNote("aquiloNote", onAquilo(av) ? [t("aquilo_cold")] : []);
  renderMadeBy(av);
  renderGraph(av);
  el("kpiDim").textContent = `${av.tile_width}×${av.tile_height}`;
  el("kpiRate").textContent = short === "none" ? t("seal_none") : short ? ofGoal(rd, av) : `${fmtNum(rateOf(rd, av), 2)}/s`;
  el("kpiRate").className = {slow: "warn", none: "bad"}[short] || "";
  el("kpiPower").textContent = `${av.power_mw.toFixed(2)} MW`;
  el("kpiBelt").textContent = `${av.max_belt_load_pct.toFixed(0)}%`;
  el("kpiDens").textContent = `${(av.packing_density * 100).toFixed(1)}%`;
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
  if (short) {
    const box = document.createElement("div"); box.className = "diag-box short";
    box.textContent = fill(t("short_note"), {r: fmtNum(made.rate, 2), g: fmtNum(goalOf(rd, av), 2)});
    diag.appendChild(box);
  }
  if (avOracle) {
    const ob = document.createElement("div");
    ob.className = "diag-box";
    const stTxt = Object.entries(avOracle.status_breakdown || {}).map(([k, val]) => `${statusName(k)}: ${val}`).join(", ");
    ob.textContent = `${t("oracle_verified")} (${rd.oracle_report.elapsed_sec}s): ${t("or_line").replace("{real}", avOracle.real_items_per_sec.toFixed(2)).replace("{est}", avOracle.estimated_items_per_sec.toFixed(2)).replace("{pct}", avOracle.target_achievement_pct).replace("{work}", avOracle.working_pct).replace("{bad}", avOracle.failed_placements).replace("{status}", stTxt)}`;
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

  // Stages Table
  const tb = el("stagesTbody"); tb.textContent = "";
  // Only the product itself is measured: its row says so, the others stay the plan
  const lastItem = (rd.book || []).find(b => b.variant_id === av.variant_id)?.item || rd.target_recipe;
  el("stagesNote").classList.toggle("hidden", !made || !av.stages.some(s => s.recipe_name === lastItem));
  for (const s of av.stages) {
    const tr = document.createElement("tr");
    const cells = [
      {t: `#${s.stage_index}`},
      {t: s.recipe_name, icon: s.recipe_name},
      {t: s.machine_name, icon: s.machine_name},
      {t: s.required_per_sec.toFixed(2)},
      made && s.recipe_name === lastItem ? {t: made.rate.toFixed(2), cls: {slow: "warn", none: "bad"}[short] || "measured"} : {t: s.actual_per_sec.toFixed(2)},
      {t: `${s.machine_count} (${s.parallel_rows}×)`},
      {t: `${s.max_belt_load_pct.toFixed(0)}%${s.dual_lane_output ? " ⇄" : ""}`},
      {t: `${s.inserter_out_count}× ${s.inserter_status}`},
      {t: s.power_mw ? `${s.power_mw.toFixed(1)} MW` : "—"},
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
  const rawS = Object.entries(av.raw_inputs_per_sec || {}).map(([k, v]) => `${k}: ${v}/s`).join(" | ");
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
    area: v => `${v.toFixed(0)}`, aspect: v => `${v.toFixed(2)}:1`, transport: v => `${v.toFixed(0)}`,
    power: v => `${v.toFixed(1)} MW`, shortfall: v => `${(v * 100).toFixed(1)}%`, belts: v => `${v.toFixed(0)}`,
  };
  const tbl = document.createElement("table"); tbl.className = "score-tbl";
  const addRow = (cells, tag, cls) => {
    const tr = document.createElement("tr"); if (cls) tr.className = cls;
    for (const c of cells) { const td = document.createElement(tag); td.textContent = c; tr.appendChild(td); }
    tbl.appendChild(tr);
  };
  addRow([t("sc_title"), t("sc_measured"), t("sc_tiles")], "th");
  for (const x of b.terms) addRow([t("sc_" + x.key), measured[x.key](x.value), x.tiles.toFixed(1)], "td");
  addRow([t("sc_total"), "", b.total_tiles.toFixed(1)], "td", "total");
  addRow([t(b.rate_exponent === 2 ? "sc_score2" : "sc_score"), `${b.counted_per_sec.toFixed(2)} /s`, b.score.toFixed(2)], "td", "total");
  const note = document.createElement("div"); note.className = "score-note";
  note.textContent = `${t(b.capped ? "sc_capped" : "sc_uncapped")} ${b.counted_per_sec.toFixed(2)} /s (${t("sc_target")} ${b.target_per_sec.toFixed(2)} /s).`;
  box.appendChild(tbl); box.appendChild(note);
}

async function verifyInFactorioOracle() {
  if (!currentSim || !currentSim.sim_id) return;
  const btn = el("btnVerifyOracle");
  btn.disabled = true;
  btn.textContent = t("verifying_oracle");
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
  const side = sideRoom(b.width), s = Math.min(1.6, Math.max(0.01, Math.min((b.width - side * 2) / Math.max(1, w), (high - 48) / Math.max(1, h))));  // the badges with amounts stand beside the layout
  const x = (b.width - w * s) / 2, y = (high - h * s) / 2;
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
async function init() {
  catalog = await (await fetch("/api/catalog")).json();
  // The player's game, said once at the start: what will not work without Factorio 2.1 with Space Age
  renderGameWarn();
  el("chkAutoOracle").closest("label").classList.toggle("hidden", noGame());  // nothing to measure in
  if ((catalog.game_check || {}).problem) el("gameWarn").hidden = false;
  if (catalog.version) {
    el("appVersion").textContent = catalog.version;
    tabTitle();
  }
  maxCpu = catalog.cpu_count || 8;
  // 1.1 in the browser knew of one thread only and saved that "1": once, it is not taken for a choice
  if (window.BP_WEB && maxCpu > 1) {
    try {
      if (PREFS.workers === 1 && !localStorage.getItem("bp_studio_all_threads")) PREFS.workers = 0;
      localStorage.setItem("bp_studio_all_threads", "1");
    } catch { /* private window */ }
  }
  el("rngWorkers").max = String(maxCpu); setPower(PREFS.workers > 0 ? Math.min(1, PREFS.workers / maxCpu) : 0.5);

  if (el("chkRemember").checked) {
    if (catalog.recipes.some(r => r.name === PREFS.product && !r.problem)) selectedRecipe = PREFS.product;
    if (PREFS.rate > 0) rateNow = clampRate(PREFS.rate);
  }
  renderCatPills(); renderRecipeGrid();
  const defRec = catalog.recipes.find(r => r.name === selectedRecipe);
  if (defRec) setTargetBadge(defRec.name, recName(defRec));

  fillSelect(el("selPlanetPreset"), catalog.planet_presets, "nauvis_main_bus", dict("presets"));
  fillLists();
  useGear(Array.isArray(PREFS.gear) ? PREFS.gear : GEAR.map((id, i) => (PREFS.gear || {})[id] ?? el(id).value));
  pick("selTile", PREFS.tile);
  (PREFS.speed || []).forEach(n => speedSet.add(n));
  setRate(rateNow);

  if (el("chkRemember").checked) pick("selPlanetPreset", PREFS.planet);
  await refreshSupplyPreview(true);
  if (el("chkRemember").checked && PREFS.product === selectedRecipe) {
    for (const id of SOURCES) pick(id, (PREFS.sources || {})[id]);
    (PREFS.outside || []).forEach(n => externalItemsSet.add(n));
    await refreshSupplyPreview(false);
  }
  setLang(currentLang);
  loadSaves();
  await pollIdleTelemetry();
  setInterval(pollIdleTelemetry, 1400);
  appliedWhole.clear();  // loading the kept gear is not applying a set
  prefsReady = true;
  keepPrefs();
}

// ---- Settings: everything the reader chose, kept by the app in one file ----
const SOURCES = ["selIron", "selCopper", "selWater", "selOil", "selPlastic"];
// name in the file -> field of the page
const FIELDS = {
  modules: "selModules", panels: "chkSignposts", weaving: "chkWeaving", long_shapes: "chkLong", auto_test: "chkAutoOracle", auto_save: "chkAutoSave", patience: "selPatience", limit: "selLimit", book: "chkBook",
  sound: "chkSound", notify: "chkNotify", tab_title: "chkTitle", ask_leave: "chkLeave", motion: "selMotion", wheel: "rngWheel", wheel_flip: "chkWheelFlip", auto_fit: "chkAutoFit", saves_sort: "selSaveSort", only_unlocked: "chkUnlocked", remember: "chkRemember",
};
const valueOf = id => el(id).type === "checkbox" ? el(id).checked : el(id).value;
function pick(id, value) {
  const n = el(id);
  if (n.type === "checkbox") { if (typeof value === "boolean") n.checked = value; }
  else if (n.tagName === "SELECT" ? [...n.options].some(o => o.value === String(value)) : value !== undefined && value !== null && value !== "") n.value = value;
}
for (const [key, id] of Object.entries(FIELDS)) pick(id, PREFS[key]);
showMotion();
el("selMotion").addEventListener("change", showMotion);
el("prefsFile").textContent = prefsHere.file;
// The welcome: once, at the first opening (kept in the settings and in this browser), and again from Options
// Icons that would not load: say once why the drawing has plain circles and what to check
let iconsTold = false;
function iconsMissing() {
  if (iconsTold || !el("dlgIcons")) return;
  if (document.querySelector("dialog:modal")) { setTimeout(iconsMissing, 1500); return; }  // not over another window
  iconsTold = true;
  el("dlgIcons").querySelector("a").hidden = !API;  // on the page of the app itself there is no helper to get
  openDlg("dlgIcons"); el("btnIconsOk").focus();
}
el("btnIconsOk").onclick = () => el("dlgIcons").close();
let welcomeReplaces = false;
// With the question shown the four answers are the way on and the plain button says "skip"; Enter alone chooses nothing
function openWelcome(ask = false, replaces = false) {
  welcomeReplaces = replaces;
  el("wlHave").hidden = !ask; el("wlReplaces").hidden = !replaces;
  const go = el("btnWelcomeGo");
  go.classList.toggle("primary", !ask);
  go.dataset.i18n = ask ? "wl_skip" : "wl_go"; go.textContent = t(go.dataset.i18n);
  openDlg("dlgWelcome");
  (ask ? el("wlHave") : go).focus({preventScroll: true});  // a phone keeps the question in sight
}
for (const b of el("wlHave").querySelectorAll("[data-have]")) b.onclick = () => chooseHave(b.dataset.have);
el("btnHave").onclick = () => { el("dlgInputs").close(); dropUndo(); openWelcome(true, true); };
el("btnWelcomeGo").onclick = () => el("dlgWelcome").close();
el("dlgWelcome").addEventListener("close", () => {
  PREFS.welcome = 1; try { localStorage.setItem("bp_studio_welcome", "1"); } catch { /* private window */ }
  keepSoon();
});
el("btnAbout").onclick = () => { el("dlgOptions").close(); openWelcome(); };
// asked only of somebody new: whoever has settings keeps them
if (!PREFS.welcome && !localStorage.getItem("bp_studio_welcome")) { PREFS.ask = somebodyToAsk(PREFS) ? 1 : 0; setTimeout(() => openWelcome(!!PREFS.ask), 350); }
const prefsNow = () => ({
  lang: currentLang, product: selectedRecipe, rate: Math.round(rateNow * 1e6) / 1e6, unit: rateUnit,
  planet: el("selPlanetPreset").value, sources: Object.fromEntries(SOURCES.map(id => [id, valueOf(id)])), outside: [...externalItemsSet],
  gear: Object.fromEntries(GEAR.map(id => [id, el(id).value])), gear_sets: ownSets, game: fromGame, speed: [...speedSet], tile: el("selTile").value,
  workers: parseInt(el("rngWorkers").value, 10), ...Object.fromEntries(Object.entries(FIELDS).map(([key, id]) => [key, valueOf(id)])),
  look: Object.fromEntries(LOOK.map(id => [id, valueOf(id)])),
  mall: typeof mallPrefs === "function" ? mallPrefs() : PREFS.mall,
  save_blocks: savedBlocks,
  welcome: PREFS.welcome || undefined, ask: PREFS.welcome ? undefined : PREFS.ask,
  have: PREFS.have, have_rate: PREFS.have_rate, panels_taken: panelsTaken || undefined,
});
// ---- a save that failed ----
// Said where the reader looks (also over an open window) until they close it or that kind of saving works again
let saveWarnShut = "";
function notSaved(key) {
  if (saveWarnShut === key) return;
  const box = el("saveWarn"), over = document.querySelector("dialog:modal") || document.body;
  box.dataset.why = key;
  box.firstElementChild.textContent = t(key);
  if (box.parentElement !== over) { over.append(box); void box.offsetWidth; }  // laid out once, so that it glides in
  box.classList.add("open");
}
function savedAgain(key) {
  if (saveWarnShut === key) saveWarnShut = "";
  if (el("saveWarn").dataset.why === key) el("saveWarn").classList.remove("open");
}
function closeSaveWarn() { saveWarnShut = el("saveWarn").dataset.why; el("saveWarn").classList.remove("open"); }
document.addEventListener("close", e => { if (e.target === el("saveWarn").parentElement) document.body.append(el("saveWarn")); }, true);
window.addEventListener?.("bp-not-kept", e => notSaved(e.detail || "nosave_work"));  // the browser version could not keep its files
// ---- end of a save that failed ----

// ---- settings of two tabs ----
// The settings are written whole, so a tab writes only what it changed itself since its last writing; the rest stays
// as another tab left it. These are merged name by name:
const BY_NAME = ["gear_sets", "look", "mall", "save_blocks", "gear", "sources"];
function mergePrefs(base, mine, theirs, byName = BY_NAME, inside = false) {
  const out = {};
  for (const k of new Set([...Object.keys(theirs), ...Object.keys(mine), ...Object.keys(base)])) {
    const changed = JSON.stringify(mine[k]) !== JSON.stringify(base[k]);
    // inside a list of names, a name the other tab no longer has was removed there
    const v = byName.includes(k) && k in theirs ? mergePrefs(base[k] || {}, mine[k] || {}, theirs[k] || {}, [], true)
      : changed || !(inside || k in theirs) ? mine[k] : theirs[k];
    if (v !== undefined) out[k] = v;
  }
  return out;
}
// A set applied in one tab replaces all its fields, also those it did not change there
function mergeWhole(all, mine, whole) {
  for (const k of whole) all[k] = mine[k];
  return all;
}
// ---- end of settings of two tabs ----
const appliedWhole = new Set();  // "gear", "sources": set as one since the last writing
// What the tabs of this browser wrote last. Each tab starts it again from what it was opened with (the file)
const PREFS_SHARED = "bp_studio_prefs";
const sharedPrefs = text => { try { return JSON.parse(text ?? localStorage.getItem(PREFS_SHARED)) || null; } catch { return null; } };
const sharePrefs = all => { try { localStorage.setItem(PREFS_SHARED, JSON.stringify(all)); } catch { /* private window */ } };
sharePrefs(PREFS);
let prefsReady = false, prefsKept = "", prefsBase = null, prefsTimer = 0;
// What another tab saved under a name of its own shows here too
function takeShared(theirs, all) {
  if (theirs.gear_sets && JSON.stringify(all.gear_sets) !== JSON.stringify(ownSets)) {
    ownSets = {...all.gear_sets};
    glide(el("gearSets"), renderGearSets, n => n.textContent);
  }
  if (prefsBase && theirs.gear_sets) prefsBase.gear_sets = theirs.gear_sets;
  if (theirs.save_blocks) {
    savedBlocks = {...all.save_blocks};
    if (prefsBase) prefsBase.save_blocks = theirs.save_blocks;
  }
}
window.addEventListener("storage", e => {
  const theirs = e.key === PREFS_SHARED && prefsReady && prefsBase ? sharedPrefs(e.newValue) : null;
  if (theirs) takeShared(theirs, mergePrefs(prefsBase, prefsNow(), theirs));
});
function keepPrefs(last = false) {
  clearTimeout(prefsTimer);
  if (!prefsReady) return;
  const text = JSON.stringify(prefsNow());
  if (text === prefsKept && !appliedWhole.size) return;
  prefsKept = text;
  const mine = JSON.parse(text), theirs = sharedPrefs() || mine;
  const all = mergeWhole(mergePrefs(prefsBase || mine, mine, theirs), mine, appliedWhole);
  appliedWhole.clear();
  prefsBase = mine;
  takeShared(theirs, all);
  if (all.gear_sets) prefsBase.gear_sets = all.gear_sets;
  if (all.save_blocks) prefsBase.save_blocks = all.save_blocks;
  sharePrefs(all);
  fetch("/api/settings", {method: "PUT", headers: {"Content-Type": "application/json"}, body: JSON.stringify(all), keepalive: last})
    .then(r => { if (!r.ok) throw new Error(`HTTP ${r.status}`); savedAgain("nosave_settings"); })
    .catch(() => { prefsKept = ""; notSaved("nosave_settings"); });
}
const keepSoon = () => { clearTimeout(prefsTimer); prefsTimer = setTimeout(keepPrefs, 500); };
for (const kind of ["change", "input", "click", "submit", "keyup"]) document.addEventListener(kind, keepSoon);
window.addEventListener("pagehide", () => keepPrefs(true));
// A second click within four seconds is the confirmation
el("btnResetPrefs").onclick = async () => {
  const b = el("btnResetPrefs");
  if (!b.dataset.sure) {
    b.dataset.sure = "1"; b.textContent = t("op_reset_sure");
    setTimeout(() => { delete b.dataset.sure; b.textContent = t("op_reset"); }, 4000);
    return;
  }
  prefsReady = false;  // nothing is written any more
  const left = {lang: currentLang, gear_sets: ownSets};
  sharePrefs(left);
  const r = await fetch("/api/settings", {method: "PUT", headers: {"Content-Type": "application/json"}, body: JSON.stringify(left)});
  if (r.ok) { el("chkLeave").checked = false; location.reload(); }
  else { prefsReady = true; notSaved("nosave_settings"); }
};

// ---- The end of a search ----
const tabTitle = (text = "") => { document.title = `${text && el("chkTitle").checked ? `${text} | ` : ""}Blueprint Studio${catalog ? ` ${catalog.version}` : ""}`; };
function playEnd() {
  const a = new AudioContext(), g = a.createGain();
  g.connect(a.destination); g.gain.value = 0;
  [[660, 0], [880, .16]].forEach(([tone, at]) => {
    const o = a.createOscillator(); o.frequency.value = tone; o.connect(g); o.start(a.currentTime + at); o.stop(a.currentTime + at + .3);
    g.gain.setValueAtTime(.12, a.currentTime + at); g.gain.exponentialRampToValueAtTime(.001, a.currentTime + at + .28);
  });
  setTimeout(() => a.close(), 900);
}
// Big factories take minutes: show that the search lives. What it tries grows, the step counts its time, and when nothing
// changes for a minute the processor says whether it still works (Factorio testing a big factory changes nothing for minutes).
let liveSig = "", liveSince = 0;
function showLive(data, step) {
  const sig = [data.placement_evals, data.routing_evals, data.version, (data.history || []).length, step && step.name].join(), now = performance.now();
  if (sig !== liveSig) { liveSig = sig; liveSince = now; }
  const quiet = Math.round((now - liveSince) / 1000), tries = (data.placement_evals || 0) + (data.routing_evals || 0);
  const said = [];
  if (step) said.push(`${t(step.name === "test" ? simKey("r_test") : `r_${step.name}`)}: ${fmtNum(step.seconds, 0)} s`);
  if (tries) said.push(`${t("live_tries")} ${fmtCount(tries)}`);
  if ((data.history || []).some(p => p.area > 0) && data.stagnation_sec >= 5) said.push(fill(t("live_gain"), {n: Math.round(data.stagnation_sec)}));
  el("workingLive").textContent = said.join(", ");
  if (quiet < 60) { el("statusTxt").classList.remove("warn"); return; }
  const cpu = data.telemetry ? Math.round(data.telemetry.cpu_percent) : null;
  const key = step && step.name === "test" ? simKey("live_game") : cpu != null && cpu < 10 && quiet >= 120 ? "live_stuck" : "live_busy";
  setStatus(fill(t(key), {n: quiet, cpu: cpu ?? "?"}), false);
  el("statusTxt").classList.toggle("warn", key === "live_stuck");
}
// The search ended without a layout: what happened, what to try, and the log of the search for the curious
function showNoResult(data) {
  el("emptyHint").classList.add("hidden");
  const log = data.event_log || [], last = [...log].reverse().find(l => !/^\[\s*[\d.]+s\] Blueprint Studio/.test(l)) || "";
  el("noResultWhy").textContent = data.error ? `${t("search_failed")} ${searchError(data.error)}` : last ? `${t("none_last")} ${last.replace(/^\[[^\]]*\]\s*/, "")}` : "";
  el("noResultLog").textContent = log.join("\n");
  el("noResult").classList.remove("hidden");
}
function searchOver(text) {
  tabTitle(text);
  if (el("chkSound").checked) playEnd();
  if (el("chkNotify").checked && !document.hasFocus() && "Notification" in window && Notification.permission === "granted") {
    const n = new Notification("Blueprint Studio", {body: `${itemName(currentSim.target_recipe || selectedRecipe)}. ${text}`, icon: API + `/api/icon/${encodeURIComponent(currentSim.target_recipe || selectedRecipe)}`});
    n.onclick = () => { window.focus(); n.close(); };
  }
}
window.addEventListener("focus", () => { if (!activeSimId) tabTitle(); });
el("chkSound").addEventListener("change", () => { if (el("chkSound").checked) playEnd(); });
el("chkTitle").addEventListener("change", () => tabTitle());
el("chkNotify").addEventListener("change", async () => {
  if (!el("chkNotify").checked) return;
  const may = "Notification" in window ? await Notification.requestPermission() : "denied";
  if (may !== "granted") { el("chkNotify").checked = false; setStatus(t("op_notify_no"), true); keepSoon(); }
});
window.addEventListener("beforeunload", ev => { if (activeSimId && el("chkLeave").checked) ev.preventDefault(); });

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
el("numRate").onkeydown = e => {
  if (e.key === "Enter") { takeRate(); e.target.select(); }
  else if (e.key === "ArrowUp" || e.key === "ArrowDown") {
    e.preventDefault();
    const by = (BELT_RATES[unitNow()] ? .1 : unitNow() === "min" ? 10 : 1) * (e.shiftKey ? 5 : 1) * (e.key === "ArrowUp" ? 1 : -1);
    const next = rateNow / unitSize(unitNow()) + by;
    if (next > 0) setRate(next * unitSize(unitNow()));
  }
};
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
el("btnStop").onclick = async () => {
  if (!activeSimId) return;
  el("btnStop").disabled = true;
  el("btnStop").textContent = t("btn_stopping");
  await fetch(`/api/sim/${activeSimId}/stop`, {method: "POST"});
};
// The look of the drawing is the reader's choice and is remembered
const LOOK = ["ovPower", "ovBeacon", "lkArrows", "lkInserters", "lkFluids", "lkAmounts", "lkModules", "lkRequesters", "lkStyle", "lkSize"];
const savedLook = PREFS.look || {};
for (const id of LOOK) {
  const n = el(id), key = n.type === "checkbox" ? "checked" : "value";
  if (id in savedLook) n[key] = savedLook[id];
  n.oninput = scheduleCanvasDraw;
}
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
el("btnCopyBp").onclick = e => { if (activeLayout()) copyText(e.target, shownString, noteCopy); };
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
  if (el("unitMenu").classList.contains("open")) { showUnitMenu(false); el("btnUnit").focus(); }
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
  const k = Math.max(1, Math.max(cols, rows) * px / 1100), foot = 108;
  const W = Math.max(760, cols * px / k + 280), H = rows * px / k + 48 + foot, left = (W - cols * px / k) / 2;
  const c = document.createElement("canvas"), ctx = c.getContext("2d");
  c.width = Math.round(W * k); c.height = Math.round(H * k);
  ctx.scale(k, k);
  ctx.fillStyle = "#161d27"; ctx.fillRect(0, 0, W, H);
  ctx.save(); ctx.translate(left, 24); ctx.scale(px / k / BP_CELL, px / k / BP_CELL); ctx.imageSmoothingQuality = "high";
  drawWorld(ctx, px / BP_CELL, 0, cols, 0, rows);
  ctx.restore();
  drawPorts(ctx, left, 24, px / k, W, H - foot, true);
  const y = H - foot, real = (sim.oracle_report && (sim.oracle_report.results || []).find(r => r.variant_id === v.variant_id) || v).real_items_per_sec;
  ctx.fillStyle = "#1e2733"; ctx.fillRect(0, y, W, foot); ctx.fillStyle = "#344255"; ctx.fillRect(0, y, W, 1);
  const icon = getCachedIcon(sim.target_recipe);
  if (icon) ctx.drawImage(icon, 24, y + 26, 56, 56);
  ctx.textBaseline = "alphabetic"; ctx.textAlign = "left";
  ctx.fillStyle = "#e6ebf2"; ctx.font = '600 24px "Segoe UI", system-ui, sans-serif';
  ctx.fillText(`${rec ? recName(rec) : sim.target_recipe}, ${fmtNum(sim.target_items_per_sec, 2)}/s`, 98, y + 46);
  ctx.font = '17px "Segoe UI", system-ui, sans-serif'; ctx.fillStyle = "#a3b0c2";
  const facts = `${fieldsOf(v.area)}, ${v.tile_width}×${v.tile_height}, `;
  ctx.fillText(facts, 98, y + 76);
  const x = 98 + ctx.measureText(facts).width;
  const worked = real == null ? v.simulated_items_per_sec : null;
  const short = shortOf(sim, v);
  ctx.fillStyle = short ? "#f0b866" : real != null ? "#7fd19b" : worked != null ? "#9fd0ff" : "#a3b0c2";
  ctx.fillText(short === "none" ? t("seal_none") : short ? `${t(real != null ? "seal_slow" : "seal_sim_slow")} ${fmtNum(real ?? worked, 2)}/s` : real != null ? `${t("proven")} ${fmtNum(real, 2)}/s` : worked != null ? `${t("seal_sim")} ${fmtNum(worked, 2)}/s` : t(bySim() ? "not_checked" : "unmeasured"), x, y + 76);
  ctx.textAlign = "right"; ctx.fillStyle = "#7d8ca1"; ctx.font = '14px "Segoe UI", system-ui, sans-serif';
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
function renderSaves() {
  const q = el("txtSaveSearch").value.trim().toLowerCase(), trash = el("chkSaveTrash").checked;
  const order = {
    new: (a, b) => String(b.created).localeCompare(String(a.created)), area: (a, b) => (a.area || 0) - (b.area || 0),
    rate: (a, b) => (b.real || b.goal || 0) - (a.real || a.goal || 0), name: (a, b) => a.name.localeCompare(b.name),
  }[el("selSaveSort").value];
  const open = new Set([...el("saveList").querySelectorAll("details[open]")].map(d => d.dataset.id));
  const titleOf = s => recName(catalog && catalog.recipes.find(r => r.name === s.recipe)) || s.recipe;
  // Every word has to be somewhere: in the name, product, note or any tag
  const words = q.split(/\s+/).filter(Boolean), star = el("chkSaveStar").checked;
  const found = savedList.filter(s => {
    const text = [s.name, s.recipe, titleOf(s), s.note, ...tagsOf(s).map(([g, v]) => tagText(g, v))].join(" ").toLowerCase();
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
  const name = make("input", "save-name"); name.type = "text"; name.maxLength = 120; name.value = s.name; name.setAttribute("aria-label", t("sv_label")); name.disabled = trash;
  name.onchange = () => { if (name.value.trim()) change({name: name.value.trim()}).catch(() => {}); else name.value = s.name; };  // not kept: what was typed stays
  name.onkeydown = ev => { if (ev.key === "Enter") name.blur(); };
  const worked = s.real == null ? s.simulated : null;
  const got = s.real ?? worked, short = s.book || got == null || !s.goal ? "" : !(got > 0) ? "none" : simPasses(got, s.goal) ? "" : "slow";
  const facts = make("div", "facts"), real = make("span", short ? "slow" : s.real != null ? "proven" : worked != null ? "simulated" : "",
    short === "none" ? t("seal_none") : short ? `${t(s.real != null ? "seal_slow" : "seal_sim_slow")} ${fmtNum(got, 2)}/s` : s.real != null ? `${t("proven")} ${fmtNum(s.real, 2)}/s` : worked != null ? `${t("seal_sim")} ${fmtNum(worked, 2)}/s` : t("unmeasured"));
  facts.append(`${title}, ${fieldsOf(s.area || 0)} (${s.width}×${s.height}), `, real, `, ${String(s.created).slice(0, 16).replace("T", " ")}, ${t("sv_version")} ${s.version}`);
  const acts = make("div", "acts");
  if (trash) acts.append(button(t("sv_restore"), async () => { await savesCall(`/${encodeURIComponent(s.id)}/restore`, "POST"); await loadSaves(); }));
  else {
    const star = button(s.star ? "★" : "☆", async b => { await change({star: !s.star}); renderSaves(); }, "btn star");
    star.setAttribute("aria-pressed", !!s.star); star.title = t("sv_star"); star.setAttribute("aria-label", t("sv_star"));
    acts.append(star, button(t("sv_open"), () => openSave(s), "btn primary"));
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
  body.append(noteBox, tagBox, make("span", "count", t("sv_log")), make("pre", "log", s.log.join("\n")), foot);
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
  setTargetBadge(c.target_recipe, rec ? recName(rec) : c.target_recipe);
  const rate = c.target_items_per_sec;
  useGear([c.module_preset, c.machines.electronics, c.machines.metallurgy, c.machines.chemistry, c.machines.assembling, c.belt_tier, c.inserter_tier, c.pole_type, c.quality]);
  setRate(rate);
  speedSet.clear(); (c.speed_recipes || []).forEach(n => speedSet.add(n));
  if (has("selTile", c.tile_mode)) el("selTile").value = c.tile_mode;
  if (has("selModules", req.modules)) el("selModules").value = req.modules;
  const ores = c.supply.planet_preset === "nauvis_raw_ores";  // an older choice: the same as the main bus with ores as the source
  el("selPlanetPreset").value = ores ? "nauvis_main_bus" : c.supply.planet_preset;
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

function zoomCanvas(factor) {
  const r = el("bpCanvas").getBoundingClientRect();
  zoomAt(r.width / 2, r.height / 2, factor);
}

// The progress chart: wheel zooms, dragging moves it, the pointer shows what was true at that moment
el("dlgChart").addEventListener("close", () => { if (bpState) fitViewport(worldW, worldH, true); });
const gc = el("svgGeekChart");
gc.addEventListener("mousemove", ev => {
  if (!currentSim || !gc._vis || !gc._vis.length) return;
  const r = gc.getBoundingClientRect();
  const mx = ev.clientX - r.left;
  if (chartDragging && Math.abs(mx - chartDragX0) > 3) {
    const span = Math.max(0.5, gc._tEnd - gc._tStart);
    const fullMaxT = Math.max(0.5, gc._fullMaxT || gc._tEnd);
    const dt = -((mx - chartDragX0) / Math.max(1, gc._cw)) * span;
    const clampedEnd = Math.min(fullMaxT, Math.max(span, chartDragEnd0 + dt));
    chartPanEnd = clampedEnd >= fullMaxT - 0.05 ? null : clampedEnd;
    drawGeekChart(currentSim);
    return;
  }
  const tHover = gc._tStart + ((mx - gc._padL) / Math.max(1, gc._cw)) * (gc._tEnd - gc._tStart);
  chartHoverT = Math.max(0, tHover);
  drawGeekChart(currentSim);
});
gc.addEventListener("mouseleave", () => {
  chartDragging = false;
  chartHoverT = null;
  if (currentSim) drawGeekChart(currentSim);
});
// The same from the keyboard: arrows go to the next moment that has a layout, Enter shows it
gc.addEventListener("keydown", ev => {
  if (!currentSim || !currentSim.history) return;
  if (ev.key === "Enter" || ev.key === " ") { if (gc._at) { ev.preventDefault(); pickMoment(gc._at); } return; }
  const dir = {ArrowRight: 1, ArrowLeft: -1}[ev.key];
  if (!dir) return;
  ev.preventDefault();
  const moments = currentSim.history.filter(p => p.snap && p.area > 0 && p.t >= (gc._tStart ?? 0) && p.t <= (gc._tEnd ?? Infinity));
  const from = chartHoverT ?? (activeSnap ? activeSnap.t : dir > 0 ? -1 : Infinity);
  const next = dir > 0 ? moments.find(p => p.t > from + 1e-6) : moments.findLast(p => p.t < from - 1e-6);
  if (!next) return;
  chartHoverT = next.t;
  drawGeekChart(currentSim);
});
gc.addEventListener("blur", () => { chartHoverT = null; if (currentSim) drawGeekChart(currentSim); });
gc.addEventListener("click", ev => {
  if (gc._at && Math.abs(ev.clientX - gc.getBoundingClientRect().left - chartDragX0) < 4) pickMoment(gc._at);
});
gc.addEventListener("mousedown", ev => {
  if (!currentSim || !gc._vis) return;
  chartDragging = true;
  chartDragX0 = ev.clientX - gc.getBoundingClientRect().left;
  chartDragEnd0 = gc._tEnd;
});
window.addEventListener("mouseup", () => { chartDragging = false; });
gc.addEventListener("wheel", ev => {
  if (!currentSim || !currentSim.history || currentSim.history.length < 1) return;
  ev.preventDefault();
  const r = gc.getBoundingClientRect();
  const mx = ev.clientX - r.left;
  const fullMaxT = Math.max(0.5, gc._fullMaxT || currentSim.history[currentSim.history.length - 1].t);
  const curStart = gc._tStart ?? 0;
  const curEnd = gc._tEnd ?? fullMaxT;
  const curSpan = Math.max(0.5, curEnd - curStart);
  const minSpan = Math.min(fullMaxT, 0.5);
  const frac = Math.max(0, Math.min(1, (mx - (gc._padL || 48)) / Math.max(1, gc._cw || 300)));
  const tCursor = curStart + frac * curSpan;
  const nextSpan = ev.deltaY < 0
    ? Math.max(minSpan, curSpan * 0.78)
    : Math.min(fullMaxT, curSpan * 1.28);
  if (nextSpan >= fullMaxT * 0.97) {
    chartWinSec = 0;
    chartPanEnd = null;
  } else {
    let newStart = tCursor - frac * nextSpan;
    let newEnd = newStart + nextSpan;
    if (newStart < 0) { newStart = 0; newEnd = nextSpan; }
    if (newEnd > fullMaxT) { newEnd = fullMaxT; newStart = Math.max(0, fullMaxT - nextSpan); }
    chartWinSec = newEnd - newStart;
    chartPanEnd = newEnd >= fullMaxT - 0.05 ? null : newEnd;
  }
  drawGeekChart(currentSim);
}, {passive: false});

const vp = el("bpCanvas");
vp.addEventListener("wheel", ev => {
  ev.preventDefault();
  const f = Math.pow(1.15, (ev.deltaY < 0 === !el("chkWheelFlip").checked ? 1 : -1) * el("rngWheel").value), r = vp.getBoundingClientRect();
  zoomAt(ev.clientX - r.left, ev.clientY - r.top, f);
}, {passive: false});
vp.addEventListener("mousedown", ev => { stopGlide(); isPanning = true; sx0 = ev.clientX - panX; sy0 = ev.clientY - panY; press = [ev.clientX, ev.clientY]; });
// A click without moving picks a belt; a second one, or one next to it, lets it go
let press = null;
vp.addEventListener("click", ev => {
  if (!bpState || !press || Math.hypot(ev.clientX - press[0], ev.clientY - press[1]) > 4) return;
  const r = vp.getBoundingClientRect(), size = BP_CELL * scale;
  const net = beltAt(Math.floor((ev.clientX - r.left - panX) / size), Math.floor((ev.clientY - r.top - panY) / size));
  bpState.picked = net === bpState.picked ? null : net;
  scheduleCanvasDraw();
});
window.addEventListener("mousemove", ev => {
  if (isPanning) { panX = ev.clientX - sx0; panY = ev.clientY - sy0; keepInView(); return; }
  if (!bpState) return;
  const r = vp.getBoundingClientRect();
  if (ev.target !== vp || ev.clientX < r.left || ev.clientX > r.right || ev.clientY < r.top || ev.clientY > r.bottom) {
    el("tooltip").style.display = "none";
    return;
  }
  const tx = Math.floor((ev.clientX - r.left - panX) / (BP_CELL * scale));
  const ty = Math.floor((ev.clientY - r.top - panY) / (BP_CELL * scale));
  const ent = bpState.entityGrid.get(`${tx},${ty}`);
  const tip = el("tooltip");
  if (ent) {
    const mods = Object.entries(ent.modules || {}).map(([m, c]) => `${c}× ${moduleName(m)}`).join(", ");
    tip.textContent = `${entName(ent.name)}${ent.quality ? ` [${listName(ent.quality)}]` : ""} (${ent.x}, ${ent.y})`
      + (ent.icon_name ? `\n${t("tip_icon")}: ${itemName(ent.icon_name)}` : "")
      + (ent.text ? `\n${ent.text}` : "")
      + (ent.recipe ? `\n${t("tip_recipe")}: ${itemName(ent.recipe)}` : "")
      + (mods ? `\n${t("tip_modules")}: ${mods}` : "");
    tip.style.display = "block";
    tip.style.left = (ev.clientX + 12) + "px";
    tip.style.top = (ev.clientY + 12) + "px";
  } else {
    tip.style.display = "none";
  }
});
vp.addEventListener("mouseleave", () => { el("tooltip").style.display = "none"; });
window.addEventListener("mouseup", () => { isPanning = false; });
// Fingers send no mouse moves: one finger moves the drawing, two fingers also zoom it
const fingers = new Map();
const between = () => {
  const [a, b = a] = [...fingers.values()];
  return {x: (a[0] + b[0]) / 2, y: (a[1] + b[1]) / 2, d: Math.hypot(a[0] - b[0], a[1] - b[1])};
};
vp.addEventListener("pointerdown", ev => {
  if (ev.pointerType !== "touch") return;
  stopGlide();
  fingers.set(ev.pointerId, [ev.clientX, ev.clientY]);
});
vp.addEventListener("pointermove", ev => {
  if (!fingers.has(ev.pointerId)) return;
  const was = between();
  fingers.set(ev.pointerId, [ev.clientX, ev.clientY]);
  const is = between(), r = vp.getBoundingClientRect();
  if (was.d && is.d) {
    const next = Math.max(Math.min(r.width / worldW, r.height / worldH) * .6, Math.min(4, scale * is.d / was.d)), real = next / scale;
    panX = was.x - r.left - (was.x - r.left - panX) * real;
    panY = was.y - r.top - (was.y - r.top - panY) * real;
    scale = next;
  }
  panX += is.x - was.x; panY += is.y - was.y;
  el("tooltip").style.display = "none";
  keepInView();
});
for (const kind of ["pointerup", "pointercancel"]) vp.addEventListener(kind, ev => fingers.delete(ev.pointerId));

const ready = init();
