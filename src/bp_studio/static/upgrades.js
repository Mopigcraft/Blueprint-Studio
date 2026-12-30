// Upgrade Planner generator (1.7): presets on top, manual rules per family below, live Factorio 2.1 string.
// Every valid pair comes from Factorio's own data (/api/upgrades/options); plain DOM only, every disabled control uses offFor.

const UP_QUALITIES = ["normal", "uncommon", "rare", "epic", "legendary"];
const UP_KEEP = "keep";
const UPGRADES = {
  options: null,
  byName: {},
  byFamily: {},
  rules: [],
  nextId: 1,
  family: "all",
  preset: "",
  label: "",
  description: "",
  built: null,
  ask: 0,
  timer: 0,
  loading: false,
  error: "",
};

const upgradesShown = () => document.body.classList.contains("mode-upgrades");

// Restore saved rules/label/description from settings.json
function upTake(kept) {
  if (!kept || typeof kept !== "object") return;
  if (typeof kept.label === "string") UPGRADES.label = kept.label;
  if (typeof kept.description === "string") UPGRADES.description = kept.description;
  if (typeof kept.preset === "string") UPGRADES.preset = kept.preset;
  if (Array.isArray(kept.rules)) {
    UPGRADES.rules = kept.rules
      .filter(r => r && typeof r.from_name === "string" && typeof r.to_name === "string")
      .map(r => upMakeRule(r));
  }
}

function upMakeRule(r) {
  return {
    id: UPGRADES.nextId++,
    from_name: String(r.from_name || ""),
    to_name: String(r.to_name || ""),
    from_quality: r.from_quality ? String(r.from_quality) : "any",
    from_comparator: r.from_comparator ? String(r.from_comparator) : "=",
    to_quality: r.to_quality ? String(r.to_quality) : "normal",
  };
}

upTake(PREFS.upgrades);

const upgradesPrefs = () => ({
  label: UPGRADES.label,
  description: UPGRADES.description,
  preset: UPGRADES.preset,
  rules: UPGRADES.rules.map(({from_name, to_name, from_quality, from_comparator, to_quality}) => ({
    from_name, to_name, from_quality, from_comparator, to_quality,
  })),
});

function upSay(text, bad = false) {
  UPGRADES.error = bad ? text : "";
  sayError(el("upStatus"), el("upError"), text, bad);
}

// Official Factorio name in the player's language (from locale_names.py via GAME_NAMES), falling back cleanly
function upItemName(name) {
  if (!name) return "";
  const info = UPGRADES.byName[name];
  if (info && info.kind === "item") return moduleName(name);
  return GAME_NAMES[name] || dict("ents")[name] || itemName(name);
}

function upPlanetName(planet) {
  if (!planet) return "";
  return GAME_NAMES[planet] || pretty(planet);
}

function upLabelWithPlanet(name) {
  const base = upItemName(name);
  const planet = UPGRADES.byName[name]?.planet;
  return planet ? `${base} (${upPlanetName(planet)})` : base;
}

function upQualityName(q) {
  if (!q || q === "any") return t("up_q_any");
  if (q === UP_KEEP) return t("up_q_keep");
  return listName(q);
}

function upFamilyName(id) {
  if (id === "all") return t("up_fam_all");
  const key = `up_fam_${id}`;
  const got = t(key);
  return got !== key ? got : pretty(id.replace(/^group_/, ""));
}

// Make an item icon with an optional small quality badge overlay
function upIconWithQuality(name, quality) {
  const wrap = document.createElement("span");
  wrap.className = "up-ico";
  wrap.append(makeIcon(name, "ico-sm"));
  if (quality && quality !== "any" && quality !== "normal" && quality !== UP_KEEP) {
    const badge = makeIcon(quality, "up-q-ico");
    badge.title = upQualityName(quality);
    wrap.append(badge);
  }
  return wrap;
}

// Estimate how many Factorio mappers a rule produces (matches backend _expand_rule)
function upRuleMappers(rule) {
  if (rule.to_quality === UP_KEEP && rule.from_quality === "any") {
    return (UPGRADES.options?.qualities || UP_QUALITIES).length;
  }
  return 1;
}

