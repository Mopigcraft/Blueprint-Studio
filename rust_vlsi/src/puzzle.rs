//! Puts finished cells together like a puzzle: raw inputs anywhere on the left wall, the product on the right wall.
//!
//! Every thread keeps one factory that is really wired. It starts from simulated annealing over rough positions and is
//! then polished: move, turn or swap a piece, or push everything beyond a line closer, wire it again, and keep it when
//! it is not worse. Belts and pipes are routed one net after another with A* on hard-blocked tiles.

use std::cmp::Reverse;
use std::collections::BinaryHeap;
use std::io::Write;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use crate::clock::Instant;
use std::time::Duration;

use serde::{Deserialize, Serialize};

use crate::placement::Rng;
use crate::tighten;

type P = (i32, i32);
pub const STEP: [P; 4] = [(0, -1), (1, 0), (0, 1), (-1, 0)];
/// Share of the area that every gap between entries of the same thing may cost
const SCATTER: f64 = 0.01;
const EAST: usize = 1;
const NOBODY: i16 = -2;
const ANYONE: i16 = -1;
const FOREIGN: u64 = 1 << 63; // a fluid box or an inner pipe, never to be touched
pub const LEFT: i32 = 2; // narrowest lane between the left wall and the pieces
pub const RIGHT: i32 = 1;

fn back(d: usize) -> usize {
    (d + 2) % 4
}
fn step(t: P, d: usize, n: i32) -> P {
    (t.0 + STEP[d].0 * n, t.1 + STEP[d].1 * n)
}

#[derive(Deserialize, Clone, Copy)]
struct Port {
    x: i32,
    y: i32,
    d: usize,
    straight: bool,
}

#[derive(Deserialize)]
pub struct Shape {
    pub w: i32,
    pub h: i32,
    pub solid: Vec<P>,
    /// for every solid tile: LIVE, IDLE or which tile of a beacon it is
    #[serde(default)]
    pub kind: Vec<u8>,
    /// top left tile of every beacon
    #[serde(default)]
    pub beacons: Vec<P>,
    /// tiles in front of open belt ends: nothing may be built there
    closed: Vec<P>,
    /// tile and the net whose pipe may touch it (-1 = none)
    touch: Vec<(i32, i32, i32)>,
    /// tunnels: kind (0 belt, 1 pipe), horizontal, line, from, to
    spans: Vec<(usize, bool, i32, i32, i32)>,
    inputs: Vec<Port>,
    outputs: Vec<Port>,
}

#[derive(Deserialize)]
struct Net {
    fluid: bool,
    sources: Vec<(usize, usize)>, // (piece, output); empty = enters through the left wall
    sinks: Vec<(usize, usize)>,   // (piece, input); empty = leaves through the right wall
    /// nets with the same number (not 0) bring in the same thing, so their entries should be neighbours
    #[serde(default)]
    group: usize,
    /// nets with the same number (not 0) leave side by side on the right wall, one free row between them for panels
    #[serde(default)]
    exit_group: usize,
}

#[derive(Deserialize)]
pub struct PuzzleSpec {
    /// four turns of every kind of piece, then four turns of its other layouts
    shapes: Vec<Vec<Shape>>,
    /// kind of every piece
    pieces: Vec<usize>,
    nets: Vec<Net>,
    belt_span: i32,
    pipe_span: i32,
    /// how many copies will be stacked; the whole stack should be about square
    copies: f64,
    time_limit_ms: u64,
    workers: usize,
    seed: u64,
    #[serde(default)]
    pub start: Option<State>,
    /// second stage: only make `start` smaller
    #[serde(default)]
    tighten: bool,
    /// tools of the second stage (none = all)
    #[serde(default)]
    pub tools: Vec<usize>,
    /// stop after this many improvements (0 = use all the time)
    #[serde(default)]
    enough: u64,
    /// how much wider than usual the lanes between pieces may be at first: big pieces have many belts between them
    #[serde(default = "one")]
    lanes: i32,
}

/// Belts, pipes and the like: next to those of another piece they could join.
pub const LIVE: u8 = 0;
/// Machines without fluids and poles: they may touch anything. From 2 on the nine tiles of a beacon, which two pieces may share.
pub const IDLE: u8 = 1;

impl Shape {
    pub fn tiles(&self) -> impl Iterator<Item = (P, u8)> + '_ {
        self.solid.iter().enumerate().map(|(k, &t)| (t, self.kind.get(k).copied().unwrap_or(LIVE)))
    }
}

fn one() -> i32 {
    1
}

/// Positions of the pieces (x, y, turn) inside a box, and the order in which the nets were wired.
#[derive(Deserialize, Serialize, Clone)]
pub struct State {
    pub pos: Vec<(i32, i32, usize)>,
    pub w: i32,
    pub h: i32,
    pub order: Vec<usize>,
    /// how everything was wired the last time, to go on from there
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub kept: Option<Arc<Kept>>,
}

#[derive(Deserialize, Serialize)]
pub struct Kept {
    pos: Vec<(i32, i32, usize)>,
    nets: Vec<Laid>,
}

/// Everything one wired net occupies.
#[derive(Deserialize, Serialize, Clone, Default)]
pub struct Laid {
    taken: Vec<P>,
    touch: Vec<P>,
    spans: Vec<(usize, P, P)>,
    parts: Vec<Part>,
    entry: Option<P>,
    exit: Option<P>,
}

/// What (0 belt, 1 tunnel in, 2 tunnel out, 3 splitter, 4 pipe, 5 pipe to ground), x, y, direction, net.
#[derive(Deserialize, Serialize, Clone)]
pub struct Part(pub u8, pub i32, pub i32, pub usize, pub usize);

#[derive(Serialize, Clone)]
pub struct Wired {
    pub state: State,
    /// height without free rows at the top and bottom
    pub high: i32,
    pub parts: Vec<Part>,
    /// per net: its tile on the left or right wall, if it has one
    entries: Vec<Option<P>>,
    exits: Vec<Option<P>>,
    pub score: f64,
}

#[derive(Clone, Copy)]
struct Seg {
    t: P,
    d: usize,
    what: u8, // as in Part
    straight: bool,
    from: usize, // direction of travel on arrival
}

#[derive(Clone, Copy)]
enum From {
    Start(usize),
    Walk(u32),
    Tunnel(u32, i32),
}

pub struct Router<'a> {
    spec: &'a PuzzleSpec,
    w: i32,
    h: i32,
    base_taken: Vec<bool>,
    base_reserved: Vec<i16>,
    base_touch: Vec<u64>,
    base_spans: Vec<Vec<(i32, i32)>>,
    taken: Vec<bool>,
    reserved: Vec<i16>,
    touch: Vec<u64>,
    spans: Vec<Vec<(i32, i32)>>,
    ports: Vec<(Vec<Port>, Vec<Port>)>, // sources and sinks of every net
    cost: Vec<u32>,
    from: Vec<From>,
    stamp: Vec<u32>,
    now: u32,
    goal: Vec<u8>,
    forbidden: Vec<u32>,
    exiting: bool,
    entering: bool,
    tunnel_cost: u32,
    entries: Vec<Option<P>>,
    exits: Vec<Option<P>>,
    laid: Vec<Laid>,
    /// the net that is being wired
    me: usize,
    hurry: f64,
    /// Negotiated congestion (PathFinder): tiles where earlier belts blocked a later one cost more in the next try
    hist: Vec<u32>,
    hist_step: u32,
    hist_margin: i32,
}

