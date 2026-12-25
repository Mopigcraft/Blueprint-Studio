"""The player's blueprint with recyclers, labs and Kovarex. Every rate here was also measured in Factorio 2.1."""

import pytest

from bp_studio import catalog, own, own_machines, simulator
from bp_studio.rivals import decode, encode

needs_simulator = pytest.mark.skipif(not simulator.SIM_BIN.is_file(), reason="the simulator is not built")
N, E, S, W = 0, 4, 8, 12


def bp(*es):
    poles = [i + 1 for i, e in enumerate(es) if "pole" in e["name"]]
    return encode({"blueprint": {"item": "blueprint", "version": 2 << 48, "wires": [[a, 5, b, 5] for a, b in zip(poles, poles[1:])],
                                 "entities": [{"entity_number": i + 1, **e} for i, e in enumerate(es)]}})


def at(name, x, y, w=1, h=1, d=0, **more):
    return {"name": name, "position": {"x": x + w / 2, "y": y + h / 2}, **({"direction": d} if d else {}), **more}


def belt(x, y, d):
    return at("transport-belt", x, y, d=d)


def arm(x, y, takes_from, name="fast-inserter", only=""):
    filters = {"filters": [{"index": 1, "name": only, "quality": "normal", "comparator": "="}], "use_filters": True} if only else {}
    return at(name, x, y, d=takes_from, **filters)


def pole(x, y):
    return at("medium-electric-pole", x, y)


def modules(name, slots, inventory=4):
    return {"items": [{"id": {"name": name}, "items": {"in_inventory": [{"inventory": inventory, "stack": i} for i in range(slots)]}}]}


def labs(n=4, name="lab", size=3, **more):
    es = [belt(x, 0, E) for x in range(size * n)]
    for i in range(n):
        es += [at(name, size * i, 2, size, size, **more), arm(size * i + 1, 1, N), pole(size * i + size - 1, 1)]
    return bp(*es)


def lab_chain(n=4):
    es = [belt(0, 1, E), belt(1, 1, E)]
    for i in range(n):
        es += [at("lab", 3 + 4 * i, 0, 3, 3), arm(2 + 4 * i, 1, W), pole(2 + 4 * i, 0)]
    return bp(*es)


def recycler(item="iron-gear-wheel", n=1, **more):
    es = [belt(x, 0, W) for x in range(3 * n + 1)] + [belt(x, 6, E) for x in range(3 * n)]
    for i in range(n):
        es += [at("recycler", 3 * i, 1, 2, 4, **more), arm(3 * i, 5, S, "bulk-inserter", item), pole(3 * i + 2, 4)]
    return bp(*es)


def kovarex(module=""):
    """A centrifuge on a closed loop; a splitter puts the loop first, what it does not take leaves at the top."""
    es = [at("centrifuge", 2, 2, 3, 3, recipe="kovarex-enrichment-process", **(modules(module, 2) if module else {}))]
    es += [arm(3, 1, S), arm(2, 5, S), arm(4, 5, S, "long-handed-inserter")]
    es += [belt(x, 7, E) for x in range(5)]  # U-238
    es += [belt(x, 0, W) for x in range(1, 6)] + [belt(0, y, S) for y in range(6)]
    es += [belt(x, 6, E) for x in range(5)] + [belt(5, 6, N)] + [belt(5, y, N) for y in (5, 4, 2, 1)]
    es += [at("splitter", 5, 3, 2, 1, output_priority="left")] + [belt(6, y, N) for y in range(3)]
    return bp(*es, pole(1, 3), pole(3, 5))


def test_the_search_does_not_see_them():
    assert not {"recycler", "lab", "biolab", "crusher"} & set(catalog.MACHINES)
    assert not [n for n in catalog.RECIPES if n.endswith("-recycling")]


def test_kovarex_is_counted_net():
    assert own_machines.results("kovarex-enrichment-process") == [("uranium-235", 1.0, "item")]
    assert own_machines.ingredients("kovarex-enrichment-process") == [("uranium-238", 3.0, "item")]
    assert own_machines.start_stock("kovarex-enrichment-process") == {"uranium-235": 40}
    assert not own_machines.start_stock("iron-gear-wheel")


