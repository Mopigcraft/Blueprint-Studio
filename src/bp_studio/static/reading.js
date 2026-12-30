// Reading the drawing: what rides on every belt, what a part of the factory makes (from far away), the list of items with
// their belts, what is lit, and what the pointer says. Nothing here changes a layout: all of it is told from the drawing.

const UNKNOWN_BELT = "#a39a8d";  // a belt nobody can tell about, among belts that are told
let recipeBook = null, recipeBookOf = null;
function recipeOf(name) {
  if (recipeBookOf !== catalog) { recipeBookOf = catalog; recipeBook = new Map(((catalog && catalog.recipes) || []).map(r => [r.name, r])); }
  return recipeBook && recipeBook.get(name);
}
const solids = list => (list || []).filter(x => x.type !== "fluid").map(x => x.name);
// What a machine with this recipe gives and takes on belts
function madeBy(v, recipe) {
  const r = recipeOf(recipe);
  if (r) return solids(r.results);
  const stage = (v.stages || []).find(s => s.recipe_name === recipe);
  return stage ? [stage.item_name] : [];
}
const takenBy = recipe => solids((recipeOf(recipe) || {}).ingredients);
// The two tiles of an inserter: it points at the one it takes from and drops on the other side
function inserterEnds(e) {
  const [dx, dy] = DIR_VEC[e.direction] || [0, -1], reach = e.name === "long-handed-inserter" ? 2 : 1;
  return [[e.x + dx * reach, e.y + dy * reach], [e.x - dx * reach, e.y - dy * reach]];
}

// ---- what the belts carry ----
// A belt carries what the machines beside it put on it and what the signs at its ends say. Where neither tells, the one
// thing all machines that take from it need
function beltItems(v, belts, grid) {
  const known = new Map(), used = new Map();
  const netAt = (x, y) => { const e = grid.get(`${x},${y}`); return e && isBelt(e) ? belts.netOf(e) : null; };
  const add = (net, names) => { if (!known.has(net)) known.set(net, new Set()); for (const n of names) if (n) known.get(net).add(n); };
  const signs = [];
  for (const e of v.entities) {
    if (e.role === "inserter") {
      const [[tx, ty], [dx, dy]] = inserterEnds(e), from = grid.get(`${tx},${ty}`), to = grid.get(`${dx},${dy}`);
      if (from && from.recipe && netAt(dx, dy)) add(netAt(dx, dy), madeBy(v, from.recipe));
      const net = netAt(tx, ty);
      if (net && to && to.recipe) { if (!used.has(net)) used.set(net, []); used.get(net).push(takenBy(to.recipe)); }
      continue;
    }
    const names = e.icons || (e.icon_name ? e.icon_name.split("|") : null);
    if (!names || e.icon_type === "fluid") continue;
    if (isBelt(e)) add(belts.netOf(e), names);
    else if (e.role === "signpost") signs.push([e, names]);
  }
  // A sign stands at the end of its belt: the belt that runs into it or out of it, beside it first. A sign set off to the
  // side of its belt names it only when no arm has said what rides there
  for (const [e, names] of signs) {
    const runs = ([x, y]) => { const b = grid.get(`${e.x + x},${e.y + y}`); return b && isBelt(b) && (b.direction % 8 === 4) === !!x; };
    const ahead = [[[1, 0], [-1, 0]], [[0, 1], [0, -1]]].map(ways => ways.filter(runs)).find(ways => ways.length);
    const nets = (ahead || [[0, 1], [0, -1]]).map(([x, y]) => netAt(e.x + x, e.y + y)).filter(n => n && (ahead || !known.has(n)));
    for (const net of nets) add(net, names);
  }
  for (const net of belts.list) {
    let items = [...(known.get(net) || [])];
    if (!items.length && used.has(net)) {
      const [first, ...rest] = used.get(net);
      const all = first.filter(n => rest.every(list => list.includes(n)));
      if (all.length <= 2) items = all;
    }
    net.items = items.length <= 4 ? items.sort() : [];  // more than four: a belt of everything, no word on it helps
  }
  const keys = [...new Set(belts.list.filter(n => n.items.length).map(n => n.items.join("+")))].sort((a, b) => a.split("+").length - b.split("+").length || a.localeCompare(b));
  if (keys.length) for (const net of belts.list) net.color = net.items.length ? BELT_COLORS[keys.indexOf(net.items.join("+")) % BELT_COLORS.length] : UNKNOWN_BELT;
  // Nothing is known of what runs on them (a balancer): the colour of the belt itself, as in the game
  else for (const net of belts.list) net.color = TIER_COLORS[[...net.parts][0].name.replace(/underground-belt|splitter/, "transport-belt")] || net.color;
  beltLanes(v, belts, grid);
}

