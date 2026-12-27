// The start of the page, the last of its own scripts to load: init(), the mouse and fingers on the chart and the drawing.
async function init() {
  if (window.BP_LOADED) await window.BP_LOADED;  // in the browser the first answers may come before the last script
  catalog = await (await fetch("/api/catalog")).json();
  // The player's game, said once at the start: what will not work without Factorio 2.1 with Space Age
  renderGameWarn();
  el("chkAutoOracle").closest("label").classList.toggle("hidden", noGame());  // nothing to measure in
  if ((catalog.game_check || {}).problem) el("gameWarn").hidden = false;
  if (catalog.version) {
    el("appVersion").textContent = catalog.version;
    tabTitle();
  }
  maxCpu = catalog.cpu_count || 8;
  // 1.1 in the browser knew of one thread only and saved that "1": once, it is not taken for a choice
  if (window.BP_WEB && maxCpu > 1) {
    try {
      if (PREFS.workers === 1 && !localStorage.getItem("bp_studio_all_threads")) PREFS.workers = 0;
      localStorage.setItem("bp_studio_all_threads", "1");
    } catch { /* private window */ }
  }
  el("rngWorkers").max = String(maxCpu); setPower(PREFS.workers > 0 ? Math.min(1, PREFS.workers / maxCpu) : 0.5);

  if (el("chkRemember").checked) {
    if (catalog.recipes.some(r => r.name === PREFS.product && !r.problem)) selectedRecipe = PREFS.product;
    if (PREFS.rate > 0) rateNow = clampRate(PREFS.rate);
  }
  renderCatPills(); renderRecipeGrid();
  const defRec = catalog.recipes.find(r => r.name === selectedRecipe);
  if (defRec) setTargetBadge(defRec.name, recName(defRec));

  fillSelect(el("selPlanetPreset"), catalog.planet_presets, "nauvis_main_bus", dict("presets"));
  fillLists();
  useGear(Array.isArray(PREFS.gear) ? PREFS.gear : GEAR.map((id, i) => (PREFS.gear || {})[id] ?? el(id).value));
  pick("selTile", PREFS.tile);
  (PREFS.speed || []).forEach(n => speedSet.add(n));
  setRate(rateNow);

  if (el("chkRemember").checked) pick("selPlanetPreset", PREFS.planet);
  if (window.BP_WEB) await setLang(currentLang);  // the program may still be loading: the page has its words already
  await refreshSupplyPreview(true);
  if (el("chkRemember").checked && PREFS.product === selectedRecipe) {
    for (const id of SOURCES) pick(id, (PREFS.sources || {})[id]);
    (PREFS.outside || []).forEach(n => externalItemsSet.add(n));
    await refreshSupplyPreview(false);
  }
  setLang(currentLang);
  loadSaves();
  await pollIdleTelemetry();
  setInterval(pollIdleTelemetry, 1400);
  appliedWhole.clear();  // loading the kept gear is not applying a set
  prefsReady = true;
  keepPrefs();
}

function zoomCanvas(factor) {
  const r = el("bpCanvas").getBoundingClientRect();
  zoomAt(r.width / 2, r.height / 2, factor);
}

