"""Do the simulator of the desktop and the one of the browser (WebAssembly) give the same answers on every recorded layout?

    python tools/sim_wasm_check.py          # needs node and both builds of rust_sim (notes in tools/build_site.py)

Every whole report is compared (made, what left, ...), and the time of both is said.
"""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

from sim_check import TRUTH
from sim_check_spoil import described
from sim_truth_more import load

from bp_studio import progress
from bp_studio.simulator import rate_of, run

ROOT = Path(__file__).resolve().parents[1]
WASM = ROOT / "rust_sim" / "target" / "wasm32-unknown-unknown" / "release" / "factorio-sim.wasm"


def main() -> None:
    node = shutil.which("node")
    if not node:
        raise SystemExit("node is not installed")
    sets = {"truth": json.loads(TRUTH.read_text(encoding="utf-8")), "fluids": load("fluids"), "whole": load("whole"),
            "spoil": [{**r, "spec": described(r)} for r in load("spoil")]}
    worst = 0
    watched = progress.Run("check", "Browser simulator against the desktop one", [{"id": n, "name": n} for n in sets])
    for name, rows in sets.items():
        watched.begin(name)
        rows = [r for r in rows if not r["failed"]]
        start = time.perf_counter()
        native = run([r["spec"] for r in rows], 1)
        native_sec = time.perf_counter() - start
        with tempfile.TemporaryDirectory() as tmp:
            asked = Path(tmp) / "requests.jsonl"
            asked.write_text("".join(json.dumps({"threads": 1, "rules": {}, "jobs": [r["spec"]]}) + "\n" for r in rows), encoding="utf-8")
            done = subprocess.run([node, str(ROOT / "tools" / "sim_wasm.mjs"), str(WASM), str(asked)], capture_output=True, text=True, check=True)
        answers = [json.loads(line) for line in done.stdout.splitlines()]
        other = [a["out"][0] for a in answers]
        differ = sum(a != b for a, b in zip(native, other))
        rates = sum(rate_of(r["spec"], a) != rate_of(r["spec"], b) for r, a, b in zip(rows, native, other))
        ms = sorted(a["ms"] for a in answers)
        worst += differ + (len(other) != len(native))
        print(f"{name}: {len(rows)} layouts, {differ} reports differ, {rates} rates differ; native {native_sec:.1f} s, wasm {sum(ms) / 1000:.1f} s "
              f"(median {ms[len(ms) // 2]:.0f} ms, longest {ms[-1] / 1000:.1f} s)")
        watched.end(name, "failed" if differ or len(other) != len(native) else "passed", error=f"{len(rows)} layouts, {differ} reports differ")
    watched.finish()
    raise SystemExit(1 if worst else 0)


if __name__ == "__main__":
    main()
