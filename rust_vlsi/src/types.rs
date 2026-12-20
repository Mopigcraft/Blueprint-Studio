use serde::{Deserialize, Serialize};
use std::collections::HashMap;

#[derive(Debug, Clone, Deserialize)]
pub struct FluidPortOffset {
    pub dx: i32,
    pub dy: i32,
    pub dir: i32, // 0=N, 4=E, 8=S, 12=W
}

#[derive(Debug, Clone, Deserialize)]
pub struct MachineSpec {
    pub id: usize,
    pub stage_idx: usize,
    pub stage_required_ips: f64,
    pub name: String,
    pub recipe: String,
    pub w: i32,
    pub h: i32,
    pub modules: HashMap<String, i32>,
    pub base_speed: f64,
    pub energy_required: f64,
    pub result_amount: f64,
    pub eff_prod: f64,
    pub module_speed_bonus: f64,
    pub power_kw: f64,
    pub module_power_bonus: f64,
    pub is_fluid: bool,
    pub fixed_dir: i32,
    pub fluid_in_ports: Vec<FluidPortOffset>,
    pub fluid_out_ports: Vec<FluidPortOffset>,
    pub inserter_in_tier: String,
    pub inserter_out_tier: String,
    pub inserter_out_count: usize,
    pub ingredients: HashMap<String, f64>, // amount per craft
}

#[derive(Debug, Clone, Deserialize)]
pub struct NetSpec {
    pub id: usize,
    pub item_name: String,
    pub kind: String, // "item" or "fluid"
    pub rate_per_sec: f64,
    pub is_raw_input: bool,
    pub is_final_output: bool,
    pub is_byproduct: bool,
    pub src_machines: Vec<usize>,
    pub dst_machines: Vec<usize>,
    pub dst_fluid_port_idx: HashMap<usize, usize>, // machine_id -> index in fluid_in_ports
    pub src_fluid_port_idx: HashMap<usize, usize>, // machine_id -> index in fluid_out_ports
}

#[derive(Debug, Clone, Deserialize)]
pub struct SeedPlacement {
    pub mx: Vec<i32>,
    pub my: Vec<i32>,
    pub bx: Vec<i32>,
    pub by: Vec<i32>,
    pub box_w: i32,
    pub box_h: i32,
}

/// Owned by `src/bp_studio/scoring.py`; see `score.rs`.
#[derive(Debug, Clone, Deserialize)]
pub struct ScoreWeights {
    pub aspect_free: f64,
    pub aspect_tiles: f64,
    pub transport_tiles: f64,
    pub power_tiles: f64,
    pub cap_at_target: bool,
    pub rate_exponent: f64,
    pub target_tolerance: f64,
    pub shortfall_factor: f64,
}

#[derive(Debug, Clone, Deserialize)]
pub struct ProblemSpec {
    pub score_weights: ScoreWeights,
    pub machines: Vec<MachineSpec>,
    pub nets: Vec<NetSpec>,
    pub belt_name: String,
    pub belt_ug_name: String,
    pub belt_splitter_name: String,
    pub belt_ug_max_gap: i32,
    #[serde(default = "default_belt_cap")]
    pub belt_capacity: f64,
    pub belt_alt_name: String,
    pub belt_alt_ug_name: String,
    pub belt_alt_ug_max_gap: i32,
    /// Items per second of the alternative belt; weaving tunnels of it carry no faster net.
    #[serde(default = "default_alt_cap")]
    pub belt_alt_capacity: f64,
    pub inserter_tier: String,
    pub beacon_module: String,
    pub beacon_speed_per_mod: f64,
    pub beacon_power_per_mod: f64,
    /// Transmission of one beacon: 1.5 normal ... 2.5 legendary.
    #[serde(default = "default_beacon_eff")]
    pub beacon_efficiency: f64,
    pub beacon_strategy: String, // "none" | "compact" | "sandwich" | "auto"
    pub pole_type: String,       // "auto_substation" | "substation" | "medium-electric-pole" | "small-electric-pole"
    pub quality: String,
    pub allow_direct_insertion: bool,
    pub allow_belt_weaving: bool,
    #[serde(default = "default_true")]
    pub allow_long_inserters: bool,
    #[serde(default)]
    pub inserter_speeds: HashMap<String, f64>,
    pub add_io_signposts: bool,
    pub objective: String, // "balanced" | "optimize_space" | "max_output_beacons" | "minimize_power" | "deep_structural"
    pub target_rate: f64,
    pub time_limit_ms: u64,
    pub workers: usize,
    #[serde(default)]
    pub max_workers: usize,
    pub seed: u64,
    #[serde(default)]
    pub stream: bool,
    #[serde(default = "default_stag_ms")]
    pub stagnation_window_ms: u64,
    #[serde(default = "default_min_imp")]
    pub min_improve_pct: f64,
    #[serde(default)]
    pub seed_placement: Option<SeedPlacement>,
}

#[derive(Debug, Clone, Serialize)]
pub struct OutEntity {
    pub name: String,
    pub x: i32,
    pub y: i32,
    pub width: i32,
    pub height: i32,
    pub direction: i32,
    pub quality: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub recipe: Option<String>,
    pub modules: HashMap<String, i32>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub io_type: Option<String>,
    pub role: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub icon_name: Option<String>,
    pub icon_type: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub fluid_name: Option<String>,
}

#[derive(Debug, Clone, Serialize)]
pub struct VlsiSolution {
    pub ok: bool,
    pub entities: Vec<OutEntity>,
    pub tile_width: i32,
    pub tile_height: i32,
    pub occupied_tiles: i32,
    pub wirelength: i32,
    pub direct_insertions: usize,
    pub mixed_belts_count: usize,
    pub beacons_count: usize,
    pub beacons_avg: f64,
    pub power_mw: f64,
    pub actual_target_ips: f64,
    pub routed_nets: usize,
    pub total_nets: usize,
    pub placement_evals: u64,
    pub routing_evals: u64,
    pub score: f64,
    pub note: String,
}

#[derive(Debug, Clone, Serialize)]
pub struct VlsiResponse {
    pub solutions: Vec<VlsiSolution>,
    pub total_placement_evals: u64,
    pub total_routing_evals: u64,
    pub elapsed_ms: u64,
}

fn default_belt_cap() -> f64 {
    60.0
}

fn default_alt_cap() -> f64 {
    1.0e9 // old specs: no limit
}

fn default_beacon_eff() -> f64 {
    1.5
}

fn default_true() -> bool {
    true
}

fn default_stag_ms() -> u64 {
    5000
}

fn default_min_imp() -> f64 {
    2.0
}
