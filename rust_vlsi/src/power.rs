use std::collections::{HashMap, HashSet};

use crate::types::{OutEntity, ProblemSpec};

struct PoleInfo {
    name: &'static str,
    w: i32,
    h: i32,
    supply: i32,
    reach: f64,
}

const SUB: PoleInfo = PoleInfo { name: "substation", w: 2, h: 2, supply: 18, reach: 18.0 };
const MED: PoleInfo = PoleInfo { name: "medium-electric-pole", w: 1, h: 1, supply: 7, reach: 9.0 };
const SMALL: PoleInfo = PoleInfo { name: "small-electric-pole", w: 1, h: 1, supply: 5, reach: 7.5 };

fn pole_spec(name: &str) -> &'static PoleInfo {
    match name {
        "substation" => &SUB,
        "small-electric-pole" => &SMALL,
        _ => &MED,
    }
}

fn new_pole(ps: &PoleInfo, px: i32, py: i32, spec: &ProblemSpec) -> OutEntity {
    OutEntity {
        name: ps.name.to_string(),
        x: px,
        y: py,
        width: ps.w,
        height: ps.h,
        direction: 0,
        quality: spec.quality.clone(),
        recipe: None,
        modules: HashMap::new(),
        io_type: None,
        role: "pole".to_string(),
        icon_name: None,
        icon_type: "item".to_string(),
        fluid_name: None,
    }
}

fn centre(p: &OutEntity) -> (f64, f64) {
    (p.x as f64 + (p.width as f64) * 0.5, p.y as f64 + (p.height as f64) * 0.5)
}

/// Poles that are wired together (directly or through others), as lists of indexes.
fn components(poles: &[OutEntity]) -> Vec<Vec<usize>> {
    let mut comps: Vec<Vec<usize>> = Vec::new();
    let mut seen = vec![false; poles.len()];
    for i in 0..poles.len() {
        if seen[i] {
            continue;
        }
        let mut comp = Vec::new();
        let mut st = vec![i];
        seen[i] = true;
        while let Some(u) = st.pop() {
            comp.push(u);
            for j in 0..poles.len() {
                if !seen[j] && connected(&poles[u], &poles[j]) {
                    seen[j] = true;
                    st.push(j);
                }
            }
        }
        comps.push(comp);
    }
    comps
}

fn tiles_free(occ: &HashSet<(i32, i32)>, ps: &PoleInfo, px: i32, py: i32) -> bool {
    px >= 0 && py >= 0 && (px..px + ps.w).all(|tx| (py..py + ps.h).all(|ty| !occ.contains(&(tx, ty))))
}

fn covers(p: &OutEntity, c: &OutEntity) -> bool {
    let ps = pole_spec(&p.name);
    let m = (ps.supply - p.width) / 2;
    p.x - m < c.x + c.width
        && p.x + p.width + m > c.x
        && p.y - m < c.y + c.height
        && p.y + p.height + m > c.y
}

fn connected(a: &OutEntity, b: &OutEntity) -> bool {
    let ra = pole_spec(&a.name).reach;
    let rb = pole_spec(&b.name).reach;
    let (ax, ay) = centre(a);
    let (bx, by) = centre(b);
    ((ax - bx).powi(2) + (ay - by).powi(2)).sqrt() <= ra.min(rb) + 1e-5
}

/// A rectangle of tiles: left, top, right, bottom (the last two are outside it).
type Area = (i32, i32, i32, i32);

fn joined(a: Area, b: Area) -> Area {
    (a.0.min(b.0), a.1.min(b.1), a.2.max(b.2), a.3.max(b.3))
}

/// How many tiles a pole standing there adds to `core`, the rectangle around everything that takes power. The belts
/// that lead to the edge of the layout are cut off later, so a pole beside them is not as free as it looks here.
fn growth(core: Area, ps: &PoleInfo, px: i32, py: i32) -> i32 {
    let size = |a: Area| (a.2 - a.0) * (a.3 - a.1);
    size(joined(core, (px, py, px + ps.w, py + ps.h))) - size(core)
}

