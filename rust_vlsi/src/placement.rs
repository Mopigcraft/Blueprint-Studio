use crate::types::{MachineSpec, ProblemSpec, SeedPlacement};

#[derive(Clone)]
pub struct Rng(pub u64);

impl Rng {
    pub fn new(seed: u64) -> Self {
        Self(if seed == 0 { 0x9E3779B97F4A7C15 } else { seed })
    }
    #[inline]
    pub fn next_u64(&mut self) -> u64 {
        let mut x = self.0;
        x ^= x >> 12;
        x ^= x << 25;
        x ^= x >> 27;
        self.0 = x;
        x.wrapping_mul(0x2545F4914F6CDD1D)
    }
    #[inline]
    pub fn gen_range(&mut self, lo: i32, hi: i32) -> i32 {
        if hi <= lo {
            return lo;
        }
        lo + (self.next_u64() % ((hi - lo) as u64)) as i32
    }
    #[inline]
    pub fn gen_usize(&mut self, n: usize) -> usize {
        if n <= 1 {
            return 0;
        }
        (self.next_u64() as usize) % n
    }
    #[inline]
    pub fn gen_f64(&mut self) -> f64 {
        ((self.next_u64() >> 11) as f64) * (1.0 / ((1u64 << 53) as f64))
    }
}

#[derive(Clone, Debug)]
pub struct Placement {
    pub mx: Vec<i32>,
    pub my: Vec<i32>,
    pub bx: Vec<i32>,
    pub by: Vec<i32>,
    pub cost: f64,
}

#[inline]
fn rects_overlap(ax: i32, ay: i32, aw: i32, ah: i32, bx: i32, by: i32, bw: i32, bh: i32, pad: i32) -> bool {
    ax - pad < bx + bw && ax + aw + pad > bx && ay - pad < by + bh && ay + ah + pad > by
}

pub fn count_beacons_for_machine(
    mx: i32,
    my: i32,
    mw: i32,
    mh: i32,
    bx: &[i32],
    by: &[i32],
) -> usize {
    let mut cnt = 0usize;
    for i in 0..bx.len() {
        if bx[i] - 3 < mx + mw && bx[i] + 6 > mx && by[i] - 3 < my + mh && by[i] + 6 > my {
            cnt += 1;
        }
    }
    cnt
}

/// Crafts per second of one machine reached by `beacons` beacons.
pub fn crafts_per_sec(m: &MachineSpec, beacons: usize, spec: &ProblemSpec) -> f64 {
    let beacon_speed = spec.beacon_efficiency * (beacons as f64).sqrt() * 2.0 * spec.beacon_speed_per_mod;
    m.base_speed * (1.0 + m.module_speed_bonus + beacon_speed).max(0.2) / m.energy_required
}

pub fn beacon_hits(
    bx: i32,
    by: i32,
    mx: &[i32],
    my: &[i32],
    spec: &ProblemSpec,
) -> usize {
    let mut hits = 0usize;
    for (i, m) in spec.machines.iter().enumerate() {
        if bx - 3 < mx[i] + m.w && bx + 6 > mx[i] && by - 3 < my[i] + m.h && by + 6 > my[i] {
            hits += 1;
        }
    }
    hits
}

