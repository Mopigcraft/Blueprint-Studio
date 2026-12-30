"""Wagon mall (1.6): stationary cargo wagons on short rails as shared 40-slot filtered chests."""

from __future__ import annotations

import math

import pytest

from bp_studio.catalog import MACHINES, POLES
from bp_studio.mall import PRESETS, MallProduct, MallRequest, build, problems, table, verify
from bp_studio.mall_wagon import WAGON_SLOTS, lay_out, plan_wagons
from bp_studio.oracle import oracle_available
from bp_studio.rivals import blueprints, decode


def _req(names: list[str], **kw) -> MallRequest:
    kw.setdefault("layout", "wagon")
    return MallRequest(products=[MallProduct(recipe=r, slots=1) for r in dict.fromkeys(names)], **kw)


def _no_robots_sources(names: list[str]) -> dict[str, str]:
    auto: dict[str, str] = {}
    for _ in range(3):
        rows = table(_req(names, sources=auto))
        more = False
        for r in rows:
            if r["source"] == "chest" and r["item"] not in auto:
                auto[r["item"]] = "made" if (r["can_make"] and r["why"] == "cheap_once") else "belt"
                more = True
        if not more:
            break
    return auto


def _tiles(e: dict) -> list[tuple[int, int]]:
    name = e["name"]
    x, y = e["position"]["x"], e["position"]["y"]
    if name in MACHINES:
        x0, y0 = int(math.floor(x - 1.5 + 1e-6)), int(math.floor(y - 1.5 + 1e-6))
        return [(x0 + i, y0 + j) for i in range(3) for j in range(3)]
    if name == "straight-rail":
        x0, y0 = int(math.floor(x - 1.0 + 1e-6)), int(math.floor(y - 1.0 + 1e-6))
        return [(x0 + i, y0 + j) for i in range(2) for j in range(2)]
    if name == "cargo-wagon":
        w, h = (6, 2) if e.get("orientation") == 0.25 else (2, 6)
        x0, y0 = int(math.floor(x - w / 2 + 1e-6)), int(math.floor(y - h / 2 + 1e-6))
        return [(x0 + i, y0 + j) for i in range(w) for j in range(h)]
    return [(int(math.floor(x)), int(math.floor(y)))]


def test_wagon_slot_count_matches_factorio_data() -> None:
    assert WAGON_SLOTS == 40


@pytest.mark.parametrize(
    "names",
    [
        PRESETS["belts"][:6] + PRESETS["inserters"],
        ["assembling-machine-1", "assembling-machine-2", "assembling-machine-3"],
        PRESETS["trains"],
        PRESETS["early"],
        list(dict.fromkeys(PRESETS["early"][:12] + PRESETS["belts"][:3] + PRESETS["trains"][:4])),
    ],
)
def test_wagon_layouts_have_valid_rails_filters_and_no_overlaps(names: list[str]) -> None:
    out = build(_req(names))
    assert out["ok"] and out["layout"] == "wagon"
    assert len(out["wagons"]) == len(out["segments"]) >= 1

    # Check both the whole blueprint and every standalone wagon page in the book
    book = decode(out["book"])
    pages = [bp for _path, bp in blueprints(book)]
    assert len(pages) == 1 + len(out["wagons"])

    for bp in pages:
        ents = bp["entities"]
        # 1. Zero non-rail overlaps (cargo-wagon stands on straight-rail only)
        taken: dict[tuple[int, int], str] = {}
        for e in ents:
            for t in _tiles(e):
                prev = taken.get(t)
                if prev is not None:
                    assert {e["name"], prev} == {"cargo-wagon", "straight-rail"}, (e["name"], prev, t)
                taken[t] = e["name"]

        # 2. All straight-rails appear BEFORE cargo-wagons AND sit on odd (x, y) 2x2 rail-grid coordinates
        last_rail = -1
        first_wagon = len(ents)
        for idx, e in enumerate(ents):
            if e["name"] == "straight-rail":
                last_rail = max(last_rail, idx)
                assert int(round(e["position"]["x"])) % 2 == 1, e
                assert int(round(e["position"]["y"])) % 2 == 1, e
            elif e["name"] == "cargo-wagon":
                first_wagon = min(first_wagon, idx)
                inv = e["inventory"]
                filters = inv["filters"]
                assert 1 <= inv["bar"] == len(filters) <= WAGON_SLOTS
                assert [f["index"] for f in filters] == list(range(1, len(filters) + 1))
        assert 0 <= last_rail < first_wagon, (last_rail, first_wagon)

        # 3. Every long-handed loading inserter carries a single-item filter (no hand-lock on two-lane bus belts)
        loaders = [e for e in ents if e["name"] == "long-handed-inserter"]
        assert loaders
        for arm in loaders:
            assert arm.get("use_filters") is True
            assert len(arm.get("filters") or []) == 1


