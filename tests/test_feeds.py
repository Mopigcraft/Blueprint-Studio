"""1.1.1: one trunk per item instead of a belt for every copy (feeds.py), and the score that charges for more belts."""

from __future__ import annotations

import json
from pathlib import Path

from bp_studio import feeds
from bp_studio.flow import check_flow
from bp_studio.models import BlueprintVariant, StudioConfig
from bp_studio.oracle import _detect_io_ports
from bp_studio.scoring import compute_score, score_variant

DATA = json.loads((Path(__file__).parent / "data" / "stack-green-circuits-45.json").read_text(encoding="utf-8"))


def _case() -> tuple[StudioConfig, BlueprintVariant]:
    return StudioConfig(**DATA["config"]), BlueprintVariant(**DATA["layout"])


def test_four_copies_with_belts_of_their_own_count_eight_belts_too_many() -> None:
    _, v = _case()
    # iron on one lane 4 x 9.07/s needs two belts, copper 4 x 11/s one, the product 4 x 11.25/s one
    assert feeds.extra_belts(v) == 2 + 3 + 3


def test_trunks_bring_every_copy_its_share_on_the_lanes_it_takes() -> None:
    cfg, v = _case()
    m = feeds.merged(v, cfg)
    assert m is not None and feeds.extra_belts(m) == 0
    assert (m.tile_width, m.tile_height) == (23, 47)
    entries, exits = _detect_io_ports(m, cfg)
    assert sorted(p["name"] for p in entries) == ["copper-plate", "iron-plate", "iron-plate"]
    assert [p.get("lane") for p in entries if p["name"] == "iron-plate"] == [2, 2]  # iron stays on its lane
    assert len(exits) == 1 and exits[0]["x"] == m.tile_width - 1
    lanes = {(p["x"], p["y"]): (p["lane"] - 1,) if p.get("lane") else (0, 1) for p in entries}
    tiles: dict[str, list[tuple[int, int]]] = {}
    for p in entries:
        tiles.setdefault(p["name"], []).append((p["x"], p["y"]))
    assert check_flow(m.entities, tiles, True, lanes)[0] >= 0.999
    names = {e.name for e in m.entities}
    assert "turbo-splitter" in names and "turbo-underground-belt" in names  # splitters above entries, tunnels under trunks


def test_a_belt_too_many_costs_more_than_the_room_a_trunk_takes() -> None:
    cfg, v = _case()
    m = feeds.merged(v, cfg)
    for w in (v, m):
        score_variant(w, "balanced", cfg.target_items_per_sec)
    assert m.score < v.score
    term = next(t for t in v.score_breakdown.terms if t.key == "belts")
    assert term.value == 8 and term.tiles == 800


def test_exits_are_not_gathered_across_an_entry_on_the_right() -> None:
    """Gears come in from the right between the two exits: the gathering column stood in their way, 0/s in the game."""
    case = json.loads((Path(__file__).parent / "data" / "engines-entry-on-the-right.json").read_text(encoding="utf-8"))
    cfg, v = StudioConfig(**case["config"]), BlueprintVariant(**case["layout"])
    entries, _ = _detect_io_ports(v, cfg)
    assert any(p["x"] == v.tile_width - 1 for p in entries) and feeds.extra_belts(v) == 1
    assert feeds.merged(v, cfg) is None


def test_no_extra_belts_cost_nothing() -> None:
    b = compute_score(objective="balanced", area=100, width=10, height=10, transport_tiles=0, power_mw=0, items_per_sec=1, target=1)
    assert next(t for t in b.terms if t.key == "belts").tiles == 0


def test_four_half_belt_exits_merge_into_two_belts() -> None:
    """Four 11.25/s exits on blue belts cannot put three on one belt (one lane would take 22.5/s > 22.05/s),
    so `_outputs` splits them into two pairs instead of giving up."""
    from bp_studio.models import BeaconStrategy, ModulePreset
    from bp_studio.module_search import whole_patterns

    cfg = StudioConfig(
        target_recipe="plastic-bar", target_items_per_sec=45.0,
        belt_tier="express-transport-belt", inserter_tier="bulk-inserter",
        module_preset=ModulePreset.MAX_PROD_SPEED_BEACONS, beacon_strategy=BeaconStrategy.AUTO,
    )
    four_exit = next(v for v in whole_patterns(cfg) if len(_detect_io_ports(v, cfg)[1]) == 4)
    m = feeds.merged(four_exit, cfg)
    assert m is not None
    assert len(_detect_io_ports(m, cfg)[1]) == 2
    assert feeds.extra_belts(m) < feeds.extra_belts(four_exit)
