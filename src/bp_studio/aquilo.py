"""Heated rows for Aquilo, made by rule: the last step of a product, fed with ready things from outside.

There everything that takes heat freezes without a heat pipe within one tile (diagonals counted). A row of machines,
top to bottom, with a column of heat pipes east of every machine that goes down to the pipes along the bottom:

    T  heat pipes across        only with two fluids: the belt under it needs its own heat
    B  >> items in >>            one belt, two things one on each lane
    M  == second fluid ==        only with two fluids
    H  heat pipes across         only with one fluid or none
    A  long arms, heat beside    take from B over M or H
    F  == fluid in ==            goes under the columns and under the stubs that bring the second fluid down
    m  [machine] | [machine] |   the columns are heat pipes, the tile beside each has a power pole
    O  == fluid out ==           goes under the columns
    R  long arms, heat beside    take out over O
    K  heat pipes across
    P  >> items out >>

The heat comes in at the west end of the first pipes across. The heat pipes reach the west and the east edge, so copies
side by side join. No beacons: each takes 400 kW of heat. A factory too big for one row stands in rows one above another,
each with a heat input of its own: a heat pipe loses at least a degree a tile, so one column feeding them all left the far
end below the 30 degrees it needs (measured: 1 cryogenic science a second froze).
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import math

from bp_studio import heat
from bp_studio.catalog import BELTS, MACHINES, get_fluidbox_ports, get_recipe, inserter_speed, port_fluids
from bp_studio.flow import check_flow
from bp_studio.layout import gap_pole
from bp_studio.models import (
    BeaconStrategy, BlueprintVariant, Direction21, ModulePreset, PlacedEntity, StageReport, StudioConfig, SupplyChoices,
)
from bp_studio.planner import DagSolution, StagePlan, estimate_power_mw, solve_production_dag

N, E, S, W = Direction21.NORTH, Direction21.EAST, Direction21.SOUTH, Direction21.WEST
# The last step of these is made; their ingredients come ready from outside
RECIPES = ("cryogenic-science-pack", "fluoroketone", "fluoroketone-cooling", "lithium", "lithium-plate", "ammonia-rocket-fuel")
MOST_TILES = 80  # a row no wider than this: the far end of it has to stay warm
MOST_ROWS = 8
LONG = "long-handed-inserter"
ARM_AT = (1, 0, 2, 3, 4)  # tiles of a machine where its arms stand, the best first
BUSY = 0.9  # of what an arm or a lane carries at most


class _No(Exception):
    """This cannot be built; the normal search takes over."""


@dataclass
class _Plan:
    """What the row is made of, worked out before anything is placed."""

    stage: StagePlan
    machine: str
    direction: Direction21  # of the machine: its inlets look north
    items_in: list[tuple[str, float]]  # per machine and second
    fluids_in: list[tuple[str, int]]  # fluid, the tile of the machine's top row its stub meets (A first, B second)
    fluid_out: tuple[str, int] | None
    item_out: str
    out_per_sec: float  # of one machine
    count: int  # machines in all
    rows: int
    arms_in: list[int]
    arms_out: list[int]


def wanted(cfg: StudioConfig) -> bool:
    """Is this an order that is made as heated rows? One of the recipes, in a factory that stands on Aquilo."""
    if cfg.target_recipe not in RECIPES:
        return False
    try:
        dag = solve_production_dag(cfg)
    except Exception:
        return False
    return heat.on_aquilo([s.recipe.name for s in dag.stages], dag.raw_inputs_per_sec)


def _last_step(cfg: StudioConfig) -> tuple[StudioConfig, DagSolution]:
    one = cfg.model_copy(update={"supply": SupplyChoices(planet_preset="direct_only"), "beacon_strategy": BeaconStrategy.NONE})
    return one, solve_production_dag(one)


def _ports(machine: str, recipe: str, direction: Direction21, side: str) -> dict[str, list[int]]:
    """Fluid -> the columns of the machine where its pipe can join, seen from the machine's left edge."""
    fluids = port_fluids(recipe, side)
    out: dict[str, list[int]] = defaultdict(list)
    for k, (x, _, _) in enumerate(get_fluidbox_ports(machine, 0, 0, direction.value, side)):
        if k in fluids:
            out[fluids[k]].append(x)
    return {f: sorted(xs) for f, xs in out.items()}


