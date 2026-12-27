"""Heated rows for Aquilo, made by rule: the last step of a product, fed with ready things from outside.

Two shapes. The one drawn below takes up to two solid ingredients on one belt; it is what the six products of Aquilo were
measured with. What does not fit it gets the tall one (`_build_tall`): up to two belts above the machines (up to four
solid things), and the fluids come up from below through short pipe tunnels. With two fluids from below the machines
stand a tile further apart, so that a column of heat gets down between them to the second run. No more than two arms stand side by side
above a machine there: a third one in the middle would have no heat next to it.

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
# Not made this way: the chamber eats nutrients, the refinery gives three fluids, the silo is nine tiles wide
NO_ROWS = ("biochamber", "captive-spawner", "oil-refinery", "rocket-silo", "recycler", "crusher")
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


@dataclass
class _Tall(_Plan):
    """The tall shape: which things ride on which belt, and where the arms stand."""

    belts: list[list[tuple[str, float]]]  # B1 (far, long arms), B2 (next to the arms); at most two things each
    arms_far: list[int]
    arms_near: list[int]


def asked(cfg: StudioConfig) -> bool:
    """Does the player want heating here? "auto": when the factory can only stand on Aquilo."""
    if cfg.aquilo_heating != "auto":
        return cfg.aquilo_heating == "yes"
    try:
        dag = solve_production_dag(cfg)
    except Exception:
        return False
    return heat.on_aquilo([s.recipe.name for s in dag.stages], dag.raw_inputs_per_sec)


def why_not(cfg: StudioConfig) -> str:
    """Why there are no heated rows for this order, as a key for the page."""
    from bp_studio.planner import planets_for

    if heat.AQUILO not in planets_for([cfg.target_recipe]):
        return "not_there"
    return "no_shape"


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


def _turned(machine: str, recipe: str, fluids: list[str], liquid: list[str], edge: int = -1, leaves: int | None = None) -> Direction21:
    """The way the machine has to look so that every fluid comes in from the north (`edge` -1) or the south (the
    machine's height), and the made one leaves to the south, or to the north when `leaves` is -1."""
    if not fluids and not liquid:
        return N
    size = MACHINES[machine].width
    leaves = size if leaves is None else leaves
    ins, outs = port_fluids(recipe, "input"), port_fluids(recipe, "output")
    for d in (N, S, E, W):
        at = {ins[k] for k, (_, y, _) in enumerate(get_fluidbox_ports(machine, 0, 0, d.value, "input")) if y == edge and k in ins}
        if not set(fluids) <= at:
            continue
        if liquid and not any(y == leaves and outs.get(k) == liquid[0] for k, (_, y, _) in enumerate(get_fluidbox_ports(machine, 0, 0, d.value, "output"))):
            continue
        return d
    raise _No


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
    if len(dag.stages) != 1 or spec.width not in (3, 5):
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
    direction = _turned(machine, recipe, fluids, liquid)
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


def _most(rate: float, lane: float) -> float:
    return math.floor(lane / rate + 1e-9) if rate > 0 else math.inf


def _tall_plans(cfg: StudioConfig) -> tuple[list[_Tall], StudioConfig, DagSolution]:
    if not cfg.allow_long_inserters or not cfg.allow_logistics or cfg.module_preset == ModulePreset.QUALITY_GRIND or gap_pole(cfg.pole_type) is None:
        raise _No
    one, dag = _last_step(cfg)
    s = dag.stages[-1]
    machine, recipe = s.machine.name, s.recipe.name
    spec = MACHINES[machine]
    fluids = [n for n, _, k in s.recipe.ingredients if k == "fluid"]
    items = sorted(s.item_inputs_each, key=lambda i: -i[1])
    made = [n for n, _, k in s.recipe.results if k == "item"]
    liquid = [n for n, _, k in s.recipe.results if k == "fluid"]
    if len(dag.stages) != 1 or spec.width != spec.height or len(fluids) > 2 or len(items) > 4 or len(made) > 1 or len(liquid) > 1:
        raise _No
    if fluids and liquid and items:
        raise _No  # both would need the rows below, and the belt has the rows above
    # The fluids come from below here; without any, a fluid made leaves below as in the flat shape, else above
    direction = _turned(machine, recipe, fluids, liquid, spec.height if fluids else -1, -1 if fluids else spec.height)
    # From the busiest: next to the arms (the faster ones), then the far belt
    belts = [[], items] if len(items) <= 2 else [items[2:], items[:2]]
    belt = BELTS[cfg.belt_tier].items_per_sec
    size = spec.width
    pole = gap_pole(cfg.pole_type)
    reach = (pole.supply_area_size - 1) // 2
    long = inserter_speed(LONG, cfg) * BUSY
    short = inserter_speed(cfg.inserter_tier, cfg) * BUSY
    slots = [x for x in ARM_AT if x < size and x < reach]
    need_out = math.ceil(s.output_per_sec_each / long - 1e-9) if made else 0
    need_far = math.ceil(sum(r for _, r in belts[0]) / long - 1e-9) if belts[0] else 0
    need_near = math.ceil(sum(r for _, r in belts[1]) / short - 1e-9) if belts[1] else 0
    if need_far + need_near > 2 or need_out > len(slots):
        raise _No
    head = 5
    per_row = (MOST_TILES - head - 1) // (size + 2 + (len(fluids) == 2))
    count = math.ceil(cfg.target_items_per_sec / s.output_per_sec_each - 1e-9)
    limits = [_most(rate, (belt if len(b) == 1 else belt / 2) * 0.98) for b in belts for _, rate in b]
    limits += [_most(s.output_per_sec_each, belt / 2 * BUSY)] if made else []
    most = min([per_row, *limits])
    if most < 1:
        raise _No
    rows = math.ceil(count / most)
    if rows > MOST_ROWS:
        raise _No
    above = slots[:2]  # side by side: (1, 0)
    ports = _ports(machine, recipe, direction, "input")
    ways: list[list[tuple[str, int]]] = [[]]
    for fluid in fluids:  # a port far to the east leaves the arms their tiles
        ways = [[*w, (fluid, x)] for w in ways for x in sorted(ports.get(fluid, ()), reverse=True) if all(abs(x - other) >= 2 for _, other in w)]
    plans = []
    for way in ways:
        out = [x for x in slots if x not in {x for _, x in way}]
        if need_out > len(out):
            continue
        fluid_out = (liquid[0], _ports(machine, recipe, direction, "output")[liquid[0]][0]) if liquid else None
        plans.append(_Tall(s, machine, direction, items, way, fluid_out, made[0] if made else "", s.output_per_sec_each,
                           math.ceil(count / rows) * rows, rows, [], out[:need_out], belts,
                           above[:need_far], above[need_far:need_far + need_near]))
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
    return _finish(g, starts, heat_tiles, width, len(names) * plan.rows, ends, pole)


def _build_tall(plan: _Tall, cfg: StudioConfig, rates: dict[str, float]) -> _Rows:
    """Top to bottom, for two belts above and two fluids (the rows that are not needed are left out):

        H  heat pipes across
        B1 >> items >>            long arms
        B2 >> items >>            short arms
        A  arms, heat beside
        m  [machine] |
        O  == fluid out ==        only without fluids in
        R  long arms out, and the mouths of the tunnels that bring the fluids up
        K  heat pipes across
        P  >> items out >>
        U  heat pipes across      from here only with fluids in
        S  heat pipes across, and the far mouths of the tunnels
        F1 == first fluid ==
        T  the mouths of the second fluid's tunnels      from here only with two fluids
        F2 == second fluid ==
        V  heat pipes across
    """
    spec = MACHINES[plan.machine]
    size, n = spec.width, len(plan.fluids_in)
    belt = BELTS[cfg.belt_tier]
    pole = gap_pole(cfg.pole_type)
    per_row = plan.count // plan.rows
    spine, head = 2, 5
    wide = n == 2  # the second run of fluid needs the heat of the columns, which its tunnel mouths would else not get
    xs = [head + k * (size + 2 + wide) for k in range(per_row)]
    cols = [x + size + wide for x in xs]
    width = cols[-1] + 2
    far, near = plan.belts
    over = bool(n and plan.fluid_out)  # fluids come from below, so the made one leaves above; there are no belts then
    names = ["H"] + (["B1"] if far else []) + (["B2"] if near else []) + (["O"] if over else ["A"]) + ["m"] * size
    names += ["O"] if plan.fluid_out and not over else []
    names += ["R", "K", "P"] if plan.item_out else ["R", "K"] if n else ["K"]
    names += ["U", "S", "F1"] if n else []
    names += ["T", "F2", "V"] if n == 2 else []
    block = {r: names.index(r) for r in names}
    g = _Ground()
    ends: list[tuple[str, str, tuple[int, int], float]] = []
    heat_tiles: list[tuple[int, int]] = []
    modules = {plan.stage.machine_module: spec.module_slots} if plan.stage.machine_module else {}

    def belt_run(y: int, last: int, role: str, x: int = 0) -> None:
        while x <= last:
            if x + 1 == spine or x + 1 in cols:  # under the heat on its way down
                g.put(belt.underground_name, x, y, E, role=role, io_type="input")
                g.put(belt.underground_name, x + 2, y, E, role=role, io_type="output")
                x += 3
            else:
                g.put(belt.belt_name, x, y, E, role=role)
                x += 1

    for row in range(plan.rows):
        at = {r: row * len(names) + k for r, k in block.items()}
        m0 = at["m"]
        for x, col in zip(xs, cols):
            g.put(plan.machine, x, m0, plan.direction, size=size, recipe=plan.stage.recipe.name, modules=dict(modules), quality=cfg.quality)
            for y in (m0, m0 + size - 1):
                g.put(pole.name, x - 1, y, role="pole")
            for k, (_, port) in enumerate(plan.fluids_in):  # up from the run, under the belt out
                g.put("pipe-to-ground", x + port, at["R"], N, role="pipe")
                g.put("pipe-to-ground", x + port, at["S" if k == 0 else "T"], S, role="pipe")
            for dx in plan.arms_far:
                g.put(LONG, x + dx, at["A"], N, role="inserter", quality=cfg.quality)
            for dx in plan.arms_near:
                g.put(cfg.inserter_tier, x + dx, at["A"], N, role="inserter", quality=cfg.quality)
            for dx in plan.arms_out:
                g.put(LONG, x + dx, at["R"], N, role="inserter", quality=cfg.quality)
            heat_tiles += [(col, y) for y in range(at["H"], at["V" if wide else "K"] + 1)]
            if wide:
                heat_tiles += [(x + size, y) for y in range(m0, m0 + size)]
        heat_tiles += [(spine, y) for y in range(at["H"], at["V" if n == 2 else "S" if n else "K"] + 1)]
        stubs = [{x + port for x in xs} for _, port in plan.fluids_in]
        for k, (fluid, port) in enumerate(plan.fluids_in):
            y = at["F1" if k == 0 else "F2"]
            _pipe_run(g, y, xs[-1] + port, {spine} | (set(cols) if wide else set()), stubs[k])
            ends.append((fluid, "fluid", (0, y), rates[fluid]))
        if plan.fluid_out:
            fluid, port = plan.fluid_out
            y, x = at["O"], xs[0] + port
            while x < width:
                if x + 1 in cols:
                    g.put("pipe-to-ground", x, y, W, role="pipe")
                    g.put("pipe-to-ground", x + 2, y, E, role="pipe")
                    x += 3
                else:
                    g.put("pipe", x, y, role="pipe")
                    x += 1
            ends.append((fluid, "fluid", (width - 1, y), rates[fluid]))
        for name, things, arms in (("B1", far, plan.arms_far), ("B2", near, plan.arms_near)):
            if things:
                belt_run(at[name], xs[-1] + max(arms), "in_belt")
                ends.append(("|".join(i for i, _ in things), "item", (0, at[name]), sum(rates[i] for i, _ in things)))
        if plan.item_out:
            if wide:
                belt_run(at["P"], width - 1, "out_belt", xs[0] + min(plan.arms_out))
            else:
                for x in range(xs[0] + min(plan.arms_out), width):
                    g.put(belt.belt_name, x, at["P"], E, role="out_belt")
            ends.append((plan.item_out, "item", (width - 1, at["P"]), rates[plan.item_out]))

    _link_poles(g, names, plan.rows, head, pole, size)
    across = ("H", "A", "R", "K", "U", "S", "T", "V")
    for y in range(len(names) * plan.rows):
        if names[y % len(names)] in across:
            heat_tiles += [(x, y) for x in range(width)]
    starts = [(0, row * len(names)) for row in range(plan.rows)]
    return _finish(g, starts, heat_tiles, width, len(names) * plan.rows, ends, pole)


def _link_poles(g: _Ground, names: list[str], rows: int, head: int, pole, size: int) -> None:
    """The poles beside the machines of one block are out of reach of the next block's: more of them on the way down, in
    the pole column, in rows where a heat pipe can be done without."""
    x = head - 1
    spare = ("A", "R", "K", "P", "U", "S", "T")
    for row in range(1, rows):
        y, goal = (row - 1) * len(names) + names.index("m") + size - 1, row * len(names) + names.index("m")
        while goal - y > pole.wire_reach:
            free = [t for t in range(y + 1, y + int(pole.wire_reach) + 1) if names[t % len(names)] in spare and (x, t) not in g.at]
            if not free:
                raise _No
            y = free[-1]
            g.put(pole.name, x, y, role="pole")


def _finish(g: _Ground, starts: list[tuple[int, int]], heat_tiles: list[tuple[int, int]], width: int, height: int,
            ends: list[tuple[str, str, tuple[int, int], float]], pole) -> _Rows:
    """Lays the heat pipes on what is still free, drops the ones no input reaches, and checks heat and power."""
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
    return _Rows(entities, width, height, starts, ends)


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
    tall = isinstance(plan, _Tall)
    belts = plan.belts if tall else [plan.items_in]
    lanes = [(rate, belt if len(b) == 1 else belt / 2) for b in belts for _, rate in b]
    lanes += [(plan.out_per_sec, belt / 2)] if plan.item_out else []
    fed = min([1.0, *(most / (rate * per_row) for rate, most in lanes)])
    capacity = plan.count * plan.out_per_sec * fed
    scale = capacity / one.target_items_per_sec
    raw = {i: round(r * scale, 4) for i, r in dag.raw_inputs_per_sec.items()}
    spare = {i: round(r * scale, 4) for i, r in dag.byproducts_per_sec.items()}
    rows = (_build_tall if tall else _build)(plan, cfg, {name: flow / plan.rows for name, flow in {**raw, **spare, s.recipe.results[0][0]: capacity}.items()})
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
    load = max([sum(r for _, r in b) * per_row for b in belts] + [plan.out_per_sec * per_row if plan.item_out else 0.0]) * fed / belt * 100.0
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
    """The heated rows that make this order; None when it cannot be built this way. The flat shape first, then the tall
    one; and the same without modules when the fast machines would take more than the arms carry."""
    from bp_studio.planner import planets_for

    if heat.AQUILO not in planets_for([cfg.target_recipe]):
        return None
    tries = [cfg] if cfg.module_preset in (ModulePreset.NONE, ModulePreset.QUALITY_GRIND) else [cfg, cfg.model_copy(update={"module_preset": ModulePreset.NONE})]
    for asked_as in tries:
        for planned in (_plans, _tall_plans):
            try:
                plans, one, dag = planned(asked_as)
            except _No:
                continue
            s = dag.stages[-1]
            if s.machine.name in NO_ROWS or s.waste:
                return None
            for plan in plans:
                try:
                    v = _variant(plan, asked_as, one, dag)
                except _No:
                    continue
                if asked_as is not cfg:
                    v.path_tagline += ", without modules"
                return v
    return None
