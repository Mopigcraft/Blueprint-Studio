"""Roboports in a finished layout (`roboports.py`): free places first, one powered network, and the test in Factorio."""

from __future__ import annotations

from pathlib import Path
import time

import pytest

from bp_studio import judge
from bp_studio.catalog import ALL_POLES, pole_reach
from bp_studio.exporter import export_blueprint_string, pole_wires
from bp_studio.models import BeaconStrategy, BlueprintVariant, ModulePreset, PlacedEntity, StudioConfig
from bp_studio.module_search import whole_patterns
from bp_studio.oracle import _detect_io_ports, oracle_available, reaches_rate, verify_variants_in_factorio
from bp_studio.roboports import BUILDS, ENOUGH, LOGISTIC, ROBOPORT, add_roboports, one_network, share_served, with_extras


def _cfg(recipe: str, rate: float, **more: object) -> StudioConfig:
    return StudioConfig(target_recipe=recipe, target_items_per_sec=rate, module_preset=ModulePreset.NONE, beacon_strategy=BeaconStrategy.NONE,
                        add_roboports=True, **more)


SAMPLES = {
    "refinery": _cfg("advanced-oil-processing", 50.0),
    "circuits": _cfg("electronic-circuit", 5.0, supply={"planet_preset": "direct_only"}, machines={"electronics": "assembling-machine-3"}),
    "science": _cfg("automation-science-pack", 2.0, supply={"planet_preset": "direct_only"}),
}


def _ports(v: BlueprintVariant) -> list[tuple[int, int]]:
    return [(e.x, e.y) for e in v.entities if e.name == ROBOPORT]


def _no_overlap(v: BlueprintVariant) -> None:
    seen: set[tuple[int, int]] = set()
    for e in v.entities:
        for x in range(e.x, e.x2):
            for y in range(e.y, e.y2):
                assert 0 <= x < v.tile_width and 0 <= y < v.tile_height, e
                assert (x, y) not in seen, e
                seen.add((x, y))


def _good(before: BlueprintVariant, v: BlueprintVariant) -> None:
    ports = _ports(v)
    _no_overlap(v)
    assert one_network(ports)
    assert share_served(ports, before.tile_width, before.tile_height, BUILDS) == 1.0
    assert v.tile_width - before.tile_width in (0, 4) and v.tile_height - before.tile_height in (0, 4)
    assert judge.powered(v)  # every roboport near a pole, and one grid
    assert len(pole_wires(v.entities)) == sum(e.name in ALL_POLES for e in v.entities) - 1
    kept = [e for e in v.entities if e.name != ROBOPORT]
    assert kept[: len(before.entities)] == before.entities  # nothing was moved


def test_off_unless_asked() -> None:
    assert StudioConfig().add_roboports is False
    cfg = SAMPLES["refinery"].model_copy(update={"add_roboports": False})
    v = whole_patterns(cfg)[0]
    assert with_extras(v, cfg) is v


@pytest.mark.parametrize("name", SAMPLES)
def test_a_factory_gets_a_powered_network(name: str) -> None:
    cfg = SAMPLES[name]
    v = whole_patterns(cfg)[0]
    v.real_items_per_sec = 1.0
    got = add_roboports(v, cfg)
    assert _ports(got)
    _good(v, got)
    assert got.real_items_per_sec is None  # a changed layout has to be measured again
    assert _detect_io_ports(got, cfg) == _detect_io_ports(v, cfg)  # what comes in and goes out stays where it was
    assert add_roboports(got, cfg) is got
    assert got.area == v.area  # a strip for the roboport is no part of the shape
    assert export_blueprint_string(got, cfg).startswith("0")


def _field(width: int, height: int, *holes: tuple[int, int]) -> BlueprintVariant:
    """Machines everywhere, a pole in every 7th tile between them, and free places of 4x4."""
    es = [PlacedEntity(name="medium-electric-pole", x=x, y=y, role="pole") for x in range(3, width, 7) for y in range(3, height, 7)]
    taken = {(e.x, e.y) for e in es}
    open_ = {(x + dx, y + dy) for x, y in holes for dx in range(4) for dy in range(4)}
    taken |= open_
    es = [e for e in es if (e.x, e.y) not in open_]
    es += [PlacedEntity(name="steel-chest", x=x, y=y, role="scenery") for x in range(width) for y in range(height) if (x, y) not in taken]
    return BlueprintVariant(variant_id="f", path_name="", path_tagline="", strategy_tag="x|cells|x", entities=es, tile_width=width, tile_height=height,
                            occupied_tiles=len(es), items_per_sec=1.0, power_mw=0.0, beacons_avg=0.0, max_belt_load_pct=0.0)


def test_a_free_place_inside_keeps_the_size() -> None:
    v = _field(30, 30, (12, 14))
    got = add_roboports(v, StudioConfig())
    assert _ports(got) == [(12, 14)] and (got.tile_width, got.tile_height) == (30, 30)


def test_without_a_free_place_it_grows_by_one_strip_only() -> None:
    v = _field(40, 28)
    got = add_roboports(v, StudioConfig())
    _good(v, got)
    assert (got.tile_width, got.tile_height) == (40, 32)  # below: from the right end it would serve only half of it