def _inlets(machine: str, recipe: str, direction: Direction21, fluids: list[str]) -> list[list[tuple[str, int]]]:
    """The ways the fluids can come in: for each, the column of the machine its pipe joins. With two, the first of a pair runs
    along the row and goes under the stubs that bring the second down, so the two stand at least two tiles apart."""
    if not fluids:
        return [[]]
    at = _ports(machine, recipe, direction, "input")
    if len(fluids) == 1:
        return [[(fluids[0], at[fluids[0]][0])]]
    a, b = fluids
    return [[(first, xa), (second, xb)] for first, second in ((a, b), (b, a))
            for xa in at.get(first, ()) for xb in at.get(second, ()) if abs(xa - xb) >= 2]


def _plans(cfg: StudioConfig) -> tuple[list[_Plan], StudioConfig, DagSolution]:
    if not cfg.allow_long_inserters or cfg.module_preset == ModulePreset.QUALITY_GRIND or gap_pole(cfg.pole_type) is None:
        raise _No
    one, dag = _last_step(cfg)
    s = dag.stages[-1]
    machine, recipe = s.machine.name, s.recipe.name
    spec = MACHINES[machine]
    if len(dag.stages) != 1 or spec.width != spec.height or spec.width not in (3, 5):
        raise _No
    fluids = [n for n, _, k in s.recipe.ingredients if k == "fluid"]
    items = [(i, r) for i, r in s.item_inputs_each]
    made = [n for n, _, k in s.recipe.results if k == "item"]
    liquid = [n for n, _, k in s.recipe.results if k == "fluid"]
    if len(fluids) > 2 or len(items) > 2 or len(made) > 1 or len(liquid) > 1:
        raise _No
    two = len(fluids) == 2
    if two and not items:
        raise _No
    # The plants take their fluids from the north; only the cryogenic plant has to be turned for that
    direction = S if machine == "cryogenic-plant" else N
    fluid_out = (liquid[0], _ports(machine, recipe, direction, "output")[liquid[0]][0]) if liquid else None

    each = s.output_per_sec_each
    count = math.ceil(cfg.target_items_per_sec / each - 1e-9)
    belt = BELTS[cfg.belt_tier].items_per_sec
    width = spec.width
    pole = gap_pole(cfg.pole_type)
    reach = (pole.supply_area_size - 1) // 2
    arm = inserter_speed(LONG, cfg) * BUSY
    free = [x for x in ARM_AT if x < width and x < reach]  # the pole stands one tile left of the machine
    need_in = math.ceil(sum(r for _, r in items) / arm) if items else 0
    need_out = math.ceil(each / arm) if made else 0
    if need_out > len(free):
        raise _No
    head = 5 if two else 2
    per_row = (MOST_TILES - head - 1) // (width + 2)
    rows = math.ceil(count / per_row)
    # What one row may have, counted in whole machines: one thing on each lane, and the arms fill one lane of the way out
    limits = [math.floor((belt if len(items) == 1 else belt / 2) * 0.98 / rate + 1e-9) for _, rate in items if rate > 0]
    limits += [math.floor(belt / 2 * BUSY / each + 1e-9)] if made else []
    if min(limits, default=1) < 1:
        raise _No  # one machine alone needs more than its lane carries
    rows = max(rows, *(math.ceil(count / most) for most in limits)) if limits else rows
    if rows > MOST_ROWS:
        raise _No
    plans = []
    for fluid_in in _inlets(machine, recipe, direction, fluids):
        arms_in = [x for x in free if not two or x != fluid_in[1][1]]
        if need_in <= len(arms_in):
            plans.append(_Plan(s, machine, direction, items, fluid_in, fluid_out, made[0] if made else "", each,
                               math.ceil(count / rows) * rows, rows, arms_in[:need_in], free[:need_out]))
    return plans, one, dag


