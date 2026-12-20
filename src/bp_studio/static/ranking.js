// Ranking: our program against blueprints made by people, and each version against the one before.
// Loaded after the main script of index.html, so it uses its helpers (el, t, I18N, fmtNum, glide, move, tell, applySettings).
"use strict";


let rank = null, rankOpen = "", rankTimer = null;
const RK_KIND = {machine: "#3d5f86", beacon: "#5d4a86", belt: "#8a7a3a", inserter: "#4f7a5a", pole: "#6b5a44", pipe: "#3f7480", other: "#4a5566"};

function rkName(name) {
  const r = catalog && catalog.recipes.find(x => x.name === name);
  return r ? recName(r) : name.replace(/-/g, " ");
}
function rkIcon(name, cls = "ico-md") {
  const img = document.createElement("img");
  img.className = cls; img.alt = ""; img.loading = "lazy";
  img.src = API + `/api/icon/${encodeURIComponent(name)}`;
  img.onerror = () => img.remove();
  return img;
}
function rkEl(tag, cls, text) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text != null) n.textContent = text;
  return n;
}
const rkDensity = (rate, area) => area ? rate / area * 100 : 0;
function rkLatest() { return rank && rank.versions.length ? rank.versions[rank.versions.length - 1] : null; }
function rkBest(product) {
  const mine = rank.people.filter(p => p.product === product && (p.measured || {}).rate > 0);
  return mine.sort((a, b) => rkDensity(b.measured.rate, b.measured.area) - rkDensity(a.measured.rate, a.measured.area))[0] || null;
}
// Ours against the person it was given the same task as: area in percent, when our layout reached the rate
function rkShare(c, person) {
  if (!c || !person || !c.area || !c.reached) return null;
  return c.area / person.measured.area * 100;
}

async function openRanking() {
  openDlg("dlgRanking");
  await loadRanking();
}
async function loadRanking() {
  try {
    const r = await fetch("/api/ranking");
    rank = await r.json();
  } catch (err) { console.error(err); return; }
  renderRanking();
  clearTimeout(rankTimer);
  if (rank.run && rank.run.running && el("dlgRanking").open) rankTimer = setTimeout(loadRanking, 4000);
}
function rkTab(name, btn) {
  for (const id of ["rkTable", "rkProgress"]) el(id).classList.toggle("hidden", id !== name);
  for (const b of el("rkTabs").children) b.classList.toggle("active", b === btn);
  move(el(name), [{opacity: 0, transform: "translateY(6px)"}, {opacity: 1, transform: "none"}], 220);
  if (name === "rkProgress") renderProgress(true);
}

function renderRanking() {
  if (!rank) return;
  const latest = rkLatest();
  const cases = latest ? Object.fromEntries(latest.cases.map(c => [c.product, c])) : {};
  const shares = rank.products.map(p => rkShare(cases[p], rkBest(p))).filter(x => x != null);
  const tried = rank.products.filter(p => cases[p] && rkBest(p)).length;  // a case without a layout is lost
  const wins = shares.filter(x => x < 100).length;
  const mid = shares.length ? shares.slice().sort((a, b) => a - b)[Math.floor(shares.length / 2)] : null;
  const kpi = (label, value) => { const d = rkEl("div"); d.append(rkEl("span", "", t(label)), rkEl("b", "", value)); return d; };
  el("rkKpis").replaceChildren(
    kpi("rk_wins", tried ? `${wins} / ${tried}` : "—"),
    kpi("rk_mid", mid == null ? "—" : `${fmtNum(mid)}%`),
    kpi("rk_version", latest ? latest.version : rank.current),
    kpi("rk_cases", `${Object.keys(cases).length} / ${rank.products.length}`),
  );
  const run = rank.run || {};
  rkButton(run);
  el("rkRunState").textContent = run.running ? `${t("rk_running")}: ${rkName(run.product)} • ${t("rk_left")} ${run.left.length}` : (run.error ? (/stopped by another search/.test(run.error) ? fill(t("rk_cut"), {p: rkName(run.error.split(":")[0])}) : run.error) : (rkWasStopped ? t("rk_stopped") : ""));
  el("rkEmpty").classList.toggle("hidden", rank.people.length > 0);
  glide(el("rkRows"), () => el("rkRows").replaceChildren(...rank.products.map(p => rkRow(p, cases[p]))));
}

