// Power plants: choose the kind and the megawatts, see the whole plant at once, measure it in the game, copy it.
// The drawing is the canvas of the production line, lent as in the mall (MALL_STAGE).

const PW_KINDS = ["steam", "fuel", "solar", "nuclear", "fusion", "heating", "lightning"];  // fuel: whole belts of solid fuel, no plant
const PW_SIZES = {steam: [20, 40, 100], solar: [5, 10, 40], nuclear: [160, 480, 1120], fusion: [375, 1350, 5000], heating: [40, 160, 480], lightning: [5, 20, 100]};
const PW_PLANETS = {nauvis: [150, [5, 10, 40]], vulcanus: [600, [20, 100, 400]], gleba: [75, [5, 20, 50]], fulgora: [40, [2, 10, 30]]};  // most megawatts of the sun, ready sizes
const PW_BLOCKS = [0, 1, 4, 9];  // roboports of a block of 50 x 50 each; 0: a plant for the wanted power, behind a small switch
// One block of 50 x 50 with a roboport: panels, accumulators, megawatts day and night (solar_tiles.json, solar_mw)
const PW_SUN = {nauvis: [196, 166, 8.2], vulcanus: [203, 148, 34], gleba: [214, 129, 4.4], fulgora: [245, 18, 2]};
// What Gleba has too much of and a heating tower burns, megajoules (SURPLUS in heat_power.py); one plant gives so many megawatts
const PW_SURPLUS = {spoilage: .25, yumako: 2, jellynut: 10, "yumako-seed": 4, "jellynut-seed": 4, "yumako-mash": 1, jelly: 1, "pentapod-egg": 5};
const PW_LIMITS = {burn: [1, 240], steam: [1, 2000], solar: [1, 600], nuclear: [10, 20000], fusion: [25, 20000], heating: [40, 500], lightning: [0.5, 20000]};
const PW_BELTS = {"transport-belt": 15, "fast-transport-belt": 30, "express-transport-belt": 45, "turbo-transport-belt": 60};  // things per second
const PW_FULL = [1, 2, 3, 4, 6, 8];  // full belts of solid fuel
const PW_REACTOR_MOST = {nuclear: 160, fusion: 488};  // megawatts of one reactor in an endless double row, its own use taken off
const PW_PUMP = 1200;  // water per second from one offshore pump
const PW_FREEZES = ["steam", "nuclear", "fusion", "heating"];  // no heat pipes in them: on Aquilo they give nothing (0 MW measured for nuclear and fusion)
const PW_KIND_TIP = {heating: "gleba_burn", lightning: "fulgora_stock", fuel: "solid_fuel_from"};  // the "i" beside "Kind"
// The same sum as steam_block_mw in power_plants.py: what one belt of fuel feeds, at most 500 boilers in a row
const PW_ROW_MOST = 500;
const pwRowFeeds = (fuel, belt) => Math.floor(PW_BELTS[belt] * .9 * PW_MJ[fuel] / 3.6 + 1e-9);
const pwRowMost = (fuel, belt) => Math.min(PW_ROW_MOST, pwRowFeeds(fuel, belt));
const PW_MJ = {wood: 2, coal: 4, "solid-fuel": 12, "rocket-fuel": 100, "nuclear-fuel": 1210, "yumako-seed": 4, "jellynut-seed": 4};  // in the order of the list
// A tower eats more wood than its inserters bring; a boiler gets no seeds
const pwBurns = kind => Object.keys(PW_MJ).filter(n => kind === "burn" ? PW_MJ[n] > 3 && !n.endsWith("-seed") : kind === "heating" ? PW_MJ[n] > 3 : !n.endsWith("-seed"));
// Two rows of heating towers with a belt each, as many towers as needed (heat_power.py): a tower burns at most 16 MW and gives 40
const pwTowersFeed = (fuel, belt) => 80 * Math.floor(PW_BELTS[belt] * .9 * PW_MJ[fuel] / 16 + 1e-9);
const pwTowersMw = (fuel, belt) => Math.min(PW_LIMITS.heating[1], pwTowersFeed(fuel, belt));
// What the fuel on one belt can power in boilers, however many pumps that takes
const pwBlockMw = (fuel, belt) => 3.6 * pwRowMost(fuel, belt);
const PW_BEACONS = ["none", "speed-module", "speed-module-2", "speed-module-3"];  // what the factory of solid fuel may have (fuel_factory.py)
const PW_MODULES = [...PW_BEACONS, ...["productivity", "efficiency"].flatMap(k => ["", "-2", "-3"].map(n => `${k}-module${n}`))];
const PW_MINUTES = [0, 5, 10, 20, 30];
const POWER = {built: null, check: null, busy: false, ask: 0, error: "",
  gear: {kind: "steam", mw: {steam: 40, solar: 10, nuclear: 480, fusion: 1000, heating: 160, lightning: 20, burn: 100}, fuel: "coal", towerFuel: "solid-fuel", collector: false,
    burn: {on: false, top: false, fuel: "rocket-fuel", items: {spoilage: 10, "yumako-seed": 1, "jellynut-seed": 1}}, belt: "transport-belt", roboports: false, planet: "nauvis", block: 1, sized: true, row: 0, longest: false, belts: 1, fullBelt: "transport-belt",
    factory: {on: true, module: "none", beacon: "none", minutes: 10, own_power: true}}, part: "plant"};  // row: boilers side by side at most, 0 as many as the belt feeds; longest: one block with the longest row, whatever power that is
