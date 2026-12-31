"""One order on Fulgora: so much of one product a minute, made from scrap.

The order says the product, the amount and the best belt the player has. From it come: the scrap needed, the line (the
ordinary search, sources "Fulgora"), and the whole factory as one construction: the loop that sorts and recycles the
scrap, the line beside it and logistic robots between them (`scrap_ring.py`). The book holds that as page 1, then the
loop alone and the line alone for who wants to place them apart.

    order = Order("electromagnetic-science-pack", per_min=30)
    result = plan(order)                 # the scrap and the loop, at once
    lines = search_lines(order)          # minutes: the search of the application
    text = book(result, lines)

`summary(result, lines)` is what a page can show: with it, what the player has to bring.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass, field, replace
from functools import lru_cache
import json
import math
import time
from typing import Any, Callable
import zlib

from pydantic import BaseModel, Field

from bp_studio import locale_names, scrap_block, scrap_ring, scrap_ring_test, storms, words
from bp_studio.catalog import BELTS, RECIPES
from bp_studio.exporter import to_draftsman_blueprint
from bp_studio.models import BlueprintVariant, StudioConfig, SupplyChoices
from bp_studio.oracle import find_factorio_exe
from bp_studio.planner import solve_production_dag
from bp_studio.scrap_block import RECYCLE, WATER, ScrapError

RESERVE = 1.1  # so much more of every input than the line takes: the scrap is chance
FROM_PUMPS = ("heavy-oil",)  # fluids the planet gives: a pump in its sea
BELT_HEADROOM = 1.25  # the loop carries what comes out of the recyclers again
MOST_LOOPS = 8  # an order larger than one belt of scrap is built as at most so many equal factories, one under another


@dataclass(frozen=True)
class Order:
    product: str
    per_min: float
    belt: str | None = None  # the best belt the player has; None: whatever the scrap needs

    @property
    def per_sec(self) -> float:
        return self.per_min / 60

    def config(self, **more: Any) -> StudioConfig:
        """The line of this order, as the search of the application takes it."""
        if self.belt:
            more.setdefault("belt_tier", self.belt)
        return StudioConfig(target_recipe=self.product, target_items_per_sec=self.per_sec,
                            supply=SupplyChoices(planet_preset="fulgora_scrap_bus"), **more)


# The words of the book that goes into the game; other languages come from words/<code>.json ("scrap")
TEXT = words.section("scrap", {
    "en": {"book": "{name} {n}/min from scrap", "whole": "1 {name} {n}/min", "ring": "2 Scrap loop alone", "line": "3 Line alone",
           "book_about": "1: the whole factory. 2 and 3: its two halves, to place them apart.",
           "scrap_in": "Scrap {n}/s in on the left, on a {belt}.", "out": "{name} leaves on the right.",
           "oil_in": "{name}: one pipe in at the {edge}.", "edge_top": "top edge", "edge_bottom": "bottom edge", "edge_left": "left edge", "edge_right": "right edge",
           "loops": "{n} equal factories, one under another; each has its own belt of scrap.", "times": "Place it {n} times.",
           "robots": "Put {n} logistic robots into the roboports. The requester chests need the research Logistic system.",
           "power": "Power from your grid: about {avg} MW, up to {peak} MW.", "warm": "Full speed after about {m} minutes.",
           "ring_about": "The loop with its recyclers and chests, with roboports of its own. The line must be in the same logistic network.",
           "line_about": "The line with its requester chests, with roboports of its own. It takes from the chests of page 2 in the same logistic network."},
    "pl": {"book": "{name} {n}/min ze złomu", "whole": "1 {name} {n}/min", "ring": "2 Sama pętla złomu", "line": "3 Sama linia",
           "book_about": "1: cała fabryka. 2 i 3: jej dwie połowy, do postawienia osobno.",
           "scrap_in": "Złom {n}/s wchodzi z lewej, na taśmie: {belt}.", "out": "{name} wychodzi z prawej.",
           "oil_in": "{name}: jedna rura, {edge}.", "edge_top": "od górnej krawędzi", "edge_bottom": "od dolnej krawędzi", "edge_left": "od lewej krawędzi", "edge_right": "od prawej krawędzi",
           "loops": "Równe fabryki jedna pod drugą, liczba: {n}. Każda ma własną taśmę ze złomem.", "times": "Postaw tyle razy: {n}.",
           "robots": "Włóż {n} robotów logistycznych do roboportów. Skrzynie zamawiające wymagają badania „System logistyczny”.",
           "power": "Prąd z Twojej sieci: średnio ok. {avg} MW, najwyżej {peak} MW.", "warm": "Pełne tempo po ok. {m} minutach.",
           "ring_about": "Pętla z recyklerami i skrzyniami, z własnymi roboportami. Linia musi być w tej samej sieci logistycznej.",
           "line_about": "Linia ze skrzyniami zamawiającymi, z własnymi roboportami. Bierze ze skrzyń strony 2 w tej samej sieci logistycznej."},
})


def _say(lang: str) -> tuple[dict[str, str], Callable[[str], str]]:
    """The words of the language and the name of a thing in it (the English one without the game)."""
    lang = words.norm(lang)
    table = locale_names.names(lang)
    return TEXT[lang], lambda name: table.get(name) or name.replace("-", " ").capitalize()  # as the game writes them


class TooMuch(ScrapError):
    """The order is larger than the loops can give: `share` of it is there with the most scrap of one loop (`most` a second)."""

    def __init__(self, worst: str, share: float, most: float) -> None:
        super().__init__(f"Too much: {worst} is short even with {most:g} scrap a second; order at most {share * 100:.0f}% of this")
        self.worst, self.share, self.most = worst, share, most


class OrderRequest(BaseModel):
    """What a page or an agent sends: the order in plain fields. Fields of older versions (quality) are passed over."""

    product: str
    per_min: float = Field(gt=0, le=100_000)
    belt: str | None = None
    lang: str = "en"  # of the words in the book

    def order(self) -> Order:
        if self.belt is not None and self.belt not in BELTS:
            raise ScrapError(f"Belt: {', '.join(BELTS)}, not {self.belt}")
        if self.product not in products():
            raise ScrapError(f"{self.product} cannot be made from scrap")
        return Order(self.product, self.per_min, self.belt)


@lru_cache(maxsize=1)
def products() -> tuple[str, ...]:
    """The recipes for items whose line takes nothing but what scrap and pumps give."""
    out = []
    for name, recipe in RECIPES.items():
        if recipe.results[0][2] != "item":
            continue
        try:
            needs_of(Order(name, 60))
        except Exception:  # not from scrap, or not planned at all
            continue
        out.append(name)
    return tuple(out)


@lru_cache(maxsize=1)
def of_fulgora() -> tuple[str, ...]:
    """Those of `products` that belong to this planet: made only here, or with holmium in them. The science comes first."""
    from draftsman.data import recipes

    raw = recipes.raw
    here = {name for name in products() for c in raw.get(name, {}).get("surface_conditions") or [] if c.get("property") == "magnetic-field" and c.get("min", 0) > 90}
    holmium = {"holmium-ore"}
    while more := {r.results[0][0] for r in RECIPES.values() if any(i[0] in holmium for i in r.ingredients)} - holmium:
        holmium |= more
    own = [n for n in products() if n in here or n in holmium]
    return tuple(sorted(own, key=lambda n: (not n.endswith("science-pack"), n not in here)))


def most_per_min(order: Order) -> int:
    """The largest whole amount a minute that MOST_LOOPS loops can give, for an order that is too large (0: none)."""
    low, high = 0, max(0, math.ceil(order.per_min))
    while low < high:
        mid = (low + high + 1) // 2
        try:
            scrap_needed(needs_of(replace(order, per_min=mid)), order.belt)
            low = mid
        except TooMuch:
            high = mid - 1
    return low * MOST_LOOPS


@dataclass
class ScrapOrder:
    """What one loop of the order is given and makes; the player gets `loops` of them, all the same."""

    order: Order  # of one loop
    scrap_per_sec: float
    needs: dict[str, float]  # what the line takes a second, fluids too
    bottleneck: str  # the input that decides how much scrap it is
    outside: list[str]  # what the player brings: pumps
    belt: str  # of the loop
    loops: int = 1
    asked: Order | None = None  # the whole order, when there are several loops
    _made: list[tuple[Any, ...]] = field(default_factory=list, repr=False, compare=False)  # `make`
    _ring: list[scrap_ring.Factory] = field(default_factory=list, repr=False, compare=False)  # `loop_of`


def needs_of(order: Order) -> dict[str, float]:
    """What the line of the order takes a second, from the plan."""
    if not (math.isfinite(order.per_min) and order.per_min > 0):
        raise ScrapError(f"Amount per minute: more than 0, not {order.per_min}")
    needs = {name: rate for name, rate in solve_production_dag(order.config()).raw_inputs_per_sec.items() if rate > 1e-9}
    unknown = sorted(n for n in needs if n not in RECYCLE and n != WATER and n not in FROM_PUMPS)
    if unknown:
        raise ScrapError(f"Scrap does not give {', '.join(unknown)}, which {order.product} needs")
    if not set(needs) - set(FROM_PUMPS):
        raise ScrapError(f"{order.product} takes nothing from scrap")
    return needs


def _shares(scrap: float, needs: dict[str, float]) -> dict[str, float]:
    """How much of each need there is at so much scrap, as a share of it."""
    wanted = scrap_ring._wanted({n: r for n, r in needs.items() if n not in FROM_PUMPS})
    there = scrap_block.sums(scrap, {n: r * RESERVE for n, r in wanted.items()}).supply
    return {n: there.get(n, 0.0) / (r * RESERVE) for n, r in wanted.items()}


def scrap_needed(needs: dict[str, float], belt: str | None = None) -> tuple[float, str]:
    """The scrap a second (in tenths) that gives every need with the reserve, at least scrap_ring.LEAST_SCRAP, and the need that decides it."""
    most = scrap_block.MAX_SCRAP if belt is None else min(scrap_block.MAX_SCRAP, round(BELTS[belt].items_per_sec / BELT_HEADROOM, 1))
    shares = _shares(most, needs)
    worst = min(shares, key=shares.__getitem__)
    if shares[worst] < 1:
        raise TooMuch(worst, shares[worst], most)
    low, high = 10, round(most * 10)  # tenths
    while low < high:
        mid = (low + high) // 2
        if min(_shares(mid / 10, needs).values()) >= 1:
            high = mid
        else:
            low = mid + 1
    shares = _shares(high / 10, needs)
    return max(scrap_ring.LEAST_SCRAP, high / 10), min(shares, key=shares.__getitem__)


def plan(order: Order) -> ScrapOrder:
    """One loop, or as few equal ones as the order takes when one belt of scrap cannot feed it."""
    part, loops, needs = order, 1, needs_of(order)
    short: TooMuch | None = None
    while True:
        try:
            scrap, bottleneck = scrap_needed(needs, order.belt)
            break
        except TooMuch as exc:
            short = short or exc
            loops = max(loops + 1, min(MOST_LOOPS + 1, math.ceil(1 / max(short.share, 1e-9) - 1e-9)))
            if loops > MOST_LOOPS:
                raise short from None
            part = replace(order, per_min=math.ceil(order.per_min / loops))
            needs = needs_of(part)
    return ScrapOrder(part, scrap, needs, bottleneck, [n for n in needs if n in FROM_PUMPS], order.belt or scrap_ring._belt_for(scrap), loops, order)


def search_lines(order: Order, seconds: float = 150.0, workers: int = 3, seed: int | None = None) -> list[BlueprintVariant]:
    """The lines of the order, best first, as the application would search them. Takes minutes."""
    from bp_studio.search_state import SimRequest
    from bp_studio.sessions import StudioSessionManager

    manager = StudioSessionManager()
    req = SimRequest(config=plan(order).order.config(cpu_workers=workers, add_lamps=False), max_time_sec=seconds, simulator_only=True,
                     auto_verify_oracle=False, save_result=False, seed=seed)
    sim = manager.get_sim(manager.start_simulation(req))
    assert sim is not None
    while sim.status in ("running", "verifying"):
        time.sleep(1.0)
    if not sim.variants:
        raise ScrapError(f"No line found for {order.product}: {sim.error or sim.stop_reason}")
    return list(sim.variants)


@dataclass
class Made:
    """The three layouts of an order. `whole` is None when the loop and the line cannot be put together (`why`)."""

    whole: scrap_ring.Factory | None
    ring: scrap_ring.Factory
    line: scrap_ring.Factory | None  # None when its stations find no room
    found: BlueprintVariant  # the line as the search gave it
    why: str | None
    game_per_min: float | None = None  # what `one` made in the game; None: it was not run
    one: scrap_ring.Factory | None = None  # one loop with its line; `whole` is this, or several of them in one blueprint
    apart: bool = False  # several loops that could not be put into one blueprint: `whole` is one, to be placed so many times


CHECKED_AT_MOST = 3  # layouts run in the game before the best of them is given out anyway
CHECK_HOURS = (60, 60)  # minutes from nothing, then minutes that count


def can_check() -> bool:
    return find_factorio_exe() is not None


def game_check(result: ScrapOrder, stop: Callable[[], bool] | None = None) -> Callable[[scrap_ring.Factory], float | None]:
    """What a factory of the order makes a minute in the game, after an hour from nothing. None: the game did not say."""
    def run(factory: scrap_ring.Factory) -> float | None:
        phases = [scrap_ring_test.Phase("fill", CHECK_HOURS[0]), scrap_ring_test.Phase("measured", CHECK_HOURS[1])]
        got = scrap_ring_test.measure(factory, result.order.config(), result.scrap_per_sec, phases, timeout_sec=900, stop=stop)
        if not got.get("ok") or (stop and stop()) or len(got["phases"]) < 2:
            return None
        return float(got["phases"][1]["product_per_minute"])
    return run


def _holding(result: ScrapOrder, found: list[scrap_ring.Factory],
             check: Callable[[scrap_ring.Factory], float | None]) -> tuple[scrap_ring.Factory, float | None]:
    """The first layout that makes the order in the game; when none of those run does, the one that made the most.
    The same sums give layouts that differ by some per cent in the game: which line the search finds is chance."""
    tried: list[tuple[float, scrap_ring.Factory]] = []
    ran: set[tuple[int, scrap_ring.Shape]] = set()
    for factory in found:
        kind = (factory.variant.tile_width * factory.variant.tile_height, factory.shape)
        if kind in ran:  # the same loop with the line a step aside tells nothing new
            continue
        ran.add(kind)
        got = check(factory)
        if got is None:
            break
        if got >= math.floor(result.order.per_min):
            return factory, got
        tried.append((got, factory))
        if len(tried) >= CHECKED_AT_MOST:
            break
    if not tried:
        return found[0], None
    got, factory = max(tried, key=lambda t: t[0])
    return factory, got


def make(result: ScrapOrder, lines: list[BlueprintVariant] | BlueprintVariant,
         check: Callable[[scrap_ring.Factory], float | None] | None = None) -> Made:
    """Of the lines of the search and the ways to join them to the loop the layout to give out (`scrap_ring.preferred`);
    with `check` the first of them that holds the order in the game."""
    lines = lines if isinstance(lines, list) else [lines]
    for known, made in result._made:
        if known is lines[0] and (check is None or made.game_per_min is not None):
            return made
    guarded = [storms.with_rods(line) for line in lines[:4]]  # lightning rods take ground: stand them first
    config, why, whole, found, got = result.order.config(), None, None, guarded[0], None
    layouts: list[scrap_ring.Factory] = []
    of: dict[int, BlueprintVariant] = {}
    for line in guarded:
        try:
            for factory in scrap_ring.layouts(result.scrap_per_sec, result.needs, line, config, result.belt):
                layouts.append(factory)
                of[id(factory)] = line
        except ScrapError as exc:
            why = why or str(exc)
    if layouts:
        layouts = scrap_ring.preferred(layouts)
        whole, got = _holding(result, layouts, check) if check else (layouts[0], None)
        found = of[id(whole)]
    ring = scrap_ring.ring_alone(result.scrap_per_sec, result.needs, result.belt, whole.shape if whole else None)
    robots = whole.robots if whole else scrap_ring.ROBOTS_EACH * 2
    try:
        line = scrap_ring.line_alone(result.scrap_per_sec, result.needs, found, config, robots, result.belt)
    except ScrapError as exc:
        if whole is None:
            raise
        line, why = None, str(exc)  # the whole factory is there; only the line on its own is not
    one, apart = whole, False
    if whole and result.loops > 1:
        try:
            whole = scrap_ring.stacked(whole, result.loops)
        except ScrapError:
            apart = True
    made = Made(whole, ring, line, found, None if whole else why, got, one, apart)
    result._made[:] = [(lines[0], made)]
    return made


def loop_of(result: ScrapOrder) -> scrap_ring.Factory:
    """The loop alone, the smallest one: what can be shown before there is a line."""
    if not result._ring:
        result._ring.append(scrap_ring.ring_alone(result.scrap_per_sec, result.needs, result.belt))
    return result._ring[0]


# -- what the player brings --
def power_mw(factory: scrap_ring.Factory) -> tuple[int, int]:
    """About what the grid gives: on average, and at the most (every machine at work, every roboport charging).
    Measured in the game the average is between half and seven tenths of what all the machines take together."""
    full = factory.variant.power_mw + factory.robots * 0.02
    return max(1, round(full * 0.7)), max(1, round(full + factory.roboports))


def warm_minutes(scrap: float) -> int:
    """Minutes from nothing to the full rate, as measured: the small orders were there between 6 and 23 minutes, the
    larger ones between 5 and 14."""
    return 30 if scrap < 10 else 15


# -- blueprints --
def _exported(variant: BlueprintVariant, config: StudioConfig, label: str, description: str) -> dict[str, Any]:
    bp = to_draftsman_blueprint(variant, config, description)
    bp.label = label
    return bp.to_dict()["blueprint"]


def _encode(data: dict[str, Any]) -> str:
    return "0" + base64.b64encode(zlib.compress(json.dumps(data, separators=(",", ":")).encode(), 9)).decode()


def _bring(result: ScrapOrder, factory: scrap_ring.Factory, lang: str) -> list[str]:
    """The lines of a description: what the player brings to this factory."""
    t, name = _say(lang)
    avg, peak = power_mw(factory)
    scraps = sum(1 for p in factory.ports if p["way"] == "in" and p["kind"] == "item")
    edges = {"top": lambda p: p["y"] == 0, "bottom": lambda p: p["y"] >= factory.variant.tile_height - 4, "left": lambda p: p["x"] == 0}
    out = [t["scrap_in"].format(n=words.number(result.scrap_per_sec, lang), belt=name(BELTS[result.belt].belt_name))]
    if scraps > 1:
        out.insert(0, t["loops"].format(n=scraps))
    for port in factory.ports:
        if port["kind"] == "fluid":
            edge = next((e for e, at in edges.items() if at(port)), "right")
            out.append(t["oil_in"].format(name=name(port["name"]), edge=t[f"edge_{edge}"]))
    out += [t["out"].format(name=name(result.order.product)), t["robots"].format(n=factory.robots),
            t["power"].format(avg=avg, peak=peak), t["warm"].format(m=warm_minutes(result.scrap_per_sec))]
    return out


def book(result: ScrapOrder, lines: list[BlueprintVariant] | BlueprintVariant, lang: str = "en") -> str:
    """Page 1 the whole factory, page 2 the loop alone, page 3 the line alone; without page 1 when they cannot be joined."""
    made = make(result, lines)
    t, name = _say(lang)
    config = result.order.config()
    label = {"name": name(result.order.product), "n": words.number((result.asked or result.order).per_min, lang)}
    times = "\n" + t["times"].format(n=result.loops) if result.loops > 1 else ""
    pages = []
    if made.whole:
        pages.append(_exported(made.whole.variant, config, t["whole"].format(**label), "\n".join(_bring(result, made.whole, lang)) + (times if made.apart else "")))
    pages.append(_exported(made.ring.variant, config, t["ring"], t["ring_about"] + times))
    if made.line:
        pages.append(_exported(made.line.variant, config, t["line"], t["line_about"] + times))
    return _encode({"blueprint_book": {
        "item": "blueprint-book", "label": t["book"].format(**label), "description": t["book_about"], "active_index": 0,
        "version": pages[0]["version"], "blueprints": [{"index": i, "blueprint": page} for i, page in enumerate(pages)],
    }})


def ring_blueprint(result: ScrapOrder, lang: str = "en") -> str:
    """The loop alone, without a line."""
    t, _ = _say(lang)
    return _encode({"blueprint": _exported(loop_of(result).variant, result.order.config(), t["ring"], t["ring_about"])})


def _size(factory: scrap_ring.Factory) -> dict[str, int]:
    return {"width": factory.variant.tile_width, "height": factory.variant.tile_height}


def summary(result: ScrapOrder, lines: list[BlueprintVariant] | BlueprintVariant | None = None) -> dict[str, Any]:
    made = make(result, lines) if lines else None
    ring = made.ring if made else loop_of(result)
    factory = made.whole if made else None
    avg, peak = power_mw(factory) if factory else (None, None)
    n, asked = result.loops, result.asked or result.order
    each = n if made and made.apart else 1  # `whole` is then one of them, and the numbers are of all
    wanted = scrap_ring._wanted({k: r for k, r in result.needs.items() if k not in FROM_PUMPS})
    there = scrap_block.sums(result.scrap_per_sec, {k: r * RESERVE for k, r in wanted.items()}).supply
    machines: dict[str, int] = {}
    if made:
        for e in made.found.entities:
            if e.role == "primary":
                machines[e.name] = machines.get(e.name, 0) + n
    return {
        "order": {"product": asked.product, "per_min": asked.per_min, "belt": asked.belt},
        "loops": n, "apart": bool(made and made.apart), "made_per_min": result.order.per_min * n,
        "supply": [{"name": k, "takes": round(r * 60 * n, 2), "gives": round(there.get(k, 0.0) * 60 * n, 2)} for k, r in wanted.items()],
        "belt_per_sec": BELTS[result.belt].items_per_sec, "machines": machines,
        "scrap_per_sec": result.scrap_per_sec, "bottleneck": result.bottleneck, "needs_per_sec": {n: round(r, 4) for n, r in result.needs.items()},
        "outside": result.outside, "belt": result.belt,
        "ring": {**_size(ring), "recyclers": ring.scrap_recyclers + ring.surplus_recyclers, "scrap_recyclers": ring.scrap_recyclers, "ports": ring.ports},
        "line": {"width": made.found.tile_width, "height": made.found.tile_height} if made else None,
        "whole": _size(factory) if factory else None,
        "joined": factory is not None, "join_problem": made.why if made else None,
        "robots": factory.robots * each if factory else None, "roboports": factory.roboports * each if factory else None,
        "power_mw": avg * each if avg else None, "power_peak_mw": peak * each if peak else None,
        "game_per_min": round(made.game_per_min * n, 2) if made and made.game_per_min is not None else None, "warm_minutes": warm_minutes(result.scrap_per_sec),
    }