def test_recycling_as_the_game_has_it():
    """draftsman says a red circuit recycles into itself; the game does not."""
    got = {n: a for n, a, _ in catalog.get_recipe("advanced-circuit-recycling").results}
    assert got == {"electronic-circuit": 0.5, "plastic-bar": 0.5, "copper-cable": 1.0}


@needs_simulator
@pytest.mark.parametrize("text", [labs(), lab_chain()], ids=["each from the belt", "lab to lab"])
def test_labs_use_packs(text):
    o = own.read(text)
    a = own.ask(o)
    assert o.products == ["science"]
    assert a.rate == pytest.approx(4 / 60, rel=0.02) and a.most == pytest.approx(4 / 60, rel=0.02)
    assert [n["code"] for n in o.notes] == ["lab_packs_guess"]


@needs_simulator
def test_biolab_uses_half_a_pack_and_modules_count():
    a = own.ask(own.read(labs(2, "biolab", 5, **modules("speed-module-3", 4, 3))))
    assert a.rate == pytest.approx(2 * (2 * 3.0 * 0.5) / 60, rel=0.03)  # speed 2, four modules +50% each, half drain
    productive = own.ask(own.read(labs(2, **modules("productivity-module-3", 2, 3))))
    assert productive.rate == pytest.approx(2 * 0.7 / 60, abs=0.0022)  # slower, no extra packs; whole units are counted


@needs_simulator
def test_the_player_says_which_packs():
    o = own.read(labs(), entries={"0,0": ["military-science-pack", "chemical-science-pack"]})
    assert own.ask(o).rate == pytest.approx(4 / 60, rel=0.02)
    assert {n for n, _, _ in catalog.get_recipe(o.entities[-3].recipe or next(e.recipe for e in o.entities if e.recipe)).ingredients} == {
        "military-science-pack", "chemical-science-pack"}
    assert "automation-science-pack" in own.ways_in(o)[0]["want"]


@needs_simulator
def test_recycler_puts_its_products_on_the_belt():
    o = own.read(recycler())
    a = own.ask(o)
    assert o.products == ["iron-plate"] and o.rival.inputs == ["iron-gear-wheel"]
    assert a.rate == pytest.approx(8.0, rel=0.03)  # speed 0.5, a gear every 1/32 s of it, half a plate
    assert [(p.x, p.y) for p in o.exits] == [(0, 0)]
    assert own.same_when_read(o.entities, own.write(o, o.entities))


def test_a_recycler_with_nothing_said_is_taken_to_get_scrap():
    es = [at("recycler", 0, 1, 2, 4), arm(0, 5, S), belt(0, 6, E), belt(0, 0, E), pole(2, 3)]
    o = own.read(bp(*es))
    assert {e.recipe for e in o.entities if e.name == "recycler"} == {"scrap-recycling"}
    assert "recycler_guess" in [n["code"] for n in o.notes]


@needs_simulator
@pytest.mark.parametrize("module,rate", [("", 0.013), ("speed-module-3", 0.025), ("productivity-module-3", 0.013)])
def test_kovarex_loop(module, rate):
    """Measured in the game: 0.013, 0.022 and 0.012. Productivity gives one more U-235, not 41 more."""
    o = own.read(kovarex(module))
    a = own.ask(o)
    assert o.products == ["uranium-235"] and o.rival.inputs == ["uranium-238"]
    assert {"code": "loop_start", "args": {"name": "uranium-235", "count": 40}} in o.notes
    assert a.rate == pytest.approx(rate, abs=0.0035) and a.rate <= a.most * 1.05


def test_what_the_game_test_is_told():
    o = own.read(kovarex())
    assert own_machines.for_game(o.entities)["stock"][0]["count"] == 40
    assert own_machines.for_game(own.read(labs()).entities)["packs"] == ["automation-science-pack", "logistic-science-pack"]


@needs_simulator
def test_smaller_with_labs_keeps_the_rate():
    o = own.read(lab_chain())
    a = own.ask(o)
    best, exits, rate = own.smaller(o, a.rate, 8.0)
    assert rate >= a.rate * own.SAME
    assert own.ask(own.read(own.write(o, best))).rate == pytest.approx(a.rate, rel=0.03)