// Takes over what is known and within limits, of the kept settings or of a link (share.js)
function pwTake(kept, into = POWER.gear) {
  if (!kept || typeof kept !== "object") return into;
  if (PW_KINDS.includes(kept.kind)) into.kind = kept.kind;
  if (pwBurns("steam").includes(kept.fuel)) into.fuel = kept.fuel;  // a fuel that is gone: coal
  if (typeof kept.longest === "boolean") into.longest = kept.longest;
  if (PW_FULL.includes(kept.belts)) into.belts = kept.belts;
  if (Object.hasOwn(PW_BELTS, kept.fullBelt)) into.fullBelt = kept.fullBelt;
  if (pwBurns("heating").includes(kept.towerFuel)) into.towerFuel = kept.towerFuel;
  if (typeof kept.collector === "boolean") into.collector = kept.collector;
  if (Object.hasOwn(PW_BELTS, kept.belt) && kept.belt !== "turbo-transport-belt") into.belt = kept.belt;
  if (Object.hasOwn(PW_PLANETS, kept.planet)) into.planet = kept.planet;
  if (PW_BLOCKS.includes(kept.block)) into.block = kept.block;
  if (Number.isInteger(kept.row) && kept.row >= 2 && kept.row <= PW_ROW_MOST) into.row = kept.row;
  const b = kept.burn;
  if (b && typeof b === "object") {
    for (const k of ["on", "top"]) if (typeof b[k] === "boolean") into.burn[k] = b[k];
    if (pwBurns("burn").includes(b.fuel)) into.burn.fuel = b.fuel;
    if (b.items && typeof b.items === "object") into.burn.items = Object.fromEntries(Object.keys(PW_SURPLUS).filter(n => b.items[n] > 0 && b.items[n] <= 60).map(n => [n, Number(b.items[n])]));
  }
  const f = kept.factory;
  if (f && typeof f === "object") {
    for (const k of ["on", "own_power"]) if (typeof f[k] === "boolean") into.factory[k] = f[k];
    if (PW_MODULES.includes(f.module)) into.factory.module = f.module;
    if (PW_BEACONS.includes(f.beacon)) into.factory.beacon = f.beacon;
    if (PW_MINUTES.includes(f.minutes)) into.factory.minutes = f.minutes;
  }
  if (typeof kept.roboports === "boolean") into.roboports = kept.roboports;
  for (const k of [...PW_KINDS, "burn"]) if (PW_LIMITS[k] && kept.mw && kept.mw[k] >= PW_LIMITS[k][0] && kept.mw[k] <= PW_LIMITS[k][1]) into.mw[k] = Number(kept.mw[k]);
  return into;
}
pwTake(PREFS.power);
if (PREFS.power && !PREFS.power.sized) POWER.gear.block ||= 1;  // kept before 1.6: "for my power" was the start then, nobody's choice
const pwSurplus = () => POWER.gear.kind === "heating" && POWER.gear.burn.on;  // the towers burn what is left over on Gleba
const pwSort = () => pwSurplus() ? "burn" : POWER.gear.kind;  // whose megawatts the field shows
const pwLimits = () => { const g = POWER.gear; return pwSurplus() ? PW_LIMITS.burn : g.kind === "solar" ? [1, PW_PLANETS[g.planet][0]] : g.kind === "heating" ? [40, pwTowersMw(g.towerFuel, g.belt)] : PW_LIMITS[g.kind]; };
const pwFit = () => {
  const g = POWER.gear;
  if (g.kind === "fuel") return;
  if (g.kind === "steam" && g.longest) { g.row = 0; g.mw.steam = Math.round(10 * pwBlockMw(g.fuel, g.belt)) / 10; }
  const [low, high] = pwLimits(); g.mw[pwSort()] = Math.max(low, Math.min(high, g.mw[pwSort()]));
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
  if (POWER.built && POWER.built.kind !== "lightning" && document.body.classList.contains("mode-power")) { lendStage("pwStageSlot", pwShown().view, fit); POWER.drawn = POWER.built.kind; }
  pwStale();
}
// The drawing of another kind goes away at once. Lightning is only a sum: it has no drawing of its own, and nothing must
// flash behind the numbers when they fade
function pwStale() { el("pwStageSlot").classList.toggle("stale", POWER.gear.kind === "lightning" || POWER.drawn !== POWER.gear.kind); }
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
  const g = POWER.gear, full = g.kind === "fuel", [low, high] = full ? [0, 0] : pwLimits(), sun = g.kind === "solar", block = sun && g.block > 0, burn = pwSurplus();
  for (const b of document.querySelectorAll("#pwKind .pw-kind")) {
    const on = b.dataset.kind === g.kind;
    b.classList.toggle("active", on); b.setAttribute("aria-pressed", String(on));
  }
  el("pwKindWhat").textContent = `${t(burn ? "pw_burn_d" : `pw_${g.kind}_d`)}${PW_FREEZES.includes(g.kind) && !burn ? ` ${t("pw_aquilo")}` : ""}`;
  powerSurplus();
  const tip = PW_KIND_TIP[g.kind], tipButton = el("pwKindTip");
  tipButton.classList.toggle("tip-off", !tip);
  if (tip) { tipButton.title = t(`tip_${tip}_t`); tipButton.setAttribute("aria-label", tipButton.title); }
  el("pwUseTip").classList.toggle("tip-off", g.kind !== "nuclear");
  if (!full && document.activeElement !== el("pwMw")) el("pwMw").value = g.mw[pwSort()];
  const storm = g.kind === "lightning";
  el("pwMwName").textContent = t(storm ? "pw_lt_mw" : "pw_mw");
  el("pwAccBox").classList.toggle("folded", !storm);
  if (storm && document.activeElement !== el("pwAcc")) el("pwAcc").value = pwAccFor(g.mw.lightning);
  el("pwSum").classList.toggle("on", storm);
  pwStale();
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
    b.onclick = () => { g.longest = !g.longest; pwFit(); pwRangeOk(); el("pwMw").value = g.mw.steam; powerFace(); powerSoon(); };
    el("pwSizes").append(b);
  }
  // Reactors and towers are whole: what they give, and one step down and up
  const built = POWER.built, steps = built && built.kind === g.kind && !burn && built.steps || [], stepped = ["nuclear", "fusion", "heating"].includes(g.kind);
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
  // Reactors side by side add to each other: how much of the most a reactor can give this size gets out of it
  const most = PW_REACTOR_MOST[g.kind], reactors = built && built.kind === g.kind && built.counts[`${g.kind}-reactor`];
  el("pwUse").classList.toggle("folded", !most || !reactors);
  if (most && reactors) {
    const each = built.planned_mw / reactors, share = Math.min(1, each / most), mark = share >= .85 ? "top" : share >= .6 ? "good" : "low";
    el("pwUse").dataset.mark = mark;
    el("pwUse").querySelector("b").style.width = `${Math.round(100 * share)}%`;
    el("pwUse").querySelector("small").textContent = fill(t(`pw_use_${mark}`), {a: pwMw(each), b: pwMw(most)});
  }
  el("pwSizesName").textContent = t("pw_belts"); el("pwSizesName").classList.toggle("hidden", !full);
  const towers = g.kind === "heating";
  el("pwFuelBox").classList.toggle("folded", g.kind !== "steam" && !towers || burn && !g.burn.top);
  el("pwBeltBox").classList.toggle("folded", g.kind !== "steam" && !towers && !full || burn);
  el("pwColBox").classList.toggle("folded", g.kind !== "lightning");
  el("pwCol").checked = g.collector;
  el("pwRowBox").classList.toggle("folded", g.kind !== "steam");
  powerRow();
  const f = g.factory, solid = g.kind === "steam" && g.fuel === "solid-fuel";
  el("pwFacBox").classList.toggle("folded", !solid);
  el("pwFacMore").classList.toggle("folded", !full && (!solid || !f.on));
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
  el("pwMwBox").classList.toggle("folded", block || full || burn && !g.burn.top);
  el("pwSizes").classList.toggle("folded", block || burn);
  for (const o of el("pwPlanet").options) o.textContent = pwName(o.value) + (o.disabled ? ` (${t("pw_dark")})` : "");
  el("pwPlanet").value = g.planet; pwSkin("pwPlanet");
  el("pwBlock").replaceChildren(...PW_BLOCKS.slice(1).map(n => {
    const b = document.createElement("button"), on = g.block === n;
    b.type = "button"; b.className = "pw-kind"; b.dataset.block = n;
    b.classList.toggle("active", on); b.setAttribute("aria-pressed", String(on));
    const side = Math.sqrt(n);
    b.append(makeIcon("roboport"), `${n > 1 ? `${side}×${side} (${n})` : n} · ${50 * side}×${50 * side}`);
    b.setAttribute("aria-label", `${n} × ${pwName("roboport")}, ${50 * side}×${50 * side}`);
    b.onclick = () => { if (g.block === n) return; g.block = n; powerFace(); el("pwBlock").querySelector(`[data-block="${n}"]`).focus(); powerSoon(); };
    return b;
  }));
  el("pwBlockWhat").textContent = block ? t("pw_block_d") : "";
  el("pwByPower").checked = !g.block;
  const burns = pwBurns(pwSort()).join();
  if (el("pwFuel").dataset.list !== burns) { el("pwFuel").replaceChildren(...burns.split(",").map(n => new Option("", n))); el("pwFuel").dataset.list = burns; }
  for (const o of el("pwFuel").options) o.textContent = pwName(o.value);
  el("pwFuel").value = burn ? g.burn.fuel : towers ? g.towerFuel : g.fuel; pwSkin("pwFuel");
  for (const o of el("pwBelt").options) o.hidden = o.disabled = o.value === "turbo-transport-belt" && !full;  // burner inserters miss what a turbo belt carries
  el("pwBeltName").textContent = t(full ? "pw_full_belt" : "pw_belt");
  for (const o of el("pwBelt").options) o.textContent = full ? `${pwName(o.value)}: ${PW_BELTS[o.value]}/s` : fill(t(towers ? pwTowersFeed(g.towerFuel, o.value) > PW_LIMITS.heating[1] ? "pw_belt_to_max" : "pw_belt_to" : pwRowFeeds(g.fuel, o.value) > PW_ROW_MOST ? "pw_belt_row_max" : "pw_belt_row"), {a: pwName(o.value), b: pwMw(towers ? pwTowersMw(g.towerFuel, o.value) : pwRowMost(g.fuel, o.value) * 3.6)});
  el("pwBelt").value = full ? g.fullBelt : g.belt; pwSkin("pwBelt");
  el("pwRobo").checked = g.roboports;
  el("pwVerify").classList.toggle("hidden", noGame());
  offFor(el("pwVerify"), POWER.busy ? "why_busy" : !POWER.built ? "why_no_layout" : "", POWER.busy ? "pwStop" : "");
  offFor(el("pwCopy"), !POWER.built ? "why_no_layout" : "");
  el("pwStop").classList.toggle("hidden", !POWER.busy);
}