pub fn check_valid_machine_pos(
    idx: usize,
    nx: i32,
    ny: i32,
    mx: &[i32],
    my: &[i32],
    bx: &[i32],
    by: &[i32],
    spec: &ProblemSpec,
    max_w: i32,
    max_h: i32,
) -> bool {
    let m = &spec.machines[idx];
    if nx < 0 || ny < 0 || nx + m.w > max_w || ny + m.h > max_h {
        return false;
    }
    for (j, o) in spec.machines.iter().enumerate() {
        if j == idx {
            continue;
        }
        // Same-stage machines can touch horizontally (pad=0) if non-fluid; different stages need >=1 tile gap for inserters/routing!
        let same_stage = m.stage_idx == o.stage_idx;
        let pad = if same_stage && !m.is_fluid { 0 } else { 1 };
        if rects_overlap(nx, ny, m.w, m.h, mx[j], my[j], o.w, o.h, pad) {
            return false;
        }
        // Even for same-stage machines, leave vertical gap >= 2 if stacked vertically so inserters+belts fit!
        if same_stage && nx < mx[j] + o.w && nx + m.w > mx[j] {
            let v_gap = if ny >= my[j] + o.h {
                ny - (my[j] + o.h)
            } else if my[j] >= ny + m.h {
                my[j] - (ny + m.h)
            } else {
                -1
            };
            if v_gap >= 0 && v_gap < 2 {
                return false;
            }
        }
    }
    for k in 0..bx.len() {
        // Leave >= 1 tile clearance between beacons and machines so inserters/belts fit (beacon aura reaches 3 tiles!)
        if rects_overlap(nx, ny, m.w, m.h, bx[k], by[k], 3, 3, 1) {
            return false;
        }
    }
    true
}

pub fn check_valid_beacon_pos(
    b_idx: Option<usize>,
    nx: i32,
    ny: i32,
    mx: &[i32],
    my: &[i32],
    bx: &[i32],
    by: &[i32],
    spec: &ProblemSpec,
    max_w: i32,
    max_h: i32,
) -> bool {
    if nx < 0 || ny < 0 || nx + 3 > max_w || ny + 3 > max_h {
        return false;
    }
    for (j, m) in spec.machines.iter().enumerate() {
        if rects_overlap(nx, ny, 3, 3, mx[j], my[j], m.w, m.h, 1) {
            return false;
        }
    }
    for k in 0..bx.len() {
        if Some(k) == b_idx {
            continue;
        }
        if rects_overlap(nx, ny, 3, 3, bx[k], by[k], 3, 3, 0) {
            return false;
        }
    }
    true
}