class _Ground:
    """Things on tiles; two things on one tile are a mistake."""

    def __init__(self) -> None:
        self.at: dict[tuple[int, int], PlacedEntity] = {}
        self.things: list[PlacedEntity] = []

    def put(self, name: str, x: int, y: int, way: Direction21 = N, role: str = "primary", size: int = 1, **more: object) -> PlacedEntity:
        e = PlacedEntity(name=name, x=x, y=y, width=size, height=size, direction=way, role=role, **more)
        for i in range(x, x + size):
            for j in range(y, y + size):
                if (i, j) in self.at:
                    raise _No
                self.at[i, j] = e
        self.things.append(e)
        return e


def _pipe_run(g: _Ground, y: int, last: int, blocked: set[int], ports: set[int]) -> None:
    """A pipe from the west edge to column `last`, going under the `blocked` columns; `ports` are columns that have to be
    plain pipe (there a machine or a stub hangs on)."""
    x = 0
    while x <= last:
        if x + 1 in blocked:
            over = x + 1  # the first column beyond: not blocked, and not the doorstep of the next block
            while over in blocked or over + 1 in blocked:
                over += 1
            if x in ports or over in ports or over > last or any(x < p < over for p in ports) or over - x > 10:
                raise _No
            g.put("pipe-to-ground", x, y, W, role="pipe")
            g.put("pipe-to-ground", over, y, E, role="pipe")
            x = over + 1
        else:
            g.put("pipe", x, y, role="pipe")
            x += 1


@dataclass
class _Rows:
    entities: list[PlacedEntity]
    width: int
    height: int
    heat_inputs: list[tuple[int, int]]
    # where things come in and leave: item (or "a|b", one on each lane), "item" or "fluid", tile, amount per second
    ends: list[tuple[str, str, tuple[int, int], float]]


