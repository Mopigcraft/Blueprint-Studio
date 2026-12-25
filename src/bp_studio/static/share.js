// A link to the settings of a search. They stand after "#", which a browser never sends to a server.
// A link is text from a stranger: only the names listed here are read, every value is checked against what the page
// offers, nothing of it is put into the page as HTML, and nothing is searched for by opening it.

// ---- a link to the settings ----
const LINK_VERSION = 1, LINK_MOST = 4000;  // characters after "#"
// name in the link -> the field of the page; its options say which values exist
const LINK_PICKS = {
  preset: "selModulePreset", quality: "selQuality", belt: "selBelt", inserter: "selInserter", pole: "selPole",
  elec: "selMachElec", metal: "selMachMetal", chem: "selMachChem", asm: "selMachAsm", furnace: "selFurnace",
  tile: "selTile", layout: "selModules", planet: "selPlanetPreset", iron: "selIron", copper: "selCopper", water: "selWater",
  oil: "selOil", plastic: "selPlastic", limit: "selLimit", patience: "selPatience",
};
const LINK_TICKS = {weaving: "chkWeaving", panels: "chkSignposts", lamps: "chkLamps", roboports: "chkRoboports", long: "chkLong", book: "chkBook"};
const LINK_LISTS = {speed: "products", outside: "items"};  // name -> which known names it may hold

// The text after "#": the version first and "end" last, so that a cut off address is seen as one
function encodeLink(values) {
  const p = new URLSearchParams({set: LINK_VERSION});
  for (const [key, v] of Object.entries(values)) {
    if (v !== undefined && v !== null) p.set(key, Array.isArray(v) ? v.join(",") : typeof v === "boolean" ? (v ? "1" : "0") : String(v));
  }
  p.set("end", "1");
  return p.toString();
}