// Lightning is a sum both ways: average megawatts -> accumulators, and accumulators -> the average they carry (_accumulators in lightning.py)
const pwAccFor = mw => Math.ceil(Math.ceil(mw * 1.08 * .52 * 180 / 5 - 1e-9) * 1.25 - 1e-9);
const pwMwFrom = acc => Math.floor(100 * Math.floor(acc / 1.25 + 1e-9) / (1.08 * .52 * 36) + 1e-6) / 100;
const pwBurnMw = () => 2.5 * Object.entries(POWER.gear.burn.items).reduce((s, [n, a]) => s + a * PW_SURPLUS[n], 0);
const pwBurnGood = () => pwBurnMw() >= 1 && pwBurnMw() <= PW_LIMITS.burn[1] && Object.values(POWER.gear.burn.items).reduce((s, a) => s + a, 0) <= 54;  // one belt
// What is left over on Gleba: one field for each thing, how much a second
function powerSurplus() {
  const g = POWER.gear, box = el("pwBurnItems");
  el("pwBurnBox").classList.toggle("folded", g.kind !== "heating");
  for (const b of document.querySelectorAll("#pwBurn .pw-kind")) {
    const on = (b.dataset.burn === "1") === g.burn.on;
    b.classList.toggle("active", on); b.setAttribute("aria-pressed", String(on));
  }
  for (const id of ["pwBurnItemsBox", "pwBurnTopBox"]) el(id).classList.toggle("folded", !pwSurplus());
  el("pwBurnTop").checked = g.burn.top;
  if (!box.children.length) box.append(...Object.keys(PW_SURPLUS).map(n => {
    const label = document.createElement("label"), name = document.createElement("span"), input = document.createElement("input");
    label.className = "pw-left"; name.dataset.name = n;
    input.type = "text"; input.inputMode = "decimal"; input.autocomplete = "off"; input.dataset.item = n;
    input.oninput = () => {
      const v = input.value.trim() ? calculate(input.value, undefined, true) : 0, good = v !== null && v <= 60;
      markInvalid(input, !good);
      if (!good || (POWER.gear.burn.items[n] || 0) === v) return;
      if (v) POWER.gear.burn.items[n] = v; else delete POWER.gear.burn.items[n];
      powerFace(); powerSoon();
    };
    input.onblur = () => { input.value = POWER.gear.burn.items[n] || ""; markInvalid(input, !pwBurnGood()); };
    label.append(makeIcon(n), name, input);
    return label;
  }));
  for (const s of box.querySelectorAll("[data-name]")) s.textContent = pwName(s.dataset.name);
  for (const i of box.querySelectorAll("input")) if (document.activeElement !== i) { i.value = g.burn.items[i.dataset.item] || ""; markInvalid(i, !pwBurnGood()); }
  el("pwBurnSum").textContent = pwBurnGood() ? fill(t("pw_burn_sum"), {mw: pwMw(pwBurnMw())}) : t("pw_burn_bad");
  el("pwBurnSum").classList.toggle("bad", !pwBurnGood());
}

