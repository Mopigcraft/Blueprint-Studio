// How the search works, as a picture (4.14.8): every step is a machine, the steps are joined by belts, and items ride
// the belt into the step that works now. Parallel ways (the whole factory at once, cells and a puzzle, long rows, parts
// of a very big factory) meet where the smallest layout wins, and that one goes to the test in Factorio.
// Built once; every poll only changes classes and texts, so the animation runs on without restarting.

const FLOW_W = 900, FLOW_H = 440;
const FLOW_NODES = {
  plan: [56, 225],
  block: [360, 34], whole: [360, 124],
  cells: [190, 225], puzzle: [320, 225], tighten: [450, 225], modules: [580, 225],
  rows: [400, 305],
  parts: [320, 377], join: [480, 377],
  pick: [715, 225], test: [845, 225],
};
const FLOW_EDGES = [
  ["plan", "block"], ["plan", "cells"], ["cells", "puzzle"], ["puzzle", "tighten"], ["tighten", "modules"], ["modules", "pick"],
  ["block", "pick"], ["plan", "whole"], ["whole", "pick"], ["plan", "rows"], ["rows", "pick"], ["plan", "parts"], ["parts", "join"], ["join", "pick"], ["pick", "test"],
];
// Small pictures on a 24-tile grid, in the line style of the page
const FLOW_ICONS = {
  plan: "M7 4h10v16H7zM10 8h4M10 12h4M10 16h2",
  block: "M5 5h14v14H5z",
  whole: "M4 5h16M4 19h16M6 9h4v6H6zM14 9h4v6h-4z",
  cells: "M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z",
  puzzle: "M4 4h7v3a2 2 0 1 0 0 4v2H4zM13 4h7v9h-3a2 2 0 1 0-4 0zM4 15h9v5H4zM15 15h5v5h-5z",
  tighten: "M3 12h6M6 9l3 3-3 3M21 12h-6M18 9l-3 3 3 3M12 4v16",
  modules: "M4 6h16M4 12h16M4 18h16M8 4v4M16 10v4M10 16v4",
  rows: "M4 5h16v3H4zM4 10.5h16v3H4zM4 16h16v3H4z",
  parts: "M4 4h7v16H4zM13 4h7v7h-7zM13 13h7v7h-7z",
  join: "M4 6h6l4 6-4 6H4M14 12h6M17 9l3 3-3 3",
  pick: "M8 4h8v5a4 4 0 0 1-8 0zM6 5H4a3 3 0 0 0 4 4M18 5h2a3 3 0 0 1-4 4M12 13v4M8 20h8",
  test: "M9 4h6M10 4v6l-5 9h14l-5-9V4M8 15h8",
};
const FLOW_R = 22;

function flowPath(a, b) {
  const [x1, y1] = FLOW_NODES[a], [x2, y2] = FLOW_NODES[b];
  const sx = x1 + FLOW_R, ex = x2 - FLOW_R, mx = (sx + ex) / 2;
  return y1 === y2 ? `M${sx} ${y1}H${ex}` : `M${sx} ${y1}C${mx} ${y1} ${mx} ${y2} ${ex} ${y2}`;
}

// A long name on two lines, split at the space nearest its middle
function flowLines(text) {
  if (text.length <= 12 || !text.includes(" ")) return [text];
  const mid = text.length / 2;
  let at = -1;
  for (let i = 0; i < text.length; i++) if (text[i] === " " && (at < 0 || Math.abs(i - mid) < Math.abs(at - mid))) at = i;
  return [text.slice(0, at), text.slice(at + 1)];
}

function buildFlow() {
  const box = el("flow");
  if (box.dataset.built === currentLang) return;
  box.dataset.built = currentLang;
  const svg = svgEl("svg", {viewBox: `0 0 ${FLOW_W} ${FLOW_H}`, class: "flow-svg", role: "img"});
  svg.setAttribute("aria-label", t("flow_aria"));
  const edges = svgEl("g", {class: "f-edges"});
  for (const [a, b] of FLOW_EDGES) {
    const g = svgEl("g", {class: "f-edge", "data-a": a, "data-b": b});
    const d = flowPath(a, b);
    g.append(svgEl("path", {d, class: "f-bed"}), svgEl("path", {d, class: "f-belt"}));
    // three items riding the belt; they show only while the step at its end works
    for (let k = 0; k < 3; k++) {
      const item = svgEl("rect", {x: -3.5, y: -3.5, width: 7, height: 7, rx: 1.5, class: "f-item"});
      const move = svgEl("animateMotion", {dur: "1.8s", repeatCount: "indefinite", begin: `${-k * 0.6}s`, path: d, rotate: "auto"});
      item.append(move);
      g.append(item);
    }
    edges.append(g);
  }
  const nodes = svgEl("g", {class: "f-nodes"});
  for (const [name, [x, y]] of Object.entries(FLOW_NODES)) {
    const g = svgEl("g", {class: "f-node", "data-name": name, transform: `translate(${x} ${y})`});
    g.append(svgEl("circle", {r: FLOW_R + 7, class: "f-halo"}), svgEl("circle", {r: FLOW_R, class: "f-body"}));
    const icon = svgEl("path", {d: FLOW_ICONS[name], class: "f-icon", transform: "translate(-12 -12)"});
    const tick = svgEl("path", {d: "M-6 0l4 4 8-9", class: "f-tick"});
    const label = svgEl("text", {y: FLOW_R + 17, class: "f-label"});
    flowLines(name === "pick" ? t("flow_pick") : t(`r_${name}`)).forEach((line, k) => {
      const span = svgEl("tspan", {x: 0, dy: k ? 14 : 0});
      span.textContent = line;
      label.append(span);
    });
    const time = svgEl("text", {y: -FLOW_R - 9, class: "f-time"});
    g.append(icon, tick, label, time);
    const title = svgEl("title", {});
    title.textContent = name === "pick" ? t("flow_pick_d") : t(`rd_${name}`);
    g.append(title);
    nodes.append(g);
  }
  // the other ways, named left of where they start (the cells and the puzzle are the main line)
  const lanes = svgEl("g", {class: "f-lanes"});
  for (const [key, node] of [["flow_lane_whole", "block"], ["flow_lane_parts", "parts"]]) {
    const [x, y] = FLOW_NODES[node];
    const tx = svgEl("text", {x: x - FLOW_R - 12, y: y + 4, class: "f-lane", "text-anchor": "end"});
    tx.textContent = t(key);
    lanes.append(tx);
  }
  svg.append(edges, lanes, nodes);
  box.replaceChildren(svg);
}

