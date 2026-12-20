//! Second stage: makes a finished factory smaller. It never starts anew; every tool changes the best factory so far and
//! the change stays only when everything could be wired again.

use std::cmp::Reverse;
use std::sync::atomic::Ordering;
use crate::clock::Instant;

use serde::Serialize;

use crate::puzzle::{PuzzleSpec, Router, Shared, Solver, State, Wired, IDLE, LEFT, LIVE, RIGHT, STEP};

pub const TOOLS: usize = 5;
pub const SQUEEZE: usize = 0; // one column or row less
pub const SHORTEN: usize = 1; // another order of wiring, the longest belts first
pub const SWAP: usize = 2; // another layout of the same cell
pub const REBUILD: usize = 3; // take a few neighbouring pieces out and find new places for them
pub const NUDGE: usize = 4; // small moves and turns

/// One improvement of the best factory.
#[derive(Serialize, Clone)]
pub struct Gain {
    tool: usize,
    from: (i32, i32, usize), // width, height, belts and pipes
    to: (i32, i32, usize),
}

fn sizes(f: &Wired) -> (i32, i32, usize) {
    (f.state.w, f.high, f.parts.len())
}

impl<'a> Solver<'a> {
    /// Do two pieces overlap or touch where they may not?
    pub fn clash(&mut self, pos: &[(i32, i32, usize)], i: usize, j: usize) -> bool {
        let (p, q) = (self.shape(i, pos[i].2), self.shape(j, pos[j].2));
        let (a, b) = (pos[i], pos[j]);
        if a.0 > b.0 + q.w || b.0 > a.0 + p.w || a.1 > b.1 + q.h || b.1 > a.1 + p.h {
            return false;
        }
        let (w, h) = (p.w + 2, p.h + 2);
        self.mask.clear();
        self.mask.resize((w * h) as usize, 0);
        const NEAR: u8 = 128; // beside a belt or pipe; the rest says what is here, one more than its kind
        for ((x, y), kind) in p.tiles() {
            self.mask[((y + 1) * w + x + 1) as usize] |= kind + 1;
            for d in if kind == LIVE { &STEP[..] } else { &[] } {
                self.mask[((y + 1 + d.1) * w + x + 1 + d.0) as usize] |= NEAR;
            }
        }
        q.tiles().any(|((x, y), kind)| {
            let t = (x + b.0 - a.0 + 1, y + b.1 - a.1 + 1);
            if t.0 < 0 || t.0 >= w || t.1 < 0 || t.1 >= h {
                return false;
            }
            let m = self.mask[(t.1 * w + t.0) as usize];
            let here = m & !NEAR;
            (here != 0 && (kind <= IDLE || here != kind + 1)) || (kind == LIVE && m & NEAR != 0)
        })
    }

    fn inside(&self, s: &State, i: usize) -> bool {
        let (x, y, r) = s.pos[i];
        let q = self.shape(i, r);
        x >= LEFT && y >= 0 && x + q.w + RIGHT <= s.w && y + q.h <= s.h
    }

    fn fits(&mut self, s: &State, i: usize, out: &[bool]) -> bool {
        self.inside(s, i) && !(0..s.pos.len()).any(|j| j != i && !out[j] && self.clash(&s.pos, i, j))
    }

