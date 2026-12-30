// The settings kept by the app and the welcome at the first opening, then what happens when a search ends.
// ---- Settings: everything the reader chose, kept by the app in one file ----
const SOURCES = ["selIron", "selCopper", "selWater", "selOil", "selPlastic"];
// name in the file -> field of the page
const FIELDS = {
  modules: "selModules", panels: "chkSignposts", lamps: "chkLamps", roboports: "chkRoboports", weaving: "chkWeaving", stacked: "chkStacked", long_shapes: "chkLong", auto_test: "chkAutoOracle", auto_save: "chkAutoSave", patience: "selPatience", limit: "selLimit", book: "chkBook",
  sound: "chkSound", notify: "chkNotify", tab_title: "chkTitle", ask_leave: "chkLeave", motion: "selMotion", wheel: "rngWheel", wheel_flip: "chkWheelFlip", auto_fit: "chkAutoFit", saves_sort: "selSaveSort", only_unlocked: "chkUnlocked", remember: "chkRemember",
  heating: "selHeating",
};
const valueOf = id => el(id).type === "checkbox" ? el(id).checked : el(id).value;
function pick(id, value) {
  const n = el(id);
  if (n.type === "checkbox") { if (typeof value === "boolean") n.checked = value; }
  else if (n.tagName === "SELECT" ? [...n.options].some(o => o.value === String(value)) : value !== undefined && value !== null && value !== "") n.value = value;
}
for (const [key, id] of Object.entries(FIELDS)) pick(id, PREFS[key]);
showMotion();
el("selMotion").addEventListener("change", showMotion);
el("prefsFile").textContent = prefsHere.file;
// The welcome: once, at the first opening (kept in the settings and in this browser), and again from Options
// Icons that would not load: say once why the drawing has plain circles and what to check
let iconsTold = false;
function iconsMissing() {
  if (iconsTold || !el("dlgIcons")) return;
  if (document.querySelector("dialog:modal")) { setTimeout(iconsMissing, 1500); return; }  // not over another window
  iconsTold = true;
  el("dlgIcons").querySelector("a").hidden = !API || !!window.BP_WEB;  // on the app or browser-only page there is no helper to get
  openDlg("dlgIcons"); el("btnIconsOk").focus();
}
el("btnIconsOk").onclick = () => el("dlgIcons").close();
// Under "Checking" in Options and in "About": how much was tested in Factorio on this computer so far
async function showGameTests() {
  let got = null;
  try { const r = await fetch("/api/game-tests"); if (r.ok) got = await r.json(); } catch { /* no app behind the page: nothing to say */ }
  for (const p of document.querySelectorAll(".game-tests")) {
    p.hidden = !got?.games;
    if (got?.games) p.textContent = fill(t("game_tests"), {n: fmtNum(got.games, 0), time: got.seconds < 3600 ? `${fmtNum(Math.max(1, got.seconds / 60), 0)}\u00a0min` : `${fmtNum(got.seconds / 3600, got.seconds < 36000 ? 1 : 0)}\u00a0h`});
  }
}
for (const id of ["dlgOptions", "dlgWelcome"]) new MutationObserver(() => { if (el(id).open) showGameTests(); }).observe(el(id), {attributeFilter: ["open"]});
let welcomeReplaces = false;
// With the question shown the four answers are the way on and the plain button says "skip"; Enter alone chooses nothing
function openWelcome(ask = false, replaces = false) {
  welcomeReplaces = replaces;
  el("wlHave").hidden = !ask; el("wlReplaces").hidden = !replaces;
  const go = el("btnWelcomeGo");
  go.classList.toggle("primary", !ask);
  go.dataset.i18n = ask ? "wl_skip" : "wl_go"; go.textContent = t(go.dataset.i18n);
  openDlg("dlgWelcome");
  (ask ? el("wlHave") : go).focus({preventScroll: true});  // a phone keeps the question in sight
}
for (const b of el("wlHave").querySelectorAll("[data-have]")) b.onclick = () => chooseHave(b.dataset.have);
el("btnHave").onclick = () => { el("dlgInputs").close(); dropUndo(); openWelcome(true, true); };
el("btnWelcomeGo").onclick = () => el("dlgWelcome").close();
el("dlgWelcome").addEventListener("close", () => {
  PREFS.welcome = 1; try { localStorage.setItem("bp_studio_welcome", "1"); } catch { /* private window */ }
  keepSoon();
});
el("btnAbout").onclick = () => { el("dlgOptions").close(); openWelcome(); };
// asked only of somebody new: whoever has settings keeps them. Not over the settings of a link: then at the next opening
if (!PREFS.welcome && !localStorage.getItem("bp_studio_welcome")) { PREFS.ask = somebodyToAsk(PREFS) ? 1 : 0; if (!location.hash.startsWith("#set=")) setTimeout(() => openWelcome(!!PREFS.ask), 350); }
const prefsNow = () => ({
  lang: currentLang, product: selectedRecipe, rate: Math.round(rateNow * 1e6) / 1e6, unit: rateUnit, more: moreProducts.map(p => ({...p})),
  planet: el("selPlanetPreset").value, sources: Object.fromEntries(SOURCES.map(id => [id, valueOf(id)])), outside: [...externalItemsSet],
  gear: Object.fromEntries(GEAR.map(id => [id, el(id).value])), gear_sets: ownSets, game: fromGame, speed: [...speedSet], tile: el("selTile").value,
  workers: parseInt(el("rngWorkers").value, 10), ...Object.fromEntries(Object.entries(FIELDS).map(([key, id]) => [key, valueOf(id)])),
  look: Object.fromEntries(LOOK.map(id => [id, valueOf(id)])),
  mall: typeof mallPrefs === "function" ? mallPrefs() : PREFS.mall,
  own: typeof ownPrefs === "function" ? ownPrefs() : PREFS.own,
  power: typeof powerPrefs === "function" ? powerPrefs() : PREFS.power,
  platform: typeof platformPrefs === "function" ? platformPrefs() : PREFS.platform,
  scrap: typeof scrapPrefs === "function" ? scrapPrefs() : PREFS.scrap,
  upgrades: typeof upgradesPrefs === "function" ? upgradesPrefs() : PREFS.upgrades,
  balancers: typeof balancersPrefs === "function" ? balancersPrefs() : PREFS.balancers,
  save_blocks: savedBlocks,
  welcome: PREFS.welcome || undefined, ask: PREFS.welcome ? undefined : PREFS.ask,
  have: PREFS.have, have_rate: PREFS.have_rate, panels_taken: panelsTaken || undefined,
});
// ---- a save that failed ----
// Said where the reader looks (also over an open window) until they close it or that kind of saving works again
let saveWarnShut = "";
function notSaved(key) {
  if (saveWarnShut === key) return;
  const box = el("saveWarn"), over = document.querySelector("dialog:modal") || document.body;
  box.dataset.why = key;
  box.firstElementChild.textContent = t(key);
  if (box.parentElement !== over) { over.append(box); void box.offsetWidth; }  // laid out once, so that it glides in
  box.classList.add("open");
}
function savedAgain(key) {
  if (saveWarnShut === key) saveWarnShut = "";
  if (el("saveWarn").dataset.why === key) el("saveWarn").classList.remove("open");
}
function closeSaveWarn() { saveWarnShut = el("saveWarn").dataset.why; el("saveWarn").classList.remove("open"); }
document.addEventListener("close", e => { if (e.target === el("saveWarn").parentElement) document.body.append(el("saveWarn")); }, true);
window.addEventListener?.("bp-not-kept", e => notSaved(e.detail || "nosave_work"));  // the browser version could not keep its files
// ---- end of a save that failed ----

