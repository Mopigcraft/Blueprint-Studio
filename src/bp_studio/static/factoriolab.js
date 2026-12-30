// A list exported from FactorioLab (factoriolab.github.io, "Download as CSV"): the player picks one product of it and
// its rate, machines, belt and modules are filled in. The text is a stranger's: it is only split and matched, never run
// or put into the page as HTML. The format is the one of FactorioLab's src/exporter/exporter.ts: the page's address
// (quoted) on the first line, the column names, one row a step; numbers as "=45/2", lists as "a:1,b:2" in quotes.

// ---- factoriolab reading ----
const LAB_MOST_CHARS = 500000, LAB_MOST_ROWS = 2000;
const LAB_UNIT_SEC = {s: 1, min: 60, h: 3600};
// Their data sets of the plain game (src/data/datasets.ts); 2x1 is Space Age 2.1, which the site opens with. The last
// three stand where an address without a data set has its page
const LAB_PLAIN = ["2x1", "2q1", "2.1", "spa", "2.0", "list", "flow", "data"];
const LAB_ABC = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-.";

// Cells of the whole text; `quoted` tells an empty list ("") from a column left out for this row
function labSplit(text, sep) {
  const rows = [];
  let row = [], cell = "", quoted = false, inside = false;
  const endCell = () => { row.push({v: cell.trim(), q: quoted}); cell = ""; quoted = false; };
  const endRow = () => { endCell(); if (row.length > 1 || row[0].v) rows.push(row); row = []; };
  for (let i = 0; i < text.length && rows.length <= LAB_MOST_ROWS; i++) {
    const c = text[i];
    if (inside) {
      if (c !== '"') cell += c;
      else if (text[i + 1] === '"') { cell += '"'; i++; } else inside = false;
    } else if (c === '"' && !cell.trim()) { inside = quoted = true; cell = ""; }
    else if (c === sep) endCell();
    else if (c === "\n") endRow();
    else if (c !== "\r") cell += c;
  }
  if (cell || row.length) endRow();
  return rows;
}

// "=45/2", "1 + 1/2", "0.5", and "22,5" of a spreadsheet that uses the comma; null when it is not a number
function labNumber(s, comma) {
  let x = String(s || "").trim().replace(/^=/, "").replace(/[\s\u00a0]+/g, " ").trim();
  if (comma) x = x.replace(/,/g, ".");
  const m = /^(?:(\d+(?:\.\d+)?) ?\+ ?)?(\d*\.?\d+(?:e[-+]?\d+)?)(?: ?\/ ?(\d+(?:\.\d+)?))?$/i.exec(x);
  if (!m) return null;
  const v = Number(m[1] || 0) + Number(m[2]) / Number(m[3] || 1);
  return Number.isFinite(v) ? v : null;
}

// "iron-plate(2)" is iron plate of quality 2
function labBase(id) {
  const m = /^(.*)\((\d)\)$/.exec(id || "");
  return m ? {id: m[1], quality: +m[2]} : {id: id || "", quality: 0};
}

