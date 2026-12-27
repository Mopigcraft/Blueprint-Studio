// Power plants: choose the kind and the megawatts, see the whole plant at once, measure it in the game, copy it.
// The drawing is the canvas of the production line, lent as in the mall (MALL_STAGE).

const PW_KINDS = ["steam", "solar", "nuclear", "fusion", "heating", "lightning", "fuel"];  // fuel: whole belts of solid fuel, no plant
const PW_SIZES = {steam: [20, 40, 100], solar: [5, 10, 40], nuclear: [160, 480, 1120], fusion: [375, 1350, 5000], heating: [40, 160, 480], lightning: [5, 20, 100]};
const PW_PLANETS = {nauvis: [150, [5, 10, 40]], vulcanus: [600, [20, 100, 400]], gleba: [75, [5, 20, 50]], fulgora: [40, [2, 10, 30]]};  // most megawatts of the sun, ready sizes
const PW_BLOCKS = [0, 1, 4, 9];  // roboports of a block of 50 x 50 each; 0: a plant for the wanted power
// One block of 50 x 50 with a roboport: panels, accumulators, megawatts day and night (solar_tiles.json, solar_mw)
const PW_SUN = {nauvis: [196, 166, 8.2], vulcanus: [203, 148, 34], gleba: [214, 129, 4.4], fulgora: [245, 18, 2]};
const PW_LIMITS = {steam: [1, 500], solar: [1, 600], nuclear: [10, 20000], fusion: [25, 20000], heating: [40, 500], lightning: [0.5, 1000]};
const PW_BELTS = {"transport-belt": 15, "fast-transport-belt": 30, "express-transport-belt": 45, "turbo-transport-belt": 60};  // things per second
const PW_FULL = [1, 2, 3, 4, 6, 8];  // full belts of solid fuel
const PW_PUMP = 1200;  // water per second from one offshore pump
// The same sum as steam_block_mw in power_plants.py: what one belt of fuel feeds, at most 100 boilers in a row
const pwRowMost = (fuel, belt) => Math.min(100, Math.floor(PW_BELTS[belt] * .9 * PW_MJ[fuel] / 3.6 + 1e-9));
const PW_MJ = {coal: 4, wood: 2, carbon: 2, "yumako-seed": 4, "jellynut-seed": 4, "solid-fuel": 12, "rocket-fuel": 100, "nuclear-fuel": 1210};
const pwBurns = kind => Object.keys(PW_MJ).filter(n => kind !== "heating" || PW_MJ[n] > 3);  // a tower eats more wood than its inserters bring
// Two rows of heating towers with a belt each: a tower burns 16 MW and gives 40 (heat_power.py)
const pwTowersMw = (fuel, belt) => Math.min(500, 80 * Math.floor(PW_BELTS[belt] * .9 * PW_MJ[fuel] / 16 + 1e-9));
const pwBlockMw = (fuel, belt) => 3.6 * pwRowMost(fuel, belt);
const PW_BEACONS = ["none", "speed-module", "speed-module-2", "speed-module-3"];  // what the factory of solid fuel may have (fuel_factory.py)
const PW_MODULES = [...PW_BEACONS, ...["productivity", "efficiency"].flatMap(k => ["", "-2", "-3"].map(n => `${k}-module${n}`))];
const PW_MINUTES = [0, 5, 10, 20, 30];
const POWER = {built: null, check: null, busy: false, ask: 0, error: "",
  gear: {kind: "steam", mw: {steam: 40, solar: 10, nuclear: 480, fusion: 1000, heating: 160, lightning: 20}, fuel: "coal", towerFuel: "solid-fuel", collector: false, belt: "transport-belt", roboports: false, planet: "nauvis", block: 0, row: 0, longest: false, belts: 1, fullBelt: "transport-belt",
    factory: {on: true, module: "none", beacon: "none", minutes: 10, own_power: true}}, part: "plant"};  // row: boilers side by side at most, 0 as many as the belt feeds; longest: one block with the longest row, whatever power that is
