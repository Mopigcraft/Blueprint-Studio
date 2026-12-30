"""Very big factories: a part of its own for every product, joined by belts.

Copies of one module carry everything through every module: the product is made in many places and the same raw material comes
in on dozens of half-empty belts. Here every product gets one part, planned and measured like a factory of its own. The
puzzle solver then places the parts and wires them. Where belts cannot be dealt one by one, splitters mix them, so raw
materials come in on as few belts as can carry them, next to each other.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
import math
import time

from bp_studio.catalog import with_loose
from bp_studio.assemble import Assembler, CellLayout, Factory, Unbuildable, factory_variant, narrow_inputs
from bp_studio.flow import check_flow
from bp_studio.lane_entries import ready
from bp_studio.models import BeaconStrategy, BlueprintVariant, CellInfo, StudioConfig
from bp_studio.modules import module_config
from bp_studio.oracle import _detect_io_ports
from bp_studio.pieces import Piece, Port
from bp_studio.planner import DagSolution, solve_production_dag

MIN_MACHINES = 8  # a product with fewer is made where it is used
MAX_PARTS = 7
BIG = 110  # machines; smaller factories are better built from modules or long rows
SPARE = 1.02  # every part makes a little more than is taken from it
LANES = 1  # lanes between the parts: many belts run there
ROUND_SEC = 20.0
FULLNESS = (0.95, 0.85)  # of the belts between the parts; the second one when the first is too slow in Factorio
LANE_SHARE = 0.56  # more than this on one lane is uneven
MIN_GAIN = 0.004  # of the area, for another round


@dataclass
class Section:
    """One product of the factory. `config` is a plan of its own: products of the other parts come in from outside."""

    item: str
    config: StudioConfig
    dag: DagSolution
    layout: BlueprintVariant | None = None  # one module of it
    copies: int = 1
    real: float = 0.0  # what all its modules make in Factorio


def plan_sections(cfg: StudioConfig) -> list[Section]:
    """The parts in the order of production, or nothing when the factory is better built in another way."""
    plain = BeaconStrategy.NONE if cfg.beacon_strategy == BeaconStrategy.NONE else BeaconStrategy.COMPACT
    stages = solve_production_dag(cfg, beacon_strategy_override=plain).stages
    if len(stages) < 2 or any(len(s.recipe.results) > 1 for s in stages):
        return []
    flow_in = {s.item_name: sum(r for _, r in s.item_inputs_each) * s.exact_machines for s in stages}
    used_by: dict[str, set[str]] = defaultdict(set)
    for s in stages:
        for name, _ in (*s.item_inputs_each, *s.fluid_inputs_each):
            used_by[name].add(s.item_name)
    own = [
        s for s in stages[:-1]
        # What takes more belts than its ingredients (cable) is made next to the machines that use it
        if not (s.recipe.results[0][2] == "item" and s.required_per_sec > flow_in[s.item_name] > 0)
        and (s.exact_machines >= MIN_MACHINES or (len(used_by[s.item_name]) > 2 and s.exact_machines > 2))
    ]
    if not own or len(own) + 1 > MAX_PARTS or sum(s.machine_count for s in stages) < BIG:
        return []
    names = {s.item_name for s in own}
    sections = []
    for s in (*own, stages[-1]):
        outside = sorted({*cfg.supply.external_items, *(names - {s.item_name})})
        rate = s.required_per_sec * SPARE
        c = cfg.model_copy(
            update={"target_recipe": s.recipe.name, "target_items_per_sec": rate, "supply": cfg.supply.model_copy(update={"external_items": outside}),
                    **with_loose(cfg, names - {s.item_name} - set(cfg.supply.external_items))}
        )
        sections.append(Section(s.item_name, c, solve_production_dag(c)))
    return sections


def _piece(v: BlueprintVariant, cfg: StudioConfig, unlabel: bool = False) -> Piece:
    """The whole part with its entries on the left and its exits on the right, without the panels.

    `unlabel`: also without what is written on belts and pipes where there was no room for a panel: inside a bigger
    factory it would read as one more entry or exit.
    """
    into, out = _detect_io_ports(v, cfg)

    def port(p: dict, way: int) -> Port:  # type: ignore[type-arg]
        return Port(p["name"], p["kind"], (p["x"], p["y"]), way if p["kind"] == "fluid" else 4, True)

    body = [e for e in v.entities if e.role != "signpost"]
    if unlabel:
        body = [e.model_copy(update={"icon_name": None, "flow_per_sec": None}) if e.icon_name and e.name != "display-panel" else e for e in body]
    return Piece(body, v.tile_width, v.tile_height, [port(p, 12) for p in into], [port(p, 4) for p in out])


def _uneven(v: BlueprintVariant, p: Piece) -> set[int]:
    """Exits that carry most of their items on one lane."""
    made: dict[tuple[int, int, int], dict[str, float]] = {}
    check_flow(v.entities, {}, True, made=made)
    found = set()
    for k, q in enumerate(p.outputs):
        left, right = (made.get((*q.tile, lane), {}).get(q.item, 0.0) for lane in (0, 1))
        if q.kind == "item" and max(left, right) > LANE_SHARE * (left + right):
            found.add(k)
    return found


class Joiner:
    """Places finished parts and wires them."""

    def __init__(self, sections: list[Section], cfg: StudioConfig, workers: int, full: float, unlabel: bool = False, own_inputs: bool = False) -> None:
        """Raises `Unbuildable` when the parts cannot feed each other."""
        self.cfg = cfg
        self.workers = workers
        self.sections = sections
        self.dags = [solve_production_dag(module_config(s.config, s.copies)) for s in sections]
        self.cells = []
        for s in sections:
            assert s.layout is not None
            v = ready(s.layout, s.config)
            if v is None:
                raise Unbuildable(f"{s.item}: its entries need lanes of their own and there is no room for that")
            rate = min(s.config.target_items_per_sec / s.copies, v.items_per_sec)
            needs, piece = dict(v.raw_inputs_per_sec), _piece(v, s.config, unlabel)
            self.cells.append(CellLayout(s.item, s.copies, piece, rate, needs, max(rate, s.real / s.copies), dict(v.byproducts_per_sec), uneven=_uneven(v, piece), narrow=narrow_inputs(piece)))
        self.solver = Assembler(self.cells, cfg, mixers=True, lanes=LANES, full=full, own_inputs=own_inputs)

    def solve(self, seconds: float, on_better: Callable[[BlueprintVariant], None] = lambda v: None, stop: Callable[[], bool] = lambda: False, round_sec: float = ROUND_SEC) -> list[BlueprintVariant]:
        """Factories found in this time, the smallest one first. It ends early when nothing gets better."""
        best: Factory | None = None
        found: list[BlueprintVariant] = []
        end = time.perf_counter() + seconds
        turn = idle = 0
        while not stop() and (time.perf_counter() < end or (best is None and turn < 2 * math.ceil(seconds / round_sec))) and idle < 3:
            turn += 1
            got = self.solver.solve(round_sec if best is None else round_sec / 2, self.workers, turn, best, tighten=best is not None and turn % 3 == 0, stop=stop)
            if not got or (best is not None and got[0].cost >= best.cost):
                idle += best is not None
                continue
            idle = 0 if best is None or got[0].area < best.area * (1 - MIN_GAIN) else idle + 1
            best = got[0]
            v = factory_variant(best, self.cells, self.dags, self.cfg, f"Parts {best.area}")
            v.cells = [
                CellInfo(item_name=s.item, copies=s.copies, machine_count=sum(e.role == "primary" for e in s.layout.entities if s.layout), made_by="strip") for s in self.sections if s.layout
            ]
            found.insert(0, v)
            on_better(v)
        return found
