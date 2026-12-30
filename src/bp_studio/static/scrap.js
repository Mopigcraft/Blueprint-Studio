// An order from Fulgora scrap: a product and an amount a minute. The scrap loop and the numbers come at once; "Start"
// searches the line (about 150 s), and then there is a book of three pages: the whole factory, the loop alone, the line alone.
// While it searches the page looks as in the production line: the best line so far is drawn, the steps run at the bottom.

const SC_BELTS = ["transport-belt", "fast-transport-belt", "express-transport-belt", "turbo-transport-belt"];
const SCRAP = {
  gear: {product: "electromagnetic-science-pack", per_min: 30, belt: "", unit: "min"},
  products: null, built: null, book: null, big: null, ask: 0, sim: null, page: "ring", more: false, timer: 0, data: null, lent: undefined, checking: 0,
};
(() => {  // of what an older version kept (quality) nothing is taken
  const kept = PREFS.scrap || {}, g = SCRAP.gear;
  if (typeof kept.product === "string") g.product = kept.product;
  if (kept.per_min > 0) g.per_min = kept.per_min;
  if (typeof kept.unit === "string") g.unit = kept.unit;
  if (SC_BELTS.includes(kept.belt)) g.belt = kept.belt;
})();
const scrapPrefs = () => SCRAP.gear;
const scrapShown = () => document.body.classList.contains("mode-scrap");
const scOrder = () => ({...SCRAP.gear, belt: SCRAP.gear.belt || null, lang: currentLang});
// The rate as everywhere else in the program: a number, sums too, and its unit
const SC_RATE = makeRate({
  get recipe() { return SCRAP.gear.product; },
  get rate() { return SCRAP.gear.per_min / 60; }, set rate(v) { SCRAP.gear.per_min = Math.round(v * 6e5) / 1e4; },
  get unit() { return SCRAP.gear.unit; }, set unit(u) { SCRAP.gear.unit = u; keepSoon(); },
}, () => { keepSoon(); scSoon(); }, () => t("target_rate"));
SC_RATE.input.id = "scRate";
el("scRateBox").append(SC_RATE.rate);
const scPer = n => `${fmtNum(n, n >= 10 ? 0 : 2, 0)}/s`;

function scSay(text, bad = false) { sayError(el("scStatus"), el("scError"), text, bad); }
function scWait(on) {
  el("scWait").classList.toggle("on", on); el("scStageSlot").setAttribute("aria-busy", String(on));
  el("scEmpty").classList.toggle("hidden", on || !!SCRAP.built);
}
// The card over the drawing while the line is searched; null hides it
function scLive(text) {
  const card = el("scLive");
  card.hidden = !text;
  if (text) el("scLiveText").textContent = text;
}

function scSelect(id, values, label, value) {  // things of the game always with their picture
  const sel = el(id), words = values.map(label).join("|");
  if (sel.dataset.names !== words) { sel.dataset.names = words; sel.replaceChildren(...values.map(v => new Option(label(v), v))); }
  sel.value = value;
  pwSkin(id);
}

// The order is too large: how much there can be, why, and what to do about it
function scTooBig(got) {
  const add = (box, tag, text) => { const n = document.createElement(tag); n.textContent = text; box.append(n); return n; };
  const x = pwName(got.worst), box = document.createElement("div");
  scSay(fill(t(got.most_per_min ? "sc_too_much" : "sc_never"), {x, n: fmtNum(got.most_per_min)}), true);
  box.className = "sc-big";
  add(box, "b", el("scError").textContent);
  add(box, "span", fill(t("sc_big_why"), {x, s: fmtNum(got.loop_scrap, 1, 0), k: fmtNum(got.most_loops)}) + (got.loops_needed ? ` ${fill(t("sc_big_need"), {n: fmtNum(got.loops_needed)})}` : ""));
  const list = add(box, "ul", "");
  if (got.most_per_min) add(list, "li", fill(t("sc_fix_less"), {n: fmtNum(got.most_per_min)}));
  if (SCRAP.gear.belt && SCRAP.gear.belt !== SC_BELTS.at(-1)) add(list, "li", fill(t("sc_fix_belt"), {x: pwName(SC_BELTS.at(-1))}));
  if (got.most_per_min) add(list, "li", t("sc_fix_split"));
  el("scError").replaceChildren(box);
}