// ---- what rides on each of the two lanes ----
// The rules of the game: an arm fills the far lane (the right one of a belt that runs along it), a belt that joins from the
// side fills the lane it comes from, a turn and a tunnel keep the lanes, a splitter too. `belts.lanes`: belt -> [left, right].
function beltLanes(v, belts, grid) {
  const lanes = new Map(), after = new Map(), fed = new Set(), raw = v.raw_inputs_per_sec || {}, work = [];
  const left = e => { const [dx, dy] = DIR_VEC[e.direction]; return [dy, -dx]; };
  const put = (e, k, names) => {
    if (!lanes.has(e)) lanes.set(e, [new Set(), new Set()]);
    const lane = lanes.get(e)[k], was = lane.size;
    for (const n of names) if (n) lane.add(n);
    if (lane.size > was) work.push(e);
  };
  for (const [a, b] of belts.links) { if (!after.has(a)) after.set(a, new Set()); after.get(a).add(b); fed.add(b); }
  const enter = (e, names) => { const both = names.length === 2 && !names.every(n => n === names[0]); [0, 1].forEach(k => put(e, k, (both ? [names[k]] : names).filter(n => n in raw))); };
  for (const e of v.entities) {
    if (e.role === "inserter") {
      const [[tx, ty], [dx, dy]] = inserterEnds(e), from = grid.get(`${tx},${ty}`), to = grid.get(`${dx},${dy}`);
      if (!from || !from.recipe || !to || !isBelt(to)) continue;
      const [ax, ay] = DIR_VEC[e.direction] || [0, -1], [lx, ly] = left(to);
      put(to, -(ax * lx + ay * ly) > 0 ? 0 : 1, madeBy(v, from.recipe));
    } else if (e.icon_name && e.icon_type !== "fluid") {
      const names = e.icon_name.split("|");
      if (isBelt(e)) enter(e, names);
      else if (e.role === "signpost") for (const [x, y] of [[1, 0], [-1, 0], [0, 1], [0, -1]]) {
        const b = grid.get(`${e.x + x},${e.y + y}`);
        if (b && isBelt(b) && !fed.has(b) && belts.netOf(b).items.includes(names.find(Boolean))) { enter(b, names); break; }
      }
    }
  }
  while (work.length) {
    const e = work.pop(), [l, r] = lanes.get(e);
    for (const o of after.get(e) || []) {
      const [dx, dy] = DIR_VEC[e.direction], [lx, ly] = left(o), side = -(dx * lx + dy * ly);
      if (!side || belts.bends.has(o)) { put(o, 0, l); put(o, 1, r); }
      else put(o, side > 0 ? 0 : 1, [...l, ...r]);
    }
  }
  // How far along its belt a tile lies: things of two kinds on one lane keep their order from tile to tile
  const far = new Map(), all = belts.list.flatMap(n => [...n.parts]);
  for (const first of [...all.filter(e => !fed.has(e)), ...all]) {
    if (far.has(first)) continue;
    far.set(first, 0);
    for (const line = [first]; line.length;) {
      const e = line.pop();
      for (const o of after.get(e) || []) if (!far.has(o)) { far.set(o, far.get(e) + Math.max(Math.abs(o.x - e.x), Math.abs(o.y - e.y), 1)); line.push(o); }
    }
  }
  belts.lanes = new Map(all.map(e => {
    const got = (lanes.get(e) || [[], []]).map(x => [...x].sort()), items = belts.netOf(e).items;
    const told = got[0].length || got[1].length ? got : items.length > 1 ? [items.slice(0, 1), items.slice(1)] : [items, items];
    return [e, {lanes: told, far: far.get(e), ends: !after.has(e), starts: !fed.has(e)}];
  }));
}

