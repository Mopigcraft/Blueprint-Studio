"""The simulator (rust_sim) against what Factorio measured earlier: the game itself is not started here."""
from __future__ import annotations

import json
from pathlib import Path
import sys

import pytest

from bp_studio.simulator import SIM_BIN, run

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

pytestmark = pytest.mark.skipif(not Path(SIM_BIN).exists(), reason="build rust_sim first")


def test_decisions_agree_with_the_game():
    from sim_check import judge, simulate

    rows = json.loads((ROOT / "benchmarks" / "sim" / "truth.json").read_text(encoding="utf-8"))
    got = judge(rows, simulate(rows, {}))
    assert got["wrong_yes"] <= 1, got  # at the very limit
    assert got["wrong_no"] <= 1, got  # 49.992/s where the game made 50.000 and 50.0 was asked for: "close", so the game decides
    assert got["within_3%"] >= 308, got


@pytest.mark.parametrize("which, most, wrong", [("fluids", 1000, 1), ("whole", 60, 2)])
def test_fluids_and_whole_factories_agree_with_the_game(which: str, most: int, wrong: int):
    """Every sure answer is right, but for one circuit cell (8fa6a35d50d21f3f: 4% less in the game)."""
    from sim_truth_more import load

    from bp_studio.oracle import reaches_rate
    from bp_studio.simulator import rate_of, run, verdict

    rows = [r for r in load(which) if len(r["machines"]) <= most]
    got = [(r, rate_of(r["spec"], o)) for r, o in zip(rows, run([r["spec"] for r in rows]))]
    sure = [r["id"] for r, rate in got if (v := verdict(rate, r["plan"])) != "close" and (v == "yes") != reaches_rate(r["real"], r["plan"])]
    assert sure in ([], ["8fa6a35d50d21f3f"]), sure
    assert sum(abs(rate - r["real"]) > 0.1 * max(r["real"], r["plan"] * 0.1) for r, rate in got) <= wrong


def test_things_that_spoil_agree_with_the_game():
    """Before and after a standstill, 409 rows, three of four with a fault. No row as the program makes it is judged wrongly,
    and without arms for spoilage none may count as working."""
    from sim_check_spoil import described, final
    from sim_truth_more import load

    from bp_studio.oracle import reaches_rate
    from bp_studio.simulator import rate_of, verdict

    rows = [r for r in load("spoil") if not r["failed"]]
    specs = [described(r) for r in rows]
    wrong = []
    for r, s, o in zip(rows, specs, run(specs, 8)):
        v = verdict(rate_of(s, o), r["plan"])
        if v != "close" and (v == "yes") != reaches_rate(final(r["plan"], r["real"], r["after"]), r["plan"]):
            wrong.append(r["how"])
        assert r["how"] != "no_waste_arms" or v != "yes", r["id"]
    assert len(wrong) <= 6 and not {"as made", "no_filter", "no_waste_arms"} & set(wrong), wrong


def test_belts_from_the_side_agree_with_the_game():
    """A belt running into the side of another one fills the lane to the end; the straight belt goes first."""
    import sim_side

    from bp_studio.simulator import run

    truth, ts = json.loads(sim_side.OUT.read_text(encoding="utf-8")), sim_side.tests()
    good = 0
    for t, o in zip(ts, run([sim_side.spec(t) for t in ts])):
        flow = {(f[0], f[1]): f[2:4] for f in o["flow"]}
        good += all(abs(a - b) <= 0.3 for e in t["entities"] if e.get("watch") for a, b in zip(truth[t["id"]][e["watch"]], flow[e["x"], e["y"]]))
    assert good >= 72


def test_heavy_oil_leaves_a_refinery_by_one_opening():
    from bp_studio.simulator import _openings

    assert _openings("simple-coal-liquefaction", "output") == {"heavy-oil": 0}
    assert _openings("basic-oil-processing", "output") == {"petroleum-gas": 2}


def test_single_inserters_agree_with_the_game():
    from sim_arms import OUT, tests
    from sim_arms_check import spec

    from bp_studio.simulator import run

    for stage, rows in json.loads(OUT.read_text(encoding="utf-8")).items():
        rates = {r["id"]: r["rate"] for r in rows}
        chests = [t for t in tests() if t["id"].endswith("|chest-chest")]
        for t, o in zip(chests, run([spec(t, stage) for t in chests])):
            assert o["crafts"][-1] / 120 == pytest.approx(rates[t["id"]], rel=0.01), (stage, t["id"])


def test_a_hand_at_the_first_tile_of_a_belt_waits_for_things_to_ride_in() -> None:
    """The feed used to put things right under the hand: up to twice as much as in the game (benchmarks/sim/near.json)."""
    import sim_near

    truth = {r["id"]: r["rate"] for r in json.loads(sim_near.OUT.read_text(encoding="utf-8"))["space"]}
    ts = [t for t in sim_near.tests() if t["id"].startswith(("bulk-inserter", "long-handed"))]
    for t, o in zip(ts, run([sim_near.spec(t, "space") for t in ts])):
        assert o["moved"][0] == pytest.approx(truth[t["id"]], rel=0.03), t["id"]
