"""Dead ends go, everything that works stays."""

from __future__ import annotations

from test_modules import _module

from bp_studio.models import Direction21, PlacedEntity
from bp_studio.trim import trimmed


def test_dead_belts_and_spare_pipes_are_cut_off() -> None:
    cfg, module = _module()
    tidy = trimmed(module, cfg)
    below = module.tile_height + 2
    spare = [PlacedEntity(name="transport-belt", x=x, y=below, direction=Direction21.EAST, role="in_belt") for x in range(3)]
    spare += [PlacedEntity(name="pipe", x=x, y=below + 2, role="pipe", fluid_name="water") for x in range(3)]
    again = trimmed(module.model_copy(update={"entities": [*module.entities, *spare]}), cfg)
    assert {(e.name, e.x, e.y) for e in again} == {(e.name, e.x, e.y) for e in tidy}
    assert sum(e.role == "inserter" for e in tidy) == sum(e.role == "inserter" for e in module.entities)