(() => {
  const kept = PREFS.power;
  if (!kept || typeof kept !== "object") return;
  if (PW_KINDS.includes(kept.kind)) POWER.gear.kind = kept.kind;
  if (Object.hasOwn(PW_MJ, kept.fuel)) POWER.gear.fuel = kept.fuel;
  if (typeof kept.longest === "boolean") POWER.gear.longest = kept.longest;
  if (PW_FULL.includes(kept.belts)) POWER.gear.belts = kept.belts;
  if (Object.hasOwn(PW_BELTS, kept.fullBelt)) POWER.gear.fullBelt = kept.fullBelt;
  if (pwBurns("heating").includes(kept.towerFuel)) POWER.gear.towerFuel = kept.towerFuel;
  if (typeof kept.collector === "boolean") POWER.gear.collector = kept.collector;
  if (Object.hasOwn(PW_BELTS, kept.belt) && kept.belt !== "turbo-transport-belt") POWER.gear.belt = kept.belt;
  if (Object.hasOwn(PW_PLANETS, kept.planet)) POWER.gear.planet = kept.planet;
  if (PW_BLOCKS.includes(kept.block)) POWER.gear.block = kept.block;
  if (Number.isInteger(kept.row) && kept.row >= 2 && kept.row <= 100) POWER.gear.row = kept.row;
  const f = kept.factory;
  if (f && typeof f === "object") {
    for (const k of ["on", "own_power"]) if (typeof f[k] === "boolean") POWER.gear.factory[k] = f[k];
    if (PW_MODULES.includes(f.module)) POWER.gear.factory.module = f.module;
    if (PW_BEACONS.includes(f.beacon)) POWER.gear.factory.beacon = f.beacon;
    if (PW_MINUTES.includes(f.minutes)) POWER.gear.factory.minutes = f.minutes;
  }
  if (typeof kept.roboports === "boolean") POWER.gear.roboports = kept.roboports;
  for (const k of PW_KINDS) if (PW_LIMITS[k] && kept.mw && kept.mw[k] >= PW_LIMITS[k][0] && kept.mw[k] <= PW_LIMITS[k][1]) POWER.gear.mw[k] = Number(kept.mw[k]);
})();
const pwLimits = () => { const g = POWER.gear; return g.kind === "solar" ? [1, PW_PLANETS[g.planet][0]] : g.kind === "heating" ? [40, pwTowersMw(g.towerFuel, g.belt)] : PW_LIMITS[g.kind]; };
const pwFit = () => {
  const g = POWER.gear;
  if (g.kind === "fuel") return;
  if (g.kind === "steam" && g.longest) { g.row = 0; g.mw.steam = Math.round(10 * pwBlockMw(g.fuel, g.belt)) / 10; }
  const [low, high] = pwLimits(); g.mw[g.kind] = Math.max(low, Math.min(high, g.mw[g.kind]));
};
pwFit();
const powerPrefs = () => POWER.gear;
const pwName = n => GAME_NAMES[n] || pretty(n);
const pwMw = x => `${fmtNum(x, x >= 100 ? 0 : 1)} MW`;
const pwAmount = x => fmtNum(x, x >= 10 ? 0 : x >= 1 ? 1 : 4);

function powerOpen() {
  powerFace();
  if (POWER.built) powerStage(true); else powerBuild();
}

// The solid fuel factory is a second blueprint; one of the two is shown, copied and measured
// A list with a picture at every name (`skinSelect` in gear.js); drawn anew only when its words change
function pwSkin(id, icon = n => n) {
  const sel = el(id), words = [...sel.options].map(o => `${o.value}|${o.textContent}|${o.hidden}|${o.disabled}`).join("\n");
  if (sel.dataset.words === words) return;
  const had = sel.nextElementSibling && sel.nextElementSibling.contains(document.activeElement);
  sel.dataset.words = words;
  skinSelect(sel, icon);
  if (had) sel.nextElementSibling.querySelector(".ml-pick-btn").focus();
}

const pwMakesFuel = () => { const g = POWER.gear; return g.kind === "steam" && g.fuel === "solid-fuel" && g.factory.on; };
const pwShown = () => POWER.built && POWER.part === "factory" && POWER.built.factory || POWER.built;

function powerStage(fit) {
  if (POWER.built && document.body.classList.contains("mode-power")) lendStage("pwStageSlot", pwShown().view, fit);
}
function lendStage(slot, view, fit) {
  const stage = document.querySelector("main.stage");
  if (!MALL_STAGE.home) MALL_STAGE.home = {parent: stage.parentElement, next: stage.nextElementSibling};
  if (!MALL_STAGE.on) {
    MALL_STAGE.saved = {bpState, panX, panY, scale, worldW, worldH};
    MALL_STAGE.on = true;
    el(slot).append(stage);
  }
  MALL_STAGE.shown = view;
  drawSvg(view, fit);
}

