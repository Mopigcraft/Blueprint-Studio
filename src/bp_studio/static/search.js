// The search: the chart of its progress, starting it and following it.
let chartWinSec = 0; // 0 = All, >0 = visible time span in seconds
let chartPanEnd = null; // null = follow live right edge, number = custom right-edge timestamp
let chartHoverT = null;  // moment under the pointer
let chartDragging = false, chartDragX0 = 0, chartDragEnd0 = 0;
let simClientStartMs = 0;
let chartLiveTimer = null;

function startChartTicker() {
  stopChartTicker();
  chartLiveTimer = setInterval(() => {
    if (!activeSimId || !currentSim || currentSim.status !== "running") {
      if (!activeSimId) stopChartTicker();
      return;
    }
    const liveT = Math.max(currentSim.elapsed_sec || 0, (performance.now() - simClientStartMs) / 1000);
    el("etaLbl").textContent = `${fmtNum(liveT)} s`;
    if (el("dlgChart").open) drawGeekChart(currentSim);
  }, 120);
}
function stopChartTicker() {
  if (chartLiveTimer) { clearInterval(chartLiveTimer); chartLiveTimer = null; }
}

function setChartWindow(sec, btn) {
  chartWinSec = sec;
  chartPanEnd = null;
  if (btn) {
    for (const b of el("chartWindows").children) b.classList.toggle("active", b === btn);
  }
  if (currentSim) drawGeekChart(currentSim);
}

