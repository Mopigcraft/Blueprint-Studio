"""How much of every thing made inside a layout its machines can make at most, against how much the machines that use it
can take at most: a layout where five gears a second feed machines that could use fifty wastes those machines.

Both sides count the machines at full speed, with their modules and the beacons that really reach them.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache

from bp_studio.beacons import NO_LIMIT, machine_config, reaches
from bp_studio.catalog import get_recipe
from bp_studio.models import BeaconStrategy, PlacedEntity, StudioConfig
from bp_studio.planner import compute_stage_plan

TOO_MANY = 2.0  # the users of a thing could take more than this many times what is made of it


@dataclass
class Flow:
    item: str
    made: float  # per second, every maker at full speed
    taken: float  # per second, every user at full speed

    @property
    def users_too_many(self) -> bool:
        return self.taken > TOO_MANY * self.made


@lru_cache(maxsize=4096)
def _full(recipe: str, machine: str, config: str, beacons: int, inner: bool = False) -> tuple[str, float, tuple[tuple[str, float], ...]]:
    """One `machine` making `recipe` at full speed: its main product per second, and what it takes per second."""
    cfg = StudioConfig.model_validate_json(config)
    # The machine that stands there, whatever the settings would choose
    cfg = cfg.model_copy(update={"machines": cfg.machines.model_copy(update={k: machine for k in ("electronics", "metallurgy", "chemistry", "assembling")})})
    rec = get_recipe(recipe)
    item = rec.results[0][0]
    plan = compute_stage_plan(1, item, recipe, NO_LIMIT, cfg, BeaconStrategy.COMPACT if beacons else BeaconStrategy.NONE, reached_beacons=beacons, inner=inner)
    return item, plan.output_per_sec_each, tuple(plan.item_inputs_each)


def flows(entities: list[PlacedEntity], cfg: StudioConfig) -> list[Flow]:
    """Every thing that is both made and used inside the layout, the scarcest first (made over taken)."""
    config = machine_config(cfg)
    beacons = [e for e in entities if e.role == "beacon"]
    made: dict[str, float] = defaultdict(float)
    taken: dict[str, float] = defaultdict(float)
    machines = [m for m in entities if m.role == "primary" and m.recipe]
    used = {i for r in {m.recipe for m in machines} for i, _, _ in get_recipe(r).ingredients}
    for m in machines:
        item, out, ins = _full(m.recipe, m.name, config, sum(reaches(b, m) for b in beacons), get_recipe(m.recipe).results[0][0] in used)
        made[item] += out
        for i, r in ins:
            taken[i] += r
    both = [Flow(i, round(made[i], 3), round(taken[i], 3)) for i in made if i in taken]
    return sorted(both, key=lambda f: f.made / max(1e-9, f.taken))


def summary(entities: list[PlacedEntity], cfg: StudioConfig) -> str:
    """One line for the log: for every thing made inside, made at most / taken at most."""
    parts = [f"{f.item} {f.made:g}/{f.taken:g}{' (too many users)' if f.users_too_many else ''}" for f in flows(entities, cfg)]
    return "; ".join(parts)
