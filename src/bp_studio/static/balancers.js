// Balancers of belts: how many belts come in and how many go out, every layout of that size, the drawing at once, copy it.
// The layouts are ready in files and were seen working in Factorio (/api/balancers/...): our own and those of players.
// The drawing is the canvas of the production line, lent as in the power plants (lendStage).

const BL_MOST = 10;  // sizes with buttons; the others are in a list
const BL = {options: null, list: [], listOf: "", built: null, ask: 0, gear: {n: 4, m: 4, tier: "transport-belt", id: ""}};

const balancersShown = () => document.body.classList.contains("mode-balancers");

function blTake(kept) {
  if (!kept || typeof kept !== "object") return;
  const g = BL.gear, side = x => Number.isInteger(x) && x >= 1 && x <= 999;
  if (side(kept.n) && side(kept.m)) { g.n = kept.n; g.m = kept.m; }
  if (Object.hasOwn(PW_BELTS, kept.tier)) g.tier = kept.tier;
  if (typeof kept.id === "string" && /^[0-9a-f]{0,12}$/.test(kept.id)) g.id = kept.id;
}
blTake(PREFS.balancers);
const balancersPrefs = () => BL.gear;

const blHas = (n, m) => !!BL.options && Object.hasOwn(BL.options.pairs, `${n}-${m}`);
const blSay = (text, bad = false) => sayError(el("blStatus"), el("blError"), text, bad);

function blChoice(box, values, chosen, why, pick) {
  // The buttons are made once and then only changed, so that the chosen one can fade from one to another
  if (box.children.length !== values.length) {
    box.replaceChildren(...values.map(value => {
      const b = document.createElement("button");
      b.type = "button"; b.className = "pw-kind"; b.dataset.value = value; b.textContent = value;
      return b;
    }));
  }
  values.forEach((value, k) => {
    const b = box.children[k], on = value === chosen;
    b.classList.toggle("active", on); b.setAttribute("aria-pressed", String(on));
    offFor(b, why(value));
    b.onclick = () => { if (!b.disabled && b.getAttribute("aria-disabled") !== "true") pick(value); };
  });
}

function blSize(n, m) {
  const g = BL.gear;
  if (g.n === n && g.m === m) return;
  // Another number of entries may have no balancer to the exits chosen before: take the nearest that has one
  if (!blHas(n, m)) {
    const near = [...Array(BL_MOST).keys()].map(k => k + 1).filter(x => blHas(n, x)).sort((a, b) => Math.abs(a - m) - Math.abs(b - m));
    if (near.length) m = near[0];
  }
  g.n = n; g.m = m; g.id = "";
  keepSoon();
  blBuild();
}

function blFace() {
  const g = BL.gear, sides = [...Array(BL_MOST).keys()].map(k => k + 1);
  blChoice(el("blIn"), sides, g.n, n => BL.options && !sides.some(m => blHas(n, m)) ? "why_bl_none" : "", n => blSize(n, g.m));
  blChoice(el("blOut"), sides, g.m, m => BL.options && !blHas(g.n, m) ? "why_bl_none" : "", m => blSize(g.n, m));
  blBeltFace();
  const more = el("blMore"), pairs = Object.keys(BL.options?.pairs || {}).filter(p => p.split("-").some(x => Number(x) > BL_MOST));
  if (more.options.length !== pairs.length + 1) more.replaceChildren(new Option("", ""), ...pairs.map(p => new Option(`${p} (${BL.options.pairs[p]})`, p)));
  more.options[0].textContent = t("bl_more_none");
  more.value = Math.max(g.n, g.m) > BL_MOST && blHas(g.n, g.m) ? `${g.n}-${g.m}` : "";
  const book = el("blBook"), has = blHas(g.n, g.m);
  book.textContent = fill(t("bl_book_one"), {a: `${g.n}-${g.m}`});
  book.classList.toggle("hidden", !has);
}

// The colours of belts the chosen layout was not yet tried on in Factorio say so, in the list and below it
function blBeltFace() {
  const seen = BL.built?.checked, note = el("blBeltNote");
  for (const o of el("blBelt").options) o.textContent = seen && o.value !== seen ? fill(t("bl_unseen"), {a: listName(o.value)}) : listName(o.value);
  el("blBelt").value = BL.gear.tier;
  const text = seen ? fill(t(BL.built.drawn === seen ? "bl_seen" : "bl_seen_not"), {a: listName(seen), b: listName(BL.built.drawn)}) : "";
  if (note.textContent === text) return;
  note.textContent = text;
  move(note, [{opacity: 0}, {opacity: 1}], 200);
}

