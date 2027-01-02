"""«Add to the mall» on the page: what the server tells the page, and what it refuses."""
from __future__ import annotations

from fastapi.testclient import TestClient
import pytest

from bp_studio import server
from bp_studio.mall import MallRequest, NoAdding, build, standing

client = TestClient(server.app, base_url="http://127.0.0.1")
OLD = ["transport-belt", "underground-belt", "splitter", "inserter", "assembling-machine-1", "iron-chest"]


def _payload(names: list[str], **kw) -> dict:
    return {"products": [{"recipe": n} for n in names], "search_sec": 0, **kw}


def _build(names: list[str], **kw) -> dict:
    r = client.post("/api/mall/build", json=_payload(names, **kw))
    assert r.status_code == 200, r.text
    return r.json()


def test_a_mall_of_blocks_says_what_can_be_added_to_it() -> None:
    built = _build(OLD)
    assert built["stands"] == standing(built).model_dump(mode="json")
    assert "no_add" not in built


@pytest.mark.parametrize("layout", ["strip", "wagon"])
def test_other_layouts_have_nothing_to_add_to(layout: str) -> None:
    assert "stands" not in _build(OLD, layout=layout)


def test_why_nothing_can_be_added_to_a_mall_with_stations() -> None:
    built = _build(OLD + ["concrete"])
    assert "stands" not in built and built["no_add"] == "why_add_station"


def test_one_can_be_added_twice_and_the_belts_are_kept() -> None:
    first = _build(OLD)
    second = _build(["pipe", "medium-electric-pole", "steel-chest"], add_to=first["stands"])
    assert second["up"] >= 0 and second["wire"] and second["new_lanes"]
    third = _build(["stone-furnace", "fast-inserter"], add_to=second["stands"])
    assert third["wire"] and set(third["stands"]["lanes"]) >= set(second["stands"]["lanes"])


def test_the_table_says_what_the_standing_mall_brings() -> None:
    first = _build(OLD)
    rows = client.post("/api/mall/table", json=_payload(["pipe", "steel-chest"], add_to=first["stands"])).json()["rows"]
    by_item = {r["item"]: r for r in rows}
    assert by_item["iron-plate"]["stands"] and by_item["iron-plate"]["source"] == "belt"
    assert not by_item["steel-plate"].get("stands") and by_item["steel-plate"]["source"] == "belt"
    assert all(not r["can_make"] for r in rows)  # the machines that make parts stand in the old mall only


@pytest.mark.parametrize("extra", [{"layout": "strip"}, {"products": [{"recipe": "concrete"}]}])
def test_adding_refuses_what_cannot_stand_there(extra: dict) -> None:
    first = _build(OLD)
    r = client.post("/api/mall/build", json=_payload(["pipe"], add_to=first["stands"]) | extra)
    assert r.status_code == 400, r.text


def test_the_game_test_of_added_blocks_alone_is_refused() -> None:
    first = _build(OLD)
    r = client.post("/api/mall/verify", json=_payload(["pipe"], add_to=first["stands"]))
    assert r.json() == {"ok": False, "error": "add_to", "machines": []}


def test_the_error_of_the_page_job_carries_a_code(monkeypatch) -> None:
    from bp_studio import mall_blocks

    first = build(MallRequest(**_payload(OLD)))

    def nothing_fits(*_a, **_k):
        raise mall_blocks.NoLayout("no")

    monkeypatch.setattr(mall_blocks, "lay_out", nothing_fits)
    with pytest.raises(NoAdding) as err:
        build(MallRequest(**_payload(["pipe"], add_to=standing(first))))
    assert err.value.code == "why_add_fit"