// ---- how full the belts are ----
// Told from the plan, for each thing on its own: first against the belts, how much is needed further on; then along them,
// where a splitter parts things by that need, as full belts do in the game. Belts that run in a ring are left out.
// Result: belt -> Map(thing -> how much passes in a second); null where the plan does not say
function beltFlows(v, belts, grid) {
  const after = new Map(), before = new Map(), all = belts.list.flatMap(n => [...n.parts]), flows = new Map();
  for (const [a, b] of belts.links) {
    if (!after.has(a)) after.set(a, new Set());
    if (!before.has(b)) before.set(b, new Set());
    after.get(a).add(b); before.get(b).add(a);
  }
  const waits = new Map(all.map(e => [e, (before.get(e) || new Set()).size])), order = all.filter(e => !waits.get(e));
  for (const e of order) for (const o of after.get(e) || []) { waits.set(o, waits.get(o) - 1); if (!waits.get(o)) order.push(o); }
  const inRing = new Set(all.filter(e => waits.get(e)).map(e => belts.netOf(e)));
  // What one machine of every stage takes and gives in a second
  const count = new Map(), each = new Map(), stageOf = new Map((v.stages || []).map(s => [s.recipe_name, s]));
  for (const e of v.entities) if (e.recipe) count.set(e.recipe, (count.get(e.recipe) || 0) + 1);
  for (const [name, s] of stageOf) {
    const r = recipeOf(name), made = r && r.results.find(x => x.name === s.item_name);
    if (!made || !count.get(name)) continue;
    const more = s.effective_productivity || 1, times = s.actual_per_sec / (made.amount * more) / count.get(name);
    each.set(name, {takes: new Map(r.ingredients.map(x => [x.name, x.amount * times])), gives: new Map(r.results.map(x => [x.name, x.amount * times * more]))});
  }
  const puts = new Map(), takes = new Map(), arms = new Map();  // thing -> Map(belt -> how much); arms: machine|thing|way -> its inserters
  const add = (map, name, e, n) => { if (!map.has(name)) map.set(name, new Map()); map.get(name).set(e, (map.get(name).get(e) || 0) + n); };
  for (const e of v.entities) {
    if (e.role !== "inserter") continue;
    const [a, b] = inserterEnds(e).map(t => grid.get(t.join())), arm = (m, belt, way) => {
      const does = m && m.recipe && each.get(m.recipe);
      if (!does) return;
      const other = belt && !isBelt(belt) ? new Set([...(each.get(belt.recipe) || {takes: new Map(), gives: new Map()})[way === "gives" ? "takes" : "gives"].keys()]) : null;
      for (const name of does[way].keys()) {
        if (other ? !other.has(name) : !belt || way === "takes" && !belts.lanes.get(belt).lanes.flat().includes(name)) continue;
        const k = `${m.x},${m.y}|${name}|${way}`;
        if (!arms.has(k)) arms.set(k, {name, way, rate: does[way].get(name), to: []});
        arms.get(k).to.push(other ? null : belt);
      }
    };
    arm(a, b, "gives"); arm(b, a, "takes");
  }
  for (const {name, way, rate, to} of arms.values()) for (const belt of to) if (belt) add(way === "gives" ? puts : takes, name, belt, rate / to.length);
  // The ends: how much comes in and goes out there
  const raw = v.raw_inputs_per_sec || {};
  for (const e of v.entities) {
    if (!e.flow_per_sec || !e.icon_name || e.icon_type === "fluid") continue;
    const names = e.icon_name.split("|").filter(Boolean), nets = isBelt(e) ? [e] : [[1, 0], [-1, 0], [0, 1], [0, -1]].map(([x, y]) => grid.get(`${e.x + x},${e.y + y}`)).filter(b => b && isBelt(b));
    for (const name of names) {
      const into = name in raw, b = nets.find(b => !(into ? before : after).has(b) && belts.netOf(b).items.includes(name));
      if (b) add(into ? puts : takes, name, b, e.flow_per_sec / names.length);
    }
  }
  for (const name of new Set([...puts.keys(), ...takes.keys()])) {
    const put = puts.get(name) || new Map(), take = takes.get(name) || new Map(), need = new Map(), come = new Map();
    for (const e of [...order].reverse()) {
      let n = take.get(e) || 0;
      for (const o of after.get(e) || []) n += need.get(o) / before.get(o).size;
      need.set(e, Math.max(0, n - (put.get(e) || 0)));
    }
    for (const e of order) {
      const here = (come.get(e) || 0) + (put.get(e) || 0), left = Math.max(0, here - (take.get(e) || 0)), on = [...(after.get(e) || [])];
      if (here > 1e-6) { if (!flows.has(e)) flows.set(e, new Map()); flows.get(e).set(name, here); }
      const sum = on.reduce((s, o) => s + need.get(o), 0);
      for (const o of on) come.set(o, (come.get(o) || 0) + left * (sum > 1e-9 ? need.get(o) / sum : 1 / on.length));
    }
  }
  return new Map(all.map(e => [e, inRing.has(belts.netOf(e)) ? null : flows.get(e) || null]));
}
// How much passes a belt, and which part of the belt and of its fuller lane that takes
function beltLoad(e) {
  const {v, belts, entityGrid} = bpState, tier = ((catalog && catalog.belts) || []).find(b => b.id === e.name.replace(/underground-belt|splitter/, "transport-belt"));
  if (!tier || !(v.stages || []).length) return null;
  const flow = (belts.flows ||= beltFlows(v, belts, entityGrid)).get(e);
  if (!flow) return null;
  const {lanes} = belts.lanes.get(e), room = tier.rate * Math.max(e.width, e.height), lane = [0, 0];
  let rate = 0, takes = 0;  // `takes`: how much room; what lies in stacks takes less of it
  for (const [name, n] of flow) {
    const on = [0, 1].filter(k => lanes[k].includes(name));
    const thin = n / ((v.stacks || {})[name] || 1);
    rate += n; takes += thin;
    for (const k of on.length ? on : [0, 1]) lane[k] += thin / (on.length || 2);
  }
  return {rate, share: takes / room, lane: Math.max(...lane) / (room / 2)};
}