// The progress chart: wheel zooms, dragging moves it, the pointer shows what was true at that moment
el("dlgChart").addEventListener("close", () => { if (bpState) fitViewport(worldW, worldH, true); });
const gc = el("svgGeekChart");
gc.addEventListener("mousemove", ev => {
  if (!currentSim || !gc._vis || !gc._vis.length) return;
  const r = gc.getBoundingClientRect();
  const mx = ev.clientX - r.left;
  if (chartDragging && Math.abs(mx - chartDragX0) > 3) {
    const span = Math.max(0.5, gc._tEnd - gc._tStart);
    const fullMaxT = Math.max(0.5, gc._fullMaxT || gc._tEnd);
    const dt = -((mx - chartDragX0) / Math.max(1, gc._cw)) * span;
    const clampedEnd = Math.min(fullMaxT, Math.max(span, chartDragEnd0 + dt));
    chartPanEnd = clampedEnd >= fullMaxT - 0.05 ? null : clampedEnd;
    drawGeekChart(currentSim);
    return;
  }
  const tHover = gc._tStart + ((mx - gc._padL) / Math.max(1, gc._cw)) * (gc._tEnd - gc._tStart);
  chartHoverT = Math.max(0, tHover);
  drawGeekChart(currentSim);
});
gc.addEventListener("mouseleave", () => {
  chartDragging = false;
  chartHoverT = null;
  if (currentSim) drawGeekChart(currentSim);
});
// The same from the keyboard: arrows go to the next moment that has a layout, Enter shows it
gc.addEventListener("keydown", ev => {
  if (!currentSim || !currentSim.history) return;
  if (ev.key === "Enter" || ev.key === " ") { if (gc._at) { ev.preventDefault(); pickMoment(gc._at); } return; }
  const dir = {ArrowRight: 1, ArrowLeft: -1}[ev.key];
  if (!dir) return;
  ev.preventDefault();
  const moments = currentSim.history.filter(p => p.snap && p.area > 0 && p.t >= (gc._tStart ?? 0) && p.t <= (gc._tEnd ?? Infinity));
  const from = chartHoverT ?? (activeSnap ? activeSnap.t : dir > 0 ? -1 : Infinity);
  const next = dir > 0 ? moments.find(p => p.t > from + 1e-6) : moments.findLast(p => p.t < from - 1e-6);
  if (!next) return;
  chartHoverT = next.t;
  drawGeekChart(currentSim);
});
gc.addEventListener("blur", () => { chartHoverT = null; if (currentSim) drawGeekChart(currentSim); });
gc.addEventListener("click", ev => {
  if (gc._at && Math.abs(ev.clientX - gc.getBoundingClientRect().left - chartDragX0) < 4) pickMoment(gc._at);
});
gc.addEventListener("mousedown", ev => {
  if (!currentSim || !gc._vis) return;
  chartDragging = true;
  chartDragX0 = ev.clientX - gc.getBoundingClientRect().left;
  chartDragEnd0 = gc._tEnd;
});
window.addEventListener("mouseup", () => { chartDragging = false; });
gc.addEventListener("wheel", ev => {
  if (!currentSim || !currentSim.history || currentSim.history.length < 1) return;
  ev.preventDefault();
  const r = gc.getBoundingClientRect();
  const mx = ev.clientX - r.left;
  const fullMaxT = Math.max(0.5, gc._fullMaxT || currentSim.history[currentSim.history.length - 1].t);
  const curStart = gc._tStart ?? 0;
  const curEnd = gc._tEnd ?? fullMaxT;
  const curSpan = Math.max(0.5, curEnd - curStart);
  const minSpan = Math.min(fullMaxT, 0.5);
  const frac = Math.max(0, Math.min(1, (mx - (gc._padL || 48)) / Math.max(1, gc._cw || 300)));
  const tCursor = curStart + frac * curSpan;
  const nextSpan = ev.deltaY < 0
    ? Math.max(minSpan, curSpan * 0.78)
    : Math.min(fullMaxT, curSpan * 1.28);
  if (nextSpan >= fullMaxT * 0.97) {
    chartWinSec = 0;
    chartPanEnd = null;
  } else {
    let newStart = tCursor - frac * nextSpan;
    let newEnd = newStart + nextSpan;
    if (newStart < 0) { newStart = 0; newEnd = nextSpan; }
    if (newEnd > fullMaxT) { newEnd = fullMaxT; newStart = Math.max(0, fullMaxT - nextSpan); }
    chartWinSec = newEnd - newStart;
    chartPanEnd = newEnd >= fullMaxT - 0.05 ? null : newEnd;
  }
  drawGeekChart(currentSim);
}, {passive: false});