@pytest.mark.parametrize("size", [(140, 40), (60, 130), (120, 120)])
def test_a_big_factory_gets_several_in_one_network(size: tuple[int, int]) -> None:
    v = _field(*size, *((x, y) for x in range(18, size[0] - 4, 36) for y in range(18, size[1] - 4, 36)))
    got = add_roboports(v, StudioConfig())
    _good(v, got)
    assert len(_ports(got)) >= 2 and (got.tile_width, got.tile_height) == size
    assert share_served(_ports(got), *size, LOGISTIC) >= ENOUGH


def test_a_big_factory_without_free_places_gets_what_is_possible() -> None:
    v = _field(120, 60)
    got = add_roboports(v, StudioConfig())
    _no_overlap(got)
    assert one_network(_ports(got)) and share_served(_ports(got), 120, 60, BUILDS) > 0.9


def test_exits_on_the_right_stay_open() -> None:
    v = _field(30, 60)
    belt = PlacedEntity(name="transport-belt", x=29, y=20, direction=4, role="out_belt")  # type: ignore[arg-type]
    v = v.model_copy(update={"entities": [e for e in v.entities if (e.x, e.y) != (29, 20)] + [belt]})
    got = add_roboports(v, StudioConfig())
    for x, y in _ports(got):
        assert not (x + 4 > 30 and y <= 21 and y + 4 > 19)


@pytest.mark.parametrize("pole", ["small-electric-pole", "medium-electric-pole", "substation"])
def test_only_the_chosen_pole_is_added(pole: str) -> None:
    cfg = SAMPLES["science"].model_copy(update={"pole_type": pole})
    v = whole_patterns(cfg)
    if not v:
        pytest.skip("no such shape with this pole")
    got = add_roboports(v[0], cfg)
    assert {e.name for e in got.entities if e.name in ALL_POLES} == {pole}
    for x, y in _ports(got):
        assert any(abs(x + 2 - e.x - e.width / 2) < (pole_reach(e)[0] + 4) / 2 and abs(y + 2 - e.y - e.height / 2) < (pole_reach(e)[0] + 4) / 2
                   for e in got.entities if e.name in ALL_POLES)


def test_without_poles_nothing_is_added() -> None:
    v = whole_patterns(SAMPLES["science"])[0]
    bare = v.model_copy(update={"entities": [e for e in v.entities if e.name not in ALL_POLES]})
    assert add_roboports(bare, SAMPLES["science"]) is bare


@pytest.mark.game
@pytest.mark.skipif(not oracle_available(), reason="Factorio 2.1 not installed")
def test_layouts_with_roboports_in_real_factorio() -> None:
    """The whole rate, nothing in the way, and every roboport powered in one network."""
    for name, cfg in SAMPLES.items():
        v = add_roboports(whole_patterns(cfg)[0], cfg)
        r = verify_variants_in_factorio([v], cfg, measure_ticks=3600)["results"][0]
        print(f"  [roboports] {name}: planned {v.items_per_sec:.2f}/s, measured {r['real_items_per_sec']:.2f}/s, {r['roboports']}, {v.tile_width}x{v.tile_height}")
        assert r["failed_placements"] == 0 and reaches_rate(r["real_items_per_sec"], cfg.target_items_per_sec)
        n = len(_ports(v))
        assert r["roboports"] == {"count": n, "networks": 1, "powered": n}


@pytest.mark.game
@pytest.mark.skipif(not oracle_available(), reason="Factorio 2.1 not installed")
def test_a_search_with_roboports_measures_what_it_shows(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from bp_studio import roboports
    from bp_studio.search_state import SimRequest
    from bp_studio.sessions import StudioSessionManager

    monkeypatch.setattr(roboports, "WORTH_FROM", 0)  # a factory this small gets none otherwise, and a big one takes too long
    cfg = _cfg("advanced-circuit", 1.0, add_lamps=True)
    manager = StudioSessionManager()
    sim = manager.get_sim(manager.start_simulation(SimRequest(config=cfg, max_time_sec=20, save_result=False, warm_start=False, cells_dir=str(tmp_path))))
    assert sim is not None
    end = time.monotonic() + 240
    while sim.status in ("running", "verifying") and time.monotonic() < end:
        time.sleep(0.5)
    assert sim.status == "converged", (sim.status, sim.error)
    best = sim.variants[0]
    print(f"  [roboports] search: planned {best.items_per_sec:.2f}/s, measured {best.real_items_per_sec}/s, {best.tile_width}x{best.tile_height}")
    assert _ports(best) and any(e.name == "small-lamp" for e in best.entities)
    assert reaches_rate(best.real_items_per_sec or 0.0, 1.0)


def test_a_small_factory_gets_none() -> None:
    cfg = SAMPLES["circuits"]
    v = whole_patterns(cfg)[0]
    assert max(v.tile_width, v.tile_height) < 40 and with_extras(v, cfg) is v
    assert _ports(with_extras(v.model_copy(update={"tile_width": 40}), cfg))
