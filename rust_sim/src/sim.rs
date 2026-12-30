//! The rules. Distances on a belt are in 1/256 of a tile, as in the game: things lie 64 apart, a yellow belt moves 8 a tick.
use serde::{Deserialize, Serialize};
use std::collections::{HashMap, VecDeque};

const GAP: i32 = 64;
const TILE: i32 = 256;
const DIRS: [(i32, i32); 4] = [(0, -1), (1, 0), (0, 1), (-1, 0)];

/// What was not read from the game's data but measured in it (tools/sim_arms.py). Kept in one place, so that it can be tuned.
#[derive(Deserialize, Clone)]
#[serde(default)]
pub struct Rules {
    /// how far from the middle of the belt tile a hand starts to go for things, in tiles
    pub tile: f64,
    /// how far behind its usual place a hand may lay a thing on a belt
    pub back: i32,
    /// how close behind a thing just laid the next one may lie; it then waits until there is a whole gap again
    pub press: i32,
    /// ticks a hand that holds something waits at an empty belt for more
    pub patience: i32,
}

impl Default for Rules {
    fn default() -> Self {
        Rules { tile: 0.6, back: 64, press: 1, patience: 3 }
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]  // a program older than the description must say so, not answer without it
pub struct Spec {
    /// read only by the Python side
    #[serde(default, rename = "plan")] _plan: serde::de::IgnoredAny,
    #[serde(default, rename = "kind")] _kind: serde::de::IgnoredAny,
    #[serde(default, rename = "byproducts")] _byproducts: serde::de::IgnoredAny,
    #[serde(default, rename = "throw")] _throw: serde::de::IgnoredAny,
    #[serde(default, rename = "recipes")] _recipes: serde::de::IgnoredAny,
    /// pumps that run only while the pipes behind them hold enough
    #[serde(default)]
    gates: Vec<GateIn>,
    machines: Vec<MachineIn>,
    arms: Vec<ArmIn>,
    belts: Vec<BeltIn>,
    feeds: Vec<FeedIn>,
    exits: Vec<ExitIn>,
    #[serde(default)]
    nets: Vec<NetIn>,
    #[serde(default)]
    chests: Vec<ChestIn>,
    product: String,
    /// also say what flowed over every belt tile
    #[serde(default)]
    trace: bool,
    warmup: u32,
    measure: u32,
    /// how many ticks every perishable thing lasts; all of them turn into spoilage
    #[serde(default)]
    life: HashMap<String, f64>,
    /// ticks for which the product is not taken away after the measurement (see `World::standstill`); 0: no such test
    /// the size of a stack of everything that is made: a machine works on until the next craft would not fit
    #[serde(default)]
    stacks: HashMap<String, f64>,
    #[serde(default)]
    standstill: u32,
    #[serde(default)]
    recovery: u32,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct FuelIn { item: String, each: f64 }
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct MachineIn { x: i32, y: i32, w: i32, h: i32, speed: f64, energy: f64, prod: f64, needs: Vec<(String, f64)>, makes: Vec<(String, f64)>, #[serde(default)] drinks: Vec<(Vec<usize>, f64)>, #[serde(default)] pours: Vec<(Vec<usize>, f64)>,
    /// how much of each of `pours` the bonus of productivity does not give: a fluid that only went through
    #[serde(default)] back: Vec<f64>, gives: Option<f64>,
    /// how much of each of `makes` the bonus does not give: the uranium that only went round (as `back` for fluids)
    #[serde(default)] kept: Vec<f64>,
    /// how much of each of `needs` lies in the machine at the start
    #[serde(default)] start: Vec<u32>, #[serde(default)] fuel: Option<FuelIn>,
    /// a rocket silo: parts for one rocket, ticks from one rocket to the next, ticks until it is shut after a start
    #[serde(default)] rocket: Option<(f64, f64, f64)>,
    /// arms take what it has been given (a lab hands packs to the next one)
    #[serde(default)] shares: bool }
/// A chest. `holds` is always there (robots or the player fill it), `wants` comes from the chests that offer the thing,
/// and with `away` robots carry off everything that is not in `keep`: an exit.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct ChestIn { x: i32, y: i32, slots: u32, #[serde(default)] holds: Vec<(String, u32)>, #[serde(default)] wants: Vec<(String, u32)>,
    #[serde(default)] offers: Vec<String>, #[serde(default)] away: bool, #[serde(default)] keep: Vec<String> }
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct NetIn { volume: f64, source: bool, sink: bool, /** poured in once by hand */ #[serde(default)] start: f64 }
/// Moves up to `rate` a tick from one network to another while the first holds more than `above`.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct GateIn { from: usize, to: usize, above: f64, rate: f64 }
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct ArmIn { x: i32, y: i32, dir: usize, reach: i32, turn: f64, stretch: f64, hand: u32, stack: u32, full: bool, #[serde(default)] filters: Vec<String>,
    /// a recycler puts things down by itself, on the near lane: which lane
    #[serde(default)] lane: Option<usize> }
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct BeltIn { x: i32, y: i32, w: i32, h: i32, dir: usize, kind: String, enter: bool, speed: i32, span: i32, name: String,
    /// splitters: the side taken from first and the side given to first (0: the tile further north or west), and the thing
    /// that goes to that second side only, everything else to the other one
    #[serde(default)] prio_in: Option<usize>, #[serde(default)] prio_out: Option<usize>, #[serde(default)] filter: Option<String> }
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct FeedIn { x: i32, y: i32, item: String, lane: usize, /** stops after so many ticks; 0: never */ #[serde(default)] until: u32, /** things on each other */ #[serde(default = "one")] stack: u32 }
fn one() -> u32 { 1 }
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct ExitIn { x: i32, y: i32, way: (i32, i32), #[serde(default)] main: bool,
    /// what is taken away here; anything else stays on the belt. Empty: everything
    #[serde(default)] takes: Vec<String> }

#[derive(Serialize)]
pub struct Report {
    /// products finished a second
    made: f64,
    /// everything that left through the exits a second
    outs: HashMap<String, f64>,
    /// share of the time every machine worked
    working: Vec<f64>,
    /// crafts every machine finished in the measured time
    crafts: Vec<f64>,
    /// things every arm laid down a second
    moved: Vec<f64>,
    /// with `trace`: x, y, things a second on the left and the right lane, and what lies on both at the end
    flow: Vec<(i32, i32, f64, f64, Vec<String>, Vec<String>)>,
    /// with `trace`: x, y, lane, thing and how many a second of it left that lane
    #[serde(skip_serializing_if = "Vec::is_empty")]
    tally: Vec<(i32, i32, usize, String, f64)>,
    /// with `trace`: the things every machine that stands at the end still waits for
    #[serde(skip_serializing_if = "Vec::is_empty")]
    lacks: Vec<Vec<String>>,
    /// something in the layout the simulator cannot say: the numbers above are not to be trusted
    #[serde(skip_serializing_if = "Option::is_none")]
    error: Option<&'static str>,
    /// the same once more after a standstill
    #[serde(skip_serializing_if = "Option::is_none")]
    after: Option<After>,
}
#[derive(Serialize)]
struct After { made: f64, outs: HashMap<String, f64>, working: Vec<f64> }

type Item = u16;
#[derive(Clone, Copy)]
struct Thing { at: i32, item: Item, n: u32, id: u32, moved: i32, dies: f64 }

#[derive(Clone, Copy, PartialEq)]
enum Next { End, /** which of `doors` it leaves by */ Out(usize), Lane(usize, i32), Split(usize) }

/// One lane of a splitter: where its two halves lead, and whose turn it is. `lanes`: that lane of both halves, which are
/// served in turn, so that two full belts that share one way out each get half of it.
struct Split { ways: [Next; 2], out: usize, lanes: [usize; 2], into: usize, prio_in: Option<usize>, prio_out: Option<usize>, filter: Option<Item>,
    /// while measuring: which ways got something, the first thing that went through, and whether there were more kinds
    gave: [bool; 2], kind: Option<Item>, mixed: bool }

struct Lane { passed: u64, len: i32, speed: i32, next: Next, things: VecDeque<Thing> }

impl Lane {
    /// Is there room for a thing at `at`? A whole gap ahead; behind it `press` is enough, the next one then waits
    fn room(&self, at: i32, press: i32) -> bool {
        self.things.iter().all(|t| if t.at >= at { t.at - at >= GAP } else { at - t.at >= press })
    }
    /// Where a thing from the side goes: a whole gap from the one behind when the gap in front allows it. Else that one
    /// would wait for it, and two half full lanes that join on one would not fill it (measured: they fill it in the game)
    fn spaced(&self, at: i32) -> i32 {
        let Some(behind) = self.things.iter().find(|t| t.at < at) else { return at };
        let most = self.things.iter().rev().find(|t| t.at >= at).map_or(i32::MAX, |t| t.at - GAP);
        (behind.at + GAP).min(most).max(at)
    }
    fn put(&mut self, t: Thing) {
        let i = self.things.iter().position(|o| o.at < t.at).unwrap_or(self.things.len());
        self.things.insert(i, t);
    }
}

/// Pipes that touch: one tank for all of them.
struct Net { volume: f64, has: f64, source: bool, sink: bool }

/// A fluid a machine drinks or pours: the pipes it hangs on, how much for one craft, and what is in the machine.
struct Tank { nets: Vec<usize>, amount: f64, back: f64, has: f64 }

/// What a machine burns: how much of one piece goes in a tick of work, how many wait, and what is left of the one that burns.
struct Fuel { item: Item, each: f64, n: u32, dies: f64, left: f64 }

/// `stuck`: ingredients that spoiled while the product still lay in its slot, they stay where they were. `waste`: spoilage in
/// the slot of the product; a finished craft waits for that slot (`held`). `burnt`: spoiled fuel, it is in nobody's way.
#[derive(Default)]
struct Rot { have: Vec<f64>, made: Vec<f64>, stuck: Vec<u32>, waste: u32, burnt: u32, held: bool, part: f64 }

/// Parts stay in the silo and it works on while a rocket leaves, up to the parts of the next one. `ready`: when that one
/// can start, known once it is full.
struct Rocket { need: f64, cycle: f64, closed: f64, parts: f64, last: f64, ready: Option<f64> }

impl Rocket {
    fn launch(&mut self, now: f64) {
        if self.parts < self.need { return }
        let since = now - self.last;
        // full while the doors are closing: a moment more is lost (see `catalog.silo_rate`)
        let wait = if since <= self.cycle { self.cycle } else if since < self.closed { (since * 1.05).min(self.closed) } else { since };
        let at = *self.ready.get_or_insert(self.last + wait);
        if now >= at { self.parts -= self.need; self.last = now; self.ready = None }
    }
}

struct Machine { shares: bool, rocket: Option<Rocket>, rot: Rot, fuel: Option<Fuel>, drinks: Vec<Tank>, pours: Vec<Tank>, ticks: f64, prod: f64, needs: Vec<(Item, u32)>, makes: Vec<(Item, f64)>, kept: Vec<f64>, room: Vec<f64>, have: Vec<u32>, made: Vec<f64>, limit: u32, left: f64, busy: bool, bonus: f64, crafts: f64, bonus_crafts: f64, worked: u32 }

#[derive(Clone, Copy, PartialEq)]
enum End { Nothing, Machine(usize), Belt([usize; 2]), Chest(usize) }

struct Heap { item: Item, n: u32, dies: f64 }
/// `wants`: thing, how many it asks for, and the chests it may come from.
struct Chest { slots: u32, has: Vec<Heap>, holds: Vec<(Item, u32)>, wants: Vec<(Item, u32, Vec<usize>)>, away: bool, keep: Vec<Item> }

impl Chest {
    fn count(&self, item: Item) -> u32 { self.has.iter().find(|h| h.item == item).map_or(0, |h| h.n) }
    /// Does a robot carry this off?
    fn leaves(&self, item: Item) -> bool { self.away && !self.keep.contains(&item) }
    /// How many more of this fit in its slots. What robots carry off takes no room, but it needs a slot to get in:
    /// a chest filled up with what stays takes nothing more (measured in the game).
    fn room(&self, item: Item, stack: &[u32]) -> u32 {
        let used: u32 = self.has.iter().filter(|h| h.item != item && !self.leaves(h.item)).map(|h| h.n.div_ceil(stack[h.item as usize])).sum();
        if self.leaves(item) { return if used < self.slots { u32::MAX } else { 0 } }
        (self.slots.saturating_sub(used) as u64 * stack[item as usize] as u64).min(u32::MAX as u64).saturating_sub(self.count(item) as u64) as u32
    }
    fn add(&mut self, item: Item, n: u32, dies: f64) {
        match self.has.iter_mut().find(|h| h.item == item) {
            Some(h) => { h.dies = mean(h.n as f64, h.dies, n as f64, dies); h.n += n }
            None => self.has.push(Heap { item, n, dies }),
        }
    }
}
#[derive(Clone, Copy, PartialEq)]
enum Phase { Take, Give }
struct Arm {
    from: End, to: End, lane: usize, lay_at: i32, hand: u32, stack: u32, moved: u32, full: bool, phase: Phase, item: Item, n: u32, wait: i32,
    /// where the hand is: turns away from the side it takes from, and tiles from the arm
    angle: f64, out: f64, turn: f64, stretch: f64, reach: f64,
    /// the belt it takes from, seen from the arm: its middle, the way it runs and its left side (ahead, aside)
    belt: Option<([f64; 2], [f64; 2], [f64; 2])>,
    /// on a bend: the way the things come in, seen from the arm
    bend: Option<[f64; 2]>,
    /// the part of that tile that is above the ground
    open: (i32, i32),
    /// the lanes of the second half of a splitter's tile
    beyond: Option<[usize; 2]>,
    chased: Option<u32>,
    filters: Vec<Item>, dies: f64,
}

/// The end of life of a heap after `n` more came to `have`: the game takes the mean.
fn mean(have: f64, dies: f64, n: f64, other: f64) -> f64 {
    if have <= 0.0 || dies == other { other } else { (have * dies + n * other) / (have + n) }
}

impl Machine {
    /// A craft is over (`done`), or the bonus is full (`extra`), or both: its products, as far spoiled as the ingredients were on the whole.
    fn finish(&mut self, done: bool, extra: bool, now: f64, life: &[f64]) {
        let times = done as u32 as f64 + extra as u32 as f64;
        if let Some(r) = &mut self.rocket { r.parts += times }
        for (k, (i, a)) in self.makes.iter().enumerate() {
            if self.rocket.is_some() { break }
            let added = (a * times - if extra { self.kept[k] } else { 0.0 }).max(0.0);
            let life = life[*i as usize];
            if life.is_finite() && added > 0.0 { self.rot.made[k] = mean(self.made[k], self.rot.made[k], added, now + life * (1.0 - self.rot.part)) }
            self.made[k] += added;
        }
        for t in &mut self.pours { t.has += (t.amount * times - if extra { t.back } else { 0.0 }).max(0.0) }
    }
    /// How far the ingredients of the next craft are spoiled, 0 to 1.
    fn age(&self, now: f64, life: &[f64]) -> f64 {
        let (mut sum, mut n) = (0.0, 0.0);
        for ((i, a), dies) in self.needs.iter().zip(&self.rot.have) {
            let life = life[*i as usize];
            if life.is_finite() { sum += *a as f64 * (1.0 - (dies - now) / life); n += *a as f64 }
        }
        if n > 0.0 { (sum / n).clamp(0.0, 1.0) } else { 0.0 }
    }
    fn empty(&self) -> bool { self.made.is_empty() || self.made.iter().any(|n| *n < 1.0) }
    fn spoil(&mut self, now: f64) {
        for k in 0..self.made.len() {
            if self.rot.made[k] <= now && self.made[k] >= 1.0 {
                self.rot.waste += self.made[k] as u32;
                self.made[k] = self.made[k].fract();
            }
        }
        for k in 0..self.have.len() {
            if self.rot.have[k] <= now && self.have[k] > 0 { self.rot.stuck[k] += self.have[k]; self.have[k] = 0 }
            // with a fluid as its only product there is no slot to wait for: the game puts it aside, where arms find it
            if self.rot.stuck[k] > 0 && self.empty() { *(if self.made.is_empty() { &mut self.rot.burnt } else { &mut self.rot.waste }) += self.rot.stuck[k]; self.rot.stuck[k] = 0 }
        }
        if let Some(f) = &mut self.fuel { if f.dies <= now && f.n > 0 { self.rot.burnt += f.n; f.n = 0 } }
    }
    /// Everything perishable gets to a thousandth of its life.
    fn age_all(&mut self, now: f64, life: &[f64]) {
        for ((i, _), d) in self.needs.iter().zip(&mut self.rot.have) { *d = now + life[*i as usize] * 0.001 }
        for ((i, _), d) in self.makes.iter().zip(&mut self.rot.made) { *d = now + life[*i as usize] * 0.001 }
        if let Some(f) = &mut self.fuel { f.dies = now + life[f.item as usize] * 0.001 }
    }
}

impl Arm {
    /// One tick towards a place. True: it gets there with this tick.
    fn go(&mut self, angle: f64, out: f64) -> bool {
        let mut d = angle - self.angle;
        if d > 0.5 { d -= 1.0 } else if d < -0.5 { d += 1.0 }
        let r = out - self.out;
        self.angle += d.clamp(-self.turn, self.turn);
        self.out += r.clamp(-self.stretch, self.stretch);
        if self.angle > 0.5 + 1e-9 { self.angle -= 1.0 } else if self.angle < -0.5 - 1e-9 { self.angle += 1.0 }
        d.abs() <= self.turn + 1e-9 && r.abs() <= self.stretch + 1e-9
    }
    /// One tick towards a place; less than a tick away counts as there, and then the hand is exactly there.
    fn arrive(&mut self, angle: f64, out: f64) -> bool {
        self.go(angle, out);
        let there = self.there(angle, out);
        if there { self.angle = angle; self.out = out }
        there
    }
    /// Is it there with one more tick?
    fn there(&self, angle: f64, out: f64) -> bool {
        let d = (angle - self.angle).abs();
        d.min(1.0 - d) <= self.turn + 1e-9 && (out - self.out).abs() <= self.stretch + 1e-9
    }
    /// Do its filters let it take this?
    fn may(&self, item: Item) -> bool { self.filters.is_empty() || self.filters.contains(&item) }
    fn place(&self, lane: usize, at: f64) -> [f64; 2] {
        let (mid, along, left) = self.belt.unwrap();
        let side = if lane % 2 == 0 { 0.234 } else { -0.234 };
        if let Some(from) = self.bend {
            // a quarter of a circle around the inner corner; in a right turn the left lane is the outer one
            let right = left[0] * from[0] + left[1] * from[1] > 0.0;
            let r = 0.5 + if right { side } else { -side };
            let (sin, cos) = (at / 256.0 * std::f64::consts::FRAC_PI_2).sin_cos();
            return [0, 1].map(|i| mid[i] + 0.5 * (along[i] - from[i]) - along[i] * r * cos + from[i] * r * sin);
        }
        [mid[0] + along[0] * (at / 256.0 - 0.5) + left[0] * side, mid[1] + along[1] * (at / 256.0 - 0.5) + left[1] * side]
    }
    fn hand_at(&self) -> [f64; 2] {
        let a = self.angle * std::f64::consts::TAU;
        [self.out * a.cos(), self.out * a.sin()]
    }
}

pub fn run(spec: &Spec, rules: &Rules) -> Report {
    World::new(spec, rules).go(spec)
}

struct World<'a> { doors: Vec<(bool, Vec<Item>)>, turns: Vec<usize>, shares: Vec<bool>, chests: Vec<Chest>, stack: Vec<u32>, product: Item, lanes: Vec<Lane>, order: Vec<usize>, machines: Vec<Machine>, nets: Vec<Net>, gates: &'a [GateIn], names: Vec<String>, arms: Vec<Arm>, feeds: Vec<(usize, Item, f64, u32)>, splits: Vec<Split>, tally: HashMap<(usize, Item), u64>, trace: bool, out: HashMap<Item, u64>, counting: bool, now: f64, shut: bool, rots: bool, life: Vec<f64>, waste: Item, new_id: u32, rules: &'a Rules }

impl<'a> World<'a> {
    fn new(spec: &'a Spec, rules: &'a Rules) -> Self {
        let mut names: HashMap<String, Item> = HashMap::new();
        let mut id = |s: &str| { let n = names.len() as Item; *names.entry(s.to_string()).or_insert(n) };
        let waste = id("spoilage");
        // ---- belts: two lanes for every tile, left 0 and right 1
        let mut tile: HashMap<(i32, i32), usize> = HashMap::new();
        let mut tiles: Vec<((i32, i32), usize)> = vec![];
        for (b, e) in spec.belts.iter().enumerate() {
            for x in e.x..e.x + e.w { for y in e.y..e.y + e.h { tile.insert((x, y), tiles.len()); tiles.push(((x, y), b)); } }
        }
        let belt = |t: usize| &spec.belts[tiles[t].1];
        // tile -> the tile its belt runs into, and how long the way there is under the ground
        let ahead: Vec<Option<(usize, i32)>> = (0..tiles.len()).map(|t| {
            let (e, (x, y)) = (belt(t), tiles[t].0);
            let (dx, dy) = DIRS[e.dir];
            if e.kind == "under" && e.enter {
                return (1..=e.span).find_map(|k| {
                    let n = *tile.get(&(x + dx * k, y + dy * k))?;
                    let o = belt(n);
                    (o.name == e.name && o.dir == e.dir).then_some((n, k, o.enter))
                }).filter(|f| !f.2).map(|(n, k, _)| (n, (k - 1) * TILE));
            }
            let n = *tile.get(&(x + dx, y + dy))?;
            let o = belt(n);
            let turn = (o.dir + 4 - e.dir) % 4;
            let ok = match o.kind.as_str() { "splitter" => turn == 0, "under" if !o.enter => turn % 2 == 1, _ => turn != 2 };
            ok.then_some((n, 0))
        }).collect();
        let mut behind = vec![false; tiles.len()];
        let mut beside = vec![0; tiles.len()];
        for t in 0..tiles.len() { if let Some((n, _)) = ahead[t] { if belt(n).dir == belt(t).dir { behind[n] = true } else { beside[n] += 1 } } }
        // An entry is fed from behind: it stays straight whatever comes in from its side
        for f in &spec.feeds { if let Some(&t) = tile.get(&(f.x, f.y)) { if f.lane == 0 { behind[t] = true } } }
        let curve = |n: usize| belt(n).kind == "belt" && !behind[n] && beside[n] == 1;
        let mut lanes: Vec<Lane> = vec![];
        let mut splits: Vec<Split> = vec![];
        for t in 0..tiles.len() {
            let e = belt(t);
            for lane in 0..2usize {
                let mut len = TILE;
                if curve(t) {
                    // the lane on the inner side of a bend is shorter
                    let from = (0..tiles.len()).find(|&s| ahead[s].is_some_and(|a| a.0 == t)).unwrap();
                    let right = (e.dir + 4 - belt(from).dir) % 4 == 1;
                    len = if (lane == 1) == right { 106 } else { 295 };
                }
                let way = |t: usize| -> Next {
                    let Some((n, _)) = ahead[t] else { return Next::End };
                    let o = belt(n);
                    let turn = (o.dir + 4 - belt(t).dir) % 4;
                    if turn == 0 { return Next::Lane(2 * n + lane, 0) }
                    // coming from the side: the near lane, right when the other belt turns right
                    let near = if turn == 1 { 1 } else { 0 };
                    let at = if (lane == 0) == (turn == 1) { 60 } else { 188 };
                    if o.kind == "under" {
                        let tail = if turn == 1 { 0 } else { 1 };
                        let open = if o.enter { tail } else { 1 - tail };
                        return if lane == open { Next::Lane(2 * n + near, at) } else { Next::End };
                    }
                    if curve(n) { Next::Lane(2 * n + lane, 0) } else { Next::Lane(2 * n + near, at) }
                };
                if let Some((_, under)) = ahead[t] { len += under }
                let mut next = way(t);
                if e.kind == "splitter" {
                    let other = tile[&(e.x + (tiles[t].0 .0 == e.x) as i32 * (e.w - 1), e.y + (tiles[t].0 .1 == e.y) as i32 * (e.h - 1))];
                    let (a, b) = (t.min(other), t.max(other));
                    // both halves share one switch for every lane
                    if t == a {
                        let filter = e.filter.as_deref().map(&mut id);
                        splits.push(Split { ways: [way(a), way(b)], out: 0, lanes: [2 * a + lane, 2 * b + lane], into: 0, prio_in: e.prio_in, prio_out: e.prio_out, filter, gave: [false; 2], kind: None, mixed: false });
                        next = Next::Split(splits.len() - 1)
                    }
                    else { next = match lanes[2 * a + lane].next { Next::Split(s) => Next::Split(s), n => n } }
                }
                lanes.push(Lane { passed: 0, len, speed: e.speed, next, things: VecDeque::new() });
            }
        }
        // A splitter changes sides in the middle of its tile: the second half of the tile is a lane of its own, so that an
        // arm finds things on a side that nothing comes in on
        let mut beyond: HashMap<usize, [usize; 2]> = HashMap::new();
        for t in (0..tiles.len()).filter(|&t| belt(t).kind == "splitter") {
            for lane in 0..2 {
                let Next::Split(s) = lanes[2 * t + lane].next else { continue };
                let side = splits[s].lanes.iter().position(|&l| l == 2 * t + lane).unwrap();
                let half = lanes.len();
                lanes[2 * t + lane].len = TILE / 2;
                lanes.push(Lane { passed: 0, len: TILE / 2, speed: belt(t).speed, next: splits[s].ways[side], things: VecDeque::new() });
                splits[s].ways[side] = Next::Lane(half, 0);
                beyond.entry(t).or_insert([half; 2])[lane] = half;
            }
        }
        let mut doors: Vec<(bool, Vec<Item>)> = vec![];
        for x in &spec.exits {
            let door = doors.len();
            doors.push((x.main, x.takes.iter().map(|n| id(n)).collect()));
            if let Some(&t) = tile.get(&(x.x, x.y)) {
                if DIRS[belt(t).dir] == x.way { for l in 0..2 { let l = beyond.get(&t).map_or(2 * t + l, |b| b[l]); lanes[l].next = Next::Out(door) } }
            }
        }
        let mut feeds = vec![];
        for f in &spec.feeds {
            if let Some(&t) = tile.get(&(f.x, f.y)) {
                let (item, until) = (id(&f.item), if f.until > 0 { f.until as f64 } else { f64::INFINITY });
                if f.lane > 0 { feeds.push((2 * t + f.lane - 1, item, until, f.stack)); continue }
                // The loader stands behind the entry: things ride in from there, they do not appear under a hand at the first tile
                for l in 2 * t..2 * t + 2 {
                    lanes.push(Lane { passed: 0, len: TILE, speed: lanes[l].speed, next: Next::Lane(l, 0), things: VecDeque::new() });
                    feeds.push((lanes.len() - 1, item, until, f.stack));
                }
            }
        }
        // downstream first, so that a full belt moves as one; the two halves of a splitter come together
        let mut order = vec![];
        let mut state = vec![0u8; lanes.len()];
        let first = |l: usize| match lanes[l].next { Next::Split(s) => splits[s].lanes[0], _ => l };
        for start in 0..lanes.len() {
            let mut stack = vec![(first(start), false)];
            while let Some((l, done)) = stack.pop() {
                if done { order.push(l); continue }
                if state[l] != 0 { continue }
                state[l] = 1;
                stack.push((l, true));
                match lanes[l].next {
                    Next::Lane(n, _) => stack.push((first(n), false)),
                    Next::Split(s) => for n in splits[s].ways { if let Next::Lane(n, _) = n { stack.push((first(n), false)) } },
                    _ => {}
                }
            }
        }
        // ---- machines
        let mut at: HashMap<(i32, i32), usize> = HashMap::new();
        let machines: Vec<Machine> = spec.machines.iter().enumerate().map(|(i, m)| {
            for x in m.x..m.x + m.w { for y in m.y..m.y + m.h { at.insert((x, y), i); } }
            let ticks = m.energy * 60.0 / m.speed;
            // utility-constants.lua: the crafts one swing of an arm can last for, and one more
            let limit = ((1.166 * 60.0 / ticks).ceil() as u32 + 1).clamp(2, 100);
            let tanks = |l: &Vec<(Vec<usize>, f64)>, back: &[f64]| l.iter().enumerate().map(|(k, (n, a))| Tank { nets: n.clone(), amount: *a, back: back.get(k).copied().unwrap_or(0.0), has: 0.0 }).collect();
            Machine {
                rocket: m.rocket.map(|(need, cycle, closed)| Rocket { need, cycle, closed, parts: 0.0, last: -1e12, ready: None }),
                rot: Rot { have: vec![f64::INFINITY; m.needs.len()], made: vec![f64::INFINITY; m.makes.len()], stuck: vec![0; m.needs.len()], ..Rot::default() },
                fuel: m.fuel.as_ref().map(|f| Fuel { item: id(&f.item), each: f.each, n: 0, dies: f64::INFINITY, left: 0.0 }),
                drinks: tanks(&m.drinks, &[]), pours: tanks(&m.pours, &m.back), ticks, prod: m.prod, needs: m.needs.iter().map(|(n, a)| (id(n), a.round() as u32)).collect(), makes: m.makes.iter().map(|(n, a)| (id(n), *a)).collect(),
                room: m.makes.iter().map(|(n, a)| { let a = a.max(1.0); spec.stacks.get(n).map_or(a * limit as f64, |s| s.max(a) - a + 1e-9) }).collect(),
                shares: m.shares,
                kept: (0..m.makes.len()).map(|k| m.kept.get(k).copied().unwrap_or(0.0)).collect(),
                have: (0..m.needs.len()).map(|k| m.start.get(k).copied().unwrap_or(0)).collect(), made: vec![0.0; m.makes.len()], limit, left: 0.0, busy: false, bonus: 0.0, crafts: 0.0, bonus_crafts: 0.0, worked: 0,
            }
        }).collect();
        // ---- chests
        let mut boxed: HashMap<(i32, i32), usize> = HashMap::new();
        let product = if spec.chests.is_empty() { 0 } else { id(&spec.product) };
        let chests: Vec<Chest> = spec.chests.iter().enumerate().map(|(i, c)| {
            boxed.insert((c.x, c.y), i);
            let offered = |name: &String| (0..spec.chests.len()).filter(|&j| j != i && spec.chests[j].offers.contains(name)).collect();
            Chest {
                slots: c.slots, has: vec![], holds: c.holds.iter().map(|(n, k)| (id(n), *k)).collect(),
                wants: c.wants.iter().map(|(n, k)| (id(n), *k, offered(n))).collect(), away: c.away, keep: c.keep.iter().map(|n| id(n)).collect(),
            }
        }).collect();
        let find = |x: i32, y: i32| match (at.get(&(x, y)), tile.get(&(x, y))) {
            (Some(&m), _) => End::Machine(m),
            (_, Some(&t)) => End::Belt([2 * t, 2 * t + 1]),
            _ => boxed.get(&(x, y)).map_or(End::Nothing, |&c| End::Chest(c)),
        };
        let arms: Vec<Arm> = spec.arms.iter().map(|a| {
            let (dx, dy) = DIRS[a.dir];
            let to = find(a.x - dx * a.reach, a.y - dy * a.reach);
            let from = find(a.x + dx * a.reach, a.y + dy * a.reach);
            let (mut lane, mut lay_at) = (0, 128);
            if let End::Belt(l) = to {
                // the far lane; the right one when the belt runs along the arm. The hand goes 0.2 past the middle of the tile
                let turn = (belt(l[0] / 2).dir + 4 - (a.dir + 2) % 4) % 4;
                lane = l[if turn == 1 { 0 } else { 1 }];
                lay_at = match turn { 0 => 179, 2 => 77, _ => 128 };
                if let Some(side) = a.lane { lane = l[side % 2]; lay_at = 128 }
                if curve(l[0] / 2) { lay_at = lay_at * lanes[lane].len.min(295) / TILE }
            }
            let seen = |v: (i32, i32)| [(v.0 * dx + v.1 * dy) as f64, (v.1 * dx - v.0 * dy) as f64];
            let mut open = (0, 256);
            let bend = match from {
                End::Belt(l) if curve(l[0] / 2) => (0..tiles.len()).find(|&s| ahead[s].is_some_and(|a| a.0 == l[0] / 2)).map(|s| seen(DIRS[belt(s).dir])),
                _ => None,
            };
            let belt_seen = if let End::Belt(l) = from {
                let e = belt(l[0] / 2);
                if e.kind == "under" { open = if e.enter { (0, 128) } else { (128, 256) } }
                let d = DIRS[e.dir];
                Some(([a.reach as f64, 0.0], seen(d), seen((d.1, -d.0))))
            } else { None };
            let beyond = if let End::Belt(l) = from { beyond.get(&(l[0] / 2)).copied() } else { None };
            Arm {
                beyond, from, to, lane, lay_at, hand: a.hand, stack: a.stack, moved: 0, full: a.full, phase: Phase::Take, item: 0, n: 0, wait: 0,
                angle: 0.0, out: a.reach as f64, turn: a.turn, stretch: a.stretch, reach: a.reach as f64, belt: belt_seen, bend, open, chased: None,
                filters: a.filters.iter().map(|f| id(f)).collect(), dies: f64::INFINITY,
            }
        }).collect();
        // chests, machines that an arm empties into a chest, and belt tiles shared by multiple arms: take in turns (see `arms`)
        let stored: Vec<usize> = arms.iter().filter_map(|a| match (a.from, a.to) { (End::Machine(m), End::Chest(_)) => Some(m), _ => None }).collect();
        let mut belt_takers: HashMap<usize, usize> = HashMap::new();
        for a in &arms {
            if let End::Belt(ls) = a.from { *belt_takers.entry(ls[0]).or_insert(0) += 1 }
        }
        let shares = arms.iter().map(|a| match a.from {
            End::Machine(m) => stored.contains(&m),
            End::Chest(_) => true,
            End::Belt(ls) => belt_takers.get(&ls[0]).copied().unwrap_or(0) > 1,
            End::Nothing => false,
        }).collect();
        let turns = (0..arms.len()).collect();
        let nets = spec.nets.iter().map(|n| Net { volume: n.volume, has: n.start.min(n.volume), source: n.source, sink: n.sink }).collect();
        let mut list = vec![String::new(); names.len()];
        for (n, i) in names { list[i as usize] = n }
        let life: Vec<f64> = list.iter().map(|n| spec.life.get(n).copied().unwrap_or(f64::INFINITY)).collect();
        let stack = list.iter().map(|n| spec.stacks.get(n).map_or(50, |s| (*s as u32).max(1))).collect();
        World { doors, turns, shares, chests, stack, product, now: 0.0, shut: false, rots: !spec.life.is_empty(), life, waste, lanes, order, machines, nets, gates: &spec.gates, names: list, arms, feeds, splits, tally: HashMap::new(), trace: spec.trace, out: HashMap::new(), counting: false, new_id: 0, rules }
    }

    fn enter(&mut self, to: Next, over: i32, t: Thing) -> bool {
        match to {
            Next::End | Next::Split(_) => false,
            Next::Out(door) => { let (main, takes) = &self.doors[door]; if (*main && self.shut) || (!takes.is_empty() && !takes.contains(&t.item)) { return false } if self.counting { *self.out.entry(t.item).or_insert(0) += t.n as u64 } true }
            Next::Lane(n, at) => {
                // from behind it closes up to the last thing; from the side it needs its own place
                let (at, ok) = if at == 0 {
                    let at = self.lanes[n].things.back().map_or(over, |t| over.min(t.at - GAP));
                    (at, at >= 0)
                } else {
                    let at = at + over;
                    let clear = match self.lanes[n].next {
                        Next::Lane(m, 0) => self.lanes[m].things.back().map_or(true, |t| self.lanes[n].len + t.at - at >= GAP),
                        _ => true,
                    };
                    let ok = clear && self.lanes[n].room(at, self.rules.press);
                    (if ok { self.lanes[n].spaced(at) } else { at }, ok)
                };
                let moved = self.lanes[n].speed;
                if ok { self.lanes[n].put(Thing { at, moved, ..t }) }
                ok
            }
        }
    }

    fn belts(&mut self) {
        for k in 0..self.order.len() {
            let l = self.order[k];
            let Next::Split(s) = self.lanes[l].next else { self.lane(l); continue };
            // the half whose turn it is goes first; when it gives, the other one has the next turn
            let Split { lanes, into, prio_in, .. } = self.splits[s];
            let turn = prio_in.unwrap_or(into);
            let first = self.lane(lanes[turn]);
            let second = self.lane(lanes[1 - turn]);
            if first { self.splits[s].into = 1 - turn } else if second { self.splits[s].into = turn }
        }
        for k in 0..self.feeds.len() {
            let (l, item, until, n) = self.feeds[k];
            if self.now >= until { continue }
            let at = self.lanes[l].things.back().map_or(self.lanes[l].speed - 1, |t| (t.at - GAP).min(self.lanes[l].speed - 1));
            self.new_id += 1;
            if at >= 0 { self.lanes[l].things.push_back(Thing { at, item, n, id: self.new_id, moved: 0, dies: self.now + self.life[item as usize] }) }
        }
    }

    /// From a splitter to one of its ways out.
    fn part(&mut self, s: usize, over: i32, t: Thing) -> bool {
        let Split { ways, out, prio_out, filter, .. } = self.splits[s];
        if let (Some(item), Some(side)) = (filter, prio_out) { return self.enter(ways[if t.item == item { side } else { 1 - side }], over, t) }
        let first = prio_out.unwrap_or(out);
        let way = if self.enter(ways[first], over, t) { self.splits[s].out = 1 - first; first }
        else if self.enter(ways[1 - first], over, t) { 1 - first }
        else { return false };
        if self.counting {
            let s = &mut self.splits[s];
            s.gave[way] = true;
            s.mixed |= s.kind.is_some_and(|k| k != t.item);
            s.kind = Some(t.item);
        }
        true
    }

    /// One tick of one lane. True: something left it.
    fn lane(&mut self, l: usize) -> bool {
        let (len, speed, next) = (self.lanes[l].len, self.lanes[l].speed, self.lanes[l].next);
        let mut left = false;
        // the first thing may leave
        while let Some(&t) = self.lanes[l].things.front() {
            let at = t.at + speed;
            if at < len { break }
            let gone = match next {
                Next::Split(s) => self.part(s, at - len, t),
                n => self.enter(n, at - len, t),
            };
            if !gone { break }
            left = true;
            if self.counting {
                self.lanes[l].passed += t.n as u64;
                if self.trace { *self.tally.entry((l, t.item)).or_insert(0) += t.n as u64 }
            }
            self.lanes[l].things.pop_front();
        }
        // How far the first thing can go: up to the end, or up to the last thing on the next belt
        let mut most = len - 1;
        if let Next::Lane(n, 0) = next { if let Some(last) = self.lanes[n].things.back() { most = most.min(len + last.at - GAP) } }
        let (rots, now, waste) = (self.rots, self.now, self.waste);
        for t in self.lanes[l].things.iter_mut() {
            if rots && t.dies <= now { t.item = waste; t.dies = f64::INFINITY }
            let to = (t.at + speed).min(most.max(t.at));
            t.moved = to - t.at;
            t.at = to;
            most = t.at - GAP;
        }
        left
    }

    fn craft(&mut self) {
        for m in &mut self.machines {
            if self.rots { m.spoil(self.now) }
            if let Some(r) = &mut m.rocket { r.launch(self.now) }
            let mut time = 1.0f64;
            let mut worked = false;
            while time > 1e-9 {
                if m.rot.held {
                    if m.rot.waste > 0 { break }
                    m.finish(true, false, self.now, &self.life);
                    m.rot.held = false;
                    m.busy = false;
                    if self.counting { m.crafts += 1.0 }
                }
                if !m.busy {
                    let full = m.room.iter().zip(&m.made).any(|(room, have)| have.floor() >= *room);
                    let full = full || m.rocket.as_ref().is_some_and(|r| r.parts >= r.need);
                    let full = full || m.pours.iter().any(|t| t.has >= t.amount * m.limit as f64);
                    if full || m.drinks.iter().any(|t| t.has < t.amount - 1e-6) || m.needs.iter().zip(&m.have).any(|((_, a), h)| h < a) { break }
                    if self.rots { m.rot.part = m.age(self.now, &self.life) }
                    for ((_, a), h) in m.needs.iter().zip(&mut m.have) { *h -= a }
                    for t in &mut m.drinks { t.has -= t.amount }
                    m.busy = true;
                    m.left = m.ticks;
                }
                if let Some(f) = &mut m.fuel {
                    if f.left <= 0.0 {
                        if f.n == 0 { break }
                        f.n -= 1;
                        f.left += 1.0;
                    }
                }
                worked = true;
                // the bar for the bonus runs along with the work, and gives its thing the moment it is full
                let mut step = time.min(m.left);
                let mut extra = false;
                if m.prod > 0.0 {
                    let until = (1.0 - m.bonus) * m.ticks / m.prod;
                    if until <= step + 1e-9 { step = until.min(step); extra = true }
                    m.bonus += m.prod * step / m.ticks;
                    if extra { m.bonus = 0.0 }
                }
                m.left -= step;
                if let Some(f) = &mut m.fuel { f.left -= step * f.each }
                time -= step;
                let mut done = m.left <= 1e-9;
                if done && m.rot.waste > 0 { m.rot.held = true; done = false }
                if done { m.busy = false }
                let times = done as u32 as f64 + extra as u32 as f64;
                if times > 0.0 {
                    m.finish(done, extra, self.now, &self.life);
                    if self.counting {
                        m.crafts += times;
                        if extra { m.bonus_crafts += 1.0 }
                    }
                }
            }
            if self.counting && worked { m.worked += 1 }
        }
    }

    /// Fluids: what was made goes into the pipes as far as there is room, then everyone takes what is missing; when there
    /// is not enough, all get the same share of what they lack.
    fn pipes(&mut self) {
        if self.nets.is_empty() { return }
        // while nothing takes the product away (`shut`), a way out for a fluid is a pipe with a dead end
        let shut = self.shut;
        for n in &mut self.nets { if n.source { n.has = n.volume } else if n.sink && !shut { n.has = 0.0 } }
        for m in &mut self.machines {
            for t in &mut m.pours {
                for &k in &t.nets {
                    let n = &mut self.nets[k];
                    let drains = n.sink && !shut;
                    let go = if drains { t.has } else { t.has.min(n.volume - n.has) }.max(0.0);
                    if !drains { n.has += go }
                    t.has -= go;
                }
            }
        }
        for g in self.gates {
            if self.nets[g.from].has <= g.above { continue }
            let to = &self.nets[g.to];
            let drains = to.sink && !shut;
            let go = if drains { g.rate } else { g.rate.min(to.volume - to.has) };
            let go = go.min(self.nets[g.from].has - g.above).max(0.0);
            self.nets[g.from].has -= go;
            if !drains { self.nets[g.to].has += go }
        }
        let mut lack = vec![0.0; self.nets.len()];
        let missing = |t: &Tank, limit: u32| (t.amount * limit as f64 - t.has).max(0.0) / t.nets.len().max(1) as f64;
        for m in &self.machines { for t in &m.drinks { for &k in &t.nets { lack[k] += missing(t, m.limit) } } }
        let share: Vec<f64> = self.nets.iter().zip(&lack).map(|(n, &l)| if n.source || l <= n.has { 1.0 } else { n.has / l }).collect();
        for m in &mut self.machines {
            for t in &mut m.drinks {
                let want = missing(t, m.limit);
                for &k in &t.nets {
                    let n = &mut self.nets[k];
                    t.has += want * share[k];
                    if !n.source { n.has = (n.has - want * share[k]).max(0.0) }
                }
            }
        }
    }

    /// How many more of this the arm may bring to where it leads (a machine takes no more once it has enough).
    fn wanted(&self, to: End, item: Item) -> bool {
        match to {
            End::Machine(m) => {
                let m = &self.machines[m];
                m.needs.iter().zip(&m.have).zip(&m.rot.stuck).any(|(((n, a), h), s)| *n == item && *h < a * m.limit && *s == 0)
                    || m.fuel.as_ref().is_some_and(|f| f.item == item && f.n < 5)
            }
            End::Belt(_) => true,
            End::Chest(c) => self.chests[c].room(item, &self.stack) > 0,
            End::Nothing => false,
        }
    }

    fn arms(&mut self) {
        let mut served: Vec<usize> = Vec::new();
        for turn in 0..self.turns.len() {
            let k = self.turns[turn];
            if self.rots && self.arms[k].n > 0 && self.arms[k].dies <= self.now {
                let a = &mut self.arms[k];
                a.item = self.waste;
                a.dies = f64::INFINITY;
                a.phase = Phase::Give;
            }
            match self.arms[k].phase {
                Phase::Take => match self.arms[k].from {
                    End::Machine(m) => {
                        let had = self.arms[k].n;
                        self.take_made(k, m);
                        if self.shares[k] && self.arms[k].n > had { served.push(k) }
                    }
                    End::Belt(ls) => {
                        let had = self.arms[k].n;
                        self.take_lying(k, ls);
                        if self.shares[k] && self.arms[k].n > had { served.push(k) }
                    }
                    End::Chest(c) => {
                        let had = self.arms[k].n;
                        self.take_stored(k, c);
                        if self.shares[k] && self.arms[k].n > had { served.push(k) }
                    }
                    End::Nothing => {}
                },
                Phase::Give => self.give(k),
            }
        }
        // who was just served waits behind the others, as in the game; else the arm into the chest would get everything
        for k in served { self.turns.retain(|&j| j != k); self.turns.push(k) }
    }

    fn take_made(&mut self, k: usize, m: usize) {
        let (to, reach) = (self.arms[k].to, self.arms[k].reach);
        if !self.arms[k].arrive(0.0, reach) { return }
        for i in 0..self.machines[m].makes.len() {
            let item = self.machines[m].makes[i].0;
            let have = self.machines[m].made[i].floor() as u32;
            let a = &self.arms[k];
            if have == 0 || !a.may(item) || (a.n > 0 && item != a.item) || !self.wanted(to, item) { continue }
            // a stack inserter takes whole stacks for a belt
            let most = if a.stack > 1 && a.hand >= a.stack && matches!(to, End::Belt(_)) { a.hand / a.stack * a.stack } else { a.hand };
            let take = have.min(most - a.n);
            self.machines[m].made[i] -= take as f64;
            let dies = self.machines[m].rot.made[i];
            let a = &mut self.arms[k];
            a.dies = mean(a.n as f64, a.dies, take as f64, dies);
            a.item = item;
            a.n += take;
            if a.n >= most || !a.full { a.phase = Phase::Give }
            return;
        }
        if self.machines[m].shares {
            for i in 0..self.machines[m].needs.len() {
                let (item, have) = (self.machines[m].needs[i].0, self.machines[m].have[i]);
                let a = &self.arms[k];
                if have == 0 || !a.may(item) || (a.n > 0 && item != a.item) || !self.wanted(to, item) { continue }
                let take = have.min(a.hand - a.n);
                self.machines[m].have[i] -= take;
                let a = &mut self.arms[k];
                a.item = item;
                a.n += take;
                if a.n >= a.hand || !a.full { a.phase = Phase::Give }
                return;
            }
        }
        // the product comes first, then what spoiled
        let (a, waste) = (&self.arms[k], self.waste);
        if !self.rots || !a.may(waste) || (a.n > 0 && a.item != waste) || !self.wanted(to, waste) { return }
        let (a, rot) = (&mut self.arms[k], &mut self.machines[m].rot);
        let heap = if rot.waste > 0 { &mut rot.waste } else { &mut rot.burnt };
        let take = (*heap).min(a.hand - a.n);
        if take == 0 { return }
        *heap -= take;
        a.item = waste;
        a.dies = f64::INFINITY;
        a.n += take;
        a.phase = Phase::Give;
    }

    fn take_stored(&mut self, k: usize, c: usize) {
        let (to, reach) = (self.arms[k].to, self.arms[k].reach);
        if !self.arms[k].arrive(0.0, reach) { return }
        for i in 0..self.chests[c].has.len() {
            let Heap { item, n: have, dies } = self.chests[c].has[i];
            let a = &self.arms[k];
            if have == 0 || !a.may(item) || (a.n > 0 && item != a.item) || !self.wanted(to, item) { continue }
            let most = if a.stack > 1 && a.hand >= a.stack && matches!(to, End::Belt(_)) { a.hand / a.stack * a.stack } else { a.hand };
            let take = have.min(most - a.n);
            self.chests[c].has[i].n -= take;
            let a = &mut self.arms[k];
            a.dies = mean(a.n as f64, a.dies, take as f64, dies);
            a.item = item;
            a.n += take;
            if a.n >= most || !a.full { a.phase = Phase::Give }
            return;
        }
    }

    /// Robots, taken as fast enough: what a chest asks for is there, what they carry off is gone.
    fn robots(&mut self) {
        for c in 0..self.chests.len() {
            if self.rots {
                let (now, waste, mut bad) = (self.now, self.waste, 0);
                for h in &mut self.chests[c].has { if h.dies <= now { bad += h.n; h.n = 0; h.dies = f64::INFINITY } }
                if bad > 0 { self.chests[c].add(waste, bad, f64::INFINITY) }
            }
            for k in 0..self.chests[c].holds.len() {
                let (item, n) = self.chests[c].holds[k];
                let have = self.chests[c].count(item);
                let dies = self.now + self.life[item as usize];
                if have < n { self.chests[c].add(item, n - have, dies) }
            }
            for k in 0..self.chests[c].wants.len() {
                let (item, n) = (self.chests[c].wants[k].0, self.chests[c].wants[k].1);
                for j in 0..self.chests[c].wants[k].2.len() {
                    let from = self.chests[c].wants[k].2[j];
                    let need = n.saturating_sub(self.chests[c].count(item));
                    let Some(h) = self.chests[from].has.iter_mut().find(|h| h.item == item) else { continue };
                    let (take, dies) = (need.min(h.n), h.dies);
                    if take == 0 { continue }
                    h.n -= take;
                    self.chests[c].add(item, take, dies);
                }
            }
        }
        for c in &mut self.chests {
            if !c.away { continue }
            for h in &mut c.has {
                if h.n == 0 || c.keep.contains(&h.item) || (self.shut && h.item == self.product) { continue }
                if self.counting { *self.out.entry(h.item).or_insert(0) += h.n as u64 }
                h.n = 0;
            }
        }
        // empty heaps go, so that an arm looks at what is there
        for c in &mut self.chests { c.has.retain(|h| h.n > 0) }
    }

    /// The place of a thing on the belt tile, if the hand may take it.
    fn spot(&self, k: usize, l: usize, t: &Thing) -> Option<i32> {
        let a = &self.arms[k];
        let len = self.lanes[l].len;
        if let Some(b) = a.beyond { return Some(if b.contains(&l) { t.at + TILE / 2 } else { t.at }) }
        let at = if len < TILE || len == 295 { t.at * TILE / len } else if a.open.0 > 0 { t.at } else { t.at };
        (at >= a.open.0 && at < a.open.1).then_some(at)
    }

    fn take_lying(&mut self, k: usize, ls: [usize; 2]) {
        // back to its usual place; only above the belt tile does the hand go for a thing
        let a = &self.arms[k];
        let (to, reach, rules) = (a.to, a.reach, self.rules.clone());
        let hand = a.hand_at();
        let above = (hand[0] - reach).abs() <= rules.tile && hand[1].abs() <= rules.tile;
        let mut seen: Vec<(usize, usize, f64, f64, [f64; 2], u32)> = Vec::new();
        // from a splitter an arm takes only what has crossed to the outputs of its side, never from the inputs (measured)
        for l in a.beyond.unwrap_or(ls) {
            for (i, t) in self.lanes[l].things.iter().enumerate() {
                let Some(at) = self.spot(k, l, t) else { continue };
                if (a.n > 0 && t.item != a.item) || !a.may(t.item) || !self.wanted(to, t.item) { continue }
                let p = a.place(l, at as f64);
                seen.push((l, i, p[1].atan2(p[0]) / std::f64::consts::TAU, (p[0] * p[0] + p[1] * p[1]).sqrt(), p, t.id));
            }
        }
        // the left lane first and the last thing on it; the hand stays with what it chose
        let kept = a.chased.and_then(|id| seen.iter().find(|x| x.5 == id));
        let target = if above { kept.or_else(|| seen.iter().min_by_key(|x| (x.0 % 2, x.0, std::cmp::Reverse(x.1)))).copied() } else { None };
        let a = &mut self.arms[k];
        a.chased = target.map(|t| t.5);
        let Some((l, i, angle, out, _, _)) = target else {
            a.go(0.0, reach);
            a.wait += 1;
            if above && a.n > 0 && !a.full && a.wait > rules.patience { a.phase = Phase::Give; a.wait = 0 }
            return;
        };
        if a.arrive(angle, out) {
            let room = a.hand - a.n;
            let t = &mut self.lanes[l].things[i];
            let (item, take, dies) = (t.item, t.n.min(room), t.dies);
            t.n -= take;
            if t.n == 0 { self.lanes[l].things.remove(i); }
            let a = &mut self.arms[k];
            a.item = item;
            a.dies = mean(a.n as f64, a.dies, take as f64, dies);
            a.n += take;
            a.wait = 0;
            a.chased = None;
            if a.n >= a.hand { a.phase = Phase::Give }
        }
    }

    fn give(&mut self, k: usize) {
        let a = &self.arms[k];
        let (item, n, to, out, lane, stack, lay_at) = (a.item, a.n, a.to, a.reach + 0.2, a.lane, a.stack, a.lay_at);
        let half = if a.angle < 0.0 { -0.5 } else { 0.5 };
        if !self.arms[k].arrive(half, out) { return }
        match to {
            End::Machine(m) => {
                let m = &mut self.machines[m];
                let dies = self.arms[k].dies;
                if let Some(i) = m.needs.iter().position(|(i, _)| *i == item) {
                    if m.rot.stuck[i] > 0 { return }
                    m.rot.have[i] = mean(m.have[i] as f64, m.rot.have[i], n as f64, dies);
                    m.have[i] += n;
                } else if let Some(f) = m.fuel.as_mut().filter(|f| f.item == item) {
                    f.dies = mean(f.n as f64, f.dies, n as f64, dies);
                    f.n += n;
                } else if item == self.waste {
                    // what spoiled in the hand goes to the slot of the product, once that is empty
                    if !m.empty() { return }
                    *(if m.made.is_empty() { &mut m.rot.burnt } else { &mut m.rot.waste }) += n;
                }
                if self.counting { self.arms[k].moved += n }
                self.arms[k].n = 0;
            }
            End::Belt(_) => {
                let (l, lay) = (lane, n.min(stack));
                let most = lay_at.min(self.lanes[l].len - 1);
                if let Some(at) = self.free(l, most) {
                    self.new_id += 1;
                    let id = self.new_id;
                    self.lanes[l].put(Thing { at, item, n: lay, id, moved: 0, dies: self.arms[k].dies });
                    if self.counting { self.arms[k].moved += lay }
                    self.arms[k].n -= lay;
                }
            }
            End::Chest(c) => {
                let put = n.min(self.chests[c].room(item, &self.stack));
                if put == 0 { return }
                self.chests[c].add(item, put, self.arms[k].dies);
                if self.counting { self.arms[k].moved += put }
                self.arms[k].n -= put;
            }
            End::Nothing => {}
        }
        // it goes back from the next tick on
        if self.arms[k].n == 0 { self.arms[k].phase = Phase::Take }
    }

    /// The furthest free place for a thing at `most` or a little behind it.
    fn free(&self, l: usize, most: i32) -> Option<i32> {
        let mut at = most;
        for t in &self.lanes[l].things {
            if t.at >= at + GAP { continue }
            if t.at <= at - self.rules.press { break }
            at = t.at - GAP;
        }
        (at >= 0 && at >= most - self.rules.back).then_some(at)
    }

    fn ticks(&mut self, n: u32) {
        for _ in 0..n {
            self.now += 1.0;
            self.belts();
            self.pipes();
            self.craft();
            if !self.chests.is_empty() { self.robots() }
            self.arms();
        }
    }

    fn made(&self, spec: &Spec) -> f64 {
        self.machines.iter().zip(&spec.machines).map(|(m, s)| {
            let normal = m.crafts - m.bonus_crafts;
            let per_done = s.gives.unwrap_or_else(|| s.makes.iter().filter(|(n, _)| *n == spec.product).map(|(_, a)| *a).sum());
            let per_extra = if s.makes.iter().any(|(n, _)| *n == spec.product) {
                s.makes.iter().enumerate().filter(|(_, (n, _))| *n == spec.product)
                    .map(|(k, (_, a))| (a - s.kept.get(k).copied().unwrap_or(0.0)).max(0.0)).sum()
            } else if s.pours.len() == 1 && (s.pours[0].1 - per_done).abs() < 1e-6 {
                (per_done - s.back.first().copied().unwrap_or(0.0)).max(0.0)
            } else {
                per_done
            };
            normal * per_done + m.bonus_crafts * per_extra
        }).sum()
    }

    fn outs(&self, sec: f64) -> HashMap<String, f64> {
        self.out.iter().map(|(&i, &n)| (self.names[i as usize].clone(), n as f64 / sec)).collect()
    }

    fn rot(&mut self) {
        let (now, life) = (self.now, &self.life);
        for t in self.lanes.iter_mut().flat_map(|l| l.things.iter_mut()) { t.dies = now + life[t.item as usize] * 0.001 }
        for a in &mut self.arms { a.dies = now + life[a.item as usize] * 0.001 }
        for m in &mut self.machines { m.age_all(now, life) }
        for h in self.chests.iter_mut().flat_map(|c| c.has.iter_mut()) { h.dies = now + life[h.item as usize] * 0.001 }
    }

    /// The same test as in the game (`oracle.py`): the product is not taken away for a while, halfway and at three quarters
    /// everything perishable is brought to the end of its life, then the way out opens and after a run-up it is measured again.
    fn standstill(&mut self, spec: &Spec) -> After {
        self.counting = false;
        self.out.clear();
        for m in &mut self.machines { m.crafts = 0.0; m.bonus_crafts = 0.0; m.worked = 0 }
        self.shut = true;
        let (half, more) = (spec.standstill / 2, spec.standstill * 3 / 4);
        self.ticks(half);
        self.rot();
        self.ticks(more - half);
        self.rot();
        self.ticks(spec.standstill - more);
        self.shut = false;
        self.ticks(spec.recovery);
        self.counting = true;
        self.ticks(spec.measure);
        let sec = spec.measure as f64 / 60.0;
        After { made: self.made(spec) / sec, outs: self.outs(sec), working: self.machines.iter().map(|m| m.worked as f64 / spec.measure as f64).collect() }
    }

    fn go(mut self, spec: &Spec) -> Report {
        self.ticks(spec.warmup);
        self.counting = true;
        self.ticks(spec.measure);
        let sec = spec.measure as f64 / 60.0;
        let lying = |l: usize| self.lanes[l].things.iter().map(|t| self.names[t.item as usize].clone()).collect::<Vec<_>>();
        let flow = if !spec.trace { vec![] } else {
            spec.belts.iter().flat_map(|e| (e.x..e.x + e.w).flat_map(move |x| (e.y..e.y + e.h).map(move |y| (x, y)))).enumerate()
                .map(|(t, (x, y))| (x, y, self.lanes[2 * t].passed as f64 / sec, self.lanes[2 * t + 1].passed as f64 / sec, lying(2 * t), lying(2 * t + 1))).collect()
        };
        let mut tally: Vec<_> = if !spec.trace { vec![] } else {
            let at: Vec<(i32, i32)> = spec.belts.iter().flat_map(|e| (e.x..e.x + e.w).flat_map(move |x| (e.y..e.y + e.h).map(move |y| (x, y)))).collect();
            self.tally.iter().filter(|((l, _), _)| *l < 2 * at.len()).map(|(&(l, i), &n)| (at[l / 2].0, at[l / 2].1, l % 2, self.names[i as usize].clone(), n as f64 / sec)).collect()
        };
        tally.sort_by(|a, b| (a.0, a.1, a.2, &a.3).cmp(&(b.0, b.1, b.2, &b.3)));
        let lacks = if !spec.trace { vec![] } else {
            self.machines.iter().map(|m| if m.busy { vec![] } else {
                m.needs.iter().zip(&m.have).filter(|((_, n), have)| *have < n).map(|((i, _), _)| self.names[*i as usize].clone()).collect()
            }).collect()
        };
        let mut report = Report {
            tally, lacks,
            // which of two different things takes which way out of a splitter depends on how it all started, in the game too
            error: self.splits.iter().any(|s| s.mixed && s.gave == [true; 2]).then_some("a splitter deals different things to two sides"),
            made: self.made(spec) / sec, outs: self.outs(sec), flow, after: None, moved: self.arms.iter().map(|a| a.moved as f64 / sec).collect(),
            working: self.machines.iter().map(|m| m.worked as f64 / spec.measure as f64).collect(), crafts: self.machines.iter().map(|m| m.crafts).collect(),
        };
        if spec.standstill > 0 { report.after = Some(self.standstill(spec)) }
        report
    }
}