impl<'a> Router<'a> {
    pub fn new(spec: &'a PuzzleSpec) -> Self {
        Router {
            spec,
            w: 0,
            h: 0,
            base_taken: vec![],
            base_reserved: vec![],
            base_touch: vec![],
            base_spans: vec![],
            taken: vec![],
            reserved: vec![],
            touch: vec![],
            spans: vec![],
            ports: vec![],
            cost: vec![],
            from: vec![],
            stamp: vec![],
            now: 0,
            goal: vec![],
            forbidden: vec![],
            exiting: false,
            entering: false,
            tunnel_cost: 2,
            entries: vec![],
            exits: vec![],
            laid: vec![],
            me: 0,
            hurry: 1.0,
            hist: vec![],
            hist_step: crate::tune::get("pf_step", 0.0) as u32,
            hist_margin: crate::tune::get("pf_margin", 3.0) as i32,
        }
    }

    fn take(&mut self, t: P) {
        let k = self.at(t);
        self.taken[k] = true;
        self.laid[self.me].taken.push(t);
    }

    fn put(&mut self, part: Part) {
        self.laid[self.me].parts.push(part);
    }

    fn at(&self, t: P) -> usize {
        (t.1 * (self.w + 1) + t.0) as usize
    }

    fn inside(&self, t: P) -> bool {
        t.0 >= 0 && t.0 < self.w && t.1 >= 0 && t.1 < self.h
    }

    /// Index of one row or column in the list of tunnels of one kind.
    fn line(&self, kind: usize, horizontal: bool, line: i32) -> usize {
        (kind as i32 * (self.h + self.w) + if horizontal { line } else { self.h + line }) as usize
    }

    fn set_up(&mut self, s: &State) {
        self.w = s.w;
        self.h = s.h;
        let n = ((s.w + 1) * s.h) as usize;
        self.base_taken = vec![false; n];
        self.base_reserved = vec![ANYONE; n];
        self.base_touch = vec![0; n];
        self.base_spans = vec![vec![]; 2 * (s.w + s.h) as usize];
        if self.stamp.len() < n * 4 {
            self.stamp = vec![0; n * 4];
            self.cost = vec![0; n * 4];
            self.from = vec![From::Start(0); n * 4];
            self.now = 0;
        }
        self.goal = vec![0; n];
        self.hist = vec![0; n];
        let spec = self.spec;
        for (i, &(x, y, r)) in s.pos.iter().enumerate() {
            let q = &spec.shapes[spec.pieces[i]][r];
            for &(a, b) in &q.solid {
                let k = self.at((x + a, y + b));
                self.base_taken[k] = true;
            }
            for &(a, b) in &q.closed {
                if self.inside((x + a, y + b)) {
                    let k = self.at((x + a, y + b));
                    self.base_reserved[k] = NOBODY;
                }
            }
            for &(a, b, net) in &q.touch {
                if self.inside((x + a, y + b)) {
                    let k = self.at((x + a, y + b));
                    self.base_touch[k] |= if net < 0 { FOREIGN } else { 1 << net };
                }
            }
            for &(kind, horizontal, line, lo, hi) in &q.spans {
                let (across, along) = if horizontal { (y, x) } else { (x, y) };
                let k = self.line(kind, horizontal, line + across);
                self.base_spans[k].push((lo + along, hi + along));
            }
        }
        self.ports.clear();
        for (k, net) in spec.nets.iter().enumerate() {
            let find = |ends: &[(usize, usize)], out: bool| -> Vec<Port> {
                ends.iter()
                    .map(|&(i, j)| {
                        let (x, y, r) = s.pos[i];
                        let q = &spec.shapes[spec.pieces[i]][r];
                        let p = if out { q.outputs[j] } else { q.inputs[j] };
                        Port { x: p.x + x, y: p.y + y, ..p }
                    })
                    .collect()
            };
            let (sources, sinks) = (find(&net.sources, true), find(&net.sinks, false));
            let fronts = sources.iter().map(|p| step((p.x, p.y), p.d, 1));
            let behind = sinks.iter().filter(|p| p.straight).map(|p| step((p.x, p.y), p.d, if net.fluid { 1 } else { -1 }));
            for t in fronts.chain(behind) {
                if self.inside(t) {
                    let a = self.at(t);
                    self.base_reserved[a] = k as i16;
                }
            }
            self.ports.push((sources, sinks));
        }
    }

    /// Wires all nets. A net that fails moves to the front and all start over.
    fn route(&mut self, order: &mut Vec<usize>, tries: usize, rng: &mut Rng) -> bool {
        if self.hist_step > 0 {
            self.hist.fill(0);
        }
        for _ in 0..tries {
            let Some(k) = self.route_all(order) else { return true };
            if self.hist_step > 0 {
                self.blame(order[k]);
            }
            let bad = order.remove(k);
            let to = rng.gen_usize(2).min(order.len());
            order.insert(to, bad);
        }
        false
    }

    /// The belts laid so far around the ends of a net that found no way: their tiles cost more in the next try,
    /// so that they make room for it, as in PathFinder. Tiles of the pieces themselves are not blamed.
    fn blame(&mut self, net: usize) {
        let (sources, sinks) = &self.ports[net];
        let ends: Vec<P> = sources.iter().chain(sinks.iter()).map(|p| (p.x, p.y)).collect();
        let (x0, x1, y0, y1) = if ends.is_empty() {
            (0, 3, 0, self.h - 1) // it comes in at the left wall
        } else {
            let m = self.hist_margin;
            (
                ends.iter().map(|t| t.0).min().unwrap() - m,
                ends.iter().map(|t| t.0).max().unwrap() + m,
                ends.iter().map(|t| t.1).min().unwrap() - m,
                ends.iter().map(|t| t.1).max().unwrap() + m,
            )
        };
        for y in y0.max(0)..=y1.min(self.h - 1) {
            for x in x0.max(0)..=x1.min(self.w) {
                let k = self.at((x, y));
                if self.taken[k] && !self.base_taken[k] {
                    self.hist[k] = self.hist[k].saturating_add(self.hist_step);
                }
            }
        }
    }

    /// Place in `order` of the first net that cannot be wired.
    fn route_all(&mut self, order: &[usize]) -> Option<usize> {
        self.clear();
        order.iter().position(|&n| !self.route_net(n))
    }

    fn clear(&mut self) {
        let n = self.spec.nets.len();
        self.taken.clone_from(&self.base_taken);
        self.reserved.clone_from(&self.base_reserved);
        self.touch.clone_from(&self.base_touch);
        self.spans.clone_from(&self.base_spans);
        self.entries = vec![None; n];
        self.exits = vec![None; n];
        self.laid = vec![Laid::default(); n];
    }

    fn route_net(&mut self, n: usize) -> bool {
        self.me = n;
        if self.spec.nets[n].fluid { self.route_fluid(n) } else { self.route_belts(n) }
    }