function scFace() {
  const g = SCRAP.gear;
  el("scProduct").replaceChildren(makeIcon(g.product), pwName(g.product));
  SC_RATE.face();
  scSelect("scBelt", ["", ...SC_BELTS], v => v ? pwName(v) : t("sc_belt_any"), g.belt);
  el("scMore").classList.toggle("folded", !SCRAP.more);
  el("scMoreBtn").setAttribute("aria-expanded", String(SCRAP.more));
  const big = SCRAP.big;
  el("scMost").classList.toggle("folded", !(big && big.most_per_min));
  if (big && big.most_per_min) el("scMost").textContent = fill(t("sc_use_most"), {n: fmtNum(big.most_per_min)});
  offFor(el("scStart"), SCRAP.sim ? "why_busy" : SCRAP.built ? "" : "why_sc_wait");
  el("scStart").classList.toggle("hidden", !!SCRAP.book || !!SCRAP.sim);
  el("scCheck").classList.toggle("hidden", !SCRAP.book || !!SCRAP.book.game_per_min || !SCRAP.book.joined || noGame() || !!SCRAP.sim);
  for (const b of [el("scAlgo"), el("scChart")]) offFor(b, SCRAP.data ? "" : "why_sc_search", SCRAP.data ? "" : "scStart");
  el("scBookBox").classList.toggle("hidden", !SCRAP.book);
  el("scStop").classList.toggle("hidden", !SCRAP.sim);
  for (const b of [el("scStop"), el("scLiveStop")]) offFor(b, SCRAP.sim && SCRAP.stopped ? "why_busy" : "");
  for (const b of document.querySelectorAll("#scPages .pw-kind")) {
    const on = b.dataset.page === SCRAP.page;
    b.classList.toggle("hidden", !!SCRAP.book && !SCRAP.book.views[b.dataset.page]);  // no whole when they could not be joined
    b.classList.toggle("active", on); b.setAttribute("aria-pressed", String(on));
  }
}

function scRows(id, rows) { el(id).replaceChildren(...rows.map(([icon, name, value]) => pwRow(icon, name, value))); }

// What the player has to bring, before anything is copied. Robots and power are known once there is a line
function scBring(p) {
  const rows = [["scrap", fill(t("sc_b_scrap"), {belt: pwName(p.belt)}), `${p.loops > 1 ? `${p.loops} × ` : ""}${scPer(p.scrap_per_sec)}`],
    ...p.outside.map(n => [n, fill(t("sc_b_pipe"), {x: pwName(n)}), scPer(p.needs_per_sec[n] * p.loops)])];
  if (p.robots) rows.push(["logistic-robot", t("sc_b_robots"), fmtNum(p.robots)],
    ["requester-chest", t("sc_b_research"), ""],
    ["substation", t("sc_b_power"), fill(t("sc_b_mw"), {avg: pwMw(p.power_mw), peak: pwMw(p.power_peak_mw)})]);
  else rows.push(["logistic-robot", t("sc_b_robots_later"), ""], ["requester-chest", t("sc_b_research"), ""]);
  rows.push(["", t("sc_b_warm"), fill(t("sc_b_minutes"), {m: fmtNum(p.warm_minutes)})]);
  return rows;
}

