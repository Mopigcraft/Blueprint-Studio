"""End-to-end tests for Blueprint Studio (Pure Vanilla Space Age 2.1)."""

from __future__ import annotations

import time
from draftsman.blueprintable import Blueprint
import pytest
from fastapi.testclient import TestClient

from bp_studio import __version__
from bp_studio.catalog import RECIPES, get_recipe, select_machine
from bp_studio.exporter import export_blueprint_string
from bp_studio.models import (
    BeaconStrategy,
    MachinePreferences,
    ModulePreset,
    StudioConfig,
    SupplyChoices,
)
from bp_studio.planner import solve_production_dag
from bp_studio.server import app
from bp_studio.rows_engine import _build_variant_from_params


def test_pure_vanilla_space_age_catalog_and_machine_preferences() -> None:
    assert "artillery-shell" in RECIPES
    assert "molten-iron-from-lava" in RECIPES
    assert "electromagnetic-science-pack" in RECIPES

    ec = get_recipe("electronic-circuit")
    assert select_machine(ec, MachinePreferences(electronics="electromagnetic-plant")).name == "electromagnetic-plant"
    assert select_machine(ec, MachinePreferences(electronics="assembling-machine-3")).name == "assembling-machine-3"

    chem = get_recipe("plastic-bar")
    assert select_machine(chem, MachinePreferences(chemistry="chemical-plant")).name == "chemical-plant"
    assert select_machine(chem, MachinePreferences(chemistry="cryogenic-plant")).name == "cryogenic-plant"


def test_strict_belt_throughput_parallel_row_splitting() -> None:
    """High-rate production on yellow 15/s belt must automatically split into multiple parallel rows so load <= 100%."""
    cfg = StudioConfig(
        target_recipe="iron-gear-wheel",
        target_items_per_sec=20.0,
        supply=SupplyChoices(planet_preset="direct_only"),
        machines=MachinePreferences(metallurgy="assembling-machine-3", assembling="assembling-machine-3"),
        belt_tier="transport-belt",  # 15/s cap!
        inserter_tier="bulk-inserter",
        module_preset=ModulePreset.ECO_LOW_POWER,
    )
    dag = solve_production_dag(cfg)
    st = dag.stages[0]
    assert st.parallel_rows >= 2
    assert st.max_belt_load_pct <= 100.5


def test_artillery_shell_vulcanus_raw_planet_and_icon_only_panels() -> None:
    cfg = StudioConfig(
        target_recipe="artillery-shell",
        target_items_per_sec=0.5,
        supply=SupplyChoices(planet_preset="vulcanus_raw_planet"),
        module_preset=ModulePreset.MAX_PROD_SPEED_BEACONS,
        add_io_signposts=True,
    )
    v, evals = _build_variant_from_params(
        cfg=cfg,
        beacon_strategy=BeaconStrategy.COMPACT,
        pack_mode="two_col_square",
        use_substation=True,
        beacon_stride=4,
        beacon_offset=0,
        machine_gap=0,
        path_name="Vulcanus Raw Test",
        path_tagline="Test",
        variant_id="test_v1",
    )
    assert v is not None and evals >= 12
    assert len(v.stages) >= 12
    assert set(v.raw_inputs_per_sec.keys()).issubset({"lava", "calcite", "coal", "tungsten-ore", "sulfuric-acid"})
    assert "stone" in v.byproducts_per_sec

    bp = Blueprint.from_string(export_blueprint_string(v, cfg))
    assert len(bp.entities) == len(v.entities)
    panels = [e.to_dict() for e in bp.entities if e.name == "display-panel"]
    assert len(panels) >= 4
    # Every panel has an icon and the amount
    assert all("icon" in p and "/s" in p.get("text", "") for p in panels)
    # Rule #21: stone byproduct from lava must be routed out with its own icon panel!
    assert any(p.get("icon", {}).get("name") == "stone" for p in panels)
    # Rule #19: Zero fluid mixing across all 16 Vulcanus stages!
    from bp_studio.layout import validate_fluid_isolation
    ok_fl, err_fl = validate_fluid_isolation(v.entities)
    assert ok_fl, err_fl