def _build(plan: _Plan, cfg: StudioConfig, rates: dict[str, float]) -> _Rows:
    """`rates`: what one row of the layout takes in and gives out, per second, by name."""
    spec = MACHINES[plan.machine]
    size, two = spec.width, len(plan.fluids_in) == 2
    belt = BELTS[cfg.belt_tier]
    pole = gap_pole(cfg.pole_type)
    per_row = plan.count // plan.rows
    spine = 2 if two else -1  # with two fluids a column near the west end joins the pipes across above the belt
    head = 5 if two else 2
    xs = [head + k * (size + 2) for k in range(per_row)]
    cols = [x + size for x in xs]
    width = cols[-1] + 2
    names = [r for r, used in (("T", two), ("B", plan.items_in), ("M", two), ("H", not two), ("A", plan.items_in), ("F", True)) if used]
    names += ["m"] * size + [r for r, used in (("O", True), ("R", plan.item_out), ("K", True), ("P", plan.item_out)) if used]
    block = {r: names.index(r) for r in names}
    g = _Ground()
    ends: list[tuple[str, str, tuple[int, int], float]] = []
    heat_tiles: list[tuple[int, int]] = []
    modules = {plan.stage.machine_module: spec.module_slots} if plan.stage.machine_module else {}
    for row in range(plan.rows):
        at = {r: row * len(names) + k for r, k in block.items()}
        m0, m1 = at["m"], at["m"] + size - 1
        for x, col in zip(xs, cols):
            g.put(plan.machine, x, m0, plan.direction, size=size, recipe=plan.stage.recipe.name, modules=dict(modules), quality=cfg.quality)
            for y in (m0, m1):
                g.put(pole.name, x - 1, y, role="pole")
            for dx in plan.arms_in:
                g.put(LONG, x + dx, at["A"], N, role="inserter", quality=cfg.quality)
            for dx in plan.arms_out:
                g.put(LONG, x + dx, at["R"], N, role="inserter", quality=cfg.quality)
            heat_tiles += [(col, y) for y in range(at["A" if plan.items_in else "F"], at["K"] + 1)]
        if row:  # the poles of this row of machines are out of reach of the ones above: one more in between
            above = (row - 1) * len(names)
            g.put(pole.name, head - 1, above + block["P" if plan.item_out else "O"], role="pole")

        under = set(cols) | ({spine} if two else set())  # where the pipes across have to be let through
        if plan.fluids_in:
            fluid, port = plan.fluids_in[0]
            stubs = {x + plan.fluids_in[1][1] for x in xs} if two else set()
            _pipe_run(g, at["F"], xs[-1] + port, under | stubs, {x + port for x in xs})
            ends.append((fluid, "fluid", (0, at["F"]), rates[fluid]))
        if two:
            fluid, port = plan.fluids_in[1]
            _pipe_run(g, at["M"], xs[-1] + port, {spine}, {x + port for x in xs})
            for x in xs:  # down from the second run to the machine's inlet
                for y in range(at["M"] + 1, at["F"] + 1):
                    g.put("pipe", x + port, y, role="pipe")
            ends.append((fluid, "fluid", (0, at["M"]), rates[fluid]))
        if plan.fluid_out:
            fluid, port = plan.fluid_out
            x = xs[0] + port
            while x < width:
                if x + 1 in under:
                    g.put("pipe-to-ground", x, at["O"], W, role="pipe")
                    g.put("pipe-to-ground", x + 2, at["O"], E, role="pipe")
                    x += 3
                else:
                    g.put("pipe", x, at["O"], role="pipe")
                    x += 1
            ends.append((fluid, "fluid", (width - 1, at["O"]), rates[fluid]))
        if plan.items_in:
            x = 0
            while x <= xs[-1] + max(plan.arms_in):  # to the last arm: a belt that runs on looks like a way out
                if x + 1 == spine:
                    g.put(belt.underground_name, x, at["B"], E, role="in_belt", io_type="input")
                    g.put(belt.underground_name, x + 2, at["B"], E, role="in_belt", io_type="output")
                    x += 3
                else:
                    g.put(belt.belt_name, x, at["B"], E, role="in_belt")
                    x += 1
            ends.append(("|".join(i for i, _ in plan.items_in), "item", (0, at["B"]), sum(rates[i] for i, _ in plan.items_in)))
        if plan.item_out:
            for x in range(xs[0] + min(plan.arms_out), width):
                g.put(belt.belt_name, x, at["P"], E, role="out_belt")
            ends.append((plan.item_out, "item", (width - 1, at["P"]), rates[plan.item_out]))

    first_trunk = block["T" if two else "H"]
    starts = [(0, row * len(names) + first_trunk) for row in range(plan.rows)]
    if two:
        heat_tiles += [(spine, row * len(names) + y) for row in range(plan.rows) for y in range(block["T"], block["K"] + 1)]
    for y in range(len(names) * plan.rows):
        if names[y % len(names)] in ("T", "H", "K", "A", "F", "M", "O", "R"):  # pipes across, and beside arms and pipes
            heat_tiles += [(x, y) for x in range(width)]
    for x, y in dict.fromkeys(heat_tiles):
        if (x, y) not in g.at:
            g.put("heat-pipe", x, y, role="heat")

    # Heat pipes that the input does not reach would cool down: they are left out, and what they were to warm is checked
    pipes = {(e.x, e.y) for e in g.things if e.name == "heat-pipe"}
    fed, todo = set(starts) & pipes, list(starts)
    while todo:
        x, y = todo.pop()
        for t in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
            if t in pipes and t not in fed:
                fed.add(t)
                todo.append(t)
    entities = [e for e in g.things if e.name != "heat-pipe" or (e.x, e.y) in fed]
    if heat.cold(entities):
        raise _No
    _check_power(entities, pole)
    return _Rows(entities, width, len(names) * plan.rows, starts, ends)


def _check_power(entities: list[PlacedEntity], pole) -> None:
    """Every machine and arm has a pole that reaches it, and the poles are one net."""
    reach = (pole.supply_area_size - 1) // 2
    poles = [(e.x, e.y) for e in entities if e.role == "pole"]
    for e in entities:
        if e.role in ("primary", "inserter") and not any(px - reach < e.x + e.width and e.x <= px + reach and py - reach < e.y + e.height and e.y <= py + reach for px, py in poles):
            raise _No
    joined, todo = {poles[0]}, [poles[0]]
    while todo:
        a = todo.pop()
        for b in poles:
            if b not in joined and math.dist(a, b) <= pole.wire_reach:
                joined.add(b)
                todo.append(b)
    if len(joined) != len(poles):
        raise _No


