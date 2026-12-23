//! The simulator in the browser (wasm32), as `rust_vlsi/src/web.rs` does it for the engine: the text of a request goes in
//! through memory the page asks for with `alloc`, the reports come out at `out_ptr`. One request, one thread, no clock.
//! A panic ends the call with a trap; the page's worker says it as an error and starts a fresh copy of the module.

use std::sync::Mutex;

use crate::{sim, Request};

static OUT: Mutex<Vec<u8>> = Mutex::new(Vec::new());

fn put(text: String) -> usize {
    let mut out = OUT.lock().unwrap();
    *out = text.into_bytes();
    out.len()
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

/// The same request as the program reads from stdin -> the same answer. Returns the length of the answer at `out_ptr`.
#[no_mangle]
pub extern "C" fn simulate(ptr: *const u8, len: usize) -> usize {
    let bytes = unsafe { std::slice::from_raw_parts(ptr, len) };
    let answer = serde_json::from_slice::<Request>(bytes).and_then(|req| {
        let out: Vec<sim::Report> = req.jobs.iter().map(|job| sim::run(job, &req.rules)).collect();
        serde_json::to_string(&out)
    });
    put(answer.unwrap_or_else(|e| serde_json::json!({ "error": format!("bad input: {e}") }).to_string()))
}
