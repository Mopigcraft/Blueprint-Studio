"""Labs that hand packs to each other: the simulator against what Factorio 2.1 did with the same chains."""
import pytest

from bp_studio import own, own_job, simulator
from bp_studio.oracle import oracle_available
from bp_studio.rivals import encode

PACKS = ["automation-science-pack", "logistic-science-pack", "military-science-pack", "chemical-science-pack"]
needs_simulator = pytest.mark.skipif(not simulator.SIM_BIN.is_file(), reason="the simulator is not built")

# Share of the time each lab worked in the game (window 14400..43200 ticks), arms that carry one pack, two speed modules 3
# (labs, kinds of packs, arm, modules): the slow arms with four kinds cannot carry enough to the far end
IN_THE_GAME = {
    (9, 4, "inserter", True): [0.99, 0.99, 0.99, 0.74, 0.75, 0.74, 0.74, 0.5, 0.0],
    (12, 4, "inserter", True): [0.99, 0.98, 0.94, 0.83, 0.79, 0.64, 0.63, 0.51, 0.13, 0.0, 0.0, 0.0],
    (9, 4, "fast-inserter", True): [1.0] * 9,
    (12, 4, "inserter", False): [1.0] * 12,
    (12, 1, "inserter", True): [1.0] * 12,
}


def chain(n, arm="inserter", modules=False):
    """A chest of packs, then labs in a row, an arm from each to the next."""
    es = []

    def at(name, x, y, **kw):
        es.append({"entity_number": len(es) + 1, "name": name, "position": {"x": x, "y": y}, **kw})

    at("steel-chest", 0.5, 1.5)
    speed = {"items": [{"id": {"name": "speed-module-3"}, "items": {"in_inventory": [{"inventory": 3, "stack": i} for i in range(2)]}}]}
    for k in range(n):
        at(arm, 4 * k + 1.5, 1.5, direction=12)
        at("lab", 4 * k + 3.5, 1.5, **(speed if modules else {}))
        at("medium-electric-pole", 4 * k + 1.5, 0.5)
    poles = [e["entity_number"] for e in es if e["name"] == "medium-electric-pole"]
    wires = [[a, 5, b, 5] for a, b in zip(poles, poles[1:])]  # poles with no wire between them have no power in the game
    return encode({"blueprint": {"item": "blueprint", "version": 2 << 48, "entities": es, "wires": wires}})


@needs_simulator
@pytest.mark.parametrize("case", IN_THE_GAME)
def test_a_chain_of_labs_as_in_the_game(case):
    n, kinds, arm, modules = case
    o = own.read(chain(n, arm, modules))
    spec = own._spec(o, o.entities, o.entries, o.exits)
    for m in spec["machines"]:
        m["needs"] = [[p, 1.0] for p in PACKS[:kinds]]
    spec["chests"][0]["holds"] = [[p, 200] for p in PACKS[:kinds]]
    for a in spec["arms"]:
        a["hand"] = 1  # no research of the hand in the game that was measured
    working = simulator.run([spec])[0]["working"]
    assert sum(working) / n == pytest.approx(sum(IN_THE_GAME[case]) / n, abs=0.03)


@needs_simulator
@pytest.mark.skipif(not oracle_available(), reason="Factorio is not installed")
def test_a_chain_of_labs_in_the_game():
    o = own.read(chain(6))
    planned = own.ask(o).rate
    rates, why = own_job.in_game(o, [("chain", chain(6), o.entities)])
    assert why is None and rates["chain"] == pytest.approx(planned, rel=0.05)
