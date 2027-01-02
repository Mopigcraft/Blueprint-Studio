"""A line with several products, the other way: every product as a line of its own, joined into one blueprint.

The common factory (`cells`) shares machines between the products. That saves ingredients, not always space: a search for
one product has ready shapes and engines the common one has not. So every product is also searched like an order of its
own, and the finished lines are wired into one blueprint with the exits side by side on the right. Both ways are kept,
and the program's score picks, after the game has measured them.

When one product is an ingredient of another (green circuits of red and blue ones), every line makes only its own
product: one big block of green circuits sends some out and feeds the other blocks, as a person would build it.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import time
from collections.abc import Callable

from bp_studio import judge
from bp_studio.assemble import Unbuildable
from bp_studio.catalog import get_recipe, with_loose
from bp_studio.lane_entries import ready
from bp_studio.models import BlueprintVariant, StudioConfig
from bp_studio.multi import SIM_STRICT, check_backup_static, exits_side_by_side, orders_of, shared_lanes
from bp_studio.module_search import PROOF_TICKS, WARMUP_TICKS as WARMUP
from bp_studio.oracle import ticks_for_rate
from bp_studio.planner import solve_production_dag
from bp_studio.search_state import ContinuousSimJob, SearchBase
from bp_studio.sections import FULLNESS, SPARE, Joiner, Section

APART = "Separate lines"  # the name of the joined lines, by which `smaller_or_apart` knows them
LINES_SHARE = 0.4  # of the time of the whole search for the lines of their own; what they leave goes to the common factory
MIN_LINE_SEC = 8.0
AGAIN_SEC = 45.0  # a line whose quick search found nothing that keeps its rate is searched once more, this long
JOIN_SHARE = 0.06
JOIN_SEC = (4.0, 20.0)  # the least and the most for wiring the finished lines


def smaller_or_apart(ranked: list[tuple[bool, BlueprintVariant]]) -> list[BlueprintVariant]:
    """The lines joined are the sure result of a line with several products: when they keep their rates, another layout
    is shown only when it keeps them too and is smaller. `ranked`: (keeps every rate, layout), best first."""
    sure = next((v for ok, v in ranked if ok and v.variant_id.startswith(APART)), None)
    if sure is None:
        return [v for _, v in ranked]
    return [v for ok, v in ranked if v is sure or ok and v.area < sure.area]


def lines_of(whole: StudioConfig, blocks: bool) -> list[StudioConfig]:
    """An order of its own for every product, with what the other lines take from it on top.

    `blocks`: no line makes another product of the order for itself, it takes it from that one's line."""
    orders = orders_of(whole)
    items = [get_recipe(o.recipe).results[0][0] for o in orders]
    configs = []
    for o, item in zip(orders, items):
        outside = {*whole.supply.external_items, *(set(items) - {item})} if blocks else set(whole.supply.external_items)
        configs.append(whole.model_copy(update={
            "target_recipe": o.recipe, "target_items_per_sec": o.items_per_sec, "more_products": [], "add_lamps": False, "add_roboports": False,
            "supply": whole.supply.model_copy(update={"external_items": sorted(outside)}),
            **with_loose(whole, outside - set(whole.supply.external_items)),
        }))
    for _ in orders:  # more red circuits take more green ones: again until the whole chain knows
        taken = [solve_production_dag(c).raw_inputs_per_sec for c in configs]
        for k, o in enumerate(orders):
            extra = sum(t.get(items[k], 0.0) for j, t in enumerate(taken) if j != k)
            if extra:
                configs[k] = configs[k].model_copy(update={"target_items_per_sec": min(240.0, (o.items_per_sec + extra) * (SPARE if blocks else 1.0))})
    return configs


def feed_each_other(whole: StudioConfig) -> bool:
    """Is a product of this order an ingredient of another one, at any step?"""
    items = {get_recipe(o.recipe).results[0][0] for o in orders_of(whole)}
    return any(
        items & (set(d.raw_inputs_per_sec) | {s.item_name for s in d.stages}) - {get_recipe(c.target_recipe).results[0][0]}
        for c in lines_of(whole, False) for d in (solve_production_dag(c),)
    )