    /// Moves one wall in by one. Pieces in the way are pushed on, a few step aside instead.
    fn squeeze(&mut self, s: &State) -> Option<State> {
        let mut s = s.clone();
        let n = s.pos.len();
        let side = self.rng.gen_usize(4); // the wall that moves: left, right, top, bottom
        if side < 2 {
            s.w -= 1;
        } else {
            s.h -= 1;
        }
        if side == 0 {
            s.pos.iter_mut().for_each(|p| p.0 -= 1);
        } else if side == 2 {
            s.pos.iter_mut().for_each(|p| p.1 -= 1);
        }
        let push = [(1, 0), (-1, 0), (0, 1), (0, -1)][side];
        let mut todo: Vec<usize> = (0..n).filter(|&i| !self.inside(&s, i)).collect();
        if todo.is_empty() {
            todo.push(self.rng.gen_usize(n)); // the lane at the wall was wide enough: also try to close a gap
        }
        let mut pushed = vec![0; n];
        while let Some(i) = todo.pop() {
            pushed[i] += 1;
            if pushed[i] > 4 {
                return None;
            }
            let aside = pushed[i] > 1 || self.rng.gen_f64() < 0.15;
            if aside && self.inside(&s, i) {
                let by = [-2, -1, 1, 2][self.rng.gen_usize(4)];
                s.pos[i].0 += push.1 * by;
                s.pos[i].1 += push.0 * by;
            } else {
                s.pos[i].0 += push.0;
                s.pos[i].1 += push.1;
            }
            if !self.inside(&s, i) {
                return None;
            }
            for j in 0..n {
                if j != i && self.clash(&s.pos, i, j) && !todo.contains(&j) {
                    todo.push(j);
                }
            }
        }
        Some(s)
    }

    /// Wires the same pieces in another order; nets with the most tiles are the most likely to go first.
    /// Only those nets are wired anew.
    fn shorten(&mut self, f: &Wired) -> (State, Vec<usize>) {
        let mut s = f.state.clone();
        let mut loose = vec![];
        for _ in 0..1 + self.rng.gen_usize(2) {
            let net = f.parts[self.rng.gen_usize(f.parts.len())].4;
            loose.push(net);
            if let Some(k) = s.order.iter().position(|&n| n == net) {
                let to = self.rng.gen_usize(k + 1);
                let net = s.order.remove(k);
                s.order.insert(to, net);
            }
        }
        (s, loose)
    }

    fn swap(&mut self, s: &State) -> Option<State> {
        let n = s.pos.len();
        let i = self.rng.gen_usize(n);
        let kinds = self.turns(i) / 4;
        if kinds < 2 {
            return None;
        }
        let mut s = s.clone();
        let old = s.pos[i];
        let kind = (old.2 / 4 + 1 + self.rng.gen_usize(kinds - 1)) % kinds;
        let out = vec![false; n];
        for _ in 0..12 {
            let r = kind * 4 + self.rng.gen_usize(4);
            let (p, q) = (self.shape(i, old.2), self.shape(i, r));
            s.pos[i] = (
                old.0 + (p.w - q.w) / 2 + self.rng.gen_range(-3, 4),
                old.1 + (p.h - q.h) / 2 + self.rng.gen_range(-3, 4),
                r,
            );
            if self.fits(&s, i, &out) {
                return Some(s);
            }
        }
        None
    }

    fn rebuild(&mut self, s: &State) -> Option<State> {
        let n = s.pos.len();
        let mut s = s.clone();
        let i = self.rng.gen_usize(n);
        let middle = |p: (i32, i32, usize), q: (i32, i32)| (p.0 * 2 + q.0, p.1 * 2 + q.1);
        let size = |me: &Self, k: usize| (me.shape(k, s.pos[k].2).w, me.shape(k, s.pos[k].2).h);
        let here = middle(s.pos[i], size(self, i));
        let mut near: Vec<(i32, usize)> = (0..n)
            .map(|k| {
                let m = middle(s.pos[k], size(self, k));
                ((m.0 - here.0).abs() + (m.1 - here.1).abs(), k)
            })
            .collect();
        near.sort();
        let mut loose: Vec<usize> = near.iter().take(2 + self.rng.gen_usize(2)).map(|x| x.1).collect();
        // Sometimes aim at a smaller box right away
        if self.rng.gen_f64() < 0.5 {
            if self.rng.gen_f64() < 0.5 { s.w -= 1 } else { s.h -= 1 }
            for k in 0..n {
                if !self.inside(&s, k) && !loose.contains(&k) {
                    loose.push(k);
                }
            }
        }
        let mut out = vec![false; n];
        loose.iter().for_each(|&k| out[k] = true);
        loose.sort_by_key(|&k| Reverse(self.shape(k, 0).solid.len()));
        for &k in &loose {
            let mut best: Option<(f64, (i32, i32, usize))> = None;
            for _ in 0..80 {
                let r = self.rng.gen_usize(self.turns(k));
                let q = self.shape(k, r);
                let (free_x, free_y) = (s.w - q.w - LEFT - RIGHT, s.h - q.h);
                if free_x < 0 || free_y < 0 {
                    continue;
                }
                s.pos[k] = (LEFT + self.rng.gen_range(0, free_x + 1), self.rng.gen_range(0, free_y + 1), r);
                if self.fits(&s, k, &out) {
                    let cost = self.rough_cost(&s.pos) * (1.0 + 0.1 * self.rng.gen_f64());
                    if best.map_or(true, |b| cost < b.0) {
                        best = Some((cost, s.pos[k]));
                    }
                }
            }
            s.pos[k] = best?.1;
            out[k] = false;
        }
        Some(s)
    }
}

