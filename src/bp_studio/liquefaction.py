"""Coal liquefaction: a refinery takes 25 heavy oil and gives 90, so it can feed itself.

One row of refineries, coal and steam come in on the left, light oil and gas leave on the right:

    gas    ---------------------------------   three pipes above the row, one for each thing that comes out;
    light  ---------------------------           the ones further away are reached through pipes to ground
    heavy  =============================
           |  R R R R R . R R R R R .          R: refinery, the free column beside it holds a pole
      tank |  R R R R R P R R R R R P
      pump<+  ...
           |=============================      heavy oil back to the refineries, the same network as above
    coal   > > > > > > > > > > > > > > >       and an arm for each refinery
    steam  -----------------------------

All heavy oil the refineries give goes into one network with the pipes they drink from. It leaves only through a pump
that is wired to the tank and runs while the tank holds more than `KEEP`: whatever the player hangs on the exit, the
loop is never sucked empty. The one thing it cannot do is start by itself: the heavy oil of the first crafts is poured
into the tank once (`PlacedEntity.start`).
"""

from __future__ import annotations

from bp_studio.catalog import BELTS, get_fluidbox_ports
from bp_studio.models import Direction21, PlacedEntity, StudioConfig
from bp_studio.patterns import _No, _Plan, _power
from bp_studio.pieces import Piece, Port
from bp_studio.planner import StagePlan, choose_inserter
from bp_studio.strips import cropped

NORTH, EAST, SOUTH, WEST = (Direction21(d) for d in (0, 4, 8, 12))
PITCH = 6  # a refinery and the column beside it, which the pipes need to dive under the others
MOST = 40  # in one row: a pipeline may not be longer than 320 tiles
KEEP = 2_000  # heavy oil that stays in the tank; far more than the refineries drink in one go
BARREL = 50


def first_fill(count: int) -> int:
    """Heavy oil to pour in once: two crafts for every refinery, rounded up to whole barrels."""
    return max(10, count * 2 * 25 // BARREL) * BARREL


def liquefaction_pieces(s: StagePlan, cfg: StudioConfig) -> list[Piece]:
    """The row, or none when the settings do not fit it or one row cannot hold so many."""
    count = s.machine_count
    if s.beacons_per_machine_est > 0 or count > MOST or len(s.item_inputs_each) != 1:
        return []
    item, each = s.item_inputs_each[0]
    belt = BELTS[cfg.belt_tier]
    name, arms, capacity = choose_inserter(each, cfg, 1)
    if each * count > belt.items_per_sec * 0.9 or arms != 1 or capacity < each * 0.95:
        return []
    fluids = [n for n, _, k in s.recipe.ingredients if k == "fluid"]
    heavy, light, gas = (n for n, _, _ in s.recipe.results)
    if fluids != [heavy, "steam"] or [p[:2] for p in get_fluidbox_ports(s.machine.name, 0, 0, NORTH.value, "input")] != [(1, 5), (3, 5)] \
            or [p[:2] for p in get_fluidbox_ports(s.machine.name, 0, 0, NORTH.value, "output")] != [(0, -1), (2, -1), (4, -1)]:
        return []

    plan = _Plan()
    end = PITCH * count - 1  # the last column, right of the last refinery

    def pipe(x: int, y: int, fluid: str) -> None:
        plan.entities.append(PlacedEntity(name="pipe", x=x, y=y, role="pipe", fluid_name=fluid))

    def under(x: int, y: int, way: Direction21, fluid: str) -> None:  # `way`: the side that is open
        plan.entities.append(PlacedEntity(name="pipe-to-ground", x=x, y=y, direction=way, role="pipe", fluid_name=fluid))

    modules = {s.machine_module: s.machine.module_slots} if s.machine_module and s.machine.module_slots else {}
    for k in range(count):
        x = PITCH * k
        plan.entities.append(PlacedEntity(name=s.machine.name, x=x, y=0, width=5, height=5, quality=cfg.quality, recipe=s.recipe.name, modules=modules, role="primary"))
        plan.entities.append(PlacedEntity(name=name, x=x + 4, y=5, direction=SOUTH, quality=cfg.quality, role="inserter"))
        pipe(x + 2, -1, light)
        pipe(x + 2, -2, light)
        pipe(x + 4, -1, gas)
        under(x + 4, -2, SOUTH, gas)
        under(x + 4, -4, NORTH, gas)
        under(x + 3, 5, NORTH, "steam")
        under(x + 3, 7, SOUTH, "steam")
    for x in range(-1, PITCH * (count - 1) + 1):  # heavy oil above: over the risers of light oil and gas
        inside = x % PITCH
        if x < 0 or inside == 0:
            pipe(x, -1, heavy)
        elif inside in (1, 5):
            under(x, -1, WEST if inside == 1 else EAST, heavy)
    for x in range(-1, PITCH * (count - 1) + 2):  # and below: over the riser of steam and the arm
        inside = x % PITCH
        if inside in (2, 5) and x > 0:
            under(x, 5, WEST if inside == 2 else EAST, heavy)
        elif x < 2 or inside in (0, 1):
            pipe(x, 5, heavy)
    for y in range(5):
        pipe(-1, y, heavy)
    plan.entities.append(PlacedEntity(name="storage-tank", x=-4, y=0, width=3, height=3, role="pipe", fluid_name=heavy, start={heavy: first_fill(count)}))
    # The exit: a pump that takes only what is above `KEEP`
    plan.entities.append(PlacedEntity(name="pump", x=-3, y=4, width=2, height=1, direction=WEST, role="pipe", condition={"tank": [-1, -4], "fluid": heavy, "above": KEEP}))
    pipe(-4, 4, heavy)
    for x in range(-4, end + 1):
        if x >= 2:
            pipe(x, -3, light)
        if x >= 4:
            pipe(x, -5, gas)
        plan.entities.append(PlacedEntity(name=belt.belt_name, x=x, y=6, direction=EAST, role="in_belt"))
        pipe(x, 8, "steam")
    plan.entities = [e for e in plan.entities if not (e.name == belt.belt_name and e.x > PITCH * (count - 1) + 4)]

    pump = next(e for e in plan.entities if e.name == "pump")
    pump.role = "beacon"  # so that a pole is put where it reaches the pump too; `_power` only looks at places
    try:
        _power(plan, cfg)
    except _No:
        return []
    finally:
        pump.role = "pipe"
    inputs = [Port(item, "item", (-4, 6), EAST.value, False), Port("steam", "fluid", (-4, 8), EAST.value, False)]
    outputs = [Port(heavy, "fluid", (-4, 4), WEST.value, False), Port(light, "fluid", (end, -3), EAST.value, False),
               Port(gas, "fluid", (end, -5), EAST.value, False)]
    return [cropped(plan.entities, inputs, outputs)]
