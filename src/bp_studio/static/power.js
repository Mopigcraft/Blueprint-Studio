// Power plants: choose the kind and the megawatts, see the whole plant at once, measure it in the game, copy it.
// The drawing is the canvas of the production line, lent as in the mall (MALL_STAGE).

const PW_KINDS = ["steam", "solar", "nuclear", "fusion"];
const PW_SIZES = {steam: [20, 40, 100], solar: [5, 10, 40], nuclear: [480, 1120, 5000], fusion: [450, 1200, 5000]};
const PW_PLANETS = {nauvis: [150, [5, 10, 40]], vulcanus: [600, [20, 100, 400]], gleba: [75, [5, 20, 50]], fulgora: [40, [2, 10, 30]]};  // most megawatts of the sun, ready sizes
const PW_BLOCKS = [0, 1, 4, 9];  // roboports of a block of 50 x 50 each; 0: a plant for the wanted power
// One block of 50 x 50 with a roboport: panels, accumulators, megawatts day and night (solar_tiles.json, solar_mw)
const PW_SUN = {nauvis: [196, 166, 8.2], vulcanus: [203, 148, 34], gleba: [214, 129, 4.4], fulgora: [245, 18, 2]};
const PW_LIMITS = {steam: [1, 500], solar: [1, 600], nuclear: [10, 20000], fusion: [25, 20000]};
const PW_BELTS = {"transport-belt": 15, "fast-transport-belt": 30, "express-transport-belt": 45};  // things per second
const PW_PUMP = 1200;  // water per second from one offshore pump
// The same sum as steam_block_mw in power_plants.py: what one belt of fuel feeds, at most 100 boilers in a row
const pwRowMost = (fuel, belt) => Math.min(100, Math.floor(PW_BELTS[belt] * .9 * (fuel === "coal" ? 4 : 12) / 3.6 + 1e-9));
const pwBlockMw = (fuel, belt) => 3.6 * pwRowMost(fuel, belt);
const POWER = {built: null, check: null, busy: false, ask: 0, error: "",
  gear: {kind: "steam", mw: {steam: 40, solar: 10, nuclear: 480, fusion: 1000}, fuel: "coal", belt: "transport-belt", roboports: false, planet: "nauvis", block: 0, row: 0}};  // row: boilers side by side at most, 0 as many as the belt feeds
(() => {
  const kept = PREFS.power;
  if (!kept || typeof kept !== "object") return;
  if (PW_KINDS.includes(kept.kind)) POWER.gear.kind = kept.kind;
  if (["coal", "solid-fuel"].includes(kept.fuel)) POWER.gear.fuel = kept.fuel;
  if (Object.hasOwn(PW_BELTS, kept.belt)) POWER.gear.belt = kept.belt;
  if (Object.hasOwn(PW_PLANETS, kept.planet)) POWER.gear.planet = kept.planet;
  if (PW_BLOCKS.includes(kept.block)) POWER.gear.block = kept.block;
  if (Number.isInteger(kept.row) && kept.row >= 2 && kept.row <= 100) POWER.gear.row = kept.row;
  if (typeof kept.roboports === "boolean") POWER.gear.roboports = kept.roboports;
  for (const k of PW_KINDS) if (kept.mw && kept.mw[k] >= PW_LIMITS[k][0] && kept.mw[k] <= PW_LIMITS[k][1]) POWER.gear.mw[k] = Number(kept.mw[k]);
})();
const pwLimits = () => POWER.gear.kind === "solar" ? [1, PW_PLANETS[POWER.gear.planet][0]] : PW_LIMITS[POWER.gear.kind];
const pwFit = () => { const g = POWER.gear, [low, high] = pwLimits(); g.mw[g.kind] = Math.max(low, Math.min(high, g.mw[g.kind])); };
pwFit();
const powerPrefs = () => POWER.gear;
const pwName = n => GAME_NAMES[n] || pretty(n);
const pwMw = x => `${fmtNum(x, x >= 100 ? 0 : 1)} MW`;
const pwAmount = x => fmtNum(x, x >= 10 ? 0 : x >= 1 ? 1 : 4);

function powerOpen() {
  powerFace();
  if (POWER.built) powerStage(true); else powerBuild();
}

