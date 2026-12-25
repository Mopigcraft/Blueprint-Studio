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
    from bp_studio.catalog import port_fluids

    assert port_fluids("simple-coal-liquefaction", "output") == {0: "heavy-oil"}
    assert port_fluids("basic-oil-processing", "output") == {2: "petroleum-gas"}
    assert port_fluids("basic-oil-processing", "input") == {1: "crude-oil"}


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


def test_quality_splitters_and_hand_limits_agree_with_the_game():
    """Small layouts for one rule each (tools/sim_parts.py): quality of machines, inserters, beacons and modules, splitters
    that join, prefer or filter, and hand limits. Only a splitter that deals different things to two sides is refused."""
    import sim_parts

    truth = json.loads(sim_parts.OUT.read_text(encoding="utf-8"))
    got = sim_parts.compare(sim_parts.tests(), truth)
    for t, e, _ in got:
        if e is None:  # two ways out, two things coming in, no filter
            items = {f["item"] for f in t["feeds"]}
            assert len(t["exits"]) == 2 and len(items) > 1 and not any("filter" in x for x in t["entities"]), t["id"]
    far = {t["id"]: round(e, 3) for t, e, _ in got if e is not None and e > (0.1 if t["group"] in ("quality", "beacons", "modules") else 0.03)}
    assert not far, far


def test_speeds_of_better_machines_and_inserters_are_the_games():
    import sim_parts

    by = {r["id"]: r for r in json.loads(sim_parts.OUT.read_text(encoding="utf-8"))["tests"]}
    for t in sim_parts.tests():
        if t["group"] in ("quality", "beacons", "modules"):
            spec, game = sim_parts.spec(t), by[t["id"]]
            for mine, real in zip(spec["machines"], game["machines"]):
                assert (mine["speed"], mine["prod"]) == pytest.approx((real["speed"], real["prod"]), abs=1e-3), t["id"]
            for mine, real in zip(spec["arms"], game["arms"]):
                assert (mine["turn"], mine["stretch"]) == pytest.approx((real["turn"], real["stretch"])), t["id"]


def test_a_splitter_that_deals_two_things_to_two_sides_is_refused():
    import sim_parts

    from bp_studio.simulator import Unsupported

    ts = {t["id"]: t for t in sim_parts.tests()}
    with pytest.raises(Unsupported):
        run([sim_parts.spec(ts["s/one-slow-out"])])


def test_catalyst_ignored_by_productivity_for_non_loop_recipe():
    """Catalysts (`ignored_by_productivity`) apply to ALL recipes, not just LOOP_OK (e.g. fish-breeding)."""
    from bp_studio.catalog import RESEARCH
    from bp_studio.models import BlueprintVariant, Direction21, PlacedEntity, StudioConfig
    from bp_studio.simulator import spec_of

    # fish-breeding: 2 raw-fish + 100 nutrients + 100 water -> 3 raw-fish (ignored_by_productivity=2)
    m = PlacedEntity(name="biochamber", x=0, y=0, width=3, height=3, direction=Direction21.NORTH,
                     recipe="fish-breeding", role="primary")
    v = BlueprintVariant(variant_id="t", path_name="t", path_tagline="", strategy_tag="bare",
                         entities=[m], tile_width=3, tile_height=3, occupied_tiles=9,
                         items_per_sec=1.0, power_mw=0.5, beacons_avg=0.0, max_belt_load_pct=0.0)
    cfg = StudioConfig(target_recipe="fish-breeding", target_items_per_sec=1.0)
    spec = spec_of(v, cfg, RESEARCH["space"], 600, 600, ports=([], []))
    assert spec["machines"][0]["kept"] == [2.0]

    # Run a direct simulator spec with a catalyst recipe (needs 1, makes 4, kept 1, prod 0.5, speed 2, energy 4 -> 0.5 crafts/s)
    direct = {
        "machines": [{
            "x": 0, "y": 0, "w": 3, "h": 3, "speed": 2.0, "energy": 4.0, "prod": 0.5,
            "needs": [["iron-plate", 1]], "makes": [["iron-gear-wheel", 4]], "kept": [1.0],
        }],
        "arms": [
            {"x": 1, "y": 3, "dir": 2, "reach": 1, "turn": 0.1, "stretch": 0.1, "hand": 4, "stack": 1, "full": False},
            {"x": 1, "y": -1, "dir": 2, "reach": 1, "turn": 0.1, "stretch": 0.1, "hand": 4, "stack": 1, "full": False},
        ],
        "belts": [
            {"x": 1, "y": 4, "w": 1, "h": 1, "dir": 1, "kind": "belt", "enter": True, "speed": 8, "span": 0, "name": "transport-belt"},
            {"x": 1, "y": -2, "w": 1, "h": 1, "dir": 1, "kind": "belt", "enter": True, "speed": 8, "span": 0, "name": "transport-belt"},
        ],
        "feeds": [{"x": 1, "y": 4, "item": "iron-plate", "lane": 0}],
        "exits": [{"x": 1, "y": -2, "way": [1, 0]}],
        "product": "iron-gear-wheel", "warmup": 1200, "measure": 3600,
    }
    rep = run([direct])[0]
    assert rep["made"] == pytest.approx(2.75, rel=0.02)
    assert rep["outs"]["iron-gear-wheel"] == pytest.approx(2.75, rel=0.02)