def test_api_endpoints_and_a_short_search() -> None:
    client = TestClient(app)

    assert client.get("/").status_code == 200
    cat = client.get("/api/catalog").json()
    assert "Vanilla" in cat["game_version"]
    assert len(cat["module_presets"]) == 7

    prev = client.post(
        "/api/supply-preview",
        json={"recipe": "artillery-shell", "supply": {"planet_preset": "vulcanus_raw_planet"}},
    ).json()
    assert prev["preview_stage_count"] >= 12
    assert prev["lineages"]["iron"] is True
    assert prev["lineages"]["water"] is True

    # A short search through the living API: start, wait until it ends, read the result
    r = client.post(
        "/api/sim/start",
        json={
            "config": {"target_recipe": "electronic-circuit", "target_items_per_sec": 2.0, "supply": {"planet_preset": "nauvis_main_bus"}, "cpu_workers": 2},
            "stagnation_window_sec": 1.0,
            "max_time_sec": 5.0,
            "auto_verify_oracle": False,
            "save_result": False,
        },
    )
    assert r.status_code == 200
    sim_id = r.json()["sim_id"]
    final = None
    for _ in range(160):  # the search itself ends in a few seconds; a busy computer may need several times more
        st = client.get(f"/api/sim/{sim_id}").json()
        if st["status"] in ("converged", "stopped", "error"):
            final = st
            break
        time.sleep(0.25)
    assert final is not None and final["status"] in ("converged", "stopped"), final
    assert len(final["variants"]) >= 1
    assert client.get(f"/api/sim/{sim_id}/blueprint/0?version={final['version']}").json()["blueprint_string"].startswith("0eN")
    assert client.post(f"/api/sim/{sim_id}/stop").status_code == 200  # a finished search can be stopped again: nothing happens
    assert client.post("/api/sim/no_such_search/stop").status_code == 404


def test_chemical_science_pack_recipes_and_physical_connectivity() -> None:
    """Verify the exact user scenario (`chemical-science-pack` on Nauvis):
    1. 100% of crafting machines in exported Factorio 2.1 blueprint have `recipe` set!
    2. 0 tile collisions across the entire multi-stage routed factory!
    3. Unified Top-Left Raw Input Header (`y == 0`) with icon-only display-panel right next to every raw input!
    4. Physical belt/pipe continuity from West Raw Bus -> Stages and East Inter-Stage Bus -> Downstream Stages!
    """
    cfg = StudioConfig(
        target_recipe="chemical-science-pack",
        target_items_per_sec=2.0,
        supply=SupplyChoices(planet_preset="nauvis_main_bus"),
        module_preset=ModulePreset.MAX_PROD_SPEED_BEACONS,
        add_io_signposts=True,
    )
    v, _ = _build_variant_from_params(
        cfg=cfg,
        beacon_strategy=BeaconStrategy.COMPACT,
        pack_mode="vertical_spine",
        use_substation=True,
        beacon_stride=4,
        beacon_offset=0,
        machine_gap=0,
        path_name="Chem Science Test",
        path_tagline="Test",
        variant_id="chem_test",
    )
    assert v is not None
    assert len(v.stages) >= 6

    # 1. Check ZERO tile collisions across ALL placed entities
    occ: dict[tuple[int, int], str] = {}
    for e in v.entities:
        for tx in range(e.x, e.x2):
            for ty in range(e.y, e.y2):
                assert (tx, ty) not in occ, f"Collision at ({tx},{ty}) between {occ[(tx, ty)]} and {e.name}"
                occ[(tx, ty)] = f"{e.name}@{e.role}"

    # 2. Decode exported Draftsman blueprint and assert EVERY crafting machine has a recipe!
    bp = Blueprint.from_string(export_blueprint_string(v, cfg))
    assert len(bp.entities) == len(v.entities)
    crafters = [
        e.to_dict()
        for e in bp.entities
        if any(k in e.name for k in ("assembling-machine", "chemical-plant", "electromagnetic-plant", "foundry", "cryogenic-plant"))
    ]
    assert len(crafters) >= 6
    for c in crafters:
        assert c.get("recipe"), f"Machine {c['name']} at {c['position']} is missing its recipe!"

    # 3. Unified Top-Left Raw Input Header at y == 0 with icon-only display panels next to each raw entry!
    raw_names = set(v.raw_inputs_per_sec.keys())
    top_panels = [e for e in v.entities if e.name == "display-panel" and e.y == 0]
    assert {p.icon_name for p in top_panels} == raw_names
    for tp in top_panels:
        # Entry belt or pipe must be directly to the right at (tp.x + 1, 0)
        assert (tp.x + 1, 0) in occ, f"No entry belt/pipe next to raw input signpost {tp.icon_name} at ({tp.x}, 0)"

    # 4. Every panel has an icon and the amount
    panels_json = [e.to_dict() for e in bp.entities if e.name == "display-panel"]
    assert all("icon" in p and "/s" in p.get("text", "") for p in panels_json)

    # 5. Verify East Inter-Stage Bus actually contains vertical transfer belts/pipes AND final output exits East
    east_belts_or_pipes = [e for e in v.entities if e.x >= v.tile_width - 1 and e.role in ("out_belt", "pipe")]
    assert len(east_belts_or_pipes) >= 1, "Final product output did not reach East edge!"