// All in which layouts of one size can differ, so that it is seen why a bigger one is there too: [word, what stands in it]
function blMarks(x) {
  return [["split", fmtNum(x.splitters)], x.unlimited ? ["full"] : x.worst < .95 && ["worst", `${Math.round(x.worst * 100)}%`], x.lanes && ["lanes"], !x.take && ["take"],
    x.tier ? x.tier !== "transport-belt" && ["belt", t(`tg_${x.tier}`)] : ["mixed"]].filter(Boolean);
}
const blTags = x => blMarks(x).map(([k, a]) => fill(t(`bl_tag_${k}`), {a})).join(", ");

// What the words on the layouts of this size mean; those that none of them has are left out
function blWords() {
  const said = new Map(BL.list.flatMap(blMarks).reverse()), row = (k, v) => [Object.assign(document.createElement("dt"), {textContent: k}), Object.assign(document.createElement("dd"), {textContent: v})];
  el("blWords").classList.toggle("hidden", !BL.list.length);
  if (!BL.list.length) return;
  const x = BL.list[0];
  el("blWordsList").replaceChildren(...row(`${x.across}×${x.along}`, fill(t("bl_word_size"), {a: x.across, b: x.along})),
    ...["split", "full", "worst", "lanes", "take", "belt", "mixed"].filter(k => said.has(k)).flatMap(k => row(fill(t(`bl_tag_${k}`), {a: said.get(k)}), fill(t(`bl_word_${k}`), {a: said.get(k)}))));
}

function blListFace() {
  const g = BL.gear, box = el("blList"), fresh = box.dataset.of !== BL.listOf;
  el("blListName").textContent = BL.list.length ? fill(t("bl_list"), {a: `${g.n}-${g.m}`, n: fmtNum(BL.list.length)}) : "";
  if (fresh) {
    box.dataset.of = BL.listOf;
    box.scrollTop = 0;
    box.replaceChildren(...BL.list.map(x => {
      const b = document.createElement("button");
      b.type = "button"; b.className = "pw-kind";
      b.append(document.createElement("b"), document.createElement("small"));
      b.onclick = () => { if (BL.gear.id !== x.id) { BL.gear.id = x.id; keepSoon(); blBuild(); } };
      return b;
    }));
  }
  BL.list.forEach((x, k) => {
    const b = box.children[k], on = x.id === BL.built?.id;
    b.children[0].textContent = `${x.across}×${x.along}`;
    b.children[1].textContent = blTags(x);
    b.classList.toggle("active", on); b.setAttribute("aria-pressed", String(on));
    if (on && fresh) box.scrollTop = b.offsetTop - box.offsetTop - box.clientHeight / 2 + b.offsetHeight / 2;
  });
  box.classList.remove("stale");
  blWords();
}

function blFromText(got) {
  if (!got.source.startsWith("https://")) return [t("bl_ours")];
  const at = new URL(got.source), a = document.createElement("a");
  a.href = at.href; a.target = "_blank"; a.rel = "noopener noreferrer";
  a.textContent = at.host === "github.com" ? `GitHub, ${at.pathname.split("/")[1]}` : at.host.replace(/^www\./, "");
  const label = got.label.replace(/\[[^\]]*=[^\]]*\]/g, "").trim();
  return [`${t("bl_from")}: `, a, label ? ` (${label})` : ""];
}

function blRender() {
  const got = BL.built;
  el("blResult").classList.toggle("hidden", !got);
  el("blEmpty").classList.toggle("hidden", !!got);
  if (!got) return;
  el("blKpis").replaceChildren(
    owLine(t("bl_size"), `${got.across}×${got.along}`, t("bl_size_d")),
    owLine(t("bl_splitters"), fmtNum(got.splitters)));
  const more = [got.unlimited ? t("bl_full_yes") : fill(t("bl_full_no"), {a: `${Math.round(got.worst * 100)}%`})];
  if (got.lanes) more.push(t("bl_lanes_yes"));
  if (!got.take) more.push(t("bl_take_no"));
  if (!got.drawn) more.push(t("bl_mixed"));
  else if (got.drawn !== BL.gear.tier) more.push(fill(t("bl_belt_up"), {a: listName(got.drawn)}));
  el("blNote").textContent = more.join(" ");
  el("blFrom").replaceChildren(...blFromText(got));
  blBeltFace();
}

