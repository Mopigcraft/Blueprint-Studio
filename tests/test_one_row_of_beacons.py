"""Two rows of beacons side by side become one, and beacons that speed up nothing that is short go."""

from __future__ import annotations

from bp_studio.beacons import share
from bp_studio.models import Direction21, PlacedEntity, StudioConfig
from bp_studio.one_row_of_beacons import merged_rows
from bp_studio.planner import StagePlan, solve_production_dag


def _factory(rate: float) -> tuple[list[PlacedEntity], list[StagePlan], StudioConfig]:
    """Machines | their beacons | the beacons of the others | the others."""
    cfg = StudioConfig(target_recipe="iron-gear-wheel", target_items_per_sec=rate, module_preset="midgame_tier2", supply={"planet_preset": "nauvis_main_bus"})
    stages = solve_production_dag(cfg).stages
    machine = stages[-1].machine.name

    def column(x: int, name: str, role: str, **more: str) -> list[PlacedEntity]:
        return [PlacedEntity(name=name, x=x, y=y, width=3, height=3, direction=Direction21.NORTH, role=role, **more) for y in (0, 3, 6)]

    made = {"recipe": "iron-gear-wheel"}
    return [*column(0, machine, "primary", **made), *column(5, "beacon", "beacon"), *column(8, "beacon", "beacon"), *column(13, machine, "primary", **made)], stages, cfg


def _beacons(entities: list[PlacedEntity]) -> int:
    return sum(e.role == "beacon" for e in entities)


def test_one_row_serves_the_machines_on_both_sides() -> None:
    entities, stages, cfg = _factory(0.1)
    all_of_it = share(entities, stages, cfg) * 0.1
    entities, stages, cfg = _factory(all_of_it)  # not one beacon to spare
    new = merged_rows(entities, stages, cfg)
    assert _beacons(entities) == 6 and _beacons(new) == 3
    assert share(new, stages, cfg) >= share(entities, stages, cfg) - 1e-6
    assert max(e.x2 for e in new) <= 13


def test_beacons_nobody_needs_go() -> None:
    entities, stages, cfg = _factory(0.1)
    assert _beacons(merged_rows(entities, stages, cfg)) == 0


def test_a_layout_the_last_check_refuses_stays_as_it_was() -> None:
    entities, stages, cfg = _factory(0.1)
    assert merged_rows(entities, stages, cfg, ok=lambda _: False) is entities