// The longest row of boilers: what it burns at full load must fit on the belt
function powerRow() {
  const g = POWER.gear, most = pwRowMost(g.fuel, g.belt), n = g.row ? Math.min(g.row, most) : most, mj = PW_MJ[g.fuel];
  const feeds = pwRowFeeds(g.fuel, g.belt), why = n < most ? "pw_row_what" : feeds > most ? "pw_row_far" : "pw_row_most";
  const pumps = Math.ceil(12 * n / PW_PUMP - 1e-9);  // two boilers in each column, 6 water a second each
  // the first fuel on its way: every boiler takes 6 pieces for itself, then burns its share (fill_seconds in power_plants.py)
  const speed = PW_BELTS[g.belt], burns = 1.8 / mj, first = 3 * n / (speed / 8) + 6 / burns * Math.log(speed / (speed - burns * 2 * n));
  el("pwRow").max = most;
  if (document.activeElement !== el("pwRow") || Number(el("pwRow").value) > most) el("pwRow").value = n;
  el("pwRowWhat").textContent = fill(pumps > 1 ? `${t(why)} ${t("pw_row_pumps")} ${t("pw_row_fill")}` : t(why),
    {n: fmtNum(n), mw: pwMw(3.6 * n), burn: fmtNum(3.6 * n / mj, mj > 50 && n < 100 ? 3 : 1), fuel: pwName(g.fuel), belt: fmtNum(PW_BELTS[g.belt]), feeds: fmtNum(feeds), pumps: fmtNum(pumps), min: fmtNum(Math.ceil(first / 60))});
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
  el("pwResult").classList.toggle("hidden", !p || !!p.needs);
  el("pwEmpty").classList.toggle("hidden", !!p);
  if (!p) return;
  if (p.needs) { powerSum(p); return; }
  if (p.kind === "fuel") {
    const rate = x => `${fmtNum(x, 2)}/s`, whole = POWER.gear.kind === "fuel";
    el("pwKpis").replaceChildren(
      owLine(t("pw_gives"), rate(c && c.ok ? c.real : p.wanted), `${pwName("solid-fuel")}, ${t(c && c.ok ? "ow_by_game" : "pw_planned")}`),
      ...(whole ? [owLine(t("pw_belts"), `${POWER.gear.belts} × ${pwName(POWER.gear.fullBelt)}`)] : []),
      owLine(t("ow_size"), `${p.width}×${p.height}`, p.copies > 1 ? fill(t("pw_parts_n"), {n: p.copies}) : ""),
      owLine(t("ow_power"), pwMw(p.uses_mw), whole ? "" : p.own_mw ? fill(t("pw_fac_has"), {mw: pwMw(p.own_mw)}) : t("pw_fac_from")),
      ...(p.stock ? [owLine(t("pw_fac_stock"), fill(t("pw_minutes"), {n: fmtNum(p.stock_minutes, 0)}), `${fmtNum(p.stock)} × ${pwName("solid-fuel")}`)] : []));
  } else el("pwKpis").replaceChildren(
    owLine(t("pw_gives"), pwMw(c && c.ok ? c.real_mw : p.planned_mw), t(c && c.ok ? "ow_by_game" : "pw_planned")),
    owLine(t("ow_size"), `${p.width}×${p.height}`, p.copies > 1 && p.kind !== "solar" ? fill(t("pw_parts_n"), {n: p.copies}) : ""),
    ...(p.kind === "fusion" ? [owLine(pwName("fluoroketone-cold"), fmtNum(p.first_start["fluoroketone-cold"]), t("pw_once"))] : []));
  if (p.surplus) el("pwKpis").append(
    ...(p.top_up ? [owLine(t("pw_burn_from"), pwMw(p.surplus_mw), t("pw_planned"))] : []),
    owLine(t("pw_burn_warm"), fill(t("pw_minutes"), {n: fmtNum(Math.ceil(p.warm_minutes))}), t("pw_burn_first")));
  el("pwNeeds").replaceChildren(...p.supplies.map(s => pwRow(s.name,
    s.name === "water" ? `${pwName(s.name)} (${Math.ceil(s.per_sec / PW_PUMP - 1e-9)} × ${pwName("offshore-pump")})` : pwName(s.name), `${p.top_up === s.name ? "0-" : ""}${pwAmount(s.per_sec)}/s`)));
  el("pwNeedsBox").classList.toggle("folded", !p.supplies.length);
  el("pwStart").replaceChildren(...Object.entries(p.first_start).map(([name, n]) => name === "electricity_mw"
    ? pwRow("medium-electric-pole", t("pw_first_power"), pwMw(n)) : pwRow(name, pwName(name), fmtNum(n))));
  el("pwStartBox").classList.toggle("folded", !Object.keys(p.first_start).length);
  el("pwNote").textContent = POWER.gear.kind === "fuel" ? t("pw_fuel_note") : p.kind === "fuel" ? [p.copies > 1 ? fill(t("pw_fac_copies"), {n: p.copies}) : t("pw_fac_note"), p.own_mw ? t("pw_fac_apart") : "", p.for_oil ? t("pw_fac_oil") : "", p.stock ? t("pw_fac_chests") : ""].join(" ").trim()
    : p.surplus ? t(p.top_up ? "pw_burn_note_top" : "pw_burn_note") : p.kind !== "solar" ? t(`pw_${p.kind}_note`) : [fill(t("pw_sun_note"), {p: t("planet_on")[p.planet]}), p.planet === "fulgora" ? t("pw_rods") : ""].join(" ").trim();
  el("pwPartsName").textContent = t("pw_parts");
  el("pwCounts").replaceChildren(...Object.entries(p.counts).sort((a, b) => b[1] - a[1]).map(([name, n]) => pwRow(name, pwName(name), fmtNum(n))));
  el("pwSaid").textContent = !c ? "" : c.ok && p.kind === "fuel" ? fill(t(c.passed ? c.stock_minutes ? "pw_fac_ok_stock" : "pw_fac_ok" : "pw_low"), {a: `${fmtNum(c.real, 2)}/s`, b: `${fmtNum(c.planned, 2)}/s`, n: c.stock_minutes ? fmtNum(c.stock_minutes, 0) : ""}) : c.ok ? fill(t(c.passed ? "pw_ok" : "pw_low"), {a: pwMw(c.real_mw), b: pwMw(c.planned_mw)}) : `${t("ow_err")} ${c.error}`;
  el("pwSaid").classList.toggle("warn", !!c && c.ok && !c.passed);
  el("pwSaid").classList.toggle("bad", !!c && !c.ok);
  el("pwSaid").setAttribute("role", c && !c.ok ? "alert" : "status");
}

