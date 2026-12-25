"""The app answers this computer only: no DNS rebinding, no changes from other web pages."""

from fastapi.testclient import TestClient

from bp_studio.server import _host_of, app


def test_only_local_names_are_answered() -> None:
    c = TestClient(app)
    assert c.get("/api/saves").status_code == 200
    assert c.get("/api/saves", headers={"host": "127.0.0.1:8765"}).status_code == 200
    assert c.get("/api/saves", headers={"host": "[::1]:8765"}).status_code == 200
    assert c.get("/api/saves", headers={"host": "evil.example:8765"}).status_code == 403  # a name pointed at 127.0.0.1


def test_changes_come_from_the_apps_own_page_only() -> None:
    c = TestClient(app)
    assert c.post("/api/sim/reset-warm", headers={"origin": "https://evil.example"}).status_code == 403
    assert c.post("/api/sim/reset-warm", headers={"origin": "null"}).status_code == 403
    assert c.post("/api/sim/reset-warm", headers={"sec-fetch-site": "cross-site"}).status_code == 403
    assert c.post("/api/sim/reset-warm", headers={"origin": "http://localhost:8765"}).status_code == 200
    assert c.post("/api/sim/reset-warm").status_code == 200  # tools without a browser send no origin


def test_host_names() -> None:
    assert _host_of("LOCALHOST:8765") == "localhost" and _host_of("[::1]:80") == "::1" and _host_of("::1") == "::1"


def test_cross_port_same_site_and_large_body_are_blocked() -> None:
    c = TestClient(app)
    assert c.post("/api/sim/reset-warm", headers={"host": "127.0.0.1:8765", "origin": "http://127.0.0.1:9999"}).status_code == 403
    assert c.post("/api/sim/reset-warm", headers={"sec-fetch-site": "same-site"}).status_code == 403
    assert c.post("/api/sim/reset-warm", headers={"content-length": str(11 * 1024 * 1024)}).status_code == 413


def test_cors_preflight_allows_patch_for_web_origin() -> None:
    c = TestClient(app)
    r = c.options("/api/saves/abc", headers={"origin": "https://mopigcraft.github.io"})
    assert r.status_code == 204
    assert "PATCH" in r.headers["access-control-allow-methods"]


def test_sim_start_strips_cells_dir(monkeypatch) -> None:
    from bp_studio import server

    seen = {}

    def fake_start(req):
        seen["cells_dir"] = req.cells_dir
        return "sim-test"

    monkeypatch.setattr(server.SESSION_MANAGER, "start_simulation", fake_start)
    c = TestClient(app)
    r = c.post("/api/sim/start", json={"config": {"target_recipe": "iron-gear-wheel", "target_items_per_sec": 1}, "cells_dir": "C:/evil/dir"})
    assert r.status_code == 200
    assert seen["cells_dir"] is None