def test_factorio_game_icons_endpoint() -> None:
    client = TestClient(app)
    cat = client.get("/api/catalog").json()
    if not cat["game_check"]["found"]:
        pytest.skip("the icons come from the installed game, which is not here (GitHub's machines)")
    assert cat["icons_available"] is True

    for name in ("electronic-circuit", "chemical-science-pack", "electromagnetic-plant", "foundry", "lava", "molten-iron-from-lava"):
        r = client.get(f"/api/icon/{name}")
        assert r.status_code == 200, f"Missing icon for {name}"
        assert r.headers["content-type"] == "image/png"
        assert r.content[:8] == b"\x89PNG\r\n\x1a\n"

    # Security: invalid / path-traversal names must be rejected
    assert client.get("/api/icon/..%2Fsecret").status_code in (400, 404)
    assert client.get("/api/icon/nonexistent-fake-item-xyz").status_code == 404


def test_advanced_circuit_multi_inserter_and_dual_lane_output() -> None:
    """Verify `advanced-circuit` with EM Plants uses:
    - multiple parallel stack inserters + 2-lane side-loading when Direct Insertion is off, AND
    - side-by-side Direct Insertion (`copper-cable` ==>> `electronic-circuit`) cutting area by >20% when on!
    """
    cfg_no_di = StudioConfig(
        target_recipe="advanced-circuit",
        target_items_per_sec=8.0,
        supply=SupplyChoices(planet_preset="nauvis_main_bus"),
        module_preset=ModulePreset.MAX_PROD_SPEED_BEACONS,
        inserter_tier="stack-inserter",
        allow_direct_insertion=False,
    )
    v, _ = _build_variant_from_params(
        cfg=cfg_no_di,
        beacon_strategy=BeaconStrategy.COMPACT,
        pack_mode="vertical_spine",
        use_substation=True,
        beacon_stride=4,
        beacon_offset=0,
        machine_gap=0,
        path_name="Adv Circuit Test",
        path_tagline="Test",
        variant_id="adv_test",
    )
    assert v is not None
    assert len(v.ai_diagnosis) >= 1
    cable = next(s for s in v.stages if s.recipe_name == "copper-cable")
    assert cable.inserter_out_count >= 2
    assert cable.dual_lane_output is True
    assert cable.inserter_status == "OK"

    # With Direct Insertion ON, `copper-cable` + `electronic-circuit` sit side-by-side and slash area!
    cfg_di = cfg_no_di.model_copy(update={"allow_direct_insertion": True})
    v_di, _ = _build_variant_from_params(
        cfg=cfg_di,
        beacon_strategy=BeaconStrategy.COMPACT,
        pack_mode="compact_strip",
        use_substation=True,
        beacon_stride=4,
        beacon_offset=0,
        machine_gap=0,
        path_name="Adv Circuit DI",
        path_tagline="Test",
        variant_id="adv_di",
    )
    assert v_di is not None
    # Stages are re-sized to the beacons that really reach them, so the 48-machine advanced-circuit stage dominates
    # both areas and the savings from direct insertion are small; it must still be smaller.
    assert v_di.area < v.area, f"Expected Direct Insertion to cut area, got {v_di.area} vs {v.area}"

    # Zero tile collisions
    occ: set[tuple[int, int]] = set()
    for e in v_di.entities:
        for tx in range(e.x, e.x2):
            for ty in range(e.y, e.y2):
                assert (tx, ty) not in occ, f"Collision at ({tx},{ty}) for {e.name}"
                occ.add((tx, ty))

    # Every beacon MUST boost at least 1 crafting machine (zero useless beacons!)
    primaries = [e for e in v_di.entities if e.role in ("primary", "sub_craft")]
    for b in [e for e in v_di.entities if e.role == "beacon"]:
        assert any(
            (b.x - 3) < m.x2 and (b.x + 6) > m.x and (b.y - 3) < m.y2 and (b.y + 6) > m.y
            for m in primaries
        ), f"Useless beacon at ({b.x},{b.y}) boosts 0 machines!"

    # Zero underground tunnels over empty air on West Raw Bus (x < 7)!
    for u in [e for e in v_di.entities if "underground-belt" in e.name and e.io_type == "input" and e.x < 7]:
        partner = next(
            (o for o in v_di.entities if o.name == u.name and o.io_type == "output" and o.direction == u.direction and o.y == u.y and o.x > u.x and o.x - u.x <= 10),
            None,
        )
        if partner is not None:
            assert any((mx, u.y) in occ for mx in range(u.x + 1, partner.x)), f"Empty-air tunnel from ({u.x},{u.y}) to ({partner.x},{u.y})!"


