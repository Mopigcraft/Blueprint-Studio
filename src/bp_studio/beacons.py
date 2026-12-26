"""How much machines make with the beacons that really reach them, and which beacons are not needed for the goal.

The plan counts with a fixed number of beacons per machine. A full row of beacons gives most machines more than that, so
either some beacons or a machine can go.
"""

from __future__ import annotations

from collections import defaultdict
from functools import lru_cache

from bp_studio.models import BeaconStrategy, PlacedEntity, StudioConfig
from bp_studio.planner import StagePlan, compute_stage_plan

REACH = 3  # tiles beyond the edge of a beacon
NO_LIMIT = 1e9  # a goal no machine can meet: the planner leaves beacons out when one machine has little to do
SPARE = 1.03  # what is left must still make this much more than needed


def machine_config(cfg: StudioConfig) -> str:
    """The settings that decide how fast one machine works, as a key for the caches below.

    The goal is left out: a cell of an intermediate may need more than the 240/s a user can ask for (molten iron for
    turbo undergrounds: 327/s), and reading such settings back failed the whole search (4.14.2)."""
    return cfg.model_copy(update={"target_items_per_sec": 1.0}).model_dump_json()


@lru_cache(maxsize=4096)
def _output(item: str, recipe: str, config: str, beacons: int, inner: bool = False) -> float:
    cfg = StudioConfig.model_validate_json(config)
    plan = compute_stage_plan(1, item, recipe, NO_LIMIT, cfg, BeaconStrategy.COMPACT if beacons else BeaconStrategy.NONE, reached_beacons=beacons, inner=inner)
    return plan.output_per_sec_each


def stage_output(s: StagePlan, config: str, beacons: int) -> float:
    """One machine of this stage. A stage planned with speed modules keeps them: in a quality factory only the last one differs."""
    return _output(s.item_name, s.recipe.name, config, beacons, s.machine_module.startswith("speed"))


def reaches(b: PlacedEntity, m: PlacedEntity) -> bool:
    return b.x - REACH < m.x2 and b.x2 + REACH > m.x and b.y - REACH < m.y2 and b.y2 + REACH > m.y


def share(entities: list[PlacedEntity], stages: list[StagePlan], cfg: StudioConfig) -> float:
    """What the weakest recipe can make, as a share of what is needed from it."""
    config = machine_config(cfg)
    beacons = [e for e in entities if e.role == "beacon"]
    made: dict[str, float] = defaultdict(float)
    of = {s.recipe.name: s for s in stages}
    for m in entities:
        if m.role == "primary" and m.recipe in of:
            made[m.recipe] += stage_output(of[m.recipe], config, sum(reaches(b, m) for b in beacons))
    return min((made[s.recipe.name] / max(1e-9, s.required_per_sec) for s in stages), default=1.0)


def thinned(entities: list[PlacedEntity], stages: list[StagePlan], cfg: StudioConfig) -> list[PlacedEntity]:
    """The same cell without the beacons it can do without. The ones at the ends go first: there the space is of use."""
    beacons = [e for e in entities if e.role == "beacon"]
    if not beacons or share(entities, stages, cfg) < SPARE:
        return entities
    middle_x = sum(b.x for b in beacons) / len(beacons)
    middle_y = sum(b.y for b in beacons) / len(beacons)
    for b in sorted(beacons, key=lambda b: -(abs(b.x - middle_x) + abs(b.y - middle_y))):
        less = [e for e in entities if e is not b]
        if share(less, stages, cfg) >= SPARE:
            entities = less
    return entities