// Lightning has no drawing: islands are irregular, so the page only counts
function powerSum(p) {
  const n = p.needs, line = (icon, value, text) => {
    const li = document.createElement("li"), b = document.createElement("b"), s = document.createElement("span");
    b.textContent = value; s.textContent = text; li.append(makeIcon(icon), b, s);
    return li;
  }, list = document.createElement("ul"), note = document.createElement("p");
  list.append(line("medium-electric-pole", pwMw(p.planned_mw), t("pw_lt_gives")), line("accumulator", fmtNum(n.accumulators), `${pwName("accumulator")}. ${t("pw_lt_charge")} ${t("pw_lt_empty")}: ${fill(t("pw_minutes"), {n: fmtNum(Math.max(1, Math.ceil(n.days_to_charge * 3)))})}`),  // a day of Fulgora: 3 minutes
    line(n.attractor, fmtNum(n.attractors), `${pwName(n.attractor)}, ${fill(t("pw_lt_apart"), {n: n.spacing_tiles})}`));
  note.textContent = t("pw_lightning_note");
  el("pwSum").replaceChildren(list, note);
}

const pwAsk = () => { const g = POWER.gear; if (g.kind === "fuel") return {kind: "fuel", belt: g.fullBelt, belts: g.belts, module: g.factory.module, beacon: g.factory.beacon}; if (pwSurplus()) return {kind: "heating", surplus: g.burn.items, top_up: g.burn.top, mw: g.mw.burn, fuel: g.burn.fuel}; return {kind: g.kind, mw: g.mw[g.kind], fuel: g.kind === "heating" ? g.towerFuel : g.fuel, collector: g.collector, belt: g.belt, roboports: g.roboports, planet: g.planet, block: g.block, row: g.row,
  ...(pwMakesFuel() ? {factory: {module: g.factory.module, beacon: g.factory.beacon, minutes: g.factory.minutes, own_power: g.factory.own_power}} : {})}; };
