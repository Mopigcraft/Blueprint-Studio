//! The engine in the browser (wasm32). The native program runs N threads in one process; here every
//! thread is its own Web Worker with its own copy of this module:
//!   run_part(task, id)  -> what one thread found (JSON)
//!   merge(task, parts)  -> the same last line the native program prints, so Python reads it unchanged.
//! Text goes in and out through memory the page asks for with `alloc` and reads at `out_ptr`/`out_len`.

use std::sync::atomic::{AtomicU64, AtomicUsize, Ordering};
use std::sync::Mutex;
use std::time::Duration;

use serde_json::{json, Value};

use crate::clock::Instant;
use crate::types::ProblemSpec;
use crate::{puzzle, score, stream_worker, worker_search, SharedBest};

static OUT: Mutex<Vec<u8>> = Mutex::new(Vec::new());

fn put(text: String) -> usize {
    let mut out = OUT.lock().unwrap();
    *out = text.into_bytes();
    out.len()
}

fn input(ptr: *const u8, len: usize) -> String {
    let bytes = unsafe { std::slice::from_raw_parts(ptr, len) };
    String::from_utf8_lossy(bytes).into_owned()
}

#[no_mangle]
pub extern "C" fn alloc(len: usize) -> *mut u8 {
    let mut buf = Vec::<u8>::with_capacity(len.max(1));
    let ptr = buf.as_mut_ptr();
    std::mem::forget(buf);
    ptr
}

#[no_mangle]
pub extern "C" fn dealloc(ptr: *mut u8, len: usize) {
    unsafe { drop(Vec::from_raw_parts(ptr, 0, len.max(1))) }
}

#[no_mangle]
pub extern "C" fn out_ptr() -> *const u8 {
    OUT.lock().unwrap().as_ptr()
}

fn is_puzzle(task: &str) -> bool {
    serde_json::from_str::<Value>(task).map(|v| v.get("shapes").is_some()).unwrap_or(false)
}

fn error(text: String) -> String {
    json!({ "error": text }).to_string()
}

/// One thread's work. Returns the length of the answer at `out_ptr`.
#[no_mangle]
pub extern "C" fn run_part(ptr: *const u8, len: usize, id: usize) -> usize {
    let task = input(ptr, len);
    let task = task.lines().next().unwrap_or("").to_string();
    put(part(&task, id).unwrap_or_else(error))
}

fn part(task: &str, id: usize) -> Result<String, String> {
    if is_puzzle(task) {
        return puzzle::run_one(task, id);
    }
    let spec: ProblemSpec = serde_json::from_str(task).map_err(|e| format!("Invalid ProblemSpec JSON: {e}"))?;
    if !spec.stream {
        let budget = Duration::from_millis(spec.time_limit_ms.clamp(150, 180_000));
        let (sol, pl, rt) = worker_search(spec, id, Instant::now() + budget);
        return Ok(json!({ "sol": sol, "pl": pl, "rt": rt }).to_string());
    }
    // Streaming search: the native program stops all threads when the best stops getting better for
    // `stagnation_window_ms`; here every Web Worker watches its own best.
    let deadline = Instant::now() + Duration::from_millis(spec.time_limit_ms.clamp(2_000, 600_000));
    let shared = Mutex::new(SharedBest { anchor_score: f64::INFINITY, anchor_time: None, dirty: false, top_solutions: Vec::new() });
    let (pl, rt, active) = (AtomicU64::new(0), AtomicU64::new(0), AtomicUsize::new(usize::MAX));
    let limit = spec.stagnation_window_ms;
    let stop = || {
        limit > 0 && shared.lock().unwrap().anchor_time.is_some_and(|t| t.elapsed().as_millis() as u64 >= limit)
    };
    stream_worker(&spec, id, deadline, &stop, &|| {}, &active, &pl, &rt, &shared);
    let top = shared.into_inner().unwrap().top_solutions;
    Ok(json!({ "top": top, "pl": pl.load(Ordering::Relaxed), "rt": rt.load(Ordering::Relaxed) }).to_string())
}

/// Joins the parts: `{"task": "<the task line>", "parts": ["<part>", ...], "elapsed_ms": n}`.
/// Returns the length of the line at `out_ptr`, the same line the native program prints last.
#[no_mangle]
pub extern "C" fn merge(ptr: *const u8, len: usize) -> usize {
    put(merged(&input(ptr, len)).unwrap_or_else(error))
}

fn num(v: &Value, key: &str) -> f64 {
    v.get(key).and_then(Value::as_f64).unwrap_or(0.0)
}