function drawGeekChart(sim) {
  const svg = el("svgGeekChart");
  svg.textContent = "";
  const allHist = sim.history || [];
  const rect = svg.getBoundingClientRect();
  const W = Math.max(340, Math.round(rect.width || 800));
  const H = Math.max(110, Math.round(rect.height || 300));
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  const padL = 56, padR = 20, padT = 28, padB = 26;
  const cw = W - padL - padR, ch = H - padT - padB;

  const waiting = !allHist.some(p => p.area > 0);
  if (waiting) {  // hairlines of an empty chart; with results they follow the scale below
    for (let i = 0; i <= 3; i++) {
      const gy = padT + (ch * i) / 3;
      svg.appendChild(svgEl("line", {x1: padL, y1: gy, x2: W - padR, y2: gy, stroke: i === 3 ? skin("line-strong") : skin("line"), "stroke-width": 1}));
    }
  }

  const isRunning = sim.status === "running";
  const liveNowT = isRunning && simClientStartMs > 0
    ? Math.max(sim.elapsed_sec || 0, (performance.now() - simClientStartMs) / 1000)
    : (sim.elapsed_sec || 0);

  el("chartScan").classList.toggle("hidden", !waiting || !isRunning);
  if (waiting) {
    const t0Lbl = svgEl("text", {x: padL, y: H - 5, fill: skin("muted"), "font-size": 12, "text-anchor": "start"});
    t0Lbl.textContent = "0.0s";
    svg.appendChild(t0Lbl);
    const t1Lbl = svgEl("text", {x: W - padR, y: H - 5, fill: skin("muted"), "font-size": 12, "text-anchor": "end"});
    t1Lbl.textContent = `${fmtNum(liveNowT, 1)} s`;
    svg.appendChild(t1Lbl);
    const txt = svgEl("text", {x: W / 2, y: H / 2 + 4, fill: skin("muted"), "font-size": 14, "text-anchor": "middle"});
    txt.textContent = isRunning ? `${t("scanning")}, ${fmtNum(liveNowT)} s` : "";
    svg.appendChild(txt);
    el("chartTip").style.display = "none";
    return;
  }

  // Compute time window [tStart, tEnd] — strictly clamped to [0, fullMaxT] so zoom/pan NEVER vanishes or collapses!
  // The time runs to the last test in the game too: it comes after the last change of the line
  const lastHistT = Math.max(allHist[allHist.length - 1].t, ...(sim.tests || []).map(x => x.t));
  const fullMaxT = Math.max(0.5, lastHistT, isRunning ? liveNowT : 0);
  const effWin = (chartWinSec > 0 && chartWinSec < fullMaxT * 0.99) ? Math.max(0.5, chartWinSec) : fullMaxT;
  let tEnd = chartPanEnd !== null ? Math.min(fullMaxT, Math.max(effWin, chartPanEnd)) : fullMaxT;
  let tStart = Math.max(0, tEnd - effWin);
  tEnd = Math.min(fullMaxT, tStart + effWin);
  const tSpan = Math.max(0.25, tEnd - tStart);

  // The last point before the window stays, so the line never starts in the air
  const inside = allHist.filter(p => p.area > 0 && p.t <= tEnd + 0.05);
  const before = inside.findLastIndex(p => p.t < tStart);
  // Time only goes forward on the chart: a point stamped a moment before the one ahead of it would draw a stub backwards
  let latest = 0;
  const vis = inside.slice(Math.max(0, before)).map(p => (latest = Math.max(latest, p.t), p.t < latest ? {...p, t: latest} : p));
  svg._fullMaxT = fullMaxT;

  const tests = (sim.tests || []).filter(x => x.area > 0 && x.t >= tStart - 0.05 && x.t <= tEnd + 0.05);
  const sizes = [...vis.map(p => p.area), ...tests.map(x => x.area)];
  const low = Math.min(...sizes), high = Math.max(...sizes), room = Math.max(4, (high - low) * 0.16, low * 0.01);
  // Round values on the scale (100, 150, 200), and the line kept off the edges, so its first and last points stand free
  const raw = (high - low + 2 * room) / 3, pow = 10 ** Math.floor(Math.log10(raw)), f = raw / pow;
  const step = (f <= 1 ? 1 : f <= 2 ? 2 : f <= 2.5 ? 2.5 : f <= 5 ? 5 : 10) * pow;
  const minA = Math.max(0, Math.floor((low - room) / step) * step), maxA = Math.ceil((high + room) / step) * step;
  const inset = 10, px = t => padL + inset + ((t - tStart) / tSpan) * (cw - 2 * inset);
  const py = a => padT + ch - ((a - minA) / (maxA - minA)) * ch;  // smaller is lower

  const defs = svgEl("defs", {}), clip = svgEl("clipPath", {id: "omClip"});
  clip.append(svgEl("rect", {x: padL, y: padT, width: cw, height: ch}));
  defs.append(clip);
  const plot = svgEl("g", {"clip-path": "url(#omClip)"});
  const addTxt = (x, y, str, fill, anchor = "start", size = 12) => {
    const tx = svgEl("text", {x, y, fill, "font-size": size, "text-anchor": anchor});
    tx.textContent = str; svg.append(tx); return tx;
  };

  for (const [node, key] of [[el("dlgChart").querySelector(".chart-note"), "chart_hint"], [el("dlgChart").querySelector('[data-i18n^="lg_up"]'), "lg_up"]]) {
    if (!node || node.dataset.i18n === simKey(key)) continue;
    node.dataset.i18n = simKey(key);
    node.textContent = t(node.dataset.i18n);
  }

  // 1. Hairlines of the scale
  for (let a = minA; a <= maxA + step / 2; a += step) {
    const gy = py(a);
    svg.append(svgEl("line", {x1: padL, y1: gy, x2: W - padR, y2: gy, stroke: a === minA ? skin("line-strong") : skin("line"), "stroke-width": 1}));
  }
  const marks = svgEl("g", {});  // points are not cut by the edge of the chart
  svg.append(defs, plot);

  // 2. The scale: tiles on the left, time below
  for (let a = minA; a <= maxA + step / 2; a += step) addTxt(padL - 8, py(a) + 4, fmtNum(a), skin("muted"), "end");
  addTxt(padL, H - 6, `${fmtNum(tStart, 0)} s`, skin("muted"));
  addTxt(padL + cw, H - 6, `${fmtNum(tEnd, 0)} s`, skin("muted"), "end");

  // 3. Area of the smallest sketch: blue until a test in the game says more
  let d = "";
  vis.forEach((p, i) => { d += i ? ` H ${px(p.t).toFixed(1)} V ${py(p.area).toFixed(1)}` : `M ${px(p.t).toFixed(1)} ${py(p.area).toFixed(1)}`; });
  // the line runs on to now, or after the search to its last test in the game
  const last = vis[vis.length - 1], tipX = px(isRunning && chartPanEnd === null ? Math.max(last.t, liveNowT) : Math.min(tEnd, Math.max(last.t, lastHistT))), tipY = py(last.area);
  d += ` H ${tipX.toFixed(1)}`;
  plot.append(svgEl("path", {d: `${d} V ${padT + ch} H ${px(vis[0].t).toFixed(1)} Z`, fill: skin("chart"), opacity: 0.08}));
  plot.append(svgEl("path", {d, fill: "none", stroke: skin("chart"), "stroke-width": 2.2, "stroke-linejoin": "round"}));

  // 4. Every jump is a dot; what made it is told under the pointer
  const jumps = vis.slice(1).map((p, i) => ({p, from: vis[i].area, diff: p.area - vis[i].area})).filter(j => j.diff && j.p.t >= tStart);
  for (const j of jumps) marks.append(svgEl("circle", {cx: px(j.p.t), cy: py(j.p.area), r: 3.6, fill: j.diff < 0 ? skin("chart") : skin("warn"), stroke: skin("d-ink"), "stroke-width": 1.4}));
  // Every layout measured in Factorio: a tick when it made its rate, a cross when it made too little
  for (const x of tests) {
    const g = svgEl("g", {transform: `translate(${px(x.t).toFixed(1)} ${py(x.area).toFixed(1)})`});
    g.append(svgEl("circle", {r: 7.5, fill: x.ok ? skin("ok") : skin("warn"), stroke: skin("d-ink"), "stroke-width": 1.6}),
      svgEl("path", {d: x.ok ? "M-3.4 0.2l2.3 2.4 4.5-5" : "M-2.8-2.8l5.6 5.6M2.8-2.8l-5.6 5.6", fill: "none", stroke: skin("d-ink"), "stroke-width": 2, "stroke-linecap": "round", "stroke-linejoin": "round"}));
    marks.append(g);
  }
  // A jump up says why: the smallest sketch made too little in the game, so a bigger layout that works took its place
  const up = jumps.filter(j => j.diff > 0).pop();
  if (up) {
    const ux = px(up.p.t), uy = py(up.p.area), fy = py(up.from);
    marks.append(svgEl("line", {x1: ux, y1: fy, x2: ux, y2: uy, stroke: skin("warn"), "stroke-width": 1.4, "stroke-dasharray": "3 3"}));
    const txt = t(up.p.step === "test" ? simKey("c_up_test") : "c_up");
    const right = ux + txt.length * 6.4 + 16 < W - padR;
    const lbl = svgEl("text", {x: right ? ux + 9 : ux - 9, y: Math.max(padT + 12, uy - 8), fill: skin("warn"), "font-size": 12, "text-anchor": right ? "start" : "end"});
    lbl.textContent = `${txt} (+${fmtNum(up.diff)})`;
    marks.append(lbl);
  }
  if (isRunning) marks.append(svgEl("circle", {cx: tipX, cy: tipY, r: 5 + 2 * Math.sin(performance.now() / 220), fill: skin("chart"), opacity: 0.25}));
  marks.append(svgEl("circle", {cx: tipX, cy: tipY, r: 4, fill: skin("text"), stroke: skin("d-ink"), "stroke-width": 1.4}));
  // The end of the search: what won, and whether the game has confirmed it
  const top = !isRunning && sim.status !== "verifying" && sim.variants && sim.variants[0];
  if (top && chartPanEnd === null) {
    const short = shortOf(sim, top), sim_rate = simRate(top), bySimulator = sim_rate != null && !short;
    const proven = !!measured(sim, top)?.game && !short;
    const below = tipY + 22 < padT + ch - 2;  // under the end of the line, where the jumps above it do not reach
    const lbl = svgEl("text", {x: tipX - 10, y: below ? tipY + 22 : Math.max(padT + 12, tipY - 12), fill: proven ? skin("ok") : skin("text"), "font-size": 12.5, "font-weight": 600, "text-anchor": "end"});
    if (bySimulator) lbl.setAttribute("fill", skin("info"));
    if (short) lbl.setAttribute("fill", short === "none" ? skin("danger") : skin("warn"));
    lbl.textContent = fill(t(short ? `c_result_${short}` : proven ? "c_result_ok" : bySimulator ? "c_result_sim" : "c_result"), {a: fieldsOf(top.area)});
    marks.append(lbl);
  }
  svg.append(marks);

  // 5. The pointer: a line through the whole chart and what was true at that moment
  const tip = el("chartTip"), mark = (t, color) => plot.append(svgEl("line", {x1: px(t), y1: padT, x2: px(t), y2: padT + ch, stroke: color, "stroke-width": 1.2}));
  if (activeSnap && activeSnap.t >= tStart) {
    mark(activeSnap.t, skin("warn"));
    plot.append(svgEl("circle", {cx: px(activeSnap.t), cy: py(activeSnap.layout.area), r: 5, fill: skin("warn"), stroke: skin("d-ink"), "stroke-width": 1.5}));
  }
  const at = chartHoverT === null ? -1 : allHist.findLastIndex(p => p.t <= chartHoverT && p.area > 0);
  if (at >= 0 && chartHoverT >= tStart && chartHoverT <= tEnd) {
    const p = allHist[at], first = allHist.findLastIndex((q, i) => i < at && q.area > 0 && q.area !== p.area), jump = first >= 0 ? p.area - allHist[first].area : 0;
    // Speed over the last few seconds before the pointer
    const from = allHist.findLast(q => q.t <= p.t - 2) || allHist[0], speed = p.t > from.t ? (p.evals - from.evals) / (p.t - from.t) : 0;
    const by = allHist.slice(first + 1, at + 1).find(q => q.by), who = by ? t(`t_${by.by}`) : p.step ? t(p.step === "test" ? simKey("r_test") : `r_${p.step}`) : "";
    mark(chartHoverT, skin("muted"));
    plot.append(svgEl("circle", {cx: px(chartHoverT), cy: py(p.area), r: 4.5, fill: skin("text"), stroke: skin("d-ink"), "stroke-width": 1.5}));
    const tries = p.evals ? `\n${fmtCount(p.evals)} ${t("c_tries")}${speed > 0 ? `, ${fmtCount(speed)} ${t("c_tries")}/s` : ""}` : "";
    const near = (sim.tests || []).filter(x => Math.abs(x.t - chartHoverT) <= tSpan * 0.015);
    const tested = near.map(x => `\n${fill(t(simKey(x.ok ? "c_test_ok" : "c_test_bad")), {a: fieldsOf(x.area), r: fmtNum(x.real, 2), g: fmtNum(x.goal, 2)})}`).join("");
    tip.textContent = `${fmtNum(chartHoverT, 1)} s, ${fieldsOf(p.area)}${who ? `, ${who}` : ""}${jump ? `\n${t("c_change")} ${jump < 0 ? "−" : "+"}${fmtNum(Math.abs(jump))}` : ""}${tries}${tested}`;
    tip.style.display = "block";
    const x = px(chartHoverT), wide = tip.offsetWidth;
    tip.style.transform = `translateX(${Math.round(x + wide + 18 > W ? x - wide - 12 : x + 12)}px)`;
    svg._at = p;
  } else { tip.style.display = "none"; svg._at = null; }
  svg._vis = vis; svg._tStart = tStart; svg._tEnd = tEnd; svg._padL = padL; svg._cw = cw;
}

