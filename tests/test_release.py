"""1.0.0: what the public release relies on: the check of the player's game, the page for GitHub Pages and the helper's
access from that page only."""

import json
from pathlib import Path
import sys

from fastapi.testclient import TestClient
import pytest

ROOT = Path(__file__).resolve().parents[1]


def _game(tmp: Path, version: str, space_age: bool) -> Path:
    exe = tmp / "Factorio" / "bin" / "x64" / "factorio.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")
    data = tmp / "Factorio" / "data"
    (data / "base").mkdir(parents=True)
    (data / "base" / "info.json").write_text(json.dumps({"version": version}), encoding="utf-8")
    if space_age:
        (data / "space-age").mkdir()
        (data / "space-age" / "info.json").write_text("{}", encoding="utf-8")
    return exe


@pytest.mark.parametrize(("version", "space_age", "problem"), [("2.1.25", True, None), ("2.2.0", True, "version"), ("2.1.25", False, "no_space_age")])
def test_the_page_is_told_what_game_the_player_has(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, version: str, space_age: bool, problem: str | None) -> None:
    from bp_studio.oracle import game_check

    monkeypatch.setenv("FACTORIO_EXE", str(_game(tmp_path, version, space_age)))
    got = game_check()
    assert got["found"] and got["version"] == version and got["problem"] == problem


def test_the_page_for_github_pages_loads_its_scripts_after_the_helper(tmp_path: Path) -> None:
    sys.path.insert(0, str(ROOT / "tools"))
    from build_site import build

    out = build(tmp_path / "site", "http://127.0.0.1:8765")
    page = (out / "index.html").read_text(encoding="utf-8")
    assert 'window.BP_HELPER = "http://127.0.0.1:8765"' in page and "BP_SCRIPTS" in page
    assert '<script src="/static/' not in page and 'href="/static/' not in page  # relative: GitHub Pages serves it under /Blueprint-Studio/
    scripts = json.loads(page.split("window.BP_SCRIPTS = ", 1)[1].split(";</script>", 1)[0])
    assert all((out / s.split("?")[0]).is_file() for s in scripts)
    assert (out / ".nojekyll").is_file() and not list(out.rglob("*.png"))  # no game files in the site


def test_only_the_page_on_github_pages_may_use_the_helper() -> None:
    from bp_studio.server import WEB_ORIGINS, app

    client = TestClient(app)
    site = next(iter(WEB_ORIGINS))
    ask = client.options("/api/settings", headers={"Origin": site, "Access-Control-Request-Method": "PUT"})
    assert ask.status_code == 204 and ask.headers["access-control-allow-private-network"] == "true"
    assert client.get("/api/boot", headers={"Origin": site}).headers.get("access-control-allow-origin") == site
    assert "access-control-allow-origin" not in client.get("/api/boot", headers={"Origin": "https://example.com"}).headers
    other = client.put("/api/settings", json={}, headers={"Origin": "https://example.com", "Sec-Fetch-Site": "cross-site"})
    assert other.status_code == 403