def test_round_robin_arms_sharing_same_belt_tile():
    """Two arms taking from the same belt tile share an under-supplied item stream fairly instead of one starving."""
    # Yellow belt (15/s) on lane 1 only -> 7.5/s iron-plate at (2, 2).
    # Two fast assemblers at y=-1..-3 and y=4..6 each want 5/s (total 10/s > 7.5/s), both taking from (2, 2).
    spec = {
        "machines": [
            {"x": 1, "y": -2, "w": 3, "h": 3, "speed": 2.5, "energy": 0.5, "prod": 0.0,
             "needs": [["iron-plate", 2]], "makes": [["iron-gear-wheel", 1]]},
            {"x": 1, "y": 4, "w": 3, "h": 3, "speed": 2.5, "energy": 0.5, "prod": 0.0,
             "needs": [["iron-plate", 2]], "makes": [["iron-gear-wheel", 1]]},
        ],
        "arms": [
            # Both take from belt tile (2, 2)
            {"x": 2, "y": 1, "dir": 2, "reach": 1, "turn": 0.04, "stretch": 0.07, "hand": 1, "stack": 1, "full": False},
            {"x": 2, "y": 3, "dir": 0, "reach": 1, "turn": 0.04, "stretch": 0.07, "hand": 1, "stack": 1, "full": False},
            # Outputs to exit belts
            {"x": 2, "y": -3, "dir": 2, "reach": 1, "turn": 0.1, "stretch": 0.1, "hand": 4, "stack": 1, "full": False},
            {"x": 2, "y": 7, "dir": 0, "reach": 1, "turn": 0.1, "stretch": 0.1, "hand": 4, "stack": 1, "full": False},
        ],
        "belts": [
            {"x": 1, "y": 2, "w": 1, "h": 1, "dir": 1, "kind": "belt", "enter": True, "speed": 8, "span": 0, "name": "transport-belt"},
            {"x": 2, "y": 2, "w": 1, "h": 1, "dir": 1, "kind": "belt", "enter": True, "speed": 8, "span": 0, "name": "transport-belt"},
            {"x": 2, "y": -4, "w": 1, "h": 1, "dir": 1, "kind": "belt", "enter": True, "speed": 8, "span": 0, "name": "transport-belt"},
            {"x": 2, "y": 8, "w": 1, "h": 1, "dir": 1, "kind": "belt", "enter": True, "speed": 8, "span": 0, "name": "transport-belt"},
        ],
        "feeds": [{"x": 1, "y": 2, "item": "iron-plate", "lane": 1}],
        "exits": [{"x": 2, "y": -4, "way": [1, 0]}, {"x": 2, "y": 8, "way": [1, 0]}],
        "product": "iron-gear-wheel", "warmup": 600, "measure": 1800,
    }
    rep = run([spec])[0]
    w0, w1 = rep["working"]
    assert w0 > 0.2 and w1 > 0.2 and abs(w0 - w1) < 0.05, rep["working"]
