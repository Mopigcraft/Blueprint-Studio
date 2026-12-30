"""One run on the player's own blueprint, in the background: first what it makes, then, if asked, a better one."""

from __future__ import annotations

import copy
import dataclasses
import json
import threading
import time
from collections.abc import Callable
from typing import Any, Literal

from pydantic import BaseModel, Field

from bp_studio import game_clock, own_machines
from bp_studio import own, own_more, simulator
from bp_studio.catalog import MACHINES, READ_ONLY
from bp_studio.oracle import oracle_available
from bp_studio.procs import Stopped
from bp_studio.rival_measure import measure, payload
from bp_studio.rivals import OLD_RECIPES, analyse, blueprints, decode, today

# What a signal can switch off
SWITCHED = own.KNOWN_ARMS | {"filter-inserter", "stack-filter-inserter"} | set(own.SPEED) | set(MACHINES) | set(READ_ONLY)


class OwnRequest(BaseModel):
    text: str = Field(max_length=4_000_000)
    number: int = 0  # which blueprint of a book
    answers: dict[str, str] = Field(default_factory=dict)  # parameter of the blueprint -> what it stands for
    entries: dict[str, list[str]] = Field(default_factory=dict)  # "x,y" of the start of a belt -> its two lanes, as the player says
    product: str = ""  # the main one, when several are made
    goal: Literal["read", "smaller", "faster"] = "read"
    seconds: int = Field(default=60, ge=5, le=300)
    top_belt: str = "turbo-transport-belt"  # the fastest belt that may be used
    # "faster" with more than belts (`own_more`): the best of each kind that may be used, nothing of it by default
    top_arm: str = ""
    top_machine: str = ""
    modules: int = Field(default=0, ge=0, le=3)  # best module tier
    beacons: bool = False
    swap_productivity: bool = False  # may a productivity module of the player give way to speed


def _feeds(o: own.Own, entities: list[own.OwnEntity]) -> dict[str, list[str]]:
    """The loads of the entries in the words of `rival_control.lua`: the tile of the middle, from the corner of the layout."""
    x0, y0 = min(e.x for e in entities), min(e.y for e in entities)
    out = {}
    for p in o.entries:
        if p.kind == "item":
            e = next(e for e in entities if (p.x, p.y) in own.tiles_of(e))
            out[f"{int(e.x + e.width / 2) - x0},{int(e.y + e.height / 2) - y0}"] = [p.lanes[0], p.lanes[-1]]
    return out


def _chests(o: own.Own, entities: list[own.OwnEntity]) -> dict[str, Any]:
    """What the chests do, in the words of `rival_control.lua`: the same rules as in the simulator. Nothing without chests."""
    if not o.chests:
        return {}
    x0, y0 = min(e.x for e in entities), min(e.y for e in entities)
    return {"chests": [
        {"x": e.x - x0, "y": e.y - y0, "holds": [{"name": n, "count": k} for n, k in c.holds.items()], "wants": [{"name": n, "count": k} for n, k in c.wants.items()],
         "offers": c.offers, "away": c.away, "keep": c.keep}
        for e in entities if (c := o.chests.get(e.source))
    ]}


def _always_on(bp: dict[str, Any], text: str) -> str:
    """The blueprint without what lets a signal switch arms, belts and machines: the count takes them as always on, so
    the game has to as well (nothing outside the blueprint sends signals in the test)."""
    out, changed = [], False
    for e in bp["entities"]:
        if e.get("control_behavior") and e["name"] in SWITCHED:
            e, changed = {k: v for k, v in e.items() if k != "control_behavior"}, True
        out.append(e)
    return own.encode({"blueprint": {**bp, "entities": out}}) if changed else text