// The address of the page packs long settings into z=: deflate, in FactorioLab's own base 64
async function labInflate(z) {
  const s = z.replace(/\+/g, "-").replace(/\//g, ".").replace(/=/g, "_");
  if (s.length % 4 || s.length > 20000) return null;
  const pad = s.endsWith("__") ? 2 : s.endsWith("_") ? 1 : 0;
  const bytes = new Uint8Array(s.length / 4 * 3);
  for (let i = 0, j = 0; i < s.length; i += 4, j += 3) {
    let n = 0;
    for (let k = 0; k < 4; k++) {
      const code = s[i + k] === "_" ? 0 : LAB_ABC.indexOf(s[i + k]);
      if (code < 0) return null;
      n = n * 64 + code;
    }
    bytes[j] = n >> 16; bytes[j + 1] = (n >> 8) & 255; bytes[j + 2] = n & 255;
  }
  try {
    const reader = new Blob([bytes.subarray(0, bytes.length - pad)]).stream().pipeThrough(new DecompressionStream("deflate")).getReader();
    const decode = new TextDecoder();
    let out = "";
    for (;;) {
      const {done, value} = await reader.read();
      if (done) return out;
      out += decode.decode(value, {stream: true});
      if (out.length > 100000) { reader.cancel(); return null; }  // not a page address
    }
  } catch { return null; }
}

// The unit of the rates and the game the list is for, from the address on the first line. The site leaves `odr` out
// when the rates are per minute (its default). No address with settings in it: the player says the unit
async function labAddress(line) {
  const found = {unit: null, mod: null};
  let url;
  try { url = new URL(line); } catch { return found; }
  if (!/^https?:$/.test(url.protocol)) return found;
  const path = url.pathname.split("/").filter(Boolean);
  if (path.length > 1) found.mod = path[path.length - 2];
  let query = url.search.slice(1) || (url.hash.includes("?") ? url.hash.slice(url.hash.indexOf("?") + 1) : "");
  let params = new Map(query.split("&").filter(Boolean).map(p => [p.split("=")[0], p.slice(p.indexOf("=") + 1)]));
  if (params.has("z")) {
    query = await labInflate(params.get("z"));
    if (query === null) return found;
    params = new Map(query.split("&").filter(Boolean).map(p => [p.split("=")[0], p.slice(p.indexOf("=") + 1)]));
  } else if (!params.has("o") && !params.has("odr")) return found;
  found.unit = params.has("odr") ? {0: "s", 1: "min", 2: "h"}[params.get("odr")] || null : "min";
  return found;
}

// Why a step the program does not lay out is not offered
function labWhy(id, machine) {
  if (/-recycling$/.test(id)) return "recycling";
  if (/-technology$/.test(id) || /^(lab|biolab)$/.test(machine)) return "research";
  if (/drill|pumpjack|offshore-pump|agricultural-tower|asteroid-collector/.test(machine) || /-mining$/.test(id)) return "mining";
  if (/boiler|heat-exchanger|reactor|turbine|heating-tower|steam-engine|generator/.test(machine)) return "power";
  // what a platform gathers over a planet or on the way between two is a step named after the place
  if (/asteroid|chunk/.test(id) || /^(nauvis|vulcanus|gleba|fulgora|aquilo|solar-system-edge|shattered-planet)(-|$)/.test(id)) return "space";
  if (/barrel/.test(id)) return "barrel";
  if (/-spoil$/.test(id)) return "spoil";
  return "unknown";
}

// The whole text -> {error} or {unit, mod, products, others}. `cat` is the catalog of the page
async function labRead(text, cat) {
  if (!String(text || "").trim()) return {error: "empty"};
  if (text.length > LAB_MOST_CHARS) return {error: "big"};
  if (/^\s*"?https?:\/\/\S+\s*$/i.test(text)) return {error: "address"};  // the page's address, not the list it exports
  const clean = text.replace(/^\uFEFF/, "");
  const head = clean.split("\n", 6);
  const at = head.findIndex(l => /(^|[,;\t"])(Item|Recipe)($|[,;\t"\r])/.test(l));
  if (at < 0) return {error: "not"};
  const sep = [",", ";", "\t"].map(s => [head[at].split(s).length, s]).sort((a, b) => b[0] - a[0])[0][1];
  const all = labSplit(clean, sep);
  const start = all.findIndex(r => r.some(c => c.v === "Item" || c.v === "Recipe"));
  if (start < 0) return {error: "not"};
  if (all.length > LAB_MOST_ROWS) return {error: "big"};
  const names = all[start].map(c => c.v);
  if (!names.includes("Items")) return {error: "not"};
  const rows = all.slice(start + 1).map(cells => new Map(names.map((n, i) => [n, cells[i] || {v: "", q: false}])));
  const val = (row, n) => row.get(n)?.v || "";
  const num = (row, n) => val(row, n) ? labNumber(val(row, n), sep !== ",") : null;
  const pairs = (row, n) => new Map(val(row, n).split(",").filter(Boolean).map(p => [p.slice(0, p.lastIndexOf(":")), labNumber(p.slice(p.lastIndexOf(":") + 1))]));
  const address = await labAddress(start > 0 ? all[0][0].v : "");

  // Everything made of an item, with what is left unused
  const made = new Map(), belts = new Map();
  for (const r of rows) {
    const item = val(r, "Item");
    if (!item) continue;
    const a = num(r, "Items"), b = num(r, "Surplus");
    if (a !== null || b !== null) made.set(item, (a || 0) + (b || 0));
    if (val(r, "Belt")) belts.set(item, val(r, "Belt"));
  }

  const ours = new Map(cat.recipes.map(r => [r.name, r]));
  const products = [], others = [], seen = new Set(), covered = new Set();
  for (const r of rows) {
    const full = val(r, "Recipe");
    if (!full) continue;
    const outputs = pairs(r, "Outputs");
    for (const k of outputs.keys()) covered.add(k);
    if (seen.has(full)) continue;
    seen.add(full);
    const {id, quality} = labBase(full);
    const machine = labBase(val(r, "Machine"));
    const rec = ours.get(id) || ours.get(id.replace(/-steam-\d+$/, ""));
    if (rec) for (const x of rec.results || []) covered.add(x.name);
    const why = !rec ? labWhy(id, machine.id) : rec.problem ? `rp_${rec.problem}` : quality ? "quality" : "";
    if (why) { others.push({id: rec ? rec.name : id, why, full}); continue; }
    // the step's own item, else the recipe's product; `Outputs` says which part of all of it this recipe makes
    const item = [val(r, "Item"), rec.product].find(x => x === rec.product) || rec.product;
    const total = made.get(item);
    const rate = total === undefined ? null : total * (outputs.get(item) ?? 1);
    if (!(rate > 0)) { others.push({id: rec.name, why: "norate", full}); continue; }
    const counted = s => (s || "").split(",").map(p => /^\s*(\S+)\s+(\S+)\s*$/.exec(p)).filter(m => m && labNumber(m[1]) > 0).map(m => m[2]);
    const beacons = [...val(r, "Beacons").matchAll(/(\S*) (\S*) \(((?:[^()]|\(\d\))*)\)/g)].filter(m => labNumber(m[1]) > 0).flatMap(m => counted(m[3]));
    products.push({
      recipe: rec.name, item, rate, machine: machine.id, machineQuality: machine.quality,
      machines: num(r, "Machines"), belt: val(r, "Belt") || belts.get(item) || "",
      // null: the file says nothing about modules (the columns are hidden, or this machine takes none)
      modules: r.get("Modules")?.q || r.get("Beacons")?.q ? {machine: [...new Set(counted(val(r, "Modules")))], beacon: [...new Set(beacons)]} : null,
    });
  }
  // Rows without a recipe that no step above makes: they come in from outside
  for (const r of rows) {
    const item = val(r, "Item");
    if (!item || val(r, "Recipe") || covered.has(labBase(item).id) || seen.has(item)) continue;
    seen.add(item);
    others.push({id: labBase(item).id, why: "outside", full: item});
  }
  if (!products.length && !others.length) return {error: "none"};
  return {unit: address.unit, mod: address.mod, products, others};
}

// The page knows module sets, not single modules: the set that puts exactly these in, or null. Speed stands in for
// productivity where the recipe takes none (as catalog.resolve_module_preset does)
function labPreset(mods, productive) {
  if (!mods) return null;
  const m = mods.machine.join(), b = mods.beacon.join();
  const inside = n => productive ? `productivity-module${n}` : `speed-module${n}`;
  if (!m && !b) return "none";
  if (!b && m === inside("")) return "nauvis_tier1";
  if (m === inside("-2") && b === "speed-module-2") return "midgame_tier2";
  if (m === inside("-3") && b === "speed-module-3") return "max_prod_speed_beacons";
  if (productive && m === "speed-module-3" && b === "speed-module-3") return "max_speed";
  if (!b && m === "efficiency-module-3") return "eco_low_power";
  return null;
}

// Which lists of the page stand for this machine
function labMachineLists(machine) {
  if (/^assembling-machine-\d$/.test(machine)) return ["selMachAsm", "selMachElec", "selMachMetal"];
  if (machine === "electromagnetic-plant") return ["selMachElec"];
  if (machine === "foundry") return ["selMachMetal"];
  if (machine === "chemical-plant" || machine === "cryogenic-plant") return ["selMachChem"];
  return [];
}
// ---- end of factoriolab reading ----

const LAB = {got: null, at: 0, asked: 0, also: new Set()};  // also: the further products taken onto the same line
const labSelect = (id, value) => { const s = el(id); return s && [...s.options].some(o => o.value === value) ? s : null; };
// The list of furnaces is found by its id, when the page has one
const labFurnace = value => [...document.querySelectorAll('select[id*="Furnace"]')].find(s => [...s.options].some(o => o.value === value));

// What "Use" would set: [words, function] for what is taken over, words alone for what is not
function labPlan(p) {
  const rec = catalog.recipes.find(r => r.name === p.recipe), take = [], left = [];
  const set = (s, v) => () => { s.value = v; s.dispatchEvent(new Event("change", {bubbles: true})); };
  if (p.machine) {
    const lists = (/-furnace$/.test(p.machine) && labFurnace(p.machine) ? [labFurnace(p.machine)] : labMachineLists(p.machine).map(el))
      .map(s => s && labSelect(s.id, p.machine)).filter(Boolean);
    if (lists.length) take.push([`${t("lab_machine")}: ${itemName(p.machine)}`, () => lists.forEach(s => set(s, p.machine)())]);
    else if (!/-furnace$/.test(p.machine)) left.push(`${t("lab_machine")}: ${itemName(p.machine)}`);
    if (p.machineQuality) left.push(t("lab_quality"));
  }
  if (p.belt && !rec.fluid && p.belt !== "pipe") {
    const s = labSelect("selBelt", p.belt);
    if (s) take.push([`${t("belt_tier")}: ${itemName(p.belt)}`, set(s, p.belt)]);
    else left.push(`${t("belt_tier")}: ${itemName(p.belt)}`);
  }
  if (p.modules) {
    const preset = labPreset(p.modules, rec.allow_productivity), s = preset && labSelect("selModulePreset", preset);
    const all = [...p.modules.machine, ...p.modules.beacon.map(m => `${m} (${t("lab_beacon")})`)].map(m => m.replace(/^([a-z0-9-]+)/, x => moduleName(x))).join(", ");
    if (s) take.push([`${t("mod_preset")}: ${s.querySelector(`option[value="${preset}"]`).textContent}`, set(s, preset)]);
    else left.push(`${t("mod_preset")}: ${all || "-"}`);
  }
  return {take, left};
}

const labNode = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text !== undefined) n.textContent = text; return n; };
const labName = id => { const r = catalog.recipes.find(x => x.name === id); return r ? recName(r) : itemName(id); };
const labUnitNow = () => LAB.got.unit || document.querySelector('input[name="labUnit"]:checked')?.value || null;

