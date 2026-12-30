// Own blueprint: paste a blueprint string, see what it makes and what holds it back, then the same on less ground or with
// faster belts where they help. The drawing is the canvas of the production line, lent as in the mall (MALL_STAGE).

const OWN = {job: null, have: -1, draft: null, before: null, after: null, show: "before", busy: false, last: null,
  asked: [], answers: {}, ways: {}, look: null,
  gear: {goal: "smaller", seconds: "60", top_belt: "turbo-transport-belt", top_arm: "", top_machine: "", modules: "0", beacons: "", swap: ""}};
// What may be better in "more output": the control on the page and the setting it holds
const OW_MORE = {owBelt: "top_belt", owArm: "top_arm", owMachine: "top_machine", owMods: "modules", owBeacons: "beacons", owSwap: "swap"};
(() => {
  const kept = PREFS.own;
  if (kept && typeof kept === "object") for (const k of Object.keys(OWN.gear)) if (typeof kept[k] === "string") OWN.gear[k] = kept[k];
})();
const ownPrefs = () => OWN.gear;
const owName = n => GAME_NAMES[n] || (typeof mlName === "function" ? mlName(n) : pretty(n));
const owRate = x => x == null ? "–" : `${fmtNum(x, x >= 10 ? 1 : x >= 1 ? 2 : 3)}/s`;

function ownStage(view, fit) {
  const stage = document.querySelector("main.stage");
  if (!MALL_STAGE.home) MALL_STAGE.home = {parent: stage.parentElement, next: stage.nextElementSibling};
  // the search goes on in the background: its pictures wait for the player's return (ownOpen)
  if (!view || el("ownView").classList.contains("hidden")) return;
  if (!MALL_STAGE.on) {
    MALL_STAGE.saved = {bpState, panX, panY, scale, worldW, worldH};
    MALL_STAGE.on = true;
    el("owStageSlot").append(stage);
  }
  MALL_STAGE.shown = view;
  drawSvg(view, fit);
}

function ownOpen() {
  ownFace();
  const side = OWN[OWN.show] || OWN.before;
  const view = side ? side.view : OWN.draft;
  if (view) ownStage(view, true);
}

function ownFace() {
  // here and not once at the start: the names of the game come a moment after the page
  for (const id of ["owBelt", "owArm", "owMachine"]) {
    for (const o of el(id).options) o.textContent = o.value ? owName(o.value) : t(o.dataset.i18n);
    const words = [...el(id).options].map(o => o.textContent).join("|");
    if (el(id).dataset.words !== words) { el(id).dataset.words = words; skinSelect(el(id), n => n); }  // a picture at every name
  }
  for (const b of document.querySelectorAll("#owGoal .om-btn")) {
    const on = b.dataset.goal === OWN.gear.goal;
    b.classList.toggle("active", on); b.setAttribute("aria-pressed", String(on));
  }
  el("owGoalWhat").textContent = t(OWN.gear.goal === "smaller" ? "ow_smaller_d" : "ow_faster_d");
  el("owTimeBox").classList.toggle("folded", OWN.gear.goal !== "smaller");
  el("owMoreBox").classList.toggle("folded", OWN.gear.goal !== "faster");
  el("owTime").value = OWN.gear.seconds;
  for (const [id, key] of Object.entries(OW_MORE)) {
    const box = el(id);
    if (box.type === "checkbox") { box.checked = !!OWN.gear[key]; offFor(box, OWN.gear.modules === "0" ? "why_mods" : "", "owMods"); } else box.value = OWN.gear[key];
  }
  const text = el("owText").value.trim();
  offFor(el("owRead"), OWN.busy ? "why_busy" : !text ? "why_paste" : OWN.asked.some(a => !OWN.answers[a.id]) ? "why_answer" : "", OWN.busy ? "owStop" : text ? "" : "owText");
  offFor(el("owGo"), OWN.busy ? "why_busy" : !OWN.before ? "why_no_count" : !(OWN.before.rate > 0) ? "why_no_rate" : "", OWN.busy ? "owStop" : "");
  el("owStop").classList.toggle("hidden", !OWN.busy);
}

function owLine(label, value, extra) {
  const d = document.createElement("div"), s = document.createElement("span"), b = document.createElement("b");
  s.textContent = label; b.textContent = value;
  d.append(s, b);
  if (extra) { const i = document.createElement("small"); i.className = "ml-muted"; i.textContent = extra; d.append(i); }
  return d;
}

function owLimit(limit) {
  const a = limit.args || {};
  return fill(t("ow_l_" + limit.code), {recipe: a.recipe ? owName(a.recipe) : "", n: a.count || "", names: (a.names || []).map(owName).join(", ")});
}