// States from the search: waiting, running, done, skipped. "pick" is done once the test starts or the search ends.
function renderFlow() {
  buildFlow();
  const steps = (currentSim && currentSim.steps) || [];
  const by = Object.fromEntries(steps.map(x => [x.name, x]));
  const ended = currentSim && currentSim.status && currentSim.status !== "running";
  const test = by.test;
  const pickState = test && test.state !== "waiting" ? "done" : ended ? "done" : by.modules && by.modules.state === "done" ? "running" : "waiting";
  const state = name => name === "pick" ? (steps.length ? pickState : "idle") : by[name] ? by[name].state : (steps.length ? "skipped" : "idle");
  // Once a layout has won, its way lights up and the ways that lost step back
  const top = currentSim && currentSim.variants && currentSim.variants[0];
  // a shape people build ("bare") counts as a puzzle cell in the ranking, but here it has its own way
  const shape = top && (top.strategy_tag || "").split("|")[1] === "bare";
  const way = !top || (!ended && !(test && test.state !== "waiting")) ? null
    : shape ? ["plan", "whole", "pick", "test"]
    : top.algorithm === "block" ? ["plan", "block", "pick", "test"]
    : top.algorithm === "rows" ? ["plan", "rows", "pick", "test"]
    : by.parts && by.parts.state === "done" ? ["plan", "parts", "join", "pick", "test"]
    : ["plan", "cells", "puzzle", "tighten", "modules", "pick", "test"];
  const onWay = (a, b) => way && way.includes(a) && way.includes(b) && way.indexOf(b) === way.indexOf(a) + 1;
  const box = el("flow");
  box.classList.toggle("has-winner", !!way);
  for (const g of box.querySelectorAll(".f-node")) {
    const name = g.dataset.name, s = state(name);
    g.setAttribute("class", `f-node ${s}${way ? (way.includes(name) ? " won" : " lost") : ""}`);
    const x = by[name];
    g.querySelector(".f-time").textContent = x && (x.state === "running" || x.state === "done") && x.seconds >= 0.5 ? `${fmtNum(x.seconds, 0)} s` : "";
  }
  for (const g of box.querySelectorAll(".f-edge")) {
    const a = state(g.dataset.a), b = state(g.dataset.b);
    const live = b === "running" && (a === "done" || a === "running");
    const used = a === "done" && (b === "done" || b === "running");
    const won = onWay(g.dataset.a, g.dataset.b);
    g.setAttribute("class", `f-edge${live ? " live" : used ? " used" : ""}${a === "skipped" || b === "skipped" ? " skipped" : ""}${way ? (won ? " won" : " lost") : ""}`);
  }
  // In words: what works now, what it has done so far
  const now = steps.find(x => x.state === "running");
  const card = el("flowNow");
  const head = card.querySelector("b"), body = card.querySelector("p"), facts = card.querySelector("small");
  if (!steps.length) {
    head.textContent = t("flow_idle_t"); body.textContent = t("flow_idle_b"); facts.textContent = "";
  } else if (now) {
    head.textContent = fill(t("flow_now"), {s: t(`r_${now.name}`)});
    body.textContent = t(`fx_${now.name}`) || t(`rd_${now.name}`);
    facts.textContent = Object.entries(now.detail || {}).map(([k, n]) => `${t(`f_${k}`)} ${k === "tries" ? fmtCount(n) : fmtNum(n)}`).join(", ");
  } else if (ended) {
    head.textContent = t("flow_done_t");
    const top = currentSim.variants && currentSim.variants[0];
    body.textContent = top ? fill(t("flow_done_b"), {a: fieldsOf(top.area), w: shape ? t("r_whole") : t(`a_${top.algorithm}`)}) : t("no_working");
    facts.textContent = "";
  } else {
    head.textContent = t("flow_between"); body.textContent = ""; facts.textContent = "";
  }
  card.dataset.step = now ? now.name : "";
}
