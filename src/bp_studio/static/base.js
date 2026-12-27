// The first base: a mine, laboratories, the whole starter kit in separate pieces, scrap recycling on Fulgora,
// crushers of a space platform or solid fuel from crude oil. Everything at once, by rule, as with
// the power plants; a kit shows one piece at a time and copies as one book.

const BS_KINDS = ["kit", "mine", "labs", "scrap", "crushers", "oilfuel"], BS_SIDES = ["east", "south", "west", "north"];
const BS_ORES = ["iron-ore", "copper-ore", "coal", "stone"];
const BS_PACKS = ["automation-science-pack", "logistic-science-pack", "military-science-pack", "chemical-science-pack"];
const BS_SIZES = {kit: [.3, .5, 1], mine: [5, 7.5, 15], labs: [.5, 1, 2], scrap: [10, 25, 60], crushers: [5, 10, 20], oilfuel: [3, 10, 15]};
const BS_LIMITS = {kit: [.1, 1.5], mine: [.5, 90], labs: [.05, 3], scrap: [5, 60], crushers: [.5, 22.5], oilfuel: [.5, 45]};
const BS_ROCKS = {metallic: "iron-ore", carbonic: "carbon", oxide: "ice"};  // what each kind of asteroid gives
const BS_WORDS = {scrap: "scr", crushers: "cru", oilfuel: "oil"};  // kinds with words of their own
// What scrap gives (scrap.py); holmium ore always leaves
const BS_SCRAP = ["holmium-ore", "iron-gear-wheel", "solid-fuel", "concrete", "ice", "steel-plate", "battery", "stone", "advanced-circuit",
  "copper-cable", "processing-unit", "low-density-structure"];
const BS_MORE = {width: [5, 400], sec: [5, 120]};
const BASE = {built: null, check: null, busy: false, ask: 0, piece: 5,
  gear: {kind: "kit", rate: {kit: .5, mine: 7.5, labs: .5, scrap: 25, crushers: 10, oilfuel: 10}, rock: "metallic", outputs: [BS_SCRAP[0]], ore: "iron-ore", belt: "transport-belt", width: 32, sec: 30, packs: [BS_PACKS[0]], exit: "east"}};
(() => {
  const kept = PREFS.base, g = BASE.gear;
  if (!kept || typeof kept !== "object") return;
  for (const [key, all] of [["kind", BS_KINDS], ["rock", Object.keys(BS_ROCKS)], ["ore", BS_ORES], ["belt", Object.keys(PW_BELTS)], ["exit", BS_SIDES]]) if (all.includes(kept[key])) g[key] = kept[key];
  for (const k of BS_KINDS) if (kept.rate && kept.rate[k] >= BS_LIMITS[k][0] && kept.rate[k] <= BS_LIMITS[k][1]) g.rate[k] = Number(kept.rate[k]);
  for (const [k, [low, high]] of Object.entries(BS_MORE)) if (kept[k] >= low && kept[k] <= high) g[k] = Number(kept[k]);
  if (Array.isArray(kept.packs)) { const p = BS_PACKS.filter(n => kept.packs.includes(n)); if (p.length) g.packs = p; }
  if (Array.isArray(kept.outputs)) g.outputs = BS_SCRAP.filter(n => n === BS_SCRAP[0] || kept.outputs.includes(n));
})();
// One belt takes all the solid fuel, so its speed is the most
const bsLimits = () => { const g = BASE.gear, [low, high] = BS_LIMITS[g.kind]; return [low, g.kind === "oilfuel" ? Math.min(high, PW_BELTS[g.belt]) : high]; };
const basePrefs = () => BASE.gear;
const bsRate = x => `${fmtNum(x, 2)}/s`;
const basePiece = () => BASE.built && BASE.built.pieces[Math.min(BASE.piece, BASE.built.pieces.length - 1)];  // a kit opens on its last piece, the main block
const bsName = p => t(`bs_p_${p.key}`);

function baseOpen() {
  baseFace();
  if (BASE.built) baseStage(true); else baseBuild();
}
function baseStage(fit) {
  if (document.body.classList.contains("mode-base") && basePiece()) lendStage("bsStageSlot", basePiece().view, fit);
}