@needs_simulator
def test_a_recycler_with_several_products():
    """Measured in the game too: all of them have to be taken away, or the first one that stays stops the recycler."""
    a = own.ask(own.read(recycler("advanced-circuit")))
    assert {p["name"]: p["rate"] for p in a.products} == pytest.approx({"electronic-circuit": 0.667, "plastic-bar": 0.667, "copper-cable": 1.333}, rel=0.03)


def test_the_game_gets_the_names_of_today(monkeypatch):
    """A recipe of an old blueprint under its old name was left unset in the game, and nothing was made."""
    text = own.encode({"blueprint": {"item": "blueprint", "entities": [
        {"entity_number": 1, "name": "assembling-machine-1", "position": {"x": 1.5, "y": 1.5}, "recipe": "science-pack-1"},
        {"entity_number": 2, "name": "inserter", "position": {"x": 1.5, "y": 3.5}},
        {"entity_number": 3, "name": "transport-belt", "position": {"x": 1.5, "y": 4.5}, "direction": 4},
    ]}})
    from bp_studio import own_job
    from bp_studio.rivals import blueprints, decode
    sent = []
    monkeypatch.setattr(own_job, "measure", lambda items, **kw: sent.extend(items) or {"results": [], "error": None})
    o = own.read(text)
    own_job.in_game(o, [("before", text, o.entities)])
    bp = next(blueprints(decode(sent[0]["bp"])))[1]
    assert [e["recipe"] for e in bp["entities"] if e.get("recipe")] == ["automation-science-pack"]


def test_a_written_loop_says_what_to_put_in_by_hand():
    o = own.read(kovarex())
    said = own_machines.fill_note(o.entities)
    assert "put 40 uranium-235 into every centrifuge by hand" in said
    assert said.strip() in decode(own.write(o, o.entities))["blueprint"]["description"]


def test_rivals_mixed_machine_tiers_keeps_higher_tier():
    from bp_studio.rivals import analyse
    bp_mixed = {
        "item": "blueprint", "version": 2 << 48,
        "entities": [
            {"entity_number": 1, "name": "assembling-machine-3", "position": {"x": 1.5, "y": 1.5}, "recipe": "iron-gear-wheel"},
            {"entity_number": 2, "name": "assembling-machine-2", "position": {"x": 4.5, "y": 1.5}, "recipe": "iron-gear-wheel"},
        ],
    }
    r = analyse(bp_mixed)
    assert r.machines["iron-gear-wheel"] == "assembling-machine-3"
    assert r.recipes["iron-gear-wheel"] == 2


def test_own_more_respects_mirror_substation_only_and_stop():
    from bp_studio import own_more
    from bp_studio.models import Direction21

    # 1. _same_openings passes a.mirror
    m = own.OwnEntity(name="assembling-machine-2", x=0, y=0, width=3, height=3,
                      direction=Direction21.NORTH, recipe="electric-engine-unit", role="primary", mirror=True)
    assert own_more._same_openings(m, "assembling-machine-3")

    # 2. _beacon_places does not insert medium-electric-pole when blueprint only has substations
    es = [
        at("assembling-machine-3", 0, 0, 3, 3, recipe="iron-gear-wheel"),
        at("substation", 3, 0, 2, 2),
        at("assembling-machine-3", 18, 0, 3, 3, recipe="iron-gear-wheel"),
    ]
    o = own.read(bp(*es))
    places = own_more._beacon_places(o, 3)
    assert all(p.name != "medium-electric-pole" for place in places for p in place.poles)

    # 3. own.read(..., research="auto") picks research consistent with inserter/belt tier
    early_bp = bp(
        at("assembling-machine-2", 0, 0, 3, 3, recipe="iron-gear-wheel"),
        arm(1, 3, S, "fast-inserter"),
        belt(1, 4, E),
        pole(3, 1),
    )
    o_auto = own.read(early_bp, research="auto")
    spec_auto = own._spec(o_auto, o_auto.entities, o_auto.entries, o_auto.exits)
    o_space = own.read(early_bp, research="space")
    spec_space = own._spec(o_space, o_space.entities, o_space.entries, o_space.exits)
    assert spec_auto["arms"][0]["hand"] == 1  # early: stack bonus 0
    assert spec_space["arms"][0]["hand"] == 3  # space: stack bonus 2
