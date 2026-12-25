"""The simulator built for the browser is not older than its source, and no build of it passes over a part of a description
it does not know: an old `simulator.wasm` on a page would answer for a factory with that part left out."""

import json
from pathlib import Path
import shutil
import subprocess

import pytest

from bp_studio import simulator
from bp_studio.catalog import research_of
from bp_studio.models import StudioConfig
from bp_studio.module_search import whole_patterns

ROOT = Path(__file__).resolve().parents[1]
SIM = ROOT / "rust_sim"
WASM = SIM / "target" / "wasm32-unknown-unknown" / "release" / "factorio-sim.wasm"


def _spec() -> dict:
    """Coal liquefaction: its description has the newest parts (a wired pump, fluid poured in once)."""
    cfg = StudioConfig(target_recipe="coal-liquefaction", target_items_per_sec=13, module_preset="none", beacon_strategy="none")
    spec = simulator.spec_of(whole_patterns(cfg)[0], cfg, research_of(cfg), 600, 600)
    assert spec["gates"] and any(n.get("start") for n in spec["nets"])
    return spec


def _newer(spec: dict) -> list[dict]:
    """The same with something a program of today does not know, at the top and inside."""
    return [{**spec, "of_tomorrow": 1}, {**spec, "nets": [{**spec["nets"][0], "of_tomorrow": 1}, *spec["nets"][1:]]}]


@pytest.mark.skipif(not simulator.SIM_BIN.is_file(), reason="the simulator is not built")
def test_the_simulator_refuses_what_it_does_not_know():
    for spec in _newer(_spec()):
        with pytest.raises(RuntimeError, match="of_tomorrow"):
            simulator.run([spec])


@pytest.mark.skipif(not (WASM.is_file() and simulator.SIM_BIN.is_file() and shutil.which("node")), reason="needs both builds of the simulator and node")
def test_the_browser_build_is_the_same_simulator(tmp_path):
    sources = [*(SIM / "src").glob("*.rs"), SIM / "Cargo.toml"]
    assert WASM.stat().st_mtime >= max(f.stat().st_mtime for f in sources), "simulator.wasm is older than rust_sim: build it again (tools/build_site.py)"
    spec = _spec()
    asked = tmp_path / "requests.jsonl"
    asked.write_text("".join(json.dumps({"threads": 1, "rules": {}, "jobs": [s]}) + "\n" for s in [spec, *_newer(spec)]), encoding="utf-8")
    done = subprocess.run([shutil.which("node"), str(ROOT / "tools" / "sim_wasm.mjs"), str(WASM), str(asked)], capture_output=True, text=True, check=True)
    same, *refused = [json.loads(line)["out"] for line in done.stdout.splitlines()]
    assert same == simulator.run([spec])
    assert all("of_tomorrow" in r["error"] for r in refused)
