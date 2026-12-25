"""What the player has to do so that a factory keeps running is said, and costs the layout no points."""

import pytest

from bp_studio.auditor import TO_DO, audit_variant
from bp_studio.models import StudioConfig
from bp_studio.module_search import whole_patterns


@pytest.mark.parametrize("recipe,rate,code", [("uranium-processing", 0.005, "take_away"), ("coal-liquefaction", 60, "take_away"), ("rocket-part", 1, "launch")])
def test_what_to_do_is_said(recipe, rate, code):
    cfg = StudioConfig(target_recipe=recipe, target_items_per_sec=rate, supply={"planet_preset": "direct_only"}, beacon_strategy="none")
    v = whole_patterns(cfg)[0]
    report = audit_variant(v, cfg)
    said = [f for f in report.findings if f.say.code in TO_DO]
    assert [f.say.code for f in said] == [code]
    if code == "take_away":
        assert said[0].say.args["items"] == list(v.byproducts_per_sec)
    lost = sum({"critical": 20, "warning": 10, "tip": 3}[f.severity] for f in report.findings if f not in said)
    assert report.score_pct == max(40, 100 - lost)


def test_an_ordinary_factory_has_nothing_to_do():
    cfg = StudioConfig(target_recipe="electronic-circuit", target_items_per_sec=2, supply={"planet_preset": "direct_only"}, beacon_strategy="none")
    assert not any(f.say.code in TO_DO for f in audit_variant(whole_patterns(cfg)[0], cfg).findings)
