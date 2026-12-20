"""What the app shows while it searches: older moments, all results as a book, and how busy the computer is."""

from fastapi.testclient import TestClient
from test_modules import _module

from bp_studio.models import BlueprintVariant
from bp_studio.server import SESSION_MANAGER, app
from bp_studio.sessions import ContinuousSimJob, SimRequest

client = TestClient(app)


def _search() -> tuple[ContinuousSimJob, BlueprintVariant]:
    cfg, module = _module()
    sim = ContinuousSimJob("live", SimRequest(config=cfg))
    other = module.model_copy(update={"variant_id": "other"})
    sim.variants = [module, other]
    sim.snaps[1] = module
    SESSION_MANAGER._sims["live"] = sim
    return sim, module


def test_an_older_moment_can_be_shown() -> None:
    _, module = _search()
    got = client.get("/api/sim/live/snap/1").json()
    assert got["area"] == module.area and len(got["entities"]) == len(module.entities)
    assert client.get("/api/sim/live/snap/77").status_code == 404


def test_book_says_how_many_blueprints_it_holds() -> None:
    _search()
    got = client.get("/api/sim/live/book").json()
    assert got["book_string"].startswith("0") and int(got["count"]) == 2


def test_memory_of_the_computer_and_of_the_app() -> None:
    got = client.get("/api/telemetry").json()
    assert 0 < got["ram_percent"] <= 100
    assert 0 < got["ram_app_gb"] < got["ram_total_gb"]


def test_the_race_knows_every_way_and_the_tests_in_the_game() -> None:
    """The Algorithms window races the ways of building; the chart marks every layout measured in Factorio (1.0.1)."""
    sim, module = _search()
    w, h = module.tile_width, module.tile_height
    cells = module.model_copy(update={"variant_id": "cells", "strategy_tag": "auto|cells|med|s4"})
    shape = module.model_copy(update={"variant_id": "shape", "strategy_tag": "auto|bare|med|s4", "tile_width": w - 1})
    block = module.model_copy(update={"variant_id": "block", "strategy_tag": "compact|vlsi_2d|sub|s4", "tile_width": w + 2})
    parts = cells.model_copy(update={"variant_id": "parts", "tile_width": w + 9})
    with sim.lock:
        sim.note_ways({"cells": cells, "whole": shape, "block": block, "parts": parts})
    assert sim.ways == {"cells": w * h, "whole": (w - 1) * h, "block": (w + 2) * h, "parts": (w + 9) * h}
    sim.note_test(module.area, 0.8, 1.0, False)
    sim.note_test(module.area + 50, 1.02, 1.0, True)
    got = client.get("/api/sim/live").json()
    assert got["ways"]["whole"] == (w - 1) * h
    assert [(x["area"], x["ok"]) for x in got["tests"]] == [(module.area, False), (module.area + 50, True)]
    assert got["tests"][0]["real"] == 0.8 and got["tests"][0]["goal"] == 1.0