// Small pictures of the items, made once: shrunk in every picture anew they would flicker
const riderPictures = new Map();
function riderPicture(name) {
  if (riderPictures.has(name)) return riderPictures.get(name);
  const img = getCachedIcon(name);
  if (!img) return null;
  const c = document.createElement("canvas"), g = c.getContext("2d");
  c.width = c.height = 40; g.imageSmoothingQuality = "high";
  g.shadowColor = "rgba(0,0,0,.9)"; g.shadowBlur = 3; g.shadowOffsetY = 1;
  g.drawImage(img, 4, 4, 32, 32);
  riderPictures.set(name, c);
  return c;
}
const RIDER_GAP = .5, RIDER_SIZE = 12;  // two on each lane of a tile
const TIER_COLORS = {"transport-belt": "#e0b83a", "fast-transport-belt": "#e5605a", "express-transport-belt": "#5aa9e0", "turbo-transport-belt": "#9ece6a"};
const tierSpeed = e => /^turbo/.test(e.name) ? 2 : /^express/.test(e.name) ? 1.5 : /^fast/.test(e.name) ? 1 : .5;  // tiles in a second: a quarter of the game's, in the same proportions
let ride = {t: 0, at: 0};
const ridesNow = () => el("lkMove").checked && el("lkItems").checked && !calmMotion.matches;
function drawRiders(ctx, nets, minTx, maxTx, minTy, maxTy) {
  const cell = BP_CELL, h = cell / 2, {belts} = bpState;
  for (const net of nets) for (const e of net.parts) {
    if (e.x + e.width < minTx || e.x > maxTx || e.y + e.height < minTy || e.y > maxTy) continue;
    const {lanes, far, ends, starts} = belts.lanes.get(e), [dx, dy] = DIR_VEC[e.direction], bend = belts.bends.get(e);
    const tunnel = e.name.includes("underground-belt"), splitter = e.name.includes("splitter"), shift = .25 + ride.t * tierSpeed(e);
    const lo = tunnel && e.io_type !== "input" ? .62 : starts ? .16 : 0, hi = tunnel && e.io_type === "input" ? .38 : ends ? .84 : 1;
    for (let tx = 0; tx < e.width; tx++) for (let ty = 0; ty < e.height; ty++) {
      const cx = (e.x + tx) * cell + h, cy = (e.y + ty) * cell + h;
      for (let j = Math.ceil((far - shift) / RIDER_GAP); ; j++) {
        const at = j * RIDER_GAP + shift - far;
        if (at >= 1) break;
        if (at < lo || at > hi || splitter && Math.abs(at - .5) < .24) continue;
        let x = cx + dx * (at - .5) * cell, y = cy + dy * (at - .5) * cell, wx = dx, wy = dy;
        if (bend) {  // along the curve of the ribbon
          const u = 1 - at;
          x = cx + (bend[0] * u * u + dx * at * at) * h; y = cy + (bend[1] * u * u + dy * at * at) * h;
          wx = dx * at - bend[0] * u; wy = dy * at - bend[1] * u;
          const long = Math.hypot(wx, wy); wx /= long; wy /= long;
        }
        for (const k of [0, 1]) {
          const lane = lanes[k], img = lane.length && riderPicture(lane[((j % lane.length) + lane.length) % lane.length]), off = k ? -4.6 : 4.6;
          if (img) ctx.drawImage(img, x + wy * off - RIDER_SIZE / 2, y - wx * off - RIDER_SIZE / 2, RIDER_SIZE, RIDER_SIZE);
        }
      }
    }
  }
}

// The things on their lanes fade in as soon as they can be told apart; from afar the colour of the belt is enough
function drawBeltItems(ctx, nets, minTx, maxTx, minTy, maxTy, pxPerTile) {
  const close = Math.max(0, Math.min(1, (pxPerTile - 12) / 4));
  faded(ctx, close, () => drawRiders(ctx, nets, minTx, maxTx, minTy, maxTy));
  if (close && ridesNow()) {
    const now = performance.now();
    if (now !== ride.at) ride = {t: ride.t + Math.min(.05, (now - ride.at) / 1000), at: now};
    scheduleCanvasDraw();
  }
}

// ---- what a part of the factory makes, from far away ----
// Machines of one recipe that stand together. Their pictures shrink to nothing when the whole factory is on screen
function makerGroups(v) {
  const machines = v.entities.filter(e => e.recipe && e.width > 1), parent = machines.map((_, i) => i), seen = new Map();
  const root = i => { while (parent[i] !== i) i = parent[i] = parent[parent[i]]; return i; };
  machines.forEach((e, i) => {
    for (let x = e.x - 2; x < e.x + e.width + 2; x++) for (let y = e.y - 2; y < e.y + e.height + 2; y++) {
      const k = `${e.recipe}:${x},${y}`;
      if (seen.has(k)) parent[root(i)] = root(seen.get(k)); else seen.set(k, i);
    }
  });
  const groups = new Map();
  machines.forEach((e, i) => { const r = root(i); if (!groups.has(r)) groups.set(r, []); groups.get(r).push(e); });
  return [...groups.values()].map(list => {
    const x0 = Math.min(...list.map(e => e.x)), x1 = Math.max(...list.map(e => e.x + e.width));
    const y0 = Math.min(...list.map(e => e.y)), y1 = Math.max(...list.map(e => e.y + e.height));
    const gap = e => Math.hypot(e.x + e.width / 2 - (x0 + x1) / 2, e.y + e.height / 2 - (y0 + y1) / 2);
    const at = list.reduce((a, b) => gap(b) < gap(a) ? b : a);  // on a machine, not on the empty middle of a ring
    return {recipe: at.recipe, n: list.length, x: at.x + at.width / 2, y: at.y + at.height / 2, side: Math.min(at.width, at.height), wide: x1 - x0, high: y1 - y0};
  }).sort((a, b) => b.n - a.n);
}

