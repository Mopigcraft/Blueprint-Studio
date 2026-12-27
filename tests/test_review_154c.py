"""Found in the review before 1.5.4: the factory of solid fuel asked for in unusual but allowed ways."""

import threading

from fastapi.testclient import TestClient
import pytest

from bp_studio.mcp_tools import Studio
from bp_studio.server import app

ASK = {"kind": "steam", "mw": 40, "fuel": "solid-fuel", "belt": "transport-belt", "factory": {"minutes": 5}}


@pytest.mark.parametrize("change", [{"mw": "40"}, {"row": "3"}, {"mw": None}, {"factory": {}}])
def test_factory_takes_what_the_plant_takes(change: dict) -> None:
    ask = {**ASK, **change}
    if ask["mw"] is None:  # left out: the plant has a default of its own
        del ask["mw"]
    r = TestClient(app, base_url="http://127.0.0.1", raise_server_exceptions=False).post("/api/power/build", json=ask)
    assert r.status_code == 200, r.text
    assert r.json()["factory"]["kind"] == "fuel"


def test_mcp_empty_wishes_give_the_default_factory() -> None:
    args = {"kind": "steam", "megawatts": 40, "fuel": "solid-fuel", "fuel_factory": {}}
    told = Studio.design_power_plant(None, args, threading.Event())  # type: ignore[arg-type]
    assert told["fuel_factory"]["blueprint"]