async function resetWarmStart() {
  await fetch("/api/sim/reset-warm", {method: "POST"}).catch(() => {});
  el("btnResetWarm").classList.add("hidden");
  el("warmBadge").classList.add("hidden");
}

let stopAsked = null;  // the search whose Stop was pressed: it takes a few seconds, and is not "searching" meanwhile
async function startSimulation(all = false) {
  el("btnOn").classList.add("hidden");
  const cfg = buildStudioConfig();
  searchedMore = JSON.stringify(cfg.more_products || []);
  const autoOracle = el("chkAutoOracle").checked;

  el("btnStart").classList.add("hidden");
  el("btnStop").disabled = false;
  el("btnStop").textContent = t("btn_stop");
  el("btnStop").classList.remove("hidden");
  el("emptyHint").classList.add("hidden");
  showWorking(true);
  setStatus(t("btn_running"));
  showSteps(null);
  renderSpark(null);
  el("etaLbl").textContent = "0 s";
  lastSimVersion = -1;
  activeVariantIdx = 0;
  activeStep = null; stepLayouts = {}; openedSave = null; activeSnap = null;
  el("resultHead").classList.add("hidden");
  simClientStartMs = performance.now();
  chartPanEnd = null;
  currentSim = { status: "running", elapsed_sec: 0, placement_evals: 0, history: [], engine_used: "" };
  drawGeekChart(currentSim);
  startChartTicker();

  const resp = await fetch("/api/sim/start", {
    method: "POST", headers: {"Content-Type": "application/json"},
    body: JSON.stringify({
      config: cfg,
      max_time_sec: parseFloat(el("selLimit").value),
      stagnation_window_sec: parseFloat(el("selPatience").value),
      auto_verify_oracle: autoOracle,
      modules: el("selModules").value,
      save_result: el("chkAutoSave").checked,
      book: el("chkBook").checked,
      allow_long_shapes: el("chkLong").checked,
      search_all: all,
      // A case from the ranking runs with its own seed and without the memory of earlier searches, as the ranking does
      ...(window.rankingSeed != null ? {seed: window.rankingSeed, warm_start: false} : {}),
    }),
  });
  window.rankingSeed = null;  // the ranking's seed is for this one search; later searches are the user's own
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok || !data.sim_id) { endSearch(); setStatus(`${t("search_failed")} ${resp.status}`, true); return; }
  activeSimId = data.sim_id;
  pollSimulation();
}

