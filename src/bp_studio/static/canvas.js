function svgEl(tag, attrs) {
  const n = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, String(v));
  return n;
}

const DIR_VEC = {0: [0, -1], 4: [1, 0], 8: [0, 1], 12: [-1, 0]};
const DIR_ARROWS = {0: "▲", 4: "▶", 8: "▼", 12: "◀"};

// ---- heat and long machines ----
// Where a machine takes or gives heat: its tiles at the edge and the way out of each. Other machines have none.
// A reactor has three openings on every side, a heating tower one, a heat exchanger one in the middle of its back
function heatOpenings(e) {
  const cx = e.x + e.width / 2, cy = e.y + e.height / 2, out = [];
  const add = (dx, dy, deep, along) => out.push([Math.floor(cx + dx * deep - dy * along), Math.floor(cy + dy * deep + dx * along), dx, dy]);
  const sides = Object.values(DIR_VEC);
  if (e.name === "nuclear-reactor") for (const [dx, dy] of sides) for (const along of [-2, 0, 2]) add(dx, dy, 2, along);
  else if (e.name === "heating-tower") for (const [dx, dy] of sides) add(dx, dy, 1, 0);
  else if (e.name === "heat-exchanger") { const [dx, dy] = DIR_VEC[(e.direction + 8) % 16] || [0, 1]; add(dx, dy, .5, 0); }
  return out;
}

// Where water, steam and coolant go in and out of the machines of a power plant: [forward, to the right, the way out]
// from the middle, for a machine that faces north. Other machines bring their openings from the server.
const POWER_OPENINGS = {
  "boiler": [[-.5, -1, "left"], [-.5, 1, "right"], [.5, 0, "front"]],
  "steam-engine": [[2, 0, "front"], [-2, 0, "back"]],
  "fusion-generator": [[2, -1, "front"], [2, 1, "front"]],
  "fusion-reactor": [[1.5, -2.5, "left"], [-1.5, -2.5, "left"], [1.5, 2.5, "right"], [-1.5, 2.5, "right"]],
};
POWER_OPENINGS["heat-exchanger"] = POWER_OPENINGS.boiler;
POWER_OPENINGS["steam-turbine"] = POWER_OPENINGS["steam-engine"];
function powerOpenings(e) {
  const [fx, fy] = DIR_VEC[e.direction] || [0, -1], ways = {front: [fx, fy], back: [-fx, -fy], right: [-fy, fx], left: [fy, -fx]};
  return (POWER_OPENINGS[e.name] || []).map(([ahead, side, way]) =>
    [Math.floor(e.x + e.width / 2 + fx * ahead - fy * side), Math.floor(e.y + e.height / 2 + fy * ahead + fx * side), ...ways[way]]);
}

// Which sides of a long machine get a mark, so that one sees how it stands although its picture stays square.
// Boilers and heat exchangers let steam out at the front; engines, turbines and fusion generators are the same at both ends
function machineMarks(e) {
  const [dx, dy] = DIR_VEC[e.direction] || [0, -1];
  if (e.name === "boiler" || e.name === "heat-exchanger") return [{dx, dy, out: true}];
  if (e.name === "steam-engine" || e.name === "steam-turbine" || e.name === "fusion-generator") return [{dx, dy}, {dx: -dx, dy: -dy}];
  return [];
}

// The largest square in the middle of a machine, so that its picture is never stretched
function iconBox(rx, ry, rw, rh, pad) {
  const side = Math.max(6, Math.min(rw, rh) - pad * 2);
  return [rx + (rw - side) / 2, ry + (rh - side) / 2, side, side];
}
// A machine that lies on its side has a picture that lies too: a quarter of a turn, as the machine itself was turned.
// The picture of a fusion generator already lies (plasma in at the left, out at the right), so it is turned when it stands
function iconTurn(e) {
  if (e.width === e.height || !machineMarks(e).length) return 0;
  if (e.name === "fusion-generator") return e.direction % 8 ? 0 : e.direction === 8 ? Math.PI / 2 : -Math.PI / 2;
  return e.direction % 8 === 4 ? e.direction * Math.PI / 8 : 0;
}
// ---- end of heat and long machines ----

// 60 FPS GPU-Accelerated HTML5 Canvas Blueprint Renderer (Frustum Culling + LOD + Icon Cache + O(1) Hover)
const BP_CELL = 30;
const iconCache = new Map();
let bpState = null;
let canvasRafId = 0;

let iconsFailed = 0;
function getCachedIcon(name) {
  if (name && name.includes("|")) name = name.split("|").find(Boolean);  // "left|right" lanes of one belt: the item that rides on it
  if (!name || !(catalog && catalog.icons_available)) return null;
  let item = iconCache.get(name);
  if (item === "err") return null;
  if (item instanceof Image) return item.complete && item.naturalWidth > 0 ? item : null;
  if (item === "loading") return null;
  iconCache.set(name, "loading");
  const img = new Image();
  // From the helper on another address: without crossOrigin the picture cannot be saved. "?cors=1" keeps these apart in the
  // browser's memory from the icons of the page itself, kept for a day without leave, which would then fail (1.0.3).
  img.crossOrigin = "anonymous";
  img.onload = () => { iconCache.set(name, img); scheduleCanvasDraw(); };
  img.onerror = () => {  // the drawing comes first: without leave the icon still shows, only "Picture" cannot save it
    if (!img.crossOrigin) {
      iconCache.set(name, "err");
      if (++iconsFailed === 3 && typeof iconsMissing === "function") iconsMissing();  // one bad icon is the game's gap, three are the connection
      return;
    }
    img.removeAttribute("crossorigin"); img.src = API + `/api/icon/${encodeURIComponent(name)}`;
  };
  img.src = API + `/api/icon/${encodeURIComponent(name)}?cors=1`;
  return null;
}

const isBelt = e => e.name.includes("transport-belt") || e.name.includes("underground-belt") || e.name.includes("splitter");
// Colours of the page (`:root` in app.css), read once: the drawing asks for them many times in every picture
const SKIN = {};
const skin = name => SKIN[name] ||= getComputedStyle(document.documentElement).getPropertyValue(`--${name}`).trim();

const BELT_COLORS = ["#9ece6a", "#7aa2f7", "#e0af68", "#f7768e", "#73daca", "#bb9af7", "#ff9e64", "#7dcfff", "#c0caf5", "#d5a6bd"];

// Follow belts the way items move and merge connected ones into networks. Each network is drawn as one ribbon.
function buildBeltNetworks(entities, ugPartner) {
  const at = new Map(), parent = new Map(), feeders = new Map();
  for (const e of entities) {
    if (!isBelt(e)) continue;
    parent.set(e, e);
    for (let x = e.x; x < e.x + e.width; x++) for (let y = e.y; y < e.y + e.height; y++) at.set(`${x},${y}`, e);
  }
  const root = e => { while (parent.get(e) !== e) { parent.set(e, parent.get(parent.get(e))); e = parent.get(e); } return e; };
  const feeds = new Set();  // tiles that pass items on to the tile in front of them
  for (const [k, e] of at) {
    if (ugPartner.has(e)) parent.set(root(e), root(ugPartner.get(e)));
    if (e.io_type === "input" && e.name.includes("underground-belt")) continue;
    const [x, y] = k.split(",").map(Number), [dx, dy] = DIR_VEC[e.direction];
    const nk = `${x + dx},${y + dy}`, o = at.get(nk);
    if (!o || o === e) continue;
    const behind = o.direction === e.direction, headOn = o.direction === (e.direction + 8) % 16;
    const ugOut = o.io_type === "output" && o.name.includes("underground-belt");
    if (o.name.includes("splitter") ? !behind : headOn || (ugOut && behind)) continue;
    feeds.add(k);
    if (!feeders.has(nk)) feeders.set(nk, []);
    feeders.get(nk).push([-dx, -dy]);
    parent.set(root(e), root(o));
  }
  const nets = new Map(), bends = new Map();  // bends: belt -> from where it is fed
  for (const [k, e] of at) {
    const id = root(e);
    if (!nets.has(id)) nets.set(id, {color: BELT_COLORS[nets.size % BELT_COLORS.length], path: new Path2D(), parts: new Set()});
    nets.get(id).parts.add(e);
    const path = nets.get(id).path, [x, y] = k.split(",").map(Number), [dx, dy] = DIR_VEC[e.direction];
    const cx = (x + 0.5) * BP_CELL, cy = (y + 0.5) * BP_CELL, h = BP_CELL / 2;
    const from = feeders.get(k) || [], ug = e.name.includes("underground-belt");
    const behind = from.some(([fx, fy]) => fx === -dx && fy === -dy);
    const reach = feeds.has(k) ? h : h * 0.6;  // a free end stops short, so a gap is visible
    const ex = cx + dx * reach, ey = cy + dy * reach;
    if (from.length === 1 && !behind && !ug && !e.name.includes("splitter")) {
      path.moveTo(cx + from[0][0] * h, cy + from[0][1] * h);
      path.quadraticCurveTo(cx, cy, ex, ey);
      bends.set(e, from[0]);
      continue;
    }
    if (!(ug && e.io_type === "output")) { const b = behind ? h : h * 0.6; path.moveTo(cx - dx * b, cy - dy * b); path.lineTo(cx, cy); }
    if (!(ug && e.io_type === "input")) { path.moveTo(cx, cy); path.lineTo(ex, ey); }
    for (const [fx, fy] of from) if (fx !== -dx || fy !== -dy) { path.moveTo(cx + fx * h, cy + fy * h); path.lineTo(cx, cy); }
  }
  return {list: [...nets.values()], bends, netOf: e => nets.get(root(e)), colorOf: e => nets.get(root(e)).color};
}