function balancersStage(fit) {
  if (BL.built && balancersShown()) lendStage("blStageSlot", BL.built.view, fit);
}

async function blBuild() {
  const no = ++BL.ask, g = BL.gear, of = `${g.n}-${g.m}`;
  blFace();
  if (!blHas(g.n, g.m)) {
    BL.built = null; BL.list = []; BL.listOf = ""; blSay(t("why_bl_none")); blRender(); blListFace(); el("blStageSlot").classList.add("stale");
    return;
  }
  try {
    if (BL.listOf !== of) el("blList").classList.add("stale");
    const [list, got] = await Promise.all([
      BL.listOf === of ? BL.list : fetch(`/api/balancers/size?n=${g.n}&m=${g.m}`).then(r => { if (!r.ok) throw new Error(`HTTP ${r.status}`); return r.json(); }),
      mlPost("/api/balancers/build", {n: g.n, m: g.m, id: g.id, tier: g.tier, lang: currentLang})]);
    if (no !== BL.ask) return;  // something else was chosen meanwhile
    BL.list = list; BL.listOf = of; BL.built = got;
    blSay("");
    el("blStageSlot").classList.remove("stale");
    blRender(); blListFace(); balancersStage(true);
  } catch (e) {
    if (no !== BL.ask) return;
    BL.built = null; blRender(); el("blList").classList.remove("stale"); el("blStageSlot").classList.add("stale");
    blSay(`${t("ow_err")} ${e.message}`, true);
  }
}

async function balancersOpen() {
  blFace();
  if (!BL.options) {
    try {
      const r = await fetch("/api/balancers/options");
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      BL.options = await r.json();
    } catch (e) { blSay(`${t("ow_err")} ${e.message}`, true); return; }
  }
  if (!balancersShown()) return;
  if (BL.built) { blFace(); blRender(); blListFace(); balancersStage(true); } else blBuild();
}

el("blBelt").onchange = () => { BL.gear.tier = el("blBelt").value; keepSoon(); blBuild(); };
el("blMore").onchange = () => { const [n, m] = el("blMore").value.split("-").map(Number); if (n) blSize(n, m); else blFace(); };
// A blueprint book as a file. Fetched, not linked: the browser edition has no server that a link could reach
async function blSave(btn, size) {
  if (btn.disabled) return;
  btn.disabled = true;
  try {
    const r = await fetch(`/api/balancers/book?${size ? `n=${size[0]}&m=${size[1]}&` : ""}lang=${encodeURIComponent(currentLang)}`);
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([await r.text()], {type: "text/plain"}));
    a.download = size ? `balancers-${size.join("-")}.txt` : "balancers-all.txt";
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 10000);
    tell(btn, `✓ ${t("bl_book_done")}`);
  } catch (e) { blSay(`${t("ow_err")} ${e.message}`, true); }
  finally { btn.disabled = false; }
}
el("blBook").onclick = () => blSave(el("blBook"), [BL.gear.n, BL.gear.m]);
el("blBookAll").onclick = () => blSave(el("blBookAll"));
el("blCopy").onclick = () => copyText(el("blCopy"), () => BL.built && BL.built.blueprint);

// Hook into the mode picker, the saved mode and the language switcher (as upgrades.js does)
const blOtherModes = pickMode;
pickMode = function (mode) {
  const on = mode === "balancers";
  blOtherModes(on ? "line" : mode);
  document.body.classList.toggle("mode-balancers", on);
  el("balancersView").classList.toggle("hidden", !on);
  if (!on) return;
  document.body.classList.add("mode-mall", "mode-own");  // no bars of the production line, a panel on the left
  el("btnModeName").textContent = t("md_balancers");
  balancersOpen();
  keepSoon();
};
const blOtherPrefs = mallPrefs;
mallPrefs = () => balancersShown() ? {...blOtherPrefs(), mode: "balancers"} : blOtherPrefs();
const blLang = setLang;
setLang = async function (lang) {
  await blLang(lang);
  if (balancersShown()) el("btnModeName").textContent = t("md_balancers");
  blFace(); blRender(); blListFace();
  if (balancersShown() && BL.built) blBuild();  // the blueprint is described in the language of the page
};