function ownRender() {
  const b = OWN.before, a = OWN.after && !OWN.after.none ? OWN.after : null;
  el("owResult").classList.toggle("hidden", !b);
  el("owEmpty").classList.toggle("hidden", !!b || !!OWN.draft);
  el("owEmpty").textContent = OWN.busy ? "" : t("ow_empty");  // while it works, the card with the cogs says so
  if (!b) return;
  el("owWhat").replaceChildren(makeIcon(b.product), owName(b.product));
  const now = OWN.show === "after" && a ? a : b;
  owProducts(b, now);
  const pct = a ? Math.round((a.area / b.area - 1) * 100) : 0;
  el("owKpis").replaceChildren(
    owLine(t("ow_rate"), owRate(now.real != null ? now.real : now.rate != null ? now.rate : b.rate), t(now.real != null ? "ow_by_game" : "ow_by_sim")),
    owLine(t("ow_most"), owRate(b.most), t("ow_most_d")),
    owLine(t("ow_size"), `${now.width}×${now.height}`, `${fmtNum(now.area)} ${t("ow_tiles")}${now === a && pct ? ` (${pct}%)` : ""}`));
  if (OWN.last === "faster" && a && b.power_mw != null && a.power_mw != null) el("owKpis").append(owLine(t("ow_power"), `${fmtNum(b.power_mw, b.power_mw >= 10 ? 0 : 1)} → ${fmtNum(a.power_mw, a.power_mw >= 10 ? 0 : 1)} MW`, t("ow_power_d")));
  owChanges(OWN.last === "faster" && a && a.changes || []);
  el("owLimit").textContent = now.limit ? owLimit(now.limit) : t("ow_searching");
  const notes = (b.notes || []).filter((n, i, all) => all.findIndex(m => m.code === n.code) === i).map(n => {
    const li = document.createElement("li"); li.textContent = fill(t("ow_n_" + n.code), {...n.args, ...(n.args && n.args.name ? {name: owName(n.args.name)} : {})}); return li;
  });
  el("owNotes").replaceChildren(...notes);
  el("owStages").replaceChildren(...(now.stages || b.stages).map(s => {
    const li = document.createElement("li"), name = document.createElement("span"), bar = document.createElement("i"), pc = document.createElement("b");
    name.className = "ml-name"; name.append(makeIcon(s.recipe), `${s.machines} × ${owName(s.recipe)}`);
    bar.className = "ow-bar"; bar.style.setProperty("--full", String(Math.min(1, s.working)));
    pc.textContent = `${Math.round(Math.min(1, s.working) * 100)}%`;
    li.title = fill(t("ow_stage_tip"), {m: owName(s.machine), r: owRate(s.most)});
    li.append(name, bar, pc);
    return li;
  }));
  el("owNeeds").replaceChildren(...(now.needs || b.needs).map(n => {
    const li = document.createElement("li"), name = document.createElement("span"), r = document.createElement("b");
    name.className = "ml-name";
    const names = [...new Set(n.names.filter(Boolean))];
    for (const x of names) name.append(makeIcon(x));
    name.append(names.map(owName).join(" + "));
    r.textContent = n.kind === "fluid" ? t("ow_pipe") : n.kind === "chest" ? owRate(n.rate) : `${owRate(n.rate)} · ${Math.round(Math.min(1, n.full) * 100)}%`;
    li.append(name, r);
    return li;
  }));
  ownWays(b.ways_in || []);
  el("owSwitch").classList.toggle("folded", !a);
  for (const x of document.querySelectorAll("#owSwitch .om-btn")) {
    const on = x.dataset.show === OWN.show;
    x.classList.toggle("active", on); x.setAttribute("aria-pressed", String(on));
  }
  el("owCopy").classList.toggle("hidden", !(a && a.blueprint));
  const none = OWN.after && OWN.after.none;
  const said = none ? t(OWN.last === "smaller" ? "ow_none_smaller" : "ow_none_faster")
    : a && a.blueprint ? fill(t(OWN.last === "faster" ? "ow_done_faster" : "ow_done_smaller"), {p: OWN.last === "faster" ? owGain(b, a) : Math.abs(pct), a: owRate(b.real != null ? b.real : b.rate), b: owRate(a.real != null ? a.real : a.rate), n: a.belts || 0}) : "";
  // The game has the last word: a result it does not confirm says so
  const low = a && a.real != null && b.real != null && a.real < b.real * .97;
  el("owSaid").textContent = low ? fill(t("ow_low"), {a: owRate(b.real), b: owRate(a.real)}) : said;
  el("owSaid").classList.toggle("warn", !!low);
}