    /// Leaves the nets where they are that this change does not concern, and wires only the others. `loose` are wired anew anyway.
    fn relay(&mut self, old: &Kept, s: &State, loose: &[usize], tries: usize) -> bool {
        // Everything may have moved together, because the box has another rim now
        let mut shifts: Vec<(P, usize)> = vec![];
        for (a, b) in old.pos.iter().zip(&s.pos).filter(|(a, b)| a.2 == b.2) {
            let d = (b.0 - a.0, b.1 - a.1);
            match shifts.iter_mut().find(|x| x.0 == d) {
                Some(x) => x.1 += 1,
                None => shifts.push((d, 1)),
            }
        }
        let Some(&(by, _)) = shifts.iter().max_by_key(|x| x.1) else { return false };
        let moved: Vec<bool> = old.pos.iter().zip(&s.pos).map(|(a, b)| (a.0 + by.0, a.1 + by.1, a.2) != *b).collect();
        let go = |t: P| (t.0 + by.0, t.1 + by.1);
        self.clear();
        let mut open: Vec<usize> = vec![];
        for &n in &s.order {
            let net = &self.spec.nets[n];
            let l = &old.nets[n];
            let stays = !loose.contains(&n)
                && !net.sources.iter().chain(&net.sinks).any(|e| moved[e.0])
                && (l.entry.is_none() || by.0 == 0)
                && l.exit.map_or(true, |t| go(t).0 == self.w - 1)
                && l.taken.iter().all(|&t| {
                    let t = go(t);
                    self.inside(t) && {
                        let k = self.at(t);
                        !self.base_taken[k]
                            && (self.base_reserved[k] == ANYONE || self.base_reserved[k] == n as i16)
                            && (t.0 > 0 || l.entry.is_some())
                            && (t.0 < self.w - 1 || l.exit.is_some())
                            && (!net.fluid || self.base_touch[k] & !(1 << n) == 0)
                    }
                })
                && l.spans.iter().all(|&(kind, a, b)| self.span_free(kind, go(a), go(b)));
            if !stays {
                open.push(n);
                continue;
            }
            self.me = n;
            for &t in &l.taken {
                self.take(go(t));
            }
            for &t in l.touch.iter().filter(|&&t| self.inside(go(t))).collect::<Vec<_>>() {
                self.touching(go(t), n);
            }
            for &(kind, a, b) in &l.spans {
                self.add_span(kind, go(a), go(b));
            }
            for p in &l.parts {
                self.put(Part(p.0, p.1 + by.0, p.2 + by.1, p.3, p.4));
            }
            self.entries[n] = l.entry.map(go);
            self.exits[n] = l.exit.map(go);
            (self.laid[n].entry, self.laid[n].exit) = (self.entries[n], self.exits[n]);
        }
        if open.is_empty() {
            return true;
        }
        let fixed = (self.taken.clone(), self.touch.clone(), self.spans.clone(), self.entries.clone(), self.exits.clone(), self.laid.clone());
        for _ in 0..tries {
            let Some(k) = open.iter().position(|&n| !self.route_net(n)) else { return true };
            if k == 0 {
                return false; // what stayed is in its way
            }
            let bad = open.remove(k);
            open.insert(0, bad);
            (self.taken, self.touch, self.spans, self.entries, self.exits, self.laid) = fixed.clone();
        }
        false
    }

    fn touching(&mut self, t: P, net: usize) {
        let a = self.at(t);
        self.touch[a] |= 1 << net;
        self.laid[self.me].touch.push(t);
    }

    fn span_of(&self, kind: usize, a: P, b: P) -> (usize, i32, i32) {
        if a.1 == b.1 {
            (self.line(kind, true, a.1), a.0.min(b.0), a.0.max(b.0))
        } else {
            (self.line(kind, false, a.0), a.1.min(b.1), a.1.max(b.1))
        }
    }

    /// Tunnels of one kind on one line pair up wrongly when they overlap.
    fn span_free(&self, kind: usize, a: P, b: P) -> bool {
        let (k, lo, hi) = self.span_of(kind, a, b);
        self.spans[k].iter().all(|&(s, e)| hi < s || lo > e)
    }

    fn add_span(&mut self, kind: usize, a: P, b: P) {
        let (k, lo, hi) = self.span_of(kind, a, b);
        self.spans[k].push((lo, hi));
        self.laid[self.me].spans.push((kind, a, b));
    }

    fn free(&self, t: P, net: usize) -> bool {
        if !self.inside(t) {
            return false;
        }
        let k = self.at(t);
        if self.taken[k] || (self.reserved[k] != ANYONE && self.reserved[k] != net as i16) {
            return false;
        }
        // The outer columns belong to entries and exits
        (t.0 > 0 || self.entering) && (t.0 < self.w - 1 || self.exiting)
    }

    /// Every free tile of the left wall that has room for an icon panel above it.
    fn wall(&self) -> Vec<(P, usize, usize)> {
        (1..self.h)
            .filter(|&y| !self.taken[self.at((0, y))] && !self.taken[self.at((0, y - 1))])
            .map(|y| ((0, y), EAST, 0))
            .collect()
    }

    /// Price of an entry away from the others of its group. Neighbours have one free row between them, for their panels.
    fn apart(&self, y: i32, net: usize) -> u32 {
        let group = self.spec.nets[net].group;
        if group == 0 {
            return 0;
        }
        let others = self.entries.iter().zip(&self.spec.nets).filter(|(_, n)| n.group == group);
        let near = others.filter_map(|(e, _)| e.map(|t| (t.1 - y).abs())).min();
        near.map_or(0, |d| if d <= 2 { 0 } else { 150 + 10 * d as u32 })
    }

    /// How many times entries of the same thing are interrupted along the wall, over all groups.
    fn scattered(&self) -> usize {
        let mut at: Vec<(usize, i32)> = self.entries.iter().zip(&self.spec.nets).filter(|(_, n)| n.group > 0).filter_map(|(e, n)| e.map(|t| (n.group, t.1))).collect();
        at.sort_unstable();
        at.windows(2).filter(|p| p[0].0 == p[1].0 && p[1].1 - p[0].1 > 3).count()
    }

    /// Price of an exit away from the others of its group. Neighbours have one free row between them, for their panels.
    fn exit_apart(&self, y: i32, net: usize) -> u32 {
        let group = self.spec.nets[net].exit_group;
        if group == 0 {
            return 0;
        }
        let others = self.exits.iter().zip(&self.spec.nets).filter(|(_, n)| n.exit_group == group);
        let near = others.filter_map(|(e, _)| e.map(|t| (t.1 - y).abs())).min();
        near.map_or(0, |d| if d <= 2 { 0 } else { 400 + 40 * d as u32 })
    }

    /// How many times exits of the same group are interrupted along the right wall.
    fn exit_scattered(&self) -> usize {
        let mut at: Vec<(usize, i32)> = self.exits.iter().zip(&self.spec.nets).filter(|(_, n)| n.exit_group > 0).filter_map(|(e, n)| e.map(|t| (n.exit_group, t.1))).collect();
        at.sort_unstable();
        at.windows(2).filter(|p| p[0].0 == p[1].0 && p[1].1 - p[0].1 > 2).count()
    }

    fn enter_at(&mut self, net: usize, t: P) {
        self.entries[net] = Some(t);
        self.laid[net].entry = Some(t);
        self.take((0, t.1 - 1));
    }

    /// Cheapest way from any start (tile, arriving direction, tag) to a goal tile entered in an allowed direction.
    ///
    /// A way that turns back may cross itself. The place where it does is then forbidden and the search repeated.
    fn search(&mut self, starts: &[(P, usize, usize)], goals: &[(P, u8)], net: usize, pipe: bool) -> Option<(usize, Vec<Seg>, P)> {
        self.forbidden.clear();
        for _ in 0..8 {
            let found = self.search_once(starts, goals, net, pipe)?;
            match self.crossing(&found.1, pipe) {
                None => return Some(found),
                Some(state) => self.forbidden.push(state),
            }
        }
        None
    }

    /// The state in which a way uses one of its own tiles again, or digs along one of its own tunnels.
    fn crossing(&self, segs: &[Seg], pipe: bool) -> Option<u32> {
        let mut tunnels: Vec<(usize, i32, i32)> = vec![];
        for (i, s) in segs.iter().enumerate() {
            let state = (self.at(s.t) * 4 + s.from) as u32;
            if segs[..i].iter().any(|o| o.t == s.t) {
                return Some(state);
            }
            if let (true, Some(n)) = (s.what == 1 || s.what == 5, segs.get(i + 1)) {
                if n.what == 2 || (n.what == 5 && n.d == back(s.d) && n.t != step(s.t, s.d, 1)) {
                    let me = self.span_of(pipe as usize, s.t, n.t);
                    if tunnels.iter().any(|o| o.0 == me.0 && o.1 <= me.2 && me.1 <= o.2) {
                        return Some(state);
                    }
                    tunnels.push(me);
                }
            }
        }
        None
    }

