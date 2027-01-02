"""Balancers: the arithmetic of splitters, the networks, the tiles and the file of layouts (docs/balancery.md)."""

import numpy as np
import pytest

from bp_studio.balancers import check, store
from bp_studio.balancers.net import Net, candidates, flows, judge, unlimited
from bp_studio.balancers.place import place
from bp_studio.balancers.tiles import TIERS, Layout
from bp_studio.simulator import SIM_BIN


def test_a_splitter_shares_evenly_and_one_side_takes_over_from_the_other() -> None:
    one = Net(2, 2, ((0, 1, 2, 3),), (0, 1), (2, 3), 4)
    given, got = flows(one, np.array([[1.0, 0.0], [1.0, 1.0], [1.0, 0.2]]), np.array([[1.0, 1.0], [1.0, 0.0], [0.3, 1.0]]))
    assert got == pytest.approx(np.array([[0.5, 0.5], [1.0, 0.0], [0.3, 0.9]]))
    assert given == pytest.approx(np.array([[1.0, 0.0], [0.5, 0.5], [1.0, 0.2]]))


@pytest.mark.parametrize("n,m,splitters", [(2, 2, 1), (1, 4, 3), (3, 3, 4), (4, 4, 4), (6, 6, 11), (8, 8, 12), (3, 4, 8)])
def test_networks_are_balanced(n: int, m: int, splitters: int) -> None:
    net = candidates(n, m)[0]
    verdict = judge(net)
    assert verdict.balanced and len(net.splitters) == splitters
    back = judge(net.reversed())  # the same the other way round serves m-n
    assert (back.out_equal, back.in_equal, back.full, back.unlimited) == (verdict.in_equal, verdict.out_equal, verdict.full, verdict.unlimited)


def test_unlimited_takes_more_splitters() -> None:
    plain, net = candidates(4, 4)[0], unlimited(4, 4)
    assert not judge(plain).unlimited and judge(net).unlimited and len(net.splitters) == 6


# 1-2 as it is written down: a splitter and nothing else
SINGLE = Layout(("P", "p"), (0,), (0, 1))


def test_reading_tiles_back() -> None:
    assert judge(SINGLE.network()).balanced
    with pytest.raises(ValueError, match="ends"):
        Layout((">.>",), (0,), (0,)).network()
    with pytest.raises(ValueError, match="nothing runs on"):
        Layout((">>>", ".>."), (0,), (0,)).network()


def test_tunnels_running_against_each_other_may_not_overlap() -> None:
    """The game joins two ends that look at each other and turns one round (measured)."""
    assert Layout(("a.A",), (0,), (0,)).tunnels() == [(0, 0, 0, 1)]
    with pytest.raises(ValueError, match="another tunnel"):
        Layout(("acAC",), (0,), (0,)).tunnels()


def test_the_solver_places_a_network_with_a_loop() -> None:
    layout = place(candidates(3, 3)[0], 5, 9, 4, seconds=60)
    assert layout is not None
    for one in (layout, layout.mirrored()):
        net = one.network()
        assert judge(net).balanced and len(net.splitters) == 4 and one.gap <= 4


def test_every_layout_in_the_file_is_what_it_says() -> None:
    data = store.load()
    assert data["layouts"], "the file of balancers is empty"
    for record in data["layouts"]:
        layout = store.layout_of(record)
        net = layout.network()
        name = f"{record['n']}-{record['m']} {layout.width}x{layout.length}"
        assert (net.n, net.m, layout.gap, len(net.splitters)) == (record["n"], record["m"], record["gap"], record["splitters"]), name
        assert judge(net, everything=False).balanced, name
        assert judge(layout.mirrored().network(), everything=False).balanced, name


def test_picking_from_the_file() -> None:
    layout = store.find(4, 2)
    assert layout is not None and (len(layout.ins), len(layout.outs)) == (4, 2)
    for tier in TIERS:
        assert store.find(3, 3, tier) is not None
    narrow, short = store.find(4, 4, goal="narrow"), store.find(4, 4, goal="short")
    assert narrow.width <= short.width and short.length <= narrow.length
    assert store.find(3, 3, width=2) is None