pub fn work(spec: &PuzzleSpec, id: usize, shared: &Shared, deadline: Instant) {
    let mut me = Solver::new(spec, id, Router::new(spec));
    let Some(start) = spec.start.clone().and_then(|s| me.again(s, 8)) else { return };
    {
        let mut best = shared.best.lock().unwrap();
        if best.is_empty() {
            best.push(start.clone());
        }
    }
    let mut cur = start;
    let mut worth = [1.0f64; TOOLS]; // recent success of every tool in this thread
    let allowed = |t: usize| spec.tools.is_empty() || spec.tools.contains(&t);
    let mut idle = 0;
    let (patience, accept, slack) = (crate::tune::get("tt_idle", 1500.0) as u32, crate::tune::get("tt_accept", 0.012), crate::tune::get("tt_slack", 1.04));
    while Instant::now() < deadline {
        idle += 1;
        if idle > patience {
            // Stuck or wandering: go on from the best one
            cur = shared.best.lock().unwrap().last().unwrap().clone();
            idle = 0;
        }
        let total: f64 = (0..TOOLS).filter(|&t| allowed(t)).map(|t| worth[t]).sum();
        let mut roll = me.rng.gen_f64() * total;
        let mut tool = 0;
        for t in (0..TOOLS).filter(|&t| allowed(t)) {
            tool = t;
            roll -= worth[t];
            if roll <= 0.0 {
                break;
            }
        }
        let mut loose = None;
        me.pace();
        let (next, tries) = match tool {
            SQUEEZE => (me.squeeze(&cur.state), 8),
            SHORTEN => {
                let (s, l) = me.shorten(&cur);
                loose = Some(l);
                (Some(s), 1)
            }
            SWAP => (me.swap(&cur.state), 5),
            REBUILD => (me.rebuild(&cur.state), 5),
            _ => (Some(me.change(&cur.state)), 3),
        };
        shared.tries[tool].fetch_add(1, Ordering::Relaxed);
        let limit = cur.score * (1.0 + accept * me.rng.gen_f64().powi(3));
        let made = next.filter(|s| me.size(s.w, s.h) <= cur.score * slack + 40.0).and_then(|s| match &loose {
            // half of the time in the new order from the start
            Some(l) if me.rng.gen_f64() < 0.5 => me.wired(s, tries, Some(l)),
            Some(_) => me.wired(s, tries, None),
            None => me.wire(s, tries),
        });
        shared.attempts.fetch_add(1, Ordering::Relaxed);
        let Some(f) = made.filter(|f| f.score <= limit) else {
            worth[tool] = (worth[tool] * 0.998).max(0.15);
            continue;
        };
        shared.wired.fetch_add(1, Ordering::Relaxed);
        if f.score < cur.score - 0.01 {
            worth[tool] = (worth[tool] + 0.2).min(2.0);
        }
        {
            let mut best = shared.best.lock().unwrap();
            let last = best.last().unwrap();
            if f.score < last.score - 0.01 {
                shared.gains.lock().unwrap().push(Gain { tool, from: sizes(last), to: sizes(&f) });
                best.push(f.clone());
                idle = 0;
            }
        }
        cur = f;
    }
    shared.add(&me);
}