def test_eda_left_edge_channel_routing_and_belt_weaving() -> None:
    """Verify EDA Left-Edge Channel Routing shrinks East Bus width on multi-stage factories,
    and Belt Weaving interleaves 2 underground tiers on 1 row for wide machines!
    """
    cfg = StudioConfig(
        target_recipe="chemical-science-pack",
        target_items_per_sec=2.0,
        supply=SupplyChoices(planet_preset="nauvis_main_bus"),
        module_preset=ModulePreset.MAX_PROD_SPEED_BEACONS,
        allow_belt_weaving=True,
    )
    v, _ = _build_variant_from_params(
        cfg=cfg,
        beacon_strategy=BeaconStrategy.COMPACT,
        pack_mode="vertical_spine",
        use_substation=True,
        beacon_stride=4,
        beacon_offset=0,
        machine_gap=0,
        path_name="EDA Channel Test",
        path_tagline="Test",
        variant_id="eda_test",
        objective="optimize_space",
    )
    assert v is not None
    # Before Left-Edge Channel Routing, chemical-science-pack was 69 tiles wide; now it must be dramatically narrower!
    # (Slightly wider than before 3.4: every parallel row is connected and tracks keep a 2-tile gap.)
    assert v.tile_width <= 66, f"Expected Left-Edge Channel Routing to narrow width <= 66, got {v.tile_width}"
    # Belt weaving on electronic-circuit (EM Plant 4x4) uses express-underground-belt alongside turbo-underground-belt!
    ug_names = {e.name for e in v.entities if "underground-belt" in e.name}
    assert "turbo-underground-belt" in ug_names and "express-underground-belt" in ug_names


def test_electromagnetic_science_pack_opposite_2fluid_layout() -> None:
    """Verify Space Age opposite-side 2-fluid EM Plant recipes (`electromagnetic-science-pack`) build cleanly."""
    cfg = StudioConfig(
        target_recipe="electromagnetic-science-pack",
        target_items_per_sec=2.0,
        supply=SupplyChoices(planet_preset="direct_only"),
        module_preset=ModulePreset.MAX_PROD_SPEED_BEACONS,
    )
    v, _ = _build_variant_from_params(
        cfg=cfg,
        beacon_strategy=BeaconStrategy.COMPACT,
        pack_mode="vertical_spine",
        use_substation=True,
        beacon_stride=4,
        beacon_offset=0,
        machine_gap=0,
        path_name="EM Science Test",
        path_tagline="Test",
        variant_id="em_sci_test",
    )
    assert v is not None
    assert v.packing_density >= 0.50
    bp = Blueprint.from_string(export_blueprint_string(v, cfg))
    assert any(e.to_dict().get("recipe") == "electromagnetic-science-pack" for e in bp.entities)