// Badges of a size of their own, whatever the zoom; they fade away as the machines grow large enough to be read
const makerPictures = new Map();
// Drawn once for every item and number, then only copied: a very big factory has hundreds on screen
function makerPicture(recipe, n) {
  const img = getCachedIcon(recipe), key = `${recipe}:${n}:${!!img}:${currentLang}`;
  if (makerPictures.has(key)) return makerPictures.get(key);
  if (makerPictures.size > 600) makerPictures.clear();
  const c = document.createElement("canvas"), k = 2, words = n > 1 ? `×${fmtNum(n)}` : "", g = c.getContext("2d");
  g.font = PORT_FONT;
  const w = Math.ceil(28 + (words ? g.measureText(words).width + 6 : 0)), h = 28;
  c.width = w * k; c.height = h * k;
  g.scale(k, k); g.font = PORT_FONT; g.textBaseline = "middle";
  g.fillStyle = "rgba(18,16,14,.9)"; g.strokeStyle = "#e0af68"; g.lineWidth = 1.2;
  g.beginPath(); g.roundRect(.6, .6, w - 1.2, h - 1.2, 13.4); g.fill(); g.stroke();
  if (img) g.drawImage(img, 3, 3, 22, 22);
  if (words) { g.fillStyle = skin("text"); g.fillText(words, 28, h / 2 + .5); }
  const made = {c, w, h};
  makerPictures.set(key, made);
  return made;
}

function drawMakers(ctx, panX, panY, pxPerTile, width, height) {
  if (!el("lkItems").checked || bpState.picked || bpState.item) return;
  const taken = new Map(), was = ctx.globalAlpha;  // taken: squares of 64 pixels, so a badge is compared with its neighbours only
  for (const g of bpState.makers) {
    const share = Math.max(0, Math.min(1, (52 - g.side * pxPerTile) / 16));
    if (!share || Math.max(g.wide, g.high) * pxPerTile < 14) continue;
    const mx = panX + g.x * pxPerTile, my = panY + g.y * pxPerTile;
    if (mx < -40 || my < -20 || mx > width + 40 || my > height + 20) continue;
    const {c, w, h} = makerPicture(g.recipe, g.n), x = mx - w / 2, y = my - h / 2, near = [];
    for (let i = Math.floor(x / 64); i <= Math.floor((x + w) / 64); i++) for (let j = Math.floor(y / 64); j <= Math.floor((y + h) / 64); j++) near.push(`${i},${j}`);
    if (near.some(k => (taken.get(k) || []).some(t => x < t[0] + t[2] && t[0] < x + w && y < t[1] + t[3] && t[1] < y + h))) continue;
    for (const k of near) { if (!taken.has(k)) taken.set(k, []); taken.get(k).push([x, y, w, h]); }
    ctx.globalAlpha = was * share;
    ctx.drawImage(c, x, y, w, h);
  }
  ctx.globalAlpha = was;
}

// ---- what is lit ----
// One belt clicked, or one item chosen in the list: its belts from end to end and the machines that make or use it
let litKept = {key: null, lit: null, a: 0, at: 0};
function litNow() {
  const {v, belts, picked, item} = bpState;
  if (!item && picked && picked.name) return litKept.lit && litKept.key === picked ? litKept.lit : flowOf(picked);
  if (!item) return picked ? {key: picked, nets: [picked], machines: []} : null;
  if (litKept.lit && litKept.key === item && litKept.lit.v === v) return litKept.lit;
  const machines = [];
  for (const e of v.entities) {
    if (!e.recipe) continue;
    const r = recipeOf(e.recipe), gives = r ? r.results.some(x => x.name === item) : madeBy(v, e.recipe).includes(item);
    if (gives || r && r.ingredients.some(x => x.name === item)) machines.push({e, gives});
  }
  return {v, key: item, nets: belts.list.filter(n => n.items.includes(item)), machines};
}