def _variant(plan: _Plan, cfg: StudioConfig, one: StudioConfig, dag: DagSolution) -> BlueprintVariant:
    s, per_row = plan.stage, plan.count // plan.rows
    belt = BELTS[cfg.belt_tier].items_per_sec
    # Full rows may hold more machines than the order needs, and then a lane, not the machines, says how much comes out
    lane = belt if len(plan.items_in) == 1 else belt / 2
    lanes = [(rate, lane) for _, rate in plan.items_in] + ([(plan.out_per_sec, belt / 2)] if plan.item_out else [])
    fed = min([1.0, *(most / (rate * per_row) for rate, most in lanes)])
    capacity = plan.count * plan.out_per_sec * fed
    scale = capacity / one.target_items_per_sec
    raw = {i: round(r * scale, 4) for i, r in dag.raw_inputs_per_sec.items()}
    spare = {i: round(r * scale, 4) for i, r in dag.byproducts_per_sec.items()}
    rows = _build(plan, cfg, {name: flow / plan.rows for name, flow in {**raw, **spare, s.recipe.results[0][0]: capacity}.items()})
    entities = rows.entities
    at = {(e.x, e.y): e for e in entities}
    entries: dict[str, list[tuple[int, int]]] = defaultdict(list)
    for name, kind, tile, flow in rows.ends:  # what is written on the belt or pipe at each end
        e = at[tile]
        e.icon_name, e.icon_type, e.flow_per_sec = name, kind, round(flow, 4)
        if tile[0] == 0 and kind == "item":
            for item in name.split("|"):
                entries[item].append(tile)
    if check_flow(entities, entries, allow_side_entry=True)[1]:
        raise _No
    machines = [e for e in entities if e.role == "primary"]
    power = estimate_power_mw(entities, [0] * len(machines), cfg)
    load = max(sum(r for _, r in plan.items_in) * per_row, plan.out_per_sec * per_row if plan.item_out else 0.0) * fed / belt * 100.0
    report = StageReport(
        stage_index=1, item_name=s.item_name, recipe_name=s.recipe.name, machine_name=s.machine.name,
        required_per_sec=round(cfg.target_items_per_sec, 3), actual_per_sec=round(capacity, 3),
        exact_machines=round(cfg.target_items_per_sec / plan.out_per_sec, 3), machine_count=plan.count,
        utilization_pct=round(cfg.target_items_per_sec / capacity * 100.0, 1), effective_productivity=s.effective_productivity,
        power_mw=power, stage_width=rows.width, stage_height=rows.height,
    )
    name = f"Heated rows {rows.width}x{rows.height}"
    return BlueprintVariant(
        variant_id=name, path_name=name, path_tagline="heated for Aquilo, the last step only", strategy_tag="auto|bare|med|s4",
        entities=entities, tile_width=rows.width, tile_height=rows.height, occupied_tiles=sum(e.width * e.height for e in entities),
        items_per_sec=round(capacity, 4), power_mw=power, beacons_avg=0.0, max_belt_load_pct=round(load, 1), stages=[report],
        raw_inputs_per_sec=raw, byproducts_per_sec=spare, planet=heat.AQUILO, heat_inputs=rows.heat_inputs,
        heat_mw=round(heat.heat_mw(entities), 2),
    )


def description(v: BlueprintVariant) -> str:
    """For the blueprint: what the panels at the belt ends cannot show. Short: the game cuts a description at 500 bytes."""
    rows = ", ".join(str(y + 1) for _, y in v.heat_inputs)
    return (f"\nAquilo: {v.heat_mw} MW of heat ({heat.towers(v.heat_mw)} heating tower(s)). Join a heat pipe of 200+ degrees "
            f"to the west end of row(s) {rows}. Concrete included.")


def rows_for(cfg: StudioConfig) -> BlueprintVariant | None:
    """The heated rows that make this order; None when it cannot be built this way."""
    try:
        plans, one, dag = _plans(cfg)
    except _No:
        return None
    for plan in plans:
        try:
            return _variant(plan, cfg, one, dag)
        except _No:
            continue
    return None