function labShow() {
  const got = LAB.got, said = el("labSaid");
  const ok = got && !got.error;
  el("labResult").hidden = !ok;
  said.textContent = !got ? "" : got.error ? t(`lab_err_${got.error}`)
    : got.mod && !LAB_PLAIN.includes(got.mod) ? fill(t("lab_mod"), {mod: got.mod.slice(0, 30)}) : "";
  said.classList.toggle("warn", !!said.textContent);
  if (!ok) return;
  el("labAsk").hidden = !!got.unit;
  const unit = labUnitNow();
  const rateWords = v => `${fmtNum(v, Number.isInteger(v) ? 0 : 2)}${unit ? `/${t(`lab_u_${unit}`)}` : ""}`;
  el("labList").replaceChildren(...got.products.map((p, k) => {
    const row = labNode("label", "flab-row"), radio = labNode("input");
    radio.type = "radio"; radio.name = "labPick"; radio.checked = k === LAB.at;
    radio.onchange = () => { LAB.at = k; LAB.also.delete(k); labShowPlan(); };
    const many = p.machines === null ? "" : ` · ${fill(t("lab_count"), {n: fmtNum(p.machines, Number.isInteger(p.machines) ? 0 : 2), m: itemName(p.machine)})}`;
    row.style.animationDelay = `${Math.min(k, 8) * 25}ms`;
    row.append(radio, makeIcon(p.recipe), labNode("b", "", labName(p.recipe)), labNode("small", "", rateWords(p.rate) + many));
    return row;
  }));
  el("labNone").hidden = got.products.length > 0;
  el("labOthersBox").hidden = !got.others.length;
  el("labOthersHead").textContent = `${t("lab_others")} (${got.others.length})`;
  el("labOthers").replaceChildren(...got.others.map(o => {
    const li = labNode("li"), why = o.why.startsWith("rp_") ? t(o.why) : t(`lab_why_${o.why}`);
    li.append(labNode("b", "", labName(o.id)), labNode("span", "", ` (${o.full.slice(0, 60)}): ${why}`));
    return li;
  }));
  labShowPlan();
}