function baseFace() {
  const g = BASE.gear, [low, high] = bsLimits(), own = BS_WORDS[g.kind];
  for (const b of document.querySelectorAll("#bsKind .pw-kind")) {
    const on = b.dataset.kind === g.kind;
    b.classList.toggle("active", on); b.setAttribute("aria-pressed", String(on));
  }
  el("bsKindWhat").textContent = t(own ? `${own}_d` : `bs_${g.kind}_d`);
  el("bsRateName").textContent = t(g.kind === "mine" ? "bs_rate_ore" : own ? `${own}_rate` : "bs_rate_packs");
  if (document.activeElement !== el("bsRate")) el("bsRate").value = g.rate[g.kind];
  el("bsRange").textContent = fill(t("bs_range"), {a: fmtNum(low, 2), b: fmtNum(high, 2)});
  el("bsSizes").replaceChildren(...BS_SIZES[g.kind].map(n => {
    const b = document.createElement("button"), on = g.rate[g.kind] === n;
    b.type = "button"; b.className = "om-btn"; b.textContent = bsRate(n);
    b.classList.toggle("active", on); b.setAttribute("aria-pressed", String(on));
    b.onclick = () => { el("bsRate").value = n; baseWant(n); };
    return b;
  }));
  for (const [id, kinds] of [["bsOreBox", ["mine"]], ["bsRockBox", ["crushers"]], ["bsBeltBox", ["mine", "oilfuel"]], ["bsWidthBox", ["mine", "kit"]], ["bsPacksBox", ["labs"]], ["bsSecBox", ["labs", "kit"]], ["bsExitBox", ["mine", "labs"]], ["bsOutBox", ["scrap"]]])
    el(id).classList.toggle("folded", !kinds.includes(g.kind));
  for (const id of ["bsOre", "bsBelt"]) for (const o of el(id).options) o.textContent = pwName(o.value);
  for (const o of el("bsRock").options) o.textContent = `${pwName(`${o.value}-asteroid-chunk`)} → ${pwName(BS_ROCKS[o.value])}`;
  el("bsRock").value = g.rock;
  for (const o of el("bsExit").options) o.textContent = t(`bs_${o.value}`);
  el("bsExitName").textContent = t(g.kind === "mine" ? "bs_exit" : "bs_labs_way");
  el("bsOre").value = g.ore; el("bsBelt").value = g.belt; el("bsExit").value = g.exit;
  for (const [id, key] of [["bsWidth", "width"], ["bsSec", "sec"]]) if (document.activeElement !== el(id)) el(id).value = g[key];
  for (const i of document.querySelectorAll("#bsPacks input")) {
    i.checked = g.packs.includes(i.value);
    i.disabled = i.checked && g.packs.length === 1;  // at least one kind stays
    i.nextElementSibling.nextElementSibling.textContent = pwName(i.value);
  }
  for (const i of document.querySelectorAll("#bsOutputs input")) {
    i.checked = g.outputs.includes(i.value);
    i.nextElementSibling.nextElementSibling.textContent = pwName(i.value);
  }
  el("bsVerify").classList.toggle("hidden", noGame());
  el("bsVerify").disabled = BASE.busy || !BASE.built;
  el("bsCopy").disabled = !BASE.built;
  el("bsStop").classList.toggle("hidden", !BASE.busy);
}