def test_finished_products_stay_out_of_wagon_unless_also_ingredients() -> None:
    """Pure finished products go only to their output chests; products that feed another machine in the same wagon
    (assembling-machine-1 -> 2 -> 3) also get filtered wagon slots."""
    out = build(_req(["assembling-machine-1", "assembling-machine-2", "assembling-machine-3"]))
    assert len(out["wagons"]) == 1
    wagon_items = {s["item"] for s in out["wagons"][0]["slots"]}
    assert {"iron-plate", "iron-gear-wheel", "assembling-machine-1", "assembling-machine-2"} <= wagon_items
    assert "assembling-machine-3" not in wagon_items


def test_hard_slot_limit_splits_wagons_and_refuses_impossible_single_product() -> None:
    """Hard slot limit: when an order exceeds max_slots, it splits across multiple wagons; when even a single
    product exceeds max_slots, a clear error is raised in the requested language."""
    # With a tight slot budget (max_slots=4), products using 7 distinct wagon items must split across wagons
    req = _req(
        ["transport-belt", "steel-chest", "stone-wall", "small-lamp"],
        sources={
            "iron-plate": "belt",
            "copper-plate": "belt",
            "steel-plate": "belt",
            "stone-brick": "belt",
            "electronic-circuit": "belt",
            "iron-gear-wheel": "made",
            "copper-cable": "made",
        },
        lang="pl",
    )
    planned = plan_wagons(req, max_slots=4)
    assert len(planned["specs"]) >= 2
    for sp in planned["specs"]:
        assert len(sp.wagon_items) <= 4
        assert sp.used_slots <= 4

    # Even a single product needing 3+ distinct wagon items (inserter: iron-plate, iron-gear-wheel, electronic-circuit)
    # cannot fit in a 2-slot wagon -> clear error
    single = _req(["inserter"], sources={"iron-plate": "belt", "electronic-circuit": "belt", "iron-gear-wheel": "made"}, lang="pl")
    with pytest.raises(ValueError, match="slotów"):
        lay_out(single, max_slots=2)

    single_en = single.model_copy(update={"lang": "en"})
    with pytest.raises(ValueError, match="slots"):
        lay_out(single_en, max_slots=2)


def test_heavy_consumers_get_more_slots_and_unused_slots_are_barred() -> None:
    out = build(_req(PRESETS["belts"][:6]))
    w = out["wagons"][0]
    by_item = {s["item"]: s["slots"] for s in w["slots"]}
    assert all(c >= 1 for c in by_item.values())
    assert by_item["iron-plate"] >= 2 and by_item["iron-gear-wheel"] >= 2
    assert w["distinct"] == len(w["slots"]) <= w["used_slots"] < WAGON_SLOTS


def test_shared_intermediates_and_tiers_stay_together() -> None:
    out = build(_req(PRESETS["belts"][:6] + PRESETS["inserters"]))
    assert len(out["wagons"]) == 2
    sets = [set(w["products"]) for w in out["wagons"]]
    assert set(PRESETS["belts"][:6]) in sets
    assert set(PRESETS["inserters"]) in sets


def test_fluids_are_refused_with_clear_message() -> None:
    assert problems(_req(["express-transport-belt"])) == {"express-transport-belt": "fluid"}
    with pytest.raises(ValueError, match="płynu"):
        build(_req(["express-transport-belt"], lang="pl"))
    with pytest.raises(ValueError, match="fluid"):
        build(_req(["express-transport-belt"], lang="en"))
    mixed = build(_req(["transport-belt", "express-transport-belt"]))
    assert mixed["ok"] and mixed["problems"] == {"express-transport-belt": "fluid"}
    assert [m["recipe"] for m in mixed["machines"] if not m["helper"]] == ["transport-belt"]


@pytest.mark.parametrize("pole", ["small-electric-pole", "medium-electric-pole"])
@pytest.mark.parametrize("no_robots", [False, True])
def test_poles_power_every_machine_and_inserter_in_one_network(pole: str, no_robots: bool) -> None:
    names = PRESETS["early"]
    src = _no_robots_sources(names) if no_robots else {}
    out = build(_req(names, pole=pole, sources=src))
    if no_robots:
        assert len(out["bus"]) >= 3  # exercises both south and north bus
    ents = out["entities"]
    poles = [(e["x"], e["y"]) for e in ents if e["name"] == pole]
    assert poles
    reach = POLES[pole].wire_reach
    supply = (POLES[pole].supply_area_size - 1) / 2
    # Connected graph check
    group, left = [poles[0]], set(poles[1:])
    k = 0
    while k < len(group):
        near = {q for q in left if math.dist(q, group[k]) <= reach + 1e-6}
        left -= near
        group += near
        k += 1
    assert not left, f"{len(left)} disconnected poles"
    # Every machine and inserter covered
    for e in ents:
        if e["name"] in MACHINES or "inserter" in e["name"]:
            half = 1.5 if e["name"] in MACHINES else 0.5
            assert any(abs(e["x"] - px) < supply + half and abs(e["y"] - py) < supply + half for px, py in poles), e