function powerFace() {
  const g = POWER.gear, full = g.kind === "fuel", [low, high] = full ? [0, 0] : pwLimits(), sun = g.kind === "solar", block = sun && g.block > 0;
  for (const b of document.querySelectorAll("#pwKind .pw-kind")) {
    const on = b.dataset.kind === g.kind;
    b.classList.toggle("active", on); b.setAttribute("aria-pressed", String(on));
  }
  el("pwKindWhat").textContent = t(`pw_${g.kind}_d`);
  if (!full && document.activeElement !== el("pwMw")) el("pwMw").value = g.mw[g.kind];
  el("pwRange").textContent = fill(t("pw_range"), {a: fmtNum(low, 1, 0), b: fmtNum(high)});
  el("pwSizes").replaceChildren(...(full ? PW_FULL : sun ? PW_PLANETS[g.planet][1] : PW_SIZES[g.kind]).map(n => {
    const b = document.createElement("button");
    b.type = "button"; b.className = "om-btn"; b.textContent = full ? n : pwMw(n);
    const on = full ? g.belts === n : g.mw[g.kind] === n && !(g.kind === "steam" && g.longest);
    b.classList.toggle("active", on); b.setAttribute("aria-pressed", String(on));
    b.onclick = () => { if (full) { g.belts = n; powerFace(); powerSoon(); } else { g.longest = false; el("pwMw").value = n; powerWant(n, true); } };
    return b;
  }));
  if (g.kind === "steam") {  // one block with as many boilers as this belt feeds with this fuel
    const b = document.createElement("button");
    b.type = "button"; b.className = "om-btn"; b.textContent = `${t("pw_longest")}: ${pwMw(pwBlockMw(g.fuel, g.belt))}`;
    b.classList.toggle("active", g.longest); b.setAttribute("aria-pressed", String(g.longest));
    b.onclick = () => { g.longest = !g.longest; pwFit(); el("pwRange").classList.remove("bad"); el("pwMw").value = g.mw.steam; powerFace(); powerSoon(); };
    el("pwSizes").append(b);
  }
  // Reactors and towers are whole: what they give, and one step down and up
  const built = POWER.built, steps = built && built.kind === g.kind && built.steps || [], stepped = ["nuclear", "fusion", "heating"].includes(g.kind);
  el("pwStepsBox").classList.toggle("folded", !stepped || !steps.some(n => n));
  if (stepped && steps.some(n => n)) {
    el("pwStepsWhat").textContent = fill(t(g.kind === "heating" ? "pw_steps_towers" : "pw_steps"), {n: fmtNum(built.counts[g.kind === "heating" ? "heating-tower" : `${g.kind}-reactor`]), mw: pwMw(built.planned_mw)});
    el("pwSteps").replaceChildren(...steps.map((n, i) => {
      if (!n || !i && n < low || i && Math.floor(built.planned_mw) >= high) return "";
      const b = document.createElement("button"), want = Math.min(n, high);
      b.type = "button"; b.className = "om-btn"; b.textContent = `${t(i ? "pw_step_up" : "pw_step_down")}: ${pwMw(n)}`;
      b.onclick = () => { el("pwMw").value = Math.floor(want); powerWant(Math.floor(want), true); };
      return b;
    }));
  }
  el("pwSizesName").textContent = t("pw_belts"); el("pwSizesName").classList.toggle("hidden", !full);
  const towers = g.kind === "heating";
  el("pwFuelBox").classList.toggle("folded", g.kind !== "steam" && !towers);
  el("pwBeltBox").classList.toggle("folded", g.kind !== "steam" && !towers && !full);
  el("pwColBox").classList.toggle("folded", g.kind !== "lightning");
  el("pwCol").checked = g.collector;
  el("pwRowBox").classList.toggle("folded", g.kind !== "steam");
  powerRow();
  const f = g.factory, burns = g.kind === "steam" && g.fuel === "solid-fuel";
  el("pwFacBox").classList.toggle("folded", !burns);
  el("pwFacMore").classList.toggle("folded", !full && (!burns || !f.on));
  for (const id of ["pwFacStockBox", "pwFacOwnBox", "pwPartBox"]) el(id).classList.toggle("folded", full);
  el("pwFac").checked = f.on; el("pwFacOwn").checked = f.own_power;
  for (const [id, list, now] of [["pwFacModule", PW_MODULES, f.module], ["pwFacBeacon", PW_BEACONS, f.beacon], ["pwFacMinutes", PW_MINUTES, f.minutes]]) {
    const names = n => n === "none" || n === 0 ? t("pw_without") : typeof n === "number" ? fill(t("pw_minutes"), {n}) : pwName(n);
    if (!el(id).options.length) el(id).replaceChildren(...list.map(n => new Option("", n)));
    list.forEach((n, i) => { el(id).options[i].textContent = names(n); });
    el(id).value = now;
    if (id !== "pwFacMinutes") pwSkin(id, n => n === "none" ? "" : n);
  }
  for (const b of document.querySelectorAll("#pwPart .pw-kind")) {
    const on = b.dataset.part === (pwMakesFuel() ? POWER.part : "plant");
    b.classList.toggle("active", on); b.setAttribute("aria-pressed", String(on));
  }
  el("pwRoboBox").classList.toggle("folded", !sun || block);
  el("pwPlanetBox").classList.toggle("folded", !sun);
  el("pwBlockBox").classList.toggle("folded", !sun);
  el("pwMwBox").classList.toggle("folded", block || full);
  el("pwSizes").classList.toggle("folded", block);
  for (const o of el("pwPlanet").options) o.textContent = pwName(o.value) + (o.disabled ? ` (${t("pw_dark")})` : "");
  el("pwPlanet").value = g.planet; pwSkin("pwPlanet");
  el("pwBlock").replaceChildren(...PW_BLOCKS.map(n => {
    const b = document.createElement("button"), on = g.block === n;
    b.type = "button"; b.className = "pw-kind"; b.dataset.block = n;
    b.classList.toggle("active", on); b.setAttribute("aria-pressed", String(on));
    if (n) b.append(makeIcon("roboport"));
    b.append(n ? `${n} · ${50 * Math.sqrt(n)}×${50 * Math.sqrt(n)}` : t("pw_by_power"));
    b.setAttribute("aria-label", n ? `${n} × ${pwName("roboport")}, ${50 * Math.sqrt(n)}×${50 * Math.sqrt(n)}` : t("pw_by_power"));
    b.onclick = () => { if (g.block === n) return; g.block = n; powerFace(); el("pwBlock").querySelector(`[data-block="${n}"]`).focus(); powerSoon(); };
    return b;
  }));
  el("pwBlockWhat").textContent = block ? t("pw_block_d") : "";
  const burn = pwBurns(g.kind).join();
  if (el("pwFuel").dataset.list !== burn) { el("pwFuel").replaceChildren(...burn.split(",").map(n => new Option("", n))); el("pwFuel").dataset.list = burn; }
  for (const o of el("pwFuel").options) o.textContent = pwName(o.value);
  el("pwFuel").value = towers ? g.towerFuel : g.fuel; pwSkin("pwFuel");
  for (const o of el("pwBelt").options) o.hidden = o.disabled = o.value === "turbo-transport-belt" && !full;  // burner inserters miss what a turbo belt carries
  el("pwBeltName").textContent = t(full ? "pw_full_belt" : "pw_belt");
  for (const o of el("pwBelt").options) o.textContent = full ? `${pwName(o.value)}: ${PW_BELTS[o.value]}/s` : fill(t(towers ? "pw_belt_most" : "pw_belt_to"), {a: pwName(o.value), b: pwMw(towers ? pwTowersMw(g.towerFuel, o.value) : pwBlockMw(g.fuel, o.value))});
  el("pwBelt").value = full ? g.fullBelt : g.belt; pwSkin("pwBelt");
  el("pwRobo").checked = g.roboports;
  el("pwVerify").classList.toggle("hidden", noGame());
  el("pwVerify").disabled = POWER.busy || !POWER.built;
  el("pwCopy").disabled = !POWER.built;
  el("pwStop").classList.toggle("hidden", !POWER.busy);
}

