"""The old engine of rows: one row for every stage. It helps when nothing else finds a layout, and the benchmark uses it."""

from __future__ import annotations

import random
import time
from typing import Any, Literal

from bp_studio.catalog import stacks_in
from bp_studio.auditor import audit_variant
from bp_studio.flow import check_flow, check_fluids, in_and_out
from bp_studio.layout import StageLayout, pack_stages_into_factory, synthesize_direct_insertion_pair, synthesize_stage_row, validate_factory_physical
from bp_studio.models import BeaconStrategy, BlueprintVariant, StageReport, StudioConfig
from bp_studio.planner import solve_production_dag
from bp_studio.scoring import effective_rate, score_variant
from bp_studio.search_state import _diagnose_variant


def _build_variant_from_params(*args: Any, **kwargs: Any) -> tuple[BlueprintVariant | None, int]:
    """Build a variant, then re-size stages whose machines are reached by fewer beacons than planned.

    Machine counts are planned from an assumed beacon count. When the layout cannot fit those beacons the stage
    would fall several-fold short, so re-plan it with the beacons that actually reach it.
    """
    reached: dict[str, float] = {}
    v, evals = _build_variant_once(*args, **kwargs)
    for attempt in range(3):
        if v is None:
            break
        short = [s for s in v.stages if s.actual_per_sec < s.required_per_sec * 0.97]
        if not short:
            break
        for s in short:
            # Coverage varies between machines, so be a bit more careful on every retry
            reached[s.recipe_name] = min(s.beacons_avg, reached.get(s.recipe_name, 99.0)) * 0.85**attempt
        resized, n = _build_variant_once(*args, **kwargs, reached_beacons=reached)
        evals += n
        if resized is None:
            break
        v = resized
    return v, evals


