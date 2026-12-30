// One production line that makes 2 or 3 products: a row of its own in the top bar for every one added after the first,
// with its product and its own rate. The first product stays `selectedRecipe` and `rateNow`.

// ---- more products ----
const MORE_MOST = 2;  // besides the first one
// The recipes on the line, the first one first; `but` is the place that is being chosen again
const chosenNames = (first, more, but) => [first, ...more.map(p => p.recipe)].filter((_, k) => k !== but);
// A recipe cannot be taken when it, or another way to make the same product, is on the line already
function productTaken(r, names, recipes) {
  return names.some(n => n === r.name || (recipes.find(x => x.name === n) || {}).product === r.product);
}
// What a link, a save, a list or the settings file says, cut down to what can stand on the line
function cleanMore(list, first, recipes, [least, most]) {
  const out = [];
  for (const p of Array.isArray(list) ? list : []) {
    const r = recipes.find(x => x.name === p?.recipe), rate = Number(p?.rate);
    if (out.length >= MORE_MOST || !r || r.problem || !(rate > 0) || productTaken(r, chosenNames(first, out), recipes)) continue;
    out.push({recipe: r.name, rate: Math.max(least, Math.min(most, rate)), ...(p.unit ? {unit: p.unit} : {})});
  }
  return out;
}
// As the server takes it
const moreAsked = more => more.map(p => ({recipe: p.recipe, items_per_sec: Math.round(p.rate * 1e6) / 1e6}));
const moreTaken = list => (list || []).map(p => ({recipe: p.recipe, rate: p.items_per_sec}));
// ---- end of more products ----

let pickFor = 0;  // whom the list of products is choosing for: 0 the first one, else the place in the row of products
const rowNodes = new Map();  // product -> its row
const nameOfRecipe = name => { const r = catalog && catalog.recipes.find(x => x.name === name); return r ? recName(r) : itemName(name); };
const pickedName = () => pickFor ? moreProducts[pickFor - 1]?.recipe : selectedRecipe;
const takenHere = r => productTaken(r, chosenNames(selectedRecipe, moreProducts, pickFor), catalog.recipes);

// The bar changes its height and its rows move: both glide
function reflowTop(change) {
  const top = document.querySelector(".top");
  const parts = () => [...top.children].filter(n => !n.classList.contains("ask")).concat(...top.querySelectorAll(".line"));
  const was = top.offsetHeight, before = new Map(parts().map(n => [n, n.getBoundingClientRect()]));
  change();
  for (const n of parts()) {
    const a = before.get(n), b = n.getBoundingClientRect();
    if (a && a.width && b.width && Math.abs(a.left - b.left) + Math.abs(a.top - b.top) > 1) move(n, [{transform: `translate(${a.left - b.left}px, ${a.top - b.top}px)`}, {transform: "none"}], 260);
  }
  if (top.offsetHeight !== was) move(top, [{height: `${was}px`}, {height: `${top.offsetHeight}px`}], 260);
}

const make = (tag, cls) => { const n = document.createElement(tag); if (cls) n.className = cls; return n; };

// How fast: a number that can be a sum, and its unit. The one way to ask for a rate, wherever a product is ordered.
// `p` has `recipe`, `rate` (per second) and `unit`; `changed` runs after every change of the rate, `label` names the field
function makeRate(p, changed, label) {
  const rate = make("div", "rate"), input = make("input"), unit = make("button", "btn unit"), menu = make("div", "menu down"), note = make("span", "rate-note");
  unit.type = "button";
  input.type = "text"; input.inputMode = "decimal"; input.autocomplete = "off"; input.spellcheck = false;
  unit.setAttribute("aria-haspopup", "menu"); unit.setAttribute("aria-expanded", "false");
  menu.setAttribute("role", "menu"); note.setAttribute("role", "status");
  rate.append(input, unit, menu, note);

  const show = wireMenu(unit, menu);
  const now = () => unitOf(p.unit, p.recipe);
  const take = () => {
    const typed = input.value.trim(), refused = typed !== "" && rateRefused(typed, unitSize(now()));
    face(true);
    sayRefused(note, typed, refused, now(), p.rate);
  };
  input.oninput = () => {
    note.classList.remove("on");
    const v = calculate(input.value);
    markInvalid(input, v === null);
    if (v !== null) { p.rate = clampRate(v * unitSize(now())); face(); changed(); }
  };
  input.onfocus = () => input.select();
  input.onblur = take;
  input.onkeydown = e => rateKeys(e, now(), p.rate, perSec => { p.rate = clampRate(perSec); face(true); changed(); }, () => { take(); input.select(); });
  menu.onclick = ev => {
    const b = ev.target.closest("[data-unit]");
    if (!b) return;
    if (b.getAttribute("aria-disabled")) { ev.stopPropagation(); return; }
    if (ev.detail === 0) unit.focus();
    show(false);
    p.unit = b.dataset.unit;
    face(true);
    move(unit, [{opacity: .3, transform: "translateY(-4px)"}, {opacity: 1, transform: "none"}], 200);
  };
  // The field is rewritten only when the reader is not typing in it
  function face(rewrite = false) {
    const u = now();
    if (rewrite || document.activeElement !== input) { input.value = tidy(p.rate / unitSize(u)); markInvalid(input, false); }
    input.setAttribute("aria-label", label());
    input.title = u === "s" ? `${shownRate(p.rate * 60)} /min` : `${shownRate(p.rate)} /s`;
    unit.title = t("unit_hint");
    unit.replaceChildren(...unitFace(u));
    menu.replaceChildren(...unitButtons(u, p.recipe));
  }
  return {rate, input, face};
}