// Where a clicked machine takes from and where it gives to: its inserters, the belts and pipes at their other end, and the
// machines on those that make what it needs or need what it makes. Null when nothing leads to it
function flowOf(me) {
  const {v, belts, entityGrid, pipeMap, pipePartner} = bpState;
  if (isBelt(me) || ["inserter", "pipe", "pole", "beacon", "signpost"].includes(me.role)) return null;
  const IN = skin("d-in"), OUT = skin("ok"), BOTH = skin("text"), edge = new Map(), rings = new Map(), arms = [], pipes = [];
  const mark = (map, key, color) => map.set(key, map.has(key) && map.get(key) !== color ? BOTH : color);
  const moves = v.entities.filter(e => e.role === "inserter").map(e => {
    const [a, b] = inserterEnds(e);
    return {e, from: entityGrid.get(a.join()), to: entityGrid.get(b.join())};
  });
  for (const {e, from, to} of moves) {
    if (from !== me && to !== me) continue;
    const other = from === me ? to : from, color = from === me ? OUT : IN;
    arms.push(e);
    if (other && isBelt(other)) mark(edge, belts.netOf(other), color);
    else if (other && other !== me) mark(rings, other, color);
  }
  const needs = me.recipe ? takenBy(me.recipe) : [], makes = me.recipe ? madeBy(v, me.recipe) : [];
  for (const {from, to} of moves) {
    if (from && from !== me && from.recipe && to && isBelt(to) && [IN, BOTH].includes(edge.get(belts.netOf(to))) && madeBy(v, from.recipe).some(n => needs.includes(n))) mark(rings, from, IN);
    if (to && to !== me && to.recipe && from && isBelt(from) && [OUT, BOTH].includes(edge.get(belts.netOf(from))) && takenBy(to.recipe).some(n => makes.includes(n))) mark(rings, to, OUT);
  }
  // Fluids: along the pipes from every opening of the machine
  const users = new Map();
  if (me.fluids) for (const e of v.entities) for (const f of e.fluids || []) { const k = `${f.x},${f.y}`; if (!users.has(k)) users.set(k, []); users.get(k).push([e, f]); }
  const opens = (p, dx, dy) => p.name !== "pipe-to-ground" || (DIR_VEC[p.direction] || [0, -1]).join() === `${dx},${dy}`;
  for (const f of me.fluids || []) {
    const start = pipeMap.get(`${f.x},${f.y}`), color = f.out ? OUT : IN;
    if (!start) continue;
    const seen = new Set([start]), parts = [];
    for (const p of seen) {
      const join = (q, below) => { if (seen.has(q)) return; seen.add(q); parts.push([p.x + .5, p.y + .5, q.x + .5, q.y + .5, below]); };
      if (pipePartner.has(p)) join(pipePartner.get(p), true);
      for (const [dx, dy] of [[0, -1], [1, 0], [0, 1], [-1, 0]]) {
        const q = pipeMap.get(`${p.x + dx},${p.y + dy}`);
        if (q && opens(p, dx, dy) && opens(q, -dx, -dy) && (q.fluid_name || "") === (p.fluid_name || "")) join(q);
      }
      for (const [e, g] of users.get(`${p.x},${p.y}`) || []) {
        const [dx, dy] = DIR_VEC[g.d] || [0, -1];
        if (g.item !== f.item) continue;
        if (e === me || !!g.out !== !!f.out) parts.push([p.x + .5, p.y + .5, p.x + .5 - dx / 2, p.y + .5 - dy / 2]);
        if (e !== me && !!g.out !== !!f.out) mark(rings, e, color);
      }
    }
    pipes.push({color, parts});
  }
  if (!edge.size && !rings.size && !pipes.length) return null;
  return {v, key: me, nets: [...edge.keys()], edge, pipes, arms, machines: [...rings].map(([e, ring]) => ({e, ring})).concat({e: me, ring: BOTH})};
}

// Fades in and out; `drawPicked` draws it at the share it has now
function drawLit(ctx, minTx, maxTx, minTy, maxTy) {
  const lit = litNow(), now = performance.now(), dt = Math.min(64, now - litKept.at);
  litKept.at = now;
  if (lit) { litKept.lit = lit; litKept.key = lit.key; }
  const goal = lit ? 1 : 0, was = litKept.a;
  if (was === goal && !goal) return;
  litKept.a = calmMotion.matches ? goal : goal > was ? Math.min(1, was + dt / 180) : Math.max(0, was - dt / 180);
  if (litKept.lit && litKept.a > 0 && (!litKept.lit.v || litKept.lit.v === bpState.v) && litKept.lit.nets.every(n => bpState.belts.list.includes(n))) {
    ctx.save();
    ctx.globalAlpha = litKept.a;
    drawPicked(ctx, litKept.lit, minTx, maxTx, minTy, maxTy);
    ctx.restore();
  }
  if (litKept.a !== goal) scheduleCanvasDraw();
}