// ---- settings of two tabs ----
// The settings are written whole, so a tab writes only what it changed itself since its last writing; the rest stays
// as another tab left it. These are merged name by name:
const BY_NAME = ["gear_sets", "look", "mall", "save_blocks", "gear", "sources"];
function mergePrefs(base, mine, theirs, byName = BY_NAME, inside = false) {
  const out = {};
  for (const k of new Set([...Object.keys(theirs), ...Object.keys(mine), ...Object.keys(base)])) {
    const changed = JSON.stringify(mine[k]) !== JSON.stringify(base[k]);
    // inside a list of names, a name the other tab no longer has was removed there
    const v = byName.includes(k) && k in theirs ? mergePrefs(base[k] || {}, mine[k] || {}, theirs[k] || {}, [], true)
      : changed || !(inside || k in theirs) ? mine[k] : theirs[k];
    if (v !== undefined) out[k] = v;
  }
  return out;
}
// A set applied in one tab replaces all its fields, also those it did not change there
function mergeWhole(all, mine, whole) {
  for (const k of whole) all[k] = mine[k];
  return all;
}
// ---- end of settings of two tabs ----
const appliedWhole = new Set();  // "gear", "sources": set as one since the last writing
// What the tabs of this browser wrote last. Each tab starts it again from what it was opened with (the file)
const PREFS_SHARED = "bp_studio_prefs";
const sharedPrefs = text => { try { return JSON.parse(text ?? localStorage.getItem(PREFS_SHARED)) || null; } catch { return null; } };
const sharePrefs = all => { try { localStorage.setItem(PREFS_SHARED, JSON.stringify(all)); } catch { /* private window */ } };
sharePrefs(PREFS);
let prefsReady = false, prefsKept = "", prefsBase = null, prefsTimer = 0;
// What another tab saved under a name of its own shows here too
function takeShared(theirs, all) {
  if (theirs.gear_sets && JSON.stringify(all.gear_sets) !== JSON.stringify(ownSets)) {
    ownSets = {...all.gear_sets};
    glide(el("gearSets"), renderGearSets, n => n.textContent);
  }
  if (prefsBase && theirs.gear_sets) prefsBase.gear_sets = theirs.gear_sets;
  if (theirs.save_blocks) {
    savedBlocks = {...all.save_blocks};
    if (prefsBase) prefsBase.save_blocks = theirs.save_blocks;
  }
}
window.addEventListener("storage", e => {
  const theirs = e.key === PREFS_SHARED && prefsReady && prefsBase ? sharedPrefs(e.newValue) : null;
  if (theirs) takeShared(theirs, mergePrefs(prefsBase, prefsNow(), theirs));
});
function keepPrefs(last = false) {
  clearTimeout(prefsTimer);
  if (!prefsReady) return;
  const text = JSON.stringify(typeof shareKept === "function" ? shareKept(prefsNow()) : prefsNow());  // share.js: a link's settings are not yet the player's
  if (text === prefsKept && !appliedWhole.size) return;
  prefsKept = text;
  const mine = JSON.parse(text), theirs = sharedPrefs() || mine;
  const all = mergeWhole(mergePrefs(prefsBase || mine, mine, theirs), mine, appliedWhole);
  appliedWhole.clear();
  prefsBase = mine;
  takeShared(theirs, all);
  if (all.gear_sets) prefsBase.gear_sets = all.gear_sets;
  if (all.save_blocks) prefsBase.save_blocks = all.save_blocks;
  sharePrefs(all);
  fetch("/api/settings", {method: "PUT", headers: {"Content-Type": "application/json"}, body: JSON.stringify(all), keepalive: last})
    .then(r => { if (!r.ok) throw new Error(`HTTP ${r.status}`); savedAgain("nosave_settings"); })
    .catch(() => { prefsKept = ""; notSaved("nosave_settings"); });
}
const keepSoon = () => { clearTimeout(prefsTimer); prefsTimer = setTimeout(keepPrefs, 500); };
for (const kind of ["change", "input", "click", "submit", "keyup"]) document.addEventListener(kind, keepSoon);
window.addEventListener("pagehide", () => keepPrefs(true));
// A second click within four seconds is the confirmation
el("btnResetPrefs").onclick = async () => {
  const b = el("btnResetPrefs");
  if (!b.dataset.sure) {
    b.dataset.sure = "1"; b.textContent = t("op_reset_sure");
    setTimeout(() => { delete b.dataset.sure; b.textContent = t("op_reset"); }, 4000);
    return;
  }
  prefsReady = false;  // nothing is written any more
  const left = {lang: currentLang, gear_sets: ownSets};
  sharePrefs(left);
  const r = await fetch("/api/settings", {method: "PUT", headers: {"Content-Type": "application/json"}, body: JSON.stringify(left)});
  if (r.ok) { el("chkLeave").checked = false; location.reload(); }
  else { prefsReady = true; notSaved("nosave_settings"); }
};

