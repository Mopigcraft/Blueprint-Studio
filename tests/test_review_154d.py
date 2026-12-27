"""Mistakes found by the review of 1.5.4: saves and the copy for the editor."""

import pytest
from draftsman.blueprintable import get_blueprintable_from_string

from bp_studio import saves
from bp_studio.book import test_copy as editor_copy
from bp_studio.models import BlueprintVariant, Direction21, PlacedEntity, StudioConfig

CFG = StudioConfig(target_recipe="electronic-circuit", target_items_per_sec=1)


def _variant(entities, raw):
    base = dict(variant_id="x", strategy_tag="", entities=entities, tile_width=6, tile_height=3, area=18, occupied_tiles=len(entities),
                items_per_sec=1.0, raw_inputs_per_sec=raw, byproducts_per_sec={})
    for name, field in BlueprintVariant.model_fields.items():
        if name not in base and field.is_required():
            base[name] = "" if field.annotation is str else 0
    return BlueprintVariant(**base)


def test_a_layout_with_other_modules_is_saved_too(tmp_path, monkeypatch):
    monkeypatch.setenv("BP_STUDIO_SAVES", str(tmp_path))

    def keep(module):
        machine = PlacedEntity(name="assembling-machine-3", x=0, y=0, width=3, height=3, recipe="electronic-circuit", modules={module: 4})
        return saves.save(_variant([machine], {}), {"config": CFG.model_dump(mode="json")}, [])

    first, second, again = keep("speed-module"), keep("productivity-module-3"), keep("speed-module")
    assert not second["existed"] and second["id"] != first["id"]
    assert again["existed"] and again["id"] == first["id"]


@pytest.mark.filterwarnings("error::draftsman.warning.OverlappingObjectsWarning")
def test_the_editor_copy_puts_no_two_chests_on_one_tile():
    belt = PlacedEntity(name="transport-belt", x=0, y=1, direction=Direction21.EAST, icon_name="iron-plate|copper-cable", flow_per_sec=2, role="in_belt")
    bp = get_blueprintable_from_string(editor_copy(_variant([belt], {"iron-plate": 1, "copper-cable": 1}), CFG))
    assert not [e for e in bp.entities if e.name == "infinity-chest"]
    assert "Put by hand" in bp.description and "copper-cable, iron-plate" in bp.description