// Load options from /api/upgrades/options once
async function upLoadOptions() {
  if (UPGRADES.options) return UPGRADES.options;
  if (UPGRADES.loading) return null;
  UPGRADES.loading = true;
  upSay(t("up_loading"));
  try {
    const r = await fetch("/api/upgrades/options");
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    const data = await r.json();
    UPGRADES.options = data;
    UPGRADES.byName = {};
    UPGRADES.byFamily = {};
    for (const fam of data.families) {
      UPGRADES.byFamily[fam.id] = fam;
      for (const it of fam.items) {
        UPGRADES.byName[it.name] = {...it, family: fam.id, quality_only: fam.quality_only};
      }
    }
    // Drop any restored rule whose items no longer exist or are no longer valid
    UPGRADES.rules = UPGRADES.rules.filter(rule => {
      const info = UPGRADES.byName[rule.from_name];
      return info && info.targets.includes(rule.to_name);
    });
    upSay("");
  } catch (e) {
    upSay(`${t("ow_err")} ${e.message}`, true);
  } finally {
    UPGRADES.loading = false;
  }
  return UPGRADES.options;
}

// Build payload for /api/upgrades/build
function upPayload() {
  return {
    label: UPGRADES.label,
    description: UPGRADES.description,
    rules: UPGRADES.rules.map(r => ({
      from_name: r.from_name,
      to_name: r.to_name,
      from_quality: r.from_quality === "any" ? null : r.from_quality,
      from_comparator: r.from_quality === "any" ? "=" : r.from_comparator,
      to_quality: r.to_quality === "normal" ? "normal" : r.to_quality,
    })),
  };
}

// Request the encoded Factorio 2.1 string from the backend
async function upBuild() {
  clearTimeout(UPGRADES.timer);
  const no = ++UPGRADES.ask;
  if (!UPGRADES.rules.length) {
    UPGRADES.built = null;
    upSay("");
    upRenderResult();
    return;
  }
  try {
    const got = await mlPost("/api/upgrades/build", upPayload());
    if (no !== UPGRADES.ask) return;
    UPGRADES.built = got;
    upSay("");
  } catch (e) {
    if (no !== UPGRADES.ask) return;
    UPGRADES.built = null;
    upSay(`${t("ow_err")} ${e.message}`, true);
  }
  upRenderResult();
}

function upBuildSoon() {
  clearTimeout(UPGRADES.timer);
  UPGRADES.timer = setTimeout(upBuild, 240);
}

// Render preset buttons on the left panel
function upRenderPresets() {
  const box = el("upPresets");
  if (!UPGRADES.options) {
    box.replaceChildren();
    return;
  }
  box.replaceChildren(...UPGRADES.options.presets.map(p => {
    const b = document.createElement("button");
    b.type = "button";
    const active = UPGRADES.preset === p.id;
    b.className = "pw-kind" + (active ? " active" : "");
    b.setAttribute("aria-pressed", String(active));
    b.append(makeIcon(p.icon, "ico-sm"));
    const wrap = document.createElement("span");
    wrap.className = "up-pre-txt";
    const name = document.createElement("span");
    name.textContent = t(`up_pre_${p.id}`);
    wrap.append(name);
    if (p.planet) {
      const tag = document.createElement("small");
      tag.className = "up-planet-tag";
      tag.textContent = upPlanetName(p.planet);
      wrap.append(tag);
    }
    b.append(wrap);
    b.onclick = () => upApplyPreset(p);
    return b;
  }));
}

function upApplyPreset(p) {
  UPGRADES.preset = p.id;
  UPGRADES.label = t(`up_pre_${p.id}`);
  UPGRADES.description = "";
  UPGRADES.rules = p.rules.map(r => upMakeRule(r));
  UPGRADES.family = "all";
  el("upLabel").value = UPGRADES.label;
  el("upDesc").value = UPGRADES.description;
  upRenderPresets();
  upRenderFamilies();
  upRenderRows();
  upBuild();
  keepSoon();
}

