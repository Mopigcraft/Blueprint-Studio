"""Bridge between Python Factorio 2.1 Space Age catalog/planner and the compiled Rust 2D VLSI
Place & Route engine (`rust_vlsi/target/release/factorio-vlsi.exe`).
"""

from __future__ import annotations

from collections.abc import Callable
import json
import os
from pathlib import Path
import subprocess
from typing import Any

from bp_studio.auditor import audit_variant
from bp_studio.catalog import (
    stacks_in,
    BEACON_EFF,
    BELTS,
    INSERTERS,
    QUALITY_MULT,
    inserter_speed,
    get_fluidbox_ports,
    made_per_craft,
    port_fluids,
    scaled_module_effects,
)
from bp_studio.flow import check_flow, check_fluids, in_and_out, inserter_share
from bp_studio.layout import _machine_dir_for_south_fluid
from bp_studio.models import (
    BeaconStrategy,
    BlueprintVariant,
    Direction21,
    PlacedEntity,
    StageReport,
    StudioConfig,
)
from bp_studio.planner import DagSolution, solve_production_dag
from bp_studio.procs import run_stoppable
from bp_studio.scoring import score_variant, weights_for
from bp_studio.paths import ENGINE

# BP_STUDIO_ENGINE points at another build, e.g. a frozen copy that a long measurement uses while the engine is rebuilt
RUST_BIN = Path(os.environ.get("BP_STUDIO_ENGINE") or ENGINE)


def vlsi_engine_available() -> bool:
    return RUST_BIN.is_file()


def _opening(recipe: str, side: str, fluid: str) -> int:
    """The number of the connection where a machine takes in or gives this fluid."""
    return next((k for k, name in port_fluids(recipe, side).items() if name == fluid), 0)