function powerStage(fit) {
  if (POWER.built && document.body.classList.contains("mode-power")) lendStage("pwStageSlot", POWER.built.view, fit);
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
  const g = POWER.gear, [low, high] = pwLimits(), sun = g.kind === "solar", block = sun && g.block > 0;
  for (const b of document.querySelectorAll("#pwKind .pw-kind")) {
    const on = b.dataset.kind === g.kind;
    b.classList.toggle("active", on); b.setAttribute("aria-pressed", String(on));
  }
  el("pwKindWhat").textContent = t(`pw_${g.kind}_d`);
  if (document.activeElement !== el("pwMw")) el("pwMw").value = g.mw[g.kind];
  el("pwRange").textContent = fill(t("pw_range"), {a: fmtNum(low), b: fmtNum(high)});
  el("pwSizes").replaceChildren(...(sun ? PW_PLANETS[g.planet][1] : PW_SIZES[g.kind]).map(n => {
    const b = document.createElement("button");
    b.type = "button"; b.className = "om-btn"; b.textContent = pwMw(n);
    b.classList.toggle("active", g.mw[g.kind] === n); b.setAttribute("aria-pressed", String(g.mw[g.kind] === n));
    b.onclick = () => { el("pwMw").value = n; powerWant(n); };
    return b;
  }));
  el("pwFuelBox").classList.toggle("folded", g.kind !== "steam");
  el("pwBeltBox").classList.toggle("folded", g.kind !== "steam");
  el("pwRowBox").classList.toggle("folded", g.kind !== "steam");
  powerRow();
  el("pwRoboBox").classList.toggle("folded", !sun || block);
  el("pwPlanetBox").classList.toggle("folded", !sun);
  el("pwBlockBox").classList.toggle("folded", !sun);
  el("pwSunTip").classList.toggle("folded", !sun);
  if (sun) {
    el("pwSunRows").replaceChildren(...Object.entries(PW_SUN).map(([planet, [panels, stores, mw]]) => {
      const row = document.createElement("tr"), name = document.createElement("th");
      name.scope = "row"; name.textContent = pwName(planet);
      row.append(name, ...[`100 : ${Math.round(100 * stores / panels)}`, pwMw(mw)].map(x => { const td = document.createElement("td"); td.textContent = x; return td; }));
      if (planet === g.planet) { row.className = "on"; row.setAttribute("aria-current", "true"); }
      return row;
    }));
    el("pwSunWorth").textContent = t(`pw_worth_${g.planet}`);
  }
  el("pwMwBox").classList.toggle("folded", block);
  el("pwSizes").classList.toggle("folded", block);
  for (const o of el("pwPlanet").options) o.textContent = pwName(o.value) + (o.disabled ? ` (${t("pw_dark")})` : "");
  el("pwPlanet").value = g.planet;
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
  for (const o of el("pwFuel").options) o.textContent = pwName(o.value);
  el("pwFuel").value = g.fuel;
  for (const o of el("pwBelt").options) o.textContent = fill(t("pw_belt_to"), {a: pwName(o.value), b: pwMw(pwBlockMw(g.fuel, o.value))});
  el("pwBelt").value = g.belt;
  el("pwRobo").checked = g.roboports;
  el("pwVerify").classList.toggle("hidden", noGame());
  el("pwVerify").disabled = POWER.busy || !POWER.built;
  el("pwCopy").disabled = !POWER.built;
  el("pwStop").classList.toggle("hidden", !POWER.busy);
}

// The longest row of boilers: what it burns at full load must fit on the belt
function powerRow() {
  const g = POWER.gear, most = pwRowMost(g.fuel, g.belt), n = g.row ? Math.min(g.row, most) : most, mj = g.fuel === "coal" ? 4 : 12;
  el("pwRow").max = most;
  if (document.activeElement !== el("pwRow") || Number(el("pwRow").value) > most) el("pwRow").value = n;
  el("pwRowWhat").textContent = fill(t(n === most ? "pw_row_most" : "pw_row_what"),
    {n: fmtNum(n), mw: pwMw(3.6 * n), burn: fmtNum(3.6 * n / mj, 1), fuel: pwName(g.fuel), belt: fmtNum(PW_BELTS[g.belt])});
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
  const p = POWER.built, c = POWER.check;
  el("pwResult").classList.toggle("hidden", !p);
  el("pwEmpty").classList.toggle("hidden", !!p);
  if (!p) return;
  el("pwKpis").replaceChildren(
    owLine(t("pw_gives"), pwMw(c && c.ok ? c.real_mw : p.planned_mw), t(c && c.ok ? "ow_by_game" : "pw_planned")),
    owLine(t("ow_size"), `${p.width}×${p.height}`, p.copies > 1 && p.kind !== "solar" ? fill(t("pw_parts_n"), {n: p.copies}) : ""));
  el("pwNeeds").replaceChildren(...p.supplies.map(s => pwRow(s.name,
    s.name === "water" ? `${pwName(s.name)} (${Math.ceil(s.per_sec / PW_PUMP - 1e-9)} × ${pwName("offshore-pump")})` : pwName(s.name), `${pwAmount(s.per_sec)}/s`)));
  el("pwNeedsBox").classList.toggle("folded", !p.supplies.length);
  el("pwStart").replaceChildren(...Object.entries(p.first_start).map(([name, n]) => name === "electricity_mw"
    ? pwRow("medium-electric-pole", t("pw_first_power"), pwMw(n)) : pwRow(name, pwName(name), fmtNum(n))));
  el("pwStartBox").classList.toggle("folded", !Object.keys(p.first_start).length);
  el("pwNote").textContent = p.kind !== "solar" ? t(`pw_${p.kind}_note`) : [fill(t("pw_sun_note"), {p: t("planet_on")[p.planet]}), p.planet === "fulgora" ? t("pw_rods") : ""].join(" ").trim();
  el("pwCounts").replaceChildren(...Object.entries(p.counts).sort((a, b) => b[1] - a[1]).map(([name, n]) => pwRow(name, pwName(name), fmtNum(n))));
  el("pwSaid").textContent = !c ? "" : c.ok ? fill(t(c.passed ? "pw_ok" : "pw_low"), {a: pwMw(c.real_mw), b: pwMw(c.planned_mw)}) : `${t("ow_err")} ${c.error}`;
  el("pwSaid").classList.toggle("warn", !!c && !c.passed);
}