pub fn finalize_power_and_trim(entities: &mut Vec<OutEntity>, spec: &ProblemSpec) -> (i32, i32, bool) {
    // 1. Remove any useless beacons (0 machines in 9x9 aura)
    let prims: Vec<(i32, i32, i32, i32)> = entities
        .iter()
        .filter(|e| e.role == "primary")
        .map(|e| (e.x, e.y, e.x + e.width, e.y + e.height))
        .collect();
    entities.retain(|e| {
        if e.role != "beacon" {
            return true;
        }
        prims
            .iter()
            .any(|&(mx, my, mx2, my2)| e.x - 3 < mx2 && e.x + 6 > mx && e.y - 3 < my2 && e.y + 6 > my)
    });

    // 2. Build occupancy set and check zero collisions
    let mut occ: HashSet<(i32, i32)> = HashSet::new();
    let mut max_x = 1i32;
    let mut max_y = 1i32;
    for e in entities.iter() {
        for tx in e.x..(e.x + e.width) {
            for ty in e.y..(e.y + e.height) {
                if !occ.insert((tx, ty)) {
                    return (max_x, max_y, false);
                }
            }
        }
        max_x = max_x.max(e.x + e.width);
        max_y = max_y.max(e.y + e.height);
    }

    // 3. Place minimal poles to achieve 100% standalone power coverage
    // The pole the user picked, and nothing else in its place. Only "auto" mixes substations and medium poles.
    let pole_order: Vec<&PoleInfo> = if spec.pole_type == "auto_substation" {
        vec![&SUB, &MED]
    } else {
        vec![pole_spec(&spec.pole_type)]
    };
    let mut poles: Vec<OutEntity> = entities.iter().filter(|e| e.role == "pole").cloned().collect();
    let consumers: Vec<OutEntity> = entities
        .iter()
        .filter(|e| matches!(e.role.as_str(), "primary" | "inserter" | "beacon"))
        .cloned()
        .collect();
    let mut core: Area = consumers
        .iter()
        .chain(&poles)
        .map(|e| (e.x, e.y, e.x + e.width, e.y + e.height))
        .reduce(joined)
        .unwrap_or((0, 0, 1, 1));

    for c in &consumers {
        if poles.iter().any(|p| covers(p, c)) {
            continue;
        }
        let cx = c.x + c.width / 2;
        let cy = c.y + c.height / 2;
        let mut best_p: Option<((i32, usize, i32), &PoleInfo, i32, i32)> = None;
        for (kind, &ps) in pole_order.iter().enumerate() {
            let m = (ps.supply - ps.w) / 2;
            let x_lo = (c.x - m - ps.w + 1).max(0);
            let x_hi = (c.x + c.width + m - 1).min(max_x + 2);
            let y_lo = (c.y - m - ps.h + 1).max(0);
            let y_hi = (c.y + c.height + m - 1).min(max_y + 2);
            for py in y_lo..=y_hi {
                for px in x_lo..=x_hi {
                    let mut free = true;
                    for tx in px..(px + ps.w) {
                        for ty in py..(py + ps.h) {
                            if occ.contains(&(tx, ty)) {
                                free = false;
                                break;
                            }
                        }
                        if !free {
                            break;
                        }
                    }
                    if free {
                        let key = (growth(core, ps, px, py), kind, (px - cx).abs() + (py - cy).abs());
                        if best_p.map(|b| key < b.0).unwrap_or(true) {
                            best_p = Some((key, ps, px, py));
                        }
                    }
                }
            }
        }
        if let Some((_, ps, px, py)) = best_p {
            core = joined(core, (px, py, px + ps.w, py + ps.h));
            let pe = new_pole(ps, px, py, spec);
            for tx in px..(px + ps.w) {
                for ty in py..(py + ps.h) {
                    occ.insert((tx, ty));
                }
            }
            max_x = max_x.max(px + ps.w);
            max_y = max_y.max(py + ps.h);
            poles.push(pe.clone());
            entities.push(pe);
        } else {
            return (max_x, max_y, false);
        }
    }

    // 4. Bridge disconnected pole components into 1 unified electric network.
    // Every new pole is wired to a pole of the nearest other piece and stands as close to it as the wire allows.
    for _ in 0..400 {
        let comps = components(&poles);
        if comps.len() <= 1 {
            break;
        }
        let mut best_pair: Option<(f64, usize, usize)> = None;
        for &u in &comps[0] {
            for comp in &comps[1..] {
                for &v in comp {
                    let (ux, uy) = centre(&poles[u]);
                    let (vx, vy) = centre(&poles[v]);
                    let d = ((ux - vx).powi(2) + (uy - vy).powi(2)).sqrt();
                    if best_pair.map(|b| d < b.0).unwrap_or(true) {
                        best_pair = Some((d, u, v));
                    }
                }
            }
        }
        let Some((dist, u, v)) = best_pair else { break };
        let (ux, uy) = centre(&poles[u]);
        let (vx, vy) = centre(&poles[v]);
        let ru = pole_spec(&poles[u].name).reach;
        // A free spot on the wire of u: one that gets well on towards v, then one that adds no area, then the nearest
        let mut best: Option<((bool, i32, usize, f64), &PoleInfo, i32, i32)> = None;
        for (kind, &ps) in pole_order.iter().enumerate() {
            let r = ru.min(ps.reach);
            let span = r.ceil() as i32 + 1;
            for py in (uy as i32 - span)..=(uy as i32 + span) {
                for px in (ux as i32 - span)..=(ux as i32 + span) {
                    if !tiles_free(&occ, ps, px, py) {
                        continue;
                    }
                    let cx = px as f64 + (ps.w as f64) * 0.5;
                    let cy = py as f64 + (ps.h as f64) * 0.5;
                    if ((cx - ux).powi(2) + (cy - uy).powi(2)).sqrt() > r + 1e-5 {
                        continue;
                    }
                    let dv = ((cx - vx).powi(2) + (cy - vy).powi(2)).sqrt();
                    if dv >= dist - 1e-6 {
                        continue;
                    }
                    let slow = dv > (dist - r * 0.5).max(r);
                    let key = (slow, growth(core, ps, px, py), kind, dv);
                    if best.map(|b| key.partial_cmp(&b.0) == Some(std::cmp::Ordering::Less)).unwrap_or(true) {
                        best = Some((key, ps, px, py));
                    }
                }
            }
        }
        let Some((_, ps, px, py)) = best else { break };
        core = joined(core, (px, py, px + ps.w, py + ps.h));
        let pe = new_pole(ps, px, py, spec);
        for tx in px..(px + ps.w) {
            for ty in py..(py + ps.h) {
                occ.insert((tx, ty));
            }
        }
        poles.push(pe.clone());
        entities.push(pe);
    }
    // One grid or nothing: a layout with split networks must not count as success
    if components(&poles).len() > 1 {
        return (max_x, max_y, false);
    }

    // 5. Trim empty left/top/right/bottom margins so bounding box is razor-tight!
    let min_x = entities.iter().map(|e| e.x).min().unwrap_or(0);
    let min_y = entities.iter().map(|e| e.y).min().unwrap_or(0);
    if min_x != 0 || min_y != 0 {
        for e in entities.iter_mut() {
            e.x -= min_x;
            e.y -= min_y;
        }
    }
    let w = entities.iter().map(|e| e.x + e.width).max().unwrap_or(1);
    let h = entities.iter().map(|e| e.y + e.height).max().unwrap_or(1);
    (w, h, true)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn spec(pole: &str) -> ProblemSpec {
        serde_json::from_value(serde_json::json!({
            "score_weights": {"aspect_free": 2.0, "aspect_tiles": 1.0, "transport_tiles": 0.1, "power_tiles": 0.1,
                              "cap_at_target": true, "rate_exponent": 1.0, "target_tolerance": 0.98, "shortfall_factor": 2.0},
            "machines": [], "nets": [], "belt_name": "b", "belt_ug_name": "u", "belt_splitter_name": "s", "belt_ug_max_gap": 4,
            "belt_alt_name": "b", "belt_alt_ug_name": "u", "belt_alt_ug_max_gap": 4, "inserter_tier": "inserter",
            "beacon_module": "m", "beacon_speed_per_mod": 0.0, "beacon_power_per_mod": 0.0, "beacon_strategy": "none",
            "pole_type": pole, "quality": "normal", "allow_direct_insertion": true, "allow_belt_weaving": true,
            "add_io_signposts": true, "objective": "balanced", "target_rate": 1.0, "time_limit_ms": 100, "workers": 1, "seed": 1,
        }))
        .unwrap()
    }

    fn thing(name: &str, role: &str, x: i32, y: i32, w: i32, h: i32) -> OutEntity {
        let mut e = new_pole(&MED, x, y, &spec("medium-electric-pole"));
        (e.name, e.role, e.width, e.height) = (name.to_string(), role.to_string(), w, h);
        e
    }

    /// Two inserters in opposite corners and belts next to the second one: its nearest free tile is outside.
    fn cornered() -> Vec<OutEntity> {
        vec![
            thing("inserter", "inserter", 0, 0, 1, 1),
            thing("inserter", "inserter", 6, 6, 1, 1),
            thing("transport-belt", "in_belt", 5, 6, 1, 1),
            thing("transport-belt", "in_belt", 6, 5, 1, 1),
        ]
    }

    fn powered(entities: &[OutEntity]) -> bool {
        let poles: Vec<OutEntity> = entities.iter().filter(|e| e.role == "pole").cloned().collect();
        components(&poles).len() == 1
            && entities.iter().filter(|e| e.role == "inserter" || e.role == "primary").all(|c| poles.iter().any(|p| covers(p, c)))
    }

    #[test]
    fn a_pole_takes_a_free_tile_inside_before_it_makes_the_layout_larger() {
        let mut entities = cornered();
        let (w, h, ok) = finalize_power_and_trim(&mut entities, &spec("medium-electric-pole"));
        assert!(ok && powered(&entities));
        assert_eq!((w, h), (7, 7));
    }

    #[test]
    fn a_small_pole_inside_is_better_than_a_substation_outside() {
        // no 2x2 hole is left inside the 7x7 square, single tiles are
        let mut entities = cornered();
        for y in 0..7 {
            for x in 0..7 {
                if (x + y) % 2 == 1 && !entities.iter().any(|e| e.x == x && e.y == y) {
                    entities.push(thing("transport-belt", "in_belt", x, y, 1, 1));
                }
            }
        }
        let (w, h, ok) = finalize_power_and_trim(&mut entities, &spec("auto_substation"));
        assert!(ok && powered(&entities));
        assert_eq!((w, h), (7, 7));
    }
}
