// Balancers of belts: how many belts come in and how many go out, the drawing at once, copy it.
// Every layout comes from a file made beforehand and was seen working in Factorio (/api/balancers/...).
// The drawing is the canvas of the production line, lent as in the power plants (lendStage).

const BL_GOALS = ["area", "narrow", "short"];
const BL = {options: null, built: null, ask: 0, gear: {n: 4, m: 4, tier: "transport-belt", goal: "area", unlimited: false}};

const balancersShown = () => document.body.classList.contains("mode-balancers");

function blTake(kept) {
  if (!kept || typeof kept !== "object") return;
  const g = BL.gear, side = x => Number.isInteger(x) && x >= 1 && x <= 10;
  if (side(kept.n)) g.n = kept.n;
  if (side(kept.m)) g.m = kept.m;
  if (Object.hasOwn(PW_BELTS, kept.tier)) g.tier = kept.tier;
  if (BL_GOALS.includes(kept.goal)) g.goal = kept.goal;
  if (typeof kept.unlimited === "boolean") g.unlimited = kept.unlimited;
}
blTake(PREFS.balancers);
const balancersPrefs = () => BL.gear;

const blHas = (n, m) => !!BL.options && Object.hasOwn(BL.options.pairs, `${n}-${m}`);
const blSay = (text, bad = false) => sayError(el("blStatus"), el("blError"), text, bad);

function blChoice(box, values, chosen, label, why, pick) {
  // The buttons are made once and then only changed, so that the chosen one can fade from one to another
  if (box.children.length !== values.length) {
    box.replaceChildren(...values.map(value => {
      const b = document.createElement("button");
      b.type = "button"; b.className = "pw-kind"; b.dataset.value = value;
      return b;
    }));
  }
  values.forEach((value, k) => {
    const b = box.children[k], on = value === chosen;
    b.textContent = label(value);
    b.classList.toggle("active", on); b.setAttribute("aria-pressed", String(on));
    offFor(b, why(value));
    b.onclick = () => { if (BL.gear && !b.disabled && b.getAttribute("aria-disabled") !== "true") pick(value); };
  });
}

function blSet(key, value) {
  const g = BL.gear;
  if (g[key] === value) return;
  g[key] = value;
  // Another number of entries may have no balancer to the exits chosen before: take the nearest that has one
  if (key === "n" && !blHas(value, g.m)) {
    const near = [...Array(10).keys()].map(k => k + 1).filter(m => blHas(value, m)).sort((a, b) => Math.abs(a - g.m) - Math.abs(b - g.m));
    if (near.length) g.m = near[0];
  }
  keepSoon();
  blBuild();
}

function blFace() {
  const g = BL.gear, sides = [...Array(10).keys()].map(k => k + 1);
  blChoice(el("blIn"), sides, g.n, String, n => BL.options && !sides.some(m => blHas(n, m)) ? "why_bl_none" : "", n => blSet("n", n));
  blChoice(el("blOut"), sides, g.m, String, m => BL.options && !blHas(g.n, m) ? "why_bl_none" : "", m => blSet("m", m));
  blChoice(el("blGoal"), BL_GOALS, g.goal, goal => t(`bl_goal_${goal}`), () => "", goal => blSet("goal", goal));
  for (const o of el("blBelt").options) o.textContent = listName(o.value);
  el("blBelt").value = g.tier;
  el("blFull").checked = g.unlimited;
  offFor(el("blFull"), BL.options && blHas(g.n, g.m) && !BL.options.pairs[`${g.n}-${g.m}`] ? "why_bl_full" : "");
}

function blRender() {
  const got = BL.built;
  el("blResult").classList.toggle("hidden", !got);
  el("blEmpty").classList.toggle("hidden", !!got);
  if (!got) return;
  el("blKpis").replaceChildren(
    owLine(t("bl_size"), `${got.across}×${got.along}`, t("bl_size_d")),
    owLine(t("bl_splitters"), fmtNum(got.splitters)));
  el("blNote").textContent = got.unlimited ? t("bl_full_yes") : fill(t("bl_full_no"), {a: `${Math.round(got.worst * 100)}%`});
}

function balancersStage(fit) {
  if (BL.built && balancersShown()) lendStage("blStageSlot", BL.built.view, fit);
}

async function blBuild() {
  const no = ++BL.ask, g = BL.gear;
  // "full flow whatever is blocked" may not exist for this pair: then it does not count, but stays chosen for the next one
  const unlimited = g.unlimited && !!BL.options?.pairs[`${g.n}-${g.m}`];
  blFace();
  if (!blHas(g.n, g.m)) { BL.built = null; blSay(t("why_bl_none")); blRender(); el("blStageSlot").classList.add("stale"); return; }
  try {
    const got = await mlPost("/api/balancers/build", {n: g.n, m: g.m, tier: g.tier, goal: g.goal, unlimited});
    if (no !== BL.ask) return;  // something else was chosen meanwhile
    BL.built = got;
    blSay("");
    el("blStageSlot").classList.remove("stale");
    blRender(); balancersStage(true);
  } catch (e) {
    if (no !== BL.ask) return;
    BL.built = null; blRender(); el("blStageSlot").classList.add("stale");
    blSay(`${t("ow_err")} ${e.message}`, true);
  }
}

async function balancersOpen() {
  blFace();
  if (!BL.options) {
    try {
      const r = await fetch("/api/balancers/options");
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      BL.options = await r.json();
    } catch (e) { blSay(`${t("ow_err")} ${e.message}`, true); return; }
  }
  if (!balancersShown()) return;
  if (BL.built) { blFace(); blRender(); balancersStage(true); } else blBuild();
}

el("blBelt").onchange = () => blSet("tier", el("blBelt").value);
el("blFull").onchange = () => blSet("unlimited", el("blFull").checked);
el("blCopy").onclick = () => copyText(el("blCopy"), () => BL.built && BL.built.blueprint);

// Hook into the mode picker, the saved mode and the language switcher (as upgrades.js does)
const blOtherModes = pickMode;
pickMode = function (mode) {
  const on = mode === "balancers";
  blOtherModes(on ? "line" : mode);
  document.body.classList.toggle("mode-balancers", on);
  el("balancersView").classList.toggle("hidden", !on);
  if (!on) return;
  document.body.classList.add("mode-mall", "mode-own");  // no bars of the production line, a panel on the left
  el("btnModeName").textContent = t("md_balancers");
  balancersOpen();
  keepSoon();
};
const blOtherPrefs = mallPrefs;
mallPrefs = () => balancersShown() ? {...blOtherPrefs(), mode: "balancers"} : blOtherPrefs();
const blLang = setLang;
setLang = async function (lang) {
  await blLang(lang);
  if (balancersShown()) el("btnModeName").textContent = t("md_balancers");
  blFace(); blRender();
};