// The longest row of boilers: what it burns at full load must fit on the belt
function powerRow() {
  const g = POWER.gear, most = pwRowMost(g.fuel, g.belt), n = g.row ? Math.min(g.row, most) : most, mj = PW_MJ[g.fuel];
  el("pwRow").max = most;
  if (document.activeElement !== el("pwRow") || Number(el("pwRow").value) > most) el("pwRow").value = n;
  el("pwRowWhat").textContent = fill(t(n === most && most < 100 ? "pw_row_most" : "pw_row_what"),
    {n: fmtNum(n), mw: pwMw(3.6 * n), burn: fmtNum(3.6 * n / mj, mj > 50 ? 3 : 1), fuel: pwName(g.fuel), belt: fmtNum(PW_BELTS[g.belt])});
}

function pwRow(icon, label, value) {
  const li = document.createElement("li"), name = document.createElement("span"), b = document.createElement("b");
  name.className = "ml-name";
  if (icon) name.append(makeIcon(icon));
  name.append(label); b.textContent = value;
  li.append(name, b);
  return li;
}

function powerRender() {
  const p = pwShown(), c = POWER.check;
  el("pwResult").classList.toggle("hidden", !p);
  el("pwEmpty").classList.toggle("hidden", !!p);
  if (!p) return;
  if (p.kind === "fuel") {
    const rate = x => `${fmtNum(x, 2)}/s`, whole = POWER.gear.kind === "fuel";
    el("pwKpis").replaceChildren(
      owLine(t("pw_gives"), rate(c && c.ok ? c.real : p.wanted), `${pwName("solid-fuel")}, ${t(c && c.ok ? "ow_by_game" : "pw_planned")}`),
      ...(whole ? [owLine(t("pw_belts"), `${POWER.gear.belts} × ${pwName(POWER.gear.fullBelt)}`)] : []),
      owLine(t("ow_size"), `${p.width}×${p.height}`, p.copies > 1 ? fill(t("pw_parts_n"), {n: p.copies}) : ""),
      owLine(t("ow_power"), pwMw(p.uses_mw), whole ? "" : p.own_mw ? fill(t("pw_fac_has"), {mw: pwMw(p.own_mw)}) : t("pw_fac_from")),
      ...(p.stock ? [owLine(t("pw_fac_stock"), fill(t("pw_minutes"), {n: fmtNum(p.stock_minutes, 0)}), `${fmtNum(p.stock)} × ${pwName("solid-fuel")}`)] : []));
  } else if (p.needs) el("pwKpis").replaceChildren(  // lightning: a sum for the whole wish and one piece to paste many times
    owLine(t("pw_gives"), pwMw(c && c.ok ? c.real_mw : p.planned_mw), t(c && c.ok ? "ow_by_game" : "pw_planned")),
    owLine(pwName("accumulator"), fmtNum(p.needs.accumulators), fill(t("pw_lt_each"), {n: fmtNum(p.needs.accumulators_per_tile)})),
    owLine(pwName(p.needs.attractor), fmtNum(p.needs.attractors), fill(t("pw_lt_apart"), {n: p.needs.spacing_tiles})),
    owLine(t("pw_lt_piece"), `${p.width}×${p.height}`, fill(t("pw_lt_paste"), {n: fmtNum(p.needs.pastes)})),
    owLine(t("pw_lt_charge"), fill(t("pw_minutes"), {n: fmtNum(Math.max(1, Math.ceil(p.needs.days_to_charge * 3)))}), t("pw_lt_empty")));  // a day of Fulgora: 3 minutes
  else el("pwKpis").replaceChildren(
    owLine(t("pw_gives"), pwMw(c && c.ok ? c.real_mw : p.planned_mw), t(c && c.ok ? "ow_by_game" : "pw_planned")),
    owLine(t("ow_size"), `${p.width}×${p.height}`, p.copies > 1 && p.kind !== "solar" ? fill(t("pw_parts_n"), {n: p.copies}) : ""));
  el("pwNeeds").replaceChildren(...p.supplies.map(s => pwRow(s.name,
    s.name === "water" ? `${pwName(s.name)} (${Math.ceil(s.per_sec / PW_PUMP - 1e-9)} × ${pwName("offshore-pump")})` : pwName(s.name), `${pwAmount(s.per_sec)}/s`)));
  el("pwNeedsBox").classList.toggle("folded", !p.supplies.length);
  el("pwStart").replaceChildren(...Object.entries(p.first_start).map(([name, n]) => name === "electricity_mw"
    ? pwRow("medium-electric-pole", t("pw_first_power"), pwMw(n)) : pwRow(name, pwName(name), fmtNum(n))));
  el("pwStartBox").classList.toggle("folded", !Object.keys(p.first_start).length);
  el("pwNote").textContent = POWER.gear.kind === "fuel" ? t("pw_fuel_note") : p.kind === "fuel" ? [p.copies > 1 ? fill(t("pw_fac_copies"), {n: p.copies}) : t("pw_fac_note"), p.own_mw ? t("pw_fac_apart") : "", p.for_oil ? t("pw_fac_oil") : "", p.stock ? t("pw_fac_chests") : ""].join(" ").trim()
    : p.kind !== "solar" ? t(`pw_${p.kind}_note`) : [fill(t("pw_sun_note"), {p: t("planet_on")[p.planet]}), p.planet === "fulgora" ? t("pw_rods") : ""].join(" ").trim();
  el("pwPartsName").textContent = t(p.needs ? "pw_lt_parts" : "pw_parts");
  el("pwCounts").replaceChildren(...Object.entries(p.counts).sort((a, b) => b[1] - a[1]).map(([name, n]) => pwRow(name, pwName(name), fmtNum(n))));
  el("pwSaid").textContent = !c ? "" : c.ok && p.kind === "fuel" ? fill(t(c.passed ? c.stock_minutes ? "pw_fac_ok_stock" : "pw_fac_ok" : "pw_low"), {a: `${fmtNum(c.real, 2)}/s`, b: `${fmtNum(c.planned, 2)}/s`, n: c.stock_minutes ? fmtNum(c.stock_minutes, 0) : ""}) : c.ok ? fill(t(c.passed ? "pw_ok" : "pw_low"), {a: pwMw(c.real_mw), b: pwMw(c.planned_mw)}) : `${t("ow_err")} ${c.error}`;
  el("pwSaid").classList.toggle("warn", !!c && !c.passed);
}