def _build_problem_spec(
    cfg: StudioConfig,
    dag: DagSolution,
    beacon_strategy: BeaconStrategy,
    objective: str,
    time_limit_ms: int,
    workers: int,
    seed: int,
) -> dict[str, Any]:
    tier_order = ["transport-belt", "fast-transport-belt", "express-transport-belt", "turbo-transport-belt"]
    idx_a = tier_order.index(cfg.belt_tier) if cfg.belt_tier in tier_order else 3
    spec_a = BELTS[tier_order[idx_a]]
    # The other tier of a woven row is always the slower one; the slowest belt has no partner, so no weaving there
    weave = cfg.allow_belt_weaving and cfg.allow_logistics and idx_a > 0
    spec_b = BELTS[tier_order[idx_a - 1 if idx_a > 0 else 0]]

    machines_json: list[dict[str, Any]] = []
    stage_machine_ids: dict[str, list[int]] = {}  # item_name -> list of machine IDs producing it
    stage_idx_by_item: dict[str, int] = {}

    q_mult = QUALITY_MULT[cfg.quality]
    b_mod = ""
    b_spd_per_mod = 0.0
    b_pwr_per_mod = 0.0

    m_id = 0
    for sp in dag.stages:
        mach = sp.machine
        stage_idx_by_item[sp.item_name] = sp.stage_index
        if sp.beacon_module and not b_mod:
            b_mod = sp.beacon_module
            s1, _, c1 = scaled_module_effects(b_mod, cfg.quality)
            b_spd_per_mod, b_pwr_per_mod = s1, c1

        mod_dict = {sp.machine_module: mach.module_slots} if (sp.machine_module and mach.module_slots > 0) else {}
        m_spd = m_pwr = 0.0
        if sp.machine_module and mach.module_slots > 0:
            s1, _, c1 = scaled_module_effects(sp.machine_module, cfg.quality)
            m_spd, m_pwr = s1 * mach.module_slots, c1 * mach.module_slots

        is_fluid = bool(sp.fluid_inputs_each or any(t == "fluid" for _, _, t in sp.recipe.results))
        fdir = _machine_dir_for_south_fluid(mach.name).value if is_fluid else Direction21.NORTH.value
        f_in = [{"dx": p[0], "dy": p[1], "dir": p[2]} for p in get_fluidbox_ports(mach.name, 0, 0, fdir, "input")] if is_fluid else []
        f_out = [{"dx": p[0], "dy": p[1], "dir": p[2]} for p in get_fluidbox_ports(mach.name, 0, 0, fdir, "output")] if is_fluid else []

        # Rule #26: In Factorio 2.1, stack-inserters wait until hand is full (16 items) before
        # dropping onto belts. Use stack-inserter for high-rate lines (>=10/s per machine where hand fills
        # in <1.5s and stacked throughput of 30-45/s is needed!), and bulk-inserter for lower-rate lines
        # (<10/s) so low-rate intermediates NEVER stall waiting for a full 16-item stack!
        out_rate_each = sp.required_per_sec / max(1, sp.machine_count)
        # Items per second one input inserter of a machine moves: the busiest solid ingredient (was the inserter count)
        made = next((amt for name, amt, kind in sp.recipe.results if name == sp.recipe.results[0][0]), 1.0) or 1.0
        # Productivity makes part of the products for free: the ingredients are fewer by that share (review 2026-12-19, point 11)
        in_rate_each = max((out_rate_each * amt / made / max(1e-9, sp.effective_productivity) for _, amt, kind in sp.recipe.ingredients if kind != "fluid"), default=0.0)

        def _smart_ins(tier_name: str, rate_each: float) -> str:
            if tier_name == "stack-inserter" and rate_each < 10.0:
                return "bulk-inserter"
            return tier_name

        in_tier = _smart_ins(sp.inserters_in[0][2] if sp.inserters_in else cfg.inserter_tier, in_rate_each)
        # Arms often drop on the same lane, and only a stack inserter puts more on it than single things: a yellow lane
        # held 7.5 circuits a second of 13.3
        crowded = sp.required_per_sec > BELTS[cfg.belt_tier].items_per_sec / 2 * 0.95
        out_tier = sp.inserter_out_name if crowded else _smart_ins(sp.inserter_out_name, out_rate_each)
        ids_for_stage: list[int] = []
        for _ in range(sp.machine_count):
            machines_json.append(
                {
                    "id": m_id,
                    "stage_idx": sp.stage_index,
                    "stage_required_ips": sp.required_per_sec,
                    "name": mach.name,
                    "recipe": sp.recipe.name,
                    "w": mach.width,
                    "h": mach.height,
                    "modules": mod_dict,
                    "base_speed": mach.crafting_speed * q_mult,
                    "energy_required": sp.recipe.energy_required,
                    "result_amount": sp.recipe.results[0][1],
                    "eff_prod": sp.effective_productivity,
                    "module_speed_bonus": m_spd,
                    "power_kw": mach.power_kw,
                    "module_power_bonus": m_pwr,
                    "is_fluid": is_fluid,
                    "fixed_dir": fdir,
                    "fluid_in_ports": f_in,
                    "fluid_out_ports": f_out,
                    "inserter_in_tier": in_tier,
                    "inserter_out_tier": out_tier,
                    "inserter_out_count": max(1, sp.inserter_out_count),
                    "ingredients": {name: amount for name, amount, _ in sp.recipe.ingredients},
                }
            )
            ids_for_stage.append(m_id)
            m_id += 1
        stage_machine_ids[sp.item_name] = ids_for_stage

    # Build hypergraph nets (raw inputs, intermediates, final output, byproducts)
    nets_map: dict[str, dict[str, Any]] = {}
    target_item = dag.stages[-1].item_name

    def _get_net(item_name: str, kind: str) -> dict[str, Any]:
        if item_name not in nets_map:
            nets_map[item_name] = {
                "id": len(nets_map),
                "item_name": item_name,
                "kind": kind,
                "rate_per_sec": 0.0,
                "is_raw_input": item_name in dag.raw_inputs_per_sec,
                "is_final_output": item_name == target_item,
                "is_byproduct": item_name in dag.byproducts_per_sec and item_name != target_item,
                "src_machines": [],
                "dst_machines": [],
                "dst_fluid_port_idx": {},
                "src_fluid_port_idx": {},
            }
        return nets_map[item_name]

    for sp in dag.stages:
        m_ids = stage_machine_ids[sp.item_name]
        # Results (primary + byproducts)
        for res_name, _, res_type in sp.recipe.results:
            net = _get_net(res_name, res_type)
            net["rate_per_sec"] = max(net["rate_per_sec"], sp.crafts_per_sec_each * made_per_craft(sp.recipe, res_name, sp.effective_productivity) * sp.exact_machines)
            for mid in m_ids:
                if mid not in net["src_machines"]:
                    net["src_machines"].append(mid)
                if res_type == "fluid":
                    net["src_fluid_port_idx"][str(mid)] = _opening(sp.recipe.name, "output", res_name)
        # Ingredients
        for ing_name, ing_amt, ing_type in sp.recipe.ingredients:
            net = _get_net(ing_name, ing_type)
            net["rate_per_sec"] += sp.crafts_per_sec_each * ing_amt * sp.exact_machines
            for mid in m_ids:
                if mid not in net["dst_machines"]:
                    net["dst_machines"].append(mid)
                if ing_type == "fluid":
                    net["dst_fluid_port_idx"][str(mid)] = _opening(sp.recipe.name, "input", ing_name)

    # Convert dict keys to int-keyed JSON-compatible dicts (serde_json accepts string keys for HashMap<usize, usize>!)
    nets_json = list(nets_map.values())

    return {
        "machines": machines_json,
        "nets": nets_json,
        "belt_name": spec_a.belt_name,
        "belt_ug_name": spec_a.underground_name,
        "belt_splitter_name": spec_a.splitter_name,
        "belt_ug_max_gap": spec_a.max_underground_gap if cfg.allow_logistics else 0,
        "belt_capacity": spec_a.items_per_sec,
        "belt_alt_name": spec_b.belt_name,
        "belt_alt_ug_name": spec_b.underground_name,
        "belt_alt_ug_max_gap": spec_b.max_underground_gap,
        "belt_alt_capacity": spec_b.items_per_sec,
        "inserter_tier": cfg.inserter_tier,
        "beacon_module": b_mod,
        "beacon_speed_per_mod": b_spd_per_mod,
        "beacon_power_per_mod": b_pwr_per_mod,
        "beacon_efficiency": BEACON_EFF[cfg.quality],
        "beacon_strategy": beacon_strategy.value,
        "pole_type": cfg.pole_type,
        "quality": cfg.quality.value,
        "allow_direct_insertion": cfg.allow_direct_insertion,
        "allow_belt_weaving": weave,
        "allow_long_inserters": cfg.allow_long_inserters,
        "inserter_speeds": {name: inserter_speed(name, cfg) for name in INSERTERS},
        "add_io_signposts": True,  # the checks find the entries by them; `exporter` leaves them out when they are not wanted
        "objective": objective,
        "score_weights": weights_for(objective),
        "target_rate": cfg.target_items_per_sec,
        "time_limit_ms": time_limit_ms,
        "workers": workers,
        "seed": seed,
    }


