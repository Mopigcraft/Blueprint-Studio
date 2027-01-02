"""All ways to place modules are compared; the smallest one that works in Factorio stays."""

from __future__ import annotations

import pytest
from test_modules import _module

from bp_studio import joining
from bp_studio.models import BlueprintVariant
from bp_studio.modules import stack
from bp_studio.sessions import ContinuousSimJob, SimRequest, StudioSessionManager


def _sized(v: BlueprintVariant, name: str, width: int) -> BlueprintVariant:
    return v.model_copy(update={"variant_id": name, "tile_width": width, "tile_height": 100})


@pytest.mark.parametrize(("works", "expected"), [({"free", "bus"}, "free"), ({"bus"}, "bus"), (set(), "stacked")])
def test_smallest_that_works(monkeypatch: pytest.MonkeyPatch, works: set[str], expected: str) -> None:
    cfg, module = _module()
    stacked = _sized(stack(module, 3), "stacked", 80)
    tries: list[int] = []

    def arrange(*_: object, first: int = 0) -> BlueprintVariant:
        tries.append(first)
        return _sized(module, "free", 100)

    monkeypatch.setattr(joining, "ways_along_bus", lambda *_: [_sized(module, "bus", 140)])
    monkeypatch.setattr(joining, "arrange", arrange)
    monkeypatch.setattr(joining, "tidied", lambda v, _: v)
    monkeypatch.setattr(joining, "pull", lambda vs, *_: vs)  # the sizes here are made up
    manager = StudioSessionManager()
    monkeypatch.setattr(manager, "_proven_whole", lambda _, v, __: v if v.variant_id in works else None)
    sim = ContinuousSimJob("t", SimRequest(config=cfg))
    got = manager._share_inputs(sim, module, 3, stacked)
    assert got.variant_id == expected
    assert tries == [0]  # 25% more space is fine


def test_much_waste_gets_another_try_and_is_told(monkeypatch: pytest.MonkeyPatch) -> None:
    cfg, module = _module()
    tries: list[int] = []

    def arrange(*_: object, first: int = 0) -> BlueprintVariant:
        tries.append(first)
        return _sized(module, f"free{first}", 170 if first == 0 else 150)

    monkeypatch.setattr(joining, "ways_along_bus", lambda *_: [_sized(module, "bus", 180)])
    monkeypatch.setattr(joining, "arrange", arrange)
    monkeypatch.setattr(joining, "tidied", lambda v, _: v)
    monkeypatch.setattr(joining, "pull", lambda vs, *_: vs)
    manager = StudioSessionManager()
    monkeypatch.setattr(manager, "_proven_whole", lambda _, v, __: v)
    sim = ContinuousSimJob("t", SimRequest(config=cfg))
    got = manager._share_inputs(sim, module, 3, _sized(stack(module, 3), "stacked", 100))
    assert tries == [0, 1000] and got.variant_id == "free1000"
    assert got.joining_share == 0.5 and any("50% more space" in line for line in sim.event_log)


@pytest.mark.parametrize(("works", "expected"), [({"bus", "bus pulled"}, "bus pulled"), ({"bus"}, "bus")])
def test_the_smallest_way_is_also_tried_pulled_together(monkeypatch: pytest.MonkeyPatch, works: set[str], expected: str) -> None:
    """The bus leaves ragged gaps: pulled together a big factory took 7 to 18% less. The way as it was stays for when it is slow."""
    cfg, module = _module()
    monkeypatch.setattr(joining, "ways_along_bus", lambda *_: [_sized(module, "bus", 140)])
    monkeypatch.setattr(joining, "arrange", lambda *_, **__: None)
    monkeypatch.setattr(joining, "tidied", lambda v, _: v)
    monkeypatch.setattr(joining, "pull", lambda vs, *_: [_sized(v, f"{v.variant_id} pulled", 120) for v in vs])
    manager = StudioSessionManager()
    monkeypatch.setattr(manager, "_proven_whole", lambda _, v, __: v if v.variant_id in works else None)
    got = manager._share_inputs(ContinuousSimJob("t", SimRequest(config=cfg)), module, 3, _sized(stack(module, 3), "stacked", 140))
    assert got.variant_id == expected


def test_a_huge_factory_is_not_pulled_together(monkeypatch: pytest.MonkeyPatch) -> None:
    """With 12000 things it took 26 seconds and gave nothing."""
    cfg, module = _module()
    monkeypatch.setattr(joining, "MOST_PULLED", 0)
    monkeypatch.setattr(joining, "ways_along_bus", lambda *_: [_sized(module, "bus", 140)])
    monkeypatch.setattr(joining, "arrange", lambda *_, **__: None)
    monkeypatch.setattr(joining, "tidied", lambda v, _: v)
    monkeypatch.setattr(joining, "pull", lambda *_: pytest.fail("pulled"))
    manager = StudioSessionManager()
    monkeypatch.setattr(manager, "_proven_whole", lambda _, v, __: v)
    got = manager._share_inputs(ContinuousSimJob("t", SimRequest(config=cfg)), module, 3, _sized(stack(module, 3), "stacked", 140))
    assert got.variant_id == "bus"
