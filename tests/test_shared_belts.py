"""An entry belt with a thing of its own on each lane: the player has to be told of both."""

from __future__ import annotations

import json
from pathlib import Path

from bp_studio.exporter import to_draftsman_blueprint
from bp_studio.models import BlueprintVariant, StudioConfig

ROOT = Path(__file__).resolve().parents[1]


def test_the_blueprint_says_what_rides_on_each_lane() -> None:
    raw = json.loads((ROOT / "tests" / "data" / "stack-green-circuits-45.json").read_text(encoding="utf-8"))
    cfg = StudioConfig.model_validate(raw["config"])
    v = BlueprintVariant.model_validate(raw["layout"])
    assert "Belts in" not in to_draftsman_blueprint(v, cfg).description
    entry = next(e for e in v.entities if e.icon_name == "|iron-plate")
    both = v.model_copy(update={"entities": [e.model_copy(update={"icon_name": "iron-plate|copper-plate"}) if e is entry else e for e in v.entities]})
    assert "Belts in: 1 with iron-plate on one lane and copper-plate on the other" in to_draftsman_blueprint(both, cfg).description
