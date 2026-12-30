// Cargo ship: the second part of the space platform mode. Pick one of the five straight routes and the cargo bays,
// see the ship and copy it. The drawing is shared with the science platform (platforms.js).

const SH_BAYS = [0, 2, 4, 6, 8];
const SH_ROUTES = [["nauvis", "fulgora"], ["nauvis", "vulcanus"], ["nauvis", "gleba"], ["vulcanus", "gleba"], ["gleba", "fulgora"]];
const SHIP = {built: null, ask: 0, kind: "science", route: 0, bays: 0};
(() => {
  const kept = PREFS.platform || {};
  if (kept.kind === "ship") SHIP.kind = "ship";
  if (SH_ROUTES[kept.route]) SHIP.route = kept.route;
  if (SH_BAYS.includes(kept.bays)) SHIP.bays = kept.bays;
})();

const shipShown = () => platformShown() && SHIP.kind === "ship";

function shipFace() {
  const ship = SHIP.kind === "ship";
  for (const b of document.querySelectorAll("#pfKind .pw-kind")) {
    const on = b.dataset.kind === SHIP.kind;
    b.classList.toggle("active", on); b.setAttribute("aria-pressed", String(on));
  }
  el("pfScience").classList.toggle("hidden", ship);
  el("shipPanel").classList.toggle("hidden", !ship);
  document.body.classList.toggle("mode-ship", shipShown());
  el("pfStageSlot").setAttribute("aria-label", t(ship ? "sh_drawing" : "pf_drawing"));
  el("shRoutes").replaceChildren(...SH_ROUTES.map((pair, i) => {
    const b = document.createElement("button"), on = SHIP.route === i, words = document.createElement("span");
    b.type = "button"; b.className = "pw-kind"; b.dataset.route = i;
    b.classList.toggle("active", on); b.setAttribute("aria-pressed", String(on));
    words.textContent = pair.map(pwName).join(" – ");
    b.append(makeIcon(pair[0]), makeIcon(pair[1]), words);
    b.onclick = () => shipChoose("route", i, `#shRoutes [data-route="${i}"]`);
    return b;
  }));
  el("shBays").replaceChildren(...SH_BAYS.map(n => {
    const b = document.createElement("button"), on = SHIP.bays === n;
    b.type = "button"; b.className = "om-btn"; b.textContent = fmtNum(n); b.dataset.bays = n;
    b.classList.toggle("active", on); b.setAttribute("aria-pressed", String(on));
    b.onclick = () => shipChoose("bays", n, `#shBays [data-bays="${n}"]`);
    return b;
  }));
  offFor(el("shCopy"), !SHIP.built ? "why_no_layout" : "");
}

function shipChoose(what, value, again) {
  if (SHIP[what] === value) return;
  SHIP[what] = value; shipFace(); document.querySelector(again).focus(); keepSoon(); shipBuild();
}

// What a player has to have researched: the names come from the game, the level from the flights that were measured
function shResearch() {
  const tech = (key, english) => GAME_NAMES[`tech:${key}`] || english;
  const rows = [
    ["gun-turret", `${tech("physical-projectile-damage", t("sh_damage"))} 5`, t("sh_at_least")],
    ["firearm-magazine", `${tech("weapon-shooting-speed", t("sh_speed"))} 5`, t("sh_at_least")],
    ["efficiency-module-2", pwName("efficiency-module-2"), ""],
    ["bulk-inserter", pwName("bulk-inserter"), ""],
    ...SH_ROUTES[SHIP.route].filter(p => p !== "nauvis").map(p => [p, pwName(p), t("sh_planet")]),
  ];
  el("shResearch").replaceChildren(...rows.map(([icon, name, note]) => pwRow(icon, name, note)));
}

