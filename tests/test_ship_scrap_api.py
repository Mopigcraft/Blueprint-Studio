"""The pages of the cargo ship and of the order from scrap, and their words: what the server answers."""

from __future__ import annotations


from pathlib import Path
import threading
from types import SimpleNamespace

from fastapi.testclient import TestClient

from bp_studio import server
from bp_studio.models import BlueprintVariant
from bp_studio.server import app

client = TestClient(app, base_url="http://127.0.0.1")
EM = "electromagnetic-science-pack"


def test_a_ship_comes_with_its_drawing_and_blueprint() -> None:
    got = client.post("/api/ship/build", json={"cargo_bays": 8, "route": ["nauvis", "vulcanus"]}).json()
    assert got["cargo_bays"] == 8 and got["free_slots"] > 100 and got["rockets"] > 40
    assert got["tiles"] and got["view"]["entities"] and got["blueprint"].startswith("0")


def test_a_route_without_a_straight_way_is_refused() -> None:
    r = client.post("/api/ship/build", json={"route": ["vulcanus", "fulgora"]})
    assert r.status_code == 400 and "straight way" in r.json()["detail"]


def test_only_things_made_from_scrap_are_offered() -> None:
    got = client.get("/api/scrap/products").json()
    assert got["here"][0] == "electromagnetic-science-pack" and {EM, "recycler", "lightning-rod", "superconductor", "tesla-turret"} <= set(got["here"])
    assert "accumulator" in got["rest"] and "sulfuric-acid" not in got["rest"] and not set(got["here"]) & set(got["rest"])


def test_the_loop_comes_at_once_with_its_drawing() -> None:
    got = client.post("/api/scrap/plan", json={"product": EM, "per_min": 30}).json()
    assert got["ok"] and got["outside"] == ["heavy-oil"] and got["line"] is None and got["whole"] is None
    view = got["views"]["ring"]  # what the drawing goes by
    assert set(got["views"]) == {"ring"} and set(view["raw_inputs_per_sec"]) == {"scrap"} and view["entities"]


def test_an_order_too_large_says_how_much_can_be_had() -> None:
    got = client.post("/api/scrap/plan", json={"product": "accumulator", "per_min": 600}).json()
    assert not got["ok"] and got["worst"] == "battery" and got["most_loops"] == 8 and got["loop_scrap"] == 60 and got["loops_needed"] > 8
    most = got["most_per_min"]
    assert 0 < most < 600
    assert client.post("/api/scrap/plan", json={"product": "accumulator", "per_min": most}).json()["ok"]
    assert not client.post("/api/scrap/plan", json={"product": "accumulator", "per_min": most + 1}).json()["ok"]


def test_a_wrong_order_is_refused() -> None:
    for wrong in ({"product": EM, "per_min": 0}, {"product": "sulfuric-acid", "per_min": 10},
                  {"product": EM, "per_min": 10, "belt": "rail"}):
        assert client.post("/api/scrap/plan", json=wrong).status_code == 400, wrong


def test_the_book_of_a_found_line_has_the_whole_factory_and_its_drawings(monkeypatch) -> None:
    line = BlueprintVariant.model_validate_json((Path(__file__).parent / "data" / "scrap_line_superconductor.json").read_text(encoding="utf-8"))
    config = SimpleNamespace(target_recipe="superconductor")
    sim = SimpleNamespace(lock=threading.Lock(), variants=[line], error=None, req=SimpleNamespace(config=config))
    monkeypatch.setattr(server.SESSION_MANAGER, "get_sim", lambda sim_id: sim)
    got = client.post("/api/scrap/book", json={"sim_id": "x", "order": {"product": "superconductor", "per_min": 45}}).json()
    assert got["blueprint"].startswith("0") and got["joined"] and got["robots"] >= 20 and got["power_peak_mw"] > got["power_mw"]
    assert set(got["views"]) == {"whole", "ring", "line"} and all(v["entities"] for v in got["views"].values())

    # with `check` the page asks again until the layout has been run in the game
    from bp_studio import scrap_order

    release = threading.Event()

    def game(result, stop=None):
        def run(factory):
            release.wait(10)
            return 45.5
        return run

    monkeypatch.setattr(scrap_order, "can_check", lambda: True)
    monkeypatch.setattr(scrap_order, "game_check", game)
    ask = {"sim_id": "x", "order": {"product": "superconductor", "per_min": 45}, "check": True}
    assert client.post("/api/scrap/book", json=ask).json() == {"ok": True, "checking": True}
    release.set()
    server._SCRAP_CHECKS.popitem()[1].thread.join(20)
    server._SCRAP_CHECKS.clear()
    done = client.post("/api/scrap/book", json=ask).json()
    while done.get("checking"):
        done = client.post("/api/scrap/book", json=ask).json()
    assert done["game_per_min"] == 45.5 and done["blueprint"].startswith("0")
    server._SCRAP_CHECKS.clear()