const owGain = (b, a) => {
  const from = b.real != null && a.real != null ? b.real : b.rate, to = b.real != null && a.real != null ? a.real : a.rate;
  return from > 0 ? Math.round((to / from - 1) * 100) : 0;
};

function owChanges(all) {
  el("owChangesBox").classList.toggle("folded", !all.length);
  if (!all.length) return;
  el("owChanges").replaceChildren(...all.map(c => {
    const li = document.createElement("li"), name = document.createElement("span");
    name.className = "ml-name";
    name.append(makeIcon(c.to || c.from), !c.from ? fill(t("ow_added"), {n: c.count, b: owName(c.to)}) : !c.to ? fill(t("ow_removed"), {n: c.count, a: owName(c.from)})
      : `${c.count} × ${owName(c.from)} → ${owName(c.to)}`);
    li.append(name);
    return li;
  }));
}

// What lies on every belt that comes in: guessed, and the player can say otherwise. The belt being looked at is ringed
function ownWays(all) {
  const box = el("owWaysList");
  el("owWays").classList.toggle("hidden", !all.length);
  el("owWaysAuto").classList.toggle("hidden", !Object.keys(OWN.ways).length);
  box.replaceChildren(...all.map((w, i) => {
    const li = document.createElement("li"), no = document.createElement("b");
    no.textContent = String(i + 1);
    const lanes = OWN.ways[`${w.x},${w.y}`] || w.lanes;
    const picks = [0, 1].map(lane => {
      const s = document.createElement("select");
      s.append(new Option(t("ow_ways_none"), ""), ...w.want.map(n => new Option(owName(n), n)));
      s.value = lanes[lane] || "";
      const label = document.createElement("label"); label.className = "ow-lane"; label.append(s);  // it takes the focus while the list is off
      offFor(s, OWN.busy ? "why_busy" : "", "owStop");
      s.setAttribute("aria-label", fill(t(lane ? "ow_ways_right" : "ow_ways_left"), {n: i + 1}));
      s.title = s.getAttribute("aria-label");
      return s;
    });
    const look = on => { OWN.look = on ? [w.x, w.y, i + 1] : null; renderBlueprintCanvas(); };
    li.onmouseenter = li.onfocusin = () => look(true);
    li.onmouseleave = li.onfocusout = () => look(false);
    for (const s of picks) s.onchange = () => {
      // all belts are said together, so that the others stay as they were found
      if (!Object.keys(OWN.ways).length) for (const o of all) OWN.ways[`${o.x},${o.y}`] = [...o.lanes];
      OWN.ways[`${w.x},${w.y}`] = picks.map(p => p.value);
      ownStart("read");
    };
    li.append(no, ...picks.map(s => s.parentElement));
    return li;
  }));
}

// A blueprint with parameters says what it needs to know before it can be counted
function ownAsk(asked) {
  OWN.asked = asked;
  if (!asked.length) OWN.answers = {};
  el("owAskBox").classList.toggle("folded", !asked.length);
  el("owAsk").replaceChildren(...asked.map((a, i) => {
    const label = document.createElement("label"), said = document.createElement("span"), box = document.createElement("select");
    label.className = "ow-field"; said.textContent = a.name || `${i + 1}.`;
    const names = a.options.map(n => [owName(n), n]).sort((x, y) => x[0].localeCompare(y[0]));
    box.append(new Option(t("ow_ask_pick"), ""), ...names.map(([shown, n]) => new Option(shown, n)));
    box.value = OWN.answers[a.id] || "";
    box.onchange = () => {
      OWN.answers[a.id] = box.value;
      ownForget(); ownFace();
      if (OWN.asked.every(x => OWN.answers[x.id])) ownStart("read");
    };
    label.append(said, box);
    return label;
  }));
}

// What else leaves the factory, and which of them counts as the main one
function owProducts(b, now) {
  const rate = p => p.real != null ? p.real : p.rate;
  const rates = new Map((now.products || b.products || []).map(p => [p.name, rate(p)]));
  el("owAlso").replaceChildren(...(b.products || []).slice(1).map(p => {
    const li = document.createElement("li"), name = document.createElement("span"), r = document.createElement("b");
    name.className = "ml-name"; name.append(makeIcon(p.name), owName(p.name));
    r.textContent = owRate(rates.get(p.name));
    li.append(name, r);
    return li;
  }));
  const choices = b.choices || [], box = el("owProduct");
  el("owProductBox").classList.toggle("folded", choices.length < 2);
  if (choices.join() !== [...box.options].map(o => o.value).join()) box.replaceChildren(...choices.map(n => new Option("", n)));
  for (const o of box.options) o.textContent = owName(o.value);
  box.value = b.product;
  offFor(box, OWN.busy ? "why_busy" : "", "owStop");
}