def _apply_flow_check(v: BlueprintVariant) -> None:
    """Independent check of the Rust router. Entries are found by their signposts, so it needs those enabled."""
    entries = {
        e.icon_name: [(e.x + 1, e.y)]
        for e in v.entities
        if e.role == "signpost" and e.y == 0 and e.icon_type == "item" and e.icon_name in v.raw_inputs_per_sec
    }
    if entries:
        share, v.flow_problems = check_flow(v.entities, entries, allow_side_entry=True)  # 2-lane merges rely on it
        v.items_per_sec *= share
    leaks = [*check_fluids(v.entities), *in_and_out(v.raw_inputs_per_sec, v.byproducts_per_sec, v.entities)]
    if leaks:
        v.flow_problems = [*v.flow_problems, *leaks]
        v.items_per_sec = 0.0


def run_rust_vlsi(
    cfg: StudioConfig,
    beacon_strategy: BeaconStrategy = BeaconStrategy.COMPACT,
    objective: str = "balanced",
    time_limit_ms: int = 2000,
    workers: int | None = None,
    seed: int = 42,
    path_prefix: str = "VLSI 2D",
    stop: Callable[[], bool] | None = None,
) -> tuple[list[BlueprintVariant], dict[str, Any]]:
    """Run the compiled Rust 2D VLSI Place & Route engine and return `(variants, stats)`.

    When `stop` says yes the engine is killed within a moment: no variants, and `stopped` in the stats.
    """
    if not vlsi_engine_available():
        return [], {"error": "Rust VLSI binary not found"}

    dag = solve_production_dag(cfg, beacon_strategy_override=beacon_strategy)
    # Cap flat 2D VLSI at <= 45 machines so A* routing stays blazing fast (<2ms/route)
    total_machines = sum(s.machine_count for s in dag.stages)
    if total_machines > 45:
        return [], {"skipped": f"Too many machines ({total_machines}) for flat VLSI"}

    spec_dict = _build_problem_spec(
        cfg=cfg,
        dag=dag,
        beacon_strategy=beacon_strategy,
        objective=objective,
        time_limit_ms=time_limit_ms,
        workers=workers or cfg.cpu_workers,
        seed=seed,
    )
    proc = run_stoppable([str(RUST_BIN)], time_limit_ms / 1000.0 + 6.0, stop, json.dumps(spec_dict))
    if proc is None:
        return [], {"stopped": True}
    if proc.returncode != 0 or not proc.stdout.strip():
        return [], {"error": proc.stderr.strip() or f"exit {proc.returncode}"}

    data = json.loads(proc.stdout)
    pl, rt, ms = data.get("total_placement_evals", 0), data.get("total_routing_evals", 0), data.get("elapsed_ms", 0)
    variants = [
        _solution_to_variant(sol, idx, cfg, dag, beacon_strategy, objective, seed, path_prefix, pl, rt, ms)
        for idx, sol in enumerate(data.get("solutions", []))
    ]

    return variants, {
        "placement_evals": data.get("total_placement_evals", 0),
        "routing_evals": data.get("total_routing_evals", 0),
        "elapsed_ms": data.get("elapsed_ms", 0),
    }