// Render family filter pills in the right workspace
function upRenderFamilies() {
  const box = el("upFamilies");
  if (!UPGRADES.options) {
    box.replaceChildren();
    return;
  }
  const counts = {all: UPGRADES.rules.length};
  for (const r of UPGRADES.rules) {
    const fam = UPGRADES.byName[r.from_name]?.family;
    if (fam) counts[fam] = (counts[fam] || 0) + 1;
  }
  const ids = ["all", ...UPGRADES.options.families.map(f => f.id)];
  box.replaceChildren(...ids.map(id => {
    const b = document.createElement("button");
    b.type = "button";
    const on = UPGRADES.family === id;
    b.className = "cat-pill" + (on ? " active" : "");
    b.setAttribute("aria-pressed", String(on));
    const n = counts[id] || 0;
    b.textContent = n ? `${upFamilyName(id)} (${n})` : upFamilyName(id);
    b.onclick = () => {
      UPGRADES.family = id;
      upRenderFamilies();
      upRenderRows();
    };
    return b;
  }));
}

// Pick a sensible default rule when the user clicks "+ Add rule"
function upDefaultRuleFor(familyId) {
  if (!UPGRADES.options) return null;
  const fam = familyId === "all" ? UPGRADES.options.families[0] : UPGRADES.byFamily[familyId] || UPGRADES.options.families[0];
  if (!fam || !fam.items.length) return null;
  // Prefer an item not yet used in the current list
  const used = new Set(UPGRADES.rules.map(r => r.from_name));
  const pick = fam.items.find(it => !used.has(it.name) && (it.next_upgrade || it.targets.length > 1))
    || fam.items.find(it => !used.has(it.name))
    || fam.items[0];
  if (fam.quality_only || pick.targets.length <= 1) {
    return upMakeRule({
      from_name: pick.name,
      to_name: pick.name,
      from_quality: "normal",
      from_comparator: "=",
      to_quality: "uncommon",
    });
  }
  const to = pick.next_upgrade || pick.targets.find(x => x !== pick.name) || pick.targets[0];
  return upMakeRule({
    from_name: pick.name,
    to_name: to,
    from_quality: "any",
    from_comparator: "=",
    to_quality: UP_KEEP,
  });
}

function upAddRule() {
  const rule = upDefaultRuleFor(UPGRADES.family);
  if (!rule) return;
  UPGRADES.preset = "";
  UPGRADES.rules.push(rule);
  upRenderPresets();
  upRenderFamilies();
  upRenderRows();
  upBuild();
  keepSoon();
  const row = el("upRows").querySelector(`[data-key="${rule.id}"]`);
  if (row) {
    row.scrollIntoView({behavior: calmMotion.matches ? "auto" : "smooth", block: "nearest"});
    const sel = row.querySelector("select");
    if (sel && !touchOnly()) sel.focus();
  }
}

// Source quality dropdown options: "any", "= normal" .. "= legendary", "< uncommon" .. "< legendary"
function upSourceQualityOptions() {
  const qs = UPGRADES.options?.qualities || UP_QUALITIES;
  const out = [{val: "any|=", label: t("up_q_any")}];
  for (const q of qs) out.push({val: `${q}|=`, label: `= ${upQualityName(q)}`});
  for (const q of qs.slice(1)) out.push({val: `${q}|<`, label: `< ${upQualityName(q)}`});
  return out;
}

