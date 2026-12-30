"""Four faults found in the review of 1.5.4, each with the smallest case that showed it."""

from types import SimpleNamespace as NS

import pytest

from bp_studio import own, own_more, sessions
from bp_studio.models import PlacedEntity, QualityTier
from bp_studio.planner import estimate_power_mw


def test_a_beacon_keeps_power_when_the_one_that_brought_the_pole_is_taken_back():
    pole = own_more._new("medium-electric-pole", 0, 0, "pole")
    machine = own_more._new("assembling-machine-3", 2, 0, "primary")
    pole.source, machine.source, machine.recipe = 0, 1, "iron-gear-wheel"
    o = NS(bp={"entities": [{}, {}]}, nets=[], free=set(), entities=[pole, machine], width=10, height=8, entries=[], exits=[])
    places = own_more._beacon_places(o, 3)
    leaning = [i for i, p in enumerate(places) if not p.poles and not own_more._covers(pole, p.beacon)]
    assert leaning, "no beacon leans on the pole of another one: the case is gone"
    g = own_more._Ground(o, {}, {}, {}, places, {}, 3, False)
    for i in leaning:
        entities = own_more._apply(g, {("beacon", i): places[i]})
        beacon = next(e for e in entities if e.name == "beacon")
        assert id(beacon) in own.powered(o, entities)


@pytest.mark.parametrize("quality, kw", [(QualityTier.NORMAL, 480), (QualityTier.UNCOMMON, 400), (QualityTier.LEGENDARY, 80)])
def test_a_beacon_of_higher_quality_draws_less(quality, kw):
    beacon = PlacedEntity(name="beacon", x=0, y=0, width=3, height=3, quality=quality, role="beacon")
    assert estimate_power_mw([beacon], [], NS()) == kw / 1000


def test_small_losses_of_faster_belts_do_not_add_up(monkeypatch):
    made = {2: 10.0, 1: 9.96, 0: 9.92}  # by the number of fast lines: each step back loses less than 0.5%, both lose more
    monkeypatch.setattr(own, "_lines", lambda es: [[0], [1]])
    monkeypatch.setattr(own, "_raised", lambda es, line, t: ["fast", "fast"])
    monkeypatch.setattr(own, "_tunnels_same", lambda a, b: True)
    monkeypatch.setattr(own, "_spec", lambda o, es, a, b: es)
    monkeypatch.setattr(own, "_tries", lambda specs, threads, stop: specs)
    monkeypatch.setattr(own, "kept", lambda o, x, es: True)
    monkeypatch.setattr(own, "delivered", lambda o, x, name, es: made[es.count("fast")])
    o = NS(entities=["slow", "slow"], entries=[], exits=[])
    best, have = own.faster(o, rate=5.0, top=1)
    assert have >= 10.0 * 0.995 and best.count("fast") == 1


def test_the_roboport_message_is_about_the_layout_shown(monkeypatch):
    bare = NS(variant_id="bare", score=1.0, entities=[], tile_width=50, tile_height=10)
    ported = NS(variant_id="ported", score=2.0, entities=[NS(name="roboport")], tile_width=52, tile_height=12)
    monkeypatch.setattr(sessions, "with_extras", lambda v, cfg: v)
    monkeypatch.setattr(sessions.judge, "alone", lambda: True)
    said = []
    sim = NS(lock=sessions.threading.Lock(), variants=[bare, ported], version=0, log=said.append, req=NS(modules=""))
    sessions.StudioSessionManager._add_extras(sim, NS(add_roboports=True), {})
    assert sim.variants[0] is ported
    assert said == ["Roboports: 1 in the best layout, 52x12."]
    small = NS(variant_id="small", score=1.0, entities=[], tile_width=35, tile_height=33)  # needs none, so it is not behind for it
    sim.variants = [ported, small]
    sessions.StudioSessionManager._add_extras(sim, NS(add_roboports=True), {})
    assert sim.variants[0] is small and said[-1].startswith("Roboports: none")
