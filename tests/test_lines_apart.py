"""What the lines of the single products would take, beside a layout with several products (`apart.lines_area`)."""
from __future__ import annotations

from types import SimpleNamespace

from bp_studio import apart
from bp_studio.models import MachinePreferences, MoreProduct, StudioConfig


def _cfg(recipe: str, more: str, **kw) -> StudioConfig:
    return StudioConfig(target_recipe=recipe, target_items_per_sec=2.0, more_products=[MoreProduct(recipe=more, items_per_sec=2.0)],
                        preferences=MachinePreferences(), **kw)


def _section(recipe: str, w: int, h: int) -> SimpleNamespace:
    return SimpleNamespace(layout=SimpleNamespace(area=w * h, tile_width=w, tile_height=h), config=SimpleNamespace(target_recipe=recipe, target_items_per_sec=2.0))


PAIR = [_section("iron-gear-wheel", 10, 5), _section("copper-cable", 8, 4)]


def test_the_lines_are_listed_with_their_size(monkeypatch) -> None:
    monkeypatch.setattr(apart, "_reaches", lambda v, c: True)
    assert apart.lines_area(_cfg("iron-gear-wheel", "copper-cable"), PAIR) == [
        {"recipe": "iron-gear-wheel", "width": 10, "height": 5, "area": 50}, {"recipe": "copper-cable", "width": 8, "height": 4, "area": 32}]


def test_no_number_when_the_products_go_into_each_other(monkeypatch) -> None:
    monkeypatch.setattr(apart, "_reaches", lambda v, c: True)
    assert apart.lines_area(_cfg("electronic-circuit", "advanced-circuit"), PAIR) is None


def test_no_number_when_a_line_does_not_keep_its_rate_or_is_missing(monkeypatch) -> None:
    monkeypatch.setattr(apart, "_reaches", lambda v, c: c.target_recipe != "copper-cable")
    cfg = _cfg("iron-gear-wheel", "copper-cable")
    assert apart.lines_area(cfg, PAIR) is None
    monkeypatch.setattr(apart, "_reaches", lambda v, c: True)
    assert apart.lines_area(cfg, PAIR[:1]) is None


def test_no_number_when_the_order_has_extras_no_line_has(monkeypatch) -> None:
    monkeypatch.setattr(apart, "_reaches", lambda v, c: True)
    assert apart.lines_area(_cfg("iron-gear-wheel", "copper-cable", add_roboports=True), PAIR) is None
    assert apart.lines_area(_cfg("iron-gear-wheel", "copper-cable", add_lamps=True), PAIR)  # lamps take no space of their own
