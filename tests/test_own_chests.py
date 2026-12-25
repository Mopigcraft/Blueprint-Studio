"""Chests and roboports in the player's own blueprint: what comes from robots, what they carry off, what stays joined."""

import pytest

from bp_studio import chests, oracle, own, own_job, simulator
from bp_studio.rivals import blueprints, decode, encode

needs_simulator = pytest.mark.skipif(not simulator.SIM_BIN.is_file(), reason="the simulator is not built")


def at(name, x, y, w=1, **more):
    return {"name": name, "position": {"x": x + w / 2, "y": y + w / 2}, **more}


def bp(things, version=2 << 48):
    return encode({"blueprint": {"item": "blueprint", "version": version, "entities": [{"entity_number": i + 1, **e} for i, e in enumerate(things)]}})


def asks(name, count):
    return {"sections": [{"index": 1, "filters": [{"index": 1, "name": name, "count": count}]}]}


def gears(source: str, sink: str, **source_has):
    """A chest, an arm, an assembler that makes gears, an arm, a chest."""
    return [
        at(source, 1, 0, **source_has), at("inserter", 1, 1, direction=0), at("assembling-machine-1", 0, 2, 3, recipe="iron-gear-wheel"),
        at("inserter", 1, 5, direction=0), at(sink, 1, 6), at("small-electric-pole", 0, 1), at("small-electric-pole", 0, 5),
    ]


@needs_simulator
@pytest.mark.parametrize("source,sink,more,note", [
    ("requester-chest", "passive-provider-chest", {"request_filters": asks("iron-plate", 50)}, "robots"),
    ("requester-chest", "steel-chest", {}, "robots"),  # no request set: what the machine needs
    ("wooden-chest", "storage-chest", {}, "hand_filled"),
])
def test_a_chest_is_the_way_in_and_out(source, sink, more, note):
    o = own.read(bp(gears(source, sink, **more)))
    a = own.ask(o)
    assert a.rate == pytest.approx(a.most, rel=0.02) and a.rate > 0.9
    assert note in {n["code"] for n in o.notes}
    assert a.needs[0]["kind"] == "chest" and a.needs[0]["names"] == ["iron-plate"] and a.needs[0]["rate"] == pytest.approx(2 * a.rate, rel=0.05)


def test_old_names_and_requests():
    things = gears("logistic-chest-requester", "logistic-chest-passive-provider", request_filters=[{"index": 1, "name": "iron-plate", "count": 20}])
    o = own.read(bp(things, version=1 << 48))
    assert [c.name for c in o.chests.values()] == ["requester-chest", "passive-provider-chest"]
    assert next(iter(o.chests.values())).holds == {"iron-plate": 20}
    written = next(blueprints(decode(own.write(o, o.entities))))[1]["entities"]
    assert written[0]["name"] == "logistic-chest-requester" and written[0]["request_filters"] == things[0]["request_filters"]


def chain():
    """Wire is made and put into a provider; a requester asks for it and feeds the machine that makes circuits."""
    cable = [
        at("requester-chest", 1, 0, request_filters=asks("copper-plate", 100)), at("inserter", 1, 1, direction=0),
        at("assembling-machine-1", 0, 2, 3, recipe="copper-cable"), at("inserter", 1, 5, direction=0), at("passive-provider-chest", 1, 6),
    ]
    circuit = [
        at("requester-chest", 4, 0, request_filters=asks("copper-cable", 100)), at("inserter", 4, 1, direction=0),
        at("assembling-machine-3", 4, 2, 3, recipe="electronic-circuit"), at("requester-chest", 8, 3, request_filters=asks("iron-plate", 100)),
        at("inserter", 7, 3, direction=4), at("inserter", 5, 5, direction=0), at("steel-chest", 5, 6),
    ]
    poles = [at("medium-electric-pole", x, y) for x, y in ((3, 1), (3, 5), (7, 1), (7, 5))]
    return cable + circuit + poles