    fn search_once(&mut self, starts: &[(P, usize, usize)], goals: &[(P, u8)], net: usize, pipe: bool) -> Option<(usize, Vec<Seg>, P)> {
        if goals.is_empty() && !self.exiting {
            return None;
        }
        self.now += 1;
        for &(t, dirs) in goals {
            let k = self.at(t);
            self.goal[k] |= dirs;
        }
        let (exiting, w, h) = (self.exiting, self.w, self.h);
        // The least that one tile can cost: on foot, or with the longest tunnel
        let span = if pipe { self.spec.pipe_span } else { self.spec.belt_span };
        let least = if pipe { 5 } else { ((35 + self.tunnel_cost * span as u32) / (span as u32 + 1)).clamp(5, 10) };
        let least = (least as f64 * self.hurry) as u32;
        let guess = |t: P| -> u32 {
            if exiting {
                least * (w - t.0) as u32
            } else if goals.len() > 12 {
                0
            } else {
                least * goals.iter().map(|g| (g.0 .0 - t.0).abs() + (g.0 .1 - t.1).abs()).min().unwrap_or(0) as u32
            }
        };
        let width = w + 1;
        let valid = |t: P| t.0 >= 0 && t.0 <= w && t.1 >= 0 && t.1 < h;
        let mut heap: BinaryHeap<Reverse<(u32, u32, u32)>> = BinaryHeap::new();
        for &(t, d, tag) in starts {
            if !valid(t) {
                continue;
            }
            let s = self.at(t) * 4 + d;
            if self.stamp[s] != self.now {
                self.stamp[s] = self.now;
                let c = if self.entering { self.apart(t.1, net) } else { 0 };
                self.cost[s] = c;
                self.from[s] = From::Start(tag);
                heap.push(Reverse((c + guess(t), c, s as u32)));
            }
        }
        let kind = pipe as usize;
        let mut end = None;
        let mut next: Vec<(P, usize, u32, From)> = Vec::with_capacity(16);
        while let Some(Reverse((_, g, s))) = heap.pop() {
            let s = s as usize;
            if g > self.cost[s] {
                continue;
            }
            let (k, d) = (s / 4, s % 4);
            let t = (k as i32 % width, k as i32 / width);
            if (exiting && t.0 == w && d == EAST) || (t.0 < w && self.goal[k] & (1 << d) != 0) {
                end = Some((s, t));
                break;
            }
            if !self.free(t, net) {
                continue;
            }
            next.clear();
            if !pipe || self.touch[k] & !(1 << net) == 0 {
                for nd in (0..4).filter(|&nd| nd != back(d)) {
                    let c = if pipe || nd == d { 10 } else { 12 };
                    next.push((step(t, nd, 1), nd, c, From::Walk(s as u32)));
                }
            }
            for n in 2..=span {
                let out = step(t, d, n);
                if !self.inside(out) {
                    break;
                }
                let c = if pipe { 25 + n as u32 } else { 35 + self.tunnel_cost * n as u32 };
                let on = step(out, d, 1);
                // Cheap question first: is there already a better way to that place?
                if valid(on) {
                    let ns = self.at(on) * 4 + d;
                    if self.stamp[ns] == self.now && self.cost[ns] <= g + c {
                        continue;
                    }
                }
                if self.free(out, net) && self.span_free(kind, t, out) {
                    next.push((on, d, c, From::Tunnel(s as u32, n)));
                }
            }
            for &(nt, nd, c, from) in &next {
                if !valid(nt) || nt.0 == 0 {
                    continue; // the left wall is only for starting
                }
                let mut c = c;
                if exiting && nt.0 == w && nd == EAST && self.spec.nets[net].exit_group > 0 {
                    // Panel sits directly above the exit at (w - 1, y - 1); forbid arriving from that tile (SOUTH = 2)
                    if nt.1 < 1 || d == 2 || self.taken[self.at((w - 1, nt.1 - 1))] {
                        continue;
                    }
                    c += self.exit_apart(nt.1, net);
                }
                let ns = self.at(nt) * 4 + nd;
                if self.forbidden.contains(&(ns as u32)) {
                    continue;
                }
                let c = c + self.hist[ns / 4];
                if self.stamp[ns] != self.now || g + c < self.cost[ns] {
                    self.stamp[ns] = self.now;
                    self.cost[ns] = g + c;
                    self.from[ns] = from;
                    heap.push(Reverse((g + c + guess(nt), g + c, ns as u32)));
                }
            }
        }
        for &(t, _) in goals {
            let k = self.at(t);
            self.goal[k] = 0;
        }
        let (mut s, goal) = end?;
        let mut segs = vec![];
        let place = |s: u32| ((s as i32 / 4) % width, (s as i32 / 4) / width);
        loop {
            match self.from[s] {
                From::Start(tag) => {
                    segs.reverse();
                    return Some((tag, segs, goal));
                }
                From::Walk(prev) => {
                    let d = s % 4;
                    segs.push(Seg { t: place(prev), d, what: if pipe { 4 } else { 0 }, straight: d == prev as usize % 4, from: prev as usize % 4 });
                    s = prev as usize;
                }
                From::Tunnel(prev, n) => {
                    let d = prev as usize % 4;
                    let t = place(prev);
                    let (first, second) = if pipe { (5, 5) } else { (1, 2) };
                    segs.push(Seg { t: step(t, d, n), d, what: second, straight: true, from: d });
                    segs.push(Seg { t, d: if pipe { back(d) } else { d }, what: first, straight: true, from: d });
                    s = prev as usize;
                }
            }
        }
    }

    fn place(&mut self, segs: &[Seg]) {
        for (i, s) in segs.iter().enumerate() {
            self.take(s.t);
            if s.what == 1 {
                self.add_span(0, s.t, segs[i + 1].t);
            }
        }
    }

    fn emit(&mut self, segs: &[Seg], net: usize) {
        for s in segs.iter().filter(|s| s.what != 3) {
            self.put(Part(s.what, s.t.0, s.t.1, s.d, net));
        }
    }

