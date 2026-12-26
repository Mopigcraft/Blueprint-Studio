"""English 18-rule factory optimization auditor returning passed checks + Top-5 actionable improvements.

Every message also carries a `Say` (a code with its numbers and names): the page turns it into the reader's language."""

from __future__ import annotations

import math
from bp_studio.catalog import BELTS, BURNERS, MACHINES, SILO, get_recipe, made_per_craft, silo_rate
from bp_studio.egg_farm import is_egg_farm
from bp_studio.layout import validate_fluid_isolation
from bp_studio.models import AuditFinding, AuditReport, BlueprintVariant, ModulePreset, Say, StageReport, StudioConfig
from bp_studio.simulator import machine_effects


# What the player has to do so that the factory keeps running. No fault of the layout, so it costs no points
TO_DO = {"take_away", "launch"}


def _spare_machines(variant: BlueprintVariant, config: StudioConfig) -> list[tuple[StageReport, float, int]]:
    """Stages under 60% busy that could do with fewer machines: (stage, how busy, machines too many).

    Counted with the modules and beacons the machines of the layout really have: the plan counts beacons that may not fit,
    and then told to take away a machine of a factory that needs every one.
    """
    if any(is_egg_farm(s.recipe_name) for s in variant.stages):  # its machines are counted so that no egg ever waits
        return []
    effects = list(zip((e for e in variant.entities if e.recipe), machine_effects(variant)))
    found = []
    for s in variant.stages:
        mine = [(speed, prod) for e, (speed, prod) in effects if e.recipe == s.recipe_name and e.name == s.machine_name]
        count, busy = s.machine_count, s.utilization_pct / 100.0
        if mine:
            recipe = get_recipe(s.recipe_name)
            each = [speed / recipe.energy_required * made_per_craft(recipe, recipe.results[0][0], 1.0 + prod) for speed, prod in mine]
            if s.machine_name == SILO:  # its launches take time, however fast it crafts
                each = [silo_rate(e, config.quality) for e in each]
            can = sum(each)
            count, busy = len(mine), min(1.0, s.required_per_sec / max(1e-9, can))
        spare = count - math.ceil(count * busy - 1e-9)
        if count >= 2 and busy < 0.6 and spare >= 1:
            found.append((s, busy, spare))
    return found