function scRender() {
  const p = SCRAP.book || SCRAP.built;
  el("scResult").classList.toggle("hidden", !p);
  if (scrapShown()) el("scEmpty").classList.toggle("hidden", !!p);
  if (!p) return;
  const n = p.loops, all = p.scrap_per_sec * n, size = x => `${x.width}×${x.height}`;
  el("scLoops").classList.toggle("hidden", n < 2);
  if (n > 1) el("scLoops").textContent = fill(t(p.apart ? "sc_loops_apart" : "sc_loops"), {n: fmtNum(n), each: fmtNum(p.made_per_min / n, 1, 0), s: scPer(p.scrap_per_sec)});
  el("scKpis").replaceChildren(
    owLine(t("sc_scrap"), scPer(all), fill(t("sc_limit"), {x: pwName(p.bottleneck)})),
    owLine(t("sc_each"), fmtNum(all * 60 / p.made_per_min, 1, 0), t("sc_each_d")),
    owLine(t("sc_load"), `${fmtNum(p.scrap_per_sec / p.belt_per_sec * 100)}%`, pwName(p.belt)),
    owLine(t("sc_count"), fmtNum(n), fill(t("sc_count_d"), {n: fmtNum(p.made_per_min / n, 1, 0)})),
    owLine(t("sc_recyclers"), fmtNum(p.ring.recyclers * n), fill(t("sc_recyclers_d"), {a: fmtNum(p.ring.scrap_recyclers * n), b: fmtNum((p.ring.recyclers - p.ring.scrap_recyclers) * n)})),
    owLine(t("ow_size"), size(p.whole || p.ring), t(p.whole ? p.apart ? "sc_size_one" : "sc_size_whole" : "sc_size_ring")),
    ...(p.robots ? [owLine(t("sc_robots"), fmtNum(p.robots), fill(t("sc_roboports"), {n: fmtNum(p.roboports)})),
      owLine(t("sc_mw"), pwMw(p.power_mw), fill(t("sc_peak"), {x: pwMw(p.power_peak_mw)}))] : []));
  // What the line takes and what the scrap gives; the one with the least to spare decides
  el("scFlow").replaceChildren(...[...p.supply].sort((a, b) => a.gives / a.takes - b.gives / b.takes).map(x => {
    const li = pwRow(x.name, pwName(x.name), fill(t("sc_flow_row"), {a: fmtNum(x.takes, x.takes < 10 ? 1 : 0, 0), b: fmtNum(x.gives, x.gives < 10 ? 1 : 0, 0)}));
    li.classList.toggle("sc-least", x.name === p.bottleneck);
    return li;
  }));
  el("scMachinesBox").classList.toggle("hidden", !Object.keys(p.machines).length);
  scRows("scMachines", Object.entries(p.machines).sort((a, b) => b[1] - a[1]).map(([x, k]) => [x, pwName(x), fmtNum(k)]));
  scRows("scBring", scBring(p));
  el("scJoin").textContent = !p.line ? t("sc_join_before") : p.joined ? t("sc_joined") : t("sc_apart");
  el("scSizes").textContent = p.whole ? fill(t("sc_sizes_whole"), {whole: `${p.whole.width}×${p.whole.height}`})
    : fill(t("sc_sizes"), {ring: `${p.ring.width}×${p.ring.height}`});
  el("scMeasured").textContent = (p.whole && !p.game_per_min ? `${t(noGame() ? "sc_not_checked_no_game" : "sc_not_checked")} ` : "") + (p.game_per_min ? fill(t(p.game_per_min < Math.floor(p.order.per_min) ? "sc_game_short" : "sc_game"), {n: fmtNum(p.game_per_min, 1, 0), want: fmtNum(p.order.per_min, 2, 0)}) + " " : "")
    + fill(t("sc_checked"), {date: new Date(2026, 11, 29).toLocaleDateString(numLocale()), version: "2.1.28"});
}

// The chart and the list of algorithms speak of `currentSim`: while this page shows them it is the search of the scrap
function scLend() {
  if (activeSimId || !scrapShown() || !SCRAP.data) return;
  if (SCRAP.lent === undefined) SCRAP.lent = currentSim;
  currentSim = SCRAP.data;
}
function scGiveBack() {
  if (SCRAP.lent === undefined) return;
  if (!activeSimId) currentSim = SCRAP.lent;
  SCRAP.lent = undefined;
  if (el("dlgChart").open) el("dlgChart").close();
}