@pytest.mark.skipif(not SIM_BIN.is_file(), reason="the simulator is not built")
@pytest.mark.parametrize("n,m", [(1, 2), (3, 3), (4, 4)])
def test_the_simulator_agrees(n: int, m: int) -> None:
    assert check.disagreements(store.find(n, m)) == []


def test_a_job_out_of_time_is_not_counted_as_done(tmp_path) -> None:
    from bp_studio.balancers.farm import FIRST, LATER, Plan

    data = store.load(tmp_path / "base.json")
    plan = Plan(data, 3)
    name, limit = plan.next()
    assert limit == FIRST
    plan.ended(name, "late", limit, FIRST)
    assert data["done"] == [] and data["seconds"][name] == FIRST and list(plan.late) == [name]
    again = Plan(data, 3)  # the next run does not give it the short turn once more
    assert name not in again.first and list(again.late) == [name]
    while again.first:
        again.next()
    assert again.next() == (name, LATER)


def test_the_builder_counts_several_pairs_at_once(tmp_path) -> None:
    from bp_studio.balancers import farm

    path = tmp_path / "base.json"
    farm.run(path, most=2, workers=2, hours=0.02)
    data = store.load(path)
    assert {(x["n"], x["m"]) for x in data["layouts"]} == {(1, 2), (2, 2)}
    assert data["running"] == [] and {"first 1-2", "first 2-2"} <= set(data["seconds"])


def test_the_page_offers_only_what_the_game_has_seen_and_its_blueprint_is_the_layout() -> None:
    from draftsman.blueprintable import get_blueprintable_from_string
    from fastapi.testclient import TestClient

    from bp_studio.server import app

    client = TestClient(app)
    offered = client.get("/api/balancers/options").json()["pairs"]
    ours = {(f"{x['n']}-{x['m']}") for x in store.load()["layouts"] if x.get("game")} | {
        f"{x['m']}-{x['n']}" for x in store.load()["layouts"] if x.get("game_back")}
    assert ours <= set(offered)
    for pair in sorted(ours)[::9]:
        n, m = map(int, pair.split("-"))
        found = client.get(f"/api/balancers/size?n={n}&m={m}").json()
        assert len(found) == offered[pair]
        got = client.post("/api/balancers/build", json={"n": n, "m": m, "id": found[-1]["id"], "tier": "turbo-transport-belt"}).json()
        entities = get_blueprintable_from_string(got["blueprint"]).entities
        assert len(entities) == len(got["view"]["entities"]) and (got["n"], got["m"], got["id"]) == (n, m, found[-1]["id"])
        assert client.get(f"/api/balancers/book?n={n}&m={m}").text.startswith("0e")
    assert client.post("/api/balancers/build", json={"n": 999, "m": 1}).status_code == 400
    assert client.get("/api/balancers/size?n=999&m=1").status_code == client.get("/api/balancers/book?n=999&m=1").status_code == 404


def test_every_layout_of_the_file_is_balanced_with_everything_open() -> None:
    for record in store.load()["layouts"]:
        verdict = judge(store.layout_of(record).network())
        assert verdict.balanced, (record["n"], record["m"], record["rows"])


@pytest.mark.parametrize("lang", ["en", "pl"])
def test_the_tab_has_its_words(lang: str) -> None:
    import re
    from pathlib import Path

    static = Path(__file__).parents[1] / "src" / "bp_studio" / "static"
    words = (static / "lang" / f"{lang}.js").read_text(encoding="utf-8")
    page = (static / "balancers.js").read_text(encoding="utf-8") + (static / "index.html").read_text(encoding="utf-8")
    used = set(re.findall(r'"((?:bl_|why_bl_|md_balancers)\w*)"', page))
    assert not [k for k in sorted(used) if not re.search(rf"^\s*{k}:", words, re.M)]