function endSearch() {
  activeSimId = null;
  if (!bpState) { showWorking(false); el("emptyHint").classList.remove("hidden"); }
  stopChartTicker();
  el("btnStart").classList.remove("hidden");
  el("btnStop").classList.add("hidden");
}

async function pollSimulation() {
  if (!activeSimId) return;
  try {
    const resp = await fetch(`/api/sim/${activeSimId}?known_version=${lastSimVersion}`);
    if (resp.status === 404) { endSearch(); setStatus(t("sim_gone"), true); return; }
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    const data = await resp.json();
    pollFailures = 0;
    if (data.telemetry) applyTelemetry(data.telemetry);

    // Preserve cached variants if backend omitted them on non-mutating tick
    if (!data.variants && currentSim && currentSim.sim_id === data.sim_id && currentSim.variants) {
      data.variants = currentSim.variants;
    }
    const versionChanged = data.version !== lastSimVersion;
    if (versionChanged) lastSimVersion = data.version;
    currentSim = data;
    renderAlgorithms();

    // Update Geek Telemetry Strip + Convergence Chart
    const isRun = data.status === "running" || data.status === "verifying";
    const wb = el("warmBadge");
    if (data.warm_started) {
      wb.textContent = `warm 50/50 #${data.warm_run_number || 2}`;
      wb.classList.remove("hidden");
    } else {
      wb.classList.add("hidden");
    }
    const areas = (data.history || []).filter(p => p.area > 0);
    if (areas.length) {
      const first = areas[0].area, now = areas[areas.length - 1].area, pct = (now - first) / first * 100;
      el("chartArea").textContent = fieldsOf(now);
      // fewer tiles is better: a minus is a smaller factory; a plus means a bigger layout won because it really works
      el("chartGain").textContent = pct ? `${pct > 0 ? "+" : "−"}${fmtNum(Math.abs(pct), 1)}%` : "0%";
      if (pct) { const why = document.createElement("small"); why.textContent = t(pct < 0 ? "gain_smaller" : "gain_bigger"); el("chartGain").append(why); }
      el("chartGain").className = pct < 0 ? "good" : pct > 0 ? "warn" : "";
    } else { el("chartArea").textContent = el("chartGain").textContent = "—"; }
    el("geekAttemptsTxt").textContent = fmtCount(data.placement_evals);

    const stagLim = data.stagnation_limit_sec || 0;
    el("stagTxt").textContent = stagLim > 0 ? `${fmtNum(data.stagnation_sec)} / ${fmtNum(stagLim)} s` : `${fmtNum(data.stagnation_sec)} s`;
    showSteps(data.steps);
    renderSpark(data);
    const nowStep = (data.steps || []).find(x => x.state === "running");
    const parts = /^Parts (\d+\/\d+)/.exec(data.engine_used || "");
    const stopping = isRun && stopAsked === activeSimId;
    if (stopping) setStatus(t("st_stopping"));
    else if (isRun && nowStep && parts) setStatus(`${t("st_parts")} ${parts[1]}`);
    else if (isRun && nowStep) setStatus(t({parts: "st_parts", join: "st_join", rows: "st_long_rows", plan: "stage_1", block: "one_block", cells: "stage_1", whole: "st_whole", puzzle: "stage_2", tighten: "st_tighten", modules: "st_modules", test: "stage_3"}[nowStep.name]));
    el("etaLbl").textContent = `${fmtNum(data.elapsed_sec)} s`;
    if (isRun && !stopping) showLive(data, nowStep); else el("statusTxt").classList.remove("warn");

    if (el("dlgChart").open) drawGeekChart(data);
    // Always follow #1 (highest efficiency) live on the center blueprint canvas while running!
    if (versionChanged && data.variants && data.variants.length && !openedSave) {
      if (isRun) activeVariantIdx = 0;
      renderActiveSim(!activeSnap && (el("chkAutoFit").checked || !bpState));
    }

    if (isRun) {
      tabTitle(`${fmtNum(data.elapsed_sec)} s`);
      setTimeout(pollSimulation, 250);
      return;
    }

    endSearch();
    if ((data.event_log || []).some(line => line.includes("could not be saved"))) notSaved("nosave_work");  // the automatic save
    if (data.variants && data.variants.length) {
      el("btnResetWarm").classList.remove("hidden");
      if (!openedSave) { activeVariantIdx = 0; renderActiveSim(!activeSnap && (el("chkAutoFit").checked || !bpState)); }
    }
    loadSaves();
    if (data.status === "error") { searchOver(t("search_failed")); setStatus(`${t("search_failed")} ${searchError(data.error)}`, true); showNoResult(data); return; }
    const top = data.variants && data.variants[0];
    if (!top && data.status !== "stopped") {  // over without anything: say so, never "done"
      searchOver(t("none_title"));
      setStatus(`${t("none_status")} ${fmtNum(data.elapsed_sec)} s.`, true);
      showNoResult(data);
      return;
    }
    const short = top ? shortOf(data, top) : "", all = top ? goods(data, top) : [];
    const rates = all.length ? all.map(p => `${itemName(p.item)} ${perSec(p.rate ?? p.planned)}${p.short === "slow" ? ` (${fill(t("best_slow"), {g: fmtNum(p.planned, 2)})})` : ""}`).join(", ")
      : top && `${perSec(rateOf(data, top))}${short ? ` (${fill(t("best_slow"), {g: fmtNum(goalOf(data, top), 2)})})` : ""}`;
    const result = top ? ` ${t("sim_done_best")} ${fieldsOf(top.area)}, ${short === "none" ? t("seal_none") : rates}.` : "";
    const blocks = data.book ? ` ${fill(t(heatedBook(data) ? "aq_done" : "bk_done"), {n: data.book.length})}` : "";
    if (data.status === "stopped") tabTitle(); else searchOver(`${t("title_ready")}${blocks ? `:${blocks}` : top ? `: ${fieldsOf(top.area)}` : ""}`);
    setStatus(`${t(data.status === "stopped" ? "sim_done_stop" : "sim_done_conv")} ${fmtNum(data.elapsed_sec)} s.${blocks || result}${data.stop_reason === "beaten" ? ` ${t("sim_done_beaten")}` : ""}`);
    if (data.stop_reason === "beaten") { el("btnOn").classList.remove("hidden"); move(el("btnOn"), [{opacity: 0, transform: "translateX(12px)"}, {opacity: 1, transform: "none"}], 260); }
  } catch (err) {
    console.error(err);
    if (!activeSimId) { setStatus(String(err), true); return; }
    // The computer may have just woken up or be busy; the search itself goes on in the app
    if (++pollFailures < 30) { setStatus(t("reconnecting")); setTimeout(pollSimulation, 1000); return; }
    endSearch();
    setStatus(t("lost"), true);
  }
}

