use std::cmp::Ordering;
use std::collections::{BinaryHeap, HashMap, HashSet};

use crate::placement::{count_beacons_for_machine, crafts_per_sec, Placement};
use crate::types::{NetSpec, OutEntity, ProblemSpec};

const DX: [i32; 4] = [0, 1, 0, -1]; // N=0, E=1, S=2, W=3
const DY: [i32; 4] = [-1, 0, 1, 0];
const F_DIR: [i32; 4] = [0, 4, 8, 12]; // Factorio 2.1 directions: N=0, E=4, S=8, W=12

/// Items/s one inserter really moves between a belt and a machine with the research of the chosen stage.
/// The numbers here are for old specs without `inserter_speeds`.
fn inserter_capacity(spec: &ProblemSpec, name: &str) -> f64 {
    if let Some(speed) = spec.inserter_speeds.get(name) {
        return *speed;
    }
    match name {
        "long-handed-inserter" => 3.5,
        "inserter" => 2.5,
        "fast-inserter" => 6.9,
        _ => 14.0,
    }
}

/// Inserters moving one item in or out of one machine: at least two, at most one per tile of its side (4.14.7: was 2).
const MAX_INSERTERS_PER_PIN: usize = 2;

fn pins_for(width: i32) -> usize {
    (width.max(0) as usize).max(MAX_INSERTERS_PER_PIN)
}

fn inserter_entity(name: &str, x: i32, y: i32, direction: i32, quality: &str) -> OutEntity {
    OutEntity {
        name: name.to_string(),
        x,
        y,
        width: 1,
        height: 1,
        direction,
        quality: quality.to_string(),
        recipe: None,
        modules: HashMap::new(),
        io_type: None,
        role: "inserter".to_string(),
        icon_name: None,
        icon_type: "item".to_string(),
        fluid_name: None,
    }
}

/// A producer must be able to make this much more than its direct-insertion consumers need.
const DI_SUPPLY_MARGIN: f64 = 1.05;

#[inline]
fn opp_d(d: usize) -> usize {
    (d + 2) & 3
}

#[derive(Clone, Debug)]
struct AStarNode {
    x: i32,
    y: i32,
    dir: usize, // incoming direction (0..3)
    g: f32,
    f: f32,
}

impl Eq for AStarNode {}
impl PartialEq for AStarNode {
    fn eq(&self, other: &Self) -> bool {
        self.f.to_bits() == other.f.to_bits()
    }
}
impl Ord for AStarNode {
    fn cmp(&self, other: &Self) -> Ordering {
        other.f.partial_cmp(&self.f).unwrap_or(Ordering::Equal)
    }
}
impl PartialOrd for AStarNode {
    fn partial_cmp(&self, other: &Self) -> Option<Ordering> {
        Some(self.cmp(other))
    }
}

#[derive(Clone, Debug)]
enum StepKind {
    Surface,
    Underground { tier: u8, span: i32 }, // tier 0 = primary, tier 1 = alt (belt weaving!)
}

#[derive(Clone, Debug)]
struct RouteSeg {
    x: i32,
    y: i32,
    dir: usize,
    kind: StepKind,
}

#[derive(Clone, Debug)]
pub struct RoutedResult {
    pub entities: Vec<OutEntity>,
    pub width: i32,
    pub height: i32,
    pub wirelength: i32,
    pub direct_insertions: usize,
    pub mixed_belts_count: usize,
    pub routed_nets: usize,
    pub total_nets: usize,
    pub ok: bool,
}

/// Follows pipes the way Factorio connects them and checks that the first source reaches every port.
fn fluid_net_connected(pipes: &[(i32, i32, bool, i32)], srcs: &[(i32, i32)], dsts: &[(i32, i32)]) -> bool {
    let mut at: HashMap<(i32, i32), Option<usize>> = HashMap::new(); // None = pipe, Some(d) = pipe-to-ground open towards d
    for &(x, y, is_ug, dir) in pipes {
        at.entry((x, y)).or_insert(is_ug.then_some((dir / 4) as usize));
    }
    let mut seen: HashSet<(i32, i32)> = HashSet::from([srcs[0]]);
    let mut todo = vec![srcs[0]];
    while let Some((x, y)) = todo.pop() {
        let open = at.get(&(x, y)).copied().flatten();
        for d in 0..4 {
            if open.is_some_and(|o| o != d) {
                continue;
            }
            let n = (x + DX[d], y + DY[d]);
            let joins = match at.get(&n) {
                Some(None) => true,
                Some(Some(o)) => *o == opp_d(d),
                None => false,
            };
            if joins && seen.insert(n) {
                todo.push(n);
            }
        }
        if let Some(o) = open {
            // The nearest pipe-to-ground on the same axis is the one Factorio pairs with
            let u = opp_d(o);
            for k in 1..=10 {
                let n = (x + DX[u] * k, y + DY[u] * k);
                if let Some(Some(other)) = at.get(&n) {
                    if *other == u {
                        if seen.insert(n) {
                            todo.push(n);
                        }
                        break;
                    }
                    if *other == o {
                        break;
                    }
                }
            }
        }
    }
    srcs.iter().chain(dsts).all(|p| seen.contains(p) && at.get(p) == Some(&None))
}

