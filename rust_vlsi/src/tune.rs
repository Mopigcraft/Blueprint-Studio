//! Settings of the search that can be changed without a new build, for measuring which values work best.
//! `BP_TUNE="name=value,name=value"`; a name that is not given keeps the value written in the code.

use std::collections::HashMap;
use std::sync::OnceLock;

static VALUES: OnceLock<HashMap<String, f64>> = OnceLock::new();

pub fn get(name: &str, default: f64) -> f64 {
    VALUES
        .get_or_init(|| {
            std::env::var("BP_TUNE")
                .unwrap_or_default()
                .split(',')
                .filter_map(|kv| {
                    let (k, v) = kv.split_once('=')?;
                    Some((k.trim().to_string(), v.trim().parse().ok()?))
                })
                .collect()
        })
        .get(name)
        .copied()
        .unwrap_or(default)
}