function baseRender() {
  const b = BASE.built, p = basePiece(), c = BASE.check;
  el("bsResult").classList.toggle("hidden", !b);
  el("bsEmpty").classList.toggle("hidden", !!b);
  if (!b) return;
  const kit = b.pieces.length > 1, [name, plan] = Object.entries(b.pieces[b.pieces.length - 1].makes)[0];
  const real = c && c.ok ? c.rates[0].real : null;
  const scrap = b.kind === "scrap";  // its number is what it recycles, not what it gives
  const [what, want] = scrap ? ["scrap", BASE.gear.rate.scrap] : [name, plan];
  el("bsKpis").replaceChildren(
    owLine(t(scrap ? "scr_recycles" : b.kind === "labs" ? "bs_uses" : "pw_gives"), `${bsRate(real ?? want)}`, [b.kind === "labs" && BASE.gear.packs.length > 1 ? t("bs_each") : pwName(what), t(real === null ? "pw_planned" : "ow_by_game")].join(", ")),
    owLine(t("ow_size"), `${p.width}×${p.height}`, kit ? bsName(p) : ""),
    owLine(t("ow_power"), p.planned_mw ? `+${pwMw(p.planned_mw)}` : `${fmtNum(p.power_mw, 2)} MW`, kit ? bsName(p) : ""));
  el("bsCopy").textContent = t(kit ? "bs_copy_book" : "btn_copy_bp");
  el("bsPiecesBox").classList.toggle("folded", !kit);
  el("bsPieces").replaceChildren(...(kit ? b.pieces : []).map((q, i) => {
    const li = document.createElement("li"), show = document.createElement("button");
    show.type = "button"; show.className = "om-btn bs-piece"; show.textContent = `${i + 1}. ${bsName(q)}`;
    show.classList.toggle("active", q === p); show.setAttribute("aria-pressed", String(q === p));
    show.onclick = () => { BASE.piece = i; baseRender(); baseStage(true); };
    li.append(show);
    return li;
  }));
  const lines = {in: {}, out: {}};
  for (const q of p.ports) if (q.per_sec) lines[q.way][q.name] = (lines[q.way][q.name] || 0) + q.per_sec;
  for (const [way, id] of [["in", "bsNeeds"], ["out", "bsGives"]]) {
    const rows = Object.entries(lines[way]).map(([n, x]) => pwRow(n, pwName(n), bsRate(x)));
    el(id).replaceChildren(...rows);
    el(`${id}Box`).classList.toggle("folded", !rows.length);
  }
  el("bsNote").textContent = BS_WORDS[b.kind] ? t(`${BS_WORDS[b.kind]}_note`) : p.ore_needed ? fill(t("bs_ore_note"), {a: p.ore_needed[0], b: p.ore_needed[1]}) + (p.to ? ` ${fill(t("bs_to"), {a: t(`bs_p_${p.to}`)})}` : "")
    : p.first_coal ? fill(t("bs_power_note"), {n: p.first_coal}) : t(p.key === "labs" ? "bs_labs_note" : "bs_base_note");
  el("bsCounts").replaceChildren(...Object.entries(p.counts).sort((x, y) => y[1] - x[1]).map(([n, k]) => pwRow(n, pwName(n), fmtNum(k))));
  el("bsSaid").textContent = !c ? "" : c.ok ? fill(t(c.passed ? "bs_ok" : "bs_low"), {a: bsRate(real), b: bsRate(want)}) : `${t("ow_err")} ${c.error}`;
  el("bsSaid").classList.toggle("warn", !!c && !c.passed);
}

const bsAsk = () => { const g = BASE.gear; return {kind: g.kind, per_sec: g.rate[g.kind], ore: g.ore, belt: g.belt, patch_width: g.width, research_sec: g.sec, packs: g.packs, exit: g.exit, asteroid: g.rock, outputs: g.outputs}; };
function bsSay(text, bad = false) { el("bsStatus").textContent = text; el("bsStatus").classList.toggle("bad", bad); }

async function baseBuild() {
  const no = ++BASE.ask;
  BASE.built = null; BASE.check = null;
  if (BASE.busy) baseStop();
  baseFace();
  try {
    const got = await mlPost("/api/base/build", bsAsk());
    if (no !== BASE.ask) return;  // something else was chosen meanwhile
    BASE.built = got;
    bsSay("");
    baseRender(); baseFace(); baseStage(true);
  } catch (e) { if (no === BASE.ask) { baseRender(); bsSay(`${t("ow_err")} ${e.message}`, true); } }
}
let bsTimer = 0;
function baseSoon() { clearTimeout(bsTimer); bsTimer = setTimeout(baseBuild, 250); keepSoon(); }
const bsNumber = text => calculate(text) ?? NaN;
function baseWant(value) {
  const g = BASE.gear, [low, high] = bsLimits(), n = bsNumber(value), good = Number.isFinite(n) && n >= low && n <= high;
  el("bsRange").classList.toggle("bad", !good);
  if (!good || g.rate[g.kind] === n) return;
  g.rate[g.kind] = n;
  baseFace(); baseSoon();
}

