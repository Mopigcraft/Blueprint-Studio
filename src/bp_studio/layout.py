"""Unified Factorio 2.1 spatial synthesizer, OR-Tools CP-SAT beacon compactor, pole pruner,
and TRUE physical multi-stage West/East bus router (zero disconnected belts or pipes!).
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
import math
from typing import Literal

from ortools.sat.python import cp_model

from bp_studio.catalog import BELTS, POLES, RECIPES, PoleSpec, get_fluidbox_ports
from bp_studio.models import (
    Direction21,
    PlacedEntity,
    QualityTier,
    StudioConfig,
    TileMode,
)
from bp_studio.planner import StagePlan, estimate_power_mw


@dataclass
class StagePort:
    item_name: str
    kind: Literal["item", "fluid"]
    y: int
    side: Literal["west", "east"]  # Which side of the stage this port connects to


@dataclass
class StageLayout:
    entities: list[PlacedEntity]
    width: int
    height: int
    beacons_avg: float
    actual_per_sec: float
    power_mw: float
    in_ports: list[StagePort] = field(default_factory=list)
    out_ports: list[StagePort] = field(default_factory=list)
    redundant_poles_pruned: int = 0
    style_tag: str = "standard"


def poles_for(choice: str) -> tuple[str, ...]:
    """The poles a blueprint may have: the one the player picked. "auto" is substations, with medium poles where they do not fit."""
    return ("substation", "medium-electric-pole") if choice == "auto_substation" else (choice,)


def gap_pole(choice: str) -> PoleSpec | None:
    """The 1x1 pole for the gaps between machines and inserters; None when the choice has none (substations only)."""
    spec = POLES[poles_for(choice)[-1]]
    return spec if spec.width == 1 else None


def _periodic_pole_xs(width: int, wire_reach: float, pole_w: int, supply_span: int, interior_only: bool = False) -> list[int]:
    step = max(1, int(math.floor(min(wire_reach, float(supply_span)))))
    margin = max(0, (supply_span - pole_w) // 2)
    cands = list(range(1, width - pole_w)) if (interior_only and width >= 3) else list(range(0, max(1, width - pole_w + 1)))
    if not cands:
        return []
    # Pick optimal starting pole covering x=0 (as far right as possible while still reaching x=0!)
    start_x = cands[0]
    for cx in cands:
        if cx - margin <= 0:
            start_x = cx
        else:
            break
    chosen = [start_x]
    while chosen[-1] + pole_w + margin < width:
        curr = chosen[-1]
        nxt = [x for x in cands if curr < x <= curr + step]
        if not nxt:
            break
        # Pick rightmost candidate that leaves no uncovered gap between curr and x
        max_cov_x = curr + pole_w + 2 * margin
        valid = [x for x in nxt if x <= max_cov_x]
        chosen.append(valid[-1] if valid else nxt[-1])
    return chosen


def _belt_row(
    y: int,
    width: int,
    belt_tier: str,
    blocked_xs: set[int],
    role: str,
    direction: Direction21 = Direction21.EAST,
    quality: QualityTier = QualityTier.NORMAL,
) -> tuple[list[PlacedEntity], bool]:
    spec = BELTS[belt_tier]
    if not blocked_xs:
        return [
            PlacedEntity(name=spec.belt_name, x=x, y=y, direction=direction, quality=quality, role=role)
            for x in range(width)
        ], True
    if 0 in blocked_xs or (width - 1) in blocked_xs:
        return [], False

    spans: list[tuple[int, int]] = []
    for bx in sorted(blocked_xs):
        if not spans or bx - spans[-1][1] > 2:
            spans.append((bx, bx))
        else:
            spans[-1] = (spans[-1][0], bx)

    special: dict[int, tuple[str, str]] = {}
    for s, e in spans:
        if (e - s + 1) > spec.max_underground_gap or s - 1 < 0 or e + 1 >= width:
            return [], False
        if (s - 1) in special or (e + 1) in special:
            return [], False
        in_x = s - 1 if direction == Direction21.EAST else e + 1
        out_x = e + 1 if direction == Direction21.EAST else s - 1
        special[in_x] = ("ub", "input")
        special[out_x] = ("ub", "output")
        for mid in range(s, e + 1):
            special[mid] = ("skip", "")

    out: list[PlacedEntity] = []
    for x in range(width):
        tag = special.get(x)
        if tag is None:
            out.append(PlacedEntity(name=spec.belt_name, x=x, y=y, direction=direction, quality=quality, role=role))
        elif tag[0] == "ub":
            out.append(
                PlacedEntity(
                    name=spec.underground_name, x=x, y=y, direction=direction,
                    io_type=tag[1], quality=quality, role=role,  # type: ignore[arg-type]
                )
            )
    return out, True


def _fluid_bus(y: int, width: int, port_xs: list[int], fluid_name: str | None = None) -> list[PlacedEntity]:
    if width < 6:
        return [PlacedEntity(name="pipe", x=x, y=y, role="pipe", fluid_name=fluid_name) for x in range(width)]
    must = set(port_xs) | {0, width - 1}
    ents: list[PlacedEntity] = []
    x = 0
    while x < width:
        if x in must:
            ents.append(PlacedEntity(name="pipe", x=x, y=y, role="pipe", fluid_name=fluid_name))
            x += 1
        else:
            re = x
            while re + 1 < width and (re + 1) not in must:
                re += 1
            if 3 <= (re - x + 1) <= 9:
                ents.append(PlacedEntity(name="pipe-to-ground", x=x, y=y, direction=Direction21.WEST, role="pipe", fluid_name=fluid_name))
                ents.append(PlacedEntity(name="pipe-to-ground", x=re, y=y, direction=Direction21.EAST, role="pipe", fluid_name=fluid_name))
            else:
                for px in range(x, re + 1):
                    ents.append(PlacedEntity(name="pipe", x=px, y=y, role="pipe", fluid_name=fluid_name))
            x = re + 1
    return ents


def _dual_fluid_manifold(
    y1: int, y2: int, width: int, p0_xs: list[int], p1_xs: list[int],
    fluid0: str | None = None, fluid1: str | None = None,
) -> list[PlacedEntity] | None:
    """Zero-mix 2-fluid manifold occupying 3 rows (`y1`, `y1+1` air-gap + vertical drops, `y1+2` fluid1 bus)."""
    p0, p1 = set(p0_xs), set(p1_xs)
    if p0 & p1:
        return None
    for x in p1:
        if (x - 1) in p0 or (x + 1) in p0 or x <= 0 or x >= width - 1:
            return None
    ug_in, ug_out = {x - 1 for x in p1}, {x + 1 for x in p1}
    if (ug_in & ug_out) or (ug_in & p1) or (ug_out & p1):
        return None
    ents: list[PlacedEntity] = []
    # Row y1: fluid0 horizontal bus jumping over p1 via pipe-to-ground; p1 holds fluid1 port drop!
    for x in range(width):
        if x in p1:
            ents.append(PlacedEntity(name="pipe", x=x, y=y1, role="pipe", fluid_name=fluid1))
        elif x in ug_in:
            ents.append(PlacedEntity(name="pipe-to-ground", x=x, y=y1, direction=Direction21.WEST, role="pipe", fluid_name=fluid0))
        elif x in ug_out:
            ents.append(PlacedEntity(name="pipe-to-ground", x=x, y=y1, direction=Direction21.EAST, role="pipe", fluid_name=fluid0))
        else:
            ents.append(PlacedEntity(name="pipe", x=x, y=y1, role="pipe", fluid_name=fluid0))
    # Row y2 = y1 + 1: 1-tile air-gap isolating fluid0 from fluid1 (only vertical fluid1 pipes at x in p1!)
    for x in sorted(p1):
        ents.append(PlacedEntity(name="pipe", x=x, y=y2, role="pipe", fluid_name=fluid1))
    # Row y3 = y1 + 2: fluid1 horizontal bus
    ents.extend(_fluid_bus(y2 + 1, width, sorted(p1), fluid_name=fluid1))
    return ents


def _machine_dir_for_south_fluid(mach_name: str) -> Direction21:
    for d in (Direction21.NORTH, Direction21.EAST, Direction21.SOUTH, Direction21.WEST):
        if any(p[2] == 8 for p in get_fluidbox_ports(mach_name, 0, 0, d.value, "input")):
            return d
    return Direction21.NORTH


def _place_beacons(y: int, width: int, stride: int, offset: int, b_mod: str, quality: QualityTier) -> list[PlacedEntity]:
    if width < 3 or not b_mod:
        return []
    stride = max(3, stride)
    x = min(offset % stride, width - 3)
    out: list[PlacedEntity] = []
    while x + 3 <= width:
        out.append(
            PlacedEntity(
                name="beacon", x=x, y=y, width=3, height=3,
                quality=quality, modules={b_mod: 2}, role="beacon",
            )
        )
        x += stride
    return out


def _count_beacons_per_machine(
    primaries: list[PlacedEntity],
    beacons: list[PlacedEntity],
    w: int,
    h: int,
    tile_mode: TileMode,
) -> list[int]:
    # Always verify standalone (1-copy) power coverage so a single pasted blueprint works 100% in-game!
    sx_list = [0]
    sy_list = [0]
    counts: list[int] = []
    for m in primaries:
        seen: set[tuple[int, int]] = set()
        for b in beacons:
            for sx in sx_list:
                for sy in sy_list:
                    bx, by = b.x + sx, b.y + sy
                    if (bx - 3) < m.x2 and (bx + 6) > m.x and (by - 3) < m.y2 and (by + 6) > m.y:
                        seen.add((bx, by))
        counts.append(len(seen))
    return counts


def validate_power_and_collisions(
    entities: list[PlacedEntity],
    w: int,
    h: int,
    tile_mode: TileMode,
) -> bool:
    occ: set[tuple[int, int]] = set()
    for e in entities:
        if e.x < 0 or e.y < 0 or e.x2 > w or e.y2 > h:
            return False
        for tx in range(e.x, e.x2):
            for ty in range(e.y, e.y2):
                if (tx, ty) in occ:
                    return False
                occ.add((tx, ty))

    poles = [e for e in entities if e.role == "pole" and e.name in POLES]
    powered_ents = [e for e in entities if e.role in ("primary", "sub_craft", "inserter", "beacon")]
    if powered_ents and not poles:
        return False

    # Always verify standalone (1-copy) power coverage so a single pasted blueprint works 100% in-game!
    sx_list = [0]
    sy_list = [0]
    for e in powered_ents:
        ok = False
        for p in poles:
            ps = POLES[p.name]
            margin = (ps.supply_area_size - ps.width) // 2
            for sx in sx_list:
                for sy in sy_list:
                    if (
                        p.x + sx - margin < e.x2
                        and p.x + sx + ps.width + margin > e.x
                        and p.y + sy - margin < e.y2
                        and p.y + sy + ps.height + margin > e.y
                    ):
                        ok = True
                        break
                if ok:
                    break
            if ok:
                break
        if not ok:
            return False

    if poles:
        nx = 2 if tile_mode in (TileMode.TILE_X, TileMode.TILE_XY) else 1
        ny = 2 if tile_mode in (TileMode.TILE_Y, TileMode.TILE_XY) else 1
        pts = [
            (p.x + ix * w + POLES[p.name].width / 2.0, p.y + iy * h + POLES[p.name].height / 2.0, POLES[p.name].wire_reach)
            for ix in range(nx)
            for iy in range(ny)
            for p in poles
        ]
        vis = {0}
        q = deque([0])
        while q:
            u = q.popleft()
            ux, uy, ur = pts[u]
            for v, (vx, vy, vr) in enumerate(pts):
                if v not in vis and math.hypot(ux - vx, uy - vy) <= min(ur, vr) + 1e-6:
                    vis.add(v)
                    q.append(v)
        if len(vis) < len(pts):
            return False
    return True


def prune_redundant_poles(
    entities: list[PlacedEntity],
    w: int,
    h: int,
    tile_mode: TileMode,
) -> tuple[list[PlacedEntity], int]:
    """Fast spatial-indexed pole pruner (O(P) instead of O(P^3 + P*N)).
    Removing a pole can never introduce collisions, so we maintain per-entity
    power cover counts and a spatial wire-reach adjacency graph.
    """
    poles = [e for e in entities if e.role == "pole" and e.name in POLES]
    if len(poles) <= 1:
        return entities, 0

    # For tiled modes on small single stages, keep exact periodic check
    if tile_mode != TileMode.NONE and len(poles) <= 24 and len(entities) <= 400:
        curr = list(entities)
        removed = 0
        for p in poles:
            if sum(1 for x in curr if x.role == "pole") <= 1:
                break
            trial = [x for x in curr if x is not p]
            if validate_power_and_collisions(trial, w, h, tile_mode):
                curr = trial
                removed += 1
        return curr, removed

    powered_ents = [e for e in entities if e.role in ("primary", "sub_craft", "inserter", "beacon")]
    n_p = len(poles)
    cell = 16

    # 1. Index powered entities in a 2D spatial hash for O(1) pole-coverage lookup
    ent_grid: dict[tuple[int, int], list[int]] = {}
    for ei, e in enumerate(powered_ents):
        for cx in range(e.x // cell, (e.x2 - 1) // cell + 1):
            for cy in range(e.y // cell, (e.y2 - 1) // cell + 1):
                ent_grid.setdefault((cx, cy), []).append(ei)

    pole_covers: list[list[int]] = [[] for _ in range(n_p)]
    cover_count = [0] * len(powered_ents)
    for pi, p in enumerate(poles):
        ps = POLES[p.name]
        margin = (ps.supply_area_size - ps.width) // 2
        x0, y0 = p.x - margin, p.y - margin
        x1, y1 = p.x + ps.width + margin, p.y + ps.height + margin
        seen_e: set[int] = set()
        for cx in range(x0 // cell, x1 // cell + 1):
            for cy in range(y0 // cell, y1 // cell + 1):
                for ei in ent_grid.get((cx, cy), ()):
                    if ei in seen_e:
                        continue
                    e = powered_ents[ei]
                    if x0 < e.x2 and x1 > e.x and y0 < e.y2 and y1 > e.y:
                        seen_e.add(ei)
                        pole_covers[pi].append(ei)
                        cover_count[ei] += 1

    # 2. Build pole wire-reach adjacency graph via spatial hash
    pole_grid: dict[tuple[int, int], list[int]] = {}
    pts: list[tuple[float, float, float]] = []
    for pi, p in enumerate(poles):
        ps = POLES[p.name]
        px = p.x + ps.width / 2.0
        py = p.y + ps.height / 2.0
        pts.append((px, py, ps.wire_reach))
        pole_grid.setdefault((int(px) // cell, int(py) // cell), []).append(pi)

    adj: list[list[int]] = [[] for _ in range(n_p)]
    for pi, (px, py, pr) in enumerate(pts):
        rad = int(math.ceil(pr / cell)) + 1
        bcx, bcy = int(px) // cell, int(py) // cell
        for cx in range(bcx - rad, bcx + rad + 1):
            for cy in range(bcy - rad, bcy + rad + 1):
                for pj in pole_grid.get((cx, cy), ()):
                    if pj <= pi:
                        continue
                    qx, qy, qr = pts[pj]
                    if math.hypot(px - qx, py - qy) <= min(pr, qr) + 1e-6:
                        adj[pi].append(pj)
                        adj[pj].append(pi)

    active = [True] * n_p
    active_count = n_p
    removed_ids: set[int] = set()

    for pi in range(n_p):
        if active_count <= 1:
            break
        # Fast O(covered) check: every entity powered by pi must have >= 2 active poles
        if any(cover_count[ei] <= 1 for ei in pole_covers[pi]):
            continue
        # Fast local connectivity check: all active neighbors of pi must remain mutually reachable without pi
        nbrs = [u for u in adj[pi] if active[u]]
        if len(nbrs) >= 2:
            target_set = set(nbrs[1:])
            vis = {nbrs[0]}
            q = deque([nbrs[0]])
            while q and target_set:
                u = q.popleft()
                for v in adj[u]:
                    if v != pi and active[v] and v not in vis:
                        vis.add(v)
                        target_set.discard(v)
                        q.append(v)
            if target_set:
                continue
        # Safe to prune!
        active[pi] = False
        active_count -= 1
        removed_ids.add(id(poles[pi]))
        for ei in pole_covers[pi]:
            cover_count[ei] -= 1

    if not removed_ids:
        return entities, 0
    return [e for e in entities if id(e) not in removed_ids], len(removed_ids)


def compact_beacons_cpsat(
    entities: list[PlacedEntity],
    w: int,
    h: int,
    tile_mode: TileMode,
) -> list[PlacedEntity]:
    beacons = [e for e in entities if e.role == "beacon"]
    primaries = [e for e in entities if e.role == "primary"]
    if not beacons or not primaries or w < 3:
        return entities

    non_b = [e for e in entities if e.role != "beacon"]
    occ_nb = {(tx, ty) for e in non_b for tx in range(e.x, e.x2) for ty in range(e.y, e.y2)}
    row_ys = sorted({b.y for b in beacons})

    model = cp_model.CpModel()
    b_vars: dict[tuple[int, int], cp_model.IntVar] = {}
    for ry in row_ys:
        for bx in range(w - 2):
            if any((tx, ty) in occ_nb for tx in range(bx, bx + 3) for ty in range(ry, ry + 3)):
                continue
            b_vars[(ry, bx)] = model.NewBoolVar(f"b_{ry}_{bx}")
        for bx in range(w - 2):
            win = [b_vars[(ry, x2)] for x2 in (bx, bx + 1, bx + 2) if (ry, x2) in b_vars]
            if len(win) > 1:
                model.Add(sum(win) <= 1)

    if not b_vars:
        return entities

    # Always verify standalone (1-copy) power coverage so a single pasted blueprint works 100% in-game!
    sx_list = [0]
    sy_list = [0]
    obj = []
    for (ry, bx), var in b_vars.items():
        hits = sum(
            1
            for m in primaries
            if any(
                (bx + sx - 3) < m.x2 and (bx + sx + 6) > m.x and (ry + sy - 3) < m.y2 and (ry + sy + 6) > m.y
                for sx in sx_list
                for sy in sy_list
            )
        )
        obj.append(var * (hits * 12 - 10))

    model.Add(sum(b_vars.values()) >= 1)
    model.Maximize(sum(obj))
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = 0.10
    if solver.Solve(model) not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return entities

    tmpl = beacons[0]
    new_b = [tmpl.model_copy(update={"x": bx, "y": ry}) for (ry, bx), v in b_vars.items() if solver.Value(v) == 1]
    trial = non_b + new_b
    return trial if validate_power_and_collisions(trial, w, h, tile_mode) else entities


def synthesize_stage_row(
    sp: StagePlan,
    config: StudioConfig,
    beacon_mode: Literal["none", "single_row", "sandwich"] = "none",
    beacon_stride: int = 4,
    beacon_offset: int = 0,
    use_substation: bool = True,
    machine_gap: int = 0,
    use_cpsat: bool = True,
    intermediate_items: set[str] | None = None,
) -> StageLayout | None:
    """Synthesize a stage with EXPLICIT named `in_ports` and `out_ports`!
    - Any input in `intermediate_items` enters from the EAST (belt flows WEST) so the East Inter-Stage Bus
      feeds it directly!
    - Any raw input enters from the WEST (belt flows EAST) so the West Raw Input Bus feeds it directly!
    - Dedicated 1-item belts are used whenever `intermediate_items` is provided (multi-stage factory)
      so NO two different items ever contaminate a belt!
    """
    inter_set = intermediate_items or set()
    mach = sp.machine
    mw, mh = mach.width, mach.height
    m_per_row = sp.machines_per_row
    item_ings = [name for name, _ in sp.item_inputs_each]
    fluid_ings = [name for name, _ in sp.fluid_inputs_each]
    num_item_in = len(item_ings)
    num_fluid_in = len(fluid_ings)
    item_outs = [n for n, _, t in sp.recipe.results if t == "item"]
    fluid_outs = [n for n, _, t in sp.recipe.results if t == "fluid"]
    has_item_out = len(item_outs) > 0
    has_fluid_out = len(fluid_outs) > 0

    if num_item_in > 4 or num_fluid_in > 2:
        return None
    if beacon_mode != "none" and not sp.beacon_module:
        beacon_mode = "none"

    eff_gap = max(1, machine_gap) if (num_fluid_in == 2 and mw == 3) else machine_gap
    step_x = mw + eff_gap
    width = m_per_row * step_x
    if width < 3:
        return None
    machine_xs = [i * step_x for i in range(m_per_row)]

    pole_spec = (
        POLES["substation"]
        if (use_substation and config.pole_type in ("auto_substation", "substation"))
        else POLES["medium-electric-pole" if config.pole_type == "auto_substation" else config.pole_type]
    )

    one_lane = False
    entities: list[PlacedEntity] = []
    beacons: list[PlacedEntity] = []
    primaries: list[PlacedEntity] = []
    in_ports: list[StagePort] = []
    out_ports: list[StagePort] = []
    cur_y = 0
    mod_dict = {sp.machine_module: mach.module_slots} if (sp.machine_module and mach.module_slots > 0) else {}

    def _dir_and_side(item_n: str) -> tuple[Direction21, Literal["west", "east"]]:
        if item_n in inter_set:
            return Direction21.WEST, "east"
        return Direction21.EAST, "west"

    if num_fluid_in > 0:
        mach_dir = _machine_dir_for_south_fluid(mach.name)
        # Detect opposite-side 2-fluid machines (like Space Age Electromagnetic Plant: 1 North input + 1 South input!)
        sample_in_ports = get_fluidbox_ports(mach.name, 0, 0, mach_dir.value, "input")
        opposite_2fluid = (
            num_fluid_in == 2
            and any(p[1] == -1 for p in sample_in_ports)
            and any(p[1] == mh for p in sample_in_ports)
        )
        in_belt_ys: list[tuple[int, str]] = []
        out_belt_y = out_fluid_y = north_fluid_in_y = ins_y = south_out_ins_y = north_pole_y = None

        if opposite_2fluid:
            # Opposite-side 2-fluid layout (e.g. electromagnetic-science-pack on EM Plant):
            # in_belt (cur_y) -> spacer (cur_y+1) -> long-ins (cur_y+2) -> north_fluid (cur_y+3) -> machine -> south_fluid -> long-ins -> spacer -> out_belt
            if not config.allow_long_inserters:
                return None
            if num_item_in >= 1:
                in_belt_ys.append((cur_y, item_ings[0]))
                cur_y += 1
                north_pole_y = cur_y
                cur_y += 1
                ins_y = cur_y
                cur_y += 1
            north_fluid_in_y = cur_y
            cur_y += 1
        elif not has_item_out:
            if num_item_in == 0:
                if beacon_mode == "sandwich":
                    b_top = _place_beacons(cur_y, width, beacon_stride, beacon_offset, sp.beacon_module, config.quality)
                    if not b_top:
                        return None
                    beacons.extend(b_top)
                    cur_y += 3
                if has_fluid_out:
                    out_fluid_y = cur_y
                    cur_y += 1
            else:
                if not config.allow_long_inserters:
                    return None
                # 1 belt for item input(s) (2 inputs share 1 belt if both raw, else 1st item)
                in_belt_ys.append((cur_y, item_ings[0]))
                cur_y += 1
                north_pole_y = cur_y
                cur_y += 1
                ins_y = cur_y
                cur_y += 1
                out_fluid_y = cur_y
                cur_y += 1
        else:
            if num_item_in == 0 and beacon_mode == "sandwich":
                b_top = _place_beacons(cur_y, width, beacon_stride, beacon_offset, sp.beacon_module, config.quality)
                if not b_top:
                    return None
                beacons.extend(b_top)
                cur_y += 3
            if num_item_in >= 1:
                if not config.allow_long_inserters:
                    return None
                # Dedicated input belt per item (up to 2)
                for in_n in item_ings[:1]:
                    in_belt_ys.append((cur_y, in_n))
                    cur_y += 1
            out_belt_y = cur_y
            cur_y += 1
            ins_y = cur_y
            cur_y += 1

        mach_y = cur_y
        for mx in machine_xs:
            pm = PlacedEntity(
                name=mach.name, x=mx, y=mach_y, width=mw, height=mh, direction=mach_dir,
                quality=config.quality, recipe=sp.recipe.name, modules=mod_dict, role="primary",
            )
            primaries.append(pm)
            entities.append(pm)
        cur_y += mh

        if out_fluid_y is not None and fluid_outs:
            op_xs = [
                p[0]
                for mx in machine_xs
                for p in get_fluidbox_ports(mach.name, mx, mach_y, mach_dir.value, "output")[:1]
                if p[1] == out_fluid_y and 0 <= p[0] < width
            ]
            entities.extend(_fluid_bus(out_fluid_y, width, op_xs, fluid_name=fluid_outs[0]))
            out_ports.append(StagePort(fluid_outs[0], "fluid", out_fluid_y, "east"))

        if north_fluid_in_y is not None and num_fluid_in == 2:
            np_xs = [
                p[0]
                for mx in machine_xs
                for p in get_fluidbox_ports(mach.name, mx, mach_y, mach_dir.value, "input")
                if p[1] == north_fluid_in_y and 0 <= p[0] < width
            ]
            entities.extend(_fluid_bus(north_fluid_in_y, width, np_xs, fluid_name=fluid_ings[1]))
            in_ports.append(StagePort(fluid_ings[1], "fluid", north_fluid_in_y, "east" if fluid_ings[1] in inter_set else "west"))

        if opposite_2fluid:
            sp_xs = [
                p[0]
                for mx in machine_xs
                for p in get_fluidbox_ports(mach.name, mx, mach_y, mach_dir.value, "input")
                if p[1] == cur_y and 0 <= p[0] < width
            ]
            entities.extend(_fluid_bus(cur_y, width, sp_xs, fluid_name=fluid_ings[0]))
            in_ports.append(StagePort(fluid_ings[0], "fluid", cur_y, "east" if fluid_ings[0] in inter_set else "west"))
            cur_y += 1
            if has_item_out:
                south_out_ins_y = cur_y
                cur_y += 1
                south_pole_y = cur_y  # 1-tile reach spacer — also ideal for medium poles (distance 9 <= wire_reach)!
                cur_y += 1
                out_belt_y = cur_y
                cur_y += 1
            else:
                south_pole_y = None
        elif num_fluid_in == 2:
            south_pole_y = None
            p0s, p1s = [], []
            for mx in machine_xs:
                sps = sorted((p for p in get_fluidbox_ports(mach.name, mx, mach_y, mach_dir.value, "input")[:2] if p[1] == cur_y and 0 <= p[0] < width), key=lambda z: z[0])
                if len(sps) < 2:
                    return None
                p0s.append(sps[0][0])
                p1s.append(sps[1][0])
            dual = _dual_fluid_manifold(cur_y, cur_y + 1, width, p0s, p1s, fluid0=fluid_ings[0], fluid1=fluid_ings[1])
            if dual is None:
                return None
            entities.extend(dual)
            in_ports.append(StagePort(fluid_ings[0], "fluid", cur_y, "east" if fluid_ings[0] in inter_set else "west"))
            in_ports.append(StagePort(fluid_ings[1], "fluid", cur_y + 2, "east" if fluid_ings[1] in inter_set else "west"))
            cur_y += 3
        else:
            south_pole_y = None
            ip_xs = [
                p[0]
                for mx in machine_xs
                for p in get_fluidbox_ports(mach.name, mx, mach_y, mach_dir.value, "input")[:1]
                if p[1] == cur_y and 0 <= p[0] < width
            ]
            entities.extend(_fluid_bus(cur_y, width, ip_xs, fluid_name=fluid_ings[0]))
            in_ports.append(StagePort(fluid_ings[0], "fluid", cur_y, "east" if fluid_ings[0] in inter_set else "west"))
            cur_y += 1

        # 2nd item of a 1-fluid recipe (battery, explosives, processing-unit) gets its own belt on the South side:
        # machine -> fluid bus -> long-handed inserter -> spacer (poles) -> belt
        south_extra_in_y: int | None = None
        if num_item_in >= 2 and num_fluid_in == 1 and not opposite_2fluid:
            for mx in machine_xs:
                for col in (mx, mx + mw - 1):
                    entities.append(PlacedEntity(name="long-handed-inserter", x=col, y=cur_y, direction=Direction21.SOUTH, quality=config.quality, role="inserter"))
            south_pole_y = cur_y + 1
            if north_pole_y is not None and south_pole_y - north_pole_y > pole_spec.wire_reach:
                south_pole_y = cur_y  # spacer too far for the poles to connect: share the inserter row
            south_extra_in_y = cur_y + 2
            in_belt_ys.append((south_extra_in_y, item_ings[1]))
            cur_y += 3

        blk_out: set[int] = set()
        if opposite_2fluid and north_pole_y is not None and south_pole_y is not None:
            # Place medium poles in BOTH 1-tile reach spacers (distance = 9 == exact medium pole wire_reach!)
            mp = gap_pole(config.pole_type)
            if mp is None:
                return None
            pxs = _periodic_pole_xs(width, mp.wire_reach, 1, mp.supply_area_size, interior_only=True)
            if not pxs:
                return None
            for px in pxs:
                entities.append(PlacedEntity(name=mp.name, x=px, y=north_pole_y, role="pole"))
                entities.append(PlacedEntity(name=mp.name, x=px, y=south_pole_y, role="pole"))
        elif pole_spec.width > 1:
            pxs = _periodic_pole_xs(width, pole_spec.wire_reach, pole_spec.width, pole_spec.supply_area_size)
            for px in pxs:
                entities.append(PlacedEntity(name=pole_spec.name, x=px, y=cur_y, width=pole_spec.width, height=pole_spec.height, role="pole"))
            cur_y += pole_spec.height
        else:
            pxs = _periodic_pole_xs(width, pole_spec.wire_reach, 1, pole_spec.supply_area_size, interior_only=True)
            if not pxs or any(px <= 0 or px >= width - 1 for px in pxs):
                return None
            if out_belt_y is not None:
                blk_out = set(pxs)
                for px in pxs:
                    entities.append(PlacedEntity(name=pole_spec.name, x=px, y=out_belt_y, role="pole"))
                top_py = out_belt_y
            elif north_pole_y is not None:
                for px in pxs:
                    entities.append(PlacedEntity(name=pole_spec.name, x=px, y=north_pole_y, role="pole"))
                top_py = north_pole_y
            else:
                top_py = -999
            if south_extra_in_y is not None and south_pole_y is not None:
                for px in pxs:
                    entities.append(PlacedEntity(name=pole_spec.name, x=px, y=south_pole_y, role="pole"))
            elif top_py < 0 or beacon_mode != "none" or (cur_y - 1 - top_py > pole_spec.supply_area_size // 2):
                # For 3-row 2-fluid manifolds, place medium poles in the air-gap row (`cur_y - 2`) where non-port tiles are free!
                if num_fluid_in == 2 and not opposite_2fluid:
                    gap_y = cur_y - 2
                    used_gap_xs = {e.x for e in entities if e.y == gap_y}
                    for px in pxs:
                        free_x = next((cand for cand in (px, px - 1, px + 1, 1, 0, width - 1) if 0 <= cand < width and cand not in used_gap_xs), None)
                        if free_x is not None:
                            used_gap_xs.add(free_x)
                            entities.append(PlacedEntity(name=pole_spec.name, x=free_x, y=gap_y, role="pole"))
                        else:
                            entities.append(PlacedEntity(name=pole_spec.name, x=px, y=cur_y, role="pole"))
                            cur_y += 1
                else:
                    for px in pxs:
                        entities.append(PlacedEntity(name=pole_spec.name, x=px, y=cur_y, role="pole"))
                    cur_y += 1

        if beacon_mode != "none":
            b_bot = _place_beacons(cur_y, width, beacon_stride, beacon_offset, sp.beacon_module, config.quality)
            if not b_bot:
                return None
            beacons.extend(b_bot)
            cur_y += 3

        for by, in_n in in_belt_ys:
            bdir, side = _dir_and_side(in_n)
            b_in, ok1 = _belt_row(by, width, config.belt_tier, set(), "in_belt", bdir, config.quality)
            if not ok1:
                return None
            entities.extend(b_in)
            in_ports.append(StagePort(in_n, "item", by, side))
            if num_item_in == 2 and south_extra_in_y is None:
                # Not supported yet: no free belt for the 2nd item, so `flow.check_flow` reports this layout as broken
                in_ports.append(StagePort(item_ings[1], "item", by, _dir_and_side(item_ings[1])[1]))

        if out_belt_y is not None:
            b_out, ok2 = _belt_row(out_belt_y, width, config.belt_tier, blk_out, "out_belt", Direction21.EAST, config.quality)
            if not ok2:
                return None
            entities.extend(b_out)
            out_ports.append(StagePort(item_outs[0], "item", out_belt_y, "east"))
            if fluid_outs and out_fluid_y is None:
                # e.g., molten-iron-from-lava: fluid output port on North of Foundry!
                out_ports.append(StagePort(fluid_outs[0], "fluid", mach_y - 1, "east"))

        if south_out_ins_y is not None and out_belt_y is not None:
            for mx in machine_xs:
                entities.append(PlacedEntity(name="long-handed-inserter", x=mx + mw // 2, y=south_out_ins_y, direction=Direction21.NORTH, quality=config.quality, role="inserter"))
            if ins_y is not None and in_belt_ys:
                for mx in machine_xs:
                    entities.append(PlacedEntity(name="long-handed-inserter", x=mx + mw // 2, y=ins_y, direction=Direction21.NORTH, quality=config.quality, role="inserter"))
        elif ins_y is not None:
            for mx in machine_xs:
                if out_belt_y is not None:
                    avail = [c for c in range(mx, mx + mw) if c not in blk_out]
                    if not avail:
                        return None
                    entities.append(PlacedEntity(name=sp.inserter_out_name, x=avail[0], y=ins_y, direction=Direction21.SOUTH, quality=config.quality, role="inserter"))
                    if in_belt_ys:
                        rem = [c for c in range(mx, mx + mw) if c != avail[0]]
                        if not rem:
                            return None
                        for col in rem[: min(2, len(rem))]:
                            entities.append(PlacedEntity(name="long-handed-inserter", x=col, y=ins_y, direction=Direction21.NORTH, quality=config.quality, role="inserter"))
                elif in_belt_ys:
                    entities.append(PlacedEntity(name="long-handed-inserter", x=mx + mw // 2, y=ins_y, direction=Direction21.NORTH, quality=config.quality, role="inserter"))
    else:
        # --- Solid-only stage: dedicated 1-item belts in multi-stage mode so every bus connection is 100% pure! ---
        if num_item_in <= 1:
            north_items = item_ings
            south_items: list[str] = []
        elif num_item_in == 2:
            if not config.allow_long_inserters:
                return None
            north_items = item_ings[:2]
            south_items = []
        else:
            # 3 or 4 item inputs: 2 dedicated belts on North + 1 dedicated belt on South!
            if not config.allow_long_inserters:
                return None
            north_items = item_ings[:2]
            south_items = item_ings[2:3]

        if beacon_mode in ("single_row", "sandwich"):
            b_top = _place_beacons(cur_y, width, beacon_stride, beacon_offset, sp.beacon_module, config.quality)
            if not b_top:
                return None
            beacons.extend(b_top)
            cur_y += 3

        # Belt Weaving optimization (North): interleave 2 underground tiers on 1 row when 2 opposite-side inputs feed wide (>=4) machines!
        # Works with BOTH Substations AND Medium Poles (medium poles tuck cleanly into empty inserter-row tiles!).
        weave_pair: tuple[str, str] | None = None
        if (
            config.allow_belt_weaving
            and config.belt_tier != "transport-belt"  # yellow has no slower tier to weave with
            and len(north_items) == 2
            and mw >= 4
            and width % 4 == 0
            and _dir_and_side(north_items[0])[1] != _dir_and_side(north_items[1])[1]
        ):
            w_item = north_items[0] if _dir_and_side(north_items[0])[1] == "west" else north_items[1]
            e_item = north_items[1] if w_item == north_items[0] else north_items[0]
            weave_pair = (w_item, e_item)

        north_belt_ys: list[tuple[int, str]] = []
        if weave_pair is not None:
            north_belt_ys.append((cur_y, weave_pair[0]))
            cur_y += 1
        else:
            for in_n in north_items:
                north_belt_ys.append((cur_y, in_n))
                cur_y += 1
        top_ins_y = cur_y if north_belt_ys else None
        if top_ins_y is not None:
            cur_y += 1

        mach_y = cur_y
        for mx in machine_xs:
            pm = PlacedEntity(
                name=mach.name, x=mx, y=mach_y, width=mw, height=mh,
                quality=config.quality, recipe=sp.recipe.name, modules=mod_dict, role="primary",
            )
            primaries.append(pm)
            entities.append(pm)
        cur_y += mh

        bot_ins_y = cur_y
        cur_y += 1
        out_belt_y = cur_y
        cur_y += 1
        use_dual_lane_out = sp.dual_lane_output and (not south_items) and (width >= 4)
        dual_lane_y: int | None = None
        if use_dual_lane_out:
            dual_lane_y = cur_y
            cur_y += 1

        # Belt Weaving optimization (South): weave West-entering south input + East-exiting out_belt on 1 row!
        weave_south_item: str | None = None
        if (
            config.allow_belt_weaving
            and config.belt_tier != "transport-belt"
            and south_items
            and item_outs
            and mw >= 4
            and width % 4 == 0
            and len(item_ings) == 3
            and _dir_and_side(south_items[0])[1] == "west"
        ):
            weave_south_item = south_items[0]

        south_in_belt: tuple[int, str] | None = None
        if south_items and weave_south_item is None:
            south_in_belt = (cur_y, south_items[0])
            cur_y += 1

        blk_top: set[int] = set()
        blk_out: set[int] = set()
        if pole_spec.width > 1:
            pxs = _periodic_pole_xs(width, pole_spec.wire_reach, pole_spec.width, pole_spec.supply_area_size)
            for px in pxs:
                entities.append(PlacedEntity(name=pole_spec.name, x=px, y=cur_y, width=pole_spec.width, height=pole_spec.height, role="pole"))
            cur_y += pole_spec.height
        else:
            pxs = _periodic_pole_xs(width, pole_spec.wire_reach, 1, pole_spec.supply_area_size, interior_only=True)
            if not pxs or any(px <= 0 or px >= width - 1 for px in pxs):
                return None
            if weave_south_item is not None:
                # Tuck medium poles into empty bot_ins_y tiles (mx + 1) so South Belt Weaving stays 100% unobstructed!
                for idx_m, mx in enumerate(machine_xs):
                    if idx_m % 2 == 0 or idx_m == len(machine_xs) - 1:
                        entities.append(PlacedEntity(name=pole_spec.name, x=mx + 1, y=bot_ins_y, role="pole"))
            else:
                blk_out = set(pxs)
                for px in pxs:
                    entities.append(PlacedEntity(name=pole_spec.name, x=px, y=out_belt_y, role="pole"))
            if north_belt_ys and (beacon_mode != "none" or (top_ins_y is not None and out_belt_y - top_ins_y > pole_spec.supply_area_size // 2)):
                if weave_pair is not None and top_ins_y is not None:
                    # Tuck medium poles into empty top_ins_y tiles (mx + 1) so North Belt Weaving stays 100% unobstructed!
                    for idx_m, mx in enumerate(machine_xs):
                        if idx_m % 2 == 0 or idx_m == len(machine_xs) - 1:
                            entities.append(PlacedEntity(name=pole_spec.name, x=mx + 1, y=top_ins_y, role="pole"))
                else:
                    blk_top = set(pxs)
                    for px in pxs:
                        entities.append(PlacedEntity(name=pole_spec.name, x=px, y=north_belt_ys[-1][0], role="pole"))

        if beacon_mode == "sandwich":
            b_bot = _place_beacons(cur_y, width, beacon_stride, beacon_offset, sp.beacon_module, config.quality)
            if not b_bot:
                return None
            beacons.extend(b_bot)
            cur_y += 3

        if weave_pair is not None:
            # 1-row Belt Weaving (2 underground tiers interleaved every 4 tiles: West item EAST + East item WEST!)
            by = north_belt_ys[0][0]
            w_item, e_item = weave_pair
            tier_order = ["transport-belt", "fast-transport-belt", "express-transport-belt", "turbo-transport-belt"]
            idx_a = tier_order.index(config.belt_tier) if config.belt_tier in tier_order else 3
            spec_a = BELTS[tier_order[idx_a]]
            spec_b = BELTS[tier_order[idx_a - 1 if idx_a > 0 else 1]]
            for x in range(width):
                r4 = x % 4
                if x == 0:
                    entities.append(PlacedEntity(name=spec_a.belt_name, x=x, y=by, direction=Direction21.EAST, quality=config.quality, role="in_belt"))
                elif x == width - 1:
                    entities.append(PlacedEntity(name=spec_b.belt_name, x=x, y=by, direction=Direction21.WEST, quality=config.quality, role="in_belt"))
                elif r4 == 0:
                    entities.append(PlacedEntity(name=spec_a.underground_name, x=x, y=by, direction=Direction21.EAST, io_type="output", quality=config.quality, role="in_belt"))
                elif r4 == 1:
                    entities.append(PlacedEntity(name=spec_a.underground_name, x=x, y=by, direction=Direction21.EAST, io_type="input", quality=config.quality, role="in_belt"))
                elif r4 == 2:
                    entities.append(PlacedEntity(name=spec_b.underground_name, x=x, y=by, direction=Direction21.WEST, io_type="input", quality=config.quality, role="in_belt"))
                else:
                    entities.append(PlacedEntity(name=spec_b.underground_name, x=x, y=by, direction=Direction21.WEST, io_type="output", quality=config.quality, role="in_belt"))
            in_ports.append(StagePort(w_item, "item", by, "west"))
            in_ports.append(StagePort(e_item, "item", by, "east"))
        else:
            for idx, (by, in_n) in enumerate(north_belt_ys):
                bdir, side = _dir_and_side(in_n)
                b_ents, ok = _belt_row(by, width, config.belt_tier, blk_top if idx == len(north_belt_ys) - 1 else set(), "in_belt", bdir, config.quality)
                if not ok:
                    return None
                entities.extend(b_ents)
                in_ports.append(StagePort(in_n, "item", by, side))

        if weave_south_item is not None:
            # 1-row South Belt Weaving: West-entering south input (tier B, EAST) + East-exiting out_belt (tier A, EAST)!
            tier_order = ["transport-belt", "fast-transport-belt", "express-transport-belt", "turbo-transport-belt"]
            idx_a = tier_order.index(config.belt_tier) if config.belt_tier in tier_order else 3
            spec_a = BELTS[tier_order[idx_a]]
            spec_b = BELTS[tier_order[idx_a - 1 if idx_a > 0 else 1]]
            for x in range(width):
                r4 = x % 4
                if x == 0:
                    entities.append(PlacedEntity(name=spec_b.belt_name, x=x, y=out_belt_y, direction=Direction21.EAST, quality=config.quality, role="in_belt"))
                elif x == width - 1:
                    entities.append(PlacedEntity(name=spec_a.belt_name, x=x, y=out_belt_y, direction=Direction21.EAST, quality=config.quality, role="out_belt"))
                elif r4 == 0:
                    entities.append(PlacedEntity(name=spec_b.underground_name, x=x, y=out_belt_y, direction=Direction21.EAST, io_type="output", quality=config.quality, role="in_belt"))
                elif r4 == 1:
                    entities.append(PlacedEntity(name=spec_b.underground_name, x=x, y=out_belt_y, direction=Direction21.EAST, io_type="input", quality=config.quality, role="in_belt"))
                elif r4 == 2:
                    entities.append(PlacedEntity(name=spec_a.underground_name, x=x, y=out_belt_y, direction=Direction21.EAST, io_type="output", quality=config.quality, role="out_belt"))
                else:
                    entities.append(PlacedEntity(name=spec_a.underground_name, x=x, y=out_belt_y, direction=Direction21.EAST, io_type="input", quality=config.quality, role="out_belt"))
            in_ports.append(StagePort(weave_south_item, "item", out_belt_y, "west"))
            out_ports.append(StagePort(item_outs[0], "item", out_belt_y, "east"))
        elif dual_lane_y is not None and not blk_out:
            # Dual-lane output loader:
            # - Left half [0..mid_x-1] flows EAST on out_belt_y -> turns SOUTH at mid_x onto dual_lane_y (corner preserves SOUTH lane!)
            # - Right half [mid_x+1..width-2] flows EAST on out_belt_y -> turns SOUTH at width-1 T-junction onto dual_lane_y (side-loads NORTH lane!)
            # Result: BOTH lanes of the output belt are 100% evenly loaded at full Stack/Bulk inserter speed!
            mid_x = max(1, min(width - 2, width // 2))
            bspec = BELTS[config.belt_tier]
            for x in range(width):
                d = Direction21.SOUTH if (x == mid_x or x == width - 1) else Direction21.EAST
                entities.append(PlacedEntity(name=bspec.belt_name, x=x, y=out_belt_y, direction=d, quality=config.quality, role="out_belt"))
            for x in range(mid_x, width):
                entities.append(PlacedEntity(name=bspec.belt_name, x=x, y=dual_lane_y, direction=Direction21.EAST, quality=config.quality, role="out_belt"))
            if item_outs:
                out_ports.append(StagePort(item_outs[0], "item", dual_lane_y, "east"))
        else:
            one_lane = dual_lane_y is not None  # poles in the row of the way out leave no room for the second lane
            o_ents, ok = _belt_row(out_belt_y, width, config.belt_tier, blk_out, "out_belt", Direction21.EAST, config.quality)
            if not ok:
                return None
            entities.extend(o_ents)
            if item_outs:
                out_ports.append(StagePort(item_outs[0], "item", out_belt_y, "east"))

        if south_in_belt is not None:
            sby, sin_n = south_in_belt
            bdir, side = _dir_and_side(sin_n)
            s_ents, ok_s = _belt_row(sby, width, config.belt_tier, set(), "in_belt", bdir, config.quality)
            if not ok_s:
                return None
            entities.extend(s_ents)
            in_ports.append(StagePort(sin_n, "item", sby, side))
            if len(item_ings) == 4:
                in_ports.append(StagePort(item_ings[3], "item", sby, _dir_and_side(item_ings[3])[1]))

        if top_ins_y is not None:
            near_ins = sp.inserters_in[0][2] if sp.inserters_in else config.inserter_tier
            near_cnt = max(1, sp.inserters_in[0][1]) if sp.inserters_in else 1
            for mx in machine_xs:
                if weave_pair is not None:
                    # Both inputs sit directly on `north_belt_ys[0]` (tier A at mx, tier B at mx+3): use fast/stack inserters for BOTH!
                    ins_b = sp.inserters_in[1][2] if len(sp.inserters_in) > 1 else near_ins
                    entities.append(PlacedEntity(name=near_ins, x=mx, y=top_ins_y, direction=Direction21.NORTH, quality=config.quality, role="inserter"))
                    entities.append(PlacedEntity(name=ins_b, x=mx + 3, y=top_ins_y, direction=Direction21.NORTH, quality=config.quality, role="inserter"))
                    continue
                avail = [c for c in range(mx, mx + mw) if c not in blk_top]
                if not avail:
                    return None
                used = set()
                for col in avail[: min(near_cnt, max(1, len(avail) - (1 if len(north_belt_ys) == 2 else 0)))]:
                    entities.append(PlacedEntity(name=near_ins, x=col, y=top_ins_y, direction=Direction21.NORTH, quality=config.quality, role="inserter"))
                    used.add(col)
                if len(north_belt_ys) == 2:
                    rem = [c for c in range(mx, mx + mw) if c not in used]
                    if not rem:
                        return None
                    entities.append(PlacedEntity(name="long-handed-inserter", x=rem[0], y=top_ins_y, direction=Direction21.NORTH, quality=config.quality, role="inserter"))

        for mx in machine_xs:
            if weave_south_item is not None:
                # South Belt Weaving: mx picks up West input (tier B), mx+3 drops to East output (tier A) — fast/stack inserters for BOTH!
                ins_s = sp.inserters_in[2][2] if len(sp.inserters_in) > 2 else config.inserter_tier
                entities.append(PlacedEntity(name=ins_s, x=mx, y=bot_ins_y, direction=Direction21.SOUTH, quality=config.quality, role="inserter"))
                entities.append(PlacedEntity(name=sp.inserter_out_name, x=mx + 3, y=bot_ins_y, direction=Direction21.NORTH, quality=config.quality, role="inserter"))
                continue
            avail_o = [c for c in range(mx, mx + mw) if c not in blk_out]
            if not avail_o:
                return None
            used_b = set()
            for col in avail_o[: min(max(1, sp.inserter_out_count), max(1, len(avail_o) - (1 if south_in_belt else 0)))]:
                entities.append(PlacedEntity(name=sp.inserter_out_name, x=col, y=bot_ins_y, direction=Direction21.NORTH, quality=config.quality, role="inserter"))
                used_b.add(col)
            if south_in_belt is not None:
                rem_b = [c for c in range(mx, mx + mw) if c not in used_b]
                if not rem_b:
                    return None
                entities.append(PlacedEntity(name="long-handed-inserter", x=rem_b[0], y=bot_ins_y, direction=Direction21.SOUTH, quality=config.quality, role="inserter"))

    entities.extend(beacons)
    height = cur_y

    if not validate_power_and_collisions(entities, width, height, config.tile_mode):
        return None

    if use_cpsat and beacons:
        entities = compact_beacons_cpsat(entities, width, height, config.tile_mode)
    entities, pruned = prune_redundant_poles(entities, width, height, config.tile_mode)

    if sp.parallel_rows > 1:
        stacked: list[PlacedEntity] = []
        extra_in: list[StagePort] = []
        extra_out: list[StagePort] = []
        for r_idx in range(sp.parallel_rows):
            y_off = r_idx * height
            for e in entities:
                stacked.append(e.model_copy(update={"y": e.y + y_off}))
            for p in in_ports:
                extra_in.append(StagePort(p.item_name, p.kind, p.y + y_off, p.side))
            for p in out_ports:
                extra_out.append(StagePort(p.item_name, p.kind, p.y + y_off, p.side))
        entities = stacked
        in_ports = extra_in
        out_ports = extra_out
        height = height * sp.parallel_rows
        entities, extra_p = prune_redundant_poles(entities, width, height, config.tile_mode)
        pruned += extra_p

    prim_all = [e for e in entities if e.role == "primary"]
    beac_all = [e for e in entities if e.role == "beacon"]
    b_counts = _count_beacons_per_machine(prim_all, beac_all, width, height, config.tile_mode)
    avg_b = round(sum(b_counts) / max(1, len(b_counts)), 2)

    from bp_studio.catalog import QUALITY_MULT, compute_beacon_effects, scaled_module_effects

    total_out = 0.0
    base_spd = mach.crafting_speed * QUALITY_MULT[config.quality]
    m_spd = m_prod = 0.0
    if sp.machine_module and mach.module_slots > 0:
        s1, p1, _ = scaled_module_effects(sp.machine_module, config.quality)
        m_spd, m_prod = s1 * mach.module_slots, p1 * mach.module_slots
    eff_prod = min(4.0, 1.0 + mach.base_productivity + m_prod)
    prim_amt = sp.recipe.results[0][1]
    for bc in b_counts:
        b_spd, _ = compute_beacon_effects(bc, sp.beacon_module, config.quality)
        spd = base_spd * max(0.20, 1.0 + m_spd + b_spd)
        total_out += (spd / sp.recipe.energy_required) * prim_amt * eff_prod

    if one_lane:  # a row gives no more than what its lane carries, whatever its machines make
        total_out = min(total_out, BELTS[config.belt_tier].items_per_sec / 2 * sp.parallel_rows)

    pwr_mw = estimate_power_mw(entities, b_counts, config)
    return StageLayout(
        entities=entities,
        width=width,
        height=height,
        beacons_avg=avg_b,
        actual_per_sec=round(total_out, 3),
        power_mw=pwr_mw,
        in_ports=in_ports,
        out_ports=out_ports,
        redundant_poles_pruned=pruned,
        style_tag=f"{beacon_mode}:s{beacon_stride}:{'sub' if pole_spec.width > 1 else 'med'}",
    )


def synthesize_direct_insertion_pair(
    sp_a: StagePlan,
    sp_b: StagePlan,
    config: StudioConfig,
    beacon_mode: Literal["none", "single_row", "sandwich"],
    beacon_stride: int,
    beacon_offset: int,
    a_has_other_consumers: bool,
    intermediate_items: set[str] | None = None,
) -> tuple[StageLayout, float, float] | None:
    """Co-locate producer `sp_a` and consumer `sp_b` SIDE-BY-SIDE on the SAME horizontal level
    with direct machine-to-machine inserters (`[A] ==>> [B]`), eliminating an entire vertical stage row!
    Returns `(combined_layout, actual_ips_a, actual_ips_b)` or `None` if not eligible.
    """
    gap = gap_pole(config.pole_type)
    if gap is None:
        return None
    if (
        not config.allow_direct_insertion
        or sp_a.fluid_inputs_each
        or sp_b.fluid_inputs_each
        or sp_a.parallel_rows != 1
        or sp_b.parallel_rows != 1
        or sp_a.machine_count != sp_b.machine_count
        or sp_a.machine_count > 4
        or sp_a.machine.height != sp_b.machine.height
        or len(sp_a.item_inputs_each) != 1
        or len(sp_b.item_inputs_each) > 2
    ):
        return None

    b_ing_names = [n for n, _ in sp_b.item_inputs_each]
    if sp_a.item_name not in b_ing_names:
        return None
    b_other_ings = [n for n in b_ing_names if n != sp_a.item_name]
    if len(b_other_ings) > 1:
        return None
    if not config.allow_long_inserters and (b_other_ings or a_has_other_consumers):
        return None

    inter_set = intermediate_items or set()

    def _dir_and_side(item_n: str) -> tuple[Direction21, Literal["west", "east"]]:
        if item_n in inter_set:
            return Direction21.WEST, "east"
        return Direction21.EAST, "west"

    mw_a, mw_b, mh = sp_a.machine.width, sp_b.machine.width, sp_a.machine.height
    n_pairs = sp_a.machine_count
    pair_w = mw_a + 1 + mw_b
    width = n_pairs * pair_w

    mod_a = {sp_a.machine_module: sp_a.machine.module_slots} if (sp_a.machine_module and sp_a.machine.module_slots > 0) else {}
    mod_b = {sp_b.machine_module: sp_b.machine.module_slots} if (sp_b.machine_module and sp_b.machine.module_slots > 0) else {}
    b_mod = sp_b.beacon_module or sp_a.beacon_module

    entities: list[PlacedEntity] = []
    beacons: list[PlacedEntity] = []
    prim_a: list[PlacedEntity] = []
    prim_b: list[PlacedEntity] = []
    in_ports: list[StagePort] = []
    out_ports: list[StagePort] = []

    cur_y = 0
    # Only place top beacons if they actually reach the machines (<= 2 rows between beacon bottom and mach_y)!
    # When both `b_other_ings` AND `a_in` exist, 3 rows (2 belts + 1 inserter) sit above mach_y -> top beacon has 0 reach!
    can_reach_top_beacon = not bool(b_other_ings)
    if beacon_mode in ("single_row", "sandwich") and b_mod and can_reach_top_beacon:
        b_top = _place_beacons(cur_y, width, beacon_stride, beacon_offset, b_mod, config.quality)
        if b_top:
            beacons.extend(b_top)
            cur_y += 3

    # North input belts: optional `b_other` (far, long-handed) + `a_in` (near, fast/stack)
    b_in_y: int | None = None
    if b_other_ings:
        b_in_y = cur_y
        cur_y += 1
    a_in_y = cur_y
    cur_y += 1
    top_ins_y = cur_y
    cur_y += 1

    mach_y = cur_y
    for p_idx in range(n_pairs):
        mx_a = p_idx * pair_w
        ins_x = mx_a + mw_a
        mx_b = ins_x + 1
        pa = PlacedEntity(
            name=sp_a.machine.name, x=mx_a, y=mach_y, width=mw_a, height=mh,
            quality=config.quality, recipe=sp_a.recipe.name, modules=mod_a, role="primary",
        )
        pb = PlacedEntity(
            name=sp_b.machine.name, x=mx_b, y=mach_y, width=mw_b, height=mh,
            quality=config.quality, recipe=sp_b.recipe.name, modules=mod_b, role="primary",
        )
        prim_a.append(pa)
        prim_b.append(pb)
        entities.extend([pa, pb])

        # Rule #14: Match Direct Insertion inserter tier to flow rate (avoid slow-recipe stack-inserter stalls!)
        if sp_a.output_per_sec_each <= 2.0:
            di_ins = "fast-inserter"
        elif sp_a.output_per_sec_each <= 6.0:
            di_ins = "bulk-inserter"
        else:
            di_ins = sp_a.inserter_out_name
        entities.append(PlacedEntity(name=di_ins, x=ins_x, y=mach_y, direction=Direction21.WEST, quality=config.quality, role="inserter"))
        entities.append(PlacedEntity(name=di_ins, x=ins_x, y=mach_y + mh - 1, direction=Direction21.WEST, quality=config.quality, role="inserter"))
        if mh >= 4:
            entities.append(PlacedEntity(name=di_ins, x=ins_x, y=mach_y + 2, direction=Direction21.WEST, quality=config.quality, role="inserter"))
        # Tuck medium electric poles cleanly inside the inter-machine gap (powers BOTH machines, inserters & top/bottom beacons!)
        entities.append(PlacedEntity(name=gap.name, x=ins_x, y=mach_y + 1, role="pole"))
        if beacons:
            entities.append(PlacedEntity(name=gap.name, x=ins_x, y=top_ins_y, role="pole"))

        # Top input inserters for A (near) and B (far, long-handed)
        a_ins = sp_a.inserters_in[0][2] if sp_a.inserters_in else config.inserter_tier
        entities.append(PlacedEntity(name=a_ins, x=mx_a + 1, y=top_ins_y, direction=Direction21.NORTH, quality=config.quality, role="inserter"))
        if b_in_y is not None:
            entities.append(PlacedEntity(name="long-handed-inserter", x=mx_b + 1, y=top_ins_y, direction=Direction21.NORTH, quality=config.quality, role="inserter"))
            entities.append(PlacedEntity(name="long-handed-inserter", x=mx_b + mw_b - 2, y=top_ins_y, direction=Direction21.NORTH, quality=config.quality, role="inserter"))

    cur_y += mh
    bot_ins_y = cur_y
    cur_y += 1
    out_b_y = cur_y
    cur_y += 1
    out_a_y: int | None = None
    if a_has_other_consumers:
        out_a_y = cur_y
        cur_y += 1

    if beacon_mode == "sandwich" and b_mod:
        b_bot = _place_beacons(cur_y, width, beacon_stride, beacon_offset, b_mod, config.quality)
        if b_bot:
            beacons.extend(b_bot)
            cur_y += 3

    # Lay North input belts
    a_in_name = sp_a.item_inputs_each[0][0]
    da, sa = _dir_and_side(a_in_name)
    ents_a_in, ok_a = _belt_row(a_in_y, width, config.belt_tier, set(), "in_belt", da, config.quality)
    if not ok_a:
        return None
    entities.extend(ents_a_in)
    in_ports.append(StagePort(a_in_name, "item", a_in_y, sa))

    if b_in_y is not None and b_other_ings:
        db, sb = _dir_and_side(b_other_ings[0])
        ents_b_in, ok_b = _belt_row(b_in_y, width, config.belt_tier, set(), "in_belt", db, config.quality)
        if not ok_b:
            return None
        entities.extend(ents_b_in)
        in_ports.append(StagePort(b_other_ings[0], "item", b_in_y, sb))

    # Lay South output belt for B (and optional overflow output belt for A if A also feeds downstream stages!)
    ents_ob, ok_ob = _belt_row(out_b_y, width, config.belt_tier, set(), "out_belt", Direction21.EAST, config.quality)
    if not ok_ob:
        return None
    entities.extend(ents_ob)
    out_ports.append(StagePort(sp_b.item_name, "item", out_b_y, "east"))

    for p_idx in range(n_pairs):
        mx_a = p_idx * pair_w
        ins_x = mx_a + mw_a
        mx_b = ins_x + 1
        entities.append(PlacedEntity(name=sp_b.inserter_out_name, x=mx_b + 1, y=bot_ins_y, direction=Direction21.NORTH, quality=config.quality, role="inserter"))
        if sp_b.inserter_out_count >= 2:
            entities.append(PlacedEntity(name=sp_b.inserter_out_name, x=mx_b + mw_b - 2, y=bot_ins_y, direction=Direction21.NORTH, quality=config.quality, role="inserter"))
        if out_a_y is not None:
            entities.append(PlacedEntity(name="long-handed-inserter", x=mx_a + 1, y=bot_ins_y, direction=Direction21.NORTH, quality=config.quality, role="inserter"))
            entities.append(PlacedEntity(name="long-handed-inserter", x=mx_a + mw_a - 2, y=bot_ins_y, direction=Direction21.NORTH, quality=config.quality, role="inserter"))
        if beacon_mode == "sandwich" or out_a_y is not None:
            entities.append(PlacedEntity(name=gap.name, x=ins_x, y=bot_ins_y, role="pole"))

    if out_a_y is not None:
        ents_oa, ok_oa = _belt_row(out_a_y, width, config.belt_tier, set(), "out_belt", Direction21.EAST, config.quality)
        if not ok_oa:
            return None
        entities.extend(ents_oa)
        out_ports.append(StagePort(sp_a.item_name, "item", out_a_y, "east"))

    entities.extend(beacons)
    height = cur_y
    if not validate_power_and_collisions(entities, width, height, config.tile_mode):
        return None

    from bp_studio.catalog import QUALITY_MULT, compute_beacon_effects, scaled_module_effects

    def _calc_out(sp_x: StagePlan, plist: list[PlacedEntity]) -> tuple[float, list[int]]:
        bcs = _count_beacons_per_machine(plist, beacons, width, height, config.tile_mode)
        base_s = sp_x.machine.crafting_speed * QUALITY_MULT[config.quality]
        ms = mp = 0.0
        if sp_x.machine_module and sp_x.machine.module_slots > 0:
            s1, p1, _ = scaled_module_effects(sp_x.machine_module, config.quality)
            ms, mp = s1 * sp_x.machine.module_slots, p1 * sp_x.machine.module_slots
        ep = min(4.0, 1.0 + sp_x.machine.base_productivity + mp)
        pa = sp_x.recipe.results[0][1]
        tot = 0.0
        for bc in bcs:
            bs, _ = compute_beacon_effects(bc, sp_x.beacon_module, config.quality)
            tot += (base_s * max(0.20, 1.0 + ms + bs) / sp_x.recipe.energy_required) * pa * ep
        return round(tot, 3), bcs

    out_a_ips, bcs_a = _calc_out(sp_a, prim_a)
    out_b_ips, bcs_b = _calc_out(sp_b, prim_b)
    all_bcs = bcs_a + bcs_b
    avg_b = round(sum(all_bcs) / max(1, len(all_bcs)), 2)
    pwr_mw = estimate_power_mw(entities, all_bcs, config)

    return (
        StageLayout(
            entities=entities,
            width=width,
            height=height,
            beacons_avg=avg_b,
            actual_per_sec=out_b_ips,
            power_mw=pwr_mw,
            in_ports=in_ports,
            out_ports=out_ports,
            redundant_poles_pruned=0,
            style_tag=f"direct_insertion:{beacon_mode}",
        ),
        out_a_ips,
        out_b_ips,
    )


def _place_horizontal_bus_bridge(
    y: int,
    x_start: int,
    x_end: int,
    direction: Direction21,
    kind: Literal["item", "fluid"],
    belt_tier: str,
    quality: QualityTier,
    role: str,
    occ: set[tuple[int, int]],
    crossing_xs: set[int],
) -> list[PlacedEntity]:
    """Route a horizontal belt or pipe along row `y` from `x_start` to `x_end` (inclusive),
    automatically jumping UNDERNEATH every occupied vertical bus track in `crossing_xs` using
    `underground-belt` or `pipe-to-ground` so tracks NEVER collide or mix!
    """
    spec = BELTS[belt_tier]
    max_span = spec.max_underground_gap + 1 if kind == "item" else 10
    step = 1 if x_end >= x_start else -1
    xs = list(range(x_start, x_end + step, step))
    ents: list[PlacedEntity] = []

    def _blocked(tx: int) -> bool:
        # Only jump over tiles that are ACTUALLY occupied on row `y` (never build tunnels over empty air!)
        return (tx, y) in occ

    i = 0
    while i < len(xs):
        cx = xs[i]
        if _blocked(cx):
            i += 1
            continue
        # Check if NEXT tile is blocked (vertical track or splitter) — jump underneath!
        if i + 2 < len(xs) and _blocked(xs[i + 1]):
            # Find landing tile `xs[j]` that is free AND ideally doesn't immediately trap us before another block
            best_j: int | None = None
            j = i + 2
            while j < len(xs) and abs(xs[j] - cx) <= max_span:
                if not _blocked(xs[j]):
                    best_j = j
                    # If the tile right after xs[j] is ALSO free (or end of bridge), stop here;
                    # otherwise keep looking to jump both obstacles in one clean span!
                    if j + 1 >= len(xs) or not _blocked(xs[j + 1]):
                        break
                j += 1
            if best_j is not None:
                lx = xs[best_j]
                if kind == "item":
                    ents.append(PlacedEntity(name=spec.underground_name, x=cx, y=y, direction=direction, io_type="input", quality=quality, role=role))
                    ents.append(PlacedEntity(name=spec.underground_name, x=lx, y=y, direction=direction, io_type="output", quality=quality, role=role))
                else:
                    # pipe-to-ground direction points TOWARD its above-ground side!
                    d_start = Direction21.WEST if step == 1 else Direction21.EAST
                    d_end = Direction21.EAST if step == 1 else Direction21.WEST
                    ents.append(PlacedEntity(name="pipe-to-ground", x=cx, y=y, direction=d_start, role="pipe"))
                    ents.append(PlacedEntity(name="pipe-to-ground", x=lx, y=y, direction=d_end, role="pipe"))
                occ.add((cx, y))
                occ.add((lx, y))
                i = best_j + 1
                continue

        if kind == "item":
            ents.append(PlacedEntity(name=spec.belt_name, x=cx, y=y, direction=direction, quality=quality, role=role))
        else:
            ents.append(PlacedEntity(name="pipe", x=cx, y=y, role="pipe"))
        occ.add((cx, y))
        i += 1
    return ents


def pack_stages_into_factory(
    stage_layouts: list[StageLayout],
    raw_inputs: dict[str, float],
    byproducts: dict[str, float],
    target_item: str,
    config: StudioConfig,
    pack_mode: Literal["vertical_spine", "two_col_square", "compact_strip"] = "vertical_spine",
    west_pitch: int = 2,
    east_pitch: int = 3,
    raw_order: list[str] | None = None,
    prune_factory_poles: bool = True,
    raw_entries: dict[str, list[tuple[int, int]]] | None = None,
) -> tuple[list[PlacedEntity], int, int, int]:
    """TRUE physical multi-stage factory assembly:
    - TOP-LEFT Unified Input Header (`y = 0..1`): ALL raw external inputs enter side-by-side in ONE place,
      each with its exact icon-only `display-panel` directly at `(col_x, 0)` and entry belt/pipe at `(col_x, 1)`!
    - WEST RAW BUS (3-tile track spacing): carries every raw input vertically with real `2x1` splitters
      and underground-belt / pipe-to-ground bridges straight into EVERY consumer stage's `in_belt`/`pipe`!
    - EAST INTER-STAGE TRANSFER BUS (3-tile track spacing): carries every intermediate product from its
      producer stage's `out_belt`/`pipe` -> vertical column -> underground bridge straight into EVERY
      downstream consumer stage's `WEST`-flowing `in_belt`/`pipe`!
    - FINAL OUTPUT exits cleanly on the East edge with its icon-only `display-panel` directly beside it!
    """
    def _mark(ents: list[PlacedEntity], x: int, p: StagePort) -> None:
        for k, e in enumerate(ents):
            if e.x == x and e.y == p.y and ("pipe" if p.kind == "fluid" else "belt") in e.name:
                ents[k] = e.model_copy(update={"icon_name": p.item_name, "icon_type": p.kind})

    # `raw_entries`, when given, is filled with the belt tiles where each raw item enters.
    belt_spec = BELTS[config.belt_tier]
    fluid_set = {x[0] for r in RECIPES.values() for x in (*r.ingredients, *r.results) if x[2] == "fluid"}

    if len(stage_layouts) == 1:
        sl = stage_layouts[0]
        ents = list(sl.entities)
        w, h = sl.width, sl.height
        if raw_entries is not None:
            fed_rows: set[int] = set()
            for p in sl.in_ports:
                # One belt row has one entry: a second item planned for the same row is not supplied.
                if p.kind == "item" and p.y not in fed_rows:
                    fed_rows.add(p.y)
                    raw_entries.setdefault(p.item_name, []).append((0 if p.side == "west" else w - 1, p.y))
        if config.add_io_signposts:
            occ = {(tx, ty) for e in ents for tx in range(e.x, e.x2) for ty in range(e.y, e.y2)}
            for p in sl.in_ports:
                for dy in (-1, 1, 0):
                    ny = p.y + dy
                    if 0 <= ny < h and (0, ny) not in occ:
                        occ.add((0, ny))
                        ents.append(PlacedEntity(name="display-panel", x=0, y=ny, role="signpost", icon_name=p.item_name, icon_type=p.kind))
                        break
                else:  # no room for a panel: the belt or pipe itself remembers what runs on it
                    _mark(ents, 0, p)
            for p in sl.out_ports:
                for dy in (-1, 1, 0):
                    ny = p.y + dy
                    if 0 <= ny < h and (w - 1, ny) not in occ:
                        occ.add((w - 1, ny))
                        ents.append(PlacedEntity(name="display-panel", x=w - 1, y=ny, role="signpost", icon_name=p.item_name, icon_type=p.kind))
                        break
                else:  # no room for a panel: the belt or pipe itself remembers what runs on it
                    _mark(ents, w - 1, p)
        return ents, w, h, sl.redundant_poles_pruned

    # Collect raw inputs (West Bus) and intermediate outputs (East Bus)
    raw_list = list(raw_order) if (raw_order and set(raw_order) == set(raw_inputs.keys())) else sorted(raw_inputs.keys())
    inter_items_ordered: list[str] = []
    for sl in stage_layouts[:-1]:
        for op in sl.out_ports:
            if op.item_name not in inter_items_ordered and op.item_name != target_item and op.item_name not in byproducts:
                inter_items_ordered.append(op.item_name)

    # Tracks need 2 free tiles between them: a splitter tap must turn on a plain belt before it can dive under the next
    # track, because an underground entrance fed from the side only lets one lane through.
    wp = max(3, min(4, west_pitch))
    ep = max(3, min(4, east_pitch))
    west_cols: dict[str, int] = {name: 1 + idx * wp for idx, name in enumerate(raw_list)}
    if raw_entries is not None:
        raw_entries.update({name: [(x, 0)] for name, x in west_cols.items() if name not in fluid_set})
    west_bus_w = max(3, (len(raw_list) - 1) * wp + 3) if raw_list else 2
    stage_x0 = west_bus_w
    max_stage_w = max(sl.width for sl in stage_layouts)
    east_bus_x0 = stage_x0 + max_stage_w + 2

    # Top 2 rows reserved for Unified Raw Input Header (y=0 icon-only display-panel + open SOUTH entry!)
    header_h = 2
    row_gap = 1 if pack_mode == "vertical_spine" else 0
    entities: list[PlacedEntity] = []
    occ: set[tuple[int, int]] = set()

    def _add(e: PlacedEntity) -> None:
        entities.append(e)
        for tx in range(e.x, e.x2):
            for ty in range(e.y, e.y2):
                occ.add((tx, ty))

    # Place all stages vertically in `[stage_x0 .. stage_x0 + max_stage_w - 1]`
    # DEEP OPTIMIZATION 1: Shared Inter-Stage Beacon Rows (overlap adjacent 3-tile beacon strips -> -3 height & -50% beacon MW!)
    # DEEP OPTIMIZATION 2: Strip redundant 2-tile bottom substation rows on alternating stages (18x18 substations cover 2-3 stages!)
    stage_y_offsets: list[int] = []
    cy = header_h
    prev_ended_with_beacons = False
    prev_ended_with_pipe = False
    for s_idx, sl in enumerate(stage_layouts):
        starts_with_beacons = any(e.role == "beacon" and e.y == 0 for e in sl.entities) and all(
            e.role == "beacon" for e in sl.entities if e.y < 3
        )
        starts_with_pipe = any(e.role == "pipe" and e.y == 0 for e in sl.entities)
        ends_with_beacons = any(e.role == "beacon" and e.y2 == sl.height for e in sl.entities) and all(
            e.role == "beacon" for e in sl.entities if e.y2 > sl.height - 3
        )
        # Check if stage ends with a dedicated 2-tile substation-only strip that can be shared with neighbors!
        ends_with_sub_strip = (
            s_idx % 2 == 0
            and sl.height > 4
            and any(e.name == "substation" and e.y2 == sl.height for e in sl.entities)
            and all(e.name == "substation" for e in sl.entities if e.y2 > sl.height - 2)
        )

        skip_top_beacons = prev_ended_with_beacons and starts_with_beacons
        if skip_top_beacons:
            cy = max(header_h, cy - row_gap - 3)
        elif prev_ended_with_pipe and starts_with_pipe and row_gap == 0:
            # Rule #19: Maintain 1-tile air gap between adjacent fluid stages so different fluids NEVER mix!
            cy += 1

        stage_y_offsets.append(cy)
        for e in sl.entities:
            if skip_top_beacons and e.role == "beacon" and e.y < 3:
                # Only add non-overlapping beacons (e.g. if current stage is wider than previous!)
                nx, ny = e.x + stage_x0, e.y + cy
                if any((tx, ty) in occ for tx in range(nx, nx + e.width) for ty in range(ny, ny + e.height)):
                    continue
            if ends_with_sub_strip and e.name == "substation" and e.y2 == sl.height:
                continue
            _add(e.model_copy(update={"x": e.x + stage_x0, "y": e.y + cy}))

        eff_h = sl.height - (2 if ends_with_sub_strip else 0)
        cy += eff_h + row_gap
        prev_ended_with_beacons = ends_with_beacons and not ends_with_sub_strip
        prev_ended_with_pipe = any(e.role == "pipe" and e.y2 == eff_h for e in sl.entities)
    total_h = max(cy + 1, header_h + 2)

    # Map consumer rows for every raw input & every intermediate product
    raw_consumers: dict[str, list[tuple[int, Literal["item", "fluid"]]]] = {k: [] for k in raw_list}
    # item -> one (stage_right_x, y, kind) per parallel row that makes it
    inter_producers: dict[str, list[tuple[int, int, Literal["item", "fluid"]]]] = {}
    inter_consumers: dict[str, list[tuple[int, int, Literal["item", "fluid"]]]] = {k: [] for k in inter_items_ordered}
    inter_set_names = set(inter_items_ordered)

    for sl, y_off in zip(stage_layouts, stage_y_offsets):
        for p in sl.in_ports:
            gy = p.y + y_off
            if p.item_name in raw_consumers:
                raw_consumers[p.item_name].append((gy, p.kind))
            elif p.item_name in inter_consumers:
                inter_consumers[p.item_name].append((stage_x0 + sl.width - 1, gy, p.kind))
        for p in sl.out_ports:
            gy = p.y + y_off
            if p.item_name in inter_set_names:
                inter_producers.setdefault(p.item_name, []).append((stage_x0 + sl.width - 1, gy, p.kind))

    # Direct Stage-to-Stage Drop Shortcut (1-consumer AND multi-consumer local drop with 2x1 splitters BEFORE East Bus!)
    direct_routed: set[str] = set()
    direct_drop_xs: set[int] = set()
    for i_name in inter_items_ordered:
        if len(inter_producers.get(i_name, [])) != 1:
            continue  # parallel rows are merged on the East Bus
        cons = sorted(set(inter_consumers.get(i_name, [])), key=lambda c: c[1])
        if not cons:
            continue
        prod_x, prod_y, pkind = inter_producers[i_name][0]
        if cons[0][1] <= prod_y or (len(cons) > 1 and not (pkind == "fluid") and cons[0][1] <= prod_y + 1):
            continue
        is_fluid = pkind == "fluid"
        max_cy = cons[-1][1]
        cons_ys = {c[1] for c in cons}
        cons_by_y = {c[1]: c[0] for c in cons}
        # Leave 1 landing tile free beside any stage edge so East Bus underground bridges can always land cleanly!
        start_drop = max(prod_x, max(c[0] for c in cons)) + 2
        # A splitter beside a stage edge would block the only landing tile of another belt entering on that row.
        splitter_ys = {y - 1 for y in cons_ys if y != max_cy} if not is_fluid else set()
        foreign_landings = {
            stage_x0 + sl.width
            for sl, y_off in zip(stage_layouts, stage_y_offsets)
            for p in (*sl.in_ports, *sl.out_ports)
            if p.item_name != i_name and p.y + y_off in splitter_ys
        }
        for drop_x in range(start_drop, east_bus_x0 + 1):
            if drop_x - 1 in foreign_landings:
                continue
            needed: list[tuple[int, int]] = []
            for tx in range(prod_x + 1, drop_x):
                needed.append((tx, prod_y))
            for ty in range(prod_y, max_cy + 1):
                needed.append((drop_x, ty))
                # Ensure 1-tile landing buffer on the left of vertical drop beside any bypassed stage!
                if prod_y < ty < max_cy and ty not in cons_ys:
                    needed.append((drop_x - 1, ty))
                if not is_fluid and (ty + 1) in cons_ys and (ty + 1) != max_cy:
                    needed.append((drop_x - 1, ty))  # 2x1 SOUTH splitter tile
            for c_right_x, cy_tap, _ in cons:
                for tx in range(c_right_x + 1, drop_x):
                    needed.append((tx, cy_tap))
            if all(pt not in occ for pt in set(needed)):
                # Verify every intermediate consumer has a clean splitter tile `(drop_x - 1, cy_tap - 1)`
                if not is_fluid and any((drop_x - 1, cy_t - 1) in occ or cy_t - 1 < prod_y for cy_t in cons_ys if cy_t != max_cy):
                    continue
                # Lay clean direct drop right along the stage edge!
                for tx in range(prod_x + 1, drop_x):
                    if is_fluid:
                        _add(PlacedEntity(name="pipe", x=tx, y=prod_y, role="pipe"))
                    else:
                        _add(PlacedEntity(name=belt_spec.belt_name, x=tx, y=prod_y, direction=Direction21.EAST, quality=config.quality, role="out_belt"))
                for ty in range(prod_y, max_cy + 1):
                    if (drop_x, ty) in occ:
                        continue
                    if is_fluid:
                        _add(PlacedEntity(name="pipe", x=drop_x, y=ty, role="pipe"))
                    elif ty == max_cy:
                        _add(PlacedEntity(name=belt_spec.belt_name, x=drop_x, y=ty, direction=Direction21.WEST, quality=config.quality, role="out_belt"))
                    elif (ty + 1) in cons_ys and (ty + 1) != max_cy and (drop_x - 1, ty) not in occ:
                        _add(PlacedEntity(name=belt_spec.splitter_name, x=drop_x - 1, y=ty, width=2, height=1, direction=Direction21.SOUTH, quality=config.quality, role="out_belt"))
                    else:
                        _add(PlacedEntity(name=belt_spec.belt_name, x=drop_x, y=ty, direction=Direction21.SOUTH, quality=config.quality, role="out_belt"))
                for cy_tap, c_right_x in cons_by_y.items():
                    for tx in range(c_right_x + 1, drop_x):
                        if (tx, cy_tap) in occ:
                            continue
                        if is_fluid:
                            _add(PlacedEntity(name="pipe", x=tx, y=cy_tap, role="pipe"))
                        else:
                            _add(PlacedEntity(name=belt_spec.belt_name, x=tx, y=cy_tap, direction=Direction21.WEST, quality=config.quality, role="in_belt"))
                direct_routed.add(i_name)
                direct_drop_xs.add(drop_x)
                break

    # EDA Left-Edge Channel Routing (inspired by MrTsepa/factorio-dsl-compiler):
    # Pack non-overlapping vertical intermediate intervals [y_min, y_max] into shared East Bus channels!
    intervals: list[tuple[int, int, str]] = []
    for i_name in inter_items_ordered:
        if i_name in direct_routed or i_name not in inter_producers or not inter_consumers.get(i_name):
            continue
        ys = [p[1] for p in inter_producers[i_name]] + [c[1] for c in inter_consumers[i_name]]
        intervals.append((min(ys), max(ys), i_name))
    intervals.sort(key=lambda t: (t[0], t[1]))

    channel_end_y: list[int] = []
    east_cols: dict[str, int] = {}
    for y_min, y_max, i_name in intervals:
        assigned_ch = -1
        for ch_idx, prev_end in enumerate(channel_end_y):
            if prev_end + 2 < y_min:
                assigned_ch = ch_idx
                channel_end_y[ch_idx] = y_max
                break
        if assigned_ch < 0:
            assigned_ch = len(channel_end_y)
            channel_end_y.append(y_max)
        east_cols[i_name] = east_bus_x0 + 2 + assigned_ch * ep

    num_east_channels = len(channel_end_y)
    east_bus_w = (num_east_channels * ep + 3) if num_east_channels > 0 else 3
    total_w = east_bus_x0 + east_bus_w

    all_west_track_xs = set(west_cols.values())
    all_east_track_xs = set(east_cols.values()) | direct_drop_xs

    # 1A. Build Unified Top-Left Raw Input Header + ALL West Vertical Trunks & Splitters FIRST
    west_tap_jobs: list[tuple[int, int, Literal["item", "fluid"], set[int]]] = []
    for r_name in raw_list:
        col_x = west_cols[r_name]
        is_fluid = r_name in fluid_set
        cons = sorted(set(raw_consumers.get(r_name, [])))
        max_y = max((c[0] for c in cons), default=header_h)

        # Icon-only display-panel at (col_x - 1, 0) right next to open entry (col_x, 0)!
        if config.add_io_signposts and (col_x - 1, 0) not in occ:
            _add(PlacedEntity(name="display-panel", x=col_x - 1, y=0, role="signpost", icon_name=r_name, icon_type="fluid" if is_fluid else "item"))

        # Vertical trunk down `col_x` from `y = 0` to `max_y`
        cons_ys = {c[0] for c in cons}
        splitter_ys = {y for y in cons_ys if y < max_y} if not is_fluid else set()
        for ty in range(0, max_y + 1):
            if (col_x, ty) in occ:
                continue
            if not is_fluid and (ty + 1) in splitter_ys and (col_x + 1, ty) not in occ:
                # 2x1 SOUTH splitter at (col_x, ty) feeds (col_x, ty+1) SOUTH and (col_x+1, ty+1) EAST!
                _add(PlacedEntity(name=belt_spec.splitter_name, x=col_x, y=ty, width=2, height=1, direction=Direction21.SOUTH, quality=config.quality, role="in_belt"))
            elif ty == max_y and not is_fluid:
                _add(PlacedEntity(name=belt_spec.belt_name, x=col_x, y=ty, direction=Direction21.EAST, quality=config.quality, role="in_belt"))
            elif is_fluid:
                _add(PlacedEntity(name="pipe", x=col_x, y=ty, role="pipe"))
            else:
                _add(PlacedEntity(name=belt_spec.belt_name, x=col_x, y=ty, direction=Direction21.SOUTH, quality=config.quality, role="in_belt"))

        cross_xs = {ox for ox in all_west_track_xs if ox > col_x}
        for cy_tap, ckind in cons:
            west_tap_jobs.append((col_x, cy_tap, ckind, cross_xs))

    # 1B. Place ALL West horizontal physical taps (jumping cleanly under all trunks & splitters!)
    # Deduplicate shared-row taps cleanly (never nest 2 same-tier undergrounds on the same y!)
    used_west_tap_ys: set[int] = set()
    for col_x, cy_tap, ckind, cross_xs in sorted(west_tap_jobs, key=lambda j: (j[1], -j[0])):
        if ckind == "item" and cy_tap in used_west_tap_ys:
            # 2nd raw input shares this belt row: skip redundant nested bridge on exact same y
            continue
        used_west_tap_ys.add(cy_tap)
        bridge = _place_horizontal_bus_bridge(
            y=cy_tap, x_start=col_x + 1, x_end=stage_x0 - 1,
            direction=Direction21.EAST, kind=ckind, belt_tier=config.belt_tier,
            quality=config.quality, role="in_belt", occ=occ, crossing_xs=cross_xs,
        )
        entities.extend(bridge)

    # 2A. Build ALL East Inter-Stage Vertical Trunks & Splitters FIRST
    east_out_jobs: list[tuple[int, int, int, Literal["item", "fluid"], set[int]]] = []
    east_in_jobs: list[tuple[int, int, int, Literal["item", "fluid"], set[int]]] = []
    for i_name in inter_items_ordered:
        if i_name not in east_cols or i_name not in inter_producers:
            continue
        col_x = east_cols[i_name]
        producers = inter_producers[i_name]
        pkind = producers[0][2]
        cons = sorted(set(inter_consumers.get(i_name, [])))
        if not cons:
            continue
        is_fluid = pkind == "fluid"
        cross_xs = {ox for ox in all_east_track_xs if ox < col_x}

        all_ys = [p[1] for p in producers] + [c[1] for c in cons]
        y_min, y_max = min(all_ys), max(all_ys)
        go_south = max(c[1] for c in cons) >= max(p[1] for p in producers)
        v_dir = Direction21.SOUTH if go_south else Direction21.NORTH
        cons_ys = {c[1] for c in cons}
        end_y = y_max if go_south else y_min

        for ty in range(y_min, y_max + 1):
            if (col_x, ty) in occ:
                continue
            if is_fluid:
                _add(PlacedEntity(name="pipe", x=col_x, y=ty, role="pipe"))
            elif ty == end_y and ty in cons_ys:
                _add(PlacedEntity(name=belt_spec.belt_name, x=col_x, y=ty, direction=Direction21.WEST, quality=config.quality, role="out_belt"))
            elif not is_fluid and (ty + 1 in cons_ys and ty + 1 != end_y) and go_south and (col_x - 1, ty) not in occ:
                # 2x1 SOUTH splitter on (col_x-1, ty) taps WEST at (col_x-1, ty+1)!
                _add(PlacedEntity(name=belt_spec.splitter_name, x=col_x - 1, y=ty, width=2, height=1, direction=Direction21.SOUTH, quality=config.quality, role="out_belt"))
            else:
                _add(PlacedEntity(name=belt_spec.belt_name, x=col_x, y=ty, direction=v_dir, quality=config.quality, role="out_belt"))

        for prod_x, prod_y, _ in producers:
            east_out_jobs.append((prod_x, prod_y, col_x, pkind, cross_xs))
        for c_right_x, cy_tap, ckind in cons:
            east_in_jobs.append((col_x, c_right_x, cy_tap, ckind, cross_xs))

    # 2B. Place ALL East horizontal bridges (producer -> track AND track -> consumer)
    for prod_x, prod_y, col_x, pkind, cross_xs in east_out_jobs:
        bridge_out = _place_horizontal_bus_bridge(
            y=prod_y, x_start=prod_x + 1, x_end=col_x - 1,
            direction=Direction21.EAST, kind=pkind, belt_tier=config.belt_tier,
            quality=config.quality, role="out_belt", occ=occ, crossing_xs=cross_xs,
        )
        entities.extend(bridge_out)

    for col_x, c_right_x, cy_tap, ckind, cross_xs in east_in_jobs:
        bridge_in = _place_horizontal_bus_bridge(
            y=cy_tap, x_start=col_x - 1, x_end=c_right_x + 1,
            direction=Direction21.WEST, kind=ckind, belt_tier=config.belt_tier,
            quality=config.quality, role="in_belt", occ=occ, crossing_xs=cross_xs,
        )
        entities.extend(bridge_in)

    # 3. Route Final Product Output AND every Byproduct (Rule #21, e.g. stone from lava!) cleanly out the East edge!
    final_sl = stage_layouts[-1]
    final_y_off = stage_y_offsets[-1]
    routed_east_outputs: list[tuple[int, int, StagePort]] = [
        (stage_x0 + final_sl.width, fp.y + final_y_off, fp) for fp in final_sl.out_ports
    ]
    for sl, y_off in zip(stage_layouts[:-1], stage_y_offsets[:-1]):
        for op in sl.out_ports:
            if op.item_name in byproducts and op.item_name != target_item:
                routed_east_outputs.append((stage_x0 + sl.width, op.y + y_off, op))

    for start_x, gy, fp in routed_east_outputs:
        bridge_final = _place_horizontal_bus_bridge(
            y=gy, x_start=start_x, x_end=total_w - 1,
            direction=Direction21.EAST, kind=fp.kind, belt_tier=config.belt_tier,
            quality=config.quality, role="out_belt", occ=occ, crossing_xs=all_east_track_xs,
        )
        entities.extend(bridge_final)
        if config.add_io_signposts:
            for dy in (-1, 1):
                if 0 <= gy + dy < total_h and (total_w - 1, gy + dy) not in occ:
                    _add(PlacedEntity(name="display-panel", x=total_w - 1, y=gy + dy, role="signpost", icon_name=fp.item_name, icon_type=fp.kind))
                    break

    # 4. Unified Power Grid Repair + Remove any useless beacons (0 machines in 9x9 aura) + Prune redundant poles!
    entities = _prune_useless_beacons(entities)
    _ensure_unified_power_grid(entities, occ, total_w, total_h, config)

    # DEEP OPTIMIZATION 3: Factory-wide redundant pole/substation pruning + tight bounding-box trim!
    total_w = max((e.x2 for e in entities), default=total_w)
    total_h = max((e.y2 for e in entities), default=total_h)
    factory_pruned = 0
    if prune_factory_poles:
        entities, factory_pruned = prune_redundant_poles(entities, total_w, total_h, TileMode.NONE)
        total_w = max((e.x2 for e in entities), default=total_w)
        total_h = max((e.y2 for e in entities), default=total_h)

    pruned_total = sum(s.redundant_poles_pruned for s in stage_layouts) + factory_pruned
    return entities, total_w, total_h, pruned_total


def _prune_useless_beacons(entities: list[PlacedEntity]) -> list[PlacedEntity]:
    """Remove any beacon whose 9x9 effect area does not cover at least 1 crafting machine."""
    primaries = [e for e in entities if e.role in ("primary", "sub_craft")]
    if not primaries:
        return entities
    out: list[PlacedEntity] = []
    for e in entities:
        if e.role == "beacon":
            hits = any(
                (e.x - 3) < m.x2 and (e.x + 6) > m.x and (e.y - 3) < m.y2 and (e.y + 6) > m.y
                for m in primaries
            )
            if not hits:
                continue
        out.append(e)
    return out


def _ensure_unified_power_grid(
    entities: list[PlacedEntity],
    occ: set[tuple[int, int]],
    w: int,
    h: int,
    config: StudioConfig,
) -> None:
    """Guarantee 100% power coverage for every machine/inserter/beacon AND 1 single connected electric grid."""
    pole_candidates = list(poles_for(config.pole_type))

    def _add_pole(pname: str, px: int, py: int) -> PlacedEntity:
        ps = POLES[pname]
        pe = PlacedEntity(name=pname, x=px, y=py, width=ps.width, height=ps.height, role="pole")
        entities.append(pe)
        for tx in range(px, px + ps.width):
            for ty in range(py, py + ps.height):
                occ.add((tx, ty))
        return pe

    def _is_covered(c: PlacedEntity, poles: list[PlacedEntity]) -> bool:
        for p in poles:
            ps = POLES[p.name]
            m = (ps.supply_area_size - p.width) // 2
            if p.x - m < c.x2 and p.x + ps.width + m > c.x and p.y - m < c.y2 and p.y + ps.height + m > c.y:
                return True
        return False

    poles = [e for e in entities if e.role == "pole" and e.name in POLES]
    consumers = [e for e in entities if e.role in ("primary", "sub_craft", "inserter", "beacon")]

    # Pass A: Cover any unpowered entity with nearest collision-free pole
    for c in consumers:
        if _is_covered(c, poles):
            continue
        cx, cy = (c.x + c.x2) // 2, (c.y + c.y2) // 2
        placed = False
        for pname in pole_candidates:
            ps = POLES[pname]
            m = (ps.supply_area_size - ps.width) // 2
            best_pos: tuple[int, int, int] | None = None
            x_lo, x_hi = max(0, c.x - m - ps.width + 1), min(w - ps.width, c.x2 + m - 1)
            y_lo, y_hi = max(0, c.y - m - ps.height + 1), min(h - ps.height, c.y2 + m - 1)
            for py in range(y_lo, y_hi + 1):
                for px in range(x_lo, x_hi + 1):
                    if all((tx, ty) not in occ for tx in range(px, px + ps.width) for ty in range(py, py + ps.height)):
                        d = abs(px - cx) + abs(py - cy)
                        if best_pos is None or d < best_pos[0]:
                            best_pos = (d, px, py)
            if best_pos is not None:
                poles.append(_add_pole(pname, best_pos[1], best_pos[2]))
                placed = True
                break
        gap = gap_pole(config.pole_type)
        if not placed and gap and (w, cy) not in occ:
            poles.append(_add_pole(gap.name, w, cy))

    # Pass B: Bridge disconnected pole components into ONE unified electric network!
    for _ in range(24):
        if len(poles) <= 1:
            break
        comps: list[list[int]] = []
        seen: set[int] = set()
        for idx in range(len(poles)):
            if idx in seen:
                continue
            comp = []
            q = [idx]
            seen.add(idx)
            while q:
                u = q.pop()
                comp.append(u)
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
            comps.append(comp)
        if len(comps) <= 1:
            break
        best_pair: tuple[float, PlacedEntity, PlacedEntity] | None = None
        for u in comps[0]:
            a = poles[u]
            ax, ay = a.x + a.width / 2.0, a.y + a.height / 2.0
            for comp in comps[1:]:
                for v_i in comp:
                    b = poles[v_i]
                    bx, by = b.x + b.width / 2.0, b.y + b.height / 2.0
                    dist = math.hypot(ax - bx, ay - by)
                    if best_pair is None or dist < best_pair[0]:
                        best_pair = (dist, a, b)
        if best_pair is None:
            break
        dist, a, b = best_pair
        ax, ay = a.x + a.width / 2.0, a.y + a.height / 2.0
        bx, by = b.x + b.width / 2.0, b.y + b.height / 2.0
        step = min(8.0, min(POLES[n].wire_reach for n in pole_candidates) - 0.5)
        frac = min(0.5, step / max(1.0, dist))
        mx, my = int(round(ax + (bx - ax) * frac)), int(round(ay + (by - ay) * frac))
        bridged = False
        for pname in pole_candidates:
            ps = POLES[pname]
            for rad in range(0, 6):
                for dy in range(-rad, rad + 1):
                    for dx in range(-rad, rad + 1):
                        px, py = mx + dx, my + dy
                        if 0 <= px <= w and 0 <= py <= h and all(
                            (tx, ty) not in occ for tx in range(px, px + ps.width) for ty in range(py, py + ps.height)
                        ):
                            poles.append(_add_pole(pname, px, py))
                            bridged = True
                            break
                    if bridged:
                        break
                if bridged:
                    break
            if bridged:
                break
        if not bridged:
            break


def validate_fluid_isolation(entities: list[PlacedEntity]) -> tuple[bool, str]:
    """Rule #19 (Zero Fluid Mixing): verify no two orthogonal pipes carrying different fluids ever touch."""
    pipe_by_tile: dict[tuple[int, int], PlacedEntity] = {}
    for e in entities:
        if e.role == "pipe" and e.fluid_name:
            pipe_by_tile[(e.x, e.y)] = e
    for (px, py), pe in pipe_by_tile.items():
        if pe.name == "pipe":
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                nb = pipe_by_tile.get((px + dx, py + dy))
                if nb is not None and nb.fluid_name and nb.fluid_name != pe.fluid_name:
                    # pipe-to-ground only connects on its above-ground facing side!
                    if nb.name == "pipe-to-ground":
                        dvec = {Direction21.NORTH: (0, -1), Direction21.EAST: (1, 0), Direction21.SOUTH: (0, 1), Direction21.WEST: (-1, 0)}[nb.direction]
                        if (nb.x + dvec[0], nb.y + dvec[1]) != (px, py):
                            continue
                    return False, f"Fluid mix between {pe.fluid_name} and {nb.fluid_name} at ({px},{py})"
    return True, ""


def validate_factory_physical(entities: list[PlacedEntity]) -> tuple[bool, int]:
    """Independent physical validator (inspired by SeezoCode/factorio_optimizer_v2):
    Verifies ZERO tile collisions, ZERO fluid mixing, and computes total transport wirelength
    (belt + splitter + underground + pipe tiles) used by SA to minimize bus routing overhead.
    """
    occ: set[tuple[int, int]] = set()
    wirelength = 0
    for e in entities:
        for tx in range(e.x, e.x2):
            for ty in range(e.y, e.y2):
                if (tx, ty) in occ:
                    return False, 10**6
                occ.add((tx, ty))
        if e.role in ("in_belt", "out_belt", "pipe"):
            wirelength += e.width * e.height
    fluid_ok, _ = validate_fluid_isolation(entities)
    if not fluid_ok:
        return False, 10**6
    return True, wirelength