    fn route_belts(&mut self, net: usize) -> bool {
        let (sources, sinks) = self.ports[net].clone();
        let into = |p: &Port| if p.straight { 1 << p.d } else { 15 & !(1 << back(p.d)) };
        let mut goals: Vec<(P, u8)> = sinks.iter().map(|p| ((p.x, p.y), into(p))).collect();
        // Splitters and side-joins need belt above ground, so shared belts avoid tunnels
        self.tunnel_cost = if sources.len() + sinks.len() <= 2 { 2 } else { 10 };
        let starts: Vec<(P, usize, usize)> = if sources.is_empty() {
            self.wall()
        } else {
            sources.iter().enumerate().map(|(i, p)| (step((p.x, p.y), p.d, 1), p.d, i)).collect()
        };
        // 1. Trunk: the closest producer to the closest consumer
        self.exiting = sinks.is_empty();
        self.entering = sources.is_empty();
        let found = self.search(&starts, &goals, net, false);
        self.exiting = false;
        self.entering = false;
        let Some((tag, mut trunk, goal)) = found else { return false };
        self.place(&trunk);
        goals.retain(|g| g.0 != goal);
        if sources.is_empty() {
            self.enter_at(net, trunk[0].t);
        }
        if sinks.is_empty() {
            match trunk.last() {
                Some(s) => {
                    if self.spec.nets[net].exit_group > 0 {
                        let panel = (s.t.0, s.t.1 - 1);
                        if panel.1 < 0 || self.taken[self.at(panel)] {
                            return false;
                        }
                        self.take(panel);
                    }
                    self.exits[net] = Some(s.t);
                    self.laid[net].exit = Some(s.t);
                }
                None => return false,
            }
        }
        // 2. Other producers join the trunk from the side, all before its first splitter
        let mut first = 1;
        for (i, &start) in starts.iter().enumerate() {
            if i == tag || sources.is_empty() {
                continue;
            }
            let spots: Vec<(P, u8)> = trunk
                .iter()
                .filter(|s| s.what == 0 && s.straight)
                .map(|s| (s.t, 15 & !(1 << s.d) & !(1 << back(s.d))))
                .collect();
            let Some((_, joined, at)) = self.search(&[start], &spots, net, false) else { return false };
            self.place(&joined);
            self.emit(&joined, net);
            let k = trunk.iter().position(|s| s.t == at).unwrap();
            trunk[k].straight = false; // a T-junction now, so no splitter here
            first = first.max(k + 1);
        }
        // 3. Other consumers branch off with splitters
        let mut branches = vec![(trunk, first)];
        let mut banned: Vec<(P, P)> = vec![];
        while !goals.is_empty() {
            let mut options = vec![];
            let mut spots = vec![];
            for (b, (segs, first)) in branches.iter().enumerate() {
                for (k, s) in segs.iter().enumerate().skip(*first) {
                    if s.what != 0 || !s.straight {
                        continue;
                    }
                    for side in [(s.d + 1) % 4, (s.d + 3) % 4] {
                        let twin = step(s.t, side, 1);
                        let front = step(twin, s.d, 1);
                        if !banned.contains(&(s.t, twin))
                            && self.free(twin, net)
                            && (self.free(front, net) || goals.iter().any(|g| g.0 == front))
                        {
                            options.push((front, s.d, spots.len()));
                            spots.push((b, k, twin));
                        }
                    }
                }
            }
            let Some((tag, branch, goal)) = self.search(&options, &goals, net, false) else { return false };
            let (b, k, twin) = spots[tag];
            let s = branches[b].0[k];
            if branch.iter().any(|x| x.t == twin) {
                banned.push((s.t, twin)); // the branch would run through its own splitter
                continue;
            }
            branches[b].0[k].what = 3;
            self.take(twin);
            self.put(Part(3, s.t.0.min(twin.0), s.t.1.min(twin.1), s.d, net));
            self.place(&branch);
            branches.push((branch, 0));
            goals.retain(|g| g.0 != goal);
        }
        for (segs, _) in branches {
            self.emit(&segs, net);
        }
        true
    }

    /// `tree`: own tiles and the directions in which a new pipe may run into them.
    fn lay_pipes(&mut self, segs: &[Seg], tree: &mut Vec<(P, u8)>, net: usize) {
        for (i, s) in segs.iter().enumerate() {
            self.take(s.t);
            let open = if s.what == 4 { 0..4 } else { s.d..s.d + 1 };
            for d in open {
                let t = step(s.t, d, 1);
                if self.inside(t) {
                    self.touching(t, net);
                }
            }
            if s.what == 4 {
                tree.push((s.t, 15));
            } else if let Some(n) = segs.get(i + 1) {
                if n.what == 5 && n.d == back(s.d) && n.t != step(s.t, s.d, 1) {
                    self.add_span(1, s.t, n.t);
                }
            }
        }
        self.emit(segs, net);
    }

    fn route_fluid(&mut self, net: usize) -> bool {
        let (sources, sinks) = self.ports[net].clone();
        let ends: Vec<Port> = sources.iter().chain(sinks.iter()).copied().collect();
        let joins = |p: &Port| ((p.x, p.y), if p.straight { 1 << back(p.d) } else { 15 });
        let mut tree: Vec<(P, u8)> = vec![joins(&ends[0])];
        if sources.is_empty() {
            let wall = self.wall();
            self.entering = true;
            let found = self.search(&wall, &tree, net, true);
            self.entering = false;
            let Some((_, segs, _)) = found else { return false };
            self.lay_pipes(&segs, &mut tree, net);
            self.enter_at(net, segs[0].t);
        }
        for p in &ends[1..] {
            let out = if p.straight { p.d..p.d + 1 } else { 0..4 };
            let starts: Vec<_> = out.map(|d| (step((p.x, p.y), d, 1), d, 0)).collect();
            let Some((_, segs, _)) = self.search(&starts, &tree, net, true) else { return false };
            self.lay_pipes(&segs, &mut tree, net);
            tree.push(joins(p));
        }
        if sinks.is_empty() {
            let mut starts = vec![];
            for &(t, into) in &tree {
                for d in (0..4).filter(|&d| into & (1 << back(d)) != 0) {
                    starts.push((step(t, d, 1), d, 0));
                }
            }
            self.exiting = true;
            let found = self.search(&starts, &[], net, true);
            self.exiting = false;
            let Some((_, segs, _)) = found else { return false };
            self.lay_pipes(&segs, &mut tree, net);
            match segs.last() {
                Some(s) => {
                    if self.spec.nets[net].exit_group > 0 {
                        let panel = (s.t.0, s.t.1 - 1);
                        if panel.1 < 0 || self.taken[self.at(panel)] {
                            return false;
                        }
                        self.take(panel);
                    }
                    self.exits[net] = Some(s.t);
                    self.laid[net].exit = Some(s.t);
                }
                None => return false,
            }
        }
        true
    }
}

pub struct Solver<'a> {
    spec: &'a PuzzleSpec,
    pub rng: Rng,
    router: Router<'a>,
    pub mask: Vec<u8>,
    /// more than one piece has beacons
    sharing: bool,
    /// share of changes after which everything is wired anew; most nets wired anew on top; chance to wire everything when that fails;
    /// how strongly the path search heads for its goal (1 = always the cheapest way). `PUZZLE_TUNE` overrides them for trials.
    tune: [f64; 4],
    /// nanoseconds for checking and setting up, wiring a part, wiring everything, rough positions
    pub clock: [u64; 4],
    /// tries and successes of wiring a part and of wiring everything
    pub count: [u64; 4],
}

fn paint(grid: &mut [u8], field: i32, q: &Shape, p: (i32, i32, usize), v: u8) {
    for &(a, b) in &q.solid {
        grid[((p.1 + b) * field + p.0 + a) as usize] = v;
    }
}

/// Tiles of a piece widened by `gap`.
fn grown(q: &Shape, gap: i32) -> Vec<P> {
    let (w, h) = (q.w + 2 * gap, q.h + 2 * gap);
    let mut m = vec![false; (w * h) as usize];
    for &(a, b) in &q.solid {
        for dy in 0..=2 * gap {
            for dx in 0..=2 * gap {
                m[((b + dy) * w + a + dx) as usize] = true;
            }
        }
    }
    (0..w * h).filter(|&k| m[k as usize]).map(|k| (k % w - gap, k / w - gap)).collect()
}

impl<'a> Solver<'a> {
    pub fn new(spec: &'a PuzzleSpec, id: usize, router: Router<'a>) -> Self {
        let seed = spec.seed.wrapping_mul(7919).wrapping_add(id as u64 * 104_729 + 1);
        let get = crate::tune::get;
        let mut tune = [get("re_all", 0.1), get("re_loose", 4.0), get("re_fallback", 0.2), get("hurry", 1.3)];
        if let Ok(t) = std::env::var("PUZZLE_TUNE") {
            t.split(',').zip(&mut tune).for_each(|(a, b)| *b = a.parse().unwrap());
        }
        let sharing = spec.pieces.iter().filter(|&&p| spec.shapes[p].iter().any(|q| !q.beacons.is_empty())).count() > 1;
        Solver { spec, rng: Rng(seed.wrapping_mul(0x9E37_79B9_7F4A_7C15) | 1), router, mask: vec![], sharing, tune, clock: [0; 4], count: [0; 4] }
    }

    /// Four for every layout of this piece.
    pub fn turns(&self, i: usize) -> usize {
        self.spec.shapes[self.spec.pieces[i]].len()
    }