/// Core 2D PathFinder A* Router with Negotiated Congestion (Rip-up & Reroute),
/// Direct Insertion, 2-Tier Belt Weaving, and Strict Fluid Isolation.
pub fn route_placement(pl: &Placement, spec: &ProblemSpec) -> RoutedResult {
    // Normalize placement coordinates with clean padding for West Raw Header + East Outputs + A* breathing room
    let mut min_x = i32::MAX;
    let mut min_y = i32::MAX;
    let mut max_x = i32::MIN;
    let mut max_y = i32::MIN;
    for (i, m) in spec.machines.iter().enumerate() {
        min_x = min_x.min(pl.mx[i]);
        min_y = min_y.min(pl.my[i]);
        max_x = max_x.max(pl.mx[i] + m.w);
        max_y = max_y.max(pl.my[i] + m.h);
    }
    for k in 0..pl.bx.len() {
        min_x = min_x.min(pl.bx[k]);
        min_y = min_y.min(pl.by[k]);
        max_x = max_x.max(pl.bx[k] + 3);
        max_y = max_y.max(pl.by[k] + 3);
    }

    let raw_count = spec.nets.iter().filter(|n| n.is_raw_input).count() as i32;
    let pad_l = (raw_count * 2 + 3).max(4);
    let pad_t = 4;
    let pad_r = 6;
    let pad_b = 4;

    let off_x = pad_l - min_x;
    let off_y = pad_t - min_y;
    let gw = (max_x - min_x + pad_l + pad_r).max(16) as usize;
    let gh = (max_y - min_y + pad_t + pad_b).max(16) as usize;
    let g_size = gw * gh;

    let idx = |x: i32, y: i32| -> usize { (y as usize) * gw + (x as usize) };
    let in_b = |x: i32, y: i32| -> bool { x >= 0 && y >= 0 && (x as usize) < gw && (y as usize) < gh };

    // Static obstacles (machines + beacons + inserters + signposts)
    let mut solid = vec![false; g_size];
    let mut base_entities: Vec<OutEntity> = Vec::new();
    let mut mx = vec![0i32; spec.machines.len()];
    let mut my = vec![0i32; spec.machines.len()];

    for (i, m) in spec.machines.iter().enumerate() {
        mx[i] = pl.mx[i] + off_x;
        my[i] = pl.my[i] + off_y;
        for ty in my[i]..(my[i] + m.h) {
            for tx in mx[i]..(mx[i] + m.w) {
                solid[idx(tx, ty)] = true;
            }
        }
        base_entities.push(OutEntity {
            name: m.name.clone(),
            x: mx[i],
            y: my[i],
            width: m.w,
            height: m.h,
            direction: m.fixed_dir,
            quality: spec.quality.clone(),
            recipe: Some(m.recipe.clone()),
            modules: m.modules.clone(),
            io_type: None,
            role: "primary".to_string(),
            icon_name: None,
            icon_type: "item".to_string(),
            fluid_name: None,
        });
    }

    let mut b_mods = HashMap::new();
    if !spec.beacon_module.is_empty() {
        b_mods.insert(spec.beacon_module.clone(), 2);
    }
    for k in 0..pl.bx.len() {
        let bx = pl.bx[k] + off_x;
        let by = pl.by[k] + off_y;
        for ty in by..(by + 3) {
            for tx in bx..(bx + 3) {
                solid[idx(tx, ty)] = true;
            }
        }
        base_entities.push(OutEntity {
            name: "beacon".to_string(),
            x: bx,
            y: by,
            width: 3,
            height: 3,
            direction: 0,
            quality: spec.quality.clone(),
            recipe: None,
            modules: b_mods.clone(),
            io_type: None,
            role: "beacon".to_string(),
            icon_name: None,
            icon_type: "item".to_string(),
            fluid_name: None,
        });
    }

    // Reserve all exact machine fluid ports so inserters/belts NEVER block a fluidbox!
    let mut fluid_port_reserved = vec![false; g_size];
    for (i, m) in spec.machines.iter().enumerate() {
        for fp in m.fluid_in_ports.iter().chain(m.fluid_out_ports.iter()) {
            let fx = mx[i] + fp.dx;
            let fy = my[i] + fp.dy;
            if in_b(fx, fy) {
                fluid_port_reserved[idx(fx, fy)] = true;
            }
        }
    }

    // Step 1: Detect & place Direct Insertion (machine-to-machine, 0 belts!)
    let mut direct_insertions = 0usize;
    let mut di_satisfied_dst: HashSet<(usize, usize)> = HashSet::new(); // (net_id, dst_machine)
    let mut di_used_src: HashSet<(usize, usize)> = HashSet::new(); // (net_id, src_machine)

    // A direct-insertion consumer is tied to ONE producer, and producers of the same stage differ several-fold in
    // speed depending on beacons. Track what each producer can still supply so it is never over-committed.
    let crafts: Vec<f64> = spec
        .machines
        .iter()
        .enumerate()
        .map(|(i, m)| crafts_per_sec(m, count_beacons_for_machine(pl.mx[i], pl.my[i], m.w, m.h, &pl.bx, &pl.by), spec))
        .collect();
    let output: Vec<f64> = spec.machines.iter().zip(&crafts).map(|(m, c)| c * m.result_amount * m.eff_prod).collect();
    let mut stage_output: HashMap<usize, f64> = HashMap::new();
    for (m, o) in spec.machines.iter().zip(&output) {
        *stage_output.entry(m.stage_idx).or_default() += o;
    }
    // Ingredient need of machine `d` when the factory runs at the target rate
    let demand = |d: usize, item: &str| -> f64 {
        let m = &spec.machines[d];
        let load = (m.stage_required_ips / stage_output[&m.stage_idx].max(1e-9)).min(1.0);
        crafts[d] * load * m.ingredients.get(item).copied().unwrap_or(0.0)
    };
    let mut spare_output = output.clone();

    if spec.allow_direct_insertion {
        for net in &spec.nets {
            if net.kind != "item" || net.is_raw_input || net.src_machines.is_empty() || net.dst_machines.is_empty() {
                continue;
            }
            for &s in &net.src_machines {
                let ms = &spec.machines[s];
                for &d in &net.dst_machines {
                    if di_satisfied_dst.contains(&(net.id, d)) {
                        continue;
                    }
                    let md = &spec.machines[d];
                    // Check 1-tile horizontal gap or 1-tile vertical gap
                    let mut gap_tiles: Vec<(i32, i32, i32)> = Vec::new(); // (x, y, pickup_dir_toward_s)
                    if mx[d] == mx[s] + ms.w + 1 {
                        let y0 = my[s].max(my[d]);
                        let y1 = (my[s] + ms.h).min(my[d] + md.h);
                        for ty in y0..y1 {
                            gap_tiles.push((mx[s] + ms.w, ty, 12)); // pickup WEST (s), drop EAST (d)
                        }
                    } else if mx[s] == mx[d] + md.w + 1 {
                        let y0 = my[s].max(my[d]);
                        let y1 = (my[s] + ms.h).min(my[d] + md.h);
                        for ty in y0..y1 {
                            gap_tiles.push((mx[d] + md.w, ty, 4)); // pickup EAST (s), drop WEST (d)
                        }
                    } else if my[d] == my[s] + ms.h + 1 {
                        let x0 = mx[s].max(mx[d]);
                        let x1 = (mx[s] + ms.w).min(mx[d] + md.w);
                        for tx in x0..x1 {
                            gap_tiles.push((tx, my[s] + ms.h, 0)); // pickup NORTH (s), drop SOUTH (d)
                        }
                    } else if my[s] == my[d] + md.h + 1 {
                        let x0 = mx[s].max(mx[d]);
                        let x1 = (mx[s] + ms.w).min(mx[d] + md.w);
                        for tx in x0..x1 {
                            gap_tiles.push((tx, my[d] + md.h, 8)); // pickup SOUTH (s), drop NORTH (d)
                        }
                    }
                    let free_gaps: Vec<(i32, i32, i32)> = gap_tiles
                        .into_iter()
                        .filter(|&(gx, gy, _)| in_b(gx, gy) && !solid[idx(gx, gy)] && !fluid_port_reserved[idx(gx, gy)])
                        .collect();
                    let need = demand(d, &net.item_name) * DI_SUPPLY_MARGIN;
                    if !free_gaps.is_empty() && need <= spare_output[s] {
                        spare_output[s] -= need;
                        // Place up to 2 parallel direct inserters (leaving room for a pole if >=3 tiles!)
                        let ins_name = if net.rate_per_sec / (net.src_machines.len().max(1) as f64) <= 2.0 {
                            "fast-inserter"
                        } else if net.rate_per_sec / (net.src_machines.len().max(1) as f64) <= 6.0 {
                            "bulk-inserter"
                        } else {
                            ms.inserter_out_tier.as_str()
                        };
                        let take_n = free_gaps.len().min(ms.inserter_out_count.clamp(1, 2));
                        for k in 0..take_n {
                            let (gx, gy, gdir) = free_gaps[k];
                            solid[idx(gx, gy)] = true;
                            base_entities.push(OutEntity {
                                name: ins_name.to_string(),
                                x: gx,
                                y: gy,
                                width: 1,
                                height: 1,
                                direction: gdir,
                                quality: spec.quality.clone(),
                                recipe: None,
                                modules: HashMap::new(),
                                io_type: None,
                                role: "inserter".to_string(),
                                icon_name: None,
                                icon_type: "item".to_string(),
                                fluid_name: None,
                            });
                        }
                        di_satisfied_dst.insert((net.id, d));
                        di_used_src.insert((net.id, s));
                        direct_insertions += 1;
                    }
                }
            }
        }
    }

    // Step 2: Assign unified Top-Left Raw Input Header pins (y = 0, x = 1, 3, 5, ...) + icon-only display panels!
    let mut raw_pin: HashMap<usize, (i32, i32)> = HashMap::new();
    let mut raw_col = 1i32;
    for net in &spec.nets {
        if net.is_raw_input {
            if spec.add_io_signposts && in_b(raw_col - 1, 0) && !solid[idx(raw_col - 1, 0)] {
                solid[idx(raw_col - 1, 0)] = true;
                base_entities.push(OutEntity {
                    name: "display-panel".to_string(),
                    x: raw_col - 1,
                    y: 0,
                    width: 1,
                    height: 1,
                    direction: 0,
                    quality: spec.quality.clone(),
                    recipe: None,
                    modules: HashMap::new(),
                    io_type: None,
                    role: "signpost".to_string(),
                    icon_name: Some(net.item_name.clone()),
                    icon_type: net.kind.clone(),
                    fluid_name: None,
                });
            }
            raw_pin.insert(net.id, (raw_col, 0));
            raw_col += 2;
        }
    }

    // Step 2.5: 2-Lane Mixed Belt T-Junction Merging (puts 2 low/mid-rate ingredients onto Left+Right lanes
    // of ONE belt, slashing routed tracks & inserters per machine to save 15-30% area!)
    let mut eff_nets: Vec<NetSpec> = spec.nets.clone();
    let mut pin_owner: Vec<i32> = vec![-1; g_size]; // net_id owning this belt pin so different nets never share a belt tile!
    let mut forced_src_pin: HashMap<usize, ((i32, i32), usize)> = HashMap::new(); // net_id -> (exit_tile, d_out)
    let mut forced_dst_pin: HashMap<usize, (i32, i32)> = HashMap::new(); // net_id -> T-junction arm tile
    let mut fixed_tip_dir: HashMap<usize, usize> = HashMap::new(); // net_id -> forced tip direction into M
    let mut merge_arm_target: HashMap<(usize, (i32, i32)), (i32, i32)> = HashMap::new(); // (net_id, arm_tile) -> M
    let mut merge_center_owner: Vec<(usize, i32)> = Vec::new(); // (idx(M), ab_net_id)
    let mut mixed_belts_count = 0usize;

    // Reserve raw input pins before searching for T-junctions
    for (&nid, &rp) in &raw_pin {
        pin_owner[idx(rp.0, rp.1)] = nid as i32;
    }

    let lane_cap = spec.belt_capacity * 0.48;
    let mut paired_nets: HashSet<usize> = HashSet::new();
    let orig_net_count = eff_nets.len();

    for i in 0..orig_net_count {
        if paired_nets.contains(&i) {
            continue;
        }
        let na = &eff_nets[i];
        if na.kind != "item" || na.is_final_output || na.is_byproduct || na.rate_per_sec > lane_cap {
            continue;
        }
        let rem_a: Vec<usize> = na
            .dst_machines
            .iter()
            .copied()
            .filter(|d| !di_satisfied_dst.contains(&(na.id, *d)))
            .collect();
        if rem_a.len() < 2 {
            continue;
        }
        let all_a: HashSet<usize> = na.dst_machines.iter().copied().collect();

        // Find best partner net j whose consumers are a subset (or superset) of i's consumers!
        let mut best_partner: Option<(usize, Vec<usize>, bool)> = None; // (j, shared_rem, swap_ab)
        for j in (i + 1)..orig_net_count {
            if paired_nets.contains(&j) {
                continue;
            }
            let nb = &eff_nets[j];
            if nb.kind != "item" || nb.is_final_output || nb.is_byproduct || nb.rate_per_sec > lane_cap {
                continue;
            }
            let rem_b: Vec<usize> = nb
                .dst_machines
                .iter()
                .copied()
                .filter(|d| !di_satisfied_dst.contains(&(nb.id, *d)))
                .collect();
            if rem_b.len() < 2 {
                continue;
            }
            let all_b: HashSet<usize> = nb.dst_machines.iter().copied().collect();
            let b_sub_a = all_b.is_subset(&all_a);
            let a_sub_b = all_a.is_subset(&all_b);
            if !b_sub_a && !a_sub_b {
                continue;
            }
            let (swap_ab, shared_rem): (bool, Vec<usize>) = if b_sub_a {
                let sh: Vec<usize> = rem_a.iter().copied().filter(|d| all_b.contains(d)).collect();
                let mut sh_set: HashSet<usize> = sh.iter().copied().collect();
                let mut merged = sh;
                for &d in &rem_b {
                    if sh_set.insert(d) {
                        merged.push(d);
                    }
                }
                (false, merged)
            } else {
                let sh: Vec<usize> = rem_b.iter().copied().filter(|d| all_a.contains(d)).collect();
                let mut sh_set: HashSet<usize> = sh.iter().copied().collect();
                let mut merged = sh;
                for &d in &rem_a {
                    if sh_set.insert(d) {
                        merged.push(d);
                    }
                }
                (true, merged)
            };
            if shared_rem.len() < 2 {
                continue;
            }
            let combined_per_m = (na.rate_per_sec + nb.rate_per_sec) / (shared_rem.len() as f64);
            if combined_per_m > 16.0 {
                continue;
            }
            if best_partner.as_ref().map(|b| shared_rem.len() > b.1.len()).unwrap_or(true) {
                best_partner = Some((j, shared_rem, swap_ab));
            }
        }

        if let Some((j, shared_rem, swap_ab)) = best_partner {
            let (a_idx, b_idx) = if swap_ab { (j, i) } else { (i, j) };
            let a_id = eff_nets[a_idx].id;
            let b_id = eff_nets[b_idx].id;
            let ab_id = eff_nets.len();

            let mut sum_x = 0i32;
            let mut sum_y = 0i32;
            let mut cnt = 0i32;
            for &d in &shared_rem {
                sum_x += mx[d] + spec.machines[d].w / 2;
                sum_y += my[d] + spec.machines[d].h / 2;
                cnt += 1;
            }
            if let Some(&rp) = raw_pin.get(&a_id) {
                sum_x += rp.0;
                sum_y += rp.1;
                cnt += 1;
            }
            if let Some(&rp) = raw_pin.get(&b_id) {
                sum_x += rp.0;
                sum_y += rp.1;
                cnt += 1;
            }
            for &s in eff_nets[a_idx].src_machines.iter().chain(eff_nets[b_idx].src_machines.iter()) {
                sum_x += mx[s] + spec.machines[s].w / 2;
                sum_y += my[s] + spec.machines[s].h / 2;
                cnt += 1;
            }
            let cx = (sum_x / cnt.max(1)).clamp(2, (gw as i32 - 3).max(2));
            let cy = (sum_y / cnt.max(1)).clamp(2, (gh as i32 - 3).max(2));

            let mut placed_tj: Option<((i32, i32), (i32, i32), (i32, i32), (i32, i32), usize, usize, usize)> = None;
            'tj_search: for rad in 0i32..=18 {
                for dy in -rad..=rad {
                    for dx in -rad..=rad {
                        if dx.abs() != rad && dy.abs() != rad {
                            continue;
                        }
                        let tx = cx + dx;
                        let ty = cy + dy;
                        if tx < 2 || ty < 2 || tx >= (gw as i32) - 2 || ty >= (gh as i32) - 2 {
                            continue;
                        }
                        for d_out in [1usize, 2, 3, 0] {
                            let d_l = (d_out + 3) & 3;
                            let d_r = (d_out + 1) & 3;
                            let a1 = (tx + DX[d_l], ty + DY[d_l]);
                            let a2 = (tx + DX[d_r], ty + DY[d_r]);
                            let ex = (tx + DX[d_out], ty + DY[d_out]);
                            let back = (tx - DX[d_out], ty - DY[d_out]);
                            let ok4 = [(tx, ty), a1, a2, ex].iter().all(|&(px, py)| {
                                px >= 1
                                    && py >= 1
                                    && px < (gw as i32) - 1
                                    && py < (gh as i32) - 1
                                    && !solid[idx(px, py)]
                                    && !fluid_port_reserved[idx(px, py)]
                                    && pin_owner[idx(px, py)] == -1
                            });
                            if ok4 && (!in_b(back.0, back.1) || pin_owner[idx(back.0, back.1)] == -1) {
                                placed_tj = Some(((tx, ty), a1, a2, ex, d_out, opp_d(d_l), opp_d(d_r)));
                                break 'tj_search;
                            }
                        }
                    }
                }
            }

            if let Some((m_pt, a1, a2, ex, d_out, d_a1, d_a2)) = placed_tj {
                paired_nets.insert(i);
                paired_nets.insert(j);

                solid[idx(m_pt.0, m_pt.1)] = true;
                merge_center_owner.push((idx(m_pt.0, m_pt.1), ab_id as i32));
                base_entities.push(OutEntity {
                    name: spec.belt_name.clone(),
                    x: m_pt.0,
                    y: m_pt.1,
                    width: 1,
                    height: 1,
                    direction: F_DIR[d_out],
                    quality: spec.quality.clone(),
                    recipe: None,
                    modules: HashMap::new(),
                    io_type: None,
                    role: "in_belt".to_string(),
                    icon_name: None,
                    icon_type: "item".to_string(),
                    fluid_name: None,
                });

                pin_owner[idx(a1.0, a1.1)] = a_id as i32;
                pin_owner[idx(a2.0, a2.1)] = b_id as i32;
                pin_owner[idx(ex.0, ex.1)] = ab_id as i32;

                forced_dst_pin.insert(a_id, a1);
                fixed_tip_dir.insert(a_id, d_a1);
                merge_arm_target.insert((a_id, a1), m_pt);

                forced_dst_pin.insert(b_id, a2);
                fixed_tip_dir.insert(b_id, d_a2);
                merge_arm_target.insert((b_id, a2), m_pt);

                forced_src_pin.insert(ab_id, (ex, d_out));

                let shared_set: HashSet<usize> = shared_rem.iter().copied().collect();
                let comb_rate = eff_nets[a_idx].rate_per_sec + eff_nets[b_idx].rate_per_sec;
                let comb_name = format!("{}+{}", eff_nets[a_idx].item_name, eff_nets[b_idx].item_name);
                eff_nets[a_idx].dst_machines.retain(|d| !shared_set.contains(d));
                eff_nets[b_idx].dst_machines.retain(|d| !shared_set.contains(d));
                eff_nets.push(NetSpec {
                    id: ab_id,
                    item_name: comb_name,
                    kind: "item".to_string(),
                    rate_per_sec: comb_rate,
                    is_raw_input: false,
                    is_final_output: false,
                    is_byproduct: false,
                    src_machines: Vec::new(),
                    dst_machines: shared_rem,
                    dst_fluid_port_idx: HashMap::new(),
                    src_fluid_port_idx: HashMap::new(),
                });
                mixed_belts_count += 1;
            }
        }
    }

    // Step 3: Allocate machine inserter terminals for each non-DI item net (including synthetic dual-lane nets!)
    let mut net_src_pins: HashMap<usize, Vec<(i32, i32)>> = HashMap::new();
    let mut net_dst_pins: HashMap<usize, Vec<(i32, i32)>> = HashMap::new();
    let mut pin_alloc_failed = false;

    let mut net_order: Vec<usize> = (0..eff_nets.len()).collect();
    net_order.sort_by(|&a, &b| {
        let fa = eff_nets[a].kind == "fluid";
        let fb = eff_nets[b].kind == "fluid";
        fb.cmp(&fa).then_with(|| {
            eff_nets[b]
                .rate_per_sec
                .partial_cmp(&eff_nets[a].rate_per_sec)
                .unwrap_or(Ordering::Equal)
        })
    });

    // Helper: pick best free `(ins_x, ins_y, belt_x, belt_y, pickup_dir, is_long)` on perimeter of machine `m_id`
    let pick_machine_terminal = |m_id: usize,
                                 net_id: usize,
                                 is_output: bool,
                                 target_hint: (i32, i32),
                                 rate: f64,
                                 solid_arr: &[bool],
                                 fp_res: &[bool],
                                 p_own: &[i32]|
     -> Option<(i32, i32, i32, i32, i32, bool)> {
        let m = &spec.machines[m_id];
        let mut cands: Vec<(i32, i32, i32, i32, i32, i32, bool)> = Vec::new();
        // A long-handed inserter saves space but is slow: only use it for a fast flow when nothing else fits
        let long_penalty = if rate > inserter_capacity(spec, "long-handed-inserter") { 40 } else { 8 };
        // Enumerate all 4 sides: N (dy=-1), S (dy=+1), W (dx=-1), E (dx=+1)
        let mut sides: Vec<(i32, i32, i32, i32)> = Vec::new();
        for tx in mx[m_id]..(mx[m_id] + m.w) {
            sides.push((tx, my[m_id] - 1, 0, -1)); // North side (outward = N)
            sides.push((tx, my[m_id] + m.h, 0, 1)); // South side (outward = S)
        }
        for ty in my[m_id]..(my[m_id] + m.h) {
            sides.push((mx[m_id] - 1, ty, -1, 0)); // West side
            sides.push((mx[m_id] + m.w, ty, 1, 0)); // East side
        }
        for (ix, iy, odx, ody) in sides {
            if !in_b(ix, iy) || solid_arr[idx(ix, iy)] || fp_res[idx(ix, iy)] || p_own[idx(ix, iy)] >= 0 {
                continue;
            }
            // Outward direction index (N=0, E=4, S=8, W=12)
            let out_dir = match (odx, ody) {
                (0, -1) => 0,
                (1, 0) => 4,
                (0, 1) => 8,
                _ => 12,
            };
            let in_dir = (out_dir + 8) % 16;
            // In Factorio: inserter direction points toward PICKUP!
            let pickup_dir = if is_output { in_dir } else { out_dir };

            // Try 1-tile reach first (normal fast/bulk/stack inserter)
            let bx1 = ix + odx;
            let by1 = iy + ody;
            if in_b(bx1, by1) && !solid_arr[idx(bx1, by1)] && !fp_res[idx(bx1, by1)] && (p_own[idx(bx1, by1)] == -1 || p_own[idx(bx1, by1)] == net_id as i32) {
                let mut adj_other = 0;
                for ad in 0..4 {
                    let ax = bx1 + DX[ad];
                    let ay = by1 + DY[ad];
                    if in_b(ax, ay) && p_own[idx(ax, ay)] >= 0 && p_own[idx(ax, ay)] != net_id as i32 {
                        adj_other += 1;
                    }
                }
                let d = (bx1 - target_hint.0).abs() + (by1 - target_hint.1).abs() + adj_other * 4;
                cands.push((d, ix, iy, bx1, by1, pickup_dir, false));
            }
            // Also try 2-tile reach (long-handed-inserter) with small penalty (+8)
            let bx2 = ix + odx * 2;
            let by2 = iy + ody * 2;
            if spec.allow_long_inserters && in_b(bx2, by2) && !solid_arr[idx(bx2, by2)] && !fp_res[idx(bx2, by2)] && (p_own[idx(bx2, by2)] == -1 || p_own[idx(bx2, by2)] == net_id as i32) {
                let mut adj_other = 0;
                for ad in 0..4 {
                    let ax = bx2 + DX[ad];
                    let ay = by2 + DY[ad];
                    if in_b(ax, ay) && p_own[idx(ax, ay)] >= 0 && p_own[idx(ax, ay)] != net_id as i32 {
                        adj_other += 1;
                    }
                }
                let d = (bx2 - target_hint.0).abs() + (by2 - target_hint.1).abs() + long_penalty + adj_other * 4;
                cands.push((d, ix, iy, bx2, by2, pickup_dir, true));
            }
        }
        cands.sort_by_key(|c| c.0);
        cands.first().map(|c| (c.1, c.2, c.3, c.4, c.5, c.6))
    };

    for &ni in &net_order {
        let net = &eff_nets[ni];
        if net.kind == "fluid" {
            let mut srcs = Vec::new();
            let mut dsts = Vec::new();
            if let Some(&rp) = raw_pin.get(&net.id) {
                srcs.push(rp);
            }
            for &s in &net.src_machines {
                let m = &spec.machines[s];
                let pidx = *net.src_fluid_port_idx.get(&s).unwrap_or(&0);
                if let Some(fp) = m.fluid_out_ports.get(pidx) {
                    srcs.push((mx[s] + fp.dx, my[s] + fp.dy));
                }
            }
            for &d in &net.dst_machines {
                let m = &spec.machines[d];
                let pidx = *net.dst_fluid_port_idx.get(&d).unwrap_or(&0);
                if let Some(fp) = m.fluid_in_ports.get(pidx) {
                    dsts.push((mx[d] + fp.dx, my[d] + fp.dy));
                }
            }
            if let Some(&arm_pt) = forced_dst_pin.get(&net.id) {
            dsts.push(arm_pt);
        } else if net.is_final_output || net.is_byproduct {
                let hy = srcs.first().map(|p| p.1).unwrap_or((gh / 2) as i32);
                dsts.push(((gw - 2) as i32, hy.clamp(2, (gh - 3) as i32)));
            }
            net_src_pins.insert(net.id, srcs);
            net_dst_pins.insert(net.id, dsts);
            continue;
        }

        // Item net: collect remaining non-DI destinations and needed sources!
        let rem_dsts: Vec<usize> = net
            .dst_machines
            .iter()
            .copied()
            .filter(|d| !di_satisfied_dst.contains(&(net.id, *d)))
            .collect();
        let has_forced_dst = forced_dst_pin.contains_key(&net.id);
        let needs_routing = !rem_dsts.is_empty() || net.is_final_output || net.is_byproduct || has_forced_dst;
        if !needs_routing {
            continue;
        }

        let mut srcs: Vec<(i32, i32)> = Vec::new();
        let mut dsts: Vec<(i32, i32)> = Vec::new();
        if let Some(&rp) = raw_pin.get(&net.id) {
            srcs.push(rp);
            pin_owner[idx(rp.0, rp.1)] = net.id as i32;
        }
        if let Some(&(ex_pt, _)) = forced_src_pin.get(&net.id) {
            srcs.push(ex_pt);
            pin_owner[idx(ex_pt.0, ex_pt.1)] = net.id as i32;
        }

        let dst_hint = if !rem_dsts.is_empty() {
            let sx: i32 = rem_dsts.iter().map(|&d| mx[d] + spec.machines[d].w / 2).sum();
            let sy: i32 = rem_dsts.iter().map(|&d| my[d] + spec.machines[d].h / 2).sum();
            (sx / rem_dsts.len() as i32, sy / rem_dsts.len() as i32)
        } else if let Some(&fd) = forced_dst_pin.get(&net.id) {
            fd
        } else {
            ((gw - 2) as i32, (gh / 2) as i32)
        };

        for &s in &net.src_machines {
            if di_used_src.contains(&(net.id, s)) && rem_dsts.is_empty() && !net.is_final_output && !net.is_byproduct && !has_forced_dst {
                continue;
            }
            let mut left = output[s].min(net.rate_per_sec);
            // as many as fit on a side (3 on a 3x3 machine, 5 on a 5x5): extra ones only while the item still needs them
            for k in 0..pins_for(spec.machines[s].w) {
                let Some((ix, iy, bx, by, pdir, is_long)) =
                    pick_machine_terminal(s, net.id, true, dst_hint, left, &solid, &fluid_port_reserved, &pin_owner)
                else {
                    pin_alloc_failed |= k == 0; // extra inserters are optional
                    break;
                };
                let tier = if is_long { "long-handed-inserter" } else { spec.machines[s].inserter_out_tier.as_str() };
                solid[idx(ix, iy)] = true;
                pin_owner[idx(bx, by)] = net.id as i32;
                base_entities.push(inserter_entity(tier, ix, iy, pdir, &spec.quality));
                srcs.push((bx, by));
                left -= inserter_capacity(spec, tier);
                if left <= 0.0 {
                    break;
                }
            }
        }

        let src_hint = srcs.first().copied().unwrap_or((2, 2));
        for &d in &rem_dsts {
            let m = &spec.machines[d];
            let crafts = crafts_per_sec(m, count_beacons_for_machine(mx[d], my[d], m.w, m.h, &pl.bx, &pl.by), spec);
            let mut left = m.ingredients.get(&net.item_name).map_or(0.0, |amount| amount * crafts).min(net.rate_per_sec);
            for k in 0..pins_for(m.w) {
                let Some((ix, iy, bx, by, pdir, is_long)) =
                    pick_machine_terminal(d, net.id, false, src_hint, left, &solid, &fluid_port_reserved, &pin_owner)
                else {
                    pin_alloc_failed |= k == 0;
                    break;
                };
                let tier = if is_long { "long-handed-inserter" } else { m.inserter_in_tier.as_str() };
                solid[idx(ix, iy)] = true;
                pin_owner[idx(bx, by)] = net.id as i32;
                base_entities.push(inserter_entity(tier, ix, iy, pdir, &spec.quality));
                dsts.push((bx, by));
                left -= inserter_capacity(spec, tier);
                if left <= 0.0 {
                    break;
                }
            }
        }

        if let Some(&arm_pt) = forced_dst_pin.get(&net.id) {
            dsts.push(arm_pt);
        } else if net.is_final_output || net.is_byproduct {
            // Find free East exit tile near source y!
            let pref_y = srcs.first().map(|p| p.1).unwrap_or((gh / 2) as i32);
            let mut ex_y = pref_y.clamp(2, (gh - 3) as i32);
            for dy in 0..(gh as i32) {
                for sign in [1, -1] {
                    let cy = pref_y + dy * sign;
                    if cy >= 2 && cy < (gh - 2) as i32 && !solid[idx((gw - 1) as i32, cy)] && pin_owner[idx((gw - 1) as i32, cy)] == -1 {
                        ex_y = cy;
                        break;
                    }
                }
                if pin_owner[idx((gw - 1) as i32, ex_y)] == -1 && !solid[idx((gw - 1) as i32, ex_y)] {
                    break;
                }
            }
            pin_owner[idx((gw - 1) as i32, ex_y)] = net.id as i32;
            dsts.push(((gw - 1) as i32, ex_y));
        }

        net_src_pins.insert(net.id, srcs);
        net_dst_pins.insert(net.id, dsts);
    }

    if pin_alloc_failed {
        return RoutedResult {
            entities: base_entities,
            width: gw as i32,
            height: gh as i32,
            wirelength: 100_000,
            direct_insertions,
            mixed_belts_count,
            routed_nets: 0,
            total_nets: eff_nets.len(),
            ok: false,
        };
    }

    // Step 4: Negotiated Congestion PathFinder A* (Rip-up & Reroute across up to 10 iterations!)
    let mut history_cost = vec![0.0f32; g_size];
    let mut surf_usage = vec![0u16; g_size];
    let mut ug_usage_h = [vec![0u16; g_size], vec![0u16; g_size]]; // [tier][tile] horizontal underground occupancy
    let mut ug_usage_v = [vec![0u16; g_size], vec![0u16; g_size]]; // [tier][tile] vertical underground occupancy
    let mut fluid_owner: Vec<i32> = vec![-1; g_size]; // net_id for strict fluid isolation!
    // A pipe-to-ground only opens on one side, so no pipe may branch from it or run over it.
    let mut pipe_ug_end = vec![false; g_size];
    // [axis][tile] tiles spanned by underground pipes; overlapping spans on one axis would pair up wrongly.
    let mut pipe_ug_span = [vec![false; g_size], vec![false; g_size]];

    let mut net_paths: HashMap<usize, Vec<RouteSeg>> = HashMap::new();
    let mut net_fluid_pipes: HashMap<usize, Vec<(i32, i32, bool, i32)>> = HashMap::new(); // (x,y,is_ug,dir)

    // Pre-mark fixed fluid ports in fluid_owner
    for &ni in &net_order {
        let net = &eff_nets[ni];
        if net.kind == "fluid" {
            for &(px, py) in net_src_pins.get(&net.id).into_iter().flatten().chain(net_dst_pins.get(&net.id).into_iter().flatten()) {
                if in_b(px, py) {
                    fluid_owner[idx(px, py)] = net.id as i32;
                }
            }
        }
    }

    let mut all_clean = false;
    let mut routed_nets_cnt = 0usize;

    // Reusable A* scratch buffers (0 heap allocations per iteration!)
    let mut g_score = vec![f32::INFINITY; g_size];
    let mut parent_tile = vec![-1i32; g_size];
    let mut parent_dir = vec![0u8; g_size];
    let mut parent_kind = vec![0u8; g_size]; // 0=surf, 1=ug_t0, 2=ug_t1
    let mut parent_span = vec![1i32; g_size];
    let mut stamp = vec![0u32; g_size];
    let mut cur_stamp = 0u32;

    for pf_iter in 0..10 {
        // Clear usage and re-route all nets (or conflicting nets)
        surf_usage.fill(0);
        ug_usage_h[0].fill(0);
        ug_usage_h[1].fill(0);
        ug_usage_v[0].fill(0);
        ug_usage_v[1].fill(0);
        // Reset non-port fluid ownership
        fluid_owner.fill(-1);
        pipe_ug_end.fill(false);
        pipe_ug_span[0].fill(false);
        pipe_ug_span[1].fill(false);
        for &ni in &net_order {
            let net = &eff_nets[ni];
            if net.kind == "fluid" {
                for &(px, py) in net_src_pins.get(&net.id).into_iter().flatten().chain(net_dst_pins.get(&net.id).into_iter().flatten()) {
                    if in_b(px, py) {
                        fluid_owner[idx(px, py)] = net.id as i32;
                    }
                }
            }
        }
        net_paths.clear();
        net_fluid_pipes.clear();
        routed_nets_cnt = 0;
        let mut all_nets_found = true;

        for &ni in &net_order {
            let net = &eff_nets[ni];
            let srcs = match net_src_pins.get(&net.id) {
                Some(v) if !v.is_empty() => v.clone(),
                _ => {
                    routed_nets_cnt += 1;
                    continue;
                }
            };
            let dsts = match net_dst_pins.get(&net.id) {
                Some(v) if !v.is_empty() => v.clone(),
                _ => {
                    routed_nets_cnt += 1;
                    continue;
                }
            };

            if net.kind == "fluid" {
                // Steiner-tree fluid routing with strict zero-mixing rule!
                let mut tree: Vec<(i32, i32)> = vec![srcs[0]];
                let mut targets: Vec<(i32, i32)> = Vec::new();
                targets.extend_from_slice(&srcs[1..]);
                targets.extend_from_slice(&dsts);
                let mut pipes_out: Vec<(i32, i32, bool, i32)> = vec![(srcs[0].0, srcs[0].1, false, 0)];
                let mut net_ok = true;

                for &(tx, ty) in &targets {
                    if tree.contains(&(tx, ty)) {
                        continue;
                    }
                    cur_stamp += 1;
                    let mut heap = BinaryHeap::new();
                    for &(sx, sy) in &tree {
                        let si = idx(sx, sy);
                        stamp[si] = cur_stamp;
                        g_score[si] = 0.0;
                        parent_tile[si] = -1;
                        heap.push(AStarNode {
                            x: sx,
                            y: sy,
                            dir: 0,
                            g: 0.0,
                            f: ((tx - sx).abs() + (ty - sy).abs()) as f32,
                        });
                    }
                    let mut found = false;
                    while let Some(cur) = heap.pop() {
                        let ci = idx(cur.x, cur.y);
                        if cur.g > g_score[ci] + 1e-4 {
                            continue;
                        }
                        if cur.x == tx && cur.y == ty {
                            found = true;
                            break;
                        }
                        // 1. Regular pipe step
                        for d in 0..4 {
                            let nx = cur.x + DX[d];
                            let ny = cur.y + DY[d];
                            if !in_b(nx, ny) {
                                continue;
                            }
                            let nidx = idx(nx, ny);
                            if (solid[nidx] && !(nx == tx && ny == ty)) || pipe_ug_end[nidx] {
                                continue;
                            }
                            if pin_owner[nidx] >= 0 && pin_owner[nidx] != net.id as i32 {
                                continue;
                            }
                            // STRICT Rule #19: Zero orthogonal touch with ANY other fluid!
                            let mut touches_other = false;
                            for nd in 0..4 {
                                let ax = nx + DX[nd];
                                let ay = ny + DY[nd];
                                if in_b(ax, ay) {
                                    let fo = fluid_owner[idx(ax, ay)];
                                    if fo >= 0 && fo != net.id as i32 {
                                        touches_other = true;
                                        break;
                                    }
                                }
                            }
                            if touches_other {
                                continue;
                            }
                            let cong = if surf_usage[nidx] > 0 { 12.0 + history_cost[nidx] } else { history_cost[nidx] * 0.2 };
                            let ng = cur.g + 1.0 + cong;
                            if stamp[nidx] != cur_stamp || ng < g_score[nidx] {
                                stamp[nidx] = cur_stamp;
                                g_score[nidx] = ng;
                                parent_tile[nidx] = ci as i32;
                                parent_dir[nidx] = d as u8;
                                parent_kind[nidx] = 0;
                                parent_span[nidx] = 1;
                                let h = ((tx - nx).abs() + (ty - ny).abs()) as f32;
                                heap.push(AStarNode { x: nx, y: ny, dir: d, g: ng, f: ng + h });
                            }
                        }
                        // 2. Atomic Pipe-to-ground jump + straight exit (span 2..=10) over obstacles or other fluids!
                        // Requires straight entry (cur.dir == d) and straight surface exit (ex, ey) so pipe-to-ground ALWAYS connects!
                        // Never on a machine's port tile, which needs a plain pipe.
                        if parent_tile[ci] >= 0 && parent_kind[ci] == 0 && !fluid_port_reserved[ci] {
                            let d = parent_dir[ci] as usize;
                            for sp in 2..=10 {
                                let lx = cur.x + DX[d] * sp;
                                let ly = cur.y + DY[d] * sp;
                                let ex = cur.x + DX[d] * (sp + 1);
                                let ey = cur.y + DY[d] * (sp + 1);
                                if !in_b(lx, ly) || !in_b(ex, ey) {
                                    break;
                                }
                                let lidx = idx(lx, ly);
                                let eidx = idx(ex, ey);
                                if solid[lidx] || (solid[eidx] && !(ex == tx && ey == ty)) {
                                    continue;
                                }
                                if pipe_ug_end[lidx]
                                    || pipe_ug_end[eidx]
                                    || fluid_port_reserved[lidx]
                                    || fluid_owner[lidx] >= 0
                                    || (0..=sp).any(|k| pipe_ug_span[d & 1][idx(cur.x + DX[d] * k, cur.y + DY[d] * k)])
                                {
                                    continue;
                                }
                                if (pin_owner[lidx] >= 0 && pin_owner[lidx] != net.id as i32)
                                    || (pin_owner[eidx] >= 0 && pin_owner[eidx] != net.id as i32)
                                {
                                    continue;
                                }
                                // Neither landing pipe-to-ground nor exit pipe may touch another fluid
                                let mut bad_land = false;
                                for &(cx2, cy2) in &[(lx, ly), (ex, ey)] {
                                    for nd in 0..4 {
                                        let ax = cx2 + DX[nd];
                                        let ay = cy2 + DY[nd];
                                        if in_b(ax, ay) {
                                            let fo = fluid_owner[idx(ax, ay)];
                                            if fo >= 0 && fo != net.id as i32 {
                                                bad_land = true;
                                                break;
                                            }
                                        }
                                    }
                                    if bad_land {
                                        break;
                                    }
                                }
                                if bad_land {
                                    continue;
                                }
                                let cong = if surf_usage[lidx] > 0 || surf_usage[eidx] > 0 {
                                    16.0 + history_cost[lidx] + history_cost[eidx]
                                } else {
                                    (history_cost[lidx] + history_cost[eidx]) * 0.2
                                };
                                let ng = cur.g + 4.5 + (sp as f32) * 0.2 + cong;
                                if stamp[eidx] != cur_stamp || ng < g_score[eidx] {
                                    stamp[eidx] = cur_stamp;
                                    g_score[eidx] = ng;
                                    parent_tile[eidx] = ci as i32;
                                    parent_dir[eidx] = d as u8;
                                    parent_kind[eidx] = 1;
                                    parent_span[eidx] = sp;
                                    let h = ((tx - ex).abs() + (ty - ey).abs()) as f32;
                                    heap.push(AStarNode { x: ex, y: ey, dir: d, g: ng, f: ng + h });
                                }
                            }
                        }
                    }
                    if !found {
                        net_ok = false;
                        break;
                    }
                    // Reconstruct fluid path
                    let mut p_cur = idx(tx, ty) as i32;
                    while p_cur >= 0 {
                        let pi = p_cur as usize;
                        let px = (pi % gw) as i32;
                        let py = (pi / gw) as i32;
                        let par = parent_tile[pi];
                        if par < 0 {
                            break;
                        }
                        let d = parent_dir[pi] as usize;
                        if parent_kind[pi] == 1 {
                            let sx = (par as usize % gw) as i32;
                            let sy = (par as usize / gw) as i32;
                            let sp = parent_span[pi];
                            let lx = sx + DX[d] * sp;
                            let ly = sy + DY[d] * sp;
                            // pipe-to-ground direction points toward its above-ground side!
                            // (px, py) is the regular surface exit pipe right past (lx, ly)!
                            pipes_out.push((px, py, false, 0));
                            pipes_out.push((lx, ly, true, F_DIR[d]));
                            pipes_out.push((sx, sy, true, F_DIR[opp_d(d)]));
                            surf_usage[par as usize] += 1;
                            surf_usage[idx(lx, ly)] += 1;
                            surf_usage[pi] += 1;
                            fluid_owner[par as usize] = net.id as i32;
                            fluid_owner[idx(lx, ly)] = net.id as i32;
                            fluid_owner[pi] = net.id as i32;
                            pipe_ug_end[par as usize] = true;
                            pipe_ug_end[idx(lx, ly)] = true;
                            for k in 0..=sp {
                                pipe_ug_span[d & 1][idx(sx + DX[d] * k, sy + DY[d] * k)] = true;
                            }
                            tree.push((px, py));
                        } else if pipe_ug_end[pi] {
                            // Entry of the jump above: already emitted as pipe-to-ground, not a branch point
                        } else {
                            pipes_out.push((px, py, false, 0));
                            surf_usage[pi] += 1;
                            fluid_owner[pi] = net.id as i32;
                            tree.push((px, py));
                        }
                        p_cur = par;
                    }
                }
                net_ok = net_ok && fluid_net_connected(&pipes_out, &srcs, &dsts);
                if net_ok {
                    net_fluid_pipes.insert(net.id, pipes_out);
                    routed_nets_cnt += 1;
                } else {
                    all_nets_found = false;
                }
                continue;
            }

            // ITEM NET: Daisy-chain TSP ordering: srcs[0..m] -> dsts[0..k]
            // Guarantees a 100% legal single directed Factorio belt line with ZERO invalid multi-output forks!
            let mut chain: Vec<(i32, i32)> = Vec::new();
            let mut rem_s = srcs.clone();
            let mut cur_pt = rem_s.remove(0);
            chain.push(cur_pt);
            while !rem_s.is_empty() {
                let best_i = rem_s
                    .iter()
                    .enumerate()
                    .min_by_key(|(_, &(x, y))| (x - cur_pt.0).abs() + (y - cur_pt.1).abs())
                    .map(|(i, _)| i)
                    .unwrap_or(0);
                cur_pt = rem_s.remove(best_i);
                chain.push(cur_pt);
            }
            let mut rem_d = dsts.clone();
            // Keep final East exit OR T-junction arm as the very last waypoint!
            let final_exit = if net.is_final_output || net.is_byproduct || forced_dst_pin.contains_key(&net.id) {
                rem_d.pop()
            } else {
                None
            };
            while !rem_d.is_empty() {
                let best_i = rem_d
                    .iter()
                    .enumerate()
                    .min_by_key(|(_, &(x, y))| (x - cur_pt.0).abs() + (y - cur_pt.1).abs())
                    .map(|(i, _)| i)
                    .unwrap_or(0);
                cur_pt = rem_d.remove(best_i);
                chain.push(cur_pt);
            }
            if let Some(fe) = final_exit {
                chain.push(fe);
            }
            // Deduplicate waypoints so each (x, y) appears at most ONCE in the daisy-chain!
            let mut dedup_chain: Vec<(i32, i32)> = Vec::with_capacity(chain.len());
            let mut seen_wp: HashSet<(i32, i32)> = HashSet::new();
            for pt in chain {
                if seen_wp.insert(pt) {
                    dedup_chain.push(pt);
                }
            }
            let chain = dedup_chain;

            let mut full_segs: Vec<RouteSeg> = Vec::new();
            let mut own_used = vec![false; g_size];
            let mut future_wp = vec![false; g_size];
            for &(wx, wy) in chain.iter().skip(1) {
                future_wp[idx(wx, wy)] = true;
            }
            let mut net_ok = true;
            let mut prev_inc_dir: Option<usize> = if let Some(&(_, d_out)) = forced_src_pin.get(&net.id) {
                Some(d_out)
            } else if net.is_raw_input {
                Some(2)
            } else {
                None
            };

            for w_idx in 0..(chain.len().saturating_sub(1)) {
                let (sx, sy) = chain[w_idx];
                let (tx, ty) = chain[w_idx + 1];
                // Unlock current target (tx, ty) while keeping all later waypoints strictly forbidden!
                future_wp[idx(tx, ty)] = false;
                if sx == tx && sy == ty {
                    continue;
                }
                cur_stamp += 1;
                let si = idx(sx, sy);
                stamp[si] = cur_stamp;
                g_score[si] = 0.0;
                parent_tile[si] = -1;
                let mut heap = BinaryHeap::new();
                heap.push(AStarNode {
                    x: sx,
                    y: sy,
                    dir: prev_inc_dir.unwrap_or(1),
                    g: 0.0,
                    f: ((tx - sx).abs() + (ty - sy).abs()) as f32,
                });

                let mut found = false;
                while let Some(cur) = heap.pop() {
                    let ci = idx(cur.x, cur.y);
                    if cur.g > g_score[ci] + 1e-4 {
                        continue;
                    }
                    if cur.x == tx && cur.y == ty {
                        found = true;
                        break;
                    }

                    // Forbid 180-degree U-turns BOTH mid-path AND when leaving a waypoint (never point head-on into own incoming belt!)
                    let forbidden_dir: Option<usize> = if parent_tile[ci] >= 0 {
                        Some(opp_d(cur.dir))
                    } else {
                        prev_inc_dir.map(opp_d)
                    };

                    // 1. Surface belt move (1 tile)
                    for d in 0..4 {
                        if forbidden_dir == Some(d) {
                            continue;
                        }
                        let nx = cur.x + DX[d];
                        let ny = cur.y + DY[d];
                        if !in_b(nx, ny) {
                            continue;
                        }
                        let nidx = idx(nx, ny);
                        if solid[nidx] || own_used[nidx] || future_wp[nidx] {
                            continue;
                        }
                        if pin_owner[nidx] >= 0 && pin_owner[nidx] != net.id as i32 {
                            continue;
                        }
                        let turn_pen = if cur.dir != d && parent_tile[ci] >= 0 { 0.25 } else { 0.0 };
                        let cong = if surf_usage[nidx] > 0 {
                            16.0 + (surf_usage[nidx] as f32) * 14.0 + history_cost[nidx]
                        } else {
                            history_cost[nidx] * 0.15
                        };
                        let ng = cur.g + 1.0 + turn_pen + cong;
                        if stamp[nidx] != cur_stamp || ng < g_score[nidx] {
                            stamp[nidx] = cur_stamp;
                            g_score[nidx] = ng;
                            parent_tile[nidx] = ci as i32;
                            parent_dir[nidx] = d as u8;
                            parent_kind[nidx] = 0;
                            parent_span[nidx] = 1;
                            let h = ((tx - nx).abs() + (ty - ny).abs()) as f32;
                            heap.push(AStarNode { x: nx, y: ny, dir: d, g: ng, f: ng + h });
                        }
                    }

                    // 2. Atomic Underground Jump + Straight Exit (Tier 0 = primary, Tier 1 = alt for 2D Belt Weaving!)
                    // Places ug_in at cur, ug_out at cur + d*sp, and exits straight onto surface tile cur + d*(sp+1)!
                    // RULE #27: An underground-belt input MUST be entered STRAIGHT IN LINE (d == incoming_dir) so
                    // side-loaded single lanes NEVER hit the closed underground hood!
                    let is_raw_entry = parent_tile[ci] < 0 && w_idx == 0 && (net.is_raw_input || forced_src_pin.contains_key(&net.id));
                    let required_ug_dir: Option<usize> = if parent_tile[ci] >= 0 {
                        Some(cur.dir)
                    } else {
                        prev_inc_dir
                    };
                    if !is_raw_entry {
                        let max_tiers = if spec.allow_belt_weaving { 2 } else { 1 };
                        for tier in 0..max_tiers {
                            // The slower woven belt must carry this net
                            if tier == 1 && net.rate_per_sec > spec.belt_alt_capacity + 1e-9 {
                                continue;
                            }
                            let max_sp = (if tier == 0 { spec.belt_ug_max_gap } else { spec.belt_alt_ug_max_gap }) + 1;
                            for d in 0..4 {
                                if let Some(req_d) = required_ug_dir {
                                    if d != req_d {
                                        continue;
                                    }
                                }
                                if forbidden_dir == Some(d) {
                                    continue;
                                }
                                let is_horiz = d == 1 || d == 3;
                                let ug_arr = if is_horiz { &ug_usage_h[tier] } else { &ug_usage_v[tier] };
                                if ug_arr[ci] > 0 {
                                    continue;
                                }
                                let mut has_obstacle = false;
                                let mut ug_blocked = false;
                                for sp in 2..=max_sp {
                                    let mx_mid = cur.x + DX[d] * (sp - 1);
                                    let my_mid = cur.y + DY[d] * (sp - 1);
                                    if !in_b(mx_mid, my_mid) {
                                        break;
                                    }
                                    // Never jump past the target waypoint (tx, ty) itself!
                                    if mx_mid == tx && my_mid == ty {
                                        break;
                                    }
                                    let midx = idx(mx_mid, my_mid);
                                    if solid[midx] || surf_usage[midx] > 0 || own_used[midx] || pin_owner[midx] >= 0 {
                                        has_obstacle = true;
                                    }
                                    if ug_arr[midx] > 0 {
                                        ug_blocked = true;
                                        break;
                                    }
                                    // Underground output tile (lx, ly)
                                    let lx = cur.x + DX[d] * sp;
                                    let ly = cur.y + DY[d] * sp;
                                    // Straight surface exit tile (ex, ey) right past ug_output!
                                    let ex = cur.x + DX[d] * (sp + 1);
                                    let ey = cur.y + DY[d] * (sp + 1);
                                    if !in_b(lx, ly) || !in_b(ex, ey) {
                                        break;
                                    }
                                    // Rule #2: Never build an underground tunnel over empty air!
                                    if !has_obstacle {
                                        continue;
                                    }
                                    let lidx = idx(lx, ly);
                                    let eidx = idx(ex, ey);
                                    if solid[lidx] || own_used[lidx] || future_wp[lidx] || ug_arr[lidx] > 0 {
                                        continue;
                                    }
                                    if pin_owner[lidx] >= 0 && pin_owner[lidx] != net.id as i32 {
                                        continue;
                                    }
                                    if solid[eidx] || own_used[eidx] || future_wp[eidx] {
                                        continue;
                                    }
                                    if pin_owner[eidx] >= 0 && pin_owner[eidx] != net.id as i32 {
                                        continue;
                                    }
                                    let cong_l = if surf_usage[lidx] > 0 {
                                        16.0 + (surf_usage[lidx] as f32) * 14.0 + history_cost[lidx]
                                    } else {
                                        history_cost[lidx] * 0.15
                                    };
                                    let cong_e = if surf_usage[eidx] > 0 {
                                        16.0 + (surf_usage[eidx] as f32) * 14.0 + history_cost[eidx]
                                    } else {
                                        history_cost[eidx] * 0.15
                                    };
                                    let weave_pen = if tier == 1 { 0.8 } else { 0.0 };
                                    let ng = cur.g + 4.2 + weave_pen + (sp as f32) * 0.15 + cong_l + cong_e;
                                    if stamp[eidx] != cur_stamp || ng < g_score[eidx] {
                                        stamp[eidx] = cur_stamp;
                                        g_score[eidx] = ng;
                                        parent_tile[eidx] = ci as i32;
                                        parent_dir[eidx] = d as u8;
                                        parent_kind[eidx] = (tier + 1) as u8;
                                        parent_span[eidx] = sp;
                                        let h = ((tx - ex).abs() + (ty - ey).abs()) as f32;
                                        heap.push(AStarNode { x: ex, y: ey, dir: d, g: ng, f: ng + h });
                                    }
                                }
                                if ug_blocked {
                                    continue;
                                }
                            }
                        }
                    }
                }

                if !found {
                    net_ok = false;
                    break;
                }

                // Backtrack segment from target to start
                let mut rev: Vec<RouteSeg> = Vec::new();
                let mut p_cur = idx(tx, ty) as i32;
                while p_cur >= 0 {
                    let pi = p_cur as usize;
                    let par = parent_tile[pi];
                    if par < 0 {
                        break;
                    }
                    let sx_p = (par as usize % gw) as i32;
                    let sy_p = (par as usize / gw) as i32;
                    let d = parent_dir[pi] as usize;
                    let k = parent_kind[pi];
                    let sp = parent_span[pi];
                    let kind = if k == 0 {
                        StepKind::Surface
                    } else {
                        StepKind::Underground { tier: k - 1, span: sp }
                    };
                    rev.push(RouteSeg { x: sx_p, y: sy_p, dir: d, kind });
                    p_cur = par;
                }
                rev.reverse();
                // Verify zero self-overlap within rev (e.g. looping back onto own ug_output)
                let mut rev_seen: HashSet<(i32, i32)> = HashSet::new();
                let mut rev_clean = true;
                for seg in &rev {
                    if !rev_seen.insert((seg.x, seg.y)) {
                        rev_clean = false;
                        break;
                    }
                    if let StepKind::Underground { span, .. } = seg.kind {
                        let ox = seg.x + DX[seg.dir] * span;
                        let oy = seg.y + DY[seg.dir] * span;
                        if !rev_seen.insert((ox, oy)) {
                            rev_clean = false;
                            break;
                        }
                    }
                }
                if !rev_clean || rev_seen.contains(&(tx, ty)) {
                    net_ok = false;
                    break;
                }
                // Mark all traversed tiles as own_used EXCEPT the destination waypoint (tx, ty)
                // which will be the starting tile of w_idx + 1 (we mark it at the very end of the net)!
                for seg in &rev {
                    let si2 = idx(seg.x, seg.y);
                    own_used[si2] = true;
                    surf_usage[si2] += 1;
                    if let StepKind::Underground { tier, span } = seg.kind {
                        let is_h = seg.dir == 1 || seg.dir == 3;
                        let ug_arr = if is_h { &mut ug_usage_h[tier as usize] } else { &mut ug_usage_v[tier as usize] };
                        for st in 0..=span {
                            let ux = seg.x + DX[seg.dir] * st;
                            let uy = seg.y + DY[seg.dir] * st;
                            if in_b(ux, uy) {
                                ug_arr[idx(ux, uy)] += 1;
                            }
                        }
                        let ex = seg.x + DX[seg.dir] * span;
                        let ey = seg.y + DY[seg.dir] * span;
                        if in_b(ex, ey) {
                            own_used[idx(ex, ey)] = true;
                            surf_usage[idx(ex, ey)] += 1;
                        }
                    }
                }
                if let Some(last_s) = rev.last() {
                    prev_inc_dir = Some(last_s.dir);
                }
                full_segs.extend(rev);
            }

            if net_ok {
                // Add final terminal belt tile facing outward (EAST for final exit, or last seg direction)
                if let Some(&(lx, ly)) = chain.last() {
                    own_used[idx(lx, ly)] = true;
                    surf_usage[idx(lx, ly)] += 1;
                    let fdir = if let Some(&fd) = fixed_tip_dir.get(&net.id) {
                        fd
                    } else if net.is_final_output || net.is_byproduct {
                        1 // EAST
                    } else {
                        full_segs.last().map(|s| s.dir).unwrap_or(1)
                    };
                    full_segs.push(RouteSeg { x: lx, y: ly, dir: fdir, kind: StepKind::Surface });
                }
                net_paths.insert(net.id, full_segs);
                routed_nets_cnt += 1;
            } else {
                all_nets_found = false;
            }
        }

        // Check surface congestion conflicts!
        let mut conflicts = 0usize;
        for t in 0..g_size {
            if surf_usage[t] > 1 {
                // Allow a single net to touch its own waypoint twice — check true cross-net overlap below!
                history_cost[t] += 4.5 + (pf_iter as f32) * 2.5;
                conflicts += 1;
            }
        }
        // True cross-net tile collision AND Factorio zero-side-loading check!
        let mut tile_owner_check: Vec<i32> = vec![-1; g_size];
        let mut true_conflicts = 0usize;
        for (&nid, segs) in &net_paths {
            let mut my_tiles = HashSet::new();
            for s in segs {
                my_tiles.insert(idx(s.x, s.y));
                if let StepKind::Underground { span, .. } = s.kind {
                    let ex = s.x + DX[s.dir] * span;
                    let ey = s.y + DY[s.dir] * span;
                    if in_b(ex, ey) {
                        my_tiles.insert(idx(ex, ey));
                    }
                }
            }
            for ti in my_tiles {
                if tile_owner_check[ti] >= 0 && tile_owner_check[ti] != nid as i32 {
                    true_conflicts += 1;
                    history_cost[ti] += 10.0 + (pf_iter as f32) * 4.0;
                } else {
                    tile_owner_check[ti] = nid as i32;
                }
            }
        }
        // Fix final-tile direction of each non-exit, non-T-arm net so its tip NEVER points into another net's belt!
        for net in &eff_nets {
            if net.kind != "item" || net.is_final_output || net.is_byproduct || fixed_tip_dir.contains_key(&net.id) {
                continue;
            }
            if let Some(segs) = net_paths.get_mut(&net.id) {
                let inc_dir = if segs.len() >= 2 { Some(segs[segs.len() - 2].dir) } else { None };
                if let Some(last_seg) = segs.last_mut() {
                    if matches!(last_seg.kind, StepKind::Surface) {
                        let cur_fx = last_seg.x + DX[last_seg.dir];
                        let cur_fy = last_seg.y + DY[last_seg.dir];
                        let cur_bad = in_b(cur_fx, cur_fy)
                            && tile_owner_check[idx(cur_fx, cur_fy)] >= 0
                            && tile_owner_check[idx(cur_fx, cur_fy)] != net.id as i32;
                        if cur_bad {
                            // Rotate tip to face any direction that does NOT point into another belt net OR back into itself!
                            for cand_d in 0..4 {
                                if inc_dir == Some(opp_d(cand_d)) {
                                    continue;
                                }
                                let fx = last_seg.x + DX[cand_d];
                                let fy = last_seg.y + DY[cand_d];
                                let bad = in_b(fx, fy)
                                    && tile_owner_check[idx(fx, fy)] >= 0;
                                if !bad {
                                    last_seg.dir = cand_d;
                                    break;
                                }
                            }
                        }
                    }
                }
            }
        }
        // Exact Factorio belt side-loading check: NO surface belt or underground-output of net A
        // may push forward into ANY belt tile belonging to net B != net A (EXCEPT intentional T-junction arms into M!)
        let mut belt_tile_owner: Vec<i32> = vec![-1; g_size];
        for &(m_idx, ab_id) in &merge_center_owner {
            belt_tile_owner[m_idx] = ab_id;
        }
        for (&nid, segs) in &net_paths {
            for s in segs {
                belt_tile_owner[idx(s.x, s.y)] = nid as i32;
                if let StepKind::Underground { span, .. } = s.kind {
                    let ex = s.x + DX[s.dir] * span;
                    let ey = s.y + DY[s.dir] * span;
                    if in_b(ex, ey) {
                        belt_tile_owner[idx(ex, ey)] = nid as i32;
                    }
                }
            }
        }
        for (&nid, segs) in &net_paths {
            let mut ug_in_set: HashSet<(i32, i32)> = HashSet::new();
            for s in segs {
                if matches!(s.kind, StepKind::Underground { .. }) {
                    ug_in_set.insert((s.x, s.y));
                }
            }
            for s in segs {
                match s.kind {
                    StepKind::Surface => {
                        if ug_in_set.contains(&(s.x, s.y)) {
                            continue;
                        }
                        let fx = s.x + DX[s.dir];
                        let fy = s.y + DY[s.dir];
                        if merge_arm_target.get(&(nid, (s.x, s.y))) == Some(&(fx, fy)) {
                            continue; // Intentional 2-lane T-junction merge into M!
                        }
                        if in_b(fx, fy) {
                            let fown = belt_tile_owner[idx(fx, fy)];
                            if fown >= 0 && fown != nid as i32 {
                                true_conflicts += 1;
                                history_cost[idx(s.x, s.y)] += 12.0 + (pf_iter as f32) * 5.0;
                                history_cost[idx(fx, fy)] += 12.0 + (pf_iter as f32) * 5.0;
                            }
                        }
                    }
                    StepKind::Underground { span, .. } => {
                        // Underground output at (ox, oy) pushes forward onto (ox + DX, oy + DY)
                        let ox = s.x + DX[s.dir] * span;
                        let oy = s.y + DY[s.dir] * span;
                        let fx = ox + DX[s.dir];
                        let fy = oy + DY[s.dir];
                        if in_b(fx, fy) {
                            let fown = belt_tile_owner[idx(fx, fy)];
                            if fown >= 0 && fown != nid as i32 {
                                true_conflicts += 1;
                                history_cost[idx(ox, oy)] += 12.0 + (pf_iter as f32) * 5.0;
                                history_cost[idx(fx, fy)] += 12.0 + (pf_iter as f32) * 5.0;
                            }
                        }
                    }
                }
            }
        }
        for (&nid, pipes) in &net_fluid_pipes {
            let mut my_tiles = HashSet::new();
            for &(px, py, _, _) in pipes {
                if in_b(px, py) {
                    my_tiles.insert(idx(px, py));
                }
            }
            for ti in my_tiles {
                if tile_owner_check[ti] >= 0 && tile_owner_check[ti] != nid as i32 {
                    true_conflicts += 1;
                    history_cost[ti] += 10.0 + (pf_iter as f32) * 4.0;
                } else {
                    tile_owner_check[ti] = nid as i32;
                }
            }
        }

        if all_nets_found && true_conflicts == 0 {
            all_clean = true;
            break;
        }
        let _ = conflicts;
    }

    // Emit placed belts, undergrounds, pipes, and final East output signposts!
    let mut final_ents = base_entities;
    let mut placed_belt_tile: HashSet<(i32, i32)> = HashSet::new();
    let mut wirelength = 0i32;

    for net in &eff_nets {
        let role = if net.is_raw_input || forced_src_pin.contains_key(&net.id) { "in_belt" } else { "out_belt" };
        if let Some(segs) = net_paths.get(&net.id) {
            // Track which tiles are underground outputs so we don't overwrite them with regular belts!
            let mut ug_outputs: HashMap<(i32, i32), (usize, u8)> = HashMap::new();
            let mut ug_inputs: HashMap<(i32, i32), (usize, u8)> = HashMap::new();
            for s in segs {
                if let StepKind::Underground { tier, span } = s.kind {
                    ug_inputs.insert((s.x, s.y), (s.dir, tier));
                    ug_outputs.insert((s.x + DX[s.dir] * span, s.y + DY[s.dir] * span), (s.dir, tier));
                }
            }
            for s in segs {
                if let StepKind::Underground { tier, span } = s.kind {
                    let uname = if tier == 0 { &spec.belt_ug_name } else { &spec.belt_alt_ug_name };
                    if placed_belt_tile.insert((s.x, s.y)) {
                        final_ents.push(OutEntity {
                            name: uname.clone(),
                            x: s.x,
                            y: s.y,
                            width: 1,
                            height: 1,
                            direction: F_DIR[s.dir],
                            quality: spec.quality.clone(),
                            recipe: None,
                            modules: HashMap::new(),
                            io_type: Some("input".to_string()),
                            role: role.to_string(),
                            icon_name: None,
                            icon_type: "item".to_string(),
                            fluid_name: None,
                        });
                        wirelength += 1;
                    }
                    let ex = s.x + DX[s.dir] * span;
                    let ey = s.y + DY[s.dir] * span;
                    if placed_belt_tile.insert((ex, ey)) {
                        final_ents.push(OutEntity {
                            name: uname.clone(),
                            x: ex,
                            y: ey,
                            width: 1,
                            height: 1,
                            direction: F_DIR[s.dir],
                            quality: spec.quality.clone(),
                            recipe: None,
                            modules: HashMap::new(),
                            io_type: Some("output".to_string()),
                            role: role.to_string(),
                            icon_name: None,
                            icon_type: "item".to_string(),
                            fluid_name: None,
                        });
                        wirelength += 1;
                    }
                } else if !ug_inputs.contains_key(&(s.x, s.y)) && !ug_outputs.contains_key(&(s.x, s.y)) {
                    if placed_belt_tile.insert((s.x, s.y)) {
                        final_ents.push(OutEntity {
                            name: spec.belt_name.clone(),
                            x: s.x,
                            y: s.y,
                            width: 1,
                            height: 1,
                            direction: F_DIR[s.dir],
                            quality: spec.quality.clone(),
                            recipe: None,
                            modules: HashMap::new(),
                            io_type: None,
                            role: role.to_string(),
                            icon_name: None,
                            icon_type: "item".to_string(),
                            fluid_name: None,
                        });
                        wirelength += 1;
                    }
                }
            }
        }
        if let Some(pipes) = net_fluid_pipes.get(&net.id) {
            for &(px, py, is_ug, pdir) in pipes {
                if placed_belt_tile.insert((px, py)) {
                    final_ents.push(OutEntity {
                        name: if is_ug { "pipe-to-ground".to_string() } else { "pipe".to_string() },
                        x: px,
                        y: py,
                        width: 1,
                        height: 1,
                        direction: pdir,
                        quality: spec.quality.clone(),
                        recipe: None,
                        modules: HashMap::new(),
                        io_type: None,
                        role: "pipe".to_string(),
                        icon_name: None,
                        icon_type: "fluid".to_string(),
                        fluid_name: Some(net.item_name.clone()),
                    });
                    wirelength += 1;
                }
            }
        }
        // Output signpost beside final output / byproduct
        if spec.add_io_signposts && (net.is_final_output || net.is_byproduct) {
            if let Some(&(ex, ey)) = net_dst_pins.get(&net.id).and_then(|v| v.last()) {
                for dy in [-1, 1] {
                    let sy = ey + dy;
                    if in_b(ex, sy) && !solid[idx(ex, sy)] && !placed_belt_tile.contains(&(ex, sy)) {
                        solid[idx(ex, sy)] = true;
                        final_ents.push(OutEntity {
                            name: "display-panel".to_string(),
                            x: ex,
                            y: sy,
                            width: 1,
                            height: 1,
                            direction: 0,
                            quality: spec.quality.clone(),
                            recipe: None,
                            modules: HashMap::new(),
                            io_type: None,
                            role: "signpost".to_string(),
                            icon_name: Some(net.item_name.clone()),
                            icon_type: net.kind.clone(),
                            fluid_name: None,
                        });
                        break;
                    }
                }
            }
        }
    }

    RoutedResult {
        entities: final_ents,
        width: gw as i32,
        height: gh as i32,
        wirelength,
        direct_insertions,
        mixed_belts_count,
        routed_nets: routed_nets_cnt,
        total_nets: eff_nets.len(),
        ok: all_clean,
    }
}