// Ensure a rule stays valid after editing From or Quality
function upNormalizeRule(rule) {
  const info = UPGRADES.byName[rule.from_name];
  if (!info) return;
  if (!info.targets.includes(rule.to_name)) {
    rule.to_name = info.next_upgrade || info.targets.find(x => x !== rule.from_name) || info.targets[0];
  }
  const same = rule.from_name === rule.to_name;
  if (same) {
    if (rule.to_quality === UP_KEEP) {
      const qs = UPGRADES.options?.qualities || UP_QUALITIES;
      const base = rule.from_quality === "any" ? "normal" : rule.from_quality;
      const idx = qs.indexOf(base);
      rule.to_quality = qs[Math.min(qs.length - 1, idx + 1)] || "uncommon";
      if (rule.from_quality === "any") {
        rule.from_quality = "normal";
        rule.from_comparator = "=";
      }
    }
    // Same item + same quality with "=" would be a no-op: bump target quality one step
    if (rule.from_quality !== "any" && rule.from_comparator === "=" && rule.from_quality === rule.to_quality) {
      const qs = UPGRADES.options?.qualities || UP_QUALITIES;
      const idx = qs.indexOf(rule.from_quality);
      rule.to_quality = idx < qs.length - 1 ? qs[idx + 1] : qs[0];
    }
  }
}

// Build one row DOM element (plain DOM only)
function upBuildRowElement(rule) {
  const info = UPGRADES.byName[rule.from_name] || {};
  const toInfo = UPGRADES.byName[rule.to_name] || {};
  const row = document.createElement("div");
  row.className = "up-row";
  row.role = "listitem";
  row.dataset.key = String(rule.id);

  // Header metadata: family pill + Space Age planet tag(s) + mapper count if expanded (×5)
  const meta = document.createElement("div");
  meta.className = "up-row-meta";
  const famPill = document.createElement("span");
  famPill.className = "pill";
  famPill.textContent = upFamilyName(info.family || "");
  meta.append(famPill);
  const planets = [...new Set([info.planet, toInfo.planet].filter(Boolean))];
  for (const pl of planets) {
    const pPill = document.createElement("span");
    pPill.className = "pill up-planet-pill";
    pPill.textContent = upPlanetName(pl);
    meta.append(pPill);
  }
  const expandedCount = upRuleMappers(rule);
  if (expandedCount > 1) {
    const cPill = document.createElement("span");
    cPill.className = "pill";
    cPill.textContent = fill(t("up_rule_tiers"), {n: expandedCount});
    meta.append(cPill);
  }

  // FROM side
  const fromBox = document.createElement("div");
  fromBox.className = "up-side";
  const fromLbl = document.createElement("span");
  fromLbl.className = "up-side-lbl";
  fromLbl.textContent = t("up_from");
  fromBox.append(fromLbl, upIconWithQuality(rule.from_name, rule.from_quality));

  const selFrom = document.createElement("select");
  selFrom.className = "up-sel-item";
  selFrom.setAttribute("aria-label", t("up_from"));
  for (const fam of UPGRADES.options.families) {
    const og = document.createElement("optgroup");
    og.label = upFamilyName(fam.id);
    for (const it of fam.items) {
      og.append(new Option(upLabelWithPlanet(it.name), it.name, false, it.name === rule.from_name));
    }
    selFrom.append(og);
  }
  selFrom.value = rule.from_name;
  selFrom.onchange = () => {
    rule.from_name = selFrom.value;
    UPGRADES.preset = "";
    upNormalizeRule(rule);
    upRenderPresets();
    upRenderFamilies();
    upRenderRows();
    upBuild();
    keepSoon();
  };

  const selFq = document.createElement("select");
  selFq.className = "up-sel-q";
  selFq.setAttribute("aria-label", t("up_from_q"));
  const curFq = `${rule.from_quality}|${rule.from_quality === "any" ? "=" : rule.from_comparator}`;
  for (const o of upSourceQualityOptions()) {
    selFq.append(new Option(o.label, o.val, false, o.val === curFq));
  }
  selFq.value = curFq;
  selFq.onchange = () => {
    const [q, comp] = selFq.value.split("|");
    rule.from_quality = q;
    rule.from_comparator = comp || "=";
    UPGRADES.preset = "";
    upNormalizeRule(rule);
    upRenderPresets();
    upRenderRows();
    upBuild();
    keepSoon();
  };
  fromBox.append(selFrom, selFq);

  // ARROW
  const arrow = document.createElement("span");
  arrow.className = "up-arrow";
  arrow.setAttribute("aria-hidden", "true");
  arrow.textContent = "→";

  // TO side
  const toBox = document.createElement("div");
  toBox.className = "up-side";
  const toLbl = document.createElement("span");
  toLbl.className = "up-side-lbl";
  toLbl.textContent = t("up_to");
  toBox.append(toLbl, upIconWithQuality(rule.to_name, rule.to_quality));

  const selTo = document.createElement("select");
  selTo.className = "up-sel-item";
  selTo.setAttribute("aria-label", t("up_to"));
  for (const target of info.targets || [rule.to_name]) {
    selTo.append(new Option(upLabelWithPlanet(target), target, false, target === rule.to_name));
  }
  selTo.value = rule.to_name;
  selTo.onchange = () => {
    rule.to_name = selTo.value;
    UPGRADES.preset = "";
    upNormalizeRule(rule);
    upRenderPresets();
    upRenderRows();
    upBuild();
    keepSoon();
  };

  const selTq = document.createElement("select");
  selTq.className = "up-sel-q";
  selTq.setAttribute("aria-label", t("up_to_q"));
  const qs = UPGRADES.options?.qualities || UP_QUALITIES;
  if (rule.from_name !== rule.to_name) {
    selTq.append(new Option(t("up_q_keep"), UP_KEEP, false, rule.to_quality === UP_KEEP));
  }
  for (const q of qs) {
    // Skip no-op quality when mapping an entity to itself with "="
    if (rule.from_name === rule.to_name && rule.from_quality === q && rule.from_comparator === "=") continue;
    selTq.append(new Option(upQualityName(q), q, false, rule.to_quality === q));
  }
  selTq.value = rule.to_quality;
  selTq.onchange = () => {
    rule.to_quality = selTq.value;
    UPGRADES.preset = "";
    upNormalizeRule(rule);
    upRenderPresets();
    upRenderRows();
    upBuild();
    keepSoon();
  };
  toBox.append(selTo, selTq);

  // REMOVE button
  const del = document.createElement("button");
  del.type = "button";
  del.className = "btn square up-del";
  del.setAttribute("aria-label", t("up_remove"));
  del.title = t("up_remove");
  del.textContent = "×";
  del.onclick = () => {
    UPGRADES.rules = UPGRADES.rules.filter(x => x.id !== rule.id);
    UPGRADES.preset = "";
    upRenderPresets();
    upRenderFamilies();
    upRenderRows();
    upBuild();
    keepSoon();
  };

  const body = document.createElement("div");
  body.className = "up-row-body";
  body.append(fromBox, arrow, toBox, del);

  row.append(meta, body);
  return row;
}

