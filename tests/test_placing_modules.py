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
    manager = StudioSessionManager()
    monkeypatch.setattr(manager, "_proven_whole", lambda _, v, __: v)
    sim = ContinuousSimJob("t", SimRequest(config=cfg))
    got = manager._share_inputs(sim, module, 3, _sized(stack(module, 3), "stacked", 100))
    assert tries == [0, 1000] and got.variant_id == "free1000"
    assert got.joining_share == 0.5 and any("50% more space" in line for line in sim.event_log)
