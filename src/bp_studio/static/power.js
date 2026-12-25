// Power plants: choose the kind and the megawatts, see the whole plant at once, measure it in the game, copy it.
// The drawing is the canvas of the production line, lent as in the mall (MALL_STAGE).

const PW_KINDS = ["steam", "solar", "nuclear", "fusion"];
const PW_SIZES = {steam: [20, 40, 100], solar: [5, 10, 40], nuclear: [480, 1120, 5000], fusion: [450, 1200, 5000]};
const PW_LIMITS = {steam: [1, 500], solar: [1, 150], nuclear: [10, 20000], fusion: [25, 20000]};
const PW_BELTS = {"transport-belt": 15, "fast-transport-belt": 30, "express-transport-belt": 45};  // things per second
const PW_PUMP = 1200;  // water per second from one offshore pump
// The same sum as steam_block_mw in power_plants.py: what one belt of fuel feeds, at most 100 boilers in a row
const pwBlockMw = (fuel, belt) => 3.6 * Math.min(100, Math.floor(PW_BELTS[belt] * .9 * (fuel === "coal" ? 4 : 12) / 3.6 + 1e-9));
const POWER = {built: null, check: null, busy: false, ask: 0, error: "",
  gear: {kind: "steam", mw: {steam: 40, solar: 10, nuclear: 480, fusion: 1000}, fuel: "coal", belt: "transport-belt", roboports: false}};
(() => {
  const kept = PREFS.power;
  if (!kept || typeof kept !== "object") return;
  if (PW_KINDS.includes(kept.kind)) POWER.gear.kind = kept.kind;
  if (["coal", "solid-fuel"].includes(kept.fuel)) POWER.gear.fuel = kept.fuel;
  if (Object.hasOwn(PW_BELTS, kept.belt)) POWER.gear.belt = kept.belt;
  if (typeof kept.roboports === "boolean") POWER.gear.roboports = kept.roboports;
  for (const k of PW_KINDS) if (kept.mw && kept.mw[k] >= PW_LIMITS[k][0] && kept.mw[k] <= PW_LIMITS[k][1]) POWER.gear.mw[k] = Number(kept.mw[k]);
})();
const powerPrefs = () => POWER.gear;
const pwName = n => GAME_NAMES[n] || pretty(n);
const pwMw = x => `${fmtNum(x, x >= 100 ? 0 : 1)} MW`;
const pwAmount = x => fmtNum(x, x >= 10 ? 0 : x >= 1 ? 1 : 4);

function powerOpen() {
  powerFace();
  if (POWER.built) powerStage(true); else powerBuild();
}

function powerStage(fit) {
  const stage = document.querySelector("main.stage"), view = POWER.built && POWER.built.view;
  if (!view || !document.body.classList.contains("mode-power")) return;
  if (!MALL_STAGE.home) MALL_STAGE.home = {parent: stage.parentElement, next: stage.nextElementSibling};
  if (!MALL_STAGE.on) {
    MALL_STAGE.saved = {bpState, panX, panY, scale, worldW, worldH};
    MALL_STAGE.on = true;
    el("pwStageSlot").append(stage);
  }
  MALL_STAGE.shown = view;
  drawSvg(view, fit);
}

function powerFace() {
  const g = POWER.gear, [low, high] = PW_LIMITS[g.kind];
  for (const b of document.querySelectorAll("#pwKind .pw-kind")) {
    const on = b.dataset.kind === g.kind;
    b.classList.toggle("active", on); b.setAttribute("aria-pressed", String(on));
  }
  el("pwKindWhat").textContent = t(`pw_${g.kind}_d`);
  if (document.activeElement !== el("pwMw")) el("pwMw").value = g.mw[g.kind];
  el("pwRange").textContent = fill(t("pw_range"), {a: fmtNum(low), b: fmtNum(high)});
  el("pwSizes").replaceChildren(...PW_SIZES[g.kind].map(n => {
    const b = document.createElement("button");
    b.type = "button"; b.className = "om-btn"; b.textContent = pwMw(n);
    b.classList.toggle("active", g.mw[g.kind] === n); b.setAttribute("aria-pressed", String(g.mw[g.kind] === n));
    b.onclick = () => { el("pwMw").value = n; powerWant(n); };
    return b;
  }));
  el("pwFuelBox").classList.toggle("folded", g.kind !== "steam");
  el("pwBeltBox").classList.toggle("folded", g.kind !== "steam");
  el("pwRoboBox").classList.toggle("folded", g.kind !== "solar");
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
  el("pwNote").textContent = t(`pw_${p.kind}_note`);
  el("pwCounts").replaceChildren(...Object.entries(p.counts).sort((a, b) => b[1] - a[1]).map(([name, n]) => pwRow(name, pwName(name), fmtNum(n))));
  el("pwSaid").textContent = !c ? "" : c.ok ? fill(t(c.passed ? "pw_ok" : "pw_low"), {a: pwMw(c.real_mw), b: pwMw(c.planned_mw)}) : `${t("ow_err")} ${c.error}`;
  el("pwSaid").classList.toggle("warn", !!c && !c.passed);
}

const pwAsk = () => { const g = POWER.gear; return {kind: g.kind, mw: g.mw[g.kind], fuel: g.fuel, belt: g.belt, roboports: g.roboports}; };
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
  const g = POWER.gear, [low, high] = PW_LIMITS[g.kind], n = Number(String(value).replace(",", "."));
  const good = Number.isFinite(n) && n >= low && n <= high;
  el("pwRange").classList.toggle("bad", !good);
  if (!good || g.mw[g.kind] === n) return;
  g.mw[g.kind] = n;
  powerFace(); powerSoon();
}

async function powerVerify() {
  if (!POWER.built || POWER.busy) return;
  const no = POWER.ask;
  POWER.busy = true; POWER.check = null;
  powerFace(); powerRender(); pwSay(t("pw_checking"));
  el("pwBar").classList.add("on");
  let check;
  try { check = await mlPost("/api/power/verify", pwAsk()); } catch (e) { check = {ok: false, error: e.message}; }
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
el("pwBelt").onchange = () => { POWER.gear.belt = el("pwBelt").value; powerSoon(); };
el("pwRobo").onchange = () => { POWER.gear.roboports = el("pwRobo").checked; powerSoon(); };
el("pwVerify").onclick = powerVerify;
el("pwStop").onclick = powerStop;
el("pwCopy").onclick = () => copyText(el("pwCopy"), () => POWER.built && POWER.built.blueprint);

for (const i of document.querySelectorAll("#pwKind [data-icon]")) i.replaceWith(makeIcon(i.dataset.icon));
const powerWords = () => { powerFace(); powerRender(); };  // after a change of language
powerWords();

// The first opening of the page starts with the choice of mode; later the page opens in the mode it was left in
el("btnModeName").textContent = t("md_line");
if (PREFS.mall && ["mall", "line", "own", "power"].includes(PREFS.mall.mode)) pickMode(PREFS.mall.mode);
else showModePick();