    pub fn shape(&self, i: usize, r: usize) -> &'a Shape {
        &self.spec.shapes[self.spec.pieces[i]][r]
    }

    /// Area of one copy, made worse when the whole stack is far from a square.
    pub fn size(&self, w: i32, h: i32) -> f64 {
        let (w, h) = (w as f64, h as f64 * self.spec.copies);
        w * h / self.spec.copies * (1.0 + 0.02 * (w.max(h) / w.min(h) - 1.0).min(10.0))
    }

    pub fn rough_cost(&self, pos: &[(i32, i32, usize)]) -> f64 {
        let (mut x0, mut y0, mut x1, mut y1) = (i32::MAX, i32::MAX, 0, 0);
        for (i, p) in pos.iter().enumerate() {
            let q = self.shape(i, p.2);
            (x0, y0, x1, y1) = (x0.min(p.0), y0.min(p.1), x1.max(p.0 + q.w), y1.max(p.1 + q.h));
        }
        let mut wires = 0;
        for net in &self.spec.nets {
            let (mut a, mut b, mut c, mut d) = (i32::MAX, i32::MIN, i32::MAX, i32::MIN);
            for (ends, out) in [(&net.sources, true), (&net.sinks, false)] {
                for &(i, k) in ends {
                    let q = self.shape(i, pos[i].2);
                    let p = if out { &q.outputs[k] } else { &q.inputs[k] };
                    let (x, y) = (pos[i].0 + p.x, pos[i].1 + p.y);
                    (a, b, c, d) = (a.min(x), b.max(x), c.min(y), d.max(y));
                }
            }
            if net.sources.is_empty() {
                a = a.min(x0 - LEFT);
            }
            if net.sinks.is_empty() {
                b = b.max(x1 + RIGHT);
            }
            wires += b - a + d - c;
        }
        let copies = self.spec.copies;
        let (w, h) = ((x1 - x0 + LEFT + RIGHT) as f64, (y1 - y0 + 2) as f64);
        w * h + 2.0 * wires as f64 + 0.15 * (w * w + h * h * copies * copies) / copies
    }

    /// Simulated annealing over rough positions with at least `gap` free tiles between pieces.
    fn scatter(&mut self, gap: i32) -> State {
        let n = self.spec.pieces.len();
        let total: i32 = (0..n).map(|i| (self.shape(i, 0).w + gap) * (self.shape(i, 0).h + gap)).sum();
        let side = ((total as f64).sqrt() * 1.3) as i32;
        let longest = (0..n).map(|i| self.shape(i, 0).w.max(self.shape(i, 0).h)).max().unwrap_or(0);
        let field = (200 + 3 * side + longest).max(500); // room for rough positions
        let mut grid = vec![0u8; (field * field) as usize];
        let mut order: Vec<usize> = (0..n).collect();
        for i in (1..n).rev() {
            order.swap(i, self.rng.gen_usize(i + 1));
        }
        let mut pos = vec![(0, 0, 0); n];
        let (mut x, mut y, mut row) = (100, 100, 0);
        for i in order {
            let r = self.rng.gen_usize(self.turns(i));
            let q = self.shape(i, r);
            if x > 100 && x + q.w > 100 + side {
                (x, y, row) = (100, y + row + gap, 0);
            }
            pos[i] = (x, y, r);
            x += q.w + gap;
            row = row.max(q.h);
        }
        for i in 0..n {
            paint(&mut grid, field, self.shape(i, pos[i].2), pos[i], 1);
        }
        let wide: Vec<Vec<Vec<P>>> = self.spec.shapes.iter().map(|t| t.iter().map(|q| grown(q, gap)).collect()).collect();
        let mut c = self.rough_cost(&pos);
        let (mut best, mut best_c) = (pos.clone(), c);
        let hot = c * crate::tune::get("sc_hot", 0.05);
        let cool = crate::tune::get("sc_cool", 0.002);
        let iterations = crate::tune::get("sc_iter", 4000.0) as usize * n;
        for k in 0..iterations {
            let part = k as f64 / iterations as f64;
            let temp = hot * cool.powf(part);
            let i = self.rng.gen_usize(n);
            let old = pos[i];
            let roll = self.rng.gen_f64();
            let mut moves = [(i, old, old); 2];
            let mut count = 1;
            moves[0].2 = if roll < 0.55 {
                let reach = 1 + (8.0 * (1.0 - part)) as i32;
                (old.0 + self.rng.gen_range(-reach, reach + 1), old.1 + self.rng.gen_range(-reach, reach + 1), old.2)
            } else if roll < 0.75 {
                (old.0, old.1, self.rng.gen_usize(self.turns(i)))
            } else if roll < 0.9 || n == 1 {
                let o = pos[self.rng.gen_usize(n)];
                (o.0 + self.rng.gen_range(-25, 26), o.1 + self.rng.gen_range(-25, 26), self.rng.gen_usize(self.turns(i)))
            } else {
                let j = (i + 1 + self.rng.gen_usize(n - 1)) % n;
                moves[1] = (j, pos[j], (old.0, old.1, pos[j].2));
                count = 2;
                (pos[j].0, pos[j].1, old.2)
            };
            for &(j, was, _) in &moves[..count] {
                paint(&mut grid, field, self.shape(j, was.2), was, 0);
            }
            let mut painted = 0;
            for &(j, _, to) in &moves[..count] {
                let q = self.shape(j, to.2);
                let rim = 7 + gap;
                let fits = to.0 >= rim && to.1 >= rim && to.0 + q.w < field - rim && to.1 + q.h < field - rim;
                let around = &wide[self.spec.pieces[j]][to.2];
                if !fits || around.iter().any(|&(a, b)| grid[((to.1 + b) * field + to.0 + a) as usize] != 0) {
                    break;
                }
                paint(&mut grid, field, q, to, 1);
                painted += 1;
            }
            if painted == count {
                for &(j, _, to) in &moves[..count] {
                    pos[j] = to;
                }
                let nc = self.rough_cost(&pos);
                if nc <= c || self.rng.gen_f64() < ((c - nc) / temp.max(1e-9)).exp() {
                    c = nc;
                    if c < best_c {
                        best.clone_from(&pos);
                        best_c = c;
                    }
                    continue;
                }
                for &(j, was, _) in &moves[..count] {
                    pos[j] = was;
                }
            }
            for &(j, _, to) in &moves[..painted] {
                paint(&mut grid, field, self.shape(j, to.2), to, 0);
            }
            for &(j, was, _) in &moves[..count] {
                paint(&mut grid, field, self.shape(j, was.2), was, 1);
            }
        }
        let lanes = self.spec.lanes as usize;
        let mut extra = || self.rng.gen_usize(4 * lanes) as i32;
        let pads = [LEFT + extra() / 2, RIGHT + extra() / 2, extra(), extra()];
        self.boxed(best, pads, (0..self.spec.nets.len()).collect())
    }

    /// The same positions in a box with the given free lanes on the left, right, top and bottom.
    fn boxed(&self, mut pos: Vec<(i32, i32, usize)>, pads: [i32; 4], order: Vec<usize>) -> State {
        let x0 = pos.iter().map(|p| p.0).min().unwrap();
        let y0 = pos.iter().map(|p| p.1).min().unwrap();
        let (mut w, mut h) = (0, 0);
        for (i, p) in pos.iter_mut().enumerate() {
            p.0 += pads[0] - x0;
            p.1 += pads[2] - y0;
            let q = self.shape(i, p.2);
            (w, h) = (w.max(p.0 + q.w), h.max(p.1 + q.h));
        }
        State { pos, w: w + pads[1], h: h + pads[3], order, kept: None }
    }

    fn pads(&self, s: &State) -> [i32; 4] {
        let (mut l, mut t, mut r, mut b) = (i32::MAX, i32::MAX, 0, 0);
        for (i, p) in s.pos.iter().enumerate() {
            let q = self.shape(i, p.2);
            (l, t, r, b) = (l.min(p.0), t.min(p.1), r.max(p.0 + q.w), b.max(p.1 + q.h));
        }
        [l, s.w - r, t, s.h - b]
    }

    /// Pieces may not overlap, except for a beacon they share. Belts and pipes may not touch those of another piece: they could join.
    fn crowded(&self, s: &State) -> bool {
        let mut owner = vec![0u16; (s.w * s.h) as usize];
        let mut what = vec![LIVE; (s.w * s.h) as usize];
        for (i, &(x, y, r)) in s.pos.iter().enumerate() {
            let me = i as u16 + 1;
            for ((a, b), kind) in self.shape(i, r).tiles() {
                let t = (x + a, y + b);
                if t.0 < 1 || t.0 >= s.w || t.1 < 0 || t.1 >= s.h {
                    return true;
                }
                let here = (t.1 * s.w + t.0) as usize;
                if owner[here] != 0 && (kind <= IDLE || what[here] != kind) {
                    return true;
                }
                what[here] = kind;
                for d in if kind == LIVE { &STEP[..] } else { &[] } {
                    let n = (t.0 + d.0, t.1 + d.1);
                    if n.0 >= 0 && n.0 < s.w && n.1 >= 0 && n.1 < s.h {
                        let next = (n.1 * s.w + n.0) as usize;
                        let o = owner[next];
                        if o != 0 && o != me && what[next] == LIVE {
                            return true;
                        }
                    }
                }
                owner[here] = me;
            }
        }
        false
    }

    /// Puts a piece so that it shares a beacon with another one. Half of the time everything beyond it moves along.
    pub fn share(&mut self, pos: &mut [(i32, i32, usize)]) -> bool {
        let n = pos.len();
        if n < 2 {
            return false;
        }
        for _ in 0..12 {
            let i = self.rng.gen_usize(n);
            let j = (i + 1 + self.rng.gen_usize(n - 1)) % n;
            let (p, q) = (self.shape(i, pos[i].2), self.shape(j, pos[j].2));
            if p.beacons.is_empty() || q.beacons.is_empty() {
                continue;
            }
            let (a, b) = (p.beacons[self.rng.gen_usize(p.beacons.len())], q.beacons[self.rng.gen_usize(q.beacons.len())]);
            let by = (pos[j].0 + b.0 - a.0 - pos[i].0, pos[j].1 + b.1 - a.1 - pos[i].1);
            if by == (0, 0) {
                continue;
            }
            let old = pos[i];
            pos[i] = (old.0 + by.0, old.1 + by.1, old.2);
            if self.clash(pos, i, j) {
                pos[i] = old;
                continue;
            }
            if self.rng.gen_f64() < 0.5 {
                let down = by.1.abs() > by.0.abs();
                let further = |p: (i32, i32, usize)| if down { (p.1 - old.1) * (old.1 - pos[j].1).signum() >= 0 } else { (p.0 - old.0) * (old.0 - pos[j].0).signum() >= 0 };
                let along: Vec<usize> = (0..n).filter(|&k| k != i && k != j && further(pos[k])).collect();
                for k in along {
                    if down { pos[k].1 += by.1 } else { pos[k].0 += by.0 }
                }
            }
            return true;
        }
        false
    }

    /// One to three small changes of a wired factory.
    pub fn change(&mut self, s: &State) -> State {
        let n = s.pos.len();
        let mut pos = s.pos.clone();
        let mut pads = self.pads(s);
        let mut order = s.order.clone();
        for _ in 0..1 + self.rng.gen_usize(3) {
            let roll = self.rng.gen_f64();
            let i = self.rng.gen_usize(n);
            if n > 1 && self.sharing && self.rng.gen_f64() < 0.1 {
                self.share(&mut pos);
            } else if roll < 0.35 && n > 1 {
                // push everything beyond a line closer (or a little away)
                let by = if self.rng.gen_f64() < 0.8 { -1 - self.rng.gen_usize(2) as i32 } else { 1 };
                let sideways = self.rng.gen_f64() < 0.5;
                let line = pos[i];
                for p in pos.iter_mut() {
                    if sideways && p.0 >= line.0 {
                        p.0 += by;
                    } else if !sideways && p.1 >= line.1 {
                        p.1 += by;
                    }
                }
            } else if roll < 0.7 {
                pos[i].0 += self.rng.gen_range(-3, 4);
                pos[i].1 += self.rng.gen_range(-3, 4);
            } else if roll < 0.78 {
                pos[i].2 = pos[i].2 / 4 * 4 + self.rng.gen_usize(4);
            } else if roll < 0.84 && n > 1 {
                let j = (i + 1 + self.rng.gen_usize(n - 1)) % n;
                let (a, b) = (pos[i], pos[j]);
                pos[i] = (b.0, b.1, a.2);
                pos[j] = (a.0, a.1, b.2);
            } else if roll < 0.9 {
                let o = pos[self.rng.gen_usize(n)];
                pos[i] = (o.0 + self.rng.gen_range(-20, 21), o.1 + self.rng.gen_range(-20, 21), pos[i].2 / 4 * 4 + self.rng.gen_usize(4));
            } else if roll < 0.97 {
                let k = self.rng.gen_usize(4);
                pads[k] += if self.rng.gen_f64() < 0.75 { -1 } else { 1 };
            } else {
                let m = order.len();
                let (a, b) = (self.rng.gen_usize(m), self.rng.gen_usize(m));
                order.swap(a, b);
            }
        }
        let most = 8 * self.spec.lanes;
        let pads = [pads[0].clamp(LEFT, most), pads[1].clamp(RIGHT, most), pads[2].clamp(0, most), pads[3].clamp(0, most)];
        State { kept: s.kept.clone(), ..self.boxed(pos, pads, order) }
    }

    /// Half of the changes are wired with a hasty path search: more tries for slightly longer belts.
    pub fn pace(&mut self) {
        self.router.hurry = if self.rng.gen_f64() < 0.5 { self.tune[3] } else { 1.0 };
    }

    /// The same factory again, as it was.
    pub fn again(&mut self, s: State, tries: usize) -> Option<Wired> {
        self.wired(s, tries, Some(&[]))
    }

    pub fn wire(&mut self, s: State, tries: usize) -> Option<Wired> {
        // Now and then everything is wired anew: what stays keeps its detours
        if s.kept.is_none() || self.rng.gen_f64() < self.tune[0] {
            return self.wired(s, tries, None);
        }
        let n = self.spec.nets.len();
        let loose: Vec<usize> = (0..self.rng.gen_usize(self.tune[1] as usize + 1)).map(|_| self.rng.gen_usize(n)).collect();
        self.wired(s, tries, Some(&loose))
    }

    /// `loose`: the nets that are wired anew although nothing near them changed; None = all.
    pub fn wired(&mut self, mut s: State, tries: usize, loose: Option<&[usize]>) -> Option<Wired> {
        let t0 = Instant::now();
        if s.w > 250 || s.h > 400 || self.crowded(&s) {
            self.clock[0] += t0.elapsed().as_nanos() as u64;
            return None;
        }
        self.router.set_up(&s);
        let t1 = Instant::now();
        self.clock[0] += (t1 - t0).as_nanos() as u64;
        let mut done = false;
        if let (Some(loose), Some(old)) = (loose, s.kept.take()) {
            done = self.router.relay(&old, &s, loose, tries);
            self.clock[1] += t1.elapsed().as_nanos() as u64;
            self.count[0] += 1;
            self.count[1] += done as u64;
            if !done && self.rng.gen_f64() >= self.tune[2] {
                return None;
            }
        }
        if !done {
            let t2 = Instant::now();
            done = self.router.route(&mut s.order, tries, &mut self.rng);
            self.clock[2] += t2.elapsed().as_nanos() as u64;
            self.count[2] += 1;
            self.count[3] += done as u64;
        }
        if !done {
            return None;
        }
        let r = &self.router;
        let parts: Vec<Part> = r.laid.iter().flat_map(|l| l.parts.iter().cloned()).collect();
        // Free rows at the top and bottom are cut off later, so they do not count
        let (mut top, mut bottom) = (s.h, 0);
        for (i, p) in s.pos.iter().enumerate() {
            (top, bottom) = (top.min(p.1), bottom.max(p.1 + self.shape(i, p.2).h));
        }
        for p in &parts {
            let tall = if p.0 == 3 && p.3 % 2 == 1 { 2 } else { 1 };
            (top, bottom) = (top.min(p.2), bottom.max(p.2 + tall));
        }
        for e in r.entries.iter().flatten() {
            top = top.min(e.1 - 1);
        }
        for (e, n) in r.exits.iter().zip(&self.spec.nets) {
            if let (Some(e), true) = (e, n.exit_group > 0) {
                top = top.min(e.1 - 1);
            }
        }
        let size = self.size(s.w, bottom - top);
        let score = size * (1.0 + SCATTER * r.scattered() as f64 + 0.10 * r.exit_scattered() as f64) + 0.05 * parts.len() as f64;
        s.kept = Some(Arc::new(Kept { pos: s.pos.clone(), nets: r.laid.clone() }));
        Some(Wired { parts, entries: r.entries.clone(), exits: r.exits.clone(), score, high: bottom - top, state: s })
    }
}

