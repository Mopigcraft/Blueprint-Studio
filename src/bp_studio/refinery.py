"""3-product oil refinery rows for `advanced-oil-processing`.

One row of oil refineries facing NORTH (5x5 at y=0..4, pitch 6):
  - North (y=-5..-1): 3 independent output pipes on the East edge
    - y=-5: petroleum-gas bus (riser at x+4 via pipe-to-ground under y=-3)
    - y=-3: light-oil bus (riser at x+2)
    - y=-1: heavy-oil bus (pipe at x+0, pipe-to-ground jumping over x+2 and x+4)
  - South (y=5..6): 2 independent input pipes on the West edge
    - y=5: water bus (pipe at x+1, pipe-to-ground jumping over x+3)
    - y=6: crude-oil bus (pipe at x+3, pipe-to-ground jumping over x+0, x+1, x+5)
  - Optional beacon row at y=7..9 (3x3 beacons every 3 tiles -> 4 beacons per refinery).
  - Full pole coverage via `patterns._power`.

All `pipe-to-ground` entities follow Invariant #3: `direction` points toward the above-ground
open pipe connection, while the underground tunnel goes in the opposite direction `(-dx, -dy)`.
"""

from __future__ import annotations

from dataclasses import replace
import math

from bp_studio.catalog import (
    QUALITY_MULT,
    compute_beacon_effects,
    get_fluidbox_ports,
    made_per_craft,
    resolve_module_preset,
    scaled_module_effects,
)
from bp_studio.models import BeaconStrategy, Direction21, PlacedEntity, StudioConfig
from bp_studio.patterns import _No, _Plan, _power
from bp_studio.pieces import Piece, Port
from bp_studio.planner import StagePlan
from bp_studio.strips import cropped

NORTH, EAST, SOUTH, WEST = (Direction21(d) for d in (0, 4, 8, 12))
PITCH = 6  # 5-tile refinery + 1-tile gap for poles and underground clearances
MOST = 40  # max refineries per row so pipeline length stays well below 320 tiles
BEACONS_PER_REFINERY = 4  # single South beacon row at y=7 spaced every 3 tiles


def is_refinery_recipe(recipe_name: str) -> bool:
    return recipe_name == "advanced-oil-processing"


def _rate_per_refinery(s: StagePlan, cfg: StudioConfig, n_beacons: int) -> float:
    """Heavy-oil/s (first result of advanced-oil-processing) from one refinery with `n_beacons`."""
    m_mod, b_mod, allow_b = resolve_module_preset(cfg.module_preset, s.recipe, s.machine, s.recipe.name in cfg.speed_recipes)
    base_spd = s.machine.crafting_speed * QUALITY_MULT[cfg.quality]
    m_spd = m_prod = 0.0
    if m_mod and s.machine.module_slots > 0:
        s1, p1, _ = scaled_module_effects(m_mod, cfg.quality)
        m_spd, m_prod = s1 * s.machine.module_slots, p1 * s.machine.module_slots
    b_spd = compute_beacon_effects(n_beacons, b_mod, cfg.quality)[0] if (n_beacons > 0 and allow_b and b_mod) else 0.0
    eff_spd = base_spd * max(0.20, 1.0 + m_spd + b_spd)
    eff_prod = min(4.0, 1.0 + s.machine.base_productivity + m_prod)
    crafts_s = eff_spd / s.recipe.energy_required
    return crafts_s * made_per_craft(s.recipe, s.recipe.results[0][0], eff_prod)


