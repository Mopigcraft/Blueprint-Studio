mod placement;
mod power;
mod puzzle;
mod tighten;
mod tune;
mod router;
mod score;
mod types;

use std::io::{self, BufRead, Write};
use std::sync::atomic::{AtomicBool, AtomicU64, AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

use serde::{Deserialize, Serialize};

use placement::{count_beacons_for_machine, run_2d_placement_sa, run_2d_placement_sa_seeded, Rng};
use power::finalize_power_and_trim;
use router::route_placement;
use types::{ProblemSpec, VlsiResponse, VlsiSolution};

fn build_solution_metrics(
    mut routed: router::RoutedResult,
    spec: &ProblemSpec,
    pl_evals: u64,
    rt_evals: u64,
) -> Option<VlsiSolution> {
    if !routed.ok {
        return None;
    }
    let (w, h, pow_ok) = finalize_power_and_trim(&mut routed.entities, spec);
    if !pow_ok {
        return None;
    }

    let occupied: i32 = routed.entities.iter().map(|e| e.width * e.height).sum();
    let bx: Vec<i32> = routed.entities.iter().filter(|e| e.role == "beacon").map(|e| e.x).collect();
    let by: Vec<i32> = routed.entities.iter().filter(|e| e.role == "beacon").map(|e| e.y).collect();
    let beacons_count = bx.len();

    let mut total_mw = (beacons_count as f64) * 0.48;
    let mut sum_b = 0usize;
    let mut target_ips = 0.0f64;
    let max_stage = spec.machines.iter().map(|m| m.stage_idx).max().unwrap_or(0);

    // Match each primary entity back to its MachineSpec and check per-stage throughput!
    let mut stage_prod = vec![0.0f64; max_stage + 1];
    let mut stage_req = vec![0.0f64; max_stage + 1];
    let mut m_idx = 0usize;
    for e in &routed.entities {
        if e.role == "primary" && m_idx < spec.machines.len() {
            let m = &spec.machines[m_idx];
            m_idx += 1;
            let nb = count_beacons_for_machine(e.x, e.y, e.width, e.height, &bx, &by);
            sum_b += nb;
            let eff_b = if nb > 0 { spec.beacon_efficiency / (nb as f64).sqrt() } else { 0.0 };
            let b_spd = (nb as f64) * eff_b * 2.0 * spec.beacon_speed_per_mod;
            let b_pwr = (nb as f64) * eff_b * 2.0 * spec.beacon_power_per_mod;
            total_mw += (m.power_kw * (1.0 + m.module_power_bonus + b_pwr).max(0.2)) / 1000.0;
            let spd = m.base_speed * (1.0 + m.module_speed_bonus + b_spd).max(0.2);
            let m_ips = (spd / m.energy_required) * m.result_amount * m.eff_prod;
            stage_prod[m.stage_idx] += m_ips;
            if m.stage_required_ips > stage_req[m.stage_idx] {
                stage_req[m.stage_idx] = m.stage_required_ips;
            }
            if m.stage_idx == max_stage {
                target_ips += m_ips;
            }
        } else if e.role == "inserter" {
            total_mw += 0.05;
        }
    }

    // Output is limited by the weakest stage: stage_prod / stage_req = share of the target it can sustain.
    let mut effective_target_ips = target_ips;
    for s in 0..=max_stage {
        if stage_req[s] > 1e-6 {
            effective_target_ips = effective_target_ips.min(spec.target_rate * stage_prod[s] / stage_req[s]);
        }
    }

    let beacons_avg = (sum_b as f64) / (spec.machines.len().max(1) as f64);
    let area = (w * h) as f64;
    // Round first, so Python re-scores the reported layout from identical numbers.
    let total_mw = (total_mw * 100.0).round() / 100.0;
    let effective_target_ips = (effective_target_ips * 1000.0).round() / 1000.0;
    let transport_tiles: i32 = routed
        .entities
        .iter()
        .filter(|e| matches!(e.role.as_str(), "in_belt" | "out_belt" | "pipe"))
        .map(|e| e.width * e.height)
        .sum();
    let score = score::score(
        &spec.score_weights,
        &score::LayoutFacts {
            width: w,
            height: h,
            transport_tiles,
            power_mw: total_mw,
            ips: effective_target_ips,
            target: spec.target_rate,
        },
    );

    Some(VlsiSolution {
        ok: true,
        entities: routed.entities,
        tile_width: w,
        tile_height: h,
        occupied_tiles: occupied,
        wirelength: routed.wirelength,
        direct_insertions: routed.direct_insertions,
        mixed_belts_count: routed.mixed_belts_count,
        beacons_count,
        beacons_avg: (beacons_avg * 100.0).round() / 100.0,
        power_mw: total_mw,
        actual_target_ips: effective_target_ips,
        routed_nets: routed.routed_nets,
        total_nets: routed.total_nets,
        placement_evals: pl_evals,
        routing_evals: rt_evals,
        score,
        note: format!(
            "2D VLSI SA + PathFinder A* | {}x{} (Area {}, Fill {:.0}%, {} DI, {} mixed, {} beacons)",
            w,
            h,
            w * h,
            (occupied as f64 / area.max(1.0)) * 100.0,
            routed.direct_insertions,
            routed.mixed_belts_count,
            beacons_count
        ),
    })
}

fn worker_search(spec: ProblemSpec, worker_id: usize, deadline: Instant) -> (Option<VlsiSolution>, u64, u64) {
    let mut rng = Rng::new(spec.seed ^ ((worker_id as u64).wrapping_mul(0x9E3779B97F4A7C15)));
    let total_m_area: i32 = spec.machines.iter().map(|m| (m.w + 2) * (m.h + 2)).sum();
    let base_side = ((total_m_area as f64).sqrt().ceil() as i32).max(16);

    // Shrinking Bounding Box Outer Loop (inspired by SeezoCode/factorio_optimizer_v2!)
    let mut box_w = base_side + 16;
    let mut box_h = base_side + 16;
    let mut best_sol: Option<VlsiSolution> = None;
    let mut pl_evals = 0u64;
    let mut rt_evals = 0u64;
    let mut attempt = 0u64;

    let sa_iters: u64 = if spec.machines.len() <= 10 { 2200 } else { 3500 };

    while Instant::now() < deadline {
        attempt += 1;
        // Vary aspect ratios across workers & attempts (square, slightly wide, slightly tall)
        let (try_w, try_h) = match (attempt + worker_id as u64) % 3 {
            0 => (box_w, box_h),
            1 => ((box_w as f64 * 1.25) as i32, (box_h as f64 * 0.85).max(12.0) as i32),
            _ => ((box_w as f64 * 0.85).max(12.0) as i32, (box_h as f64 * 1.25) as i32),
        };

        let (pl, pe) = run_2d_placement_sa(&spec, try_w, try_h, sa_iters, &mut rng);
        pl_evals += pe;

        let routed = route_placement(&pl, &spec);
        rt_evals += 1;

        if let Some(sol) = build_solution_metrics(routed, &spec, pl_evals, rt_evals) {
            let improved = best_sol.as_ref().map(|b| sol.score < b.score).unwrap_or(true);
            if improved {
                // Shrink target box around new best solution!
                box_w = (sol.tile_width - 1).max(base_side);
                box_h = (sol.tile_height - 1).max(base_side);
                best_sol = Some(sol);
            }
        } else if best_sol.is_none() && attempt % 2 == 0 {
            // If initial box was too tight to route all nets (e.g. 15-25 machine science packs), expand promptly!
            box_w += 6;
            box_h += 6;
        }
    }

    (best_sol, pl_evals, rt_evals)
}

#[derive(Serialize)]
struct StreamTick {
    #[serde(rename = "type")]
    msg_type: &'static str,
    elapsed_ms: u64,
    placement_evals: u64,
    routing_evals: u64,
    best_eff: f64,
    best_area: i32,
    best_ips: f64,
    best_power_mw: f64,
    stagnation_ms: u64,
    stagnation_limit_ms: u64,
    improved: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    solutions: Option<Vec<VlsiSolution>>,
}

struct SharedBest {
    anchor_score: f64,
    anchor_time: Option<Instant>,
    dirty: bool,
    top_solutions: Vec<VlsiSolution>,
}

#[derive(Deserialize)]
struct LiveCmd {
    cmd: String,
    #[serde(default)]
    workers: usize,
}

fn run_streaming_mode(spec: ProblemSpec, t0: Instant) {
    let max_w = spec.max_workers.max(spec.workers).clamp(1, 32);
    let init_w = spec.workers.clamp(1, max_w);
    let max_budget = Duration::from_millis(spec.time_limit_ms.clamp(2_000, 600_000));
    let deadline = Instant::now() + max_budget;
    let stop_flag = Arc::new(AtomicBool::new(false));
    let active_workers = Arc::new(AtomicUsize::new(init_w));
    let tot_pl = Arc::new(AtomicU64::new(0));
    let tot_rt = Arc::new(AtomicU64::new(0));
    let shared = Arc::new(Mutex::new(SharedBest {
        anchor_score: f64::INFINITY,
        anchor_time: None,
        dirty: false,
        top_solutions: Vec::new(),
    }));

    // Live control thread: listens for {"cmd":"workers","workers":N} or {"cmd":"stop"} on stdin!
    {
        let stop_cmd = Arc::clone(&stop_flag);
        let aw_cmd = Arc::clone(&active_workers);
        thread::spawn(move || {
            let stdin = io::stdin();
            for line_res in stdin.lock().lines() {
                match line_res {
                    Ok(line) => {
                        let trimmed = line.trim();
                        if trimmed.is_empty() {
                            continue;
                        }
                        if let Ok(c) = serde_json::from_str::<LiveCmd>(trimmed) {
                            if c.cmd == "workers" {
                                aw_cmd.store(c.workers.clamp(1, max_w), Ordering::Relaxed);
                            } else if c.cmd == "stop" {
                                stop_cmd.store(true, Ordering::Relaxed);
                                break;
                            }
                        }
                    }
                    Err(_) => break,
                }
            }
        });
    }

    let mut handles = Vec::with_capacity(max_w);
    for wid in 0..max_w {
        let s_clone = spec.clone();
        let stop_c = Arc::clone(&stop_flag);
        let aw_c = Arc::clone(&active_workers);
        let pl_c = Arc::clone(&tot_pl);
        let rt_c = Arc::clone(&tot_rt);
        let sh_c = Arc::clone(&shared);

        handles.push(thread::spawn(move || {
            let mut rng = Rng::new(s_clone.seed ^ ((wid as u64).wrapping_mul(0x9E3779B97F4A7C15)));
            let total_m_area: i32 = s_clone.machines.iter().map(|m| (m.w + 2) * (m.h + 2)).sum();
            let base_side = ((total_m_area as f64).sqrt().ceil() as i32).max(16);
            // Hybrid 50/50 Warm-Start:
            // Even workers (50%) start from the previous champion's tight box & placement (basin-hopping refinement)!
            // Odd workers (50%) start completely cold from zero (global topology exploration, avoids local minima)!
            let is_warm_worker = (wid % 2 == 0) && s_clone.seed_placement.is_some();
            let (mut box_w, mut box_h) = if is_warm_worker {
                let sp = s_clone.seed_placement.as_ref().unwrap();
                (sp.box_w.max(base_side), sp.box_h.max(base_side))
            } else {
                (base_side + 16, base_side + 16)
            };
            let mut local_best_score = f64::INFINITY;
            let mut attempt = 0u64;
            let sa_iters: u64 = if s_clone.machines.len() <= 10 { 2200 } else { 3400 };

            while !stop_c.load(Ordering::Relaxed) && Instant::now() < deadline {
                // Live CPU throttling: park idle worker threads at 0% CPU when wid >= active_workers!
                if wid >= aw_c.load(Ordering::Relaxed) {
                    thread::sleep(Duration::from_millis(60));
                    continue;
                }
                attempt += 1;
                let (try_w, try_h) = match (attempt + wid as u64) % 3 {
                    0 => (box_w, box_h),
                    1 => ((box_w as f64 * 1.25) as i32, (box_h as f64 * 0.85).max(12.0) as i32),
                    _ => ((box_w as f64 * 0.85).max(12.0) as i32, (box_h as f64 * 1.25) as i32),
                };

                let seed_ref = if is_warm_worker { s_clone.seed_placement.as_ref() } else { None };
                let (pl, pe) = run_2d_placement_sa_seeded(&s_clone, try_w, try_h, sa_iters, &mut rng, seed_ref);
                pl_c.fetch_add(pe, Ordering::Relaxed);
                if stop_c.load(Ordering::Relaxed) {
                    break;
                }
                let routed = route_placement(&pl, &s_clone);
                rt_c.fetch_add(1, Ordering::Relaxed);

                if let Some(sol) = build_solution_metrics(routed, &s_clone, pe, 1) {
                    if sol.score < local_best_score {
                        local_best_score = sol.score;
                        box_w = (sol.tile_width - 1).max(base_side);
                        box_h = (sol.tile_height - 1).max(base_side);
                    }
                    if let Ok(mut guard) = sh_c.lock() {
                        // Track top 4 distinct layouts, ranked by the shared score (lower = better).
                        let dup = guard.top_solutions.iter().position(|u| {
                            u.tile_width == sol.tile_width && u.tile_height == sol.tile_height && u.beacons_count == sol.beacons_count
                        });
                        let changed_top = match dup {
                            Some(di) if sol.score < guard.top_solutions[di].score - 1e-9 => {
                                guard.top_solutions[di] = sol;
                                true
                            }
                            Some(_) => false,
                            None => {
                                let enters = guard.top_solutions.len() < 4
                                    || guard.top_solutions.last().is_some_and(|l| sol.score < l.score);
                                if enters {
                                    guard.top_solutions.push(sol);
                                }
                                enters
                            }
                        };
                        if changed_top {
                            guard.top_solutions.sort_by(|a, b| a.score.total_cmp(&b.score));
                            guard.top_solutions.truncate(4);
                            guard.dirty = true;
                            let best = guard.top_solutions[0].score;
                            // Reset the stagnation timer whenever the best score improves by >= min_improve_pct.
                            let gain = 1.0 + s_clone.min_improve_pct.max(0.0) / 100.0;
                            if guard.anchor_time.is_none() || best * gain <= guard.anchor_score {
                                guard.anchor_score = best;
                                guard.anchor_time = Some(Instant::now());
                            }
                        }
                    }
                } else if local_best_score.is_infinite() && attempt % 2 == 0 {
                    box_w += 6;
                    box_h += 6;
                }
            }
        }));
    }

    let stdout = io::stdout();
    let mut out = stdout.lock();
    let stag_limit = spec.stagnation_window_ms;

    loop {
        thread::sleep(Duration::from_millis(250));
        let elapsed_ms = t0.elapsed().as_millis() as u64;
        let pl_now = tot_pl.load(Ordering::Relaxed);
        let rt_now = tot_rt.load(Ordering::Relaxed);

        let (eff, area, ips, pwr, stag_ms, improved, sols, should_stop) = {
            let mut g = shared.lock().unwrap();
            let sm = g.anchor_time.map(|at| at.elapsed().as_millis() as u64).unwrap_or(0);
            let hit_stag = stag_limit > 0 && g.anchor_time.is_some() && sm >= stag_limit;
            let hit_time = Instant::now() >= deadline;
            let stop_now = hit_stag || hit_time;
            let imp = g.dirty;
            let sols_opt = if imp || stop_now {
                g.dirty = false;
                Some(g.top_solutions.clone())
            } else {
                None
            };
            let (eff, area, ips, pwr) = match g.top_solutions.first() {
                Some(b) => {
                    let area = b.tile_width * b.tile_height;
                    let eff = score::efficiency(
                        &spec.score_weights, &spec.objective, area, b.power_mw, b.actual_target_ips, spec.target_rate,
                    );
                    (eff, area, b.actual_target_ips, b.power_mw)
                }
                None => (0.0, 0, 0.0, 0.0),
            };
            (eff, area, ips, pwr, sm, imp, sols_opt, stop_now)
        };

        let tick = StreamTick {
            msg_type: if should_stop { "done" } else { "tick" },
            elapsed_ms,
            placement_evals: pl_now,
            routing_evals: rt_now,
            best_eff: (eff * 1000.0).round() / 1000.0,
            best_area: area,
            best_ips: ips,
            best_power_mw: pwr,
            stagnation_ms: stag_ms,
            stagnation_limit_ms: stag_limit,
            improved,
            solutions: sols,
        };
        if writeln!(out, "{}", serde_json::to_string(&tick).unwrap()).is_err() {
            stop_flag.store(true, Ordering::Relaxed);
            break;
        }
        let _ = out.flush();

        if should_stop {
            stop_flag.store(true, Ordering::Relaxed);
            break;
        }
    }

    for h in handles {
        let _ = h.join();
    }
}

fn main() {
    let t0 = Instant::now();
    // Read first line (leaving stdin unlocked/open for live streaming commands!)
    let mut first_line = String::new();
    if io::stdin().read_line(&mut first_line).unwrap_or(0) == 0 {
        eprintln!("Failed to read ProblemSpec from stdin");
        std::process::exit(1);
    }
    // A puzzle task has the key "shapes" wherever it stands (the order of keys in JSON is not a promise)
    let is_puzzle = serde_json::from_str::<serde_json::Value>(&first_line)
        .map(|v| v.get("shapes").is_some())
        .unwrap_or(false);
    if is_puzzle {
        puzzle::run(&first_line);
        return;
    }
    let spec: ProblemSpec = match serde_json::from_str(&first_line) {
        Ok(s) => s,
        Err(_) => {
            let mut full = first_line;
            for l in io::stdin().lock().lines() {
                if let Ok(s) = l {
                    full.push('\n');
                    full.push_str(&s);
                }
            }
            match serde_json::from_str(&full) {
                Ok(s) => s,
                Err(e) => {
                    eprintln!("Invalid ProblemSpec JSON: {}", e);
                    std::process::exit(1);
                }
            }
        }
    };

    if spec.stream {
        run_streaming_mode(spec, t0);
        return;
    }

    let n_workers = spec.workers.clamp(1, 32);
    let budget = Duration::from_millis(spec.time_limit_ms.clamp(150, 180_000));
    let deadline = Instant::now() + budget;

    let mut handles = Vec::with_capacity(n_workers);
    for wid in 0..n_workers {
        let s_clone = spec.clone();
        handles.push(thread::spawn(move || worker_search(s_clone, wid, deadline)));
    }

    let mut solutions: Vec<VlsiSolution> = Vec::new();
    let mut tot_pl = 0u64;
    let mut tot_rt = 0u64;
    for h in handles {
        if let Ok((opt_s, pe, re)) = h.join() {
            tot_pl += pe;
            tot_rt += re;
            if let Some(s) = opt_s {
                solutions.push(s);
            }
        }
    }

    solutions.sort_by(|a, b| a.score.partial_cmp(&b.score).unwrap_or(std::cmp::Ordering::Equal));
    // Keep up to top 6 distinct solutions (different dimensions/wirelength)
    let mut unique: Vec<VlsiSolution> = Vec::new();
    for s in solutions {
        if !unique
            .iter()
            .any(|u| u.tile_width == s.tile_width && u.tile_height == s.tile_height && u.beacons_count == s.beacons_count)
        {
            unique.push(s);
            if unique.len() >= 6 {
                break;
            }
        }
    }

    let resp = VlsiResponse {
        solutions: unique,
        total_placement_evals: tot_pl,
        total_routing_evals: tot_rt,
        elapsed_ms: t0.elapsed().as_millis() as u64,
    };
    println!("{}", serde_json::to_string(&resp).unwrap());
}