function rkRow(product, c) {
  const person = rkBest(product), share = rkShare(c, person);
  const row = rkEl("div", "rk-row" + (rankOpen === product ? " open" : ""));
  row.dataset.key = product;
  const head = rkEl("button", "rk-head"); head.type = "button";
  head.onclick = () => { rankOpen = rankOpen === product ? "" : product; renderRanking(); };
  const name = rkEl("span", "rk-prod"); name.append(rkIcon(product), rkEl("span", "", rkName(product)));
  const who = rkEl("span", "rk-cell");
  if (person) {
    who.append(rkEl("b", "", `${fmtNum(person.measured.area)} ${t("rk_tiles")}`),
      rkEl("small", "", `${person.author || "?"} • ${fmtNum(person.measured.rate, 2)}${t("rk_per_s")} • ${t("rk_" + person.category)}`));
  } else who.append(rkEl("small", "", t("rk_none")));
  const us = rkEl("span", "rk-cell");
  if (c && c.area) {
    us.append(rkEl("b", c.reached ? "" : "warm", `${fmtNum(c.area)} ${t("rk_tiles")}`),
      rkEl("small", c.reached ? "" : "warm", `${fmtNum(c.real || 0, 2)}${t("rk_per_s")} • ${t(c.reached ? "rk_reached" : "rk_not_reached")}`));
  } else if (c) {
    const fail = rkEl("small", "warm", t("rk_failed"));
    fail.title = (c.log || []).slice(-2).join("\n");
    us.append(rkEl("b", "warm", "—"), fail);
  } else us.append(rkEl("small", "", t("rk_none")));
  const diff = rkEl("span", "rk-diff");
  if (share != null) {
    const bar = rkEl("span", "rk-bar"), fill = rkEl("i");
    fill.style.width = `${Math.min(100, share / 2)}%`;
    fill.className = share < 100 ? "win" : "lose";
    bar.append(fill, rkEl("u"));
    const pct = Math.round(share - 100);
    diff.append(bar, rkEl("b", share < 100 ? "win" : "lose", `${pct > 0 ? "+" : ""}${pct}%`));
  }
  head.append(name, who, us, diff);
  row.append(head);
  if (rankOpen === product) row.append(rkDetail(product, c, person));
  return row;
}

function rkMenu(items) {
  const wrap = rkEl("div", "split rk-menu-wrap");
  const btn = rkEl("button", "btn soft", t("rk_more")); btn.type = "button";
  const menu = rkEl("div", "menu"); menu.setAttribute("role", "menu");
  btn.onclick = ev => {
    ev.stopPropagation();
    // opens towards the side with more room, so it never goes past the edge of the window
    const box = btn.closest("dialog").getBoundingClientRect(), at = btn.getBoundingClientRect();
    menu.classList.toggle("to-left", at.left + at.width / 2 > box.left + box.width / 2);
    menu.classList.toggle("open");
  };
  for (const [label, desc, fn] of items) {
    const b = rkEl("button"); b.type = "button"; b.setAttribute("role", "menuitem");
    b.append(rkEl("span", "", t(label)), rkEl("small", "", desc ? t(desc) : ""));
    b.onclick = ev => { ev.stopPropagation(); menu.classList.remove("open"); fn(btn); };
    menu.append(b);
  }
  wrap.append(btn, menu);
  return wrap;
}
document.addEventListener("click", () => document.querySelectorAll(".rk-menu-wrap .menu.open").forEach(m => m.classList.remove("open")));