// How the search goes, as in the production line. `after`: the steps that follow it here, {name, state, seconds}
function scShowSearch(data, after = []) {
  const line = (data.steps || []).map(x => x.name === "test" ? {...x, name: "test_sim"} : x), extra = ["scrap", ...(SCRAP.willCheck ? ["scrap_game"] : [])];
  showSteps([...line, ...extra.map(name => after.find(x => x.name === name) || {name, state: "waiting", seconds: 0})], el("scSteps"));
  const v = data.variants && data.variants[0], tries = (data.placement_evals || 0) + (data.routing_evals || 0);
  const now = after.find(x => x.state === "running") || line.find(x => x.state === "running");
  const seconds = (data.elapsed_sec || 0) + after.reduce((n, x) => n + x.seconds, 0);
  el("scTime").textContent = `${fmtNum(seconds)} s`;
  const said = [now ? t(`r_${now.name}`) : t("sc_searching"), v ? fieldsOf(v.area) : ""].filter(Boolean).join(", ");
  scSay(now && now.name === "scrap_game" ? t("sc_checking") : t("sc_searching"));
  scLive(v ? `${said}, ${fmtNum(seconds)} s` : null);
  el("scWorking").classList.toggle("hidden", !!v);
  el("scWorkingWhat").textContent = `${pwName(SCRAP.gear.product)}, ${fmtNum(SCRAP.gear.per_min, 2, 0)}/min`;
  el("scWorkingLive").textContent = [now ? `${t(`r_${now.name}`)}: ${fmtNum(now.seconds)} s` : "", tries ? `${t("live_tries")} ${fmtCount(tries)}` : ""].filter(Boolean).join(", ");
  el("scStageSlot").classList.toggle("stale", !v);
  if (v && scrapShown() && SCRAP.drawn !== data.version && !after.length) { const first = SCRAP.drawn < 0; SCRAP.drawn = data.version; lendStage("scStageSlot", v, first || el("chkAutoFit").checked); }
  scLend();
  if (scrapShown() && !activeSimId) { renderAlgorithms(); if (el("dlgChart").open) drawGeekChart(currentSim); }
}

function scStage(fit) {
  const p = SCRAP.book || SCRAP.built;
  if (SCRAP.sim && SCRAP.data && !SCRAP.book) { if (SCRAP.data.variants && SCRAP.data.variants[0] && scrapShown()) lendStage("scStageSlot", SCRAP.data.variants[0], fit); return; }
  if (p && scrapShown()) lendStage("scStageSlot", p.views[SCRAP.page] || p.views.ring, fit);
  el("scStageSlot").classList.toggle("stale", !p);
}

function scDrop() {  // the order changed: the search for the old one and its book go
  if (SCRAP.sim) mlPost(`/api/sim/${SCRAP.sim}/stop`, {}).catch(() => {});
  SCRAP.ask++; SCRAP.sim = null; SCRAP.book = null; SCRAP.built = null; SCRAP.big = null; SCRAP.page = "ring";
  scGiveBack(); SCRAP.data = null; el("scWorking").classList.add("hidden"); el("scTime").textContent = ""; showSteps([], el("scSteps")); scLive(null);
}

async function scPlan() {
  clearTimeout(SCRAP.timer);
  scDrop();
  const no = SCRAP.ask;
  markInvalid(el("scRate"), false); scSay(""); scFace(); scRender(); scStage(); scWait(true);
  try {
    const got = await mlPost("/api/scrap/plan", scOrder());
    if (no !== SCRAP.ask) return;
    if (got.ok) SCRAP.built = got;
    else {
      SCRAP.big = got;
      markInvalid(el("scRate"), true);
      scTooBig(got);
    }
  } catch (e) { if (no === SCRAP.ask) scSay(`${t("ow_err")} ${e.message}`, true); }
  if (no !== SCRAP.ask) return;
  scFace(); scRender(); scStage(true); scWait(false);
}
// Numbers follow the typing, after a short pause
function scSoon() { clearTimeout(SCRAP.timer); SCRAP.timer = setTimeout(scPlan, 500); }