fn sum(parts: &[Value], key: &str) -> u64 {
    parts.iter().map(|p| p.get(key).and_then(Value::as_u64).unwrap_or(0)).sum()
}

/// Best first, one per size and number of beacons, as the native program keeps them.
fn distinct(mut all: Vec<Value>, keep: usize) -> Vec<Value> {
    all.sort_by(|a, b| num(a, "score").total_cmp(&num(b, "score")));
    let mut out: Vec<Value> = Vec::new();
    for s in all {
        let same = |u: &Value| {
            ["tile_width", "tile_height", "beacons_count"].iter().all(|k| u.get(*k) == s.get(*k))
        };
        if !out.iter().any(same) {
            out.push(s);
            if out.len() >= keep {
                break;
            }
        }
    }
    out
}

fn merged(text: &str) -> Result<String, String> {
    let ask: Value = serde_json::from_str(text).map_err(|e| e.to_string())?;
    let task = ask.get("task").and_then(Value::as_str).unwrap_or("").lines().next().unwrap_or("").to_string();
    let elapsed = ask.get("elapsed_ms").and_then(Value::as_u64).unwrap_or(0);
    let mut parts: Vec<Value> = Vec::new();
    for p in ask.get("parts").and_then(Value::as_array).cloned().unwrap_or_default() {
        let v = match p {
            Value::String(s) => serde_json::from_str(&s).map_err(|e| e.to_string())?,
            other => other,
        };
        if let Some(e) = v.get("error") {
            return Err(e.as_str().unwrap_or("engine error").to_string());
        }
        parts.push(v);
    }

    if is_puzzle(&task) {
        // Every thread kept its own improvements; together: smallest first, one per score, at most 6
        let mut found: Vec<Value> = parts.iter().flat_map(|p| p["found"].as_array().cloned().unwrap_or_default()).collect();
        found.sort_by(|a, b| num(a, "score").total_cmp(&num(b, "score")));
        found.dedup_by(|a, b| (num(a, "score") - num(b, "score")).abs() < 1e-9);
        found.truncate(6);
        let add = |key: &str| -> Value {
            let n = parts.iter().map(|p| p[key].as_array().map_or(0, Vec::len)).max().unwrap_or(0);
            let col: Vec<f64> = (0..n).map(|i| parts.iter().map(|p| p[key][i].as_f64().unwrap_or(0.0)).sum()).collect();
            json!(col)
        };
        let gains: Vec<Value> = parts.iter().flat_map(|p| p["gains"].as_array().cloned().unwrap_or_default()).collect();
        let whole = |v: Value| -> Value { json!(v.as_array().map(|a| a.iter().map(|x| x.as_f64().unwrap_or(0.0) as u64).collect::<Vec<_>>())) };
        return Ok(json!({
            "found": found, "attempts": sum(&parts, "attempts"), "wired": sum(&parts, "wired"),
            "tries": whole(add("tries")), "gains": gains, "clock": add("clock"), "count": whole(add("count")),
        })
        .to_string());
    }

    let spec: ProblemSpec = serde_json::from_str(&task).map_err(|e| format!("Invalid ProblemSpec JSON: {e}"))?;
    let (pl, rt) = (sum(&parts, "pl"), sum(&parts, "rt"));
    if !spec.stream {
        let sols: Vec<Value> = parts.iter().filter_map(|p| p.get("sol").filter(|s| !s.is_null()).cloned()).collect();
        return Ok(json!({
            "solutions": distinct(sols, 6), "total_placement_evals": pl, "total_routing_evals": rt, "elapsed_ms": elapsed,
        })
        .to_string());
    }
    let top = distinct(parts.iter().flat_map(|p| p["top"].as_array().cloned().unwrap_or_default()).collect(), 4);
    let (eff, area, ips, pwr) = match top.first() {
        Some(b) => {
            let area = (num(b, "tile_width") * num(b, "tile_height")) as i32;
            let (pwr, ips) = (num(b, "power_mw"), num(b, "actual_target_ips"));
            (score::efficiency(&spec.score_weights, &spec.objective, area, pwr, ips, spec.target_rate), area, ips, pwr)
        }
        None => (0.0, 0, 0.0, 0.0),
    };
    Ok(json!({
        "type": "done", "elapsed_ms": elapsed, "placement_evals": pl, "routing_evals": rt,
        "best_eff": (eff * 1000.0).round() / 1000.0, "best_area": area, "best_ips": ips, "best_power_mw": pwr,
        "stagnation_ms": 0, "stagnation_limit_ms": spec.stagnation_window_ms, "improved": !top.is_empty(), "solutions": top,
    })
    .to_string())
}
