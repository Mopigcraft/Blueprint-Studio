// Space platform: pick how much space science a minute, see the whole platform, measure it in the game, copy it.
// The drawing is the canvas of the production line, lent as in the power plants (lendStage in power.js).

const PF_SIZES = [45, 75];
const PLATFORM = {built: null, check: null, busy: false, ask: 0, gear: {spm: 45}};
(() => { const kept = PREFS.platform; if (kept && PF_SIZES.includes(kept.spm)) PLATFORM.gear.spm = kept.spm; })();
let platformPrefs = () => PLATFORM.gear;

function platformOpen() {
  platformFace();
  if (PLATFORM.built) platformStage(true); else platformBuild();
}
function platformStage(fit) {
  if (PLATFORM.built && document.body.classList.contains("mode-platform")) lendStage("pfStageSlot", PLATFORM.built.view, fit);
}

function platformFace() {
  el("pfSizes").replaceChildren(...PF_SIZES.map(n => {
    const b = document.createElement("button"), on = PLATFORM.gear.spm === n;
    b.type = "button"; b.className = "om-btn"; b.textContent = fill(t("pf_per_min"), {n: fmtNum(n)});
    b.classList.toggle("active", on); b.setAttribute("aria-pressed", String(on)); b.dataset.spm = n;
    b.onclick = () => {
      if (PLATFORM.gear.spm === n) return;
      PLATFORM.gear.spm = n; platformFace(); el("pfSizes").querySelector(`[data-spm="${n}"]`).focus(); keepSoon(); platformBuild();
    };
    return b;
  }));
  el("pfVerify").classList.toggle("hidden", noGame());
  offFor(el("pfVerify"), PLATFORM.busy ? "why_busy" : !PLATFORM.built ? "why_no_layout" : "", PLATFORM.busy ? "pfStop" : "");
  offFor(el("pfCopy"), !PLATFORM.built ? "why_no_layout" : "");
  el("pfStop").classList.toggle("hidden", !PLATFORM.busy);
}

function platformRender() {
  const p = PLATFORM.built, c = PLATFORM.check;
  el("pfResult").classList.toggle("hidden", !p);
  el("pfEmpty").classList.toggle("hidden", !!p);
  if (!p) return;
  el("pfKpis").replaceChildren(
    owLine(t("pf_gives"), fill(t("pf_per_min"), {n: fmtNum(c && c.ok ? c.real : p.planned_per_min, c && c.ok ? 1 : 0)}), t(c && c.ok ? "ow_by_game" : "pw_planned")),
    owLine(t("ow_size"), `${p.width}×${p.height}`, `${fmtNum(p.foundation)} × ${pwName("space-platform-foundation")}`),
    owLine(t("pf_rockets"), fmtNum(p.rockets), t("pf_rockets_d")));
  el("pfSend").replaceChildren(...Object.entries({"space-platform-starter-pack": 1, ...p.materials}).map(([name, n]) => pwRow(name, pwName(name), fmtNum(n))));
  el("pfSaid").textContent = !c ? "" : c.ok ? fill(t(c.passed ? "pf_ok" : "pf_low"), {a: fmtNum(c.real, 1), b: fmtNum(c.planned)}) : `${t("ow_err")} ${c.error}`;
  el("pfSaid").classList.toggle("warn", !!c && c.ok && !c.passed);
  el("pfSaid").classList.toggle("bad", !!c && !c.ok);
  el("pfSaid").setAttribute("role", c && !c.ok ? "alert" : "status");
}

function pfSay(text, bad = false) { sayError(el("pfStatus"), el("pfError"), text, bad); }
function pfWait(on) {  // the line that asks to choose gives way to the wheel
  el("pfWait").classList.toggle("on", on); el("pfStageSlot").setAttribute("aria-busy", String(on));
  el("pfEmpty").classList.toggle("hidden", on || !!PLATFORM.built);
}

async function platformBuild() {
  const no = ++PLATFORM.ask;
  PLATFORM.built = null; PLATFORM.check = null;
  if (PLATFORM.busy) platformStop();
  platformFace(); pfWait(true);
  try {
    const got = await mlPost("/api/platform/build", PLATFORM.gear);
    if (no !== PLATFORM.ask) return;  // something else was chosen meanwhile
    got.view.foundation = got.tiles;  // drawn under everything, see below
    PLATFORM.built = got;
    pfSay("");
    platformRender(); platformFace(); platformStage(true);
  } catch (e) { if (no === PLATFORM.ask) { platformRender(); pfSay(`${t("ow_err")} ${e.message}`, true); } }
  if (no === PLATFORM.ask) pfWait(false);
}

async function platformVerify() {
  if (!PLATFORM.built || PLATFORM.busy) return;
  const no = PLATFORM.ask;
  PLATFORM.busy = true; PLATFORM.check = null;
  platformFace(); platformRender();
  const bar = el("pfBar").firstElementChild;
  bar.style.width = "0"; el("pfBar").classList.add("on");
  const still = gameClock("platform", (text, share) => { pfSay(`${t("pf_checking")} ${text}`); bar.style.width = `${share * 100}%`; });
  let check;
  try { check = await mlPost("/api/platform/verify", PLATFORM.gear); } catch (e) { check = {ok: false, error: e.message}; }
  still();
  PLATFORM.busy = false;
  el("pfBar").classList.remove("on");
  pfSay("");
  if (no === PLATFORM.ask && check.error !== "stopped") PLATFORM.check = check;
  platformFace(); platformRender();
}
const platformStop = () => mlPost("/api/platform/verify/stop", {}).catch(() => {});

el("pfVerify").onclick = platformVerify;
el("pfStop").onclick = platformStop;
el("pfCopy").onclick = () => copyText(el("pfCopy"), () => PLATFORM.built && PLATFORM.built.blueprint);
const platformWords = () => { platformFace(); platformRender(); };  // after a change of language
platformWords();

// A platform is not a rectangle: space where the drawing has no foundation, and the foundation tile by tile under it
const worldBefore = drawWorld;
drawWorld = function (ctx, ...rest) {
  const {v, cols, rows} = bpState;
  if (v.foundation) {
    ctx.save();
    ctx.fillStyle = skin("d-ground"); ctx.fillRect(0, 0, cols * BP_CELL, rows * BP_CELL);
    ctx.fillStyle = skin("line-strong"); ctx.globalAlpha = .45;
    for (const [x, y] of v.foundation) ctx.fillRect(x * BP_CELL, y * BP_CELL, BP_CELL, BP_CELL);
    ctx.restore();
  }
  worldBefore(ctx, ...rest);
};

// The mode itself: mall.js switches the four others, this adds the fifth around it
const platformShown = () => document.body.classList.contains("mode-platform");
const otherModes = pickMode;
pickMode = function (mode) {
  const platform = mode === "platform";
  otherModes(platform ? "line" : mode);  // for the platform everything else is put away first
  document.body.classList.toggle("mode-platform", platform);
  el("platformView").classList.toggle("hidden", !platform);
  if (!platform) return;
  document.body.classList.add("mode-mall", "mode-own");  // no bars of the production line, a panel on the left
  el("btnModeName").textContent = t("md_platform");
  platformOpen();
  keepSoon();
};
const otherPrefs = mallPrefs;
mallPrefs = () => platformShown() ? {...otherPrefs(), mode: "platform"} : otherPrefs();
const langBefore = setLang;
setLang = async function (lang) {
  await langBefore(lang);
  if (platformShown()) el("btnModeName").textContent = t("md_platform");
  platformWords();
};