def _build_row(s: StagePlan, cfg: StudioConfig, count: int, with_beacons: bool) -> Piece | None:
    """Build a single row of `count` refineries, optionally with a South beacon row."""
    if count <= 0 or count > MOST:
        return None
    if [p[:2] for p in get_fluidbox_ports(s.machine.name, 0, 0, NORTH.value, "input")] != [(1, 5), (3, 5)]:
        return None
    if [p[:2] for p in get_fluidbox_ports(s.machine.name, 0, 0, NORTH.value, "output")] != [(0, -1), (2, -1), (4, -1)]:
        return None

    heavy, light, gas = (n for n, _, _ in s.recipe.results)
    m_mod, b_mod, allow_b = resolve_module_preset(cfg.module_preset, s.recipe, s.machine, s.recipe.name in cfg.speed_recipes)
    use_beacons = with_beacons and allow_b and bool(b_mod)
    modules = {m_mod: s.machine.module_slots} if m_mod and s.machine.module_slots else {}
    b_modules = {b_mod: 2} if use_beacons else {}

    # Beacon x-coordinates: -3, 0, 3, ..., 6*(count-1) + 6 -> every refinery gets 4 beacons
    beacon_xs = list(range(-3, PITCH * (count - 1) + 7, 3)) if use_beacons else []
    start_x = min(-1, beacon_xs[0]) if beacon_xs else -1
    end_x = max(PITCH * count - 1, beacon_xs[-1] + 2) if beacon_xs else PITCH * count - 1

    plan = _Plan()

    def pipe(x: int, y: int, fluid: str) -> None:
        plan.entities.append(PlacedEntity(name="pipe", x=x, y=y, role="pipe", fluid_name=fluid))

    def under(x: int, y: int, way: Direction21, fluid: str) -> None:
        plan.entities.append(PlacedEntity(name="pipe-to-ground", x=x, y=y, direction=way, role="pipe", fluid_name=fluid))

    # 1. Refineries + per-refinery risers
    for k in range(count):
        x = PITCH * k
        plan.entities.append(PlacedEntity(
            name=s.machine.name, x=x, y=0, width=5, height=5,
            direction=NORTH, quality=cfg.quality, recipe=s.recipe.name,
            modules=modules, role="primary",
        ))
        # North outputs
        pipe(x + 0, -1, heavy)
        under(x + 1, -1, WEST, heavy)
        under(x + 5, -1, EAST, heavy)

        pipe(x + 2, -1, light)
        pipe(x + 2, -2, light)

        pipe(x + 4, -1, gas)
        under(x + 4, -2, SOUTH, gas)
        under(x + 4, -4, NORTH, gas)

        # South inputs
        pipe(x + 0, 5, "water")
        pipe(x + 1, 5, "water")
        if k < count - 1:
            under(x + 2, 5, WEST, "water")
            under(x + 4, 5, EAST, "water")
            pipe(x + 5, 5, "water")

        pipe(x + 3, 5, "crude-oil")
        pipe(x + 3, 6, "crude-oil")
        under(x + 2, 6, EAST, "crude-oil")
        if k < count - 1:
            under(x + 4, 6, WEST, "crude-oil")

    # 2. West input extensions so both inputs sit on exact West edge `start_x`, separated by 2 tiles vertically
    #    (water at y=4, crude-oil at y=6) so adjacent external infinity-pipes in Factorio never touch/mix!
    pipe(start_x, 4, "water")
    for x in range(start_x, 0):
        pipe(x, 5, "water")
    # crude-oil enters at (start_x, 6) via ptg(WEST) -> tunnels EAST to (2, 6) ptg(EAST) (gap <= 5 <= 10)
    under(start_x, 6, WEST, "crude-oil")

    # 3. East output buses extended to exact East edge `end_x`
    for x in range(PITCH * count, end_x + 1):
        pipe(x, -1, heavy)
    for x in range(2, end_x + 1):
        pipe(x, -3, light)
    for x in range(4, end_x + 1):
        pipe(x, -5, gas)

    # 4. Optional South beacon row at y=7..9
    for bx in beacon_xs:
        plan.entities.append(PlacedEntity(
            name="beacon", x=bx, y=7, width=3, height=3,
            quality=cfg.quality, modules=b_modules, role="beacon",
        ))

    # 5. Full pole coverage (respects cfg.pole_type, including 2x2 substations)
    try:
        _power(plan, cfg)
    except _No:
        if cfg.pole_type != "substation":
            return None
        sub_y = 10 if use_beacons else 7
        sx = max(start_x, 0)
        while True:
            plan.entities.append(PlacedEntity(name="substation", x=sx, y=sub_y, width=2, height=2, role="pole"))
            if sx + 10 >= end_x:
                break
            sx += 18

    # If poles expanded left or right of [start_x, end_x], extend the I/O pipes without mixing water (y=5) and crude-oil (y=6)
    min_x = min(e.x for e in plan.entities)
    max_x = max(e.x2 for e in plan.entities) - 1
    if min_x < start_x:
        plan.entities = [e for e in plan.entities if not (e.x == start_x and e.y == 4 and e.name == "pipe")]
        pipe(min_x, 4, "water")
        for x in range(min_x, start_x):
            pipe(x, 5, "water")
        # Move the crude-oil West entry ptg(WEST) to min_x (tunnel still reaches (2, 6) since 2 - min_x <= 10)
        plan.entities = [e for e in plan.entities if not (e.x == start_x and e.y == 6 and e.name == "pipe-to-ground")]
        under(min_x, 6, WEST, "crude-oil")
        start_x = min_x
    if max_x > end_x:
        for x in range(end_x + 1, max_x + 1):
            pipe(x, -1, heavy)
            pipe(x, -3, light)
            pipe(x, -5, gas)
        end_x = max_x

    inputs = [
        Port("water", "fluid", (start_x, 4), EAST.value, False),
        Port("crude-oil", "fluid", (start_x, 6), WEST.value, False),
    ]
    outputs = [
        Port(heavy, "fluid", (end_x, -1), EAST.value, False),
        Port(light, "fluid", (end_x, -3), EAST.value, False),
        Port(gas, "fluid", (end_x, -5), EAST.value, False),
    ]
    return cropped(plan.entities, inputs, outputs)