async function baseVerify() {
  if (!BASE.built || BASE.busy) return;
  const no = BASE.ask;
  BASE.busy = true; BASE.check = null;
  baseFace(); baseRender();
  const bar = el("bsBar").firstElementChild;
  bar.style.width = "0"; el("bsBar").classList.add("on");
  const still = gameClock("base", (text, share) => { bsSay(`${t(BS_WORDS[BASE.gear.kind] ? `${BS_WORDS[BASE.gear.kind]}_checking` : "bs_checking")} ${text}`); bar.style.width = `${share * 100}%`; });
  let check;
  try { check = await mlPost("/api/base/verify", bsAsk()); } catch (e) { check = {ok: false, error: e.message}; }
  still();
  BASE.busy = false;
  el("bsBar").classList.remove("on");
  bsSay("");
  if (no === BASE.ask && check.error !== "stopped") BASE.check = check;
  baseFace(); baseRender();
}
const baseStop = () => mlPost("/api/base/verify/stop", {}).catch(() => {});

for (const b of document.querySelectorAll("#bsKind .pw-kind")) b.onclick = () => {
  if (BASE.gear.kind === b.dataset.kind) return;
  BASE.gear.kind = b.dataset.kind; BASE.piece = 5;
  el("bsRange").classList.remove("bad");
  el("bsRate").value = BASE.gear.rate[BASE.gear.kind];
  baseFace(); baseSoon();
};
el("bsRate").oninput = () => baseWant(el("bsRate").value);
el("bsRate").onblur = () => { el("bsRange").classList.remove("bad"); el("bsRate").value = BASE.gear.rate[BASE.gear.kind]; };
for (const [id, key] of [["bsWidth", "width"], ["bsSec", "sec"]]) {
  el(id).oninput = () => {
    const n = bsNumber(el(id).value), [low, high] = BS_MORE[key];
    if (!(n >= low && n <= high) || (key === "width" && !Number.isInteger(n)) || BASE.gear[key] === n) return;
    BASE.gear[key] = n; baseSoon();
  };
  el(id).onblur = () => { el(id).value = BASE.gear[key]; };
}
for (const [id, key] of [["bsOre", "ore"], ["bsRock", "rock"], ["bsBelt", "belt"], ["bsExit", "exit"]]) el(id).onchange = () => {
  const g = BASE.gear;
  g[key] = el(id).value;
  g.rate[g.kind] = Math.min(g.rate[g.kind], bsLimits()[1]);  // a slower belt takes less
  baseFace(); baseSoon();
};
el("bsOutputs").replaceChildren(...BS_SCRAP.map((n, k) => {
  const label = document.createElement("label"), input = document.createElement("input");
  label.className = "ow-check"; input.type = "checkbox"; input.value = n; input.disabled = k === 0;  // holmium always leaves
  input.onchange = () => {
    BASE.gear.outputs = BS_SCRAP.filter(x => x === n ? input.checked : BASE.gear.outputs.includes(x));
    baseFace(); baseSoon();
  };
  label.append(input, makeIcon(n), document.createElement("span"));
  return label;
}));
for (const i of document.querySelectorAll("#bsPacks input")) i.onchange = () => {
  BASE.gear.packs = BS_PACKS.filter(n => n === i.value ? i.checked : BASE.gear.packs.includes(n));
  baseFace(); baseSoon();
};
el("bsVerify").onclick = baseVerify;
el("bsStop").onclick = baseStop;
el("bsCopy").onclick = () => copyText(el("bsCopy"), () => BASE.built && BASE.built.blueprint);

for (const i of document.querySelectorAll("#baseView [data-icon]")) i.replaceWith(makeIcon(i.dataset.icon));
const baseWords = () => { baseFace(); baseRender(); };  // after a change of language
baseWords();

// The first opening of the page starts with the choice of mode; later the page opens in the mode it was left in
el("btnModeName").textContent = t("md_line");
if (PREFS.mall && ["mall", "line", "own", "power", "base"].includes(PREFS.mall.mode)) pickMode(PREFS.mall.mode);
else showModePick();