function rkDetail(product, c, person) {
  const box = rkEl("div", "rk-detail");
  const pair = rkEl("div", "rk-pair");
  const sides = [];
  // People's blueprints stay on Factorio Prints in the public copy: their side is drawn only when it is here
  if (person && person.bp) sides.push({title: `${person.author || "?"}: ${person.title}`, area: person.measured.area, q: `person=${encodeURIComponent(person.id)}`});
  if (c && c.bp) sides.push({title: `${t("rk_ours")} ${rkLatest().version}`, area: c.area, q: `version=${encodeURIComponent(rkLatest().version)}&product=${encodeURIComponent(product)}`});
  const canvases = sides.map(s => {
    const fig = rkEl("figure", "rk-fig"), cv = rkEl("canvas");
    fig.append(cv, rkEl("figcaption", "", `${s.title} • ${fmtNum(s.area)} ${t("rk_tiles")}`));
    pair.append(fig);
    return [cv, s];
  });
  Promise.all(canvases.map(([, s]) => fetch(`/api/ranking/plan?${s.q}`).then(r => r.ok ? r.json() : null))).then(plans => {
    const span = Math.max(1, ...plans.filter(Boolean).map(p => Math.max(p.width, p.height)));
    plans.forEach((p, i) => { if (p) drawPlan(canvases[i][0], p, span); });
  });
  box.append(pair);

  const acts = rkEl("div", "chips");
  if (c && c.task) {
    const open = rkEl("button", "btn primary", t("rk_open")); open.type = "button"; open.title = t("rk_open_d");
    open.onclick = () => rkOpenInProgram(c);
    acts.append(open);
  }
  const items = [];
  if (c && c.task) items.push(["rk_copy_task", "rk_copy_task_d", btn => copyText(btn, async () => JSON.stringify({task: c.task, seed: c.seed, version: rkLatest().version}, null, 1))]);
  if (c && c.bp) items.push(["rk_copy_ours", "", btn => copyText(btn, async () => c.bp)]);
  if (person && person.bp) items.push(["rk_copy_person", "", btn => copyText(btn, async () => person.bp)]);
  else if (person && /^https?:\/\//i.test(person.url || "")) items.push(["rk_open_prints", "", () => window.open(person.url, "_blank", "noopener")]);
  items.push(["rk_rerun", "rk_rerun_d", () => rkRun([product])]);
  acts.append(rkMenu(items));
  if (c && c.seed != null) acts.append(rkEl("span", "count", `${t("rk_seed")} ${c.seed} • ${fmtNum(c.seconds || 0)} s`));
  box.append(acts);

  box.append(rkEl("h3", "", t("rk_people")));
  const list = rkEl("div", "rk-people");
  for (const p of rank.people.filter(x => x.product === product)) {
    const m = p.measured || {};
    const line = rkEl("div", "rk-person" + (person && p.id === person.id ? " best" : ""));
    const txt = rkEl("div");
    // Only web links: a "javascript:" address in the data would run on click
    const title = /^https?:\/\//i.test(p.url || "") ? Object.assign(rkEl("a", "", p.title), {href: p.url, target: "_blank", rel: "noopener noreferrer"}) : rkEl("span", "", p.title);
    txt.append(title, rkEl("small", "", [p.author || "?", p.favorites ? `${fmtNum(p.favorites)} ${t("rk_fav")}` : "", t("rk_" + p.category), p.label !== p.title ? p.label : ""].filter(Boolean).join(" • ")));
    const nums = rkEl("div", "rk-nums");
    nums.append(rkEl("b", "", `${fmtNum(m.area || 0)} ${t("rk_tiles")}`),
      rkEl("small", "", `${fmtNum(m.rate || 0, 2)}${t("rk_per_s")} • ${fmtNum(rkDensity(m.rate || 0, m.area || 0), 2)} ${t("rk_density")}`));
    const fix = rkMenu([
      p.bp ? ["rk_copy_person", "", btn => copyText(btn, async () => p.bp)] : ["rk_open_prints", "", () => /^https?:\/\//i.test(p.url || "") && window.open(p.url, "_blank", "noopener")],
      ["rk_remove", "", async () => { await fetch(`/api/ranking/person/${encodeURIComponent(p.id)}`, {method: "DELETE"}); loadRanking(); }],
    ]);
    line.append(txt, nums, fix);
    list.append(line);
  }
  box.append(list, rkEl("p", "score-note", t("rk_same_rules")));
  return box;
}

// Every blueprint drawn alike and to one scale, so the sizes can be compared by eye
function drawPlan(cv, plan, span) {
  const css = cv.clientWidth || 420, px = css / span, dpr = devicePixelRatio || 1;
  cv.width = Math.round(css * dpr); cv.height = Math.round(Math.max(plan.height, 1) * px * dpr);
  cv.style.height = `${Math.max(plan.height, 1) * px}px`;
  const g = cv.getContext("2d");
  g.scale(dpr, dpr);
  g.fillStyle = "#121821"; g.fillRect(0, 0, plan.width * px, plan.height * px);
  const order = ["belt", "pipe", "other", "pole", "inserter", "beacon", "machine"];
  const icons = [];
  for (const k of order) {
    for (const r of plan.rects.filter(x => x.k === k)) {
      const inset = r.w * r.h > 1 ? 0.08 : (k === "belt" ? 0.12 : 0.22);
      g.fillStyle = RK_KIND[k];
      g.fillRect((r.x + inset) * px, (r.y + inset) * px, (r.w - 2 * inset) * px, (r.h - 2 * inset) * px);
      if (k === "machine" && r.r && px * r.w >= 14) icons.push(r);
    }
  }
  for (const r of icons) {
    const img = Object.assign(new Image(), {crossOrigin: "anonymous"}), s = Math.min(r.w, r.h) * px * 0.6;
    img.onload = () => g.drawImage(img, (r.x + r.w / 2) * px - s / 2, (r.y + r.h / 2) * px - s / 2, s, s);
    img.src = API + `/api/icon/${encodeURIComponent(r.r)}?cors=1`;
  }
}

async function rkOpenInProgram(c) {
  el("dlgRanking").close();
  await applySettings({config: c.config || c.task, modules: "row"});
  window.rankingSeed = c.seed;
  setStatus(`${t("rk_loaded")} (${t("rk_seed")} ${c.seed})`);
}

// One button: a click asks again (a whole run takes most of an hour), a second click starts it; while it runs, it stops it
let rkArmed = 0, rkWasStopped = false;
function rkButton(run) {
  const b = el("rkRunAll"), mode = run.running ? (run.stop ? "stopping" : "stop") : rkArmed ? "sure" : "run";
  if (b.dataset.mode === mode) return;
  b.dataset.mode = mode;
  b.disabled = mode === "stopping";
  b.classList.toggle("danger", mode === "stop" || mode === "sure");
  const n = rank ? rank.products.length : 0;
  b.textContent = {run: t("rk_run_all"), sure: fill(t("rk_sure"), {n, min: n * 5}), stop: t("rk_stop"), stopping: t("rk_stopping")}[mode];
  move(b, [{opacity: .4, transform: "scale(.96)"}, {opacity: 1, transform: "none"}], 200);
}
async function rkClick() {
  const run = (rank && rank.run) || {};
  if (run.running) {
    rkWasStopped = true;
    const r = await fetch("/api/ranking/stop", {method: "POST"});
    if (r.ok) rank.run = await r.json();
    rkButton(rank.run);
    return;
  }
  if (!rkArmed) {  // the first click only asks
    rkArmed = setTimeout(() => { rkArmed = 0; rkButton((rank && rank.run) || {}); }, 8000);
    rkButton(run);
    return;
  }
  clearTimeout(rkArmed); rkArmed = 0; rkWasStopped = false;
  await rkRun(rank ? rank.products : []);
}
async function rkRun(products) {
  const r = await fetch("/api/ranking/run", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({products})});
  if (!r.ok) { const e = await r.json().catch(() => ({})); el("rkRunState").textContent = e.detail || r.status; return; }
  loadRanking();
}

// A line per product over the versions; 100% is the person
// Every product keeps its colour, also when others are hidden
const RK_HUES = [205, 140, 30, 280, 350, 60, 175, 100, 240, 320];
const rkColor = p => `hsl(${RK_HUES[Math.max(0, rank.products.indexOf(p)) % RK_HUES.length]} 62% 64%)`;
let rkShown = null, rkLit = "";  // the products on the chart (all at first) and the one under the mouse

function renderPicks() {
  const box = el("rkPicks");
  if (!rkShown) rkShown = new Set(rank.products);
  if (box.dataset.for !== rank.products.join()) {  // the buttons are made once and then only switched, so they change smoothly
    box.dataset.for = rank.products.join();
    const all = rkEl("button", "tab-btn", t("rk_all"));
    all.type = "button"; all.dataset.p = "";
    all.onclick = () => { rkShown = new Set(rkShown.size === rank.products.length ? [] : rank.products); renderProgress(); };
    box.replaceChildren(all, ...rank.products.map(p => {
      const b = rkEl("button", "tab-btn rk-pick");
      b.type = "button"; b.dataset.p = p; b.title = t("rk_pick_d");
      const dot = rkEl("i", "rk-dot"); dot.style.background = rkColor(p);
      b.append(dot, rkIcon(p), rkName(p));
      b.onclick = ev => {  // a click shows or hides it, with Ctrl only this one
        if (ev.ctrlKey || ev.metaKey) rkShown = new Set([p]);
        else rkShown.has(p) ? rkShown.delete(p) : rkShown.add(p);
        renderProgress();
      };
      b.onmouseenter = () => rkLight(p); b.onmouseleave = () => rkLight("");
      return b;
    }));
  }
  for (const b of box.children) {
    const on = b.dataset.p ? rkShown.has(b.dataset.p) : rkShown.size === rank.products.length;
    b.classList.toggle("active", on); b.setAttribute("aria-pressed", on);
  }
}
function rkLight(p) {
  rkLit = p;
  el("rkChart").classList.toggle("lit", !!p);
  for (const g of el("rkChart").querySelectorAll(".rk-series")) g.classList.toggle("on", g.dataset.p === p);
}

function renderProgress(draw = false) {  // lines are drawn in only when the tab opens, not on every click
  renderPicks();
  const svg = el("rkChart");
  svg.replaceChildren();
  const vs = rank.versions;
  el("rkProgressNote").textContent = vs.length < 2 ? t("rk_one_version") : t("rk_progress_note");
  const W = svg.clientWidth || 900, H = 380, L = 52, R = 240, T = 16, B = 34;
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  const series = rank.products.filter(p => rkShown.has(p))
    .map(p => ({p, pts: vs.map((v, i) => [i, rkShare((v.cases || []).find(c => c.product === p), rkBest(p))]).filter(x => x[1] != null)}))
    .filter(s => s.pts.length);
  const all = series.flatMap(s => s.pts.map(x => x[1])).concat([100]);
  const step = Math.max(...all) - Math.min(...all) > 60 ? 20 : 10;  // a closer grid when the lines lie close
  const lo = Math.max(0, Math.floor((Math.min(...all) - 2) / step) * step), hi = Math.ceil((Math.max(...all) + 2) / step) * step;
  const X = i => L + (vs.length < 2 ? (W - L - R) / 2 : i * (W - L - R) / (vs.length - 1)), Y = v => T + (hi - v) / (hi - lo) * (H - T - B);
  for (let v = lo; v <= hi; v += step) {
    svg.append(svgEl("line", {x1: L, x2: W - R, y1: Y(v), y2: Y(v), class: "rk-grid"}), Object.assign(svgEl("text", {x: L - 8, y: Y(v) + 4, class: "rk-axis", "text-anchor": "end"}), {textContent: `${v}%`}));
  }
  svg.append(svgEl("rect", {x: L, y: Y(100), width: W - R - L, height: Math.max(0, Y(lo) - Y(100)), class: "rk-win"}));  // below the people: the program wins
  svg.append(svgEl("line", {x1: L, x2: W - R, y1: Y(100), y2: Y(100), class: "rk-people-line"}), Object.assign(svgEl("text", {x: W - R + 6, y: Y(100) + 4, class: "rk-axis people"}), {textContent: t("rk_people_line")}));
  vs.forEach((v, i) => svg.append(Object.assign(svgEl("text", {x: X(i), y: H - 10, class: "rk-axis", "text-anchor": "middle"}), {textContent: v.version})));
  const labels = [];
  for (const s of series) {
    const color = rkColor(s.p), g = svgEl("g", {class: "rk-series"});
    g.dataset.p = s.p;
    const d = s.pts.map(([i, v], j) => `${j ? "L" : "M"}${X(i)} ${Y(v)}`).join(" ");
    const path = svgEl("path", {d, class: "rk-line", stroke: color});
    g.append(svgEl("path", {d, class: "rk-hit"}), path);  // a wide invisible line, easy to point at
    for (const [i, v] of s.pts) {
      const dot = svgEl("circle", {cx: X(i), cy: Y(v), r: 4, fill: color});
      dot.append(Object.assign(svgEl("title", {}), {textContent: `${rkName(s.p)} ${vs[i].version}: ${fmtNum(v)}%`}));
      g.append(dot, Object.assign(svgEl("text", {x: X(i), y: Y(v) - 9, class: "rk-value", "text-anchor": "middle", fill: color}), {textContent: `${fmtNum(v)}%`}));
    }
    g.onmouseenter = () => rkLight(s.p); g.onmouseleave = () => rkLight("");
    svg.append(g);
    if (draw && !calmMotion.matches && s.pts.length > 1) {
      const len = path.getTotalLength();
      path.animate([{strokeDasharray: len, strokeDashoffset: len}, {strokeDasharray: len, strokeDashoffset: 0}], {duration: 700, easing: "cubic-bezier(.2,.8,.2,1)"});
    }
    const [li, lv] = s.pts[s.pts.length - 1];
    labels.push({x: X(li) + 8, y: Y(lv) + 4, color, p: s.p, text: `${rkName(s.p)} ${fmtNum(lv)}%`});
  }
  // Names at the ends of the lines are pushed apart so they never cover each other
  labels.sort((a, b) => a.y - b.y);
  for (let i = 1; i < labels.length; i++) labels[i].y = Math.max(labels[i].y, labels[i - 1].y + 15);
  const over = labels.length ? labels[labels.length - 1].y - (H - B) : 0;
  if (over > 0) labels.forEach(l => { l.y -= over; });
  for (const l of labels) {
    const text = Object.assign(svgEl("text", {x: l.x, y: l.y, class: "rk-label", fill: l.color}), {textContent: l.text});
    text.onmouseenter = () => rkLight(l.p); text.onmouseleave = () => rkLight("");
    svg.querySelector(`.rk-series[data-p="${l.p}"]`).append(text);
  }
  if (!series.length) svg.append(Object.assign(svgEl("text", {x: W / 2, y: H / 2, class: "rk-axis", "text-anchor": "middle"}), {textContent: t("rk_pick_none")}));
  if (rkLit) rkLight(rkLit);
}

// The scores as a picture: one bar per product, the person's area against ours
async function rkPicture(btn) {
  const latest = rkLatest();
  if (!latest) return tell(btn, t("rk_none"), false);
  const rows = rank.products.map(p => ({p, c: latest.cases.find(c => c.product === p), person: rkBest(p)})).filter(r => r.c && r.person && r.c.area);
  const W = 1100, rowH = 46, top = 120, H = top + rows.length * rowH + 70, cv = document.createElement("canvas");
  cv.width = W; cv.height = H;
  const g = cv.getContext("2d");
  g.fillStyle = "#161d27"; g.fillRect(0, 0, W, H);
  g.fillStyle = "#e6ebf2"; g.font = "600 28px Segoe UI, sans-serif"; g.fillText(t("rk_png_title"), 32, 52);
  const shares = rows.map(r => rkShare(r.c, r.person)).filter(x => x != null);
  const tried = rank.products.filter(p => latest.cases.some(c => c.product === p) && rkBest(p)).length;
  g.fillStyle = "#a3b0c2"; g.font = "16px Segoe UI, sans-serif";
  g.fillText(`${t("rk_version")} ${latest.version} • ${t("rk_wins")}: ${shares.filter(x => x < 100).length} / ${tried} • ${latest.date || ""}`, 32, 82);
  const max = Math.max(...rows.flatMap(r => [r.c.area, r.person.measured.area]));
  const icons = await Promise.all(rows.map(r => new Promise(res => { const i = new Image(); i.crossOrigin = "anonymous"; i.onload = () => res(i); i.onerror = () => res(null); i.src = API + `/api/icon/${encodeURIComponent(r.p)}?cors=1`; })));
  rows.forEach((r, k) => {
    const y = top + k * rowH, x0 = 300, bw = W - x0 - 170;
    if (icons[k]) g.drawImage(icons[k], 32, y - 4, 28, 28);
    g.fillStyle = "#e6ebf2"; g.font = "16px Segoe UI, sans-serif"; g.fillText(rkName(r.p), 70, y + 16);
    g.fillStyle = "#4a5a70"; g.fillRect(x0, y, bw * r.person.measured.area / max, 12);
    const share = rkShare(r.c, r.person);
    g.fillStyle = share != null && share < 100 ? "#7fd19b" : "#f0b866"; g.fillRect(x0, y + 15, bw * r.c.area / max, 12);
    g.font = "14px Segoe UI, sans-serif"; g.fillStyle = "#a3b0c2";
    g.fillText(`${fmtNum(r.person.measured.area)} / ${fmtNum(r.c.area)}`, x0 + bw + 12, y + 12);
    if (share != null) { g.fillStyle = share < 100 ? "#7fd19b" : "#f0b866"; g.fillText(`${share < 100 ? "" : "+"}${Math.round(share - 100)}%`, x0 + bw + 12, y + 28); }
  });
  g.fillStyle = "#4a5a70"; g.fillRect(32, H - 44, 14, 10); g.fillStyle = "#a3b0c2"; g.font = "14px Segoe UI, sans-serif"; g.fillText(t("rk_people_line"), 52, H - 35);
  g.fillStyle = "#7fd19b"; g.fillRect(150, H - 44, 14, 10); g.fillStyle = "#a3b0c2"; g.fillText(t("rk_ours"), 170, H - 35);
  g.fillText(t("rk_png_foot"), 290, H - 35);
  cv.toBlob(async blob => {
    try {
      await navigator.clipboard.write([new ClipboardItem({"image/png": blob})]);
      tell(btn, `✓ ${t("copied")}`);
    } catch {
      const a = Object.assign(document.createElement("a"), {href: URL.createObjectURL(blob), download: `ranking-${latest.version}.png`});
      a.click(); tell(btn, "PNG");
    }
  });
}

function setupRanking() {
  el("rkRunAll").onclick = rkClick;
  el("rkPng").onclick = e => rkPicture(e.currentTarget);
  el("dlgRanking").addEventListener("close", () => clearTimeout(rankTimer));
  new ResizeObserver(() => { if (rank && !el("rkProgress").classList.contains("hidden")) renderProgress(); }).observe(el("rkChart"));
}
setupRanking();
