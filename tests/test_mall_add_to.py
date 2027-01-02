"""New blocks beside a mall that stands already (`Standing`), and the order for it in the tools for agents."""
from __future__ import annotations

import json
import threading

import pytest

from bp_studio import mall_blocks
from bp_studio.mall import MallRequest, build, standing, verify
from bp_studio.mcp_tools import ToolError, Studio
from bp_studio.oracle import oracle_available
from bp_studio.rivals import decode, encode

OLD = ["transport-belt", "underground-belt", "splitter", "inserter", "assembling-machine-1", "iron-chest"]


def _req(names: list[str], **kw) -> MallRequest:
    return MallRequest(products=[{"recipe": n} for n in names], search_sec=kw.pop("search_sec", 0), **kw)


def _added(old: dict, names: list[str], **kw) -> dict:
    return build(_req(names, add_to=standing(old), **kw))


def _together(old: dict, new: dict) -> dict:
    """Both as the game would hold them: the new blocks against the east edge of the mall."""
    a, b = (json.loads(json.dumps(decode(x["whole"])["blueprint"])) for x in (old, new))
    dx, dy = old["width"], -new["up"]
    shift = max(e["entity_number"] for e in a["entities"])
    for e in b["entities"]:
        e["position"] = {"x": e["position"]["x"] + dx, "y": e["position"]["y"] + dy}
        e["entity_number"] += shift
        a["entities"].append(e)
    for w in b.get("wires", []):
        a.setdefault("wires", []).append([w[0] + shift, w[1], w[2] + shift, w[3]])
    def pole(x: float, y: float) -> int:
        return next(e["entity_number"] for e in a["entities"] if "pole" in e["name"] and (e["position"]["x"], e["position"]["y"]) == (x + 0.5, y + 0.5))

    (ax, ay), (bx, by) = new["wire"]
    a["wires"].append([pole(ax + dx, ay + dy), 5, pole(bx + dx, by + dy), 5])
    return a


def test_the_same_belts_go_on_at_the_same_height() -> None:
    old = build(_req(OLD))
    new = _added(old, ["pipe", "stone-furnace", "iron-gear-wheel"], sources={"stone": "chest"})
    east = {(e["y"] + new["up"]) for e in old["entities"] if e["x"] == old["width"] - 0.5 and "transport-belt" in e["name"]}
    west = {e["y"] for e in new["entities"] if e["x"] == 0.5 and e["direction"] == 4 and ("belt" in e["name"])}
    assert east and east <= west
    assert not any(m["head"] for m in new["machines"] if m["item"] not in {"iron-gear-wheel"})


def test_a_new_plate_gets_a_lane_nobody_used() -> None:
    old = build(_req(OLD))
    new = _added(old, ["steel-chest", "medium-electric-pole"])
    assert [n["item"] for n in new["new_lanes"]].count("steel-plate") == 1
    assert "steel-plate" not in new["chest_items"]
    before = {(b["belt"], k): i for b in old["bus"] for k, i in enumerate(b["lanes"]) if i}
    after = {(b["belt"], k): i for b in new["bus"] for k, i in enumerate(b["lanes"]) if i}
    assert before.items() <= after.items()  # nothing that stands changes its lane


def test_columns_that_touch_keep_every_chest_and_inserter() -> None:
    """The layout of 4.14.5 left 3 tiles between columns even where nobody took anything from there."""
    req = _req(OLD + ["pipe", "small-electric-pole", "long-handed-inserter"], search_sec=2)
    lay = mall_blocks.lay_out(req)
    tiles: dict[tuple[float, float], int] = {}
    for e in lay["entities"]:
        tiles[(e.x, e.y)] = tiles.get((e.x, e.y), 0) + 1
    assert max(tiles.values()) == 1
    xs = sorted({m["x"] for m in lay["machines"]})
    assert 3 in {b - a for a, b in zip(xs, xs[1:])}


def test_the_order_by_job_id_also_after_the_server_is_gone(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("BP_STUDIO_FINISHED", str(tmp_path / "runs" / "one" / "finished"))

    def order(tools: Studio, **args) -> dict:
        job = tools.design_mall({"search_sec": 0, **args}, threading.Event())["job_id"]
        return tools.design_status({"job_id": job, "wait_sec": 60}, threading.Event())

    first = Studio()
    old = order(first, products=OLD, machine="assembling-machine-1")
    assert old["state"] == "done"
    monkeypatch.setenv("BP_STUDIO_FINISHED", str(tmp_path / "runs" / "two" / "finished"))
    for tools in (first, Studio()):
        new = order(tools, products=["steel-chest"], add_to=old["job_id"])
        assert new["best"]["place"]["x_from_west_edge_of_the_mall"] == old["best"]["width"]
        assert "inputs" not in new["best"] and new["best"]["new_inputs"][0]["item"] == "steel-plate"
        assert new["best"]["power"]["pole_of_the_mall"]["x"] < old["best"]["width"]
        assert "assembling-machine-1" in new["best"]["materials"]
    with pytest.raises(ToolError, match="not known any more"):
        order(Studio(), products=["pipe"], add_to="mall_nothing")


@pytest.mark.skipif(not oracle_available(), reason="Factorio is not installed")
def test_old_and_new_blocks_fill_every_chest_in_the_game() -> None:
    old = build(_req(OLD))
    new = _added(old, ["pipe", "medium-electric-pole", "steel-chest"], sources={"iron-stick": "chest"})
    both = _together(old, new)
    dx, dy = old["width"], -new["up"]
    up = max(0, new["up"])
    fed = {f"{k.split(',')[0]},{int(k.split(',')[1]) + up}": v for k, v in old["entries"].items()}
    quiet = {f"{k.split(',')[0]},{int(k.split(',')[1]) + up}": v for k, v in old["quiet"].items()}
    for n in new["new_lanes"]:
        key = f"{0 if n['belt_stands'] else dx},{n['row'] + dy + up}"
        lanes = list(fed.get(key, ["", ""]))
        lanes[n["lane"] == "south"] = n["item"]
        fed[key] = lanes
    moved = [{**m, "x": m["x"] + dx, "y": m["y"] + dy + up, "chest": [m["chest"][0] + dx, m["chest"][1] + dy + up] if m["chest"] else None} for m in new["machines"]]
    stood = [{**m, "y": m["y"] + up, "chest": [m["chest"][0], m["chest"][1] + up] if m["chest"] else None} for m in old["machines"]]
    res = verify({**old, "whole": encode({"blueprint": both}), "width": dx + new["width"], "height": max(old["height"], new["height"]) + up,
                  "entries": fed, "quiet": quiet, "segments": [{"machines": stood + moved}], "test_minutes": 60})
    assert res["ok"] and res["all_full_min"] is not None, [m for m in res["machines"] if m["full_min"] is None and not m["head"]]
