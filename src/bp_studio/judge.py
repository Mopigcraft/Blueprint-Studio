"""The simulator before the game: it settles what is clear, Factorio gets the rest and always the finished factory.

- One cell or one row (`measure_cell`): "yes" and "no" of the simulator count. Near the limit, or when the simulator does
  not know the layout (pumps, a machine without power), the game measures it.
- A whole factory (`worth_testing`): the simulator only leaves out what is clearly too slow. A result that is shown as
  measured was measured in the game.

BP_STUDIO_SIMULATOR=0 turns it off, any other value is the path of the program. Without the program all goes to the game.

Without a game (the browser, a computer without Factorio) the simulator judges alone (`alone`): a rate counts only from
`STRICT` of the plan, there is nobody to ask about a close one. Its rates are kept apart from measured ones, in
`simulated_items_per_sec`, and a layout it does not know stays, not checked.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
import hashlib
import json
import math
import os
import subprocess
import threading

from bp_studio import simulator
from bp_studio.catalog import BURNERS, POLES, research_of
from bp_studio.models import BlueprintVariant, StudioConfig
from bp_studio.multi import is_multi, planned_rates, target_items, worst_share
from bp_studio.oracle import loop_times, oracle_available, reaches_rate, verify_variants_in_factorio
from bp_studio.planner import _short
from bp_studio.procs import Stopped

LIMIT = 0.97  # of the plan, as `oracle.reaches_rate`
MACHINES_FOR_LONG = 18  # as in the game: a bigger layout needs a longer run-up
SHORT_WARMUP, WARMUP = 14_400, 72_000
STRICT = 0.98  # of the plan, when the simulator judges alone: from 95 to 98% it was sometimes wrong

_SEEN: dict[str, float] = {}  # what a layout made: the simulator always gives the same answer to the same question
_SEEN_LOCK = threading.Lock()
SEEN_MOST = 500

_SIM_ONLY = threading.local()


def is_simulator_only() -> bool:
    """True inside `with simulator_only():`, forcing simulator checks even when Factorio is installed."""
    return bool(getattr(_SIM_ONLY, "on", False))


@contextmanager
def simulator_only(enabled: bool = True) -> Iterator[None]:
    """Run checks in the simulator only for this thread (used by MCP when verify_in_game=False)."""
    prev = is_simulator_only()
    if enabled:
        _SIM_ONLY.on = True
    try:
        yield
    finally:
        _SIM_ONLY.on = prev


def available() -> bool:
    return os.environ.get("BP_STUDIO_SIMULATOR") != "0" and (simulator.IN_PAGE is not None or simulator.SIM_BIN.is_file())


def alone() -> bool:
    """No game here (or simulator-only was asked for), so what the simulator says is all there is."""
    return available() and (is_simulator_only() or not oracle_available())


def checked() -> bool:
    """Is there anything that can tell what a layout makes?"""
    return oracle_available() or available()


def place() -> str:
    """Where rates come from, as the log names it."""
    return "the simulator" if alone() else "Factorio"


def reaches(rate: float, needed: float, recipe: str = "") -> bool:
    """`oracle.reaches_rate`, or the stricter rule of the simulator alone."""
    return rate > 0 and rate >= needed * STRICT if alone() else reaches_rate(rate, needed, recipe)


def rate_of(v: BlueprintVariant) -> float | None:
    """What a layout is known to make: measured in the game, or without a game worked through in the simulator."""
    return v.simulated_items_per_sec if alone() else v.real_items_per_sec


def note(v: BlueprintVariant, rate: float | None) -> None:
    """Keeps a rate where it belongs: a simulated one is never shown as measured."""
    if alone():
        v.simulated_items_per_sec = rate
    else:
        v.real_items_per_sec = rate


def simulated_report(
    variants: Sequence[BlueprintVariant], cfg: StudioConfig, measure_ticks: int, warmup: int | None = None,
    timeout_sec: float | None = None, stop: Callable[[], bool] | None = None, own: dict[str, StudioConfig] | None = None,
    enough: Callable[[dict[str, float]], bool] | None = None,  # the simulator is quick: it looks at everything
) -> dict:
    """The answer of `verify_variants_in_factorio` from the simulator. A layout it does not know has no result."""
    if is_multi(cfg) and not own:
        from bp_studio.catalog import get_recipe
        from bp_studio.multi import orders_of

        got_m = product_rates(variants, cfg, measure_ticks, warmup, stop, cfg.cpu_workers)
        first = target_items(cfg)[0]
        results = [
            {
                "variant_id": v.variant_id,
                "real_items_per_sec": _short(r[first]),
                "real_products": r,
                "products": [
                    {
                        "recipe": o.recipe,
                        "item": get_recipe(o.recipe).results[0][0],
                        "planned": o.items_per_sec,
                        "measured": None,
                        "simulated": r.get(get_recipe(o.recipe).results[0][0], 0.0),
                    }
                    for o in orders_of(cfg)
                ],
            }
            for v, r in zip(variants, got_m) if r is not None
        ]
        return {"ok": True, "error": None, "stopped": False, "results": results}
    if own:
        got = [rates([v], own.get(v.variant_id, cfg), measure_ticks, warmup, stop)[0] for v in variants]
    else:
        got = rates(variants, cfg, measure_ticks, warmup, stop, cfg.cpu_workers)
    results = [{"variant_id": v.variant_id, "real_items_per_sec": _short(r)} for v, r in zip(variants, got) if r is not None]
    return {"ok": True, "error": None, "stopped": False, "results": results}


def checker(game: Callable[..., dict]) -> Callable[..., dict]:
    """The test of finished layouts: `game` (`verify_variants_in_factorio`), or the simulator when it is alone."""
    return simulated_report if alone() else game


def powered(v: BlueprintVariant) -> bool:
    """Is everything that needs power near a pole, and do all poles hang together? The simulator takes power as given."""
    poles = [(e.x + e.width / 2, e.y + e.height / 2, POLES[e.name]) for e in v.entities if e.name in POLES]
    if not poles:
        return False
    for e in v.entities:
        if e.name in BURNERS or not (e.recipe or e.name.endswith("inserter") or e.name in ("beacon", "roboport") or e.condition):
            continue
        x, y = e.x + e.width / 2, e.y + e.height / 2
        if not any(abs(x - px) < (p.supply_area_size + e.width) / 2 and abs(y - py) < (p.supply_area_size + e.height) / 2 for px, py, p in poles):
            return False
    joined, todo = {0}, [0]
    while todo:
        ax, ay, a = poles[todo.pop()]
        for i, (bx, by, b) in enumerate(poles):
            if i not in joined and math.hypot(ax - bx, ay - by) <= min(a.wire_reach, b.wire_reach) + 1e-6:
                joined.add(i)
                todo.append(i)
    return len(joined) == len(poles)


def product_rates(
    variants: Sequence[BlueprintVariant], cfg: StudioConfig, measure: int, warmup: int | None = None,
    stop: Callable[[], bool] | None = None, threads: int = 1,
) -> list[dict[str, float] | None]:
    """Per-product rates from the simulator for multi-product layouts; None = simulator cannot say."""
    out: list[dict[str, float] | None] = [None] * len(variants)
    specs = {}
    for i, v in enumerate(variants):
        run_up = warmup or (SHORT_WARMUP if sum(1 for e in v.entities if e.recipe) <= MACHINES_FOR_LONG else WARMUP)
        run_up, window = loop_times([v], run_up, measure)
        try:
            if powered(v):
                specs[i] = simulator.spec_of(v, cfg, research_of(cfg), run_up, window)
        except (ValueError, KeyError, IndexError):
            pass
    if not specs:
        return out
    try:
        done = simulator.run(list(specs.values()), max(1, min(threads, len(specs))), stop=stop)
    except Stopped:
        raise
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired):
        return out
    for (i, _), o in zip(specs.items(), done):
        if "error" not in o:
            out[i] = simulator.product_rates_of(variants[i], cfg, o)
    return out


def rates(
    variants: Sequence[BlueprintVariant], cfg: StudioConfig, measure: int, warmup: int | None = None,
    stop: Callable[[], bool] | None = None, threads: int = 1,
) -> list[float | None]:
    """What every layout makes in the simulator; None = it cannot say. Raises `Stopped` like a measurement in the game."""
    out: list[float | None] = [None] * len(variants)
    specs = {}
    for i, v in enumerate(variants):
        run_up = warmup or (SHORT_WARMUP if sum(1 for e in v.entities if e.recipe) <= MACHINES_FOR_LONG else WARMUP)
        run_up, window = loop_times([v], run_up, measure)
        try:
            if powered(v):
                specs[i] = simulator.spec_of(v, cfg, research_of(cfg), run_up, window)
        except (ValueError, KeyError, IndexError):
            pass  # not known to the simulator (`Unsupported` is a ValueError): the game decides
    # The same layout is asked about up to three times: is it worth a test, what does it make, and once more at the end. A big
    # factory takes 5 to 10 seconds each time
    names = {i: hashlib.sha1(json.dumps(s, sort_keys=True).encode()).hexdigest() for i, s in specs.items()}
    with _SEEN_LOCK:
        for i, name in names.items():
            if name in _SEEN:
                out[i] = _SEEN[name]
                del specs[i]
    if not specs:
        return out
    try:
        done = simulator.run(list(specs.values()), max(1, min(threads, len(specs))), stop=stop)
    except Stopped:
        raise
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired):
        return out
    for (i, spec), o in zip(specs.items(), done):
        if "error" not in o:  # only the browser gives one report its own error
            out[i] = rate = simulator.rate_of(spec, o)
            with _SEEN_LOCK:
                _SEEN[names[i]] = rate
                while len(_SEEN) > SEEN_MOST:
                    del _SEEN[next(iter(_SEEN))]
    return out


def measure_cell(
    v: BlueprintVariant, cfg: StudioConfig, stop: Callable[[], bool] | None, ticks: int, needed: float, count: Counter[str] | None = None,
) -> float | None:
    """The rate of a cell. `needed`: the least that is good enough. The simulator answers, or the game when it is too close to tell.
    Without a game the simulator always answers, and None means it does not know this layout."""
    count = Counter() if count is None else count
    if available():
        rate = rates([v], cfg, ticks, stop=stop)[0]
        if alone():
            count["simulator"] += 1
            return rate
        if rate is not None and simulator.verdict(rate, needed / LIMIT) != "close":
            count["simulator"] += 1
            return rate
    count["game"] += 1
    report = verify_variants_in_factorio([v], cfg, measure_ticks=ticks, stop=stop)
    if report.get("stopped"):
        raise Stopped("stopped")
    if not report["ok"]:
        raise RuntimeError(f"Factorio could not verify a cell: {report['error']}")
    return float(report["results"][0]["real_items_per_sec"])


def measure_rows(
    todo: Sequence[tuple[BlueprintVariant, StudioConfig, float]], stop: Callable[[], bool] | None, ticks: int, count: Counter[str] | None = None,
) -> list[float | None]:
    """`measure_cell` for some layouts at once, each with a plan and a needed rate of its own. Those the simulator is not sure
    of share one start of the game: four take as long there as one."""
    count = Counter() if count is None else count
    out: list[float | None] = [None] * len(todo)
    ask = []
    for i, (v, cfg, needed) in enumerate(todo):
        rate = rates([v], cfg, ticks, stop=stop)[0] if available() else None
        if alone() or (rate is not None and simulator.verdict(rate, needed / LIMIT) != "close"):
            count["simulator"] += 1
            out[i] = rate
        else:
            ask.append(i)
    if ask:
        count["game"] += 1
        named = {i: todo[i][0].model_copy(update={"variant_id": f"row {i}"}) for i in ask}  # rows of two sizes may share a name
        report = verify_variants_in_factorio(list(named.values()), todo[ask[0]][1], measure_ticks=ticks, stop=stop,
                                             own={named[i].variant_id: todo[i][1] for i in ask})
        if report.get("stopped"):
            raise Stopped("stopped")
        if not report["ok"]:
            raise RuntimeError(f"Factorio could not verify the rows: {report['error']}")
        got = {r["variant_id"]: float(r["real_items_per_sec"]) for r in report["results"]}
        for i in ask:
            out[i] = got.get(f"row {i}")
    return out


def too_slow(variants: Sequence[BlueprintVariant], cfg: StudioConfig, needed: float, ticks: int, long_warmup: int,
             stop: Callable[[], bool] | None = None) -> dict[str, float]:
    """The layouts that clearly miss `needed` items a second, also after the long run-up: id -> their rate in the simulator."""
    left = list(variants) if available() else []
    slow: dict[str, float] = {}
    planned = planned_rates(cfg) if is_multi(cfg) else None
    for warmup in (WARMUP, long_warmup):
        if not left:
            break
        try:
            if planned is not None:
                got_m = product_rates(left, cfg, ticks, warmup, stop, cfg.cpu_workers)
                slow = {
                    v.variant_id: worst_share(r, planned)
                    for v, r in zip(left, got_m)
                    if r is not None and simulator.verdict(worst_share(r, planned), 1.0) == "no"
                }
            else:
                got = rates(left, cfg, ticks, warmup, stop, cfg.cpu_workers)
                slow = {v.variant_id: r for v, r in zip(left, got) if r is not None and simulator.verdict(r, needed) == "no"}
        except Stopped:
            return {}
        left = [v for v in left if v.variant_id in slow]
    return slow


def worth_testing(variants: list[BlueprintVariant], cfg: StudioConfig, needed: float, ticks: int, long_warmup: int,
                  stop: Callable[[], bool] | None = None) -> list[BlueprintVariant]:
    """Without the ones that are clearly too slow. When none is left all of them stay: then the game has the last word."""
    slow = too_slow(variants, cfg, needed, ticks, long_warmup, stop)
    return [v for v in variants if v.variant_id not in slow] or variants