def _build_variant_once(
    cfg: StudioConfig,
    beacon_strategy: BeaconStrategy,
    pack_mode: Literal["vertical_spine", "two_col_square", "compact_strip"],
    use_substation: bool,
    beacon_stride: int,
    beacon_offset: int,
    machine_gap: int,
    path_name: str,
    path_tagline: str,
    variant_id: str,
    use_cpsat: bool = True,
    stage_row_overrides: dict[str, int] | None = None,
    stage_beacon_overrides: dict[str, BeaconStrategy] | None = None,
    stage_order: list[str] | None = None,
    raw_order: list[str] | None = None,
    west_pitch: int = 2,
    east_pitch: int = 3,
    objective: str = "balanced",
    run_audit: bool = True,
    stage_cache: dict[tuple[Any, ...], StageLayout | None] | None = None,
    reached_beacons: dict[str, float] | None = None,
) -> tuple[BlueprintVariant | None, int]:
    """Synthesize a complete factory variant (1..N stages) and return `(variant, eval_count)`."""
    dag = solve_production_dag(
        cfg,
        beacon_strategy_override=beacon_strategy,
        stage_row_overrides=stage_row_overrides,
        stage_beacon_overrides=stage_beacon_overrides,
        reached_beacons=reached_beacons,
    )
    ordered_stages = list(dag.stages)
    if stage_order and len(stage_order) == len(ordered_stages):
        by_rec = {sp.recipe.name: sp for sp in ordered_stages}
        if all(r in by_rec for r in stage_order):
            ordered_stages = [by_rec[r] for r in stage_order]
            for idx_s, sp_s in enumerate(ordered_stages, start=1):
                sp_s.stage_index = idx_s
    evals = 0
    stage_layouts: list[StageLayout] = []
    stage_reports: list[StageReport] = []
    stage_ratios: list[float] = []  # produced / required, unrounded

    inter_items = {sp.item_name for sp in ordered_stages[:-1]} if len(ordered_stages) > 1 else None
    inter_key = tuple(sorted(inter_items)) if inter_items else ()

    i_st = 0
    while i_st < len(ordered_stages):
        sp = ordered_stages[i_st]
        if sp.beacon_strategy_effective == BeaconStrategy.NONE:
            bm: Literal["none", "single_row", "sandwich"] = "none"
        elif sp.beacon_strategy_effective == BeaconStrategy.SANDWICH:
            bm = "sandwich"
        else:
            bm = "single_row"

        # Try side-by-side Direct Insertion pairing `[sp_a] ==>> [sp_b]` (e.g. Copper Cable -> Green Circuit)!
        if cfg.allow_direct_insertion and i_st + 1 < len(ordered_stages):
            sp_b = ordered_stages[i_st + 1]
            a_other_cons = any(
                sp.item_name in {n for n, _ in later.item_inputs_each}
                for later in ordered_stages[i_st + 2 :]
            )
            di_res = synthesize_direct_insertion_pair(
                sp_a=sp,
                sp_b=sp_b,
                config=cfg,
                beacon_mode=bm,
                beacon_stride=beacon_stride,
                beacon_offset=beacon_offset,
                a_has_other_consumers=a_other_cons,
                intermediate_items=inter_items,
            )
            if di_res is not None:
                evals += 1
                pair_sl, ips_a, ips_b = di_res
                stage_layouts.append(pair_sl)
                for sp_x, ips_x in ((sp, ips_a), (sp_b, ips_b)):
                    stage_ratios.append(ips_x / max(1e-6, sp_x.required_per_sec))
                    util_x = round(min(100.0, (sp_x.required_per_sec / max(1e-6, ips_x)) * 100.0), 1)
                    stage_reports.append(
                        StageReport(
                            stage_index=sp_x.stage_index,
                            item_name=sp_x.item_name,
                            recipe_name=sp_x.recipe.name,
                            machine_name=sp_x.machine.name,
                            required_per_sec=round(sp_x.required_per_sec, 2),
                            actual_per_sec=round(ips_x, 2),
                            exact_machines=sp_x.exact_machines,
                            machine_count=sp_x.machine_count,
                            parallel_rows=1,
                            utilization_pct=util_x,
                            effective_productivity=sp_x.effective_productivity,
                            power_mw=round(pair_sl.power_mw / 2.0, 2),
                            beacons_avg=pair_sl.beacons_avg,
                            max_belt_load_pct=sp_x.max_belt_load_pct,
                            inserter_status=sp_x.inserter_status,
                            inserter_out_count=sp_x.inserter_out_count,
                            dual_lane_output=False,
                            stage_width=pair_sl.width,
                            stage_height=pair_sl.height,
                        )
                    )
                i_st += 2
                continue

        cache_k = (
            sp.recipe.name,
            round(sp.required_per_sec, 3),
            sp.parallel_rows,
            sp.machine_count,
            sp.beacons_per_machine_est,
            bm,
            beacon_stride,
            beacon_offset,
            use_substation,
            machine_gap,
            inter_key,
        )
        if stage_cache is not None and cache_k in stage_cache:
            chosen = stage_cache[cache_k]
            evals += 1
        else:
            # Try primary params, then clean fallback so valid stage is always found
            trials = [
                (bm, beacon_stride, beacon_offset, use_substation, machine_gap),
                (bm, 3, 0, False, 0),
                ("none", 3, 0, False, 0),
            ]
            chosen = None
            for t_bm, t_st, t_off, t_sub, t_gap in trials:
                evals += 1
                sl = synthesize_stage_row(
                    sp=sp,
                    config=cfg,
                    beacon_mode=t_bm,
                    beacon_stride=t_st,
                    beacon_offset=t_off,
                    use_substation=t_sub,
                    machine_gap=t_gap,
                    use_cpsat=use_cpsat,
                    intermediate_items=inter_items,
                )
                if sl is not None:
                    chosen = sl
                    break
            if stage_cache is not None:
                stage_cache[cache_k] = chosen
        if chosen is None:
            return None, evals

        stage_layouts.append(chosen)
        stage_ratios.append(chosen.actual_per_sec / max(1e-6, sp.required_per_sec))
        util_pct = round(min(100.0, (sp.required_per_sec / max(1e-6, chosen.actual_per_sec)) * 100.0), 1)
        stage_reports.append(
            StageReport(
                stage_index=sp.stage_index,
                item_name=sp.item_name,
                recipe_name=sp.recipe.name,
                machine_name=sp.machine.name,
                required_per_sec=round(sp.required_per_sec, 2),
                actual_per_sec=round(chosen.actual_per_sec, 2),
                exact_machines=sp.exact_machines,
                machine_count=sp.machine_count,
                parallel_rows=sp.parallel_rows,
                utilization_pct=util_pct,
                effective_productivity=sp.effective_productivity,
                power_mw=chosen.power_mw,
                beacons_avg=chosen.beacons_avg,
                max_belt_load_pct=sp.max_belt_load_pct,
                inserter_status=sp.inserter_status,
                inserter_out_count=sp.inserter_out_count,
                dual_lane_output=sp.dual_lane_output,
                stage_width=chosen.width,
                stage_height=chosen.height,
            )
        )
        i_st += 1

    target_item = ordered_stages[-1].item_name
    raw_entries: dict[str, list[tuple[int, int]]] = {}
    ents, tw, th, pruned = pack_stages_into_factory(
        stage_layouts=stage_layouts,
        raw_inputs=dag.raw_inputs_per_sec,
        byproducts=dag.byproducts_per_sec,
        target_item=target_item,
        config=cfg,
        pack_mode=pack_mode,
        west_pitch=west_pitch,
        east_pitch=east_pitch,
        raw_order=raw_order,
        prune_factory_poles=run_audit,
        raw_entries=raw_entries,
    )
    phys_ok, _ = validate_factory_physical(ents)
    if not phys_ok:
        return None, evals

    occ = sum(e.width * e.height for e in ents)
    total_mw = round(sum(s.power_mw for s in stage_layouts), 2)
    avg_beac = round(sum(s.beacons_avg for s in stage_layouts) / max(1, len(stage_layouts)), 2)
    max_belt_pct = max((s.max_belt_load_pct for s in stage_reports), default=0.0)
    fed_share, flow_problems = check_flow(ents, raw_entries)
    leaks = [*check_fluids(ents), *in_and_out(dag.raw_inputs_per_sec, dag.byproducts_per_sec, ents)]
    if leaks:
        fed_share, flow_problems = 0.0, [*flow_problems, *leaks]
    final_ips = effective_rate(stage_layouts[-1].actual_per_sec, cfg.target_items_per_sec, stage_ratios) * fed_share

    variant = BlueprintVariant(
        variant_id=variant_id,
        path_name=path_name,
        path_tagline=path_tagline,
        strategy_tag=f"{beacon_strategy.value}|{pack_mode}|{'sub' if use_substation else 'med'}|s{beacon_stride}",
        entities=ents,
        tile_width=tw,
        tile_height=th,
        occupied_tiles=occ,
        items_per_sec=final_ips,
        power_mw=total_mw,
        beacons_avg=avg_beac,
        max_belt_load_pct=max_belt_pct,
        redundant_poles_pruned=pruned,
        stages=stage_reports,
        raw_inputs_per_sec=dag.raw_inputs_per_sec,
        stacks=stacks_in(cfg, dag.raw_inputs_per_sec),
        byproducts_per_sec=dag.byproducts_per_sec,
        belt_loads=dag.belt_loads,
        flow_problems=flow_problems,
    )
    score_variant(variant, objective, cfg.target_items_per_sec)
    if run_audit:
        variant.audit = audit_variant(variant, cfg)
        variant.ai_diagnosis = _diagnose_variant(variant)
    return variant, evals