def _solution_to_variant(
    sol: dict[str, Any],
    idx: int,
    cfg: StudioConfig,
    dag: DagSolution,
    beacon_strategy: BeaconStrategy,
    objective: str,
    seed: int,
    path_prefix: str,
    pl_evals: int,
    rt_evals: int,
    elapsed_ms: int,
) -> BlueprintVariant:
    ents = [PlacedEntity.model_validate(e) for e in sol["entities"]]
    stage_reports: list[StageReport] = []
    for sp in dag.stages:
        stage_reports.append(
            StageReport(
                stage_index=sp.stage_index,
                item_name=sp.item_name,
                recipe_name=sp.recipe.name,
                machine_name=sp.machine.name,
                required_per_sec=round(sp.required_per_sec, 2),
                actual_per_sec=round(sol["actual_target_ips"] if sp.stage_index == len(dag.stages) else sp.required_per_sec, 2),
                exact_machines=sp.exact_machines,
                machine_count=sp.machine_count,
                parallel_rows=1,
                utilization_pct=round(min(100.0, (sp.exact_machines / max(1, sp.machine_count)) * 100.0), 1),
                effective_productivity=sp.effective_productivity,
                power_mw=round(sol["power_mw"] / max(1, len(dag.stages)), 2),
                beacons_avg=sol["beacons_avg"],
                max_belt_load_pct=sp.max_belt_load_pct,
                inserter_status=sp.inserter_status,
                inserter_out_count=sp.inserter_out_count,
                dual_lane_output=False,
                stage_width=sol["tile_width"],
                stage_height=sol["tile_height"],
            )
        )
    max_belt_pct = max((s.max_belt_load_pct for s in stage_reports), default=0.0)
    v = BlueprintVariant(
        variant_id=f"vlsi_{objective}_{idx}_{seed}",
        path_name=f"{path_prefix} #{idx + 1}",
        path_tagline=sol["note"],
        strategy_tag=f"{beacon_strategy.value}|vlsi_2d|{'sub' if 'sub' in cfg.pole_type else 'med'}|s4",
        entities=ents,
        tile_width=sol["tile_width"],
        tile_height=sol["tile_height"],
        occupied_tiles=sol["occupied_tiles"],
        items_per_sec=sol["actual_target_ips"],
        power_mw=sol["power_mw"],
        beacons_avg=sol["beacons_avg"],
        max_belt_load_pct=max_belt_pct,
        redundant_poles_pruned=0,
        stages=stage_reports,
        raw_inputs_per_sec=dag.raw_inputs_per_sec,
        stacks=stacks_in(cfg, dag.raw_inputs_per_sec),
        byproducts_per_sec=dag.byproducts_per_sec,
        belt_loads=dag.belt_loads,
        ai_diagnosis=[
            f"Rust 2D VLSI Place & Route: {pl_evals:,} 2D placements & {rt_evals:,} PathFinder A* routes in {elapsed_ms} ms.",
            f"Organic 2D layout: {sol['tile_width']}x{sol['tile_height']} (Area {sol['tile_width']*sol['tile_height']}), {sol['direct_insertions']} Direct Insertion(s), {sol.get('mixed_belts_count', 0)} Dual-Lane Mixed Belt(s), {sol['beacons_count']} active beacon(s), wirelength {sol['wirelength']}.",
        ],
        score=sol["score"],
    )
    _apply_flow_check(v)
    # Too few arms for what a machine takes in: the plan is out of reach, so say what they can really bring
    need = {sp.recipe.name: sum(r for _, r in sp.item_inputs_each) * min(1.0, sp.exact_machines / max(1, sp.machine_count)) for sp in dag.stages}
    arms = inserter_share(v.entities, need, {name: inserter_speed(name, cfg) for name in INSERTERS})
    if arms < 0.97:
        v.items_per_sec *= arms
        v.flow_problems = [*v.flow_problems, f"too few inserters: {round(arms * 100)}% of what the machines need"]
    score_variant(v, objective, cfg.target_items_per_sec)
    v.audit = audit_variant(v, cfg)
    return v