const pwAsk = () => { const g = POWER.gear; if (g.kind === "fuel") return {kind: "fuel", belt: g.fullBelt, belts: g.belts, module: g.factory.module, beacon: g.factory.beacon}; return {kind: g.kind, mw: g.mw[g.kind], fuel: g.kind === "heating" ? g.towerFuel : g.fuel, collector: g.collector, belt: g.belt, roboports: g.roboports, planet: g.planet, block: g.block, row: g.row,
  ...(pwMakesFuel() ? {factory: {module: g.factory.module, beacon: g.factory.beacon, minutes: g.factory.minutes, own_power: g.factory.own_power}} : {})}; };
function pwSay(text, bad = false) { el("pwStatus").textContent = text; el("pwStatus").classList.toggle("bad", bad); }

// A big plant takes a few seconds: the old drawing goes pale and a turning ring says that the new one is on its way
function pwWait(on) { el("pwWait").classList.toggle("on", on); el("pwStageSlot").setAttribute("aria-busy", String(on)); }

async function powerBuild() {
  const no = ++POWER.ask;
  POWER.built = null; POWER.check = null;
  if (POWER.busy) powerStop();
  powerFace(); pwWait(true);
  try {
    const got = await mlPost("/api/power/build", pwAsk());
    if (no !== POWER.ask) return;  // something else was chosen meanwhile
    POWER.built = got;
    pwSay("");
    powerRender(); powerFace(); powerStage(true);
  } catch (e) { if (no === POWER.ask) { powerRender(); pwSay(`${t("ow_err")} ${e.message}`, true); } }
  if (no === POWER.ask) pwWait(false);
}