async function scStart() {
  if (!SCRAP.built || SCRAP.sim) return;
  const no = SCRAP.ask, order = scOrder();
  SCRAP.stopped = false; SCRAP.drawn = -1; SCRAP.willCheck = el("chkAutoOracle").checked && !noGame();
  SCRAP.data = {status: "running", elapsed_sec: 0, placement_evals: 0, history: [], engine_used: ""};
  scShowSearch(SCRAP.data);
  let none = false;  // the search ended without any line
  try {
    const {sim_id} = await mlPost("/api/scrap/start", order);
    if (no !== SCRAP.ask) { mlPost(`/api/sim/${sim_id}/stop`, {}).catch(() => {}); return; }
    SCRAP.sim = sim_id; scFace();
    if (SCRAP.stopped) mlPost(`/api/sim/${sim_id}/stop`, {}).catch(() => {});  // pressed before the search had a number
    let version = -1;
    for (;;) {
      await new Promise(done => setTimeout(done, 1000));
      if (no !== SCRAP.ask) return;
      const r = await fetch(`/api/sim/${sim_id}?known_version=${version}`);
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const data = await r.json();
      if (data.telemetry) applyTelemetry(data.telemetry);
      if (!data.variants && SCRAP.data.variants) data.variants = SCRAP.data.variants;  // sent only when they change
      version = data.version;
      SCRAP.data = data;
      scShowSearch(data);
      if (data.status !== "running" && data.status !== "verifying") { none = !data.best_area && !data.error; break; }
    }
    if (none) throw new Error("no line");
    if (!await scBook(no, sim_id, order)) return;
    searchOver(t("title_ready"), order.product);
  } catch (e) {  // stopped before there was any line: that is no fault
    if (no === SCRAP.ask && !SCRAP.stopped) searchOver(t(none ? "none_title" : "search_failed"), order.product);
    if (no === SCRAP.ask) scSay(SCRAP.stopped ? t("sc_stopped") : none ? t("sc_no_line") : `${t("ow_err")} ${e.message}`, !SCRAP.stopped);
  }
  scEnd(no);
}
function scEnd(no) {
  if (no !== SCRAP.ask) return;
  SCRAP.sim = null; scLive(null); el("scWorking").classList.add("hidden");
  scFace(); scRender(); scStage(true);
}
// The line and the loop put together; when the player wants results measured (or asks for this one) the layout is run in
// the game before it is given out, and that takes minutes
async function scBook(no, sim_id, order) {
  const from = performance.now();
  let game = 0, book;
  for (let follow = false; ; follow = true) {
    const sec = (performance.now() - (game || from)) / 1000;
    scShowSearch(SCRAP.data, game ? [{name: "scrap", state: "done", seconds: (game - from) / 1000}, {name: "scrap_game", state: "running", seconds: sec}] : [{name: "scrap", state: "running", seconds: sec}]);
    book = await mlPost("/api/scrap/book", {sim_id, order, check: SCRAP.willCheck && !SCRAP.stopped, follow});
    if (no !== SCRAP.ask) return false;
    if (!book.checking) break;
    game = game || performance.now();
    await new Promise(done => setTimeout(done, 1000));
  }
  const now = performance.now();
  scShowSearch(SCRAP.data, [{name: "scrap", state: "done", seconds: ((game || now) - from) / 1000}, ...(SCRAP.willCheck ? [{name: "scrap_game", state: game && book.game_per_min ? "done" : "skipped", seconds: game ? (now - game) / 1000 : 0}] : [])]);
  SCRAP.book = book; SCRAP.bookSim = sim_id; SCRAP.page = book.joined ? "whole" : "ring";
  scSay("");
  return true;
}
// "Check in the game", for a layout that was given out without it
async function scCheckNow() {
  if (SCRAP.sim || !SCRAP.book) return;
  const no = SCRAP.ask, order = scOrder();
  SCRAP.sim = SCRAP.bookSim; SCRAP.stopped = false; SCRAP.willCheck = true;
  scFace();
  try { if (await scBook(no, SCRAP.bookSim, order) && !SCRAP.stopped) searchOver(t("title_ready"), order.product); }
  catch (e) { if (no === SCRAP.ask) scSay(`${t("ow_err")} ${e.message}`, true); }
  scEnd(no);
}

function scOpen() {
  scFace(); scRender();
  if (SCRAP.built || SCRAP.big) scStage(true); else scPlan();
  if (!SCRAP.products) fetch("/api/scrap/products").then(r => r.json()).then(list => { SCRAP.products = list; scGrid(); }).catch(() => {});
}