function pwRangeOk() { el("pwRange").classList.remove("bad"); markInvalid(el("pwMw"), false); markInvalid(el("pwAcc"), false); }
function pwSay(text, bad = false) { sayError(el("pwStatus"), el("pwError"), text, bad); }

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
  } catch (e) { if (no === POWER.ask) { powerRender(); pwSay(pwSurplus() && !pwBurnGood() ? t("pw_burn_bad") : `${t("ow_err")} ${e.message}`, true); } }
  if (no === POWER.ask) pwWait(false);
}

let pwTimer = 0;
function powerSoon() { pwWait(true); clearTimeout(pwTimer); pwTimer = setTimeout(powerBuild, 250); keepSoon(); }
function powerWant(value, chosen = false) {
  const g = POWER.gear, [low, high] = pwLimits(), n = calculate(value, MW_UNITS);
  const good = n !== null && n >= low && n <= high;
  el("pwRange").classList.toggle("bad", !good);
  markInvalid(el("pwMw"), !good);
  if (!good || g.mw[pwSort()] === n && !chosen) return;
  g.mw[pwSort()] = n;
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
  pwRangeOk();
  if (POWER.gear.kind !== "fuel") el("pwMw").value = POWER.gear.mw[pwSort()];
  powerFace(); powerSoon();
};
for (const b of document.querySelectorAll("#pwBurn .pw-kind")) b.onclick = () => {
  const on = b.dataset.burn === "1";
  if (POWER.gear.burn.on === on) return;
  POWER.gear.burn.on = on; pwFit();
  pwRangeOk(); el("pwMw").value = POWER.gear.mw[pwSort()];
  powerFace(); powerSoon();
};
el("pwBurnTop").onchange = () => { POWER.gear.burn.top = el("pwBurnTop").checked; powerFace(); powerSoon(); };
el("pwMw").oninput = () => powerWant(el("pwMw").value);
el("pwAcc").oninput = () => {
  const n = calculate(el("pwAcc").value), mw = n === null ? 0 : pwMwFrom(n), good = mw >= PW_LIMITS.lightning[0] && mw <= PW_LIMITS.lightning[1];
  el("pwRange").classList.toggle("bad", !good);
  markInvalid(el("pwAcc"), !good);
  if (good) { POWER.gear.mw.lightning = mw; powerFace(); powerSoon(); }
};
el("pwAcc").onblur = () => { pwRangeOk(); el("pwAcc").value = pwAccFor(POWER.gear.mw.lightning); };
el("pwMw").onblur = () => { pwRangeOk(); el("pwMw").value = POWER.gear.mw[pwSort()]; };
el("pwFuel").onchange = () => { if (pwSurplus()) POWER.gear.burn.fuel = el("pwFuel").value; else POWER.gear[POWER.gear.kind === "heating" ? "towerFuel" : "fuel"] = el("pwFuel").value; pwFit(); powerFace(); powerSoon(); };
el("pwCol").onchange = () => { POWER.gear.collector = el("pwCol").checked; powerSoon(); };
el("pwBelt").onchange = () => { POWER.gear[POWER.gear.kind === "fuel" ? "fullBelt" : "belt"] = el("pwBelt").value; pwFit(); powerFace(); powerSoon(); };
el("pwRow").oninput = () => {
  const g = POWER.gear, n = Number(el("pwRow").value);
  g.longest = false;
  g.row = n >= pwRowMost(g.fuel, g.belt) ? 0 : n;  // all the way: as long as the belt allows, also after a change of belt
  powerFace(); powerSoon();
};
el("pwKindTip").onclick = () => openTips(PW_KIND_TIP[POWER.gear.kind]);
el("pwUseTip").onclick = () => openTips("nuclear_size");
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
el("pwPlanet").onchange = () => { POWER.gear.planet = el("pwPlanet").value; pwFit(); pwRangeOk(); powerFace(); powerSoon(); };
el("pwByPower").onchange = () => { POWER.gear.block = el("pwByPower").checked ? 0 : 1; powerFace(); powerSoon(); };
el("pwRobo").onchange = () => { POWER.gear.roboports = el("pwRobo").checked; powerSoon(); };
el("pwVerify").onclick = powerVerify;
el("pwStop").onclick = powerStop;
el("pwCopy").onclick = () => copyText(el("pwCopy"), () => POWER.built && pwShown().blueprint);