// null: not such a link. {error}: nothing of it is used. {values, skipped}: what was understood and how much was not.
// known: {products: Set, items: Set, options: {name: [values]}, rate: [least, most]}
function decodeLink(hash, known) {
  const text = String(hash || "").replace(/^#/, "");
  if (!text.startsWith("set=")) return null;
  if (text.length > LINK_MOST) return {error: "long"};
  const p = new URLSearchParams(text);
  const version = p.get("set");
  if (/^\d{1,4}$/.test(version) && Number(version) > LINK_VERSION) return {error: "newer"};
  if (version !== String(LINK_VERSION)) return {error: "bad"};
  if (!text.endsWith("&end=1")) return {error: "cut"};
  const values = {};
  let skipped = 0;
  for (const key of new Set(p.keys())) {
    if (key === "set" || key === "end") continue;
    const v = p.get(key);
    // hasOwn: a name like "constructor" is not one of ours
    if (key === "product") {
      if (known.products.has(v)) values.product = v; else skipped++;
    } else if (key === "rate") {
      const n = Number(v);
      if (/^\d{1,4}(\.\d{1,9})?$/.test(v) && n >= known.rate[0] && n <= known.rate[1]) values.rate = n; else skipped++;
    } else if (Object.hasOwn(LINK_PICKS, key)) {
      if ((known.options[key] || []).includes(v)) values[key] = v; else skipped++;
    } else if (Object.hasOwn(LINK_TICKS, key)) {
      if (v === "0" || v === "1") values[key] = v === "1"; else skipped++;
    } else if (Object.hasOwn(LINK_LISTS, key)) {
      const names = [...new Set(v.split(",").filter(Boolean))];
      values[key] = names.filter(n => known[LINK_LISTS[key]].has(n));
      skipped += names.length - values[key].length;
    } else skipped++;
  }
  return {values, skipped};
}
// ---- end of a link to the settings ----

// What the page is set to now, under the names of the link
function linkValues() {
  const supply = getSupplyChoices(), v = {product: selectedRecipe, rate: Math.round(rateNow * 1e6) / 1e6};
  for (const [key, id] of Object.entries(LINK_PICKS)) if (el(id)) v[key] = el(id).value;
  for (const [key, id] of Object.entries(LINK_TICKS)) v[key] = el(id).checked;
  // a source that does not concern this product is not a choice
  Object.assign(v, {planet: supply.planet_preset, iron: supply.iron_source, copper: supply.copper_source, water: supply.water_source,
    oil: supply.oil_source, plastic: supply.plastic_source, outside: supply.external_items});
  v.speed = speedChoices().filter(r => speedSet.has(r.name)).map(r => r.name);
  return v;
}
// The address of the program on a player's own computer opens for nobody else: such a link leads to the public page
const PUBLIC_PAGE = "https://mopigcraft.github.io/Blueprint-Studio/";
const linkPage = ({hostname, origin, pathname}) => /^(localhost|127\.0\.0\.1|\[::1\])$/.test(hostname) ? PUBLIC_PAGE : origin + pathname;
const linkAddress = () => `${linkPage(location)}#${encodeLink(linkValues())}`;

function linkKnown() {
  const listed = catalog.recipes.filter(r => !r.problem);
  return {
    products: new Set(listed.map(r => r.name)),
    items: new Set(catalog.recipes.flatMap(r => [r.name, r.product]).filter(Boolean)),
    options: Object.fromEntries(Object.entries(LINK_PICKS).filter(([, id]) => el(id)).map(([key, id]) => [key, [...el(id).options].map(o => o.value)])),
    rate: [RATE_LEAST, RATE_MOST],
  };
}

async function setFromValues(v) {
  if (v.product) {
    selectedRecipe = v.product;
    const rec = catalog.recipes.find(r => r.name === v.product);
    setTargetBadge(rec.name, recName(rec));
  }
  for (const [key, id] of Object.entries(LINK_PICKS)) if (key in v && el(id)) el(id).value = v[key];
  for (const [key, id] of Object.entries(LINK_TICKS)) if (key in v) el(id).checked = v[key];
  panelsTaken = false;
  appliedWhole.add("gear");
  gearChanged();
  if (v.rate) setRate(v.rate);
  await refreshSupplyPreview(true);  // puts the sources back to "auto"
  for (const [key, id] of [["iron", "selIron"], ["copper", "selCopper"], ["water", "selWater"], ["oil", "selOil"], ["plastic", "selPlastic"]]) {
    if (key in v) el(id).value = v[key];
  }
  for (const item of v.outside || []) externalItemsSet.add(item);
  await refreshSupplyPreview(false);
  appliedWhole.add("sources");
  if (v.speed) { speedSet.clear(); v.speed.forEach(n => speedSet.add(n)); }
  renderSpeedPicks();
  renderQualityNote();
  renderRecipeGrid();
}

// Until the player keeps the link's settings (or presses Start), the settings file holds their own ones:
// settings.js writes the settings through this
const HELD = ["product", "rate", "planet", "sources", "outside", "gear", "speed", "tile", "modules", "panels", "weaving", "long_shapes", "patience", "limit", "book"];
let linkHeld = null;  // {prefs, values, speed, mode}: how it was before the link
function shareKept(now) {
  if (!linkHeld) return now;
  return {...now, ...linkHeld.prefs, mall: now.mall && {...now.mall, mode: linkHeld.mode}};
}

const linkNote = () => el("linkNote");
let linkNoteTimer = 0;
// actions: "ask" (Undo and Keep), "address" (a field to copy by hand); anything else closes by itself
function sayLink(text, actions = "") {
  clearTimeout(linkNoteTimer);
  const note = linkNote();
  note.querySelector("span").textContent = text;
  el("linkUndo").hidden = el("linkKeep").hidden = actions !== "ask";
  el("linkField").hidden = actions !== "address";
  el("linkClose").hidden = actions === "ask";
  note.classList.add("open");
  if (!actions) linkNoteTimer = setTimeout(closeLinkNote, 6000);
}
function closeLinkNote() {
  // a question that waits for an answer comes back instead of going away
  if (linkHeld && !el("linkUndo").hidden) return;
  linkNote().classList.remove("open");
  if (linkHeld) sayLink(t("sh_ask"), "ask");
}

async function openLink(hash) {
  if (!String(hash).startsWith("#set=")) return;
  history.replaceState(null, "", location.pathname + location.search);  // a reload does not apply it again
  await ready;
  if (activeSimId) { sayLink(t("sh_busy")); return; }
  const got = decodeLink(hash, linkKnown());
  if (!got) return;
  if (got.error || !Object.keys(got.values).length) { sayLink(t(`sh_${got.error || "bad"}`)); return; }
  const mode = mallPrefs().mode;
  if (!linkHeld) {
    const prefs = prefsNow();
    linkHeld = {prefs: Object.fromEntries(HELD.map(k => [k, prefs[k]])), values: linkValues(), speed: [...speedSet], mode};
  }
  dropUndo();
  if (mode !== "line" || !document.body.classList.contains("mode-picked")) pickMode("line");
  await setFromValues(got.values);
  sayLink([t("sh_ask"), got.skipped ? fill(t("sh_skipped"), {n: got.skipped}) : ""].filter(Boolean).join(" "), "ask");
}

function keepLink() {
  if (!linkHeld) return;
  linkHeld = null;
  linkNote().classList.remove("open");
  keepSoon();
}
async function undoLink() {
  const was = linkHeld;
  if (!was || activeSimId) return;
  linkNote().classList.remove("open");
  await setFromValues(was.values);
  speedSet.clear(); was.speed.forEach(n => speedSet.add(n));
  renderSpeedPicks();
  if (was.mode !== "line") pickMode(was.mode);
  linkHeld = null;
  keepSoon();
}

el("linkUndo").onclick = undoLink;
el("linkKeep").onclick = keepLink;
el("linkClose").onclick = closeLinkNote;
el("btnStart").addEventListener("click", keepLink);
el("btnShare").onclick = async () => {
  await ready;
  const address = linkAddress();
  try {
    await navigator.clipboard.writeText(address);
    sayLink(t("sh_copied"), linkHeld ? "ask" : "");
  } catch {
    el("linkField").value = address;
    sayLink(t("sh_copy_fail"), "address");
    el("linkField").select();
  }
};
window.addEventListener("hashchange", () => openLink(location.hash));
openLink(location.hash);
