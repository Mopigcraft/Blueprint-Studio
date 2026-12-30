"""Lightning rods on Fulgora (`storms.py`): where they stand, and every way a layout leaves the program."""

from __future__ import annotations

import base64
import json
from pathlib import Path
import zlib

import pytest
from test_mall_stations import _req
from test_modules import _module

from bp_studio import saves, storms
from bp_studio.mall import build
from bp_studio.models import BlueprintVariant, PlacedEntity, Repeat, StudioConfig, SupplyChoices
from bp_studio.roboports import with_extras
from bp_studio.sessions import ContinuousSimJob, SimRequest


def _cfg(target: str = "electronic-circuit", preset: str = "nauvis_main_bus") -> StudioConfig:
    return StudioConfig(target_recipe=target, target_items_per_sec=0.5, supply=SupplyChoices(planet_preset=preset))


FULGORA = _cfg(preset="fulgora_scrap_bus")


def _layout(*entities: PlacedEntity, **more: object) -> BlueprintVariant:
    return BlueprintVariant(variant_id="x", path_name="x", path_tagline="", strategy_tag="x", entities=list(entities),
                            tile_width=max(e.x2 for e in entities), tile_height=max(e.y2 for e in entities), occupied_tiles=len(entities),
                            items_per_sec=0.5, power_mw=1.0, beacons_avg=0.0, max_belt_load_pct=0.0, raw_inputs_per_sec={}, **more)


def _belts(width: int, height: int, step: int = 2) -> list[PlacedEntity]:
    return [PlacedEntity(name="transport-belt", x=x, y=y, role="in_belt") for x in range(0, width, step) for y in range(0, height, step)]


def _rods(v: BlueprintVariant) -> list[tuple[int, int]]:
    return [(e.x, e.y) for e in v.entities if e.name == storms.ROD]


def _guarded(v: BlueprintVariant) -> bool:
    rods = _rods(v)
    return bool(rods) and all(storms.covered(e, rods) for e in v.entities if e.name != storms.ROD)


def test_which_factories_stand_on_fulgora() -> None:
    assert storms.on_fulgora(FULGORA)
    assert storms.on_fulgora(_cfg("electromagnetic-science-pack"))  # made only there, whatever it is fed with
    assert not storms.on_fulgora(_cfg()) and not storms.on_fulgora(_cfg(preset="vulcanus_molten_bus"))


def test_rods_reach_everything_and_the_layout_keeps_its_size() -> None:
    v = _layout(*_belts(70, 40))
    out = storms.with_rods(v)
    assert _guarded(out) and (out.tile_width, out.tile_height) == (v.tile_width, v.tile_height)
    assert storms.with_rods(out) is out and not _rods(v)  # what was given stays as it was
    taken = [(e.x, e.y) for e in out.entities]
    assert len(taken) == len(set(taken))


def test_a_full_layout_grows_right_and_down_and_no_rod_stands_before_a_belt_end() -> None:
    v = _layout(*_belts(9, 9, step=1))
    out = storms.with_rods(v)
    assert _guarded(out) and (out.tile_width, out.tile_height) != (9, 9)
    assert all(x >= 0 and y >= 0 and not (x >= 9 and y < 9) and not (y >= 9 and x < 9) for x, y in _rods(out))


def test_a_piece_that_repeats_never_grows() -> None:
    piece = _layout(*_belts(12, 8), repeat=Repeat(most=4, pitch=12, shares={}))
    out = storms.with_rods(piece)
    assert _guarded(out) and out.tile_width == piece.tile_width and all(0 <= x < 12 for x, _ in _rods(out))


def test_what_is_added_to_a_finished_layout_has_rods_on_fulgora_only() -> None:
    v = _layout(*_belts(20, 20))
    assert _guarded(with_extras(v, FULGORA)) and with_extras(v, _cfg()) is v


@pytest.mark.parametrize(("cfg", "rods"), [(FULGORA, True), (_cfg(), False)])
def test_every_layout_a_search_shows_is_guarded(cfg: StudioConfig, rods: bool) -> None:
    sim = ContinuousSimJob("t", SimRequest(config=cfg))
    sim.variants = [_layout(*_belts(20, 20))]
    assert bool(_rods(sim.variants[0])) == rods
    part = ContinuousSimJob("p", SimRequest(config=cfg))  # a part of a bigger factory gets them when it is joined
    part.is_part = True
    part.variants = [_layout(*_belts(20, 20))]
    assert not _rods(part.variants[0])


def test_a_layout_saved_without_rods_comes_back_with_them(own_saves: Path) -> None:
    cfg, module = _module()
    on_fulgora = cfg.model_copy(update={"supply": cfg.supply.model_copy(update={"planet_preset": "fulgora_scrap_bus"})})
    made = saves.save(module, SimRequest(config=on_fulgora).model_dump(mode="json"), [])
    _facts, layout, _cfg_saved = saves.load(made["id"])
    assert _guarded(layout)
    text = _facts["blueprint"]
    entities = json.loads(zlib.decompress(base64.b64decode(text[1:])))["blueprint"]["entities"]
    assert sum(e["name"] == storms.ROD for e in entities) == len(_rods(layout))


def test_the_page_of_the_mall_for_fulgora_has_rods() -> None:
    out = build(_req(["iron-gear-wheel", "lightning-collector"]))
    pages = [p["blueprint"] for p in json.loads(zlib.decompress(base64.b64decode(out["book"][1:])))["blueprint_book"]["blueprints"]]
    with_rod = [p for p in pages if any(e["name"] == storms.ROD for e in p["entities"])]
    assert with_rod == [pages[-1]] and "fulgora" in pages[-1]["label"]