// ---- The end of a search ----
const tabTitle = (text = "") => { document.title = `${text && el("chkTitle").checked ? `${text} | ` : ""}Blueprint Studio${catalog ? ` ${catalog.version}` : ""}`; };
function playEnd() {
  const a = new AudioContext(), g = a.createGain();
  g.connect(a.destination); g.gain.value = 0;
  [[660, 0], [880, .16]].forEach(([tone, at]) => {
    const o = a.createOscillator(); o.frequency.value = tone; o.connect(g); o.start(a.currentTime + at); o.stop(a.currentTime + at + .3);
    g.gain.setValueAtTime(.12, a.currentTime + at); g.gain.exponentialRampToValueAtTime(.001, a.currentTime + at + .28);
  });
  setTimeout(() => a.close(), 900);
}
// Big factories take minutes: show that the search lives. What it tries grows, the step counts its time, and when nothing
// changes for a minute the processor says whether it still works (Factorio testing a big factory changes nothing for minutes).
let liveSig = "", liveSince = 0;
function showLive(data, step) {
  const sig = [data.placement_evals, data.routing_evals, data.version, (data.history || []).length, step && step.name].join(), now = performance.now();
  if (sig !== liveSig) { liveSig = sig; liveSince = now; }
  const quiet = Math.round((now - liveSince) / 1000), tries = (data.placement_evals || 0) + (data.routing_evals || 0);
  const said = [];
  if (step) said.push(`${t(step.name === "test" ? simKey("r_test") : `r_${step.name}`)}: ${fmtNum(step.seconds, 0)} s`);
  if (tries) said.push(`${t("live_tries")} ${fmtCount(tries)}`);
  if ((data.history || []).some(p => p.area > 0) && data.stagnation_sec >= 5) said.push(fill(t("live_gain"), {n: Math.round(data.stagnation_sec)}));
  el("workingLive").textContent = said.join(", ");
  if (quiet < 60) { el("statusTxt").classList.remove("warn"); return; }
  const cpu = data.telemetry ? Math.round(data.telemetry.cpu_percent) : null;
  const key = step && step.name === "test" ? simKey("live_game") : cpu != null && cpu < 10 && quiet >= 120 ? "live_stuck" : "live_busy";
  setStatus(fill(t(key), {n: quiet, cpu: cpu ?? "?"}), false);
  el("statusTxt").classList.toggle("warn", key === "live_stuck");
}
// The search ended without a layout: what happened, what to try, and the log of the search for the curious
function showNoResult(data) {
  el("emptyHint").classList.add("hidden");
  const log = data.event_log || [], last = [...log].reverse().find(l => !/^\[\s*[\d.]+s\] Blueprint Studio/.test(l)) || "";
  el("noResultWhy").textContent = data.error ? `${t("search_failed")} ${searchError(data.error)}` : last ? `${t("none_last")} ${last.replace(/^\[[^\]]*\]\s*/, "")}` : "";
  el("noResultLog").textContent = log.join("\n");
  el("noResult").classList.remove("hidden");
}
function searchOver(text, item = currentSim.target_recipe || selectedRecipe) {
  tabTitle(text);
  if (el("chkSound").checked) playEnd();
  if (el("chkNotify").checked && !document.hasFocus() && "Notification" in window && Notification.permission === "granted") {
    const n = new Notification("Blueprint Studio", {body: `${itemName(item)}. ${text}`, icon: API + `/api/icon/${encodeURIComponent(item)}`});
    n.onclick = () => { window.focus(); n.close(); };
  }
}
window.addEventListener("focus", () => { if (!activeSimId) tabTitle(); });
el("chkSound").addEventListener("change", () => { if (el("chkSound").checked) playEnd(); });
el("chkTitle").addEventListener("change", () => tabTitle());
el("chkNotify").addEventListener("change", async () => {
  if (!el("chkNotify").checked) return;
  const may = "Notification" in window ? await Notification.requestPermission() : "denied";
  if (may !== "granted") { el("chkNotify").checked = false; setStatus(t("op_notify_no"), true); keepSoon(); }
});
window.addEventListener("beforeunload", ev => { if (activeSimId && el("chkLeave").checked) ev.preventDefault(); });

