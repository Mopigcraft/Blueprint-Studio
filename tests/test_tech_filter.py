"""What is researched decides what a layout may be made of."""

import pytest

from bp_studio import tech_filter as tf
from bp_studio.catalog import BELTS, RECIPES
from bp_studio.mcp_tools import ToolError, _config, _order
from bp_studio.models import BlueprintVariant, PlacedEntity, StudioConfig

CIRCUIT = {"recipe": "electronic-circuit", "rate_per_sec": 2}


def test_the_tree_is_whole() -> None:
    assert len(tf.TECHS) > 250
    for name, (before, recipes, _, _) in tf.TECHS.items():
        assert all(t in tf.TECHS for t in before.split()), name
        assert name not in tf.with_prerequisites(before.split()), f"{name} needs itself"
    # every recipe the planner knows is there from the start or comes from a technology
    assert not [r for r in RECIPES if r not in tf.START_RECIPES and r not in tf._unlocked_by()]


@pytest.mark.parametrize("stage", ["start", "early", "green", "blue", "space"])
def test_the_gear_of_a_stage_can_be_researched_by_then(stage: str) -> None:
    known, gear = tf.at_stage(stage), tf.STAGES[stage].gear
    cfg = StudioConfig(**gear)
    assert known is not None and tf.missing_gear(cfg, known) == []
    assert all(known.has(m) for kind, m in gear["machines"].items() if not (stage in ("start", "early") and kind == "chemistry"))
    assert all(known.has(n) for n in tf.MODULE_NEEDS.get(gear["module_preset"], ()))
    assert gear["beacon_strategy"] == "none" or known.has("beacon")
    assert all(known.has(n) for n in tf.family(gear["belt_tier"]) if stage != "start" or n == "transport-belt")
    levels = list(tf.RESEARCH)
    assert levels.index(gear["research"]) <= levels.index(tf.research_level(known.techs))  # never promised too early


def test_before_logistics_there_are_no_undergrounds_and_no_splitters() -> None:
    from bp_studio.assemble import surface_only

    for args in ({"tech_stage": "start"}, {"tech_stage": "start", "belt": "transport-belt"}, {"researched": ["automation"]}):
        cfg, known = _order(CIRCUIT | args, 4)
        assert known is not None and not cfg.allow_logistics and not known.has("splitter"), args
        belt = PlacedEntity(name="transport-belt", x=0, y=0)
        assert surface_only([belt], cfg)
        assert not surface_only([belt, PlacedEntity(name="underground-belt", x=1, y=0)], cfg)
        assert not surface_only([belt, PlacedEntity(name="splitter", x=1, y=0)], cfg)
    assert _order(CIRCUIT | {"tech_stage": "early"}, 4)[0].allow_logistics


def test_a_later_stage_has_everything_of_the_one_before() -> None:
    sets = [tf.at_stage(s).recipes for s in ("start", "early", "green", "blue", "space")]
    assert all(a < b for a, b in zip(sets, sets[1:]))
    assert tf.at_stage("endgame") is None


def test_a_list_gives_the_best_gear_that_is_there() -> None:
    known = tf.from_list(["automation-2", "logistics-2", "fast-inserter"])
    assert "steel-processing" in known.techs  # what comes before is there too
    gear = tf.gear_for(known)
    assert gear["belt_tier"] == "fast-transport-belt" and gear["inserter_tier"] == "fast-inserter" and gear["module_preset"] == "none"
    assert gear["machines"]["electronics"] == gear["machines"]["metallurgy"] == "assembling-machine-2"
    assert gear["machines"]["furnace"] == "stone-furnace" and gear["pole_type"] == "small-electric-pole" and gear["research"] == "early"
    everything = tf.gear_for(tf.from_list(tf.TECHS))
    assert everything["belt_tier"] == "turbo-transport-belt" and everything["research"] == "space"
    assert everything["module_preset"] == "max_prod_speed_beacons" and everything["machines"]["electronics"] == "electromagnetic-plant"


def test_items_count_as_their_technology() -> None:
    by_item, by_tech = tf.from_list(["assembling-machine-2"]), tf.from_list(["automation-2"])
    assert by_item.techs == by_tech.techs and by_item.recipes == by_tech.recipes
    assert tf.from_list(["iron-plate"]).techs == frozenset()  # there from the start
    with pytest.raises(tf.UnknownName, match="automation-2"):
        tf.from_list(["automaton-2"])


def test_inserter_research_follows_the_bonuses() -> None:
    level = lambda *names: tf.research_level(tf.from_list(names).techs)  # noqa: E731
    assert level("bulk-inserter") == "early"
    assert level("inserter-capacity-bonus-1") == "early"  # plain hands carry one thing still
    assert level("inserter-capacity-bonus-2") == "blue"
    assert level("inserter-capacity-bonus-7") == "blue"  # belts carry no stacks yet
    assert level("inserter-capacity-bonus-7", "transport-belt-capacity-2") == "space"


