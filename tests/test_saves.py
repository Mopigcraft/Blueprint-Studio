"""Saved blueprints outlive the app, can be edited by hand and come back from the trash."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient
import pytest
from test_modules import _module

from bp_studio import __version__, saves
from bp_studio.models import MoreProduct, ProductResult
from bp_studio.server import app
from bp_studio.sessions import ContinuousSimJob, SimRequest, StudioSessionManager

client = TestClient(app)


def _saved(auto: bool = False) -> dict:  # type: ignore[type-arg]
    cfg, module = _module()
    return saves.save(module, SimRequest(config=cfg).model_dump(mode="json"), ["first line"], auto=auto)


def test_a_save_holds_the_layout_its_settings_and_the_version(own_saves: Path) -> None:
    cfg, module = _module()  # made once: its threads do not always find the same layout
    made = saves.save(module, SimRequest(config=cfg).model_dump(mode="json"), ["first line"])
    assert made["version"] == __version__ and made["log"] == ["first line"]
    got = client.get(f"/api/saves/{made['id']}").json()
    assert got["layout"]["area"] == module.area and len(got["layout"]["entities"]) == len(module.entities)
    assert got["layout"]["blueprint_string"].startswith("0")
    assert got["save"]["settings"]["config"]["target_recipe"] == cfg.target_recipe
    assert "layout" not in client.get("/api/saves").json()["saves"][0]
    assert [p.name for p in own_saves.glob("*.json")] == [f"{made['id']}.json"]


def test_the_same_layout_is_saved_once() -> None:
    cfg, module = _module()  # made once: its threads do not always find the same layout
    first, second = (saves.save(module, SimRequest(config=cfg).model_dump(mode="json"), []) for _ in range(2))
    assert not first["existed"] and second["existed"] and second["id"] == first["id"]


def test_edit_in_the_app_and_by_hand(own_saves: Path) -> None:
    made = _saved()
    client.patch(f"/api/saves/{made['id']}", json={"name": "Moja bateria", "tags": ["nauka"], "star": True})
    file = own_saves / f"{made['id']}.json"
    text = file.read_text(encoding="utf-8")
    assert '  "name": "Moja bateria",' in text.splitlines()
    file.write_text(text.replace("Moja bateria", "Ręcznie"), encoding="utf-8")
    (listed,) = client.get("/api/saves").json()["saves"]
    assert listed["name"] == "Ręcznie" and listed["tags"] == ["nauka"] and listed["star"]
    assert client.patch(f"/api/saves/{made['id']}", json={"name": ""}).status_code == 422


def test_a_deleted_save_can_come_back() -> None:
    made = _saved()
    assert client.delete(f"/api/saves/{made['id']}").status_code == 200
    assert client.get("/api/saves").json()["saves"] == []
    assert [s["id"] for s in client.get("/api/saves?trash=true").json()["saves"]] == [made["id"]]
    assert client.post(f"/api/saves/{made['id']}/restore").status_code == 200
    assert [s["id"] for s in client.get("/api/saves").json()["saves"]] == [made["id"]]


def test_other_files_do_no_harm(own_saves: Path) -> None:
    made = _saved()
    (own_saves / "broken.json").write_text("{", encoding="utf-8")
    (own_saves / "other.json").write_text(json.dumps({"layout": {}}), encoding="utf-8")
    (own_saves.parent / "secret.json").write_text("{}", encoding="utf-8")
    assert [s["id"] for s in client.get("/api/saves").json()["saves"]] == [made["id"]]
    for bad in ("..%2Fsecret", "..", "nothing"):
        assert client.get(f"/api/saves/{bad}").status_code in (404, 405)
    with pytest.raises(KeyError):
        saves.load("../secret")


@pytest.mark.parametrize(("real", "kept"), [(0.4, 1), (0.1, 0), (None, 0)])
def test_only_confirmed_results_are_saved_by_themselves(real: float | None, kept: int) -> None:
    cfg, module = _module()
    sim = ContinuousSimJob("t", SimRequest(config=cfg))
    sim.variants = [module.model_copy(update={"real_items_per_sec": real})]
    StudioSessionManager._save_result(sim)
    assert len(saves.all_saves()) == kept


def test_tags_are_made_for_every_save(own_saves: Path) -> None:
    made = _saved()
    tags = made["auto_tags"]
    assert tags["way"] == "single" and tags["size"] == "small" and tags["belt"] == "turbo-transport-belt" and tags["kind"]
    data = json.loads((own_saves / f"{made['id']}.json").read_text(encoding="utf-8"))
    assert "auto_tags" not in data  # so a better rule reaches older files, too
    data["layout"]["variant_id"], data["area"], data["copies"] = "Long rows 6090", 6090, 1
    assert saves.auto_tags(data)["way"] == "rows" and saves.auto_tags(data)["size"] == "big"
    del data["settings"]
    assert "belt" not in saves.auto_tags(data)


def test_a_line_with_several_products_keeps_each_of_them() -> None:
    cfg, module = _module()
    two = cfg.model_copy(update={"more_products": [MoreProduct(recipe="iron-gear-wheel", items_per_sec=2.0)]})
    made = module.model_copy(update={"products": [
        ProductResult(recipe=cfg.target_recipe, item=cfg.target_recipe, planned=cfg.target_items_per_sec),
        ProductResult(recipe="iron-gear-wheel", item="iron-gear-wheel", planned=2.0, simulated=1.5)]})
    kept = saves.save(made, SimRequest(config=two).model_dump(mode="json"), [])
    got = client.get(f"/api/saves/{kept['id']}").json()
    assert got["save"]["settings"]["config"]["more_products"] == [{"recipe": "iron-gear-wheel", "items_per_sec": 2.0}]
    assert [p["recipe"] for p in got["layout"]["products"]] == [cfg.target_recipe, "iron-gear-wheel"]
    (listed,) = client.get("/api/saves").json()["saves"]
    assert [p["planned"] for p in listed["products"]] == [cfg.target_items_per_sec, 2.0]  # the list shows both without opening