function ownShow(which, fit = false) {
  OWN.show = which;
  ownRender();
  const side = OWN[which];
  if (side && side.view) ownStage(side.view, fit);
}

function ownSay(text, bad = false) { sayError(el("owStatus"), el("owError"), text, bad); }

// The same over the drawing, with turning cogs, while the program works
function ownLive(text) {
  const card = el("owLive");
  card.hidden = !text;
  if (text) card.querySelector("span").textContent = text;
}

async function ownStart(goal) {
  const text = el("owText").value.trim();
  if (!text || OWN.busy) return;
  OWN.busy = true; OWN.have = -1; OWN.after = null; OWN.last = goal;
  if (goal === "read") OWN.before = OWN.draft = null;
  OWN.show = "before";
  ownFace(); ownRender();
  ownSay(t("ow_s_read"));
  ownLive(t("ow_s_read"));
  markInvalid(el("owText"), false);
  el("owBar").classList.add("on");
  try {
    const {id} = await mlPost("/api/own/start", {text, number: Number(el("owBook").value) || 0, product: el("owProduct").value, goal, seconds: Number(OWN.gear.seconds) || 60, answers: OWN.answers, entries: OWN.ways,
      top_belt: OWN.gear.top_belt, top_arm: OWN.gear.top_arm, top_machine: OWN.gear.top_machine, modules: Number(OWN.gear.modules) || 0,
      beacons: !!OWN.gear.beacons && OWN.gear.modules !== "0", swap_productivity: !!OWN.gear.swap && OWN.gear.modules !== "0"});
    OWN.job = id;
    let first = goal === "read", still = null, said = "";
    for (;;) {
      const r = await fetch(`/api/own/job/${id}?have=${OWN.have}`);
      if (!r.ok) throw new Error(String(r.status));
      const s = await r.json();
      if (OWN.job !== id) return;
      if (s.pictures !== OWN.have) {
        OWN.have = s.pictures;
        if (s.before) OWN.before = s.before;
        if (s.after) OWN.after = s.after;
        if (s.draft && !OWN.before) { OWN.draft = s.draft; ownRender(); ownStage(s.draft, true); first = false; }  // drawn at once, counted later
        if (OWN.before) { ownShow(OWN.after && !OWN.after.none ? "after" : "before", first); first = false; }
      }
      ownBook(s.names);
      const bar = el("owBar").firstElementChild, game = s.step === "game" && s.state === "running";
      if (game && !still) still = gameClock("own", (text, share) => { said = text; bar.style.width = `${share * 100}%`; });
      if (!game) { if (still) still(); still = null; bar.style.width = `${Math.round(s.share * 100)}%`; }
      if (s.state === "running") {
        const what = fill(t("ow_s_" + s.step), {s: Math.round(s.seconds), p: Math.round(s.share * 100)}) + (game ? ` ${said}` : "");
        ownSay(what);
        const now = OWN.after && !OWN.after.none ? OWN.after : null;  // the best so far
        const gain = s.step !== "search" || !now ? "" : now.area < OWN.before.area ? ` ${fieldsOf(OWN.before.area)} → ${fieldsOf(now.area)}`
          : now.rate > OWN.before.rate ? ` ${owRate(OWN.before.rate)} → ${owRate(now.rate)}` : "";
        ownLive(game || s.seconds < 2 ? what : gain ? what + gain : `${what} ${fmtNum(Math.round(s.seconds))} s`);
      }
      else {
        if (s.error) { ownSay(`${t("ow_err")} ${s.error}`, true); markInvalid(el("owText"), goal === "read"); }
        else if (s.refused && s.refused.code === "parameters") { ownAsk(s.refused.args.ask); ownSay(t("ow_ask")); }
        else if (s.refused) { ownSay(fill(t("ow_r_" + s.refused.code), {...s.refused.args, names: (s.refused.args.names || []).map(owName).join(", ")}), true); markInvalid(el("owText"), true); }
        else ownSay(t(goal === "read" ? "ow_s_counted" : "ow_s_done"));
        break;
      }
      await new Promise(ok => setTimeout(ok, 400));
    }
  } catch (e) { ownSay(`${t("ow_err")} ${e.message}`, true); }
  OWN.busy = false;
  ownLive("");
  el("owBar").classList.remove("on");
  ownFace(); ownRender();
}

