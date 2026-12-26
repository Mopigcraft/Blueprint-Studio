// How the search works, as a picture (1.0.1). Four stations on a belt: count the machines, the ways of building race each
// other, the smallest one wins, the test in Factorio. Below them the race itself: a lane for every way of building, its
// bar as long as its smallest layout, so the shortest bar wins. Built once per language; every poll only changes classes,
// widths and texts, so the animations run on without restarting.

const FL_STATIONS = ["plan", "race", "pick", "test"];
const FL_WAYS = {  // way of building: its steps in the search
  whole: ["whole"], cells: ["cells", "puzzle", "tighten", "modules"], block: ["block"], rows: ["rows"], parts: ["parts", "join"],
};
const FL_ALGO = {cells: "puzzle", block: "block", rows: "rows"};  // a way left out says why through its algorithm
// Small pictures on a 24-tile grid, in the line style of the page
const FL_ICONS = {
  plan: "M7 4h10v16H7zM10 8h4M10 12h4M10 16h2",
  race: "M4 6h10M4 12h14M4 18h7M20 3v18",
  pick: "M8 4h8v5a4 4 0 0 1-8 0zM6 5H4a3 3 0 0 0 4 4M18 5h2a3 3 0 0 1-4 4M12 13v4M8 20h8",
  test: "M9 4h6M10 4v6l-5 9h14l-5-9V4M8 15h8",
  whole: "M4 5h16M4 19h16M6 9h4v6H6zM14 9h4v6h-4z",
  cells: "M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z",
  block: "M5 5h14v14H5z",
  rows: "M4 5h16v3H4zM4 10.5h16v3H4zM4 16h16v3H4z",
  parts: "M4 4h7v16H4zM13 4h7v7h-7zM13 13h7v7h-7z",
  refinery: "M5 20V9h4v11M11 20V4h4v16M17 20v-8h3v8M3 20h18",
  molten: "M5 5h14l-3 7H8zM12 12v4M7 20h10",
  extras: "M9 17h6M10 20h4M12 3a6 6 0 0 0-3 11h6a6 6 0 0 0-3-11z",
  power: "M13 3L5 14h6l-1 7 9-12h-6z",
  base: "M4 20V10l8-6 8 6v10zM10 20v-6h4v6",
  mcp: "M4 5h16v11H10l-4 4v-4H4zM9 9v3M15 9v3",
};
const FL_MORE = ["refinery", "molten", "extras", "power", "base", "mcp"];  // what is built without a race, in words only
const flIcon = name => {
  const svg = svgEl("svg", {viewBox: "0 0 24 24", class: "fl-ico", "aria-hidden": "true"});
  svg.append(svgEl("path", {d: FL_ICONS[name]}));
  return svg;
};
const flMake = (tag, cls, text) => {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== undefined) n.textContent = text;
  return n;
};

function buildFlow() {
  const box = el("flow");
  if (box.dataset.built === currentLang) return;
  box.dataset.built = currentLang;
  const line = flMake("ol", "fl-line");
  line.setAttribute("aria-label", t("fl_aria"));
  FL_STATIONS.forEach((name, i) => {
    if (i) {  // the belt into this station: items ride on it while the station works
      const belt = flMake("li", "fl-belt");
      belt.setAttribute("aria-hidden", "true");
      belt.dataset.to = name;
      for (let k = 0; k < 3; k++) belt.append(flMake("i"));
      line.append(belt);
    }
    const st = flMake("li", "fl-st");
    st.dataset.name = name;
    const badge = flMake("span", "fl-badge");
    const tick = svgEl("svg", {viewBox: "0 0 24 24", class: "fl-tick", "aria-hidden": "true"});
    tick.append(svgEl("path", {d: "M6 12.5l4 4 8-9"}));
    badge.append(flIcon(name), tick);
    st.append(badge, flMake("b", "fl-name", t(`st_${name}`)), flMake("small", "fl-say", ""));
    line.append(st);
  });
  const race = flMake("section", "fl-race");
  race.append(flMake("h3", "fl-race-head", t("race_title")));
  const lanes = flMake("div", "fl-lanes");
  for (const way of Object.keys(FL_WAYS)) {
    const lane = flMake("div", "fl-lane");
    lane.dataset.way = way;
    const who = flMake("div", "fl-who");
    who.append(flIcon(way), flMake("b", "", t(`way_${way}`)), flMake("small", "", t(`wd_${way}`)));
    const track = flMake("div", "fl-track");
    track.append(flMake("i", "fl-bar"));
    lane.append(who, track, flMake("span", "fl-val"), flMake("span", "fl-tag"));
    lanes.append(lane);
  }
  race.append(lanes, flMake("p", "fl-skipped"));
  const more = flMake("section", "fl-race fl-more");
  more.append(flMake("h3", "fl-race-head", t("fm_title")));
  const list = flMake("div", "fl-more-list");
  for (const name of FL_MORE) {
    const one = flMake("div", "fl-who");
    one.append(flIcon(name), flMake("b", "", t(`fm_${name}`)), flMake("small", "", t(`fm_${name}_d`)));
    list.append(one);
  }
  more.append(list);
  box.replaceChildren(line, race, more);
}