def stream_rust_vlsi(
    cfg: StudioConfig,
    beacon_strategy: BeaconStrategy,
    objective: str,
    stagnation_window_ms: int,
    min_improve_pct: float,
    max_time_ms: int,
    workers: int,
    seed: int,
    stop_check: Any,
    on_tick: Any,
    max_workers: int | None = None,
    register_cmd_sender: Any = None,
    seed_placement: dict[str, Any] | None = None,
) -> bool:
    """Run Rust 2D VLSI engine in continuous NDJSON streaming mode with live worker scaling & 50/50 warm-start!"""
    if not vlsi_engine_available():
        return False
    dag = solve_production_dag(cfg, beacon_strategy_override=beacon_strategy)
    total_machines = sum(s.machine_count for s in dag.stages)
    if total_machines > 18:
        return False

    import os as _os
    import threading as _th

    max_w = max_workers or (_os.cpu_count() or workers)
    spec_dict = _build_problem_spec(
        cfg=cfg,
        dag=dag,
        beacon_strategy=beacon_strategy,
        objective=objective,
        time_limit_ms=max_time_ms,
        workers=workers,
        seed=seed,
    )
    spec_dict["stream"] = True
    spec_dict["max_workers"] = max(workers, max_w)
    spec_dict["stagnation_window_ms"] = stagnation_window_ms
    spec_dict["min_improve_pct"] = min_improve_pct
    if seed_placement is not None:
        spec_dict["seed_placement"] = seed_placement

    proc = subprocess.Popen(
        [str(RUST_BIN)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
    )
    stdin_lock = _th.Lock()
    # What the engine says on stderr is read all the time (a full pipe of about 4 KB would stop it) and the last lines kept
    import collections as _col

    said: _col.deque[str] = _col.deque(maxlen=20)

    def _drain() -> None:
        assert proc.stderr is not None
        for err_line in proc.stderr:
            said.append(err_line.rstrip())

    _th.Thread(target=_drain, daemon=True, name="rust-stderr").start()

    def _send_cmd(payload: dict[str, Any]) -> None:
        with stdin_lock:
            if proc.poll() is None and proc.stdin is not None:
                try:
                    proc.stdin.write(json.dumps(payload) + "\n")
                    proc.stdin.flush()
                except Exception:
                    pass

    if register_cmd_sender is not None:
        register_cmd_sender(_send_cmd)

    finished = False
    try:
        assert proc.stdin is not None and proc.stdout is not None
        with stdin_lock:
            proc.stdin.write(json.dumps(spec_dict) + "\n")
            proc.stdin.flush()

        for raw_line in proc.stdout:
            if stop_check():
                _send_cmd({"cmd": "stop"})
                proc.terminate()
                break
            line = raw_line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except Exception:
                continue
            variants: list[BlueprintVariant] | None = None
            if msg.get("solutions"):
                pl_e = int(msg.get("placement_evals", 0))
                rt_e = int(msg.get("routing_evals", 0))
                el_ms = int(msg.get("elapsed_ms", 0))
                variants = [
                    _solution_to_variant(
                        sol, idx, cfg, dag, beacon_strategy, objective, seed, "VLSI 2D", pl_e, rt_e, el_ms
                    )
                    for idx, sol in enumerate(msg["solutions"])
                ]
                variants.sort(key=lambda v: v.score)  # layouts that failed the flow check go last
            on_tick(msg, variants)
            if msg.get("type") == "done":
                finished = True
                break
    finally:
        if register_cmd_sender is not None:
            register_cmd_sender(None)
        with stdin_lock:
            if proc.stdin is not None:
                try:
                    proc.stdin.close()
                except Exception:
                    pass
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2.0)
            except Exception:
                proc.kill()
    if not finished and not stop_check() and proc.returncode not in (0, None):
        # It ended on its own without its last message: say why, instead of a search that only seems to find nothing
        import sys as _sys

        print(f"Rust engine ended with {proc.returncode}: " + " | ".join(said), file=_sys.stderr)
    return True