def test_api_and_preview_expose_wagon_slots_and_rail_roles() -> None:
    import time

    from fastapi.testclient import TestClient

    from bp_studio.server import app

    client = TestClient(app)
    body = {"products": [{"recipe": r, "slots": 1} for r in PRESETS["trains"]], "layout": "wagon", "lang": "pl"}
    res = client.post("/api/mall/build", json=body)
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["ok"] and data["layout"] == "wagon" and len(data["wagons"]) == 2
    roles = {e["role"] for e in data["view"]["entities"]}
    assert {"rail", "wagon", "primary", "inserter", "chest", "in_belt", "pole"} <= roles
    wagons_view = [e for e in data["view"]["entities"] if e["role"] == "wagon"]
    assert len(wagons_view) == 2
    for wv in wagons_view:
        assert wv["width"] == 2 and wv["height"] == 6
        assert 1 <= wv["wagon"]["distinct"] <= wv["wagon"]["used_slots"] <= 40

    # Background job endpoint also supports wagon layout
    job_id = client.post("/api/mall/start", json=body).json()["id"]
    t0 = time.monotonic()
    state = {}
    while time.monotonic() - t0 < 15:
        state = client.get(f"/api/mall/job/{job_id}?have=-1").json()
        if state["state"] != "running":
            break
        time.sleep(0.1)
    assert state["state"] == "done" and state["result"]["layout"] == "wagon"


def test_exact_40_slot_boundary_and_small_pole_helper_estimate() -> None:
    from bp_studio.mall_wagon import WagonSpec, allocate_slots

    req = _req(["transport-belt"], lang="pl")
    spec40 = WagonSpec(
        products=req.products, helpers=[], product_to_wagon=set(),
        belt_items={f"iron-plate-{i}" for i in range(WAGON_SLOTS)}, asks_by_recipe={},
    )
    slots40, used40 = allocate_slots(spec40, req, max_slots=WAGON_SLOTS)
    assert len(slots40) == WAGON_SLOTS and used40 == WAGON_SLOTS

    spec41 = WagonSpec(
        products=req.products, helpers=[], product_to_wagon=set(),
        belt_items={f"iron-plate-{i}" for i in range(WAGON_SLOTS + 1)}, asks_by_recipe={},
    )
    with pytest.raises(ValueError, match="40"):
        allocate_slots(spec41, req, max_slots=WAGON_SLOTS)

    # Small poles keep the middle wagon tile free instead of placing a 2nd helper IN arm, so estimate must reflect it
    med = build(_req(["transport-belt", "underground-belt", "splitter"], machine="assembling-machine-3", pole="medium-electric-pole"))
    sml = build(_req(["transport-belt", "underground-belt", "splitter"], machine="assembling-machine-3", pole="small-electric-pole"))
    assert sml["fill_minutes"] >= med["fill_minutes"]

    # Fluid refusal message has no nested parentheses
    with pytest.raises(ValueError) as exc:
        build(_req(["express-transport-belt"], lang="pl"))
    assert "))" not in str(exc.value)


@pytest.mark.parametrize("names, measured", [
    (PRESETS["trains"], 6.6), (PRESETS["early"], 37.3), (PRESETS["chests"], 15.8), (PRESETS["belts"] + PRESETS["inserters"], 38.6),
    (["assembling-machine-1", "assembling-machine-2", "assembling-machine-3"], 19.9),
])
def test_the_time_said_is_near_what_the_game_measured(names: list[str], measured: float) -> None:
    """The sum of limits used before said 32 minutes for the assemblers and 21 for the chests."""
    assert build(_req(names))["fill_minutes"] == pytest.approx(measured, rel=0.15)


def test_no_wagon_stands_where_nothing_would_lie_in_it() -> None:
    built = build(_req(["transport-belt"]))
    names = [e["entity"]["name"] if "entity" in e else e["name"] for e in next(iter(blueprints(decode(built["whole"]))))[1]["entities"]]
    assert "cargo-wagon" not in names and "straight-rail" not in names and "assembling-machine-2" in names


def test_a_second_gear_machine_where_a_place_is_left() -> None:
    specs = plan_wagons(_req(PRESETS["belts"] + PRESETS["inserters"]))["specs"]
    assert any(s.helpers.count("iron-gear-wheel") == 2 for s in specs)
    assert all(s.two_way_count <= 4 and s.total_machines <= 8 for s in specs)


@pytest.mark.skipif(not oracle_available(), reason="Factorio is not installed")
def test_wagon_mall_fills_every_chest_in_factorio() -> None:
    """Real Factorio 2.1 verification: multi-wagon mall (trains preset, 9 products, 2 wagons, 2 helpers)
    builds cleanly with 0 failed entities and fills every single product chest without stalling."""
    req = _req(PRESETS["trains"])
    built = build(req)
    res = verify(built, req.fill_minutes)
    assert res["ok"] and res["failed"] == 0, res
    prod = [m for m in res["machines"] if not m["head"] and not m["helper"]]
    assert len(prod) == len(PRESETS["trains"])
    assert all(m["full"] for m in prod), [m for m in prod if not m["full"]]
    assert res["all_full_min"] is not None