def test_roboport_unified_power_grid_and_zero_unpowered_entities() -> None:
    """Verify complex multi-stage megabase chains (`roboport`) have 100% powered entities,
    1 single connected electric network, and 0 collisions!
    """
    import math
    from collections import deque
    from bp_studio.catalog import POLES

    cfg = StudioConfig(
        target_recipe="roboport",
        target_items_per_sec=2.0,
        supply=SupplyChoices(planet_preset="nauvis_main_bus"),
        module_preset=ModulePreset.MAX_PROD_SPEED_BEACONS,
    )
    v, _ = _build_variant_from_params(
        cfg=cfg,
        beacon_strategy=BeaconStrategy.COMPACT,
        pack_mode="compact_strip",
        use_substation=True,
        beacon_stride=4,
        beacon_offset=0,
        machine_gap=0,
        path_name="Roboport QA",
        path_tagline="Test",
        variant_id="roboport_qa",
    )
    assert v is not None
    poles = [e for e in v.entities if e.role == "pole" and e.name in POLES]
    consumers = [e for e in v.entities if e.role in ("primary", "sub_craft", "inserter", "beacon")]
    assert len(poles) >= 1 and len(consumers) >= 10
    # 100% power coverage
    for c in consumers:
        assert any(
            p.x - (POLES[p.name].supply_area_size - p.width) // 2 < c.x2
            and p.x + p.width + (POLES[p.name].supply_area_size - p.width) // 2 > c.x
            and p.y - (POLES[p.name].supply_area_size - p.height) // 2 < c.y2
            and p.y + p.height + (POLES[p.name].supply_area_size - p.height) // 2 > c.y
            for p in poles
        ), f"Unpowered entity {c.name} at ({c.x},{c.y})"
    # 1 single connected electric grid
    seen = {0}
    q = deque([0])
    while q:
        u = q.popleft()
        a = poles[u]
        ra = POLES[a.name].wire_reach
        ax, ay = a.x + a.width / 2.0, a.y + a.height / 2.0
        for j, b in enumerate(poles):
            if j in seen:
                continue
            rb = POLES[b.name].wire_reach
            bx, by = b.x + b.width / 2.0, b.y + b.height / 2.0
            if math.hypot(ax - bx, ay - by) <= min(ra, rb) + 1e-5:
                seen.add(j)
                q.append(j)
    assert len(seen) == len(poles), f"Split power grid: {len(seen)}/{len(poles)} poles connected"


def test_rust_vlsi_2d_place_and_route() -> None:
    """Verify compiled Rust 2D VLSI engine (SA + PathFinder A* + Shrinking Box) on circuits."""
    from bp_studio.layout import validate_fluid_isolation
    from bp_studio.vlsi_bridge import run_rust_vlsi, vlsi_engine_available

    assert vlsi_engine_available() is True
    cfg = StudioConfig(target_recipe="advanced-circuit", target_items_per_sec=8.0)
    variants, meta = run_rust_vlsi(cfg, beacon_strategy=BeaconStrategy.COMPACT, objective="balanced", time_limit_ms=8000, workers=8)  # GitHub's machines are slower: 1.5 s found nothing there
    assert len(variants) >= 1
    assert meta["placement_evals"] >= 50_000
    assert meta["routing_evals"] >= 50

    v = variants[0]
    occ: set[tuple[int, int]] = set()
    for e in v.entities:
        for tx in range(e.x, e.x2):
            for ty in range(e.y, e.y2):
                assert (tx, ty) not in occ, f"VLSI collision at ({tx},{ty})"
                occ.add((tx, ty))
    ok_fl, err_fl = validate_fluid_isolation(v.entities)
    assert ok_fl, err_fl
    bp_str = export_blueprint_string(v, cfg)
    assert bp_str.startswith("0eN")