def _worker_explore_path(
    cfg_dict: dict[str, Any],
    beacon_strat_val: str,
    pack_mode: Literal["vertical_spine", "two_col_square", "compact_strip"],
    use_substation: bool,
    path_name: str,
    path_tagline: str,
    duration_sec: float,
    seed: int,
    round_number: int = 1,
    objective: str = "balanced",
    seed_genome: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Continuous Multi-Start Simulated Annealing worker:
    - Carries `seed_genome` across epochs so progress is NEVER lost!
    - Mutates per-stage parallel rows (1..4), per-stage beacon strategies, pack mode, pole type, stride/offset/gap,
      and rate scaling (in `maximize_output` mode).
    - Automatically triggers a multi-start perturbation after 10 stagnant steps so CPU cores keep discovering
      genuinely better layouts throughout the entire time budget!
    """
    cfg = StudioConfig.model_validate(cfg_dict)
    b_strat = BeaconStrategy(beacon_strat_val)
    rng = random.Random(seed)
    deadline = time.perf_counter() + max(0.15, duration_sec)

    base_dag = solve_production_dag(cfg, beacon_strategy_override=b_strat)
    stage_recipes = [s.recipe.name for s in base_dag.stages]
    raw_names = sorted(base_dag.raw_inputs_per_sec.keys())
    splittable = [s.recipe.name for s in base_dag.stages if s.machine_count >= 2]
    # Direct dependency map for legal topological stage-order swaps (inspired by elswindle/factorio_annealer!)
    prod_by_item = {s.item_name: s.recipe.name for s in base_dag.stages}
    stage_deps: dict[str, set[str]] = {
        s.recipe.name: {prod_by_item[n] for n, _, _ in s.recipe.ingredients if n in prod_by_item and prod_by_item[n] != s.recipe.name}
        for s in base_dag.stages
    }

    def _topo_swap(order: list[str]) -> list[str]:
        if len(order) < 3:
            return order
        out = list(order)
        # Swap two adjacent upstream stages (keeping final target stage at the bottom) if independent
        idxs = list(range(len(out) - 2))
        rng.shuffle(idxs)
        for k in idxs:
            a, b = out[k], out[k + 1]
            if a not in stage_deps.get(b, set()):
                out[k], out[k + 1] = b, a
                return out
        return out

    # Initialize SA state from `seed_genome` if resuming from previous epoch!
    g0 = seed_genome or {}
    cur_stride = int(g0.get("stride", 4))
    cur_offset = int(g0.get("offset", 0))
    cur_gap = int(g0.get("gap", 0))
    cur_sub = bool(g0.get("sub", use_substation))
    cur_pack: Literal["vertical_spine", "two_col_square", "compact_strip"] = g0.get("pack", pack_mode)
    cur_rows: dict[str, int] = dict(g0.get("rows", {}))
    cur_beac: dict[str, BeaconStrategy] = {k: BeaconStrategy(v) for k, v in g0.get("beac", {}).items()}
    cur_order: list[str] = list(g0.get("order", stage_recipes))
    if len(cur_order) != len(stage_recipes):
        cur_order = list(stage_recipes)
    cur_raw_order: list[str] = list(g0.get("raw_order", raw_names))
    if set(cur_raw_order) != set(raw_names):
        cur_raw_order = list(raw_names)
    cur_wp = int(g0.get("wp", 2))
    cur_ep = int(g0.get("ep", 3))
    cur_rate_mult = float(g0.get("rate_mult", 1.0))

    best_v: BlueprintVariant | None = None
    best_genome: dict[str, Any] | None = seed_genome
    stage_cache: dict[tuple[Any, ...], StageLayout | None] = {}
    cur_score = 1e18
    total_evals = 0
    step = 0
    stagnant = 0

    while True:
        step += 1
        cand_stride, cand_offset, cand_gap, cand_sub, cand_pack = cur_stride, cur_offset, cur_gap, cur_sub, cur_pack
        cand_rows = dict(cur_rows)
        cand_beac = dict(cur_beac)
        cand_order = list(cur_order)
        cand_raw_order = list(cur_raw_order)
        cand_wp, cand_ep = cur_wp, cur_ep
        cand_rate_mult = cur_rate_mult

        if step == 1 and seed_genome is None and round_number >= 2 and splittable and objective in ("optimize_space", "optimize_space_long", "deep_structural"):
            widest_rec = max(base_dag.stages, key=lambda s: s.machines_per_row * s.machine.width).recipe.name
            cand_rows[widest_rec] = 2
        elif step > 1 or seed_genome is not None:
            # Multi-start escape if stuck in local minimum for 10 steps!
            if stagnant >= 10:
                stagnant = 0
                cand_rows = {r: rng.choice([1, 2, 3]) for r in splittable if rng.random() < 0.55}
                cand_beac = {r: rng.choice([BeaconStrategy.NONE, BeaconStrategy.COMPACT, BeaconStrategy.SANDWICH]) for r in stage_recipes if rng.random() < 0.5}
                for _ in range(3):
                    cand_order = _topo_swap(cand_order)
                if len(cand_raw_order) >= 2:
                    rng.shuffle(cand_raw_order)
                cand_wp = rng.choice([2, 3])
                cand_ep = rng.choice([2, 3])
                cand_stride = rng.choice([3, 4, 5, 6, 8])
                cand_offset = rng.randint(0, cand_stride - 1)
                cand_gap = rng.choice([0, 1])
                cand_sub = rng.choice([True, False])
                if objective == "deep_structural":
                    cand_pack = rng.choice(["vertical_spine", "two_col_square", "compact_strip"])
            else:
                # Apply 1..2 targeted structural + belt-routing mutations based on objective
                n_muts = 2 if objective == "deep_structural" else 1
                for _ in range(n_muts):
                    mv = rng.random()
                    if objective == "max_output_beacons" and mv < 0.60:
                        cand_rate_mult = 1.0
                        cand_stride = rng.choice([3, 4])
                        cand_offset = rng.randint(0, cand_stride - 1)
                        if stage_recipes:
                            cand_beac[rng.choice(stage_recipes)] = rng.choice([BeaconStrategy.SANDWICH, BeaconStrategy.COMPACT])
                    elif objective in ("max_output_scale", "maximize_output") and mv < 0.50:
                        cand_rate_mult = rng.choice([1.25, 1.5, 2.0, 2.5])
                        if stage_recipes:
                            cand_beac[rng.choice(stage_recipes)] = rng.choice([BeaconStrategy.SANDWICH, BeaconStrategy.COMPACT])
                    elif objective == "minimize_power" and mv < 0.50 and stage_recipes:
                        cand_beac[rng.choice(stage_recipes)] = BeaconStrategy.NONE
                        cand_sub = rng.choice([True, False])
                    elif len(cand_raw_order) >= 2 and mv < 0.22:
                        # Mutate West Bus column ordering & bus pitch to test thousands of belt paths!
                        a_i, b_i = rng.sample(range(len(cand_raw_order)), 2)
                        cand_raw_order[a_i], cand_raw_order[b_i] = cand_raw_order[b_i], cand_raw_order[a_i]
                        cand_wp = rng.choice([2, 3])
                        cand_ep = rng.choice([2, 3])
                    elif len(cand_order) >= 3 and mv < 0.42:
                        cand_order = _topo_swap(cand_order)
                    elif splittable and mv < 0.65:
                        cand_rows[rng.choice(splittable)] = rng.choice([1, 2, 3, 4])
                    elif stage_recipes and mv < 0.82:
                        cand_beac[rng.choice(stage_recipes)] = rng.choice([BeaconStrategy.NONE, BeaconStrategy.COMPACT, BeaconStrategy.SANDWICH])
                    else:
                        cand_stride = rng.choice([3, 4, 5, 6, 8])
                        cand_offset = rng.randint(0, cand_stride - 1)
                        cand_gap = rng.choice([0, 1])
                        cand_sub = rng.choice([True, False])
                        if objective in ("optimize_space", "optimize_space_long", "deep_structural"):
                            cand_pack = rng.choice(["compact_strip", "two_col_square", "vertical_spine"])

        eff_cfg = cfg if abs(cand_rate_mult - 1.0) < 1e-6 else cfg.model_copy(
            update={"target_items_per_sec": min(240.0, round(cfg.target_items_per_sec * cand_rate_mult, 2))}
        )
        v, ev = _build_variant_from_params(
            cfg=eff_cfg,
            beacon_strategy=b_strat,
            pack_mode=cand_pack,
            use_substation=cand_sub,
            beacon_stride=cand_stride,
            beacon_offset=cand_offset,
            machine_gap=cand_gap,
            path_name=path_name,
            path_tagline=path_tagline,
            variant_id=f"{beacon_strat_val}_{cand_pack[:4]}_r{round_number}_{seed}_{step}",
            use_cpsat=(step <= 2 or step % 8 == 0),
            stage_row_overrides=cand_rows or None,
            stage_beacon_overrides=cand_beac or None,
            stage_order=cand_order,
            raw_order=cand_raw_order,
            west_pitch=cand_wp,
            east_pitch=cand_ep,
            objective=objective,
            run_audit=False,
            stage_cache=stage_cache,
        )
        total_evals += ev
        if v is not None:
            temp = max(0.03, 0.25 * (0.94 ** step))
            if v.score < cur_score or rng.random() < temp:
                cur_score = v.score
                cur_stride, cur_offset, cur_gap, cur_sub, cur_pack = cand_stride, cand_offset, cand_gap, cand_sub, cand_pack
                cur_rows, cur_beac, cur_order, cur_raw_order = cand_rows, cand_beac, cand_order, cand_raw_order
                cur_wp, cur_ep, cur_rate_mult = cand_wp, cand_ep, cand_rate_mult
            if best_v is None or v.score < best_v.score:
                best_v = v
                stagnant = 0
                best_genome = {
                    "stride": cand_stride, "offset": cand_offset, "gap": cand_gap, "sub": cand_sub,
                    "pack": cand_pack, "rows": cand_rows,
                    "beac": {k: bv.value for k, bv in cand_beac.items()},
                    "order": cand_order, "raw_order": cand_raw_order,
                    "wp": cand_wp, "ep": cand_ep,
                    "rate_mult": cand_rate_mult,
                }
            else:
                stagnant += 1
        else:
            stagnant += 1

        if time.perf_counter() >= deadline:
            break

    if best_v is not None:
        from bp_studio.layout import prune_redundant_poles
        from bp_studio.models import TileMode
        pruned_ents, extra_p = prune_redundant_poles(best_v.entities, best_v.tile_width, best_v.tile_height, TileMode.NONE)
        best_v.entities = pruned_ents
        best_v.redundant_poles_pruned += extra_p
        best_v.tile_width = max((e.x2 for e in pruned_ents), default=best_v.tile_width)
        best_v.tile_height = max((e.y2 for e in pruned_ents), default=best_v.tile_height)
        best_v.occupied_tiles = sum(e.width * e.height for e in pruned_ents)
        # Pruning poles can shrink the bounding box, so score the final layout.
        assert best_v.score_breakdown is not None
        score_variant(best_v, objective, best_v.score_breakdown.target_per_sec)
        best_v.audit = audit_variant(best_v, cfg)
        best_v.ai_diagnosis = _diagnose_variant(best_v)

    return {
        "evals": total_evals,
        "best": best_v.model_dump() if best_v is not None else None,
        "genome": best_genome,
    }