def audit_variant(variant: BlueprintVariant, config: StudioConfig) -> AuditReport:
    passed: list[str] = []
    passed_say: list[Say | None] = []
    findings: list[AuditFinding] = []

    def ok(text: str, code: str, **args: object) -> None:
        passed.append(text)
        passed_say.append(Say(code=code, args=dict(args)))

    def find(severity: str, rule: str, message: str, gain: str, code: str, **args: object) -> None:
        findings.append(AuditFinding(severity=severity, rule=rule, message=message, gain=gain, say=Say(code=code, args=dict(args))))  # type: ignore[arg-type]

    fill_pct = variant.packing_density * 100.0
    poles = [e for e in variant.entities if e.role == "pole"]
    beacons = [e for e in variant.entities if e.role == "beacon"]
    signposts = [e for e in variant.entities if e.role == "signpost"]
    primaries = [e for e in variant.entities if e.role in ("primary", "sub_craft")]

    # 0. Every ingredient must physically reach its machines
    for problem in variant.flow_problems[:3]:
        find("critical", "Item Flow", f"This blueprint will not work: {problem}.", "broken", "flow_bad", problem=problem)
    if not variant.flow_problems:
        ok("Item Flow: every ingredient has a path to every machine.", "flow_ok")

    # 1. Belt & Lane Throughput
    overloaded_belts = [b for b in variant.belt_loads if b.overloaded]
    if overloaded_belts or variant.max_belt_load_pct > 100.5:
        find(
            "critical", "Belt Throughput",
            f"Peak belt utilization reaches {variant.max_belt_load_pct:.0f}% — upgrade belt tier or split into parallel rows.",
            "+full throughput", "belt_over", pct=round(variant.max_belt_load_pct),
        )
    else:
        ok(
            f"Belt Throughput: Peak load {variant.max_belt_load_pct:.0f}% <= 100% ({BELTS[config.belt_tier].display_name}).",
            "belt_ok", pct=round(variant.max_belt_load_pct), belt=config.belt_tier,
        )

    # 2. Inserter Throughput & Dual-Lane Output Balancing
    slow_stages = [s for s in variant.stages if s.inserter_status != "OK"]
    if slow_stages:
        st0 = slow_stages[0]
        if config.inserter_tier == "stack-inserter":
            msg = (
                f"High output on '{st0.recipe_name}' ({st0.inserter_out_count}x Stack Inserter/machine) — "
                f"consider higher Quality tier or splitting into more parallel rows."
            )
            find("critical", "Inserter Capacity", msg, "+no stalls", "inserter_stack", recipe=st0.recipe_name, count=st0.inserter_out_count)
        else:
            msg = (
                f"Inserter bottleneck on '{st0.recipe_name}' — upgrade to Stack Inserters or add parallel inserters."
            )
            find("critical", "Inserter Capacity", msg, "+no stalls", "inserter_slow", recipe=st0.recipe_name)
    else:
        dual_cnt = sum(1 for s in variant.stages if s.dual_lane_output)
        extra = f" ({dual_cnt} stage(s) use 2-lane side-loading)" if dual_cnt else ""
        ok(f"Inserter Capacity: All machine inputs & outputs meet flow rates{extra}.", "inserter_ok", dual=dual_cnt)

    # 3. Balance (90-120%) & Machine Utilization (>=60%)
    if under := _spare_machines(variant, config):
        st, busy, spare = under[0]
        find(
            "warning", "Machine Utilization (>=60%)",
            f"Stage '{st.recipe_name}' runs at {busy * 100:.0f}% ({st.machine_count}x {st.machine_name}) — consider raising target rate or reducing machines.",
            f"-{spare} machines", "util_low",
            recipe=st.recipe_name, pct=round(busy * 100), count=st.machine_count, machine=st.machine_name, spare=spare,
        )
    else:
        ok("Machine Utilization: All multi-machine stages operate at >= 60% load.", "util_ok")

    # 4. Module Slots
    empty_slots = sum(
        max(0, MACHINES[m.name].module_slots - sum(m.modules.values()))
        for m in primaries
        if m.name in MACHINES
    )
    burning = any(m.name in BURNERS for m in primaries)  # furnaces on coal take no modules and no beacons
    if burning:
        pass
    elif empty_slots > 0 and config.module_preset != ModulePreset.NONE:
        find(
            "warning", "Module Coverage", f"{empty_slots} empty module slots detected across crafting machines.",
            "+prod / -power", "slots_empty", n=empty_slots,
        )
    elif config.module_preset == ModulePreset.NONE and primaries:
        find(
            "tip", "Module Preset",
            "Running unmoduled — switching to Max Productivity or Eco Low Power saves resources or power.",
            "-33% inputs / -80% MW", "no_modules",
        )
    else:
        ok(f"Module Preset: Zero empty slots ({config.module_preset.value}).", "slots_ok", preset=config.module_preset.value)

    # 5. Space Age Machine Upgrade Tip
    if config.machines.electronics != "electromagnetic-plant" and any(
        "electromagnetics" in get_recipe(s.recipe_name).categories for s in variant.stages
    ):
        find(
            "tip", "Space Age Machine",
            "Switching Electronics to Electromagnetic Plant adds +50% innate productivity and 5 module slots.",
            "-33% raw materials", "em_plant",
        )

    # 6. Packing Density (>=35%)
    if fill_pct < 35.0:
        find(
            "warning", "Space Fill (>=35%)",
            f"Bounding box fill is {fill_pct:.1f}% — a search aimed at less space can pack it tighter.",
            "-area", "fill_low", pct=round(fill_pct, 1),
        )
    else:
        ok(
            f"Space Fill: {fill_pct:.1f}% occupied tiles ({variant.tile_width}x{variant.tile_height}, Area {variant.area}).",
            "fill_ok", pct=round(fill_pct, 1), w=variant.tile_width, h=variant.tile_height, area=variant.area,
        )

    # 7. Power & Substations & Redundant Poles
    ok(
        f"Electric Power: ~{variant.power_mw:.2f} MW total | {len(poles)} poles ({variant.redundant_poles_pruned} redundant pruned).",
        "power", mw=round(variant.power_mw, 2), poles=len(poles), pruned=variant.redundant_poles_pruned,
    )

    # 8. Display panels at the inputs and outputs
    if config.add_io_signposts and len(signposts) > 0:
        ok(f"I/O Signposts: {len(signposts)} display panels name the inputs and outputs with their rates.", "signposts_ok", n=len(signposts))
    elif not config.add_io_signposts:
        find(
            "tip", "I/O Signposts",
            "Enable display panels to name every input, output, and byproduct with its rate.",
            "+readability", "signposts_tip",
        )

    # 9. Beacons Utility & Optimization Check (Rule #1: Zero Useless Beacons!)
    useless_beacons = [
        b for b in beacons
        if not any(
            (b.x - 3) < m.x2 and (b.x + 6) > m.x and (b.y - 3) < m.y2 and (b.y + 6) > m.y
            for m in primaries
        )
    ]
    if useless_beacons:
        find(
            "critical", "Beacon Reach",
            f"{len(useless_beacons)} beacon(s) boost 0 machines — remove to save 480 kW/beacon & space.",
            "-power / -area", "beacon_useless", n=len(useless_beacons),
        )
    elif beacons:
        ok(f"Beacon Reach: All {len(beacons)} beacon(s) actively boost >= 1 crafting machine.", "beacon_ok", n=len(beacons))
    elif len(primaries) >= 3 and not burning and not is_egg_farm(config.target_recipe) and config.module_preset == ModulePreset.MAX_PROD_SPEED_BEACONS:
        find(
            "tip", "Beacon Optimization",
            f"Unbeaconed path uses {len(primaries)} machines — choosing a Compact Beaconed path cuts machine count.",
            "-machines / -area", "beacon_tip", n=len(primaries),
        )

    # 10. Fluid Isolation & 2.1 Pipe Extent (320x320) Check (Rules #19 & #20)
    pipes = [e for e in variant.entities if e.role == "pipe"]
    if pipes:
        fluid_ok, fluid_err = validate_fluid_isolation(variant.entities)
        if not fluid_ok:
            find("critical", "Fluid Isolation", fluid_err, "fix fluid mix", "fluid_mix", problem=fluid_err)
        else:
            p_span_x = max(p.x for p in pipes) - min(p.x for p in pipes) + 1
            p_span_y = max(p.y for p in pipes) - min(p.y for p in pipes) + 1
            if p_span_x > 320 or p_span_y > 320:
                find(
                    "warning", "Pipe Extent (320x320)",
                    f"Pipe network spans {p_span_x}x{p_span_y} (> 320x320 Factorio 2.1 limit) — add pumps.",
                    "+full fluid flow", "pipe_extent", x=p_span_x, y=p_span_y,
                )
            else:
                ok(f"Fluid Isolation & 2.1 Extent: Zero fluid mixing, pipe span {p_span_x}x{p_span_y} <= 320x320.", "fluid_ok", x=p_span_x, y=p_span_y)

    # 11. Byproduct Routing Check (Rule #21)
    if variant.byproducts_per_sec:
        byp_list = ", ".join(f"{k} ({v:.1f}/s)" for k, v in variant.byproducts_per_sec.items())
        ok(f"Byproducts: {byp_list} leave through marked outputs.", "byproducts", items={k: round(v, 1) for k, v in variant.byproducts_per_sec.items()})

        names = list(variant.byproducts_per_sec)
        find(
            "tip", "Byproducts", f"Take away {', '.join(names)} too: when that exit is full, the whole factory stops.",
            "keep it running", "take_away", items=names,
        )

    # 12. A silo waits with its rocket until somebody sends it up
    if any(e.name == SILO for e in primaries):
        find(
            "tip", "Rocket Launches", "The rates count on every rocket leaving at once (a space platform asks for cargo, or you press the button). "
            "A silo whose rocket waits makes no more parts.",
            "keep it running", "launch",
        )

    sev_rank = {"critical": 3, "warning": 2, "tip": 1}
    findings.sort(key=lambda f: -2.5 if f.say and f.say.code in TO_DO else -sev_rank[f.severity])
    top5 = findings[:5]
    score = max(40, 100 - sum(20 if f.severity == "critical" else (10 if f.severity == "warning" else 3) for f in top5 if not (f.say and f.say.code in TO_DO)))
    return AuditReport(passed=passed, passed_say=passed_say, findings=top5, score_pct=score)
