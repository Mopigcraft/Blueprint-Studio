"""Wires, combinators and things that only stand, in the player's own blueprint."""

import pytest

from bp_studio import catalog, compact, oracle, own, own_job, reroute, signals, simulator
from bp_studio.rivals import blueprints, decode, encode

needs_simulator = pytest.mark.skipif(not simulator.SIM_BIN.is_file(), reason="the simulator is not built")


def at(name, x, y, **more):
    w, h = {"assembling-machine-1": (3, 3), "big-electric-pole": (2, 2), "solar-panel": (3, 3), "power-switch": (2, 2), "gun-turret": (2, 2), "decider-combinator": (1, 2)}.get(name, (1, 1))
    return {"name": name, "position": {"x": x + w / 2, "y": y + h / 2}, **more}


def gears(old=False, *extra, condition=None, wires=(), behaviour=None):
    """A belt of iron, a machine for gears, a belt that takes them away. Entity 14 takes out, 15 is a constant
    combinator wired to it, the others are poles."""
    east = {"direction": 2 if old else 4}
    things = [at("transport-belt", x, 1, **east) for x in range(5)] + [at("transport-belt", x, 7, **east) for x in range(5)]
    things += [at("assembling-machine-1", 1, 3, recipe="iron-gear-wheel"), at("inserter", 2, 2), at("small-electric-pole", 0, 2)]
    out = at("inserter", 2, 6)
    condition = condition or {"first_signal": {"type": "item", "name": "iron-plate"}, "constant": 5, "comparator": "<"}
    out["control_behavior"] = behaviour or ({"circuit_condition": condition} if old else {"circuit_enabled": True, "circuit_condition": condition})
    things.append(out)
    things.append(at("constant-combinator", 4, 6))
    things += [at("small-electric-pole", 0, 6), at("small-electric-pole", 4, 2), *extra]
    things = [{"entity_number": i + 1, **e} for i, e in enumerate(things)]
    wires = [(14, 15), *wires]
    bp = {"item": "blueprint", "version": 281479278821376 if old else 2 << 48, "entities": things}
    copper = [(13, 16), (13, 17)]
    if old:
        for a, b in wires:
            for x, y in ((a, b), (b, a)):
                things[x - 1].setdefault("connections", {}).setdefault("1", {}).setdefault("red", []).append({"entity_id": y})
        for a, b in copper:
            things[a - 1].setdefault("neighbours", []).append(b)
            things[b - 1].setdefault("neighbours", []).append(a)
    else:
        bp["wires"] = [[a, 1, b, 1] for a, b in wires] + [[a, 5, b, 5] for a, b in copper]
    return encode({"blueprint": bp})


@pytest.mark.parametrize("old", [False, True])
def test_wires_are_kept_when_written(old):
    o = own.read(gears(old))
    assert [n["args"] for n in o.notes if n["code"] == "signals_ignored"] == [{"count": 1}]
    moved = [e.model_copy(update={"x": e.x + 3}) for e in reversed(o.entities)]  # other places in the list: other numbers
    text = own.write(o, moved)
    assert own.same_when_read(moved, text)
    written = next(blueprints(decode(text)))[1]
    by = {e["entity_number"]: e["name"] for e in written["entities"]}
    if old:
        ends = [(e["name"], by[t["entity_id"]]) for e in written["entities"] for t in (e.get("connections") or {}).get("1", {}).get("red", [])]
    else:
        ends = [(by[a], by[b]) for a, ca, b, cb in written["wires"] if ca < 5]
    assert {frozenset(p) for p in ends} == {frozenset(("inserter", "constant-combinator"))}


def test_a_wire_that_would_be_too_long_is_not_taken():
    o = own.read(gears())
    far = lambda dx: [e.model_copy(update={"x": e.x + dx}) if e.name == "constant-combinator" else e for e in o.entities]
    assert signals.holds(o.entities, far(6))  # 8 tiles
    assert not signals.holds(o.entities, far(8))


@pytest.mark.parametrize("old,behaviour", [(False, {"circuit_set_filters": True}), (True, {"circuit_mode_of_operation": 1})])
def test_what_a_signal_sets_is_refused(old, behaviour):
    with pytest.raises(own.Refused) as why:
        own.read(gears(old, behaviour=behaviour))
    assert why.value.code == "signals"


def test_a_wire_that_switches_nothing_gets_no_note():
    o = own.read(gears(behaviour={"circuit_read_hand_contents": True}))
    assert not any(n["code"] == "signals_ignored" for n in o.notes)