function makeRow(p) {
  const line = make("div", "line more"), product = make("button", "btn product"), name = make("span"), drop = make("button", "btn icon drop");
  const which = () => fill(t("product_n"), {n: moreProducts.indexOf(p) + 2});
  const {rate, input, face: rateFace} = makeRate(p, renderResultHead, () => `${t("target_rate")}, ${which()}`);
  product.type = drop.type = "button";
  drop.textContent = "×";
  product.append(name); line.append(product, rate, drop);
  product.onclick = () => openPicker(moreProducts.indexOf(p) + 1);
  drop.onclick = () => removeProduct(p);

  // The words and the numbers of the row
  function face() {
    rateFace();
    name.replaceChildren(makeIcon(p.recipe, "ico-sm"), nameOfRecipe(p.recipe));
    product.title = `${which()}: ${nameOfRecipe(p.recipe)}`;
    drop.title = t("remove_product"); drop.setAttribute("aria-label", `${t("remove_product")}: ${nameOfRecipe(p.recipe)}`);
  }
  return {line, face, input, product};
}

// The rows as `moreProducts` says them: new ones come in, those gone leave, the rest only take the new words
function renderProducts() {
  const box = el("moreList"), top = document.querySelector(".top");
  offFor(el("btnAddProduct"), moreProducts.length >= MORE_MOST ? "why_three" : "");
  const gone = [...rowNodes].filter(([p]) => !moreProducts.includes(p));
  const fresh = moreProducts.filter(p => !rowNodes.has(p));
  const change = () => {
    for (const [p, row] of gone) { rowNodes.delete(p); row.line.remove(); }
    for (const p of fresh) { const row = makeRow(p); rowNodes.set(p, row); box.append(row.line); }
    top.classList.toggle("several", moreProducts.length > 0);
    for (const row of rowNodes.values()) row.face();
  };
  if (!fresh.length && !gone.length) { change(); return; }
  reflowTop(change);
  for (const p of fresh) move(rowNodes.get(p).line, [{opacity: 0, transform: "translateY(-8px)"}, {opacity: 1, transform: "none"}], 260);
}

// After the line got or lost a product: the notes, the result's "made for other settings" and the list of inputs
function productsChanged() {
  renderProducts();
  setRate(rateNow);  // the speed picks and the generator's note go with the products
  noteOwnTab(selectedRecipe);
  allIntermediatesCache = [];
  keepSoon();
  return refreshSupplyPreview(false);
}

function removeProduct(p) {
  const row = rowNodes.get(p);
  if (!row || row.leaving) return;
  row.leaving = true;
  const done = () => {
    moreProducts = moreProducts.filter(x => x !== p);
    productsChanged();
    (moreProducts.length ? rowNodes.get(moreProducts.at(-1)).product : el("btnAddProduct")).focus({preventScroll: true});
  };
  if (calmMotion.matches) { done(); return; }
  row.line.animate([{opacity: 1, transform: "none"}, {opacity: 0, transform: "translateY(-8px)"}], {duration: 160, easing: "ease-in", fill: "forwards"}).onfinish = done;
}

// ---- the list of products, when it chooses for one of the added ones ----
function openPicker(k) {
  pickFor = k;
  openDlg("dlgProduct");
}
// Said in the head of the window; what belongs to the first product alone is put away
function facePicker() {
  const title = el("dlgProduct").querySelector("h2");
  const which = fill(t("product_n"), {n: pickFor + 1});
  title.textContent = pickFor ? which[0].toUpperCase() + which.slice(1) : t("sec1");
  el("labOpen").classList.toggle("hidden", !!pickFor);
  el("rngRate").closest(".field").classList.toggle("hidden", !!pickFor);
}
function pickMore(r) {
  const old = moreProducts[pickFor - 1];
  if (old) old.recipe = r.name;
  else moreProducts.push({recipe: r.name, rate: rateNow, unit: rateUnit});
  const p = old || moreProducts.at(-1);
  el("dlgProduct").close();
  productsChanged();
  if (!old && !touchOnly()) rowNodes.get(p).input.focus();  // its rate is what is asked next
}
el("dlgProduct").addEventListener("close", () => { if (!el("dlgProduct").open) pickFor = 0; });
el("btnAddProduct").onclick = () => openPicker(moreProducts.length + 1);
