"""Two chemical plants that make a fluid, as tight as people build sulfuric acid, but turned towards each other:

    W . . . . A      W: water (the fluid going in), A: acid (the fluid coming out), each a pipe in a corner
    # # # # # #      the left plant faces up, the right one down: its pipes are in the other corners
    # # # # # #
    # # # # # #
    A i p . i W      i: one inserter per plant, p: the pole
    > >     < <      each plant has its own short belt, one thing on each lane (iron | sulfur)

Every pipe is on the edge, so nothing has to be led out. People build the same thing in 6 x 7 with a belt above and
below; one belt per plant, with both things on it, saves the row.
"""

from __future__ import annotations

from bp_studio.catalog import BELTS, get_fluidbox_ports, stack_in
from bp_studio.layout import gap_pole
from bp_studio.models import Direction21, PlacedEntity, StudioConfig
from bp_studio.pieces import Piece, Port
from bp_studio.planner import StagePlan, choose_inserter
from bp_studio.strips import cropped

NORTH, EAST, SOUTH, WEST = (Direction21(d) for d in (0, 4, 8, 12))


def fluid_pieces(stages: list[StagePlan], cfg: StudioConfig) -> list[Piece]:
    """The piece for one or two machines of a recipe with a fluid result, or none when the recipe does not fit."""
    if len(stages) != 1:
        return []
    s = stages[0]
    results = s.recipe.results
    if len(results) != 1 or results[0][2] != "fluid" or len(s.fluid_inputs_each) > 1 or not 1 <= len(s.item_inputs_each) <= 2:
        return []
    if s.machine.width != 3 or s.machine.height != 3 or s.machine_count not in (1, 2) or (s.beacon_module and s.beacons_per_machine_est > 0):
        return []
    belt = BELTS[cfg.belt_tier]
    share = min(1.0, 1.03 * s.exact_machines / s.machine_count)
    items = [(i, r * share) for i, r in s.item_inputs_each]
    if any(r > belt.items_per_sec / 2 * stack_in(cfg, i) * 0.98 for i, r in items):
        return []  # each thing keeps to one lane of its plant's belt
    name, count, capacity = choose_inserter(sum(r for _, r in items), cfg, 3)
    if count != 1 or capacity < sum(r for _, r in items) * 0.95:
        return []
    fluid_in = s.fluid_inputs_each[0][0] if s.fluid_inputs_each else None
    fluid_out = results[0][0]
    modules = {s.machine_module: s.machine.module_slots} if s.machine_module and s.machine.module_slots else {}
    entities: list[PlacedEntity] = []
    inputs: list[Port] = []
    outputs: list[Port] = []
    # (x of the plant, its facing, where its fluid comes in and goes out, its inserter, its belt and which way it runs)
    plants = [(0, NORTH, (0, 0), (0, 4), 1, (0, 1), EAST), (3, SOUTH, (5, 4), (5, 0), 4, (5, 4), WEST)][: s.machine_count]
    for x, facing, wet, dry, arm, (b0, b1), way in plants:
        if get_fluidbox_ports(s.machine.name, x, 1, facing.value, "output")[0][:2] != dry:
            return []
        if fluid_in and get_fluidbox_ports(s.machine.name, x, 1, facing.value, "input")[0][:2] != wet:
            return []
        entities.append(PlacedEntity(name=s.machine.name, x=x, y=1, width=3, height=3, direction=facing, quality=cfg.quality, recipe=s.recipe.name, modules=modules, role="primary"))
        if fluid_in:
            entities.append(PlacedEntity(name="pipe", x=wet[0], y=wet[1], role="pipe", fluid_name=fluid_in))
            inputs.append(Port(fluid_in, "fluid", wet, (EAST if wet[0] == 0 else WEST).value, False))
        entities.append(PlacedEntity(name="pipe", x=dry[0], y=dry[1], role="pipe", fluid_name=fluid_out))
        outputs.append(Port(fluid_out, "fluid", dry, (WEST if dry[0] == 0 else EAST).value, False))
        entities.append(PlacedEntity(name=name, x=arm, y=4, direction=SOUTH, quality=cfg.quality, role="inserter"))
        for bx in (b0, b1):
            entities.append(PlacedEntity(name=belt.belt_name, x=bx, y=5, direction=way, role="in_belt"))
        inputs += [Port(i, "item", (b0, 5), way.value, False) for i, _ in items]  # b0: the end on the edge
    pole = gap_pole(cfg.pole_type)
    if pole is None:
        return []
    entities.append(PlacedEntity(name=pole.name, x=2, y=4, role="pole"))
    return [cropped(entities, inputs, outputs)]