def lines_area(whole: StudioConfig, sections: list[Section]) -> list[dict[str, object]] | None:
    """What the lines of the single products take, each as a blueprint of its own: told beside the layout of all of them.

    None when the sizes cannot be compared: a line is missing or does not keep its rate, the products go into each other
    (a line then makes more than a separate order of it would), or the order asks for roboports, which no line has and which
    can make a factory grow (lamps only go into free tiles inside it).
    The lines come from this very search, with less time than an order of its own: a comparison of the space only."""
    if whole.add_roboports or len(sections) != len(orders_of(whole)) or feed_each_other(whole):
        return None
    if not all(_reaches(s.layout, s.config) for s in sections):
        return None
    return [{"recipe": s.config.target_recipe, "width": s.layout.tile_width, "height": s.layout.tile_height, "area": s.layout.area} for s in sections]


class Apart(SearchBase):
    def _run_apart(
        self, sim: ContinuousSimJob, whole: StudioConfig, walls: dict[str, BlueprintVariant], finished: Callable[..., BlueprintVariant],
    ) -> None:
        """Put `walls["apart"]` in place: the lines of the single products joined. Nothing when it cannot be done (says why)."""
        ways = (True, False) if feed_each_other(whole) else (False,)
        for blocks in ways:
            if blocks:
                sim.log("One product goes into another: a block for each, and the blocks feed each other.")
            if "apart" not in walls and not sim.stop_requested:
                self._join_lines(sim, whole, walls, finished, lines_of(whole, blocks), LINES_SHARE / len(ways) if not blocks else LINES_SHARE)

    def _join_lines(
        self, sim: ContinuousSimJob, whole: StudioConfig, walls: dict[str, BlueprintVariant], finished: Callable[..., BlueprintVariant],
        configs: list[StudioConfig], share: float,
    ) -> None:
        orders = orders_of(whole)
        each = max(MIN_LINE_SEC, sim.req.max_time_sec * share / len(orders))
        sim.step("parts", products=len(orders))
        sections: list[Section] = []
        for k, (o, cfg) in enumerate(zip(orders, configs), 1):
            if sim.stop_requested:
                return
            sim.engine_used = f"Separate lines {k}/{len(orders)}: {o.recipe}"
            sim.phase = "Searching a line of its own for every product..."
            best = self._own_line(sim, cfg, f"{sim.sim_id}_line{k}", each)
            if (best is None or not _reaches(best, cfg)) and not sim.stop_requested and each < AGAIN_SEC:
                sim.log(f"No line for {o.recipe} keeps its rate yet: searching once more, for longer.")
                again = self._own_line(sim, cfg, f"{sim.sim_id}_line{k}again", AGAIN_SEC)
                if again is not None and (best is None or _reaches(again, cfg)):
                    best = again
            if best is None:
                sim.log(f"No line of its own for {o.recipe}, so the products cannot be built apart.")
                return
            rate = judge.rate_of(best) or 0.0
            sim.log(f"Line of its own for {o.recipe}: {best.tile_width}x{best.tile_height}, {rate or 'not measured'}/s.")
            sections.append(Section(get_recipe(o.recipe).results[0][0], cfg, solve_production_dag(cfg), layout=best, real=rate))
        sim.lines_apart = lines_area(whole, sections)
        sim.engine_used = "Joining the separate lines"
        sim.phase = "Wiring the lines into one blueprint..."
        seconds = min(JOIN_SEC[1], max(JOIN_SEC[0], sim.req.max_time_sec * JOIN_SHARE))
        within = {m for s in sections for m in shared_lanes(s.layout, s.config)}
        why = "no way to wire them was found"
        short: BlueprintVariant | None = None  # joined, but too slow in the simulator
        # Common inputs first; when that cannot be wired or starves a line, every line gets inputs of its own
        for own_inputs, full in ((False, FULLNESS[0]), (False, FULLNESS[1]), (True, FULLNESS[0]), (True, FULLNESS[1])):
            try:
                joiner = Joiner(sections, whole, whole.cpu_workers, full, unlabel=True, own_inputs=own_inputs)
                found = joiner.solve(seconds, stop=lambda: sim.stop_requested, round_sec=seconds)
            except (Unbuildable, RuntimeError) as exc:
                why = str(exc)
                continue
            for v in found:  # the smallest one first
                v.variant_id = APART
                made = finished(v, 1)
                ok, reason = exits_side_by_side(made, whole)
                problems = [*([] if ok else [reason]), *check_backup_static(made, whole, within), *made.flow_problems]
                if problems:
                    why = problems[0]
                    sim.log(f"Wiring of {made.tile_width}x{made.tile_height} left out: {why}.")
                    continue
                if not self._keeps_up(made, whole):
                    sim.log(f"Wiring of {made.tile_width}x{made.tile_height}: too slow in the simulator.")
                    short = short or made
                    continue
                walls["apart"] = made
                sim.log(f"Separate lines joined: {made.tile_width}x{made.tile_height}, {made.area} tiles{', inputs of their own' if own_inputs else ''}.")
                return
            if sim.stop_requested:
                return
        if short is not None:  # the game has the last word
            walls["apart"] = short
            sim.log(f"Separate lines joined: {short.tile_width}x{short.tile_height}, but too slow in the simulator.")
            return
        sim.log(f"The separate lines could not be joined: {why}.")

    @staticmethod
    def _keeps_up(v: BlueprintVariant, whole: StudioConfig) -> bool:
        """Every product at its rate in the simulator; also true when the simulator cannot say."""
        if not judge.available():
            return True
        got = judge.product_rates([v], whole, max(PROOF_TICKS, *(ticks_for_rate(o.items_per_sec) for o in orders_of(whole))), WARMUP)[0]
        return got is None or all(got.get(p.item, 0.0) >= p.planned * SIM_STRICT for p in v.products)

    def _own_line(self, sim: ContinuousSimJob, cfg: StudioConfig, name: str, seconds: float) -> BlueprintVariant | None:
        """The best layout the normal search finds for one product."""
        own = {"config": cfg, "max_time_sec": seconds, "save_result": False, "book": False}
        if sim.req.modules in ("long_rows", "repeat"):  # ways that have no one exit to join to
            own["modules"] = "row"
        child = ContinuousSimJob(name, sim.req.model_copy(update=own))
        with ThreadPoolExecutor(1) as pool:
            job = pool.submit(self._run_continuous_sim, child)
            while not job.done():
                time.sleep(0.2)
                child.stop_requested |= sim.stop_requested
                sim.elapsed_sec = round(time.perf_counter() - sim.started_at, 2)
        if child.error:
            sim.log(f"{cfg.target_recipe}: {child.error}")
        # The router fills both lanes of an entry with one thing. A layout that wants it otherwise gets its entries made ready,
        # and where there is no room for that, another layout is taken: joined as it is, it would stand still
        wirable = [w for v in child.variants if (w := ready(v, cfg)) is not None]
        return next(iter([*(v for v in wirable if _reaches(v, cfg)), *wirable]), None)


def _reaches(v: BlueprintVariant, cfg: StudioConfig) -> bool:
    """Known to keep its rate; a layout that nobody measured yet is worked through in the simulator."""
    need, rate = min(cfg.target_items_per_sec, v.items_per_sec), judge.rate_of(v)
    if rate is None and judge.available():
        got = judge.rates([v], cfg, max(PROOF_TICKS, ticks_for_rate(need)), WARMUP)[0]
        return got is not None and got >= need * SIM_STRICT
    return judge.reaches(rate or 0.0, need, cfg.target_recipe)