const pwAsk = () => { const g = POWER.gear; return {kind: g.kind, mw: g.mw[g.kind], fuel: g.fuel, belt: g.belt, roboports: g.roboports, planet: g.planet, block: g.block, row: g.row}; };
function pwSay(text, bad = false) { el("pwStatus").textContent = text; el("pwStatus").classList.toggle("bad", bad); }

async function powerBuild() {
  const no = ++POWER.ask;
  POWER.built = null; POWER.check = null;
  if (POWER.busy) powerStop();
  powerFace();
  try {
    const got = await mlPost("/api/power/build", pwAsk());
    if (no !== POWER.ask) return;  // something else was chosen meanwhile
    POWER.built = got;
    pwSay("");
    powerRender(); powerFace(); powerStage(true);
  } catch (e) { if (no === POWER.ask) { powerRender(); pwSay(`${t("ow_err")} ${e.message}`, true); } }
}

let pwTimer = 0;
function powerSoon() { clearTimeout(pwTimer); pwTimer = setTimeout(powerBuild, 250); keepSoon(); }
function powerWant(value) {
  const g = POWER.gear, [low, high] = pwLimits(), n = calculate(value, MW_UNITS);
  const good = n !== null && n >= low && n <= high;
  el("pwRange").classList.toggle("bad", !good);
  if (!good || g.mw[g.kind] === n) return;
  g.mw[g.kind] = n;
  powerFace(); powerSoon();
}

async function powerVerify() {
  if (!POWER.built || POWER.busy) return;
  const no = POWER.ask;
  POWER.busy = true; POWER.check = null;
  powerFace(); powerRender();
  const bar = el("pwBar").firstElementChild;
  bar.style.width = "0"; el("pwBar").classList.add("on");
  const still = gameClock("power", (text, share) => { pwSay(`${t("pw_checking")} ${text}`); bar.style.width = `${share * 100}%`; });
  let check;
  try { check = await mlPost("/api/power/verify", pwAsk()); } catch (e) { check = {ok: false, error: e.message}; }
  still();
  POWER.busy = false;
  el("pwBar").classList.remove("on");
  pwSay("");
  if (no === POWER.ask && check.error !== "stopped") POWER.check = check;
  powerFace(); powerRender();
}
const powerStop = () => mlPost("/api/power/verify/stop", {}).catch(() => {});

for (const b of document.querySelectorAll("#pwKind .pw-kind")) b.onclick = () => {
  if (POWER.gear.kind === b.dataset.kind) return;
  POWER.gear.kind = b.dataset.kind;
  el("pwRange").classList.remove("bad");
  el("pwMw").value = POWER.gear.mw[POWER.gear.kind];
  powerFace(); powerSoon();
};
el("pwMw").oninput = () => powerWant(el("pwMw").value);
el("pwMw").onblur = () => { el("pwRange").classList.remove("bad"); el("pwMw").value = POWER.gear.mw[POWER.gear.kind]; };
el("pwFuel").onchange = () => { POWER.gear.fuel = el("pwFuel").value; powerFace(); powerSoon(); };
el("pwBelt").onchange = () => { POWER.gear.belt = el("pwBelt").value; powerFace(); powerSoon(); };
el("pwRow").oninput = () => {
  const g = POWER.gear, n = Number(el("pwRow").value);
  g.row = n >= pwRowMost(g.fuel, g.belt) ? 0 : n;  // all the way: as long as the belt allows, also after a change of belt
  powerRow(); powerSoon();
};
el("pwRowTip").onclick = () => openTips("steam_row");
el("pwPlanet").onchange = () => { POWER.gear.planet = el("pwPlanet").value; pwFit(); el("pwRange").classList.remove("bad"); powerFace(); powerSoon(); };
el("pwRobo").onchange = () => { POWER.gear.roboports = el("pwRobo").checked; powerSoon(); };
el("pwVerify").onclick = powerVerify;
el("pwStop").onclick = powerStop;
el("pwCopy").onclick = () => copyText(el("pwCopy"), () => POWER.built && POWER.built.blueprint);

for (const i of document.querySelectorAll("#pwKind [data-icon]")) i.replaceWith(makeIcon(i.dataset.icon));
const powerWords = () => { powerFace(); powerRender(); };  // after a change of language
powerWords();