def _stack_rows(row: Piece, rows: int) -> Piece:
    """Stack `rows` identical refinery rows vertically with 1-tile vertical separation to prevent fluid mixing."""
    if rows <= 1:
        return row
    step_y = row.height + 1  # 1-tile gap guarantees petroleum-gas (top) never touches beacons/crude-oil (bottom)
    entities: list[PlacedEntity] = []
    inputs: list[Port] = []
    outputs: list[Port] = []
    for r in range(rows):
        dy = r * step_y
        entities.extend(e.model_copy(update={"y": e.y + dy}) for e in row.entities)
        inputs.extend(replace(p, tile=(p.tile[0], p.tile[1] + dy)) for p in row.inputs)
        outputs.extend(replace(p, tile=(p.tile[0], p.tile[1] + dy)) for p in row.outputs)
    return Piece(entities=entities, width=row.width, height=rows * step_y - 1, inputs=inputs, outputs=outputs)


def refinery_pieces(s: StagePlan, cfg: StudioConfig) -> list[Piece]:
    """Generate 3-product refinery pieces for `advanced-oil-processing` (with and/or without beacons)."""
    if not is_refinery_recipe(s.recipe.name):
        return []
    m_mod, b_mod, allow_b = resolve_module_preset(cfg.module_preset, s.recipe, s.machine, s.recipe.name in cfg.speed_recipes)
    want_beacons = cfg.beacon_strategy != BeaconStrategy.NONE and allow_b and bool(b_mod)
    modes = [True, False] if want_beacons else [False]
    pieces: list[Piece] = []
    for with_beacons in modes:
        n_b = BEACONS_PER_REFINERY if with_beacons else 0
        per_ref = _rate_per_refinery(s, cfg, n_b)
        total = max(1, math.ceil(cfg.target_items_per_sec / max(1e-6, per_ref) - 1e-9))
        rows = max(1, math.ceil(total / MOST))
        per_row = math.ceil(total / rows)
        row_piece = _build_row(s, cfg, per_row, with_beacons)
        if row_piece is not None:
            pieces.append(_stack_rows(row_piece, rows))
    return pieces