function ownBook(names) {
  const many = names && names.length > 1;
  el("owBookBox").classList.toggle("folded", !many);
  const box = el("owBook");
  if (!many || box.options.length === names.length && [...box.options].every((o, i) => o.textContent === names[i])) return;
  const at = Number(box.value) || 0;
  box.replaceChildren(...names.map((n, i) => new Option(n, String(i))));
  box.value = String(Math.min(at, names.length - 1));
}

// Marks of the canvas: where things come in (blue) and leave (green), and the ground the layout stands on now
function drawOwn(ctx, v, px) {
  const b = v.box;
  if (b && (b[2] - b[0] < v.tile_width || b[3] - b[1] < v.tile_height)) {
    ctx.save();
    ctx.strokeStyle = skin("d-in"); ctx.lineWidth = 2; ctx.setLineDash([8, 6]);
    ctx.strokeRect(b[0] * px, b[1] * px, (b[2] - b[0]) * px, (b[3] - b[1]) * px);
    ctx.restore();
  }
  if (OWN.look) {
    const [lx, ly, n] = OWN.look, x = (lx + .5) * px, y = (ly + .5) * px;
    ctx.save();
    ctx.strokeStyle = skin("warn"); ctx.lineWidth = 4;
    ctx.beginPath(); ctx.arc(x, y, px * 1.3, 0, Math.PI * 2); ctx.stroke();
    ctx.fillStyle = skin("warn"); ctx.font = `700 ${Math.round(px * .9)}px system-ui`; ctx.textAlign = "center"; ctx.textBaseline = "bottom";
    ctx.fillText(String(n), x, y - px * 1.4);
    ctx.restore();
  }
  for (const e of v.entities) {
    if (!e.port || !e.icon_name) continue;
    const names = [...new Set(e.icon_name.split("|").filter(Boolean))], r = px * .46;
    const x = (e.x + e.width / 2) * px, y = (e.y + e.height / 2) * px, wide = r * 2 * names.length;
    ctx.fillStyle = "rgba(18,16,14,.92)"; ctx.strokeStyle = e.port === "in" ? skin("d-in") : skin("ok"); ctx.lineWidth = 2.5;
    ctx.beginPath(); ctx.roundRect(x - wide / 2, y - r, wide, r * 2, r); ctx.fill(); ctx.stroke();
    names.forEach((n, i) => { const img = getCachedIcon(n); if (img) ctx.drawImage(img, x - wide / 2 + i * r * 2 + r * .25, y - r * .75, r * 1.5, r * 1.5); });
  }
}

const ownForget = () => { OWN.ways = {}; OWN.look = null; el("owProduct").replaceChildren(); el("owProductBox").classList.add("folded"); };
el("owText").addEventListener("input", () => { markInvalid(el("owText"), false); ownSay(""); OWN.before = OWN.after = OWN.draft = null; el("owBook").replaceChildren(); ownBook([]); ownForget(); ownAsk([]); ownFace(); ownRender(); });
el("owText").addEventListener("paste", () => setTimeout(() => ownStart("read"), 0));
el("owRead").onclick = () => ownStart("read");
el("owGo").onclick = () => ownStart(OWN.gear.goal);
el("owWaysAuto").onclick = () => { OWN.ways = {}; ownStart("read"); };
el("owStop").onclick = () => { if (OWN.job) mlPost(`/api/own/job/${OWN.job}/stop`, {}).catch(() => {}); };
el("owBook").onchange = () => { ownForget(); ownAsk([]); ownStart("read"); };
el("owProduct").onchange = () => ownStart("read");
for (const b of document.querySelectorAll("#owGoal .om-btn")) b.onclick = () => { OWN.gear.goal = b.dataset.goal; ownFace(); keepSoon(); };
el("owTime").onchange = () => { OWN.gear.seconds = el("owTime").value; keepSoon(); };
for (const [id, key] of Object.entries(OW_MORE)) el(id).onchange = () => { const box = el(id); OWN.gear[key] = box.type === "checkbox" ? (box.checked ? "1" : "") : box.value; ownFace(); keepSoon(); };
for (const b of document.querySelectorAll("#owSwitch .om-btn")) b.onclick = () => ownShow(b.dataset.show);
el("owCopy").onclick = () => copyText(el("owCopy"), () => OWN.after && OWN.after.blueprint);
function ownWords() {
  for (const o of el("owMods").options) if (o.value !== "0") o.textContent = fill(t("ow_mods_n"), {n: o.value});
  ownAsk(OWN.asked);
  ownFace(); ownRender();
}
ownWords();
