"""The Ranking tab: one way in, no adding of blueprints from the page."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from bp_studio.server import app

STATIC = Path(__file__).resolve().parents[1] / "src" / "bp_studio" / "static"


def test_ranking_has_one_button_and_one_window() -> None:
    page = (STATIC / "index.html").read_text(encoding="utf-8")
    assert page.count('onclick="openRanking()"') == 1  # the merge of 4.7.1 had put it there twice
    assert page.count('id="dlgRanking"') == 1
    assert "rkAdd" not in page and 'id="rkPicks"' in page


def test_blueprints_are_no_longer_added_from_the_page() -> None:
    client = TestClient(app)
    assert client.post("/api/ranking/check", json={"blueprint": "0" * 20}).status_code in (404, 405)
    assert client.post("/api/ranking/keep", json={"entry": {}}).status_code in (404, 405)
    script = (STATIC / "ranking.js").read_text(encoding="utf-8")
    assert "/api/ranking/check" not in script and "rkMeasure" not in script