def in_game(o: own.Own, layouts: list[tuple[str, str, list[own.OwnEntity]]],
            stop: Callable[[], bool] | None = None, every: dict[str, dict[str, float]] | None = None) -> tuple[dict[str, float], str | None]:
    """Name -> what Factorio measured of the main product, for (name, blueprint string, layout). `every` is filled with
    name -> product -> rate when the blueprint makes several."""
    items = []
    for name, text, entities in layouts:
        bp = next(blueprints(decode(text)))[1]
        if any(e.get("recipe") in OLD_RECIPES for e in bp["entities"]):  # names the game no longer knows
            bp = {**bp, "entities": [{**e, "recipe": OLD_RECIPES[e["recipe"]]} if e.get("recipe") in OLD_RECIPES else e for e in bp["entities"]]}
            text = own.encode({"blueprint": bp})
        # exactly the entries that the count had: the game guesses nothing of its own, and fluids also go into pipes
        # that end inside the layout
        x0, y0 = min(e.x for e in entities), min(e.y for e in entities)
        ends = [{"x": p.x - x0, "y": p.y - y0} for p in o.entries if p.kind == "fluid" and p.how == "inside"]
        poles = own.power_at(o, entities)
        rival = analyse(today(bp))
        rival.product = o.rival.product
        # what the string does not say (furnaces, recyclers, labs) is taken from what was read: else nothing takes away
        # the other products and they stop everything
        rival.recipes, rival.machines, rival.inputs = o.rival.recipes, o.rival.machines, o.rival.inputs
        items.append(payload(name, _always_on(bp, text), rival, _feeds(o, entities)) | {"only_set": True, "fluid_ends": ends, "power_free": [{"x": e.x - x0, "y": e.y - y0} for e in entities if e.source in o.free and e.role in ("primary", "inserter", "beacon", "pump")], "power_at": [{"x": x - x0, "y": y - y0} for x, y in poles]}
                     | ({"products": o.products} if len(o.products) > 1 else {})
                     | ({"any_quality": True, "feed_quality": o.feed_quality} if o.any_quality else {}) | _chests(o, entities) | own_machines.for_game(entities))
    out = measure(items, warmup=o.warmup if o.warmup > own.WARMUP else None, measure_ticks=14_400, stop=stop)
    if every is not None:
        every.update({r["id"]: {n: round(float(x), 3) for n, x in r["rates"].items()} for r in out["results"] if not r.get("error") and r.get("rates")})
    return {r["id"]: r["rate"] for r in out["results"] if not r.get("error")}, out["error"]


_LAST_COUNT: dict[str, tuple[str, set[str], tuple[own.Own, own.Answer]]] = {}  # one blueprint: the last one counted