def test_things_that_only_stand_are_read_and_the_search_does_not_learn_new_poles():
    o = own.read(gears(False, at("big-electric-pole", 6, 1), at("solar-panel", 8, 1), at("gun-turret", 6, 4), at("decider-combinator", 12, 0),
                       wires=()))
    roles = {e.name: (e.role, e.needs_power) for e in o.entities}
    assert roles["big-electric-pole"][0] == "pole" and roles["solar-panel"] == ("scenery", True) and roles["gun-turret"] == ("scenery", False)
    assert catalog.ALL_POLES["big-electric-pole"].supply_area_size == 4 and "big-electric-pole" not in catalog.POLES


def test_a_wired_belt_is_never_laid_again():
    o = own.read(gears(False, wires=[(3, 15)]))
    belt = next(i for i, e in enumerate(o.entities) if e.source == 2)
    assert o.entities[belt].kept
    assert all(belt not in k.loose for k in reroute.links_of(o.entities)[0])
    plain = compact._Axis(compact._nodes(o.entities), False).plain
    assert belt not in plain


@pytest.mark.skipif(not oracle.oracle_available(), reason="Factorio not found")
def test_the_game_reads_the_written_wires(monkeypatch):
    """A condition that is never true stops the arm: with the wire written back the game still makes nothing."""
    never = {"first_signal": {"type": "item", "name": "iron-plate"}, "constant": 5, "comparator": ">"}
    o = own.read(gears(False, condition=never))
    free = own.read(gears(False))
    monkeypatch.setattr(own_job, "_always_on", lambda bp, text: text)
    rates = {}
    for name, x in (("never", o), ("always", free)):
        rates[name] = own_job.in_game(x, [(name, own.write(x, x.entities), x.entities)])[0][name]
    assert rates["never"] == 0 and rates["always"] > 0, rates


def switched(on=True):
    """The pole on the right gets its power through a switch."""
    o = own.read(gears())
    bp = dict(o.bp)
    switch = {"entity_number": 30, "name": "power-switch", "position": {"x": 8, "y": 2}, "switch_state": on}
    bp["entities"] = [*bp["entities"], switch]
    bp["wires"] = [[14, 1, 15, 1], [13, 5, 16, 5], [13, 5, 30, 5], [30, 6, 17, 5]]
    return own.read(encode({"blueprint": bp}))


def test_a_power_switch_keeps_the_players_copper_wires():
    o = switched()
    off = switched(False)
    assert len(own.powered(off, off.entities)) < len(own.powered(o, o.entities))
    text = own.write(o, o.entities)
    assert own.same_when_read(o.entities, text)
    assert sorted(w[1] for w in next(blueprints(decode(text)))[1]["wires"]) == [1, 5, 5, 6]


@needs_simulator
def test_smaller_keeps_big_poles_solar_panels_and_wires():
    o = own.read(gears(False, at("big-electric-pole", 6, 3), at("solar-panel", 9, 3), wires=()))
    # joined to the others, and its panel stands in its small reach
    a = own.ask(o)
    best, _, rate = own.smaller(o, a.rate, 8.0, workers=4)
    assert rate >= a.rate * own.SAME and signals.holds(o.entities, best)
    assert sorted(e.name for e in best if e.role != "in_belt") == sorted(e.name for e in o.entities if e.role != "in_belt")
    lit = lambda es: {e.source for e in es if e.needs_power and id(e) in own.powered(o, es)}
    assert lit(o.entities) <= lit(best)
    assert own.same_when_read(best, own.write(o, best))


@pytest.mark.skipif(not oracle.oracle_available() or not simulator.SIM_BIN.is_file(), reason="Factorio or the simulator not found")
def test_the_game_builds_the_smaller_layout_with_everything_in_it():
    """Big pole, solar panel, turret, combinator: built by the game, and as much is made as before."""
    o = own.read(gears(False, at("big-electric-pole", 6, 3), at("solar-panel", 9, 3), at("gun-turret", 13, 3), at("decider-combinator", 16, 3)))
    a = own.ask(o)
    best, _, _ = own.smaller(o, a.rate, 8.0, workers=4)
    assert own.box(best)[0] * own.box(best)[1] < o.area
    rates, why = own_job.in_game(o, [("before", own.encode({"blueprint": o.bp}), o.entities), ("after", own.write(o, best), best)])
    assert not why and rates["after"] >= rates["before"] * 0.98 > 0, rates