pub fn evaluate_placement(mx: &[i32], my: &[i32], bx: &[i32], by: &[i32], spec: &ProblemSpec) -> f64 {
    let mut min_x = i32::MAX;
    let mut min_y = i32::MAX;
    let mut max_x = i32::MIN;
    let mut max_y = i32::MIN;
    for (i, m) in spec.machines.iter().enumerate() {
        min_x = min_x.min(mx[i]);
        min_y = min_y.min(my[i]);
        max_x = max_x.max(mx[i] + m.w);
        max_y = max_y.max(my[i] + m.h);
    }
    for k in 0..bx.len() {
        min_x = min_x.min(bx[k]);
        min_y = min_y.min(by[k]);
        max_x = max_x.max(bx[k] + 3);
        max_y = max_y.max(by[k] + 3);
    }
    let w = (max_x - min_x).max(1) as f64;
    let h = (max_y - min_y).max(1) as f64;
    let area = w * h;
    let aspect = w.max(h) / w.min(h).max(1.0);

    // 1. Half-Perimeter Wirelength (HPWL) across all nets + Direct Insertion bonus!
    let mut hpwl = 0.0f64;
    let mut di_bonus = 0.0f64;
    for net in &spec.nets {
        if net.src_machines.is_empty() && net.dst_machines.is_empty() {
            continue;
        }
        let mut n_min_x = i32::MAX;
        let mut n_max_x = i32::MIN;
        let mut n_min_y = i32::MAX;
        let mut n_max_y = i32::MIN;
        if net.is_raw_input {
            n_min_x = min_x - 2;
            n_min_y = min_y;
        }
        if net.is_final_output || net.is_byproduct {
            n_max_x = max_x + 2;
        }
        for &m_id in net.src_machines.iter().chain(net.dst_machines.iter()) {
            let m = &spec.machines[m_id];
            let cx = mx[m_id] + m.w / 2;
            let cy = my[m_id] + m.h / 2;
            n_min_x = n_min_x.min(cx);
            n_max_x = n_max_x.max(cx);
            n_min_y = n_min_y.min(cy);
            n_max_y = n_max_y.max(cy);
        }
        let span = ((n_max_x - n_min_x).max(0) + (n_max_y - n_min_y).max(0)) as f64;
        let weight = 1.0 + (net.rate_per_sec.min(40.0) * 0.08);
        hpwl += span * weight;

        // Check Direct Insertion adjacency (distance == 1 tile horizontally or vertically!)
        if spec.allow_direct_insertion && net.kind == "item" && !net.src_machines.is_empty() && !net.dst_machines.is_empty() {
            for &s in &net.src_machines {
                let ms = &spec.machines[s];
                for &d in &net.dst_machines {
                    let md = &spec.machines[d];
                    let horiz_adj = (mx[d] == mx[s] + ms.w + 1 || mx[s] == mx[d] + md.w + 1)
                        && (my[s].max(my[d]) < (my[s] + ms.h).min(my[d] + md.h));
                    let vert_adj = (my[d] == my[s] + ms.h + 1 || my[s] == my[d] + md.h + 1)
                        && (mx[s].max(mx[d]) < (mx[s] + ms.w).min(mx[d] + md.w));
                    if horiz_adj || vert_adj {
                        di_bonus += 22.0;
                    }
                }
            }
        }
    }

    // 2. Factorio 2.1 1/sqrt(N) beacon coverage, per-stage throughput deficit & power calculation
    let mut total_speed_boost = 0.0f64;
    let mut total_mw = (bx.len() as f64) * 0.48;
    let mut useless_beacons = 0usize;
    for k in 0..bx.len() {
        let hits = beacon_hits(bx[k], by[k], mx, my, spec);
        if hits == 0 {
            useless_beacons += 1;
        }
    }
    let max_stage = spec.machines.iter().map(|m| m.stage_idx).max().unwrap_or(0);
    let mut stage_prod = vec![0.0f64; max_stage + 1];
    let mut stage_req = vec![0.0f64; max_stage + 1];
    for (i, m) in spec.machines.iter().enumerate() {
        let nb = count_beacons_for_machine(mx[i], my[i], m.w, m.h, bx, by);
        let eff_b = if nb > 0 { spec.beacon_efficiency / (nb as f64).sqrt() } else { 0.0 };
        let b_spd = (nb as f64) * eff_b * 2.0 * spec.beacon_speed_per_mod;
        let b_pwr = (nb as f64) * eff_b * 2.0 * spec.beacon_power_per_mod;
        total_speed_boost += b_spd;
        let spd = m.base_speed * (1.0 + m.module_speed_bonus + b_spd).max(0.2);
        let m_ips = (spd / m.energy_required) * m.result_amount * m.eff_prod;
        stage_prod[m.stage_idx] += m_ips;
        if m.stage_required_ips > stage_req[m.stage_idx] {
            stage_req[m.stage_idx] = m.stage_required_ips;
        }
        total_mw += (m.power_kw * (1.0 + m.module_power_bonus + b_pwr).max(0.2)) / 1000.0;
    }

    // Strongly penalize any stage whose actual production falls short of required throughput (+8% feeder headroom!)
    let mut deficit_pen = 0.0f64;
    for s in 0..=max_stage {
        let target_s = if s < max_stage { stage_req[s] * 1.08 } else { stage_req[s] * 0.98 };
        if target_s > 1e-6 && stage_prod[s] < target_s {
            let miss_ratio = (target_s - stage_prod[s]) / target_s;
            deficit_pen += miss_ratio * 2800.0;
        }
    }

    let useless_pen = (useless_beacons as f64) * 8000.0;
    match spec.objective.as_str() {
        "optimize_space" => area * 2.4 + hpwl * 5.0 + (aspect - 1.35).max(0.0) * 180.0 - di_bonus * 3.0 + deficit_pen + useless_pen,
        // the option "allow long, narrow layouts": the same without the cost of the shape
        "optimize_space_long" => area * 2.4 + hpwl * 5.0 - di_bonus * 3.0 + deficit_pen + useless_pen,
        "max_output_beacons" => area * 0.9 + hpwl * 3.5 - total_speed_boost * 110.0 - di_bonus * 2.5 + deficit_pen + useless_pen,
        "minimize_power" => total_mw * 120.0 + area * 1.1 + hpwl * 3.5 - di_bonus * 2.0 + deficit_pen + useless_pen,
        _ => area * 1.5 + hpwl * 4.5 + (aspect - 1.6).max(0.0) * 120.0 - total_speed_boost * 35.0 - di_bonus * 3.0 + total_mw * 2.0 + deficit_pen + useless_pen,
    }
}

