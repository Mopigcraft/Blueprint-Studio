//! Ranking of finished layouts. Mirrors `src/bp_studio/scoring.py`, which owns the weights and sends
//! them in the ProblemSpec. Lower = better.
use crate::types::ScoreWeights;

pub struct LayoutFacts {
    pub width: i32,
    pub height: i32,
    pub transport_tiles: i32,
    pub power_mw: f64,
    pub ips: f64,
    pub target: f64,
}

const MIN_RATE: f64 = 1e-6;

fn counted_rate(w: &ScoreWeights, ips: f64, target: f64) -> f64 {
    (if w.cap_at_target { ips.min(target) } else { ips }).max(MIN_RATE)
}

pub fn score(w: &ScoreWeights, f: &LayoutFacts) -> f64 {
    let area = (f.width * f.height) as f64;
    let aspect = f.width.max(f.height) as f64 / f.width.min(f.height).max(1) as f64;
    let base = area
        + (aspect - w.aspect_free).max(0.0) * w.aspect_tiles
        + f.transport_tiles as f64 * w.transport_tiles
        + f.power_mw * w.power_tiles;
    let ratio = f.ips / f.target.max(MIN_RATE);
    let miss = if ratio < w.target_tolerance { 1.0 - ratio } else { 0.0 };
    base * (1.0 + w.shortfall_factor * miss) / counted_rate(w, f.ips, f.target).powf(w.rate_exponent)
}

/// Human-readable efficiency for the live chart (never used for ranking).
pub fn efficiency(w: &ScoreWeights, objective: &str, area: i32, power_mw: f64, ips: f64, target: f64) -> f64 {
    let rate = counted_rate(w, ips, target);
    if objective == "minimize_power" {
        rate / power_mw.max(0.05)
    } else {
        rate / area.max(1) as f64 * 100.0
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn weights(cap: bool) -> ScoreWeights {
        ScoreWeights {
            aspect_free: 1.6,
            aspect_tiles: 12.0,
            transport_tiles: 0.06,
            power_tiles: 0.05,
            cap_at_target: cap,
            rate_exponent: 1.0,
            target_tolerance: 0.98,
            shortfall_factor: 20.0,
        }
    }

    fn facts(width: i32, ips: f64) -> LayoutFacts {
        LayoutFacts { width, height: 20, transport_tiles: 100, power_mw: 50.0, ips, target: 8.0 }
    }

    #[test]
    fn overproduction_does_not_beat_a_smaller_layout() {
        assert!(score(&weights(true), &facts(30, 8.0)) < score(&weights(true), &facts(32, 12.0)));
        assert!(score(&weights(false), &facts(30, 8.0)) > score(&weights(false), &facts(32, 12.0)));
    }

    #[test]
    fn missing_the_target_loses_to_meeting_it() {
        assert!(score(&weights(true), &facts(30, 8.0)) < score(&weights(true), &facts(20, 7.0)));
    }
}