// A plan with several products: up to two more may come onto the same line
function labShowAlso() {
  const list = LAB.got.products, main = list[LAB.at], unit = labUnitNow();
  const rows = list.map((p, k) => [p, k]).filter(([, k]) => k !== LAB.at);
  // what is the same product as the first one, or as one ticked already, does not count twice
  const item = x => (catalog.recipes.find(r => r.name === x.recipe) || {}).product;
  const taken = k => item(list[k]) === item(main) || [...LAB.also].some(j => j !== k && item(list[j]) === item(list[k]));
  for (const k of [...LAB.also]) if (!list[k] || item(list[k]) === item(main)) LAB.also.delete(k);
  el("labAlso").hidden = !rows.length;
  el("labAlsoList").replaceChildren(...rows.map(([p, k]) => {
    const row = labNode("label", "tick"), box = labNode("input");
    box.type = "checkbox"; box.checked = LAB.also.has(k); box.dataset.k = k;
    offFor(box, box.checked ? "" : taken(k) ? "why_chosen" : LAB.also.size >= MORE_MOST ? "why_three" : "");
    box.onchange = () => { if (box.checked) LAB.also.add(k); else LAB.also.delete(k); labShowPlan(); el("labAlsoList").querySelector(`[data-k="${k}"]`).focus(); };
    row.append(box, makeIcon(p.recipe), labNode("span", "", `${labName(p.recipe)}, ${fmtNum(p.rate, Number.isInteger(p.rate) ? 0 : 2)}${unit ? `/${t(`lab_u_${unit}`)}` : ""}`));
    return row;
  }));
  el("labUse").textContent = t(LAB.also.size ? "lab_use_many" : "lab_use");
}