pub fn run_2d_placement_sa(
    spec: &ProblemSpec,
    max_w: i32,
    max_h: i32,
    iterations: u64,
    rng: &mut Rng,
) -> (Placement, u64) {
    run_2d_placement_sa_seeded(spec, max_w, max_h, iterations, rng, None)
}

pub fn run_2d_placement_sa_seeded(
    spec: &ProblemSpec,
    max_w: i32,
    max_h: i32,
    iterations: u64,
    rng: &mut Rng,
    seed: Option<&SeedPlacement>,
) -> (Placement, u64) {
    let n = spec.machines.len();
    let mut mx = vec![0i32; n];
    let mut my = vec![0i32; n];
    let mut bx: Vec<i32> = Vec::new();
    let mut by: Vec<i32> = Vec::new();

    let allow_beacons = spec.beacon_strategy != "none" && !spec.beacon_module.is_empty() && spec.objective != "minimize_power";
    let target_beacons = if !allow_beacons {
        0
    } else if spec.beacon_strategy == "sandwich" || spec.objective == "max_output_beacons" {
        (n * 2).clamp(2, 16)
    } else {
        (n).clamp(1, 8)
    };

    let mut used_warm_seed = false;
    if let Some(sp) = seed {
        if sp.mx.len() == n && sp.my.len() == n {
            // Normalize seed coordinates into [1 .. max_w/max_h] so SA immediately polishes the previous champion!
            let min_sx = sp.mx.iter().chain(sp.bx.iter()).copied().min().unwrap_or(0);
            let min_sy = sp.my.iter().chain(sp.by.iter()).copied().min().unwrap_or(0);
            for i in 0..n {
                let m = &spec.machines[i];
                mx[i] = (sp.mx[i] - min_sx + 1).clamp(0, (max_w - m.w).max(0));
                my[i] = (sp.my[i] - min_sy + 1).clamp(0, (max_h - m.h).max(0));
            }
            if allow_beacons {
                for k in 0..sp.bx.len().min(sp.by.len()) {
                    let nx = sp.bx[k] - min_sx + 1;
                    let ny = sp.by[k] - min_sy + 1;
                    if check_valid_beacon_pos(None, nx, ny, &mx, &my, &bx, &by, spec, max_w, max_h)
                        && beacon_hits(nx, ny, &mx, &my, spec) > 0
                    {
                        bx.push(nx);
                        by.push(ny);
                    }
                }
            }
            used_warm_seed = true;
        }
    }

    if !used_warm_seed {
        // Greedy 2D initial placement grouped by stage (compact 2D grid, NOT 1 vertical stack!)
        let mut placed_ok = vec![false; n];
        let mut cur_x = 2;
        let mut cur_y = 2;
        let mut row_h = 0;
        for i in 0..n {
            let m = &spec.machines[i];
            let mut found = false;
            for attempt_y in (2..(max_h - m.h - 1).max(3)).step_by(1) {
                for attempt_x in (2..(max_w - m.w - 1).max(3)).step_by(1) {
                    let tx = if attempt_y == cur_y && attempt_x < cur_x { cur_x } else { attempt_x };
                    if tx + m.w >= max_w {
                        continue;
                    }
                    let mut ok = true;
                    for j in 0..i {
                        if !placed_ok[j] {
                            continue;
                        }
                        let o = &spec.machines[j];
                        let pad = if m.stage_idx == o.stage_idx && !m.is_fluid { 0 } else { 1 };
                        if rects_overlap(tx, attempt_y, m.w, m.h, mx[j], my[j], o.w, o.h, pad) {
                            ok = false;
                            break;
                        }
                    }
                    if ok {
                        mx[i] = tx;
                        my[i] = attempt_y;
                        placed_ok[i] = true;
                        cur_x = tx + m.w + 1;
                        row_h = row_h.max(m.h);
                        if cur_x + m.w + 2 > max_w {
                            cur_x = 2;
                            cur_y = attempt_y + row_h + 3;
                            row_h = 0;
                        }
                        found = true;
                        break;
                    }
                }
                if found {
                    break;
                }
            }
            if !found {
                mx[i] = (i as i32 * 6) % (max_w - m.w).max(1);
                my[i] = ((i as i32 * 6) / (max_w - m.w).max(1)) * 6;
            }
        }

        for _ in 0..target_beacons {
            for _ in 0..40 {
                let m_i = rng.gen_usize(n);
                let m = &spec.machines[m_i];
                let cand_x = mx[m_i] + rng.gen_range(-3, m.w + 2);
                let cand_y = my[m_i] + rng.gen_range(-4, m.h + 2);
                if check_valid_beacon_pos(None, cand_x, cand_y, &mx, &my, &bx, &by, spec, max_w, max_h)
                    && beacon_hits(cand_x, cand_y, &mx, &my, spec) > 0
                {
                    bx.push(cand_x);
                    by.push(cand_y);
                    break;
                }
            }
        }
    }

    let mut cur_cost = evaluate_placement(&mx, &my, &bx, &by, spec);
    let mut best = Placement { mx: mx.clone(), my: my.clone(), bx: bx.clone(), by: by.clone(), cost: cur_cost };

    let mut evals = 1u64;
    // Warm-start workers use lower starting temperature (local basin-hopping refinement)!
    let t0 = if used_warm_seed { 45.0f64 } else { 180.0f64 };
    let t1 = 0.8f64;

    for step in 0..iterations {
        let frac = (step as f64) / (iterations.max(1) as f64);
        let temp = t0 * (t1 / t0).powf(frac);
        let mv = rng.gen_f64();

        if mv < 0.62 {
            // Move single machine (small jitter OR Direct Insertion snap to connected partner!)
            let i = rng.gen_usize(n);
            let old_x = mx[i];
            let old_y = my[i];
            let (nx, ny) = if rng.gen_f64() < 0.35 && n >= 2 {
                // Snap right next to a randomly picked machine (1-tile gap for Direct Insertion!)
                let j = rng.gen_usize(n);
                let mj = &spec.machines[j];
                let mi = &spec.machines[i];
                match rng.gen_usize(4) {
                    0 => (mx[j] + mj.w + 1, my[j]),
                    1 => (mx[j] - mi.w - 1, my[j]),
                    2 => (mx[j], my[j] + mj.h + 1),
                    _ => (mx[j], my[j] - mi.h - 1),
                }
            } else {
                let rad = if frac < 0.5 { 6 } else { 3 };
                (old_x + rng.gen_range(-rad, rad + 1), old_y + rng.gen_range(-rad, rad + 1))
            };
            if (nx != old_x || ny != old_y) && check_valid_machine_pos(i, nx, ny, &mx, &my, &bx, &by, spec, max_w, max_h) {
                mx[i] = nx;
                my[i] = ny;
                let nc = evaluate_placement(&mx, &my, &bx, &by, spec);
                evals += 1;
                if nc < cur_cost || rng.gen_f64() < ((cur_cost - nc) / temp).exp() {
                    cur_cost = nc;
                    if nc < best.cost {
                        best = Placement { mx: mx.clone(), my: my.clone(), bx: bx.clone(), by: by.clone(), cost: nc };
                    }
                } else {
                    mx[i] = old_x;
                    my[i] = old_y;
                }
            }
        } else if mv < 0.78 && n >= 2 {
            // Swap two same-size machines
            let i = rng.gen_usize(n);
            let j = rng.gen_usize(n);
            if i != j && spec.machines[i].w == spec.machines[j].w && spec.machines[i].h == spec.machines[j].h {
                mx.swap(i, j);
                my.swap(i, j);
                let nc = evaluate_placement(&mx, &my, &bx, &by, spec);
                evals += 1;
                if nc < cur_cost || rng.gen_f64() < ((cur_cost - nc) / temp).exp() {
                    cur_cost = nc;
                    if nc < best.cost {
                        best = Placement { mx: mx.clone(), my: my.clone(), bx: bx.clone(), by: by.clone(), cost: nc };
                    }
                } else {
                    mx.swap(i, j);
                    my.swap(i, j);
                }
            }
        } else if allow_beacons {
            // Move, add, or remove a beacon
            let act = rng.gen_usize(3);
            if act == 0 && !bx.is_empty() {
                let k = rng.gen_usize(bx.len());
                let (ox, oy) = (bx[k], by[k]);
                let nx = ox + rng.gen_range(-4, 5);
                let ny = oy + rng.gen_range(-4, 5);
                if check_valid_beacon_pos(Some(k), nx, ny, &mx, &my, &bx, &by, spec, max_w, max_h) {
                    bx[k] = nx;
                    by[k] = ny;
                    let nc = evaluate_placement(&mx, &my, &bx, &by, spec);
                    evals += 1;
                    if nc < cur_cost || rng.gen_f64() < ((cur_cost - nc) / temp).exp() {
                        cur_cost = nc;
                        if nc < best.cost {
                            best = Placement { mx: mx.clone(), my: my.clone(), bx: bx.clone(), by: by.clone(), cost: nc };
                        }
                    } else {
                        bx[k] = ox;
                        by[k] = oy;
                    }
                }
            } else if act == 1 && bx.len() < target_beacons + 4 {
                let m_i = rng.gen_usize(n);
                let m = &spec.machines[m_i];
                let nx = mx[m_i] + rng.gen_range(-3, m.w + 2);
                let ny = my[m_i] + rng.gen_range(-4, m.h + 2);
                if check_valid_beacon_pos(None, nx, ny, &mx, &my, &bx, &by, spec, max_w, max_h)
                    && beacon_hits(nx, ny, &mx, &my, spec) > 0
                {
                    bx.push(nx);
                    by.push(ny);
                    let nc = evaluate_placement(&mx, &my, &bx, &by, spec);
                    evals += 1;
                    if nc < cur_cost || rng.gen_f64() < ((cur_cost - nc) / temp).exp() {
                        cur_cost = nc;
                        if nc < best.cost {
                            best = Placement { mx: mx.clone(), my: my.clone(), bx: bx.clone(), by: by.clone(), cost: nc };
                        }
                    } else {
                        bx.pop();
                        by.pop();
                    }
                }
            } else if !bx.is_empty() {
                let k = rng.gen_usize(bx.len());
                let ox = bx.remove(k);
                let oy = by.remove(k);
                let nc = evaluate_placement(&mx, &my, &bx, &by, spec);
                evals += 1;
                if nc < cur_cost || rng.gen_f64() < ((cur_cost - nc) / temp).exp() {
                    cur_cost = nc;
                    if nc < best.cost {
                        best = Placement { mx: mx.clone(), my: my.clone(), bx: bx.clone(), by: by.clone(), cost: nc };
                    }
                } else {
                    bx.insert(k, ox);
                    by.insert(k, oy);
                }
            }
        }
    }

    // Strip any useless beacons from best placement (hits == 0)
    let mut clean_bx = Vec::new();
    let mut clean_by = Vec::new();
    for k in 0..best.bx.len() {
        if beacon_hits(best.bx[k], best.by[k], &best.mx, &best.my, spec) > 0 {
            clean_bx.push(best.bx[k]);
            clean_by.push(best.by[k]);
        }
    }
    best.bx = clean_bx;
    best.by = clean_by;
    (best, evals)
}