def test_orders_get_the_gear_of_the_stage() -> None:
    cfg, known = _config({**CIRCUIT, "tech_stage": "early"}, 1)
    assert (cfg.belt_tier, cfg.inserter_tier, cfg.module_preset.value, cfg.research) == ("transport-belt", "inserter", "none", "early")
    assert cfg.machines.electronics == "assembling-machine-1" and cfg.beacon_strategy.value == "none" and known.stage == "early"
    # what the caller names itself wins, the rest of the stage stays
    cfg, known = _config({**CIRCUIT, "tech_stage": "early", "belt": "fast-transport-belt", "machines": {"assembling": "assembling-machine-2"}}, 1)
    assert cfg.belt_tier == "fast-transport-belt" and known.has("fast-splitter")
    assert cfg.machines.assembling == "assembling-machine-2" and cfg.machines.electronics == "assembling-machine-1"
    # nothing said: the end game defaults as before
    cfg, known = _config(CIRCUIT, 1)
    assert known is None and cfg == StudioConfig(target_recipe="electronic-circuit", target_items_per_sec=2, cpu_workers=1)
    assert _config({**CIRCUIT, "tech_stage": "endgame"}, 1)[0] == cfg


def test_explicit_switches() -> None:
    cfg, _ = _config({**CIRCUIT, "beacon_strategy": "none", "allow_belt_weaving": False, "allow_long_inserters": False}, 1)
    assert cfg.beacon_strategy.value == "none" and not cfg.allow_belt_weaving and not cfg.allow_long_inserters


@pytest.mark.parametrize(("args", "says"), [
    ({"researched": []}, "electronics"),  # not even an inserter
    ({"researched": ["automation"], "belt": "express-transport-belt"}, "logistics-3"),
    ({"researched": ["automation"], "recipe": "advanced-circuit"}, "advanced-circuit"),
    ({"researched": ["automation"], "machines": {"electronics": "electromagnetic-plant"}}, "electromagnetic-plant"),
    ({"researched": ["automation"], "modules": "nauvis_tier1", "machines": {"electronics": "assembling-machine-2"}}, "assembling-machine-2"),
    ({"researched": ["automation"], "quality": "rare"}, "quality-module"),
    ({"researched": ["no-such-thing"]}, "neither a technology nor"),
    ({"tech_stage": "early", "recipe": "processing-unit"}, "tech_stage"),
])
def test_what_is_not_researched_is_refused_with_its_technology(args: dict, says: str) -> None:
    with pytest.raises(ToolError, match=says):
        _order({**CIRCUIT, **args}, 1)


def test_a_part_that_is_not_researched_may_come_from_outside() -> None:
    order = {"recipe": "flying-robot-frame", "rate_per_sec": 0.1, "researched": ["robotics"]}
    assert _order(order, 1)[0].target_recipe == "flying-robot-frame"
    known = tf.from_list(["automation"])
    text = tf.missing_in_plan([("copper-cable", "assembling-machine-1", "", ""), ("steel-plate", "electric-furnace", "", "")], "inserter", known)
    assert any("external_items" in t and "steel-processing" in t for t in text) and any("electric-furnace" in t for t in text)


def test_a_list_decides_over_a_stage() -> None:
    cfg, known = _config({**CIRCUIT, "tech_stage": "blue", "researched": ["automation-2", "electronics"]}, 1)
    assert cfg.belt_tier == "transport-belt" and known.stage == "" and cfg.machines.electronics == "assembling-machine-2"
    cfg, _ = _config({**CIRCUIT, "tech_stage": "early", "researched": list(tf.TECHS)}, 1)
    assert cfg.belt_tier == "transport-belt" and cfg.module_preset.value == "none"  # the usual things of the stage


def _layout(*names: str) -> BlueprintVariant:
    ents = [PlacedEntity(name=n, x=k, y=0) for k, n in enumerate(names)]
    ents[0].modules = {"speed-module": 2}
    return BlueprintVariant(variant_id="t", path_name="", path_tagline="", strategy_tag="none|cells", entities=ents, tile_width=9, tile_height=1,
                            occupied_tiles=1, items_per_sec=1, power_mw=0, beacons_avg=0, max_belt_load_pct=0)


def test_a_finished_layout_is_looked_through() -> None:
    v = _layout("assembling-machine-2", "beacon", "long-handed-inserter", "display-panel", "substation")
    assert tf.not_allowed(v, StudioConfig(), None) == []
    strict = StudioConfig(beacon_strategy="none", allow_long_inserters=False)
    assert tf.not_allowed(v, strict, None) == ["beacon", "long-handed-inserter"]
    known = tf.from_list(["automation-2"])
    assert tf.not_allowed(v, StudioConfig(add_io_signposts=False), known) == ["beacon", "speed-module", "substation"]


def test_belt_families() -> None:
    assert all(len(set(tf.family(b))) == 3 for b in BELTS)