function drawSvg(v, autoFit = false) {
  // While the mall shows its result on this canvas, a layout of the production line waits for its return (mall.js)
  if (typeof MALL_STAGE !== "undefined" && MALL_STAGE.on && v !== MALL_STAGE.shown && v.variant_id !== "mall" && v.variant_id !== "own") { MALL_STAGE.pending = [v, autoFit]; return; }
  const cols = v.tile_width, rows = v.tile_height;

  // Precompute spatial hash (O(1) hover), pipe map, fluid machine tiles, underground links, and poles ONCE per variant!
  const entityGrid = new Map();
  const pipeMap = new Map();
  const fluidSides = new Set();  // tile outside a machine and the way to its opening: a pipe joins only there
  const heatPipes = new Set();
  const heatSides = new Set();  // the same as fluidSides, for heat: heat pipes and fluid pipes never join each other
  const poles = [];
  const beacons = [];
  const ugs = [];
  for (const e of v.entities) {
    if (e.role === "pipe" && !IN_PIPES.has(e.name)) pipeMap.set(`${e.x},${e.y}`, e);
    if (e.name === "heat-pipe") heatPipes.add(`${e.x},${e.y}`);  // by name: in a pasted blueprint its role is scenery
    for (const [x, y, dx, dy] of powerOpenings(e)) fluidSides.add(`${x + dx},${y + dy},${-dx},${-dy}`);
    for (const [x, y, dx, dy] of heatOpenings(e)) heatSides.add(`${x + dx},${y + dy},${-dx},${-dy}`);
    if (e.role === "pole") poles.push(e);
    if (e.role === "beacon") beacons.push(e);
    if (e.name.includes("underground-belt") || e.name === "pipe-to-ground") ugs.push(e);
    for (const f of e.fluids || []) { const [dx, dy] = DIR_VEC[f.d] || [0, -1]; fluidSides.add(`${f.x},${f.y},${-dx},${-dy}`); }
    for (const [x, y, d] of e.openings || []) { const [dx, dy] = DIR_VEC[d]; fluidSides.add(`${x + dx},${y + dy},${-dx},${-dy}`); }
    for (let tx = e.x; tx < e.x + e.width; tx++) {
      for (let ty = e.y; ty < e.y + e.height; ty++) {
        entityGrid.set(`${tx},${ty}`, e);
      }
    }
  }
  const ugLinks = [];
  const ugPaired = new Set();
  const ugPartner = new Map();
  for (let i = 0; i < ugs.length; i++) {
    const a = ugs[i];
    if (a.name.includes("underground-belt") && a.io_type !== "input") continue;
    const [dx, dy] = DIR_VEC[a.direction] || [1, 0];
    let best = null, bestD = 99;
    for (let j = 0; j < ugs.length; j++) {
      if (i === j) continue;
      const b = ugs[j];
      if (b.name !== a.name) continue;
      if (a.name.includes("underground-belt")) {
        if (b.io_type !== "output" || b.direction !== a.direction) continue;
        if (dx !== 0 && b.y !== a.y) continue;
        if (dy !== 0 && b.x !== a.x) continue;
        const dist = (b.x - a.x) * dx + (b.y - a.y) * dy;
        if (dist > 0 && dist <= 11 && dist < bestD) { best = b; bestD = dist; }
      } else {
        // pipe-to-ground: direction points to above-ground opening; underground tunnel goes OPPOSITE (-dx, -dy)!
        const oppDir = (a.direction + 8) % 16;
        if (b.direction !== oppDir) continue;
        const tdx = -dx, tdy = -dy;
        if (tdx !== 0 && b.y !== a.y) continue;
        if (tdy !== 0 && b.x !== a.x) continue;
        const dist = (b.x - a.x) * tdx + (b.y - a.y) * tdy;
        if (dist > 0 && dist <= 10 && dist < bestD) { best = b; bestD = dist; }
      }
    }
    if (best) {
      if (a.io_type === "input" && best.io_type === "output") ugPartner.set(a, best);
      const k = i < ugs.indexOf(best) ? `${i}:${ugs.indexOf(best)}` : `${ugs.indexOf(best)}:${i}`;
      if (!ugPaired.has(k)) {
        ugPaired.add(k);
        ugLinks.push([a.x + 0.5, a.y + 0.5, best.x + 0.5, best.y + 0.5, a.name === "pipe-to-ground" ? PIPE_TUNNEL : a, a.name === "pipe-to-ground"]);
      }
    }
  }

  const belts = buildBeltNetworks(v.entities, ugPartner);
  for (const l of ugLinks) if (typeof l[4] !== "string") { l[6] = belts.netOf(l[4]); l[4] = l[6].color; }
  const tunnels = tunnelLines(ugLinks);
  bpState = { v, cols, rows, entityGrid, pipeMap, fluidSides, heatPipes, heatSides, poles, beacons, tunnels, belts };
  worldW = cols * BP_CELL; worldH = rows * BP_CELL;
  if (autoFit) fitViewport(worldW, worldH);
  else scheduleCanvasDraw();
  if (v !== lastDrawn) move(el("bpCanvas"), [{opacity: .25}, {opacity: 1}], 320);
  lastDrawn = v;
}

let lastDrawn = null;
function move(node, frames, ms) {
  if (!calmMotion.matches) node.animate(frames, {duration: ms, easing: "cubic-bezier(.2, .8, .2, 1)"});
}
function scheduleCanvasDraw() {
  if (canvasRafId) return;
  canvasRafId = requestAnimationFrame(() => {
    canvasRafId = 0;
    renderBlueprintCanvas();
  });
}