const vp = el("bpCanvas");
vp.addEventListener("wheel", ev => {
  ev.preventDefault();
  const f = Math.pow(1.15, (ev.deltaY < 0 === !el("chkWheelFlip").checked ? 1 : -1) * el("rngWheel").value), r = vp.getBoundingClientRect();
  zoomAt(ev.clientX - r.left, ev.clientY - r.top, f);
}, {passive: false});
vp.addEventListener("mousedown", ev => { stopGlide(); isPanning = true; sx0 = ev.clientX - panX; sy0 = ev.clientY - panY; press = [ev.clientX, ev.clientY]; });
// A click without moving picks a belt; a second one, or one next to it, lets it go
let press = null;
vp.addEventListener("click", ev => {
  if (!bpState || !press || Math.hypot(ev.clientX - press[0], ev.clientY - press[1]) > 4) return;
  const r = vp.getBoundingClientRect(), size = BP_CELL * scale;
  const net = beltAt(Math.floor((ev.clientX - r.left - panX) / size), Math.floor((ev.clientY - r.top - panY) / size));
  bpState.picked = net === bpState.picked ? null : net;
  scheduleCanvasDraw();
});
window.addEventListener("mousemove", ev => {
  if (isPanning) { panX = ev.clientX - sx0; panY = ev.clientY - sy0; keepInView(); return; }
  if (!bpState) return;
  const r = vp.getBoundingClientRect();
  if (ev.target !== vp || ev.clientX < r.left || ev.clientX > r.right || ev.clientY < r.top || ev.clientY > r.bottom) {
    el("tooltip").style.display = "none";
    return;
  }
  const tx = Math.floor((ev.clientX - r.left - panX) / (BP_CELL * scale));
  const ty = Math.floor((ev.clientY - r.top - panY) / (BP_CELL * scale));
  const ent = bpState.entityGrid.get(`${tx},${ty}`);
  const tip = el("tooltip");
  if (ent) {
    const mods = Object.entries(ent.modules || {}).map(([m, c]) => `${c}× ${moduleName(m)}`).join(", ");
    tip.textContent = `${entName(ent.name)}${ent.quality ? ` [${listName(ent.quality)}]` : ""} (${ent.x}, ${ent.y})`
      + (ent.icon_name ? `\n${t("tip_icon")}: ${itemName(ent.icon_name)}` : "")
      + (ent.text ? `\n${ent.text}` : "")
      + (ent.recipe ? `\n${t("tip_recipe")}: ${itemName(ent.recipe)}` : "")
      + (mods ? `\n${t("tip_modules")}: ${mods}` : "")
      + (ent.condition?.tower ? `\n${fill(t("tip_below"), {n: ent.condition.below})}` : "");
    tip.style.display = "block";
    tip.style.left = (ev.clientX + 12) + "px";
    tip.style.top = (ev.clientY + 12) + "px";
  } else {
    tip.style.display = "none";
  }
});
vp.addEventListener("mouseleave", () => { el("tooltip").style.display = "none"; });
window.addEventListener("mouseup", () => { isPanning = false; });
// Fingers send no mouse moves: one finger moves the drawing, two fingers also zoom it. Where the drawing stands on a page
// that scrolls (mall, own, power, platform on a phone) one finger up or down belongs to the page (app.css, touch-action)
const fingers = new Map();
const between = () => {
  const [a, b = a] = [...fingers.values()];
  return {x: (a[0] + b[0]) / 2, y: (a[1] + b[1]) / 2, d: Math.hypot(a[0] - b[0], a[1] - b[1])};
};
vp.addEventListener("pointerdown", ev => {
  if (ev.pointerType !== "touch") return;
  stopGlide();
  fingers.set(ev.pointerId, [ev.clientX, ev.clientY]);
});
vp.addEventListener("pointermove", ev => {
  if (!fingers.has(ev.pointerId)) return;
  const was = between();
  fingers.set(ev.pointerId, [ev.clientX, ev.clientY]);
  const is = between(), r = vp.getBoundingClientRect();
  if (was.d && is.d) {
    const next = Math.max(Math.min(r.width / worldW, r.height / worldH) * .6, Math.min(4, scale * is.d / was.d)), real = next / scale;
    panX = was.x - r.left - (was.x - r.left - panX) * real;
    panY = was.y - r.top - (was.y - r.top - panY) * real;
    scale = next;
  }
  panX += is.x - was.x; panY += is.y - was.y;
  el("tooltip").style.display = "none";
  keepInView();
});
vp.addEventListener("touchmove", ev => { if (ev.touches.length > 1 && ev.cancelable) ev.preventDefault(); }, {passive: false});  // two fingers: only the drawing
for (const kind of ["pointerup", "pointercancel"]) vp.addEventListener(kind, ev => fingers.delete(ev.pointerId));

const ready = init();