let pwTimer = 0;
function powerSoon() { pwWait(true); clearTimeout(pwTimer); pwTimer = setTimeout(powerBuild, 250); keepSoon(); }
function powerWant(value, chosen = false) {
  const g = POWER.gear, [low, high] = pwLimits(), n = calculate(value, MW_UNITS);
  const good = n !== null && n >= low && n <= high;
  el("pwRange").classList.toggle("bad", !good);
  if (!good || g.mw[g.kind] === n && !chosen) return;
  g.mw[g.kind] = n;
  if (g.kind === "steam") g.longest = false;
  powerFace(); powerSoon();
}

async function powerVerify() {
  if (!POWER.built || POWER.busy) return;
  const no = POWER.ask, part = POWER.part;
  POWER.busy = true; POWER.check = null;
  powerFace(); powerRender();
  const bar = el("pwBar").firstElementChild;
  bar.style.width = "0"; el("pwBar").classList.add("on");
  const still = gameClock("power", (text, share) => { pwSay(`${t(pwShown() && pwShown().kind === "fuel" ? "pw_fac_checking" : "pw_checking")} ${text}`); bar.style.width = `${share * 100}%`; });
  let check;
  try { const ask = pwAsk(); if (pwShown().kind !== "fuel") delete ask.factory; check = await mlPost("/api/power/verify", ask); } catch (e) { check = {ok: false, error: e.message}; }
  still();
  POWER.busy = false;
  el("pwBar").classList.remove("on");
  pwSay("");
  if (no === POWER.ask && part === POWER.part && check.error !== "stopped") POWER.check = check;
  powerFace(); powerRender();
}
const powerStop = () => mlPost("/api/power/verify/stop", {}).catch(() => {});

