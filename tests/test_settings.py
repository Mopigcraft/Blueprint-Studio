"""The settings of the page are kept in one file."""

from __future__ import annotations

import json
import re

from starlette.testclient import TestClient

from bp_studio import settings
from bp_studio.server import app


def _page() -> dict:  # type: ignore[type-arg]
    found = re.search(r'<script type="application/json" id="prefs">(.*?)</script>', TestClient(app).get("/").text, re.S)
    assert found
    return json.loads(found[1])  # type: ignore[no-any-return]


def test_settings_come_back_with_the_page() -> None:
    assert _page() == {"file": str(settings.path()), "values": {}}
    kept = {"lang": "pl", "gear_sets": {"</script><b>moje żółte": ["a"]}, "rate": 2.5}
    assert TestClient(app).put("/api/settings", json=kept).status_code == 200
    assert _page()["values"] == kept
    assert "moje żółte" in settings.path().read_text(encoding="utf-8")  # readable and one setting per line
    assert TestClient(app).get("/").text.count("</script><b>") == 0


def test_a_broken_file_is_put_aside() -> None:
    settings.store({"lang": "en"})
    settings.path().write_text("{ half a file", encoding="utf-8")
    assert settings.load() == {}
    assert settings.path().with_suffix(".unreadable.json").read_text(encoding="utf-8") == "{ half a file"


def test_only_a_set_of_settings_of_sane_size_is_kept() -> None:
    page = TestClient(app)
    assert page.put("/api/settings", json=[1, 2]).status_code == 422
    assert page.put("/api/settings", json={"x": "y" * settings.MAX_BYTES}).status_code == 413
    assert not settings.path().exists()


def test_the_page_knows_which_products_are_fluids() -> None:
    recipes = {r["name"]: r for r in TestClient(app).get("/api/catalog").json()["recipes"]}
    assert recipes["sulfuric-acid"]["fluid"] and not recipes["solid-fuel-from-light-oil"]["fluid"] and not recipes["iron-gear-wheel"]["fluid"]


def test_equipment_from_a_saved_game_counts_only_on_researched_bonuses() -> None:
    from bp_studio.game_save import equipment

    on = ["fast-inserter", "bulk-inserter", "stack-inserter", "transport-belt", "fast-transport-belt", "express-transport-belt", "productivity-module", "speed-module",
          "productivity-module-2", "speed-module-2", "assembling-machine-2", "electric-furnace", "chemical-plant", "medium-electric-pole", "iron-gear-wheel"]  # fmt: skip
    early = equipment({"recipes": on, "hand": 1, "bulk": 2, "belt": 0})
    assert (early["gear"]["selInserter"], early["gear"]["selBelt"], early["held_back"]) == ("bulk-inserter", "fast-transport-belt", "stack-inserter")
    assert early["gear"]["selModulePreset"] == "nauvis_tier1"  # level 2 comes with beacons
    assert "iron-gear-wheel" in early["recipes"]
    late = equipment({"recipes": [*on, "beacon", "foundry"], "hand": 3, "bulk": 11, "belt": 3})
    assert (late["gear"]["selInserter"], late["gear"]["selBelt"], late["held_back"]) == ("stack-inserter", "express-transport-belt", None)
    assert (late["gear"]["selModulePreset"], late["gear"]["selMachMetal"]) == ("midgame_tier2", "foundry")
    assert early["gear"]["selFurnace"] == "electric-furnace"
    assert equipment({"recipes": ["steel-furnace"], "hand": 0, "bulk": 0, "belt": 0})["gear"]["selFurnace"] == "steel-furnace"
    assert equipment({"recipes": [], "hand": 0, "bulk": 0, "belt": 0})["gear"]["selFurnace"] == "stone-furnace"
    assert equipment({"recipes": [], "hand": 0, "bulk": 0, "belt": 0})["gear"]["selInserter"] == "inserter"


def test_only_a_listed_save_is_read(monkeypatch, tmp_path) -> None:  # type: ignore[no-untyped-def]
    from bp_studio import game_save

    (tmp_path / "saves").mkdir()
    (tmp_path / "saves" / "moja baza.zip").write_bytes(b"x")
    monkeypatch.setenv("FACTORIO_USER_DIR", str(tmp_path))
    monkeypatch.setattr(game_save, "find_factorio_exe", lambda: tmp_path / "factorio.exe")
    page = TestClient(app)
    assert [g["name"] for g in page.get("/api/game-saves").json()] == ["moja baza"]
    answer = page.post("/api/game-saves", json={"name": "../../x"})
    assert answer.status_code == 409 and answer.json()["detail"]["code"] == "gs_gone"