// Render the rules list with smooth FLIP animation (glide)
function upRenderRows() {
  const list = el("upRows");
  const visible = UPGRADES.family === "all"
    ? UPGRADES.rules
    : UPGRADES.rules.filter(r => UPGRADES.byName[r.from_name]?.family === UPGRADES.family);

  const hasAny = UPGRADES.rules.length > 0;
  el("upEmpty").classList.toggle("hidden", hasAny);
  el("upFilterEmpty").classList.toggle("hidden", !hasAny || visible.length > 0);
  list.classList.toggle("hidden", !visible.length);

  glide(list, () => {
    if (!UPGRADES.options) {
      list.replaceChildren();
      return;
    }
    list.replaceChildren(...visible.map(upBuildRowElement));
  });

  // Check if any row has "any -> normal" on different items (which silently downgrades quality in Factorio!)
  const risky = UPGRADES.rules.some(r => r.from_name !== r.to_name && r.from_quality === "any" && r.to_quality === "normal");
  el("upQualityWarn").classList.toggle("on", risky);
}

// Render the left-panel result summary, icons, copy/clear buttons, and footer counter
function upRenderResult() {
  const built = UPGRADES.built;
  const max = UPGRADES.options?.max_mappers || 1000;
  const hasRules = UPGRADES.rules.length > 0;
  const totalMappers = built ? built.mapper_count : UPGRADES.rules.reduce((s, r) => s + upRuleMappers(r), 0);

  el("upEmptySide").classList.toggle("hidden", hasRules);
  el("upResult").classList.toggle("hidden", !hasRules);

  el("upKpis").replaceChildren(
    owLine(t("up_k_changes"), `${fmtNum(totalMappers)} / ${fmtNum(max)}`),
    owLine(t("up_k_rules"), fmtNum(UPGRADES.rules.length)),
  );

  const icoBox = el("upIcons");
  icoBox.replaceChildren(...((built && built.icons) || []).map(n => {
    const img = makeIcon(n, "ico-sm");
    img.title = upItemName(n);
    return img;
  }));

  el("upString").value = built ? built.blueprint : "";
  offFor(el("upCopy"), built ? "" : UPGRADES.error ? "why_up_invalid" : "why_up_empty");
  offFor(el("upClear"), hasRules ? "" : "why_up_empty");
  offFor(el("upAddBtn"), UPGRADES.options && totalMappers < max ? "" : totalMappers >= max ? "why_up_limit" : "why_busy");

  el("upCount").textContent = fill(t("up_count"), {n: fmtNum(totalMappers), max: fmtNum(max)});
  el("upCount").classList.toggle("bad", totalMappers > max);
}