function labShowPlan() {
  labShowAlso();
  const p = LAB.got.products[LAB.at], unit = labUnitNow(), use = el("labUse");
  offFor(use, !p ? "why_product" : !unit ? "lab_pick_unit" : "");
  el("labPlan").replaceChildren();
  if (!p) return;
  if (!unit) { el("labPlan").append(labNode("p", "score-note", t("lab_pick_unit"))); return; }
  const persec = p.rate / LAB_UNIT_SEC[unit], {take, left} = labPlan(p);
  const set = clampRate(persec);
  const rates = [set, ...[...LAB.also].map(k => clampRate(LAB.got.products[k].rate / LAB_UNIT_SEC[unit]))];
  const lines = [[`${t("target_rate")}: ${rates.map(r => `${shownRate(r)}/s`).join(" + ")}`], ...take];
  const line = (head, words) => { const d = labNode("p", "score-note"); d.append(labNode("b", "", `${head} `), words); return d; };
  el("labPlan").append(line(t("lab_take"), lines.map(x => x[0]).join(", ")));
  if (set !== persec) el("labPlan").append(labNode("p", "score-note warn", fill(t("lab_clamped"), {a: shownRate(RATE_LEAST), b: shownRate(RATE_MOST), v: shownRate(persec)})));
  if (left.length) el("labPlan").append(line(t("lab_left"), left.join(", ")));
}

async function labTake(text) {
  const asked = ++LAB.asked;
  await loadGameNames();
  const got = text.trim() ? await labRead(text, catalog) : null;
  if (asked !== LAB.asked) return;  // newer text came meanwhile
  LAB.got = got; LAB.at = 0; LAB.also.clear();
  for (const r of document.querySelectorAll('input[name="labUnit"]')) r.checked = false;
  labShow();
}

async function labUse() {
  const p = LAB.got.products[LAB.at], unit = labUnitNow(), rec = catalog.recipes.find(r => r.name === p.recipe);
  if (!unit) return;
  const {take} = labPlan(p);
  el("dlgLab").close();
  // as a click on the product in the list
  selectedRecipe = rec.name;
  moreProducts = cleanMore([...LAB.also].map(k => ({recipe: LAB.got.products[k].recipe, rate: LAB.got.products[k].rate / LAB_UNIT_SEC[unit]})),
    rec.name, catalog.recipes, [RATE_LEAST, RATE_MOST]);
  renderProducts();
  setTargetBadge(rec.name, recName(rec));
  setRate(p.rate / LAB_UNIT_SEC[unit]);
  renderResultHead();
  renderRecipeGrid();
  allIntermediatesCache = [];
  await refreshSupplyPreview(true);
  for (const [, apply] of take) apply();
  keepSoon();
  offerOwnTab(rec.name);
}

el("labOpen").onclick = () => { el("dlgProduct").close(); openDlg("dlgLab"); labShow(); if (!touchOnly()) el("labText").focus(); };
el("labText").addEventListener("input", () => labTake(el("labText").value));
el("labPickFile").onclick = () => el("labFile").click();
el("labFile").addEventListener("change", async () => {
  const file = el("labFile").files[0];
  el("labFile").value = "";  // the same file can be picked again
  if (!file) return;
  if (file.size > LAB_MOST_CHARS) { el("labText").value = ""; LAB.asked++; LAB.got = {error: "big"}; labShow(); return; }
  el("labText").value = await file.text();
  labTake(el("labText").value);
});
for (const r of document.querySelectorAll('input[name="labUnit"]')) r.addEventListener("change", labShow);
el("labUse").onclick = labUse;