// Signs on top of machines: from where to where inserters work, fluids and modules
function drawSigns(ctx, v, look, minTx, maxTx, minTy, maxTy) {
  const cell = BP_CELL, k = look.size;
  const disc = (x, y, r, icon, ring) => {
    ctx.fillStyle = skin("d-ink"); ctx.strokeStyle = ring; ctx.lineWidth = 1.8;
    ctx.beginPath(); ctx.arc(x, y, r, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
    const img = getCachedIcon(icon);
    if (img) ctx.drawImage(img, x - r * .78, y - r * .78, r * 1.56, r * 1.56);
  };
  for (const e of v.entities) {
    if (e.x + e.width < minTx - 1 || e.x > maxTx + 1 || e.y + e.height < minTy - 1 || e.y > maxTy + 1) continue;
    const cx = (e.x + e.width / 2) * cell, cy = (e.y + e.height / 2) * cell;
    if (look.inserters && e.role === "inserter") {
      // An inserter points at the place it takes from and drops on the other side
      // Drawn like a belt, only thinner: dark edge, flat body and the same chevron at the end. The arm passes below the inserter
      const [dx, dy] = DIR_VEC[e.direction] || [0, -1], reach = e.name === "long-handed-inserter" ? 2 : 1;
      const far = cell * (reach - .3), tip = cell * (reach - .34), w = 3.4 * Math.sqrt(k), x1 = cx - dx * tip, y1 = cy - dy * tip;
      ctx.lineCap = "round"; ctx.lineJoin = "round";
      for (const [wide, color] of [[w + 4, skin("d-edge")], [w, "#6f8197"]]) {
        ctx.strokeStyle = color; ctx.lineWidth = wide;
        ctx.beginPath(); ctx.moveTo(cx + dx * far, cy + dy * far); ctx.lineTo(x1, y1); ctx.stroke();
      }
      const img = getCachedIcon(e.name), a = 4.6 * Math.sqrt(k);
      if (img) ctx.drawImage(img, cx - cell / 2 + 2, cy - cell / 2 + 2, cell - 4, cell - 4);
      for (const [wide, color] of [[w + 4, skin("d-edge")], [2.4 * Math.sqrt(k), "#c3d2e3"]]) {
        ctx.strokeStyle = color; ctx.lineWidth = wide; ctx.beginPath();
        ctx.moveTo(x1 + dx * a - dy * a, y1 + dy * a + dx * a); ctx.lineTo(x1, y1); ctx.lineTo(x1 + dx * a + dy * a, y1 + dy * a - dx * a); ctx.stroke();
      }
    }
    if (look.fluids && e.fluids) {
      for (const f of e.fluids) {
        const [dx, dy] = DIR_VEC[f.d] || [0, -1];
        // just inside the machine, where the pipe joins it; blue ring = goes in, green ring = comes out
        disc((f.x + .5 - dx * .98) * cell, (f.y + .5 - dy * .98) * cell, 10 * k, f.item, f.out ? skin("ok") : skin("d-in"));
      }
    }
    if (look.modules && e.slots) {
      const names = Object.entries(e.modules || {}).flatMap(([m, c]) => Array(c).fill(m));
      const n = Math.max(e.slots, names.length), size = Math.min((e.width * cell - 8) / n, (look.dots ? 8 : 14) * k);
      const x0 = cx - n * size / 2, y = (e.y + e.height) * cell - size - 4;
      for (let i = 0; i < n; i++) {
        const x = x0 + i * size, img = names[i] && getCachedIcon(names[i]);
        ctx.fillStyle = "rgba(18,16,14,.85)"; ctx.strokeStyle = names[i] ? skin("line") : skin("line-strong"); ctx.lineWidth = 1;
        if (look.dots) {
          const kind = /^(speed|productivity|efficiency|quality)/.exec(names[i] || "");
          if (kind) ctx.fillStyle = {speed: "#6db0ff", productivity: "#ff8f6b", efficiency: "#7fd19b", quality: skin("text")}[kind[1]];
          ctx.beginPath(); ctx.arc(x + size / 2, y + size / 2, size * .38, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
        } else {
          ctx.fillRect(x + .5, y, size - 1, size); ctx.strokeRect(x + .5, y, size - 1, size);
          if (img) ctx.drawImage(img, x + 1, y + .5, size - 2, size - 1);
        }
      }
    }
  }
}

// Tunnels (all cases: docs/wyglad-tuneli.md). Narrower and darker than a belt, the same on both sides: bright next to its
// mouths, dim in the middle, with a thin edge along each side.
const PIPE_TUNNEL = "#8a9bb0";
const tunnelPictures = new Map();
function tunnelPicture(l) {
  const size = Math.round((l.to - l.from) * BP_CELL), half = l.half, key = `${l.color}:${size}:${half}:${l.flat}:${l.way}`;
  if (tunnelPictures.has(key)) return tunnelPictures.get(key);
  if (tunnelPictures.size > 600) tunnelPictures.clear();
  const k = 3, c = document.createElement("canvas"), h = 2 * half;
  c.width = (l.flat ? size : h) * k; c.height = (l.flat ? h : size) * k;
  const g = c.getContext("2d"); g.scale(k, k);
  if (!l.flat) g.transform(0, 1, 1, 0, 0, 0);  // the same drawing with both axes swapped: the lower side becomes the right one
  g.fillStyle = skin("d-edge"); g.fillRect(0, 0, size, h);
  const deep = Math.min(0.5, BP_CELL * 1.2 / size), along = g.createLinearGradient(0, 0, size, 0);
  for (const [at, a] of [[0, "99"], [deep, "4d"], [1 - deep, "4d"], [1, "99"]]) along.addColorStop(at, l.color + a);
  g.fillStyle = along; g.fillRect(0, 0, size, h);
  g.fillStyle = l.color; g.globalAlpha = .55; g.fillRect(0, 0, size, 1.2); g.fillRect(0, h - 1.2, size, 1.2);  // both edges
  if (l.pipe) { g.globalAlpha = .35; g.fillStyle = "#c3d2e3"; g.fillRect(0, half - .7, size, 1.4); }
  else if (l.way) {  // which way things go
    g.globalAlpha = .6; g.strokeStyle = l.color; g.lineWidth = 1.5; g.lineCap = g.lineJoin = "round";
    const n = Math.max(1, Math.round(size / BP_CELL / 2)), w = Math.min(3.2, half * .5);
    for (let i = 0; i < n; i++) {
      const x = size * (i + .5) / n, y = half;
      g.beginPath(); g.moveTo(x - 1.5 * l.way, y - w); g.lineTo(x + 1.5 * l.way, y); g.lineTo(x - 1.5 * l.way, y + w); g.stroke();
    }
  }
  g.globalAlpha = 1;
  tunnelPictures.set(key, c);
  return c;
}
// Only what lies between the two mouths. Tunnels that share a line lie next to each other instead of on top of each other.
function tunnelLines(links) {
  const lines = links.map(([x1, y1, x2, y2, color, pipe, net]) => {
    const flat = y1 === y2, a = flat ? x1 : y1, b = flat ? x2 : y2;
    return {flat, at: flat ? y1 : x1, from: Math.min(a, b) + .5, to: Math.max(a, b) - .5, color, pipe, net, way: pipe ? 0 : Math.sign(b - a), half: pipe ? 4.5 : 7, shift: 0};
  }).filter(l => l.to > l.from);
  const rows = new Map();
  for (const l of lines) { const k = `${l.flat}:${l.at}`; if (!rows.has(k)) rows.set(k, []); rows.get(k).push(l); }
  for (const row of rows.values()) {
    row.sort((p, q) => p.from - q.from);
    for (let i = 0, end; i < row.length;) {
      const group = [row[i]]; end = row[i++].to;
      while (i < row.length && row[i].from < end) { end = Math.max(end, row[i].to); group.push(row[i++]); }
      const lanes = [];
      for (const l of group) { let n = lanes.findIndex(e => e <= l.from); if (n < 0) n = lanes.length; lanes[n] = l.to; l.lane = n; }
      if (lanes.length > 1) for (const l of group) { l.half = Math.min(l.half, 10 / lanes.length); l.shift = (l.lane - (lanes.length - 1) / 2) * 21 / lanes.length; }
    }
  }
  return lines.sort((p, q) => p.flat - q.flat);  // where two cross, the level one is drawn over the other
}
function drawTunnels(ctx, lines, minTx, maxTx, minTy, maxTy) {
  const cell = BP_CELL;
  for (const l of lines) {
    const [a0, a1, b0, b1] = l.flat ? [minTx, maxTx, minTy, maxTy] : [minTy, maxTy, minTx, maxTx];
    if (l.to < a0 || l.from > a1 || l.at < b0 || l.at > b1) continue;
    const long = (l.to - l.from) * cell, side = l.at * cell + l.shift - l.half, w = l.flat ? long : 2 * l.half, h = l.flat ? 2 * l.half : long;
    const x = l.flat ? l.from * cell : side, y = l.flat ? side : l.from * cell;
    if (l.flat) { ctx.fillStyle = "rgba(26,24,22,.8)"; ctx.fillRect(x, y - 1.5, w, h + 3); }  // keeps crossings apart
    ctx.drawImage(tunnelPicture(l), x, y, w, h);
  }
}
// The end of a tunnel: the belt reaches a dark opening, behind it a hood gets narrower and lower down to the tunnel.
// Drawn once for every color, with the tunnel towards -y.
const mouthPictures = new Map();
function drawMouth(to, color, wide, narrow) {
  const box = [-13, -BP_CELL / 2, 26, BP_CELL / 2 + 6], key = `${color}:${wide}`;
  if (mouthPictures.has(key)) { to.drawImage(mouthPictures.get(key), ...box); return; }
  const c = document.createElement("canvas"), ctx = c.getContext("2d"), k = 4;
  c.width = box[2] * k; c.height = box[3] * k;
  ctx.scale(k, k); ctx.translate(-box[0], -box[1]);
  const h = BP_CELL / 2, hood = () => { ctx.beginPath(); ctx.moveTo(-wide, 0); ctx.lineTo(-wide, -3); ctx.lineTo(-narrow, -h); ctx.lineTo(narrow, -h); ctx.lineTo(wide, -3); ctx.lineTo(wide, 0); ctx.closePath(); };
  hood(); ctx.fillStyle = skin("d-ink"); ctx.fill();
  const g = ctx.createLinearGradient(0, 0, 0, -h); g.addColorStop(0, color + "d9"); g.addColorStop(1, color + "66");
  hood(); ctx.fillStyle = g; ctx.fill();
  ctx.fillStyle = skin("d-edge"); ctx.beginPath(); ctx.ellipse(0, 0, wide - 1, 3.6, 0, 0, Math.PI * 2); ctx.fill();
  ctx.strokeStyle = color; ctx.lineWidth = 1.6; ctx.lineCap = "round";
  ctx.beginPath(); ctx.ellipse(0, 0, wide - .5, 3.8, 0, Math.PI, Math.PI * 2); ctx.stroke();
  mouthPictures.set(key, c);
  to.drawImage(c, ...box);
}

// A beacon fades out towards the north, so a tunnel behind it shows through. Drawn once and kept: there can be hundreds.
const beaconPictures = new Map();
function beaconPicture(e) {
  const img = getCachedIcon(e.name);
  const key = `${e.name}:${e.width}x${e.height}:${!!img}`;
  if (beaconPictures.has(key)) return beaconPictures.get(key);
  const k = 3, w = e.width * BP_CELL, h = e.height * BP_CELL;
  const c = document.createElement("canvas"); c.width = w * k; c.height = h * k;
  const g = c.getContext("2d"); g.scale(k, k);
  g.fillStyle = "#291d42"; g.fillRect(1.5, 1.5, w - 3, h - 3);
  g.strokeStyle = "#bb9af7"; g.lineWidth = 1.5; g.strokeRect(1.5, 1.5, w - 3, h - 3);
  if (img) g.drawImage(img, 4, 4, w - 8, h - 8);
  const fade = g.createLinearGradient(0, 0, 0, h);
  fade.addColorStop(0, "rgba(0,0,0,.22)"); fade.addColorStop(0.45, "#000");
  g.globalCompositeOperation = "destination-in"; g.fillStyle = fade; g.fillRect(0, 0, w, h);
  beaconPictures.set(key, c);
  return c;
}

// Dots on every tile of the whole canvas, brighter every fifth: where things are while moving and zooming, also before a search
function drawDots(ctx, w, h, pxPerTile, ox, oy) {
  const step = pxPerTile < 7 ? 5 : 1, gap = pxPerTile * step;
  if (gap < 6) return;
  const x0 = Math.floor(-ox / gap), y0 = Math.floor(-oy / gap);
  for (let i = x0; i * gap + ox <= w; i++) {
    for (let j = y0; j * gap + oy <= h; j++) {
      const major = (i * step) % 5 === 0 && (j * step) % 5 === 0;
      ctx.fillStyle = major ? skin("d-dot-far") : skin("d-dot");  // a quiet background, not a pattern
      const d = major ? 2 : 1.3;
      ctx.fillRect(Math.round(i * gap + ox) - d / 2, Math.round(j * gap + oy) - d / 2, d, d);
    }
  }
}

function renderBlueprintCanvas() {
  const cvs = el("bpCanvas");
  if (!cvs) return;
  const r = cvs.getBoundingClientRect();
  if (r.width < 10 || r.height < 10) return;
  const dpr = Math.min(2, window.devicePixelRatio || 1);
  const pw = Math.round(r.width * dpr), ph = Math.round(r.height * dpr);
  if (cvs.width !== pw || cvs.height !== ph) { cvs.width = pw; cvs.height = ph; }

  const ctx = cvs.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.fillStyle = skin("d-ground");
  ctx.fillRect(0, 0, r.width, r.height);
  if (!bpState) { drawDots(ctx, r.width, r.height, BP_CELL, r.width / 2 % BP_CELL, r.height / 2 % BP_CELL); return; }

  const { v, cols, rows } = bpState;
  const cell = BP_CELL;
  const pxPerTile = cell * scale;
  // The blueprint stands on a slightly lighter sheet with a thin edge; the same dots run over it and around it
  ctx.fillStyle = skin("d-floor");
  ctx.fillRect(panX, panY, cols * pxPerTile, rows * pxPerTile);
  ctx.strokeStyle = skin("d-line"); ctx.lineWidth = 1;
  ctx.strokeRect(Math.round(panX) - .5, Math.round(panY) - .5, Math.round(cols * pxPerTile) + 1, Math.round(rows * pxPerTile) + 1);
  drawDots(ctx, r.width, r.height, pxPerTile, panX, panY);

  // Viewport frustum in tile coordinates (ONLY draw what is actually on screen!)
  const minTx = Math.max(0, Math.floor(-panX / pxPerTile) - 2);
  const maxTx = Math.min(cols, Math.ceil((r.width - panX) / pxPerTile) + 2);
  const minTy = Math.max(0, Math.floor(-panY / pxPerTile) - 2);
  const maxTy = Math.min(rows, Math.ceil((r.height - panY) / pxPerTile) + 2);

  ctx.save();
  ctx.translate(panX, panY);
  ctx.scale(scale, scale);

  // 2. The blueprint: from far away a small picture of it, made once, so that nothing disappears and nothing has to be drawn anew
  const far = pxPerTile < FAR_PX && farPicture(dpr, pxPerTile * cols * dpr);
  if (far) {
    ctx.imageSmoothingQuality = "high";
    ctx.drawImage(far, 0, 0, cols * cell, rows * cell);
  } else drawWorld(ctx, scale, minTx, maxTx, minTy, maxTy);
  if (bpState.picked) drawPicked(ctx, minTx, maxTx, minTy, maxTy);
  if (bpState.found && typeof drawFound === "function") drawFound(ctx);
  ctx.restore();

  drawPorts(ctx, panX, panY, pxPerTile, r.width, r.height);
}

// Amounts next to the panels, always readable: their size does not follow the zoom. Blue arrow = comes in, green OUT = leaves.
// Every badge shows the picture of its item. Badges of one item that would touch become one with the sum, and nothing is ever left out.
const BADGE_H = 20, BADGE_GAP = 2, PORT_FONT = '600 12px "Segoe UI", system-ui, sans-serif';
let portsKept = {v: null, px: -1, cols: -1, lang: "", list: []};
const portFade = new Map();  // badge key -> {a, b}: how visible it is, and the badge itself while it fades out
let portsClock = 0;
// One-dimensional spreading: badges keep their wish, but never touch; a crowd moves as a block around the middle of its wishes
function spread(items) {
  const order = items.map((x, i) => i).sort((p, q) => items[p].c - items[q].c || p - q), blocks = [];
  // Where a block would start if its members stood where they wish, on average
  const place = bl => {
    let off = 0, sum = 0;
    for (const i of bl.ids) { sum += items[i].c - items[i].size / 2 - off; off += items[i].size + BADGE_GAP; }
    bl.start = sum / bl.ids.length; bl.end = bl.start + off - BADGE_GAP;
  };
  for (const i of order) {
    let cur = {ids: [i]};
    place(cur);
    while (blocks.length && blocks.at(-1).end + BADGE_GAP > cur.start) {
      cur = {ids: [...blocks.pop().ids, ...cur.ids]};
      place(cur);
    }
    blocks.push(cur);
  }
  const out = new Array(items.length);
  for (const bl of blocks) {
    let at = bl.start;
    for (const i of bl.ids) { out[i] = at + items[i].size / 2; at += items[i].size + BADGE_GAP; }
  }
  return out;
}
// ---- what leaves ----
// Does it leave here? The plan says it: a block that feeds itself sends its product out on the left, and a row can take
// something in on the right. Only where the plan does not know the thing, or has it both ways, the side tells
function leavesHere(v, item, left) {
  const names = item.split("|").filter(Boolean), comes = names.length > 0 && names.every(n => n in (v.raw_inputs_per_sec || {}));
  const last = (v.stages || []).at(-1), goes = names.some(n => n in (v.byproducts_per_sec || {}) || last && n === last.item_name);
  return comes === goes ? !left : goes;
}
// ---- end of what leaves ----
const IN_PIPES = new Set(["storage-tank", "pump"]);  // things among the pipes with a picture of their own
function portBadges(ctx, v, cols, px) {
  ctx.font = PORT_FONT;
  const narrow = el("bpCanvas").clientWidth < NARROW_PX;
  // The pipes of a mall say only the name of their fluid: on a phone its picture is enough, or the names cover the drawing
  const nameOnly = r => narrow && r.e.icon_type === "fluid" && r.rate === null && !/\d/.test(r.text);
  const lines = (n, fluid) => `${n} ${plural(n, fluid ? "pipe_forms" : "belt_forms")}`;
  const groups = new Map();
  for (const e of v.entities) {
    if (!e.text) continue;
    const left = e.x < cols / 2, top = e.y === 0 && e.x > 0 && left && e.role === "signpost", side = top ? "top" : left ? "left" : "right";
    const item = e.icon_name || e.name, m = /^([\d.]+)\s*\/s/.exec(e.text);
    const out = leavesHere(v, item, left);
    const row = {e, out, at: top ? (e.x + 1) * px : (e.y + 0.5) * px, rate: m ? parseFloat(m[1]) : null, text: e.text.replace(/ planned$/, "")};  // the card says that it is calculated
    const key = `${side}|${item}|${out}`;
    if (!groups.has(key)) groups.set(key, {side, item, out, rows: []});
    groups.get(key).rows.push(row);
  }
  // What leaves as the product: the measured amount, shared out over its exits as the plan shares it
  const exits = [...groups.values()].filter(g => v.made && g.item === v.made.item).flatMap(g => g.rows).filter(r => r.out && r.rate !== null);
  const planned = exits.reduce((n, r) => n + r.rate, 0);
  if (planned > 0) for (const r of exits) {
    r.rate *= v.made.rate / planned;
    r.text = `${r.rate ? fmtNum(r.rate, r.rate >= 1 ? 1 : 1 - Math.floor(Math.log10(r.rate))) : "0"}/s`;
  }
  const badges = [];
  for (const g of groups.values()) g.rows.sort((p, q) => p.at - q.at);
  const clustersOf = (g, near) => {
    const clusters = [];
    for (const r of g.rows) {
      const last = clusters.at(-1);
      if (last && r.rate !== null && last.at(-1).rate !== null && r.at - last.at(-1).at < near) last.push(r); else clusters.push([r]);
    }
    return clusters;
  };
  // Where the entries of different things lie close together, those of the same thing are added up from further apart,
  // until all badges of a side fit next to the blueprint
  const reach = {};
  for (const side of ["left", "right", "top"]) {
    const mine = [...groups.values()].filter(g => g.side === side), room = Math.max(120, (side === "top" ? cols : bpState.rows) * px * .8);
    let near = side === "top" ? 110 : BADGE_H + BADGE_GAP + 1;
    const need = () => mine.reduce((n, g) => n + clustersOf(g, near).length, 0) * (side === "top" ? 110 : BADGE_H + BADGE_GAP);
    while (need() > room && near < 1e5) near *= 1.5;
    reach[side] = near;
  }
  reach.left = reach.right = Math.max(reach.left, reach.right);  // inputs and exits are added up at the same zoom
  for (const g of groups.values()) {
    for (const rows of clustersOf(g, reach[g.side])) {
      const sum = rows.reduce((s, r) => s + (r.rate || 0), 0);
      // An entry that carries a different thing on each lane (the bus of a mall) shows both pictures and no words
      const icons = rows.length === 1 && rows[0].e.icons ? rows[0].e.icons : null;
      // "iron-plate|copper-plate": one belt with a thing of its own on each lane, both have to be brought
      const pair = !icons && g.item.includes("|") ? [...new Set(g.item.split("|").filter(Boolean))] : null;
      const text = icons || rows.every(nameOnly) ? "" : rows.length > 1 ? `${fmtNum(sum, 1)}/s${narrow ? "" : `, ${lines(rows.length, rows[0].e.icon_type === "fluid")}`}` : narrow ? rows[0].text.split(" = ")[0] : rows[0].text;
      const sign = g.out ? 34 : 20, wide = icons ? sign + 6 + 20 * icons.length : ctx.measureText(text).width + sign + (narrow ? 6 : 14) + 18 + (pair ? 20 * (pair.length - 1) : 0);
      badges.push({
        short: g.out && g.item === v.made?.item ? v.made.short : "",
        side: g.side, out: g.out, item: g.item, icons: icons || pair, rows, text, sign, wide, waste: g.out && g.item in (v.byproducts_per_sec || {}),
        c: (rows[0].at + rows.at(-1).at) / 2, x: g.side === "left" && rows[0].e.x === 1 ? 0 : rows[0].e.x, key: `${g.side}|${g.item}|${rows.map(r => `${r.e.x},${r.e.y}`).join(";")}`,
      });
    }
  }
  for (const side of ["left", "right", "top"]) {
    const mine = badges.filter(b => b.side === side);
    const at = spread(mine.map(b => ({c: b.c, size: side === "top" ? b.wide : BADGE_H})));
    mine.forEach((b, i) => { b.p = at[i]; });
  }
  return badges;
}
function drawPorts(ctx, panX, panY, pxPerTile, width, height, still = false) {
  if (!el("lkAmounts").checked) return;
  const { v, cols } = bpState, box = (x, y, w, h, r) => { ctx.beginPath(); ctx.roundRect(x, y, w, h, r); };
  if (portsKept.v !== v || portsKept.made !== v.made?.rate || portsKept.px !== pxPerTile || portsKept.cols !== cols || portsKept.lang !== currentLang) {
    if (portsKept.v !== v) portFade.clear();
    portsKept = {v, made: v.made?.rate, px: pxPerTile, cols, lang: currentLang, list: portBadges(ctx, v, cols, pxPerTile)};
  }
  const now = performance.now(), dt = Math.min(64, now - portsClock);
  portsClock = now;
  const seen = new Set(portsKept.list.map(b => b.key));
  for (const b of portsKept.list) if (!portFade.has(b.key)) portFade.set(b.key, {a: still || calmMotion.matches || portFade.size === 0 ? 1 : 0, b});
  let busy = false;
  const shown = [];
  for (const [key, f] of portFade) {
    const goal = seen.has(key) ? 1 : 0;
    f.a = still ? goal : Math.abs(goal - f.a) < .02 ? goal : f.a + Math.sign(goal - f.a) * Math.min(Math.abs(goal - f.a), dt / 140);
    if (f.a !== goal) busy = true;
    if (goal) f.b = portsKept.list.find(b => b.key === key);
    if (f.a <= 0 && !goal) { portFade.delete(key); continue; }
    shown.push(f);
  }
  // Sums stand at the middle of their entries. When only a part of those is on screen, they come along
  const along = {};
  for (const side of ["left", "right"]) {
    const sums = portsKept.list.filter(b => b.side === side && b.rows.length > 1);
    if (!sums.length) { along[side] = 0; continue; }
    const top = panY + Math.min(...sums.map(b => b.p)) - 24, low = panY + Math.max(...sums.map(b => b.p)) + 24;
    const first = Math.min(...sums.map(b => b.rows[0].at - b.c)), last = Math.max(...sums.map(b => b.rows.at(-1).at - b.c));
    const want = top < 0 ? -top : low > height ? height - low : 0;
    along[side] = Math.max(first, Math.min(last, want));
  }
  ctx.textBaseline = "middle"; ctx.textAlign = "left";
  for (const {a, b} of shown) {
    const color = b.out ? b.short === "none" ? skin("danger") : b.short || b.waste ? skin("warn") : "#7fd19b" : "#6db0ff";
    let x, y;
    if (b.side === "top") { x = panX + b.p - b.wide / 2; y = panY - 26; if (x + b.wide < 0 || x > width || y < -20) continue; }
    else {
      y = panY + b.p - BADGE_H / 2 + (b.rows.length > 1 ? along[b.side] : 0);
      x = panX + (b.x + (b.side === "left" ? 0 : 1)) * pxPerTile + (b.side === "left" ? -b.wide - 4 : 4);
      if (y < -20 || y > height + 20) continue;
      if (width < NARROW_PX) x = Math.max(1, Math.min(width - b.wide - 1, x));  // over the edge of the layout rather than off the screen
    }
    ctx.globalAlpha = a;
    if (b.side !== "top" && b.rows.at(-1).at - b.rows[0].at < 120) {  // a badge that stands away from its entries is joined to them by thin lines
      const edge = b.side === "left" ? x + b.wide : x, entry = panX + (b.x + (b.side === "left" ? 0 : 1)) * pxPerTile;
      ctx.strokeStyle = color; ctx.lineWidth = 1; ctx.globalAlpha = a * .45;
      for (const r of b.rows) {
        const ey = panY + r.at;
        if (Math.abs(ey - (y + BADGE_H / 2)) < 6) continue;
        ctx.beginPath(); ctx.moveTo(edge, y + BADGE_H / 2); ctx.lineTo(entry, ey); ctx.stroke();
      }
      ctx.globalAlpha = a;
    }
    ctx.fillStyle = skin("panel"); box(x, y, b.wide, BADGE_H, 4); ctx.fill();
    ctx.globalAlpha = a * .22; ctx.fillStyle = color; box(x, y, b.sign, BADGE_H, [4, 0, 0, 4]); ctx.fill(); ctx.globalAlpha = a;
    ctx.strokeStyle = color; ctx.lineWidth = 1; ctx.globalAlpha = a * .55; box(x + .5, y + .5, b.wide - 1, BADGE_H - 1, 4); ctx.stroke(); ctx.globalAlpha = a;
    ctx.fillStyle = color; ctx.font = PORT_FONT;
    if (b.out) { ctx.font = '700 10px "Segoe UI", system-ui, sans-serif'; ctx.fillText("OUT", x + 7, y + 10.5); ctx.font = PORT_FONT; }
    else {
      ctx.strokeStyle = color; ctx.lineWidth = 1.8; ctx.lineCap = ctx.lineJoin = "round";
      ctx.beginPath(); ctx.moveTo(x + 5, y + 10); ctx.lineTo(x + 14, y + 10); ctx.moveTo(x + 10.5, y + 6.5); ctx.lineTo(x + 14, y + 10); ctx.lineTo(x + 10.5, y + 13.5); ctx.stroke();
    }
    (b.icons || [b.item]).forEach((item, k) => {
      const icon = getCachedIcon(item), ix = x + b.sign + (width < NARROW_PX ? 1 : 2) + k * 20;
      ctx.globalAlpha = a * .16; ctx.fillStyle = skin("text"); box(ix, y + 1.5, 18, BADGE_H - 3, 3); ctx.fill(); ctx.globalAlpha = a;  // coal is as dark as the page
      if (icon) ctx.drawImage(icon, ix + 1, y + 2, 16, 16);
    });
    if (b.text) { ctx.fillStyle = b.out ? color : skin("text"); ctx.fillText(b.text, x + b.sign + (width < NARROW_PX ? 3 : 7) + 18 + 20 * ((b.icons || [1]).length - 1), y + 10.5); }
  }
  ctx.globalAlpha = 1;
  if (busy) scheduleCanvasDraw();
}

// Below this many pixels per tile the reader cannot see details any more
const FAR_PX = 10;
let farKept = {key: "", icons: -1, made: 0, levels: []};
function farPicture(dpr, width) {
  const { v, cols, rows } = bpState, loaded = [...iconCache.values()].filter(x => x instanceof Image).length;
  const key = LOOK.map(id => el(id).type === "checkbox" ? el(id).checked : el(id).value).join();
  const same = farKept.v === v && farKept.key === key, now = performance.now();
  if (same && farKept.icons !== loaded && now - farKept.made < 500) setTimeout(scheduleCanvasDraw, 500);  // icons arrive one by one
  else if (!same || farKept.icons !== loaded) {
    const px = Math.min(FAR_PX * dpr, 6000 / Math.max(cols, rows)), c = document.createElement("canvas"), ctx = c.getContext("2d");
    c.width = Math.ceil(cols * px); c.height = Math.ceil(rows * px);
    ctx.scale(c.width / (cols * BP_CELL), c.height / (rows * BP_CELL));
    ctx.imageSmoothingQuality = "high";
    drawWorld(ctx, FAR_PX / BP_CELL, 0, cols, 0, rows);
    // Halves of halves: a picture made much smaller in one step would flicker
    const levels = [c];
    while (levels.at(-1).width > 300) {
      const from = levels.at(-1), half = document.createElement("canvas");
      half.width = Math.ceil(from.width / 2); half.height = Math.ceil(from.height / 2);
      const to = half.getContext("2d"); to.imageSmoothingQuality = "high"; to.drawImage(from, 0, 0, half.width, half.height);
      levels.push(half);
    }
    farKept = {v, key, icons: loaded, made: now, levels};
  }
  return farKept.levels.findLast(c => c.width >= width) || farKept.levels[0];
}

// What lies on the ribbon of a belt: its arrow, the plate of a splitter or the mouth of a tunnel
function drawBeltTop(ctx, e, belts, col, arrows) {
  const cell = BP_CELL, cx = (e.x + e.width / 2) * cell, cy = (e.y + e.height / 2) * cell;
  const splitter = e.name.includes("splitter"), tunnel = e.name.includes("underground-belt");
  ctx.save();
  const bend = belts.bends.get(e);
  if (bend) {  // on the middle of the curve, along it
    const [dx, dy] = DIR_VEC[e.direction];
    ctx.translate(cx + (bend[0] + dx) * cell / 8, cy + (bend[1] + dy) * cell / 8);
    ctx.rotate(Math.atan2(dy - bend[1], dx - bend[0]) + Math.PI / 2);
    ctx.scale(.85, .85);
  } else {
    ctx.translate(cx, cy);
    ctx.rotate(e.direction * Math.PI / 8);
  }
  ctx.strokeStyle = col; ctx.fillStyle = skin("d-ink"); ctx.lineWidth = 2.2; ctx.lineCap = "round"; ctx.lineJoin = "round";
  if (splitter) {
    const w = Math.max(e.width * cell, e.height * cell) - 6;
    ctx.fillRect(-w / 2, -6, w, 12); ctx.strokeRect(-w / 2, -6, w, 12);
  } else if (tunnel) {
    if (e.io_type !== "input") ctx.rotate(Math.PI);
    drawMouth(ctx, col, 11, 7);
  }
  if (!tunnel && arrows) {
    ctx.beginPath(); ctx.moveTo(-4.5, 3); ctx.lineTo(0, -2.5); ctx.lineTo(4.5, 3); ctx.stroke();
  }
  ctx.restore();
}

// The belt the reader has clicked, bright from its first tile to the last one, while everything else steps back
function drawPicked(ctx, minTx, maxTx, minTy, maxTy) {
  const { picked, tunnels, belts } = bpState, cell = BP_CELL, thin = px => Math.max(px, px / 6 / scale);
  ctx.fillStyle = "rgba(18,16,14,.78)";
  ctx.fillRect(minTx * cell, minTy * cell, (maxTx - minTx) * cell, (maxTy - minTy) * cell);
  // Alone in the light, so back in the middle of its mouths: the room made for a neighbour in the same row is not needed
  const below = tunnels.filter(l => l.net === picked).map(l => ({...l, shift: 0, half: l.pipe ? 4.5 : 7}));
  ctx.fillStyle = picked.color;
  for (const l of below) {  // a light edge shows that the tunnel belongs to it
    const a = l.from * cell, long = (l.to - l.from) * cell, side = l.at * cell + l.shift, h = thin(l.half * 2 + 3);
    if (l.flat) ctx.fillRect(a, side - h / 2, long, h); else ctx.fillRect(side - h / 2, a, h, long);
  }
  drawTunnels(ctx, below, minTx, maxTx, minTy, maxTy);
  ctx.lineCap = "butt"; ctx.lineJoin = "round";
  for (const [width, color] of [[27, skin("text")], [23, skin("d-ink")], [20, picked.color]]) { ctx.lineWidth = thin(width); ctx.strokeStyle = color; ctx.stroke(picked.path); }
  if (cell * scale < FAR_PX) return;
  for (const e of picked.parts) {
    if (e.x + e.width < minTx || e.x > maxTx || e.y + e.height < minTy || e.y > maxTy) continue;
    drawBeltTop(ctx, e, belts, e.name.includes("transport-belt") ? skin("d-ink") : skin("text"), true);
  }
}
function beltAt(tx, ty) {
  const e = bpState.entityGrid.get(`${tx},${ty}`);
  if (e && isBelt(e)) return bpState.belts.netOf(e);
  if (e) return null;  // something else stands there
  const under = bpState.tunnels.find(l => l.net && Math.floor(l.at) === (l.flat ? ty : tx) && (l.flat ? tx : ty) + .5 > l.from && (l.flat ? tx : ty) + .5 < l.to);
  return under ? under.net : null;
}

// Grey steel carries fluids, copper carries heat
const PIPE_COLORS = {casing: "#2b3440", body: "#8a9bb0", shine: "#c3d2e3", window: "#60a5fa", joint: "#4b5b6e"};
const HEAT_COLORS = {casing: "#3d1c10", body: "#c4572b", shine: "#f59f5b", window: "#ffd08a", joint: "#8a3418"};

// One tile of a pipe: from its middle to every side in `dirs` where it joins something
function drawPipe(ctx, cx, cy, dirs, colors) {
  const half = BP_CELL / 2;
  const arms = (width, color, cap) => {
    ctx.strokeStyle = color; ctx.lineWidth = width; ctx.lineCap = cap;
    for (const [nx, ny] of dirs) {
      ctx.beginPath(); ctx.moveTo(cx, cy); ctx.lineTo(cx + nx * half, cy + ny * half); ctx.stroke();
    }
  };
  const dot = (r, color) => { ctx.fillStyle = color; ctx.beginPath(); ctx.arc(cx, cy, r, 0, Math.PI * 2); ctx.fill(); };
  arms(12, colors.casing, "round");  // outer dark casing
  dot(6.5, colors.casing);
  arms(8.5, colors.body, "butt");
  dot(4.8, colors.body);
  arms(2.4, colors.shine, "butt");  // highlight along the pipe
  // Window in the middle of a straight pipe, a joint ring on elbows, junctions and ends
  const straight = dirs.length === 2 && dirs[0][0] + dirs[1][0] === 0 && dirs[0][1] + dirs[1][1] === 0;
  dot(straight ? 2.2 : 3.2, straight ? colors.window : colors.joint);
}

// Marks at the sides of a long machine: a short neck of pipe, or an arrow head where the steam goes out
function drawMarks(ctx, e, cx, cy) {
  for (const m of machineMarks(e)) {
    const reach = (m.dx ? e.width : e.height) * BP_CELL / 2 - 2;
    ctx.save();
    ctx.translate(cx + m.dx * reach, cy + m.dy * reach); ctx.rotate(Math.atan2(m.dy, m.dx) + Math.PI / 2);  // from here on "up" is outwards
    ctx.beginPath();
    if (m.out) { ctx.moveTo(-8, 8); ctx.lineTo(0, 0); ctx.lineTo(8, 8); ctx.closePath(); }
    else ctx.roundRect(-11, 0, 22, 6, 2);
    ctx.fillStyle = PIPE_COLORS.shine; ctx.strokeStyle = PIPE_COLORS.casing; ctx.lineWidth = 2; ctx.lineJoin = "round";
    ctx.stroke(); ctx.fill();
    ctx.restore();
  }
}

// Everything that stands on the ground or runs below it, in units of BP_CELL per tile
function drawWorld(ctx, scale, minTx, maxTx, minTy, maxTy) {
  const { v, pipeMap, fluidSides, heatPipes, heatSides, poles, beacons, tunnels, belts } = bpState;
  const cell = BP_CELL, pxPerTile = cell * scale;
  // Beacon & Power Overlays (frustum-culled)
  if (el("ovBeacon").checked) {
    ctx.fillStyle = "rgba(187,154,247,0.06)";
    ctx.strokeStyle = "rgba(187,154,247,0.28)";
    ctx.lineWidth = 1;
    ctx.setLineDash([4, 4]);
    for (const b of beacons) {
      if (b.x + 6 < minTx || b.x - 3 > maxTx || b.y + 6 < minTy || b.y - 3 > maxTy) continue;
      ctx.fillRect((b.x - 3) * cell, (b.y - 3) * cell, 9 * cell, 9 * cell);
      ctx.strokeRect((b.x - 3) * cell, (b.y - 3) * cell, 9 * cell, 9 * cell);
    }
    ctx.setLineDash([]);
  }
  if (el("ovPower").checked) {
    ctx.fillStyle = "rgba(122,162,247,0.08)";
    ctx.strokeStyle = "rgba(122,162,247,0.32)";
    ctx.lineWidth = 1;
    for (const p of poles) {
      const ps = (v.pole_specs && v.pole_specs[p.name]) || {supply: 7, reach: 9};
      const m = Math.floor((ps.supply - p.width) / 2);
      if (p.x - m + ps.supply < minTx || p.x - m > maxTx || p.y - m + ps.supply < minTy || p.y - m > maxTy) continue;
      ctx.fillRect((p.x - m) * cell, (p.y - m) * cell, ps.supply * cell, ps.supply * cell);
      ctx.strokeRect((p.x - m) * cell, (p.y - m) * cell, ps.supply * cell, ps.supply * cell);
    }
  }

  // 3. Tunnels: what runs under the ground stays visible
  drawTunnels(ctx, tunnels, minTx, maxTx, minTy, maxTy);

  const look = {arrows: el("lkArrows").checked, inserters: el("lkInserters").checked, fluids: el("lkFluids").checked, modules: el("lkModules").checked, dots: el("lkStyle").value === "dots", size: Number(el("lkSize").value)};
  // 4. Entities (only those on the screen)

  // Belts: dark edge first, then the body, so connected tiles merge into one ribbon without seams
  ctx.lineCap = "butt"; ctx.lineJoin = "round";
  for (const [width, color] of [[24, skin("d-edge")], [20, skin("d-belt")], [20, null]]) {
    ctx.lineWidth = width;
    ctx.globalAlpha = color ? 1 : 0.42;
    for (const n of belts.list) { ctx.strokeStyle = color || n.color; ctx.stroke(n.path); }
  }
  ctx.globalAlpha = 1;

  for (const e of v.entities) {
    if (e.x + e.width < minTx || e.x > maxTx || e.y + e.height < minTy || e.y > maxTy) continue;
    const rx = e.x * cell, ry = e.y * cell, rw = e.width * cell, rh = e.height * cell;
    const cx = rx + rw / 2, cy = ry + rh / 2;

    if (e.role === "in_belt" || e.role === "out_belt") {
      // The ribbon is already drawn; add direction arrows, splitter plates and tunnel mouths
      drawBeltTop(ctx, e, belts, belts.colorOf(e), look.arrows);
    } else if (e.role === "pipe" && !IN_PIPES.has(e.name)) {
      // Context-aware Factorio pipe & directional pipe-to-ground rendering!
      const isUgPipe = e.name === "pipe-to-ground";
      const half = cell / 2;
      if (isUgPipe) {
        // Direction points TOWARD above-ground open pipe side; opposite is underground tunnel!
        const [odx, ody] = DIR_VEC[e.direction] || [0, -1];
        // Draw above-ground metallic pipe arm
        ctx.strokeStyle = "#2b3440"; ctx.lineWidth = 12; ctx.lineCap = "butt";
        ctx.beginPath(); ctx.moveTo(cx, cy); ctx.lineTo(cx + odx * half, cy + ody * half); ctx.stroke();
        ctx.strokeStyle = "#8a9bb0"; ctx.lineWidth = 8.5;
        ctx.beginPath(); ctx.moveTo(cx, cy); ctx.lineTo(cx + odx * half, cy + ody * half); ctx.stroke();
        ctx.strokeStyle = "#c3d2e3"; ctx.lineWidth = 2.6;
        ctx.beginPath(); ctx.moveTo(cx, cy); ctx.lineTo(cx + odx * half, cy + ody * half); ctx.stroke();
        // Metallic flange at open edge
        ctx.strokeStyle = "#485668"; ctx.lineWidth = 2.4;
        ctx.beginPath();
        ctx.moveTo(cx + odx * (half - 2) - ody * 5.5, cy + ody * (half - 2) + odx * 5.5);
        ctx.lineTo(cx + odx * (half - 2) + ody * 5.5, cy + ody * (half - 2) - odx * 5.5);
        ctx.stroke();
        ctx.save(); ctx.translate(cx, cy); ctx.rotate((e.direction + 8) * Math.PI / 8);
        drawMouth(ctx, PIPE_TUNNEL, 7.5, 4.5);
        ctx.restore();
      } else {
        // Regular pipe: connect ONLY to adjacent pipes, matching pipe-to-ground openings, or fluid machines!
        const dirs = [];
        for (const [nx, ny] of [[0,-1],[1,0],[0,1],[-1,0]]) {
          const nk = `${e.x + nx},${e.y + ny}`;
          const nb = pipeMap.get(nk);
          let conn = false;
          if (nb) {
            if (nb.name === "pipe") conn = true;
            else if (nb.name === "pipe-to-ground") {
              const [nddx, nddy] = DIR_VEC[nb.direction] || [0, -1];
              if (nb.x + nddx === e.x && nb.y + nddy === e.y) conn = true;
            }
          } else if (fluidSides.has(`${e.x},${e.y},${nx},${ny}`)) {
            conn = true;
          }
          if (conn) dirs.push([nx, ny]);
        }
        drawPipe(ctx, cx, cy, dirs, PIPE_COLORS);
      }
    } else if (e.name === "heat-pipe") {
      const dirs = [[0,-1],[1,0],[0,1],[-1,0]].filter(([nx, ny]) => heatPipes.has(`${e.x + nx},${e.y + ny}`) || heatSides.has(`${e.x},${e.y},${nx},${ny}`));
      drawPipe(ctx, cx, cy, dirs, HEAT_COLORS);
    } else if (e.role === "inserter") {
      const img = getCachedIcon(e.name);
      if (img) ctx.drawImage(img, rx + 2, ry + 2, rw - 4, rh - 4);
      else {
        ctx.fillStyle = "#e0af68";
        ctx.fillRect(rx + 5, ry + 5, rw - 10, rh - 10);
      }
    } else if (e.role === "beacon") {
      ctx.drawImage(beaconPicture(e), rx, ry, rw, rh);
    } else if (e.name === "pump") {
      // The pump lies along its flow: the picture on the first tile, an arrow on the last one
      const [dx, dy] = DIR_VEC[e.direction] || [1, 0], long = Math.max(rw, rh), side = Math.min(rw, rh);
      ctx.fillStyle = "#262e36"; ctx.strokeStyle = "#60a5fa"; ctx.lineWidth = Math.max(1.2, 1.4 / Math.sqrt(scale));
      ctx.fillRect(rx + 1.5, ry + 1.5, rw - 3, rh - 3); ctx.strokeRect(rx + 1.5, ry + 1.5, rw - 3, rh - 3);
      const img = getCachedIcon("pump"), at = long > side * 1.2 ? long / 4 : 0;
      if (img) ctx.drawImage(img, cx - dx * at - side / 2 + 3, cy - dy * at - side / 2 + 3, side - 6, side - 6);
      if (at) {
        ctx.save(); ctx.translate(cx + dx * at, cy + dy * at); ctx.rotate(e.direction * Math.PI / 8);
        ctx.strokeStyle = "#60a5fa"; ctx.lineCap = "round"; ctx.lineJoin = "round";
        ctx.beginPath(); ctx.moveTo(-4.5, 3); ctx.lineTo(0, -2.5); ctx.lineTo(4.5, 3); ctx.stroke();
        ctx.restore();
      }
    } else {
      const colors = {
        primary: ["#262a30", "#8aa9d6"],
        beacon: ["#2b2338", "#bb9af7"],
        pole: ["#36232b", "#f7768e"],
        signpost: ["#1f2f2b", "#73daca"],
        chest: ["#2b2216", "#c9a36b"],  // the chests of a mall
        requester: ["#22303f", "#5aa9ff"],  // and those filled by robots
      };
      const role = e.role === "requester" && !el("lkRequesters").checked ? "chest" : e.role;
      const [fill, stroke] = colors[role] || ["#2a2724", "#8b8276"];
      ctx.fillStyle = fill;
      ctx.fillRect(rx + 1.5, ry + 1.5, rw - 3, rh - 3);
      ctx.strokeStyle = stroke;
      ctx.lineWidth = Math.max(1.2, 1.4 / Math.sqrt(scale));
      ctx.strokeRect(rx + 1.5, ry + 1.5, rw - 3, rh - 3);

      {
        const iconId = e.role === "signpost" ? (e.icon_name || e.name) : e.name;
        const img = getCachedIcon(iconId);
        const pad = e.role === "signpost" ? 2 : 4;
        const turn = iconTurn(e);
        if (img && turn) {
          ctx.save(); ctx.translate(cx, cy); ctx.rotate(turn);
          ctx.drawImage(img, ...iconBox(-rw / 2, -rh / 2, rw, rh, pad));
          ctx.restore();
        } else if (img) ctx.drawImage(img, ...iconBox(rx, ry, rw, rh, pad));
        if (pxPerTile > FAR_PX) drawMarks(ctx, e, cx, cy);  // from far away they would only be noise
        if (e.role === "primary" && e.recipe) {
          const rImg = getCachedIcon(e.recipe);
          const bSz = Math.min(rw, rh) * 0.50;
          ctx.fillStyle = "rgba(18,16,14,.86)";
          ctx.beginPath(); ctx.arc(cx, cy, bSz * 0.62, 0, Math.PI * 2); ctx.fill();
          ctx.strokeStyle = "#e0af68";
          ctx.lineWidth = 1.4;
          ctx.stroke();
          if (rImg) ctx.drawImage(rImg, cx - bSz / 2, cy - bSz / 2, bSz, bSz);
        }
      }
    }
  }
  drawSigns(ctx, v, look, minTx, maxTx, minTy, maxTy);
  if ((v.variant_id === "own" || /^power-/.test(v.variant_id)) && typeof drawOwn === "function") drawOwn(ctx, v, BP_CELL);

  // 5. Power wire overlay
  if (el("ovPower").checked) {
    ctx.strokeStyle = "rgba(224,175,104,0.7)";
    ctx.lineWidth = 1.3;
    for (let i = 0; i < poles.length; i++) {
      const a = poles[i], sa = (v.pole_specs && v.pole_specs[a.name]) || {reach: 9};
      for (let j = i + 1; j < poles.length; j++) {
        const b = poles[j], sb = (v.pole_specs && v.pole_specs[b.name]) || {reach: 9};
        const ax = a.x + a.width / 2, ay = a.y + a.height / 2, bx = b.x + b.width / 2, by = b.y + b.height / 2;
        if (Math.hypot(ax - bx, ay - by) <= Math.min(sa.reach, sb.reach) + 1e-5) {
          ctx.beginPath(); ctx.moveTo(ax * cell, ay * cell); ctx.lineTo(bx * cell, by * cell); ctx.stroke();
        }
      }
    }
  }
}