for (const b of document.querySelectorAll("#pwKind .pw-kind")) b.onclick = () => {
  if (POWER.gear.kind === b.dataset.kind) return;
  POWER.gear.kind = b.dataset.kind;
  pwFit();
  el("pwRange").classList.remove("bad");
  if (POWER.gear.kind !== "fuel") el("pwMw").value = POWER.gear.mw[POWER.gear.kind];
  powerFace(); powerSoon();
};
el("pwMw").oninput = () => powerWant(el("pwMw").value);
el("pwMw").onblur = () => { el("pwRange").classList.remove("bad"); el("pwMw").value = POWER.gear.mw[POWER.gear.kind]; };
el("pwFuel").onchange = () => { POWER.gear[POWER.gear.kind === "heating" ? "towerFuel" : "fuel"] = el("pwFuel").value; pwFit(); powerFace(); powerSoon(); };
el("pwCol").onchange = () => { POWER.gear.collector = el("pwCol").checked; powerSoon(); };
el("pwBelt").onchange = () => { POWER.gear[POWER.gear.kind === "fuel" ? "fullBelt" : "belt"] = el("pwBelt").value; pwFit(); powerFace(); powerSoon(); };
el("pwRow").oninput = () => {
  const g = POWER.gear, n = Number(el("pwRow").value);
  g.longest = false;
  g.row = n >= pwRowMost(g.fuel, g.belt) ? 0 : n;  // all the way: as long as the belt allows, also after a change of belt
  powerFace(); powerSoon();
};
el("pwSunTip").onclick = () => openTips("solar_where");
el("pwRowTip").onclick = () => openTips("steam_row");
el("pwFacTip").onclick = () => openTips("power_spiral");
for (const [id, key] of [["pwFac", "on"], ["pwFacOwn", "own_power"]]) el(id).onchange = () => { POWER.gear.factory[key] = el(id).checked; powerFace(); powerSoon(); };
for (const [id, key] of [["pwFacModule", "module"], ["pwFacBeacon", "beacon"], ["pwFacMinutes", "minutes"]])
  el(id).onchange = () => { POWER.gear.factory[key] = key === "minutes" ? Number(el(id).value) : el(id).value; powerSoon(); };
for (const b of document.querySelectorAll("#pwPart .pw-kind")) b.onclick = () => {
  if (POWER.part === b.dataset.part) return;
  if (POWER.busy) powerStop();
  POWER.part = b.dataset.part; POWER.check = null;
  powerFace(); powerRender(); powerStage(true);
};
el("pwPlanet").onchange = () => { POWER.gear.planet = el("pwPlanet").value; pwFit(); el("pwRange").classList.remove("bad"); powerFace(); powerSoon(); };
el("pwRobo").onchange = () => { POWER.gear.roboports = el("pwRobo").checked; powerSoon(); };
el("pwVerify").onclick = powerVerify;
el("pwStop").onclick = powerStop;
el("pwCopy").onclick = () => copyText(el("pwCopy"), () => POWER.built && pwShown().blueprint);

for (const i of document.querySelectorAll("#pwKind [data-icon], #pwPart [data-icon]")) i.replaceWith(makeIcon(i.dataset.icon));
const powerWords = () => { powerFace(); powerRender(); };  // after a change of language
powerWords();