#[derive(Default)]
pub struct Shared {
    pub best: Mutex<Vec<Wired>>, // every improvement, the best one last
    stop: AtomicBool,
    pub attempts: AtomicU64,
    pub wired: AtomicU64,
    pub tries: [AtomicU64; tighten::TOOLS],
    pub gains: Mutex<Vec<tighten::Gain>>,
    clock: [AtomicU64; 4],
    count: [AtomicU64; 4],
}

impl Shared {
    pub fn add(&self, s: &Solver) {
        for k in 0..4 {
            self.clock[k].fetch_add(s.clock[k], Ordering::Relaxed);
            self.count[k].fetch_add(s.count[k], Ordering::Relaxed);
        }
    }
}

fn work(spec: &PuzzleSpec, id: usize, shared: &Shared, deadline: Instant) {
    let mut me = Solver::new(spec, id, Router::new(spec));
    let mut wins = [1.0f64; 6]; // how well each gap works for rough positions
    // Three of four threads go on from the known factory, the others look elsewhere
    let mut cur = spec.start.clone().filter(|_| id % 4 != 3).and_then(|s| me.again(s, 8));
    let mut own = cur.as_ref().map_or(f64::MAX, |c| c.score);
    let mut idle = 0;
    let get = crate::tune::get;
    let (patience, slack, accept) = (get("ps_idle", 3000.0) as usize * spec.pieces.len(), get("ps_slack", 1.04), get("ps_accept", 0.012));
    let (first_tries, change_tries) = (get("ps_first_tries", 12.0) as usize, get("ps_change_tries", 3.0) as usize);
    while !shared.stop.load(Ordering::Relaxed) && Instant::now() < deadline {
        let next = match &cur {
            None => {
                me.router.hurry = 1.0; // the first wiring is the hardest: no shortcuts
                let mut roll = me.rng.gen_f64() * wins.iter().sum::<f64>();
                let mut gap = 0;
                while gap < 5 && roll > wins[gap] {
                    roll -= wins[gap];
                    gap += 1;
                }
                let t0 = Instant::now();
                let s = me.scatter((gap as i32 + 1) * spec.lanes);
                me.clock[3] += t0.elapsed().as_nanos() as u64;
                let f = me.wire(s, first_tries);
                wins[gap] = if f.is_some() { wins[gap] + 0.5 } else { (wins[gap] * 0.9).max(0.1) };
                (own, idle) = (f64::MAX, 0);
                f
            }
            Some(c) => {
                idle += 1;
                if idle > patience {
                    cur = None; // nothing left here: start somewhere else
                    continue;
                }
                me.pace();
                let s = me.change(&c.state);
                // Most changes make the box bigger; those are not worth wiring
                if me.size(s.w, s.h) > c.score * slack + 40.0 {
                    continue;
                }
                let limit = c.score * (1.0 + accept * me.rng.gen_f64().powi(3));
                me.wire(s, change_tries).filter(|f| f.score <= limit)
            }
        };
        shared.attempts.fetch_add(1, Ordering::Relaxed);
        let Some(f) = next else { continue };
        shared.wired.fetch_add(1, Ordering::Relaxed);
        if f.score < own - 0.01 {
            (own, idle) = (f.score, 0);
            let mut best = shared.best.lock().unwrap();
            if best.last().map_or(true, |b| f.score < b.score) {
                best.push(f.clone());
                if spec.enough > 0 && best.len() as u64 >= spec.enough {
                    shared.stop.store(true, Ordering::Relaxed);
                }
            }
        }
        cur = Some(f);
    }
    shared.add(&me);
}