// The way of building a layout comes from: a shape people build, one block, long rows or cells in a puzzle
function flWayOf(v, ways) {
  if (!v) return "";
  if ((v.strategy_tag || "").split("|")[1] === "bare") return "whole";
  if (v.algorithm === "block" || v.algorithm === "rows") return v.algorithm;
  return ways.parts === v.area ? "parts" : "cells";
}

function renderFlow() {
  buildFlow();
  const sim = currentSim, steps = (sim && sim.steps) || [];
  const by = Object.fromEntries(steps.map(x => [x.name, x]));
  const started = steps.length > 0;
  const ended = started && !!sim.status && sim.status !== "running" && sim.status !== "verifying";
  const ways = (sim && sim.ways) || {}, tests = (sim && sim.tests) || [];
  const algos = Object.fromEntries(((sim && sim.algorithms) || []).map(a => [a.name, a]));
  const top = sim && sim.variants && sim.variants[0];
  const goal = (sim && sim.target_items_per_sec) || 0;

  // Every way: running while one of its steps works; done once one of them is done; left out when none of them ran
  // before the race was over (the test in the game starts once it is)
  const testing = by.test && by.test.state === "running";
  const over = ended || testing || (by.test && by.test.state === "done");
  const wayState = way => {
    const own = FL_WAYS[way].map(n => by[n]).filter(Boolean);
    if (!started) return "idle";
    if (own.some(x => x.state === "running")) return "running";
    if (own.some(x => x.state === "done")) return "done";
    return !own.length || over || own.every(x => x.state === "skipped") ? "skipped" : "waiting";
  };
  const states = Object.fromEntries(Object.keys(FL_WAYS).map(w => [w, wayState(w)]));
  // separate parts are only for huge factories: they count once they run
  const racing = Object.keys(FL_WAYS).filter(w => states[w] !== "skipped" && (w !== "parts" || states[w] === "running" || states[w] === "done"));
  const sizes = racing.map(w => ways[w] || 0).filter(a => a > 0);
  const most = Math.max(1, ...sizes), least = sizes.length ? Math.min(...sizes) : 0;
  const raceOn = racing.some(w => states[w] === "running");
  const raceDone = started && !raceOn && over;
  const winWay = ended && top ? flWayOf(top, ways) : "";

  // 1. The four stations and the belts between them
  const made = top ? measured(sim, top) : null;
  const lastTest = tests[tests.length - 1];
  const rate = (r, g) => fill(t("st_test_s"), {r: fmtNum(r, 2), g: fmtNum(g, 2)});
  const st = {plan: "idle", race: "idle", pick: "idle", test: "idle"}, say = {plan: "", race: "", pick: "", test: ""};
  if (started) {
    st.plan = by.plan ? by.plan.state : "done";
    const n = by.plan && by.plan.detail && by.plan.detail.machines;
    say.plan = n ? fill(t("st_plan_s"), {n: fmtNum(n)}) : "";
    st.race = raceOn ? "running" : raceDone ? "done" : "waiting";
    say.race = fill(t("st_race_s"), {k: racing.filter(w => states[w] === "done").length, n: racing.length});
    st.pick = raceDone && top ? "done" : least ? "live" : "waiting";
    say.pick = raceDone && top ? fieldsOf(top.area) : least ? fill(t("st_pick_s"), {a: fieldsOf(least)}) : "";
    if (testing) { st.test = "running"; say.test = t(simKey("st_test_run")); }
    else if (ended && made) { const need = goalOf(sim, top); st.test = simPasses(made.rate, need) ? "done" : "bad"; say.test = rate(made.rate, need); }
    else if (lastTest) { st.test = "live"; say.test = `${lastTest.ok ? "✓" : "✕"} ${rate(lastTest.real, lastTest.goal)}`; }
    else if (ended) { st.test = "skipped"; say.test = t(simKey("st_test_off")); }
    else st.test = "waiting";
  }
  const box = el("flow");
  box.querySelector('.fl-st[data-name="test"] .fl-name').textContent = t(simKey("st_test"));
  for (const node of box.querySelectorAll(".fl-st")) {
    const name = node.dataset.name;
    node.className = `fl-st ${st[name]}`;
    node.querySelector(".fl-say").textContent = say[name];
  }
  for (const belt of box.querySelectorAll(".fl-belt")) {
    const s = st[belt.dataset.to];
    belt.className = `fl-belt${s === "running" ? " live" : s === "done" || s === "bad" ? " used" : ""}`;
  }

  // 2. The race: one lane for every way that runs or ran, the shortest bar leads
  for (const lane of box.querySelectorAll(".fl-lane")) {
    const w = lane.dataset.way, s = states[w], a = ways[w] || 0;
    const lead = a > 0 && a === least && !ended, won = w === winWay, lost = ended && !won;
    const none = s === "done" && !a;  // it ended without a working layout
    lane.className = `fl-lane ${s}${a ? " has" : ""}${lead ? " lead" : ""}${won ? " won" : ""}${lost || none ? " lost" : ""}`;
    lane.hidden = started ? !racing.includes(w) : w === "parts";
    lane.querySelector(".fl-bar").style.width = a ? `${Math.max(4, (a / most) * 100)}%` : s === "running" ? "100%" : "0%";
    lane.querySelector(".fl-val").textContent = a ? fieldsOf(a) : "";
    lane.querySelector(".fl-tag").textContent = won ? t("race_won") : lead ? t("race_lead") : s === "running" ? t("race_search")
      : s === "waiting" ? t("race_wait") : none ? t("race_none") : "";
  }
  const left = started ? Object.keys(FL_WAYS).filter(w => states[w] === "skipped" && (w !== "parts" || algos.parts)) : [];
  const skipped = box.querySelector(".fl-skipped");
  skipped.textContent = left.length ? fill(t("race_skipped"), {w: left.map(w => t(`way_${w}`)).join(", ")}) : "";
  skipped.title = left.map(w => {
    const note = FL_ALGO[w] && algos[FL_ALGO[w]] && algos[FL_ALGO[w]].note;
    return note ? `${t(`way_${w}`)}: ${t(`n_${note}`)}` : "";
  }).filter(Boolean).join("\n");

  // 3. In words: what works now, what it has done so far
  const now = steps.find(x => x.state === "running");
  const card = el("flowNow");
  const head = card.querySelector("b"), body = card.querySelector("p"), facts = card.querySelector("small");
  if (!started) {
    head.textContent = t("flow_idle_t"); body.textContent = t(simKey("fl_idle_b")); facts.textContent = "";
  } else if (now) {
    head.textContent = fill(t("flow_now"), {s: t(now.name === "test" ? simKey("r_test") : `r_${now.name}`)});
    const words = k => ["cells", "test"].includes(now.name) ? simKey(k) : k;
    body.textContent = t(words(`fx_${now.name}`)) || t(words(`rd_${now.name}`));
    facts.textContent = Object.entries(now.detail || {}).map(([k, n]) => `${t(`f_${k}`)} ${k === "tries" ? fmtCount(n) : fmtNum(n)}`).join(", ");
  } else if (ended) {
    head.textContent = t("flow_done_t");
    body.textContent = top ? fill(t("fl_done_b"), {a: fieldsOf(top.area), w: t(`way_${winWay}`)}) : t("no_working");
    facts.textContent = "";
  } else {
    head.textContent = t("flow_between"); body.textContent = ""; facts.textContent = "";
  }
  card.dataset.step = now ? now.name : "";
}
