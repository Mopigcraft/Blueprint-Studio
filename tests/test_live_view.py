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
