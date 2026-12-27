// Tips and hints, like the ones in Factorio: how to use the studio, and a few things about building in the game.
// The texts are in i18n.js (tip_<id>_t, tip_<id>_b; paragraphs split by a new line).
const TIPS = [
  ["tips_g_start", ["how", "first", "best", "drawing", "entries", "test", "keys"]],
  ["tips_g_mall", ["mall_lists", "mall_sources", "mall_gear", "mall_blocks", "mall_bus"]],
  ["tips_g_game", ["belts_first", "lanes", "sideload", "one_lane", "long", "direct", "beacons", "sandwich", "modules", "mall_game", "byproduct", "bulk", "under", "steam_row", "power_spiral", "fuel_choice", "solar_where", "reactor_shape", "priority_stock", "scrap_jam"]],
];
let tipShown = "how";

// The proportions of solar fields live with the power plants (power.js); the tip puts them in one table
function solarTable() {
  const table = document.createElement("table"), row = (cells, head) => {
    const tr = document.createElement("tr");
    tr.append(...cells.map((x, i) => { const c = document.createElement(head || !i ? "th" : "td"); c.scope = head ? "col" : "row"; if (!head && i) c.removeAttribute("scope"); c.textContent = x; return c; }));
    return tr;
  };
  table.className = "tip-table";
  table.append(row([t("pw_planet"), t("pw_tip_mix"), t("pw_tip_gives")], true), ...Object.entries(PW_SUN).map(([planet, [panels, stores, mw]]) =>
    row([pwName(planet), `100 : ${Math.round(100 * stores / panels)}`, pwMw(mw)])));
  return table;
}
function tipText(id) {
  if (id === "solar_where") return {title: t("pw_tip"), table: solarTable, body: [t("pw_tip_all"), ...Object.keys(PW_SUN).map(p => `${pwName(p)}: ${t(`pw_worth_${p}`)}`)]};
  return {title: t(`tip_${id}_t`), body: t(`tip_${id}_b`).split("\n")};
}

function renderTips() {
  const list = el("tipsList");
  list.replaceChildren(...TIPS.flatMap(([grp, ids]) => {
    const g = document.createElement("span"); g.className = "grp"; g.textContent = t(grp);
    return [g, ...ids.filter(id => !(id === "keys" && touchOnly())).map(id => {
      const b = document.createElement("button");
      b.type = "button"; b.role = "tab"; b.textContent = tipText(id).title;
      b.setAttribute("aria-selected", String(id === tipShown));
      b.tabIndex = id === tipShown ? 0 : -1;
      b.onclick = () => { tipShown = id; renderTips(); toTip(); };
      return b;
    })];
  }));
  const {title, body, table} = tipText(tipShown);
  const art = el("tipsShown");
  const h = document.createElement("h3"); h.textContent = title;
  art.replaceChildren(h, ...(table ? [table()] : []), ...body.map(line => { const p = document.createElement("p"); p.textContent = line; return p; }));
  art.style.animation = "none"; void art.offsetWidth; art.style.animation = "";  // the new tip slides in
}

// On a phone the text lies below the whole list: go down to it, or a click seems to do nothing
function toTip() {
  const art = el("tipsShown"), room = art.closest(".dlg-body").getBoundingClientRect();
  if (art.getBoundingClientRect().top > room.bottom - 80) art.scrollIntoView({behavior: calmMotion.matches ? "auto" : "smooth", block: "start"});
}

function openTips(id) {
  if (id) tipShown = id;
  for (const d of document.querySelectorAll("dialog[open]")) d.close();
  openDlg("dlgTips");
  renderTips();
  if (id) requestAnimationFrame(toTip);  // asked for this one: on a phone it lies below the list
}

// Up and down move through the list
el("tipsList").addEventListener("keydown", e => {
  const ids = TIPS.flatMap(([, x]) => x), at = ids.indexOf(tipShown);
  const to = {ArrowDown: at + 1, ArrowUp: at - 1, Home: 0, End: ids.length - 1}[e.key];
  if (to === undefined) return;
  e.preventDefault();
  tipShown = ids[(to + ids.length) % ids.length];
  renderTips();
  el("tipsList").querySelector('[aria-selected="true"]').focus();
});
