//! Runs layouts tick by tick, the way Factorio moves things, without the game. JSON in, JSON out.
mod sim;
#[cfg(target_arch = "wasm32")]
mod web;

use serde::Deserialize;
use std::io::Read;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::Mutex;

#[derive(Deserialize)]
struct Request {
    threads: usize,
    #[serde(default)]
    rules: sim::Rules,
    jobs: Vec<sim::Spec>,
}

fn main() {
    let mut text = String::new();
    std::io::stdin().read_to_string(&mut text).expect("no input");
    let req: Request = serde_json::from_str(&text).expect("bad input");
    let next = AtomicUsize::new(0);
    let out: Mutex<Vec<Option<sim::Report>>> = Mutex::new((0..req.jobs.len()).map(|_| None).collect());
    std::thread::scope(|s| {
        for _ in 0..req.threads.max(1) {
            s.spawn(|| loop {
                let i = next.fetch_add(1, Ordering::Relaxed);
                let Some(job) = req.jobs.get(i) else { break };
                let r = sim::run(job, &req.rules);
                out.lock().unwrap()[i] = Some(r);
            });
        }
    });
    println!("{}", serde_json::to_string(&out.into_inner().unwrap()).unwrap());
}