// The products: only what can be made from scrap, searched by the game's name, the English one or the internal one
function scGrid() {
  if (!SCRAP.products || !el("dlgScrap").open) return;
  const q = el("scSearch").value.trim().toLowerCase().replace(/-/g, " ");
  const fits = list => list.filter(n => !q || [pwName(n), pretty(n), n].some(x => x.toLowerCase().replace(/-/g, " ").includes(q)));
  const card = n => {
    const b = document.createElement("button"), name = document.createElement("span");
    b.type = "button"; b.className = "rec-card" + (n === SCRAP.gear.product ? " selected" : "");
    name.className = "r-name"; name.textContent = pwName(n);
    b.append(makeIcon(n, "r-ico"), name);
    b.onclick = () => { el("dlgScrap").close(); if (SCRAP.gear.product !== n) { SCRAP.gear.product = n; keepSoon(); scPlan(); } };
    return b;
  };
  const groups = [["sc_here", fits(SCRAP.products.here)], ["sc_rest", fits(SCRAP.products.rest)]].filter(([, list]) => list.length);
  el("scGrid").replaceChildren(...groups.flatMap(([word, list]) => {
    const head = document.createElement("h3");
    head.className = "rec-head"; head.textContent = t(word);
    return [head, ...list.map(card)];
  }));
  el("scNone").classList.toggle("hidden", !!groups.length);
}

el("scProduct").onclick = () => { el("scSearch").value = ""; openDlg("dlgScrap"); scGrid(); if (!touchOnly()) el("scSearch").focus(); };
el("scSearch").oninput = scGrid;
el("scMost").onclick = () => { if (!SCRAP.big) return; SCRAP.gear.per_min = SCRAP.big.most_per_min; keepSoon(); scPlan(); };
el("scBelt").onchange = () => { SCRAP.gear.belt = el("scBelt").value; keepSoon(); scPlan(); };
el("scMoreBtn").onclick = () => { SCRAP.more = !SCRAP.more; scFace(); };
el("scStart").onclick = scStart;
el("scStop").onclick = el("scLiveStop").onclick = () => {
  SCRAP.stopped = true;
  if (SCRAP.sim) mlPost(`/api/sim/${SCRAP.sim}/stop`, {}).catch(() => {});
  scFace();
};
el("scCheck").onclick = scCheckNow;
el("scAlgo").onclick = () => { if (isOff(el("scAlgo"))) return; scLend(); openDlg("dlgAlgo"); renderAlgorithms(); };
el("scChart").onclick = () => { if (isOff(el("scChart"))) return; scLend(); toggleChart(); };
el("scCopy").onclick = () => copyText(el("scCopy"), () => SCRAP.book && SCRAP.book.blueprint);
for (const b of document.querySelectorAll("#scPages .pw-kind")) b.onclick = () => { SCRAP.page = b.dataset.page; scFace(); scStage(true); };

for (const i of document.querySelectorAll("#dlgScrapDemo [data-icon]")) i.replaceWith(makeIcon(i.dataset.icon));

// The mode itself, added around the others like the space platform (platforms.js)
const scOtherModes = pickMode;
pickMode = function (mode) {
  const scrap = mode === "scrap";
  scGiveBack();
  scOtherModes(scrap ? "line" : mode);  // everything else is put away first
  document.body.classList.toggle("mode-scrap", scrap);
  el("scrapView").classList.toggle("hidden", !scrap);
  if (!scrap) return;
  document.body.classList.add("mode-mall", "mode-own");  // no bars of the production line, a panel on the left
  el("btnModeName").textContent = t("md_scrap");
  scOpen();
  keepSoon();
  if (!SCRAP.told) { SCRAP.told = true; openDlg("dlgScrapDemo"); }  // an early demo: said at the first entry after the page opens
};
const scOtherPrefs = mallPrefs;
mallPrefs = () => scrapShown() ? {...scOtherPrefs(), mode: "scrap"} : scOtherPrefs();
const scLang = setLang;
setLang = async function (lang) {
  scGiveBack();
  await scLang(lang);
  if (scrapShown()) el("btnModeName").textContent = t("md_scrap");
  scFace(); scRender(); scGrid(); if (SCRAP.big) scTooBig(SCRAP.big);
  if (SCRAP.book) {  // the words in the book are written by the server: the book is made again in the new language
    const no = SCRAP.ask, sim_id = SCRAP.bookSim;
    mlPost("/api/scrap/book", {sim_id, order: scOrder()}).then(book => { if (no === SCRAP.ask) { SCRAP.book = book; scRender(); } }).catch(() => {});
  }
};
scFace(); scRender();
