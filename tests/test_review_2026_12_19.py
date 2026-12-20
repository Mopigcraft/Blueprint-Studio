"""Fixes from the review of 2026-12-19 (docs/przeglad-google-2026-12-19/raport.md, points 5, 9 to 12)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import threading

from fastapi.testclient import TestClient

from bp_studio import procs, ranking
from bp_studio.models import Direction21, PlacedEntity, StudioConfig
from bp_studio.pieces import Piece, Port, rotate
from bp_studio.server import app


# 5
def test_the_ranking_gives_its_search_a_folder_without_touching_the_whole_program(monkeypatch) -> None:
    seen = {}

    def solve(task, seed, max_time_sec, **search):
        seen.update(search, env=os.environ.get("BP_STUDIO_CELLS"))
        return {"ok": True}

    monkeypatch.delenv("BP_STUDIO_CELLS", raising=False)
    monkeypatch.setattr(ranking, "solve", solve)
    ranking.solve_fresh({"target_recipe": "iron-gear-wheel"}, 1, 5.0)
    assert seen["cells_dir"] and seen["env"] is None
    assert not Path(seen["cells_dir"]).parent.exists()  # removed afterwards


def test_ranking_files_are_written_whole(tmp_path: Path) -> None:
    f = tmp_path / "x.json"
    ranking._write(f, json.dumps({"a": 1}))
    assert json.loads(f.read_text(encoding="utf-8")) == {"a": 1} and not list(tmp_path.glob("*.part"))


# 9
def test_a_game_waits_for_a_free_place_and_still_hears_stop() -> None:
    full = threading.BoundedSemaphore(1)
    full.acquire()
    assert procs.run_stoppable([sys.executable, "-c", "print(1)"], 5.0, stop=lambda: True, limit=full) is None
    full.release()
    done = procs.run_stoppable([sys.executable, "-c", "print(1)"], 5.0, limit=full)
    assert done is not None and done.stdout.strip() == "1"
    assert full.acquire(blocking=False)  # the place was given back


# 11
def test_a_quarter_turn_keeps_the_lane_of_an_entry() -> None:
    p = Piece(entities=[PlacedEntity(name="transport-belt", x=0, y=0, direction=Direction21.EAST, role="in_belt")], width=1, height=1,
              inputs=[Port("iron-plate", "item", (0, 0), 4, False, 2)], outputs=[])
    assert rotate(p).inputs[0].lane == 2


# 12
def test_the_mall_refuses_bad_gear_with_a_clear_answer() -> None:
    c = TestClient(app)
    r = c.post("/api/mall/build", json={"products": [{"recipe": "transport-belt"}], "pole": "nothing-like-it"})
    assert r.status_code in (400, 422)  # a clear refusal, not a server error (500)


def test_changes_only_from_the_apps_own_port() -> None:
    c = TestClient(app)
    other = c.post("/api/mall/build", json={"products": []}, headers={"origin": "http://127.0.0.1:3000", "host": "127.0.0.1:8765"})
    assert other.status_code == 403
    same_site = c.post("/api/mall/build", json={"products": []}, headers={"sec-fetch-site": "same-site"})
    assert same_site.status_code == 403


def test_the_memory_of_earlier_searches_has_a_limit() -> None:
    from bp_studio import sessions

    d = {str(k): k for k in range(sessions.KEPT_STARTS + 5)}
    sessions._keep_last(d)
    assert len(d) == sessions.KEPT_STARTS and "0" not in d and str(sessions.KEPT_STARTS + 4) in d


def test_mods_are_linked_not_copied(tmp_path: Path) -> None:
    from bp_studio.game_save import _copy_mods

    src = tmp_path / "mods"
    src.mkdir()
    (src / "big-mod_1.0.0.zip").write_bytes(b"x" * 1000)
    (src / "mod-list.json").write_text("{}", encoding="utf-8")
    _copy_mods(src, tmp_path / "copy")
    assert (tmp_path / "copy" / "big-mod_1.0.0.zip").read_bytes() == b"x" * 1000
    (tmp_path / "copy" / "mod-list.json").write_text('{"changed": 1}', encoding="utf-8")
    assert (src / "mod-list.json").read_text(encoding="utf-8") == "{}"  # what the game writes stays in the copy


# 10
def test_the_test_copy_of_a_layout_with_ends_on_its_edge_has_feeders_outside() -> None:
    from bp_studio.book import test_copy
    from bp_studio.module_search import whole_patterns
    from bp_studio.rivals import decode

    cfg = StudioConfig(target_recipe="battery", target_items_per_sec=45.05, module_preset="max_prod_speed_beacons", beacon_strategy="auto",
                       belt_tier="express-transport-belt", inserter_tier="fast-inserter", research="space")
    v = whole_patterns(cfg)[0]
    ents = decode(test_copy(v, cfg))["blueprint"]["entities"]
    names = [e["name"] for e in ents]
    assert names.count("infinity-pipe") >= 2 and "express-loader" in names  # acid in, batteries out
    xs = [e["position"]["x"] for e in ents if e["name"] in ("infinity-pipe", "express-loader")]
    layout = [e["position"]["x"] for e in ents if e["name"] == "chemical-plant"]
    assert min(xs) < min(layout) and max(xs) > max(layout)  # outside, behind and in front of the ends


def test_a_panel_beside_its_belt_is_one_end_not_two() -> None:
    """The exit of a factory with ends on its edge: the panel and the belt next to it both carried the product's picture,
    so the amount was halved and the page drew two badges ("49.4/s, 2 belts" for one belt)."""
    from bp_studio.exporter import panel_texts
    from bp_studio.models import BlueprintVariant

    belt = PlacedEntity(name="turbo-transport-belt", x=5, y=2, direction=Direction21.EAST, role="out_belt", icon_name="electronic-circuit")
    panel = PlacedEntity(name="display-panel", x=5, y=1, role="signpost", icon_name="electronic-circuit")
    v = BlueprintVariant(variant_id="v", path_name="p", path_tagline="", strategy_tag="t", entities=[belt, panel], tile_width=6, tile_height=3,
                         occupied_tiles=2, items_per_sec=49.4, power_mw=0.0, beacons_avg=0.0, max_belt_load_pct=0.0)
    texts = panel_texts(v)
    assert list(texts) == [id(panel)] and texts[id(panel)].startswith("49.4/s")


def test_long_narrow_layouts_are_an_option_without_the_shape_cost() -> None:
    from bp_studio.scoring import compute_score
    from bp_studio.search_state import SimRequest, StudioConfig

    assert SimRequest(config=StudioConfig()).objective == "optimize_space"
    req = SimRequest(config=StudioConfig(), allow_long_shapes=True)
    assert req.objective == "optimize_space_long"
    long = dict(area=360, width=36, height=10, transport_tiles=0, power_mw=0.0, items_per_sec=1.0, target=1.0)
    assert compute_score(objective="optimize_space_long", **long).total_tiles < compute_score(objective="optimize_space", **long).total_tiles