@needs_simulator
def test_robots_carry_only_what_is_made_inside():
    o = own.read(bp(chain()))
    a = own.ask(o)
    asked = next(c for c in o.chests.values() if c.wants)
    assert asked.wants == {"copper-cable": 100} and not asked.holds
    # one assembler-1 makes 2 cables a second, a circuit needs 3; the circuit machine could use 7.5
    assert o.rival.product == "electronic-circuit" and a.rate == pytest.approx(2 / 3, rel=0.05)


def roboports():
    """Two roboports 40 tiles apart and a provider inside the area of one."""
    things = gears("requester-chest", "passive-provider-chest", request_filters=asks("iron-plate", 50))
    things += [at("roboport", 4, 0, 4), at("roboport", 44, 0, 4), at("medium-electric-pole", 4, 4), at("medium-electric-pole", 44, 4)]
    return things


def test_roboports_stay_joined_and_chests_covered():
    es = own.read(bp(roboports())).entities
    pairs, covered = chests.robot_ties(es)
    assert len(pairs) == 1 and len(covered) == 2
    far = [e.model_copy(update={"x": e.x + 20}) if e.name == "roboport" and e.x > 20 else e for e in es]
    assert not chests.ties_kept(es, far)
    away = [e.model_copy(update={"y": e.y + 40}) if e.name == "passive-provider-chest" else e for e in es]
    assert not chests.ties_kept(es, away)
    assert chests.ties_kept(es, es)


@needs_simulator
def test_smaller_with_chests_and_roboports():
    o = own.read(bp(roboports()[:-4] + [at("roboport", 8, 6, 4), at("medium-electric-pole", 7, 6)]))
    a = own.ask(o)
    best, _, rate = own.smaller(o, a.rate, 10.0)
    assert rate >= a.rate * own.SAME and own._cost(best)[0] <= o.area
    assert chests.ties_kept(o.entities, best)
    assert own.same_when_read(best, own.write(o, best))


@pytest.mark.skipif(not oracle.oracle_available(), reason="Factorio not found")
@needs_simulator
def test_the_game_agrees_about_chests_and_robots():
    o = own.read(bp(chain()))
    a = own.ask(o)
    rates, why = own_job.in_game(o, [("chain", own.write(o, o.entities), o.entities)])  # written with wires
    assert why is None and rates["chain"] == pytest.approx(a.rate, rel=0.05)


@needs_simulator
def test_an_arm_into_a_chest_does_not_take_everything():
    """Gears go into a chest and into the machine that makes belts from them: the arms take in turns, as in the game."""
    things = [
        at("requester-chest", 1, 0), at("inserter", 1, 1, direction=0), at("assembling-machine-1", 0, 2, 3, recipe="iron-gear-wheel"),
        at("fast-inserter", 1, 5, direction=0), at("steel-chest", 1, 6),
        at("fast-inserter", 3, 3, direction=12), at("assembling-machine-3", 4, 2, 3, recipe="transport-belt"),
        at("requester-chest", 8, 3, request_filters=asks("iron-plate", 50)), at("inserter", 7, 3, direction=4),
        at("inserter", 5, 5, direction=0), at("passive-provider-chest", 5, 6),
        *[at("medium-electric-pole", x, y) for x, y in ((3, 1), (3, 5), (7, 1), (7, 5))],
    ]
    a = own.ask(own.read(bp(things)))
    belts = next(s for s in a.stages if s["recipe"] == "transport-belt")
    assert belts["working"] > 0.05


def test_an_arm_into_a_roboport_delivers():
    things = gears("requester-chest", "steel-chest")[:-4] + [at("inserter", 1, 5, direction=0), at("roboport", 0, 6, 4)]
    es = own.read(bp(things + [at("small-electric-pole", 4, 5)])).entities
    assert chests.docks(es) == [(1, 6)]
