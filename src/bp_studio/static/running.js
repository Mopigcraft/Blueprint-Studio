// A search or a test in Factorio goes on when the player turns to another mode. A quiet strip under the top bar says so,
// leads back and stops it. It only looks at what the modes already know: nothing in them has to tell it.

// ---- work in other modes ----
// `jobs`: what runs now, {key, mode, game, seconds}; `seconds` is null when the mode does not count them itself.
// `since` remembers when each was first seen. Returned: the ones that do not belong to the mode on the screen
function workElsewhere(mode, jobs, since, now) {
  for (const key of Object.keys(since)) if (!jobs.some(j => j.key === key)) delete since[key];
  for (const j of jobs) since[j.key] ??= now;
  return jobs.filter(j => j.mode !== mode).map(j => ({
    ...j, words: `run_${j.key}${j.game && (j.key === "line" || j.key === "mall") ? "_game" : ""}`,
    seconds: Math.floor(j.seconds ?? (now - since[j.key]) / 1000),
  }));
}
// ---- end of work in other modes ----

const RUN = {since: {}, rows: new Map(), stopping: new Set()};

function runMode() {
  const has = c => document.body.classList.contains(c);
  return ["scrap", "platform", "power", "own"].find(m => has(`mode-${m}`)) || (has("mode-mall") ? "mall" : "line");
}

function runJobs() {
  const jobs = [];
  if (activeSimId) jobs.push({key: "line", mode: "line", game: currentSim?.status === "verifying", seconds: currentSim?.elapsed_sec ?? 0});
  else if (lineMeasuring) jobs.push({key: "line", mode: "line", game: true, seconds: null, endless: true});  // no way to stop it
  if (MALL.busy || MALL.checking) jobs.push({key: "mall", mode: "mall", game: !!MALL.checking, seconds: null});
  if (OWN.busy) jobs.push({key: "own", mode: "own", seconds: null});
  if (POWER.busy) jobs.push({key: "power", mode: "power", seconds: null});
  if (PLATFORM.busy) jobs.push({key: "platform", mode: "platform", seconds: null});
  if (SCRAP.sim) jobs.push({key: "scrap", mode: "scrap", seconds: null});
  return jobs;
}

// The same as the Stop button of the mode itself
const RUN_STOP = {
  line: () => el("btnStop").click(), mall: () => el("mlStopSearch").click(), own: () => el("owStop").click(),
  power: () => powerStop(), platform: () => platformStop(), scrap: () => el("scStop").click(),
};

function runRow(job) {
  const row = document.createElement("div"), inner = document.createElement("div"), line = document.createElement("div");
  const go = document.createElement("button"), stop = document.createElement("button"), dot = document.createElement("i"), said = document.createElement("span");
  row.className = "run"; line.className = "run-line";
  go.type = stop.type = "button"; go.className = "btn run-go"; stop.className = "btn run-stop";
  dot.setAttribute("aria-hidden", "true");
  go.append(dot, said);
  go.onclick = () => { pickMode(job.mode); el("btnMode").focus({preventScroll: true}); runTick(); };  // the strip goes: the keyboard must not fall off
  stop.onclick = () => { RUN.stopping.add(job.key); RUN_STOP[job.key](); runTick(); };
  line.append(go, stop); inner.append(line); row.append(inner);
  el("running").append(row);
  void row.offsetWidth;  // so that it opens from nothing
  return {row, go, stop, said};
}

function runTick() {
  const jobs = workElsewhere(runMode(), runJobs(), RUN.since, performance.now());
  for (const key of [...RUN.stopping]) if (!(key in RUN.since)) RUN.stopping.delete(key);
  for (const job of jobs) {
    let it = RUN.rows.get(job.key);
    if (!it) RUN.rows.set(job.key, it = runRow(job));
    it.row.classList.add("on");
    it.row.inert = false;
    const stopping = RUN.stopping.has(job.key);
    const words = fill(t(job.words), {s: clockTime(job.seconds)});
    if (it.said.textContent !== words) it.said.textContent = words;
    it.go.title = t("run_back");
    it.stop.textContent = t(stopping ? "btn_stopping" : "btn_stop");
    it.stop.hidden = !!job.endless;
    offFor(it.stop, stopping ? "why_busy" : "");
  }
  for (const [key, it] of RUN.rows) {
    if (jobs.some(j => j.key === key) || !it.row.classList.contains("on")) continue;
    it.row.classList.remove("on");
    it.row.inert = true;
    setTimeout(() => { if (!it.row.classList.contains("on")) { it.row.remove(); RUN.rows.delete(key); } }, calmMotion.matches ? 0 : 300);
  }
}
setInterval(runTick, 500);
// at once when the mode changes
new MutationObserver(runTick).observe(document.body, {attributes: true, attributeFilter: ["class"]});