// ---- the list of items ----
function legendRows() {
  const {v, belts} = bpState, rows = new Map();
  const note = name => rows.get(name) || rows.set(name, {name, color: "", alone: false, way: "mid", rate: null}).get(name);
  for (const net of belts.list) for (const name of net.items) {
    const row = note(name);
    if (!row.alone) { row.color = net.color; row.alone = net.items.length === 1; }
  }
  for (const s of v.stages || []) { const row = note(s.item_name); row.rate = (row.rate || 0) + s.actual_per_sec; }
  for (const name of new Set(bpState.pipeFluid.values())) note(name).color = fluidColor(name);
  for (const [name, rate] of Object.entries(v.raw_inputs_per_sec || {})) Object.assign(note(name), {way: "in", rate});
  const last = (v.stages || []).at(-1);
  const out = new Set([...Object.keys(v.byproducts_per_sec || {}), ...(v.products || []).map(p => p.item), ...(last ? [last.item_name] : [])]);
  for (const name of out) if (rows.has(name)) Object.assign(rows.get(name), {way: "out", rate: (v.byproducts_per_sec || {})[name] ?? rows.get(name).rate});
  // What comes in and leaves says the same amount as the signs at the ends, and the measured one where there is one
  const ends = new Map();
  for (const e of v.entities) {
    const m = e.text && e.icon_name && /^([\d.]+)\s*\/s/.exec(e.text);
    if (m) ends.set(e.icon_name, (ends.get(e.icon_name) || 0) + parseFloat(m[1]));
  }
  for (const row of rows.values()) if (row.way !== "mid" && ends.has(row.name)) row.rate = ends.get(row.name);
  for (const made of v.made ? [v.made, ...(v.made.more || [])] : []) if (rows.has(made.item)) rows.get(made.item).rate = made.rate;
  const order = {in: 0, mid: 1, out: 2};
  // Only what something can be lit for: a fluid that no machine here has a recipe with (the water of a boiler) is left out
  const onMachine = name => v.entities.some(e => e.recipe && (madeBy(v, e.recipe).includes(name) || (recipeOf(e.recipe)?.ingredients || []).some(x => x.name === name)));
  return [...rows.values()].filter(r => r.color || onMachine(r.name)).sort((a, b) => order[a.way] - order[b.way] || itemName(a.name).localeCompare(itemName(b.name)));
}

let legendOf = {v: null, made: null, lang: ""}, pinned = null;
// Called at every picture: the drawing also changes under it (mall, own blueprint). It does nothing until something did
function fillLegend() {
  const v = bpState && bpState.v, made = v && v.made;
  if (legendOf.v === v && legendOf.made === made && legendOf.lang === currentLang) return;
  if (legendOf.v !== v) { pinned = null; if (bpState) bpState.item = null; hideTip(); }
  legendOf = {v, made, lang: currentLang};
  const rows = bpState ? legendRows() : [];
  el("legendList").replaceChildren(...rows.map(r => {
    const b = document.createElement("button");
    b.type = "button"; b.className = "lg-row"; b.dataset.item = r.name;
    b.setAttribute("aria-pressed", String(r.name === pinned));
    const swatch = document.createElement("i");
    if (r.color) swatch.style.background = r.color; else swatch.className = "none";
    const name = document.createElement("span");
    name.textContent = itemName(r.name);
    const way = document.createElement("small");
    way.textContent = `${t(`lg_${r.way}`)}${r.rate ? ` ${perSec(r.rate)}` : ""}`;
    b.append(swatch, makeIcon(r.name), name, way);
    return b;
  }));
  offFor(el("btnLegend"), rows.length ? "" : "why_no_items");
  if (!rows.length) showLegend(false);
}
function lightItem(name) {
  if (!bpState) return;
  bpState.item = name;
  if (name) bpState.picked = null;
  scheduleCanvasDraw();
}
function showLegend(open) {
  el("legend").classList.toggle("open", open);
  el("btnLegend").setAttribute("aria-expanded", String(open));
  // No taller than the drawing above its button: on a phone the drawing is low and would cut the list off
  const above = el("legend").getBoundingClientRect().top - el("legend").closest(".stage").getBoundingClientRect().top;
  el("legendList").style.maxHeight = `min(46vh, 380px, ${Math.max(96, above - 12)}px)`;
  if (open) { fillLegend(); loadGameNames().then(() => { legendOf.lang = ""; fillLegend(); }); return; }
  pinned = null;
  lightItem(null);
}
el("btnLegend").onclick = () => showLegend(!el("legend").classList.contains("open"));
el("legendList").onclick = ev => {
  const row = ev.target.closest(".lg-row");
  if (!row) return;
  pinned = pinned === row.dataset.item ? null : row.dataset.item;
  for (const b of el("legendList").children) b.setAttribute("aria-pressed", String(b.dataset.item === pinned));
  lightItem(pinned);
};
el("legendList").addEventListener("pointerover", ev => {
  const row = ev.target.closest(".lg-row");
  if (row && ev.pointerType === "mouse") lightItem(row.dataset.item);
});
el("legendList").addEventListener("pointerleave", ev => { if (ev.pointerType === "mouse") lightItem(pinned); });
el("legendList").addEventListener("focusin", ev => { const row = ev.target.closest(".lg-row"); if (row) lightItem(row.dataset.item); });
el("legendList").addEventListener("focusout", ev => { if (!el("legendList").contains(ev.relatedTarget)) lightItem(pinned); });