class OwnJob:
    PICTURE_EVERY = 1.5

    def __init__(self, req: OwnRequest, job_id: str, draw: Callable[[Any, Any], dict[str, Any]]) -> None:
        self.req, self.id, self._draw = req, job_id, draw
        self.started = time.monotonic()
        self.state, self.step = "running", "read"
        self.refused: dict[str, Any] | None = None
        self.error: str | None = None
        self.names: list[str] = []
        self.before: dict[str, Any] | None = None
        self.draft: dict[str, Any] | None = None  # the drawing of what was pasted, while its rate is being counted
        self.after: dict[str, Any] | None = None
        self.own_obj: own.Own | None = None
        self.pictures = 0
        self._stop = False
        self._searching = 0.0
        self._shown = 0.0
        self._lock = threading.Lock()

    def stop(self) -> bool:
        return self._stop

    def ask_stop(self) -> None:
        self._stop = True

    def _view(self, o: own.Own, entities: list[own.OwnEntity], exits: list[own.Port], rate: float, needs: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        """The layout on the ground of the original, with what comes in and leaves written on its belts."""
        marks: dict[tuple[int, int], tuple[str, str, float | None]] = {}
        flow = {(n["x"], n["y"]): n["rate"] for n in needs or []}
        for p in o.entries:
            names = list(dict.fromkeys(n for n in p.lanes if n))
            marks[p.x, p.y] = ("|".join(p.lanes) if len(names) > 1 or "" in p.lanes else names[0], p.kind, flow.get((p.x, p.y)))
        for p in exits:
            names = [n for n in p.lanes if n]
            share = sum(o.before.get(n, 0.0) / max(1, sum(n in q.lanes for q in exits)) for n in names) if len(o.products) > 1 else rate / max(1, len(exits))
            marks[p.x, p.y] = ("|".join(names), p.kind, share)
        shown = []
        for e in entities:
            m = marks.get((e.x, e.y))
            # a chest that is a way in or out is marked like an end of a belt
            if m is None and e.role == "chest" and (c := o.chests.get(e.source)):
                names, port = (list(c.holds), "in") if c.holds else (c.out, "out") if c.away else ([], "")
                if names:
                    e, m = e.model_copy(update={"port": port}), ("|".join(names[:2]), "item", flow.get((e.x, e.y)))
            shown.append(e if m is None else e.model_copy(update={"icon_name": m[0], "icon_type": m[1], "flow_per_sec": m[2]}))
        v = own.variant(o, shown).model_copy(update={"tile_width": o.width, "tile_height": o.height, "items_per_sec": rate or 1e-9})
        out = self._draw(v, o.cfg)
        for e in out["entities"]:
            e["text"] = None  # the page marks entries and exits on their own tiles, not at the sides
        out["box"] = [min(e.x for e in entities), min(e.y for e in entities), max(e.x2 for e in entities), max(e.y2 for e in entities)]
        return out

    def _side(self, o: own.Own, entities: list[own.OwnEntity], exits: list[own.Port], a: own.Answer) -> dict[str, Any]:
        w, h = own.box(entities)
        return {
            "rate": a.rate, "most": a.most, "limit": a.limit, "stages": a.stages, "needs": a.needs, "width": w, "height": h, "area": w * h,
            "things": len(entities), "real": None, "products": [{**p, "real": None} for p in a.products], "view": self._view(o, entities, exits, a.rate, a.needs),
            "power_mw": own_more.power_mw(entities),
        }

    def run(self) -> None:
        try:
            self._run()
            self.state = "done"
        except own.Refused as exc:
            self.refused, self.state = {"code": exc.code, "args": exc.args_}, "done"
        except Stopped:
            self.state = "done"
        except Exception as exc:  # noqa: BLE001 - the page says what went wrong
            self.state, self.error = "error", str(exc)

    def _counted(self, o: own.Own) -> tuple[own.Own, own.Answer]:
        """What the blueprint makes. Counted a moment ago (the page counts it when it is pasted, and again to improve it): not again."""
        r = self.req
        asked = json.dumps([r.text, r.number, r.answers, r.entries], sort_keys=True)
        known = _LAST_COUNT.get("own")
        if known and known[0] == asked and r.product in known[1]:
            return copy.deepcopy(known[2])
        a = own.ask(o, self.stop)
        if not self._stop:
            _LAST_COUNT["own"] = (asked, {r.product, o.rival.product}, copy.deepcopy((o, a)))
        return o, a

    def _run(self) -> None:
        self.names = [name for name, _ in own.choices(self.req.text)]
        o = own.read(self.req.text, self.req.number, self.req.product, self.req.answers, self.req.entries)
        with self._lock:
            self.draft, self.pictures = self._view(o, o.entities, o.exits, 0.0), self.pictures + 1
        self.step = "count"
        o, a = self._counted(o)
        self.own_obj = o
        side = self._side(o, o.entities, o.exits, a)
        side |= {"product": o.rival.product, "choices": sorted(o.products), "name": o.rival.label, "notes": o.notes, "ways_in": own.ways_in(o), "outline": [o.width, o.height]}
        with self._lock:
            self.before, self.pictures = side, self.pictures + 1
        if self.req.goal == "read" or self._stop:
            return
        if a.rate <= 0:
            raise own.Refused("stands")
        self.step, self._searching = "search", time.monotonic()
        if self.req.goal == "smaller":
            def show(entities: list[own.OwnEntity]) -> None:
                if time.monotonic() - self._shown < self.PICTURE_EVERY:
                    return
                self._shown = time.monotonic()
                exits = own._exits_after(o, entities) or o.exits
                w, h = own.box(entities)
                with self._lock:
                    self.after = {"width": w, "height": h, "area": w * h, "things": len(entities), "rate": None, "real": None, "view": self._view(o, entities, exits, a.rate, a.needs)}
                    self.pictures += 1

            best, exits, rate = own.smaller(o, a.rate, self.req.seconds, stop=self.stop, tell=show)
        elif not self.req.top_belt or self.req.top_arm or self.req.top_machine or self.req.modules or self.req.beacons:
            def found(entities: list[own.OwnEntity], rate: float) -> None:
                if time.monotonic() - self._shown < self.PICTURE_EVERY:
                    return
                self._shown = time.monotonic()
                w, h = own.box(entities)
                with self._lock:
                    self.after = {"width": w, "height": h, "area": w * h, "things": len(entities), "rate": round(rate, 3), "real": None,
                                  "view": self._view(o, entities, o.exits, rate, a.needs), "power_mw": own_more.power_mw(entities)}
                    self.pictures += 1

            allowed = {"belts": self.req.top_belt, "arms": self.req.top_arm, "machines": self.req.top_machine, "modules": self.req.modules,
                       "beacons": self.req.beacons, "swap_productivity": self.req.swap_productivity}
            best, rate, _ = own_more.more(o, a.rate, allowed, self.req.seconds, stop=self.stop, tell=found)
            exits = o.exits
        else:
            tiers = [b.belt_name for b in own.TIERS]
            top = tiers.index(self.req.top_belt) if self.req.top_belt in tiers else len(tiers) - 1
            best, rate = own.faster(o, a.rate, top, stop=self.stop)
            exits = o.exits
        better = own._cost(best)[0] < o.area if self.req.goal == "smaller" else rate > a.rate * 1.01
        if not better:
            with self._lock:
                self.after, self.pictures = {"none": True, "limit": a.limit}, self.pictures + 1
            return
        report = own._tries([own._spec(o, best, o.entries, exits)], 8, None)[0]
        # what the machines could do and which they are: those of the new layout
        names = {e.recipe: e.name for e in best if e.recipe}
        changed = dataclasses.replace(o, entities=list(best), rival=dataclasses.replace(o.rival, machines=o.rival.machines | names))
        after = own._answer(changed, report, list(best))
        if self.req.goal == "faster":  # the rate the search promises, which is a careful one
            after = dataclasses.replace(after, rate=round(rate, 3))
        text = own.write(o, best, f"{o.rival.label} (Blueprint Studio)")
        if not own.same_when_read(best, text):
            raise RuntimeError("The blueprint string does not say the layout that was found.")
        side = self._side(o, best, exits, after)
        changes = own_more.changes(o.entities, best) if self.req.goal == "faster" else []
        side |= {"blueprint": text, "belts": sum(c["count"] for c in changes if c["kind"] == "belt"), "changes": changes}
        with self._lock:
            self.after, self.pictures = side, self.pictures + 1
        if oracle_available() and not self._stop:
            self.step = "game"
            # the one blueprint itself: the game cannot build a book, even a book of one
            every: dict[str, dict[str, float]] = {}
            with game_clock.watch("own"):
                rates, why = in_game(o, [("before", own.encode({"blueprint": o.bp}), o.entities), ("after", text, best)], self.stop,
                                      **({"every": every} if len(o.products) > 1 else {}))
            why = None if self._stop else why
            with self._lock:
                def with_real(one: dict[str, Any], name: str) -> dict[str, Any]:
                    got = every.get(name) or {o.rival.product: rates.get(name)}
                    return {**one, "real": rates.get(name), "products": [{**p, "real": got.get(p["name"])} for p in one["products"]]}

                self.before = with_real(self.before, "before") if self.before else None
                self.after = {**with_real(side, "after"), "game_error": why}
                self.pictures += 1

    def status(self, have: int = -1) -> dict[str, Any]:
        # not under the lock: in the browser a look at the clock answers the page's next request, which asks for this lock
        now = time.monotonic()
        with self._lock:
            share = 0.0 if not self._searching else min(1.0, (now - self._searching) / self.req.seconds)
            new = self.pictures != have
            return {
                "id": self.id, "state": self.state, "step": self.step, "goal": self.req.goal, "names": self.names, "refused": self.refused, "error": self.error,
                "share": round(share, 3), "seconds": round(now - self.started, 1), "pictures": self.pictures, "game": oracle_available(),
                "draft": self.draft if new and self.before is None else None,
                "before": self.before if new else None, "after": self.after if new else None,
            }