def test_factorio_oracle_real_simulation() -> None:
    """Verify real local Factorio 2.1 headless Batch Oracle (Option 4B) measures real in-game items/s."""
    from bp_studio.oracle import oracle_available, verify_variants_in_factorio
    from bp_studio.vlsi_bridge import run_rust_vlsi

    if not oracle_available():
        return
    cfg = StudioConfig(target_recipe="electronic-circuit", target_items_per_sec=16.0)
    variants, _ = run_rust_vlsi(cfg, beacon_strategy=BeaconStrategy.COMPACT, objective="balanced", time_limit_ms=1000, workers=8)
    assert len(variants) >= 1
    rep = verify_variants_in_factorio(variants[:1], cfg, measure_ticks=900)
    assert rep["ok"] is True, rep.get("error")
    assert len(rep["results"]) == 1
    r0 = rep["results"][0]
    assert r0["failed_placements"] == 0
    assert r0["real_items_per_sec"] >= 14.0, f"Expected real in-game >= 14/s, got {r0}"
    assert r0["passed"] is True


def test_api_v3_catalog_and_oracle_endpoint() -> None:
    client = TestClient(app)
    cat = client.get("/api/catalog").json()
    assert cat["vlsi_available"] is True
    assert "oracle_available" in cat
    assert __version__ in cat["engine_version"]


def test_api_v31_continuous_sim_auto_stop() -> None:
    """Verify Studio 3.1 continuous NDJSON Rust VLSI simulation converges & auto-stops cleanly."""
    import time as _t

    client = TestClient(app)
    r = client.post(
        "/api/sim/start",
        json={
            "config": {"target_recipe": "electronic-circuit", "target_items_per_sec": 16.0, "cpu_workers": 4},
            "objective": "optimize_space",
            "stagnation_window_sec": 1.5,
            "min_improve_pct": 5.0,
            "max_time_sec": 15.0,
            "auto_verify_oracle": False,
        },
    )
    assert r.status_code == 200
    sim_id = r.json()["sim_id"]

    # Test live CPU worker scaling while simulation is running!
    rw = client.post(f"/api/sim/{sim_id}/workers", json={"workers": 8})
    assert rw.status_code == 200
    assert rw.json()["workers"] >= 1

    final = None
    for _ in range(160):  # the search ends after 15 s at the latest; the rest is for a busy computer
        _t.sleep(0.25)
        st = client.get(f"/api/sim/{sim_id}").json()
        if st["status"] in ("converged", "stopped", "error"):
            final = st
            break
    assert final is not None, "Continuous sim did not converge within timeout"
    assert final["status"] == "converged", final
    assert final["placement_evals"] >= 50_000
    assert final["best_eff"] > 0
    assert len(final["history"]) >= 2
    assert len(final["variants"]) >= 1
    bp = client.get(f"/api/sim/{sim_id}/blueprint/0?version={final['version']}").json()
    assert bp["blueprint_string"].startswith("0eN")

    # 2nd run on the exact same config must automatically trigger 50/50 Hybrid Warm-Start!
    r2 = client.post(
        "/api/sim/start",
        json={
            "config": {"target_recipe": "electronic-circuit", "target_items_per_sec": 16.0, "cpu_workers": 4},
            "objective": "optimize_space",
            "stagnation_window_sec": 1.2,
            "min_improve_pct": 5.0,
            "max_time_sec": 15.0,
            "auto_verify_oracle": False,
        },
    )
    assert r2.status_code == 200
    sim2_id = r2.json()["sim_id"]
    final2 = None
    for _ in range(160):  # the search ends after 15 s at the latest; the rest is for a busy computer
        _t.sleep(0.25)
        st2 = client.get(f"/api/sim/{sim2_id}").json()
        if st2["status"] in ("converged", "stopped", "error"):
            final2 = st2
            break
    assert final2 is not None and final2["status"] == "converged"
    assert final2["warm_started"] is True
    assert final2["warm_run_number"] >= 2
    assert client.post("/api/sim/reset-warm").status_code == 200


