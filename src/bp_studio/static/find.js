// Ctrl+F on a drawing (production line and mall): find the machines that make something, by its name in either language
// ("rura", "pipe", "kolo zebate" without Polish letters). The drawing glides to each one; the saved blueprints can be
// searched for the same words from here too. Without a drawing Ctrl+F still opens the saved blueprints.
const FIND = {list: [], at: 0, open: false};

const findFold = s => String(s || "").toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "").replace(/ł/g, "l");

async function findLoadNames() { await loadGameNames(); }  // the names of the game in the reader's language

// Every way a recipe can be called: its id, the English name, the name in the player's language
function findWords(recipe) {
  const rec = catalog && catalog.recipes && catalog.recipes.find(r => r.name === recipe);
  const mallName = typeof MALL !== "undefined" && MALL.options && MALL.options.names ? MALL.options.names[recipe] : "";
  return [recipe, recipe.replace(/-/g, " "), rec && rec.display_name, mallName, GAME_NAMES[recipe]].filter(Boolean).map(findFold);
}
function findLabel(recipe) {
  return GAME_NAMES[recipe] || (typeof mlName === "function" && document.body.classList.contains("mode-mall") ? mlName(recipe) : null)
    || (catalog && catalog.recipes && (catalog.recipes.find(r => r.name === recipe) || {}).display_name) || pretty(recipe);
}

function findSearch() {
  const q = findFold(el("findText").value.trim());
  const parts = q.split(/\s+/).filter(Boolean);
  FIND.list = !bpState || !parts.length ? [] : bpState.v.entities
    .filter(e => e.recipe && findWords(e.recipe).some(w => parts.every(p => w.includes(p))))
    .sort((a, b) => a.x - b.x || a.y - b.y);
  FIND.at = 0;
  if (bpState) bpState.found = FIND.list.length ? FIND : null;
  findShow();
}

function findShow() {
  const n = FIND.list.length, q = el("findText").value.trim();
  const count = el("findCount");
  count.textContent = !q ? "" : n ? fill(t("find_count"), {k: FIND.at + 1, n}) : t("find_none");
  count.classList.toggle("bad", !!q && !n);
  // Every item found, once, with how many machines make it; the one shown now is marked, a click goes to it
  const what = el("findWhat");
  const groups = new Map();
  FIND.list.forEach((m, k) => { if (!groups.has(m.recipe)) groups.set(m.recipe, []); groups.get(m.recipe).push(k); });
  const now = n ? FIND.list[FIND.at].recipe : null;
  what.replaceChildren(...[...groups].map(([r, ks]) => {
    const row = document.createElement("button");
    row.type = "button";
    row.className = "find-row" + (r === now ? " on" : "");
    const name = document.createElement("span");
    name.textContent = findLabel(r);
    const many = document.createElement("small");
    many.textContent = ks.length > 1 ? `${ks.indexOf(FIND.at) >= 0 ? `${ks.indexOf(FIND.at) + 1}/` : ""}${ks.length}` : "";
    row.append(makeIcon(r), name, many);
    // a second click on the same item moves to its next machine
    row.onclick = () => { const i = ks.indexOf(FIND.at); FIND.at = ks[i >= 0 ? (i + 1) % ks.length : 0]; findShow(); };
    return row;
  }));
  const on = what.querySelector(".find-row.on");
  if (on) on.scrollIntoView({block: "nearest"});
  for (const id of ["findPrev", "findNext"]) offFor(el(id), n < 2 ? "why_one_hit" : "");
  // The saved blueprints belong to the production line
  const saved = el("findSaved");
  saved.hidden = !q || document.body.classList.contains("mode-mall");
  if (!saved.hidden) saved.textContent = fill(t("find_saved"), {q});
  if (n) findGo();
  scheduleCanvasDraw();
}

function findGo() {
  const m = FIND.list[FIND.at];
  const r = el("bpCanvas").getBoundingClientRect(), s = Math.max(scale, 1.2);
  glideTo(r.width / 2 - (m.x + m.width / 2) * BP_CELL * s, r.height / 2 - (m.y + m.height / 2) * BP_CELL * s, s);
}

function findStep(d) {
  if (!FIND.list.length) return;
  FIND.at = (FIND.at + d + FIND.list.length) % FIND.list.length;
  findShow();
}

async function findOpen() {
  await findLoadNames();
  const bar = el("findBar");
  FIND.open = true;
  bar.hidden = false;
  el("findText").select();
  el("findText").focus();
  if (el("findText").value.trim()) findSearch();
}
function findClose() {
  FIND.open = false;
  el("findBar").hidden = true;
  FIND.list = [];
  if (bpState) bpState.found = null;
  scheduleCanvasDraw();
}

// Rings around the machines found; the one shown now is brighter (drawn by renderBlueprintCanvas in tile space)
function drawFound(ctx) {
  const f = bpState && bpState.found;
  if (!f || !f.list.length) return;
  const cell = BP_CELL, w = px => Math.max(px, px / scale);
  f.list.forEach((e, k) => {
    const now = k === f.at, pad = now ? 0.32 : 0.18;
    ctx.lineWidth = w(now ? 3 : 1.5);
    ctx.strokeStyle = skin(now ? "text" : "accent");
    if (now) { ctx.shadowColor = skin("accent"); ctx.shadowBlur = 12; }
    ctx.strokeRect((e.x - pad) * cell, (e.y - pad) * cell, (e.width + pad * 2) * cell, (e.height + pad * 2) * cell);
    ctx.shadowBlur = 0;
  });
}

// A drawing is on screen: the production line with a result, or the mall's result step
function findHasDrawing() {
  if (!bpState) return false;
  if (document.body.classList.contains("mode-mall")) return typeof MALL_STAGE !== "undefined" && MALL_STAGE.on;
  return !document.querySelector("dialog[open]");
}

el("findText").addEventListener("input", findSearch);
el("findText").addEventListener("keydown", e => {
  if (e.key === "Enter") { e.preventDefault(); findStep(e.shiftKey ? -1 : 1); }
  else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); findClose(); }
});
el("findPrev").onclick = () => findStep(-1);
el("findNext").onclick = () => findStep(1);
el("findClose").onclick = findClose;
el("findSaved").onclick = () => {
  const q = el("findText").value.trim();
  findClose();
  for (const d of document.querySelectorAll("dialog[open]")) d.close();
  openDlg("dlgSaves");
  el("txtSaveSearch").value = q;
  renderSaves();
};