#[derive(Serialize)]
struct Answer {
    found: Vec<Wired>,
    attempts: u64,
    wired: u64,
    /// second stage: how often every tool was tried, and what helped
    tries: Vec<u64>,
    gains: Vec<tighten::Gain>,
    /// thread seconds and tries, see `Solver`
    clock: Vec<f64>,
    count: Vec<u64>,
}

pub fn run(line: &str) {
    let spec: PuzzleSpec = match serde_json::from_str(line) {
        Ok(s) => s,
        Err(e) => {
            eprintln!("Invalid puzzle: {e}");
            std::process::exit(1);
        }
    };
    let deadline = Instant::now() + Duration::from_millis(spec.time_limit_ms);
    let shared = Shared::default();
    std::thread::scope(|scope| {
        for id in 0..spec.workers.clamp(1, 64) {
            let (spec, shared) = (&spec, &shared);
            scope.spawn(move || if spec.tighten { tighten::work(spec, id, shared, deadline) } else { work(spec, id, shared, deadline) });
        }
    });
    let _ = writeln!(std::io::stdout().lock(), "{}", answer(shared));
}

fn answer(shared: Shared) -> String {
    let mut found = shared.best.into_inner().unwrap();
    found.reverse(); // smallest first; the next ones are there in case it fails a later check
    found.truncate(6);
    let answer = Answer { found, attempts: shared.attempts.into_inner(), wired: shared.wired.into_inner(),
        tries: shared.tries.iter().map(|t| t.load(Ordering::Relaxed)).collect(), gains: shared.gains.into_inner().unwrap(),
        clock: shared.clock.iter().map(|t| t.load(Ordering::Relaxed) as f64 / 1e9).collect(), count: shared.count.iter().map(|t| t.load(Ordering::Relaxed)).collect() };
    serde_json::to_string(&answer).unwrap()
}

/// One thread of a puzzle task, for the browser (one Web Worker each); `web::merge` joins the answers.
#[cfg_attr(not(target_arch = "wasm32"), allow(dead_code))]
pub fn run_one(line: &str, id: usize) -> Result<String, String> {
    let spec: PuzzleSpec = serde_json::from_str(line).map_err(|e| format!("Invalid puzzle: {e}"))?;
    let deadline = Instant::now() + Duration::from_millis(spec.time_limit_ms);
    let shared = Shared::default();
    if spec.tighten { tighten::work(&spec, id, &shared, deadline) } else { work(&spec, id, &shared, deadline) }
    Ok(answer(shared))
}