for (const i of document.querySelectorAll("#dlgOwnTab [data-icon], #pwKind [data-icon], #pwPart [data-icon], #pwBurn [data-icon]")) i.replaceWith(makeIcon(i.dataset.icon));
const powerWords = () => { powerFace(); powerRender(); };  // after a change of language
powerWords();

// A product that has a generator of its own here: the production line says so when it is picked. Not the one from ammonia:
// that is for Aquilo, and the generator takes light oil.
const OWN_TAB = ["solid-fuel-from-petroleum-gas", "solid-fuel-from-light-oil", "solid-fuel-from-heavy-oil"];
// Only for solid fuel alone: with other products on the line the generator would not make those
function offerOwnTab(recipe) { if (OWN_TAB.includes(recipe) && !moreProducts.length) openDlg("dlgOwnTab"); }
// The window comes only with a click on the list. A product brought back by the page itself (last time's, a saved one, a link) has this note
function noteOwnTab(recipe) {
  const on = OWN_TAB.includes(recipe) && !moreProducts.length;
  el("ownTabNote").classList.toggle("on", on);
  el("btnOwnTabNote").tabIndex = on ? 0 : -1;
}
// The fewest full belts that carry so many a second, of the slowest belt that does it
function pwBeltsFor(rate) {
  const all = PW_FULL.flatMap(n => [...el("pwBelt").options].map(o => ({belts: n, belt: o.value, gives: n * PW_BELTS[o.value]})));
  return all.find(x => x.gives >= rate - 1e-6) || all.at(-1);
}
el("btnOwnTab").onclick = el("btnOwnTabNote").onclick = () => {
  const to = pwBeltsFor(rateNow);
  Object.assign(POWER.gear, {kind: "fuel", belts: to.belts, fullBelt: to.belt});
  pickMode("power");  // closes this window too
  powerFace(); powerSoon();
};