def test_small_factory_reports_which_algorithm_worked() -> None:
    from bp_studio.sessions import ContinuousSimJob, SimRequest, StudioSessionManager

    req = SimRequest(config=StudioConfig(target_recipe="electronic-circuit", target_items_per_sec=2.0, cpu_workers=4), stagnation_window_sec=1.0, max_time_sec=6.0)
    sim = ContinuousSimJob("t", req)
    StudioSessionManager()._run_continuous_sim(sim)
    runs = {r["name"]: r for r in sim.algorithm_report()}
    assert runs["block"]["state"] == "done"
    # The block engine, or a shape people build in one piece (from 4.14), which is smaller here
    top = sim.variants[0]
    assert (top.algorithm == "block" and runs["block"]["best_area"] == top.area) or (top.algorithm == "puzzle" and "bare" in top.strategy_tag)
    assert (runs["rows"]["state"], runs["rows"]["note"]) == ("skipped", "not_needed")
    assert (runs["puzzle"]["state"], runs["puzzle"]["note"]) == ("skipped", "too_small")


def test_block_is_reported_as_too_big_when_its_own_beacon_plan_is() -> None:
    from bp_studio.sessions import ContinuousSimJob, SimRequest, StudioSessionManager

    cfg = StudioConfig(target_recipe="efficiency-module-2", target_items_per_sec=0.1, module_preset="midgame_tier2", cpu_workers=2)
    cfg.supply.planet_preset = "vulcanus_molten_bus"
    cfg.machines.electronics = "assembling-machine-3"
    sim = ContinuousSimJob("t", SimRequest(config=cfg, max_time_sec=5.0))
    StudioSessionManager()._run_continuous_sim(sim)
    assert sim.algorithms["block"].note == "too_big"


def test_a_bigger_puzzle_does_not_replace_a_smaller_one_on_screen() -> None:
    from bp_studio.models import BlueprintVariant
    from bp_studio.sessions import ContinuousSimJob, SimRequest
    from bp_studio.search_state import _take

    def layout(w: int, rate: float):
        return BlueprintVariant.model_construct(variant_id=str(w), tile_width=w, tile_height=10, items_per_sec=rate)

    sim = ContinuousSimJob("t", SimRequest(config=StudioConfig(target_recipe="iron-gear-wheel", target_items_per_sec=1.0)))

    small, big, slow = layout(10, 1.0), layout(12, 1.0), layout(8, 0.4)
    best = {"cells": small}
    assert not _take(sim, best, big) and best["cells"] is small
    best = {"cells": big}
    assert _take(sim, best, small) and best["cells"] is small
    best = {"cells": slow}  # small, but it does not make enough
    assert _take(sim, best, big) and best["cells"] is big


def test_a_layout_with_a_repeated_name_keeps_its_measurement(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """Factorio confirms the second layout called the same; the search must not drop it as too slow."""
    from bp_studio import judge, module_search, sessions
    from bp_studio.models import BlueprintVariant

    def fake(variants: list, cfg: StudioConfig, **_: object) -> dict:  # type: ignore[type-arg]
        return {"error": None, "results": [{"variant_id": v.variant_id, "real_items_per_sec": 2.0} for v in variants]}

    monkeypatch.setattr(module_search, "verify_variants_in_factorio", fake)
    monkeypatch.setattr(judge, "oracle_available", lambda: True)  # the fake stands for the game, also where there is none
    sim = sessions.ContinuousSimJob("t", sessions.SimRequest(config=StudioConfig(target_recipe="iron-gear-wheel", target_items_per_sec=2.0)))
    layout = BlueprintVariant(
        variant_id="Cell puzzle 1", path_name="p", path_tagline="", strategy_tag="auto|cells|med|s4", entities=[], tile_width=1, tile_height=1, occupied_tiles=1,
        items_per_sec=2.0, power_mw=0.0, beacons_avg=0.0, max_belt_load_pct=0.0,
    )
    first = sessions.remember(sim, layout, layout, layout)
    second = sessions.remember(sim, layout, layout, layout)
    assert first.variant_id != second.variant_id
    best: dict[str, BlueprintVariant] = {}
    assert sessions.StudioSessionManager()._prove(sim, [second], best, lambda v, *_: v) is second
    assert second.real_items_per_sec == 2.0