async function upOpen() {
  el("upLabel").value = UPGRADES.label;
  el("upDesc").value = UPGRADES.description;
  upRenderResult();
  await upLoadOptions();
  upRenderPresets();
  upRenderFamilies();
  upRenderRows();
  if (UPGRADES.rules.length) upBuild(); else upRenderResult();
}

// Wire controls
el("upAddBtn").onclick = upAddRule;
el("upClear").onclick = () => {
  UPGRADES.rules = [];
  UPGRADES.preset = "";
  UPGRADES.built = null;
  UPGRADES.family = "all";
  upSay("");
  upRenderPresets();
  upRenderFamilies();
  upRenderRows();
  upRenderResult();
  keepSoon();
};
el("upCopy").onclick = () => copyText(el("upCopy"), () => UPGRADES.built && UPGRADES.built.blueprint);
el("upLabel").oninput = () => { UPGRADES.label = el("upLabel").value; keepSoon(); upBuildSoon(); };
el("upDesc").oninput = () => { UPGRADES.description = el("upDesc").value; keepSoon(); upBuildSoon(); };
el("upFixQuality").onclick = () => {
  for (const r of UPGRADES.rules) {
    if (r.from_name !== r.to_name && r.from_quality === "any" && r.to_quality === "normal") {
      r.to_quality = UP_KEEP;
    }
  }
  UPGRADES.preset = "";
  upRenderPresets();
  upRenderRows();
  upBuild();
  keepSoon();
};
el("upQualityTip").onclick = () => openTips("upgrade_quality");
el("upBpTip").onclick = () => openTips("upgrade_blueprint");
el("upShowAll").onclick = () => { UPGRADES.family = "all"; upRenderFamilies(); upRenderRows(); };

// Hook into mode picker, saved mode, and language switcher (same pattern as scrap.js / platforms.js)
const upOtherModes = pickMode;
pickMode = function (mode) {
  const up = mode === "upgrades";
  upOtherModes(up ? "line" : mode);
  document.body.classList.toggle("mode-upgrades", up);
  el("upgradesView").classList.toggle("hidden", !up);
  if (!up) return;
  document.body.classList.add("mode-mall", "mode-own");
  el("btnModeName").textContent = t("md_upgrades");
  upOpen();
  keepSoon();
};
const upOtherPrefs = mallPrefs;
mallPrefs = () => upgradesShown() ? {...upOtherPrefs(), mode: "upgrades"} : upOtherPrefs();
const upLang = setLang;
setLang = async function (lang) {
  await upLang(lang);
  if (upgradesShown()) el("btnModeName").textContent = t("md_upgrades");
  if (UPGRADES.preset) {
    UPGRADES.label = t(`up_pre_${UPGRADES.preset}`);
    el("upLabel").value = UPGRADES.label;
  }
  upRenderPresets();
  upRenderFamilies();
  upRenderRows();
  if (UPGRADES.rules.length) upBuild(); else upRenderResult();
};
upRenderResult();