// ---- what the pointer says ----
let tipFor = "";
function hideTip() { el("tooltip").style.display = "none"; tipFor = ""; }
function showTip(clientX, clientY) {
  loadGameNames();  // the names of the game in the reader's language, once
  const r = el("bpCanvas").getBoundingClientRect(), size = BP_CELL * scale;
  const tx = Math.floor((clientX - r.left - panX) / size), ty = Math.floor((clientY - r.top - panY) / size);
  const ent = bpState.entityGrid.get(`${tx},${ty}`), tip = el("tooltip");
  const under = ent ? null : beltAt(tx, ty);
  if (!ent && !under) { hideTip(); return; }
  const key = ent ? `${ent.x},${ent.y}${ent === bpState.picked}` : `u${tx},${ty}`;
  if (tipFor !== key) {
    tip.replaceChildren(...tipLines(ent, under).map(([text, icons, head]) => {
      const line = document.createElement("div");
      line.className = head ? "tip-head" : "tip-line";
      for (const name of icons || []) line.append(makeIcon(name));
      line.append(document.createTextNode(text));
      return line;
    }));
  }
  tip.style.display = "block";
  // Always whole on the screen: left of the pointer or above it where there is no room
  const w = tip.offsetWidth, h = tip.offsetHeight;
  tip.style.left = `${Math.max(4, clientX + 12 + w > innerWidth - 4 ? clientX - w - 12 : clientX + 12)}px`;
  tip.style.top = `${Math.max(4, clientY + 12 + h > innerHeight - 4 ? clientY - h - 12 : clientY + 12)}px`;
  if (tipFor !== key) move(tip, [{opacity: 0, transform: "translateY(4px)"}, {opacity: 1, transform: "none"}], 140);
  tipFor = key;
}

// [words, pictures before them, is it the heading]
function tipLines(ent, under) {
  const {v, belts, entityGrid} = bpState, names = list => list.map(itemName).join(", "), lines = [];
  const onBelt = net => { if (net && net.items.length) lines.push([`${t("tip_on_belt")}: ${names(net.items)}`, net.items]); };
  if (!ent) { lines.push([t("tip_under"), [], true]); onBelt(under); return lines; }
  lines.push([`${entName(ent.name)}${ent.quality && ent.quality !== "normal" ? ` [${listName(ent.quality)}]` : ""}`, [ent.name], true]);
  if (ent.recipe) {
    lines.push([`${t("tip_recipe")}: ${itemName(ent.recipe)}`, [ent.recipe]]);
    const stage = (v.stages || []).find(s => s.recipe_name === ent.recipe);
    if (stage && stage.machine_count) lines.push([fill(t("tip_each"), {rate: perSec(stage.actual_per_sec / stage.machine_count)})]);
    const takes = takenBy(ent.recipe);
    if (takes.length) lines.push([`${t("tip_takes")}: ${names(takes)}`, takes]);
  }
  const mods = Object.entries(ent.modules || {}).map(([m, c]) => `${c}× ${moduleName(m)}`).join(", ");
  if (mods) lines.push([`${t("tip_modules")}: ${mods}`, Object.keys(ent.modules)]);
  if (isBelt(ent)) {
    onBelt(belts.netOf(ent));
    const load = beltLoad(ent), pct = n => `${Math.max(1, Math.round(n * 100))}%`;
    if (load) lines.push([fill(t(load.lane > load.share * 1.1 ? "tip_load_lane" : "tip_load"), {rate: perSec(load.rate), pct: pct(load.share), lane: pct(load.lane)})]);
  }
  const fluid = bpState.pipeFluid.get(ent);
  if (fluid) lines.push([`${t("tip_in_pipe")}: ${itemName(fluid)}`, [fluid]]);
  if (ent.role === "inserter") {
    const [[ax, ay], [bx, by]] = inserterEnds(ent), from = entityGrid.get(`${ax},${ay}`), to = entityGrid.get(`${bx},${by}`);
    let moved = from && from.recipe ? madeBy(v, from.recipe) : from && isBelt(from) ? belts.netOf(from).items : [];
    if (to && to.recipe && !(from && from.recipe)) { const needs = takenBy(to.recipe); moved = moved.length ? moved.filter(n => needs.includes(n)) : needs; }
    if (moved.length) lines.push([`${t("tip_moves")}: ${names(moved)}`, moved]);
  }
  if (ent.icon_name && !isBelt(ent)) { const icons = ent.icon_name.split("|").filter(Boolean); lines.push([`${t("tip_icon")}: ${names(icons)}`, icons]); }
  if (ent === bpState.picked) lines.push([t("tip_flow")]);
  if (ent.text) lines.push([localNums(ent.text.replace(/ planned$/, ""))]);
  if (ent.condition?.tower) lines.push([fill(t("tip_below"), {n: ent.condition.below})]);
  if (ent.condition?.keeps) lines.push([fill(t("tip_keeps"), {n: ent.condition.keeps})]);
  if (ent.role === "wagon" && ent.wagon) {
    lines.push([`${fill(t("ml_wagon_items"), {n: ent.wagon.distinct, m: ent.wagon.max_slots})} · ${fill(t("ml_wagon_slots_used"), {u: ent.wagon.used_slots, m: ent.wagon.max_slots})}`]);
    for (const sl of (ent.wagon.slots || []).slice(0, 8)) lines.push([`${itemName(sl.item)} ×${sl.slots}`, [sl.item]]);
  }
  return lines;
}