function shipRender() {
  const p = SHIP.built;
  el("shResult").classList.toggle("hidden", !p);
  if (shipShown()) el("pfEmpty").classList.toggle("hidden", !!p);
  if (!p) return;
  el("shKpis").replaceChildren(
    owLine(t("sh_free"), fmtNum(p.free_slots), fill(t("sh_of"), {n: fmtNum(p.slots)})),
    owLine(t("ow_size"), `${p.width}×${p.height}`, `${fmtNum(p.foundation)} × ${pwName("space-platform-foundation")}`),
    owLine(t("pf_rockets"), fmtNum(p.rockets), t("pf_rockets_d")));
  el("shSlots").textContent = fill(t("sh_slots"), {n: fmtNum(p.free_slots)});
  el("shMeasured").textContent = fill(t([2, 4, 6].includes(p.cargo_bays) ? "sh_measured_not" : "sh_measured"), {date: new Date(2026, 11, 28).toLocaleDateString(numLocale()), version: "2.1.28"});
  shResearch();
  el("shSend").replaceChildren(...Object.entries({"space-platform-starter-pack": 1, ...p.materials}).map(([name, n]) => pwRow(name, pwName(name), fmtNum(n))));
}

function shipStage(fit) {
  if (SHIP.built && shipShown()) lendStage("pfStageSlot", SHIP.built.view, fit);
}

async function shipBuild() {
  const no = ++SHIP.ask;
  SHIP.built = null; shipFace(); shipRender(); pfWait(true);
  try {
    const got = await mlPost("/api/ship/build", {cargo_bays: SHIP.bays, route: SH_ROUTES[SHIP.route]});
    if (no !== SHIP.ask) return;  // something else was chosen meanwhile
    got.view.foundation = got.tiles;
    SHIP.built = got;
    pfSay("");
    shipFace(); shipRender(); shipStage(true);
  } catch (e) { if (no === SHIP.ask) pfSay(`${t("ow_err")} ${e.message}`, true); }
  if (no === SHIP.ask) pfWait(false);
}

for (const b of document.querySelectorAll("#pfKind .pw-kind")) b.onclick = () => {
  if (SHIP.kind === b.dataset.kind) return;
  SHIP.kind = b.dataset.kind; keepSoon(); pfSay("");
  if (SHIP.kind === "ship") { if (PLATFORM.busy) platformStop(); shipFace(); shipRender(); if (SHIP.built) shipStage(true); else shipBuild(); }
  else { SHIP.ask++; pfWait(false); shipFace(); platformRender(); platformOpen(); }
};
for (const i of document.querySelectorAll("#pfKind [data-icon]")) i.replaceWith(makeIcon(i.dataset.icon));
el("shCopy").onclick = () => copyText(el("shCopy"), () => SHIP.built && SHIP.built.blueprint);

const scienceWait = pfWait;
pfWait = function (on) {
  scienceWait(on);
  if (shipShown()) el("pfEmpty").classList.toggle("hidden", on || !!SHIP.built);
};

// The science platform keeps doing its own things; with the ship chosen they must not draw over it
const scienceOpen = platformOpen;
platformOpen = function () {
  shipFace();
  if (SHIP.kind !== "ship") return scienceOpen();
  shipRender();
  if (SHIP.built) shipStage(true); else shipBuild();
};
const scienceRender = platformRender;
platformRender = function () {
  scienceRender();
  if (shipShown()) el("pfEmpty").classList.toggle("hidden", !!SHIP.built);
};
const scienceStage = platformStage;
platformStage = function (fit) { if (SHIP.kind === "ship") shipStage(fit); else scienceStage(fit); };
const shipOtherModes = pickMode;
pickMode = function (mode) { shipOtherModes(mode); if (mode !== "platform") document.body.classList.remove("mode-ship"); };
const sciencePrefs = platformPrefs;
platformPrefs = () => ({...sciencePrefs(), kind: SHIP.kind, route: SHIP.route, bays: SHIP.bays});
const shipLang = setLang;
setLang = async function (lang) { await shipLang(lang); shipFace(); shipRender(); };
shipFace(); shipRender();
