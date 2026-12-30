"""Data from the player: the server and the tools answer it in plain words and never harm anything."""

from typing import Any

import pytest

from fastapi.testclient import TestClient
from test_modules import _module

from bp_studio import server, simulator
from bp_studio.sessions import ContinuousSimJob, SimRequest

client = TestClient(server.app, base_url="http://127.0.0.1")


def test_every_block_of_a_book_is_measured_with_its_own_plan(monkeypatch: Any) -> None:
    cfg, module = _module()
    blocks = [module.model_copy(update={"variant_id": f"b{n}"}) for n in range(6)]
    sim = ContinuousSimJob("bookv", SimRequest(config=cfg))
    sim.variants, sim.book = blocks, [{"variant_id": v.variant_id} for v in blocks]
    sim.block_cfgs = {v.variant_id: cfg.model_copy(update={"target_items_per_sec": 0.5 + n}) for n, v in enumerate(blocks)}
    server.SESSION_MANAGER._sims["bookv"] = sim
    got: dict[str, Any] = {}

    def fake(variants: Any, c: Any, **kw: Any) -> dict[str, Any]:
        got.update(kw, ids=[v.variant_id for v in variants])
        return {"ok": True, "results": []}

    monkeypatch.setattr(server, "verify_variants_in_factorio", fake)
    monkeypatch.setattr(server, "oracle_available", lambda: True)
    assert client.post("/api/sim/bookv/verify-oracle").status_code == 200
    assert got["ids"] == [v.variant_id for v in blocks] and got["own"] == sim.block_cfgs
    assert got["measure_ticks"] >= server.ticks_for_rate(0.5) and got["timeout_sec"] > 300


def test_a_strip_mall_whose_double_belts_form_a_ring_has_no_overlap() -> None:
    # No order of four bus rows keeps every pair apart here: a splitter landed on a tunnel and the answer was still ok
    from bp_studio.mall import MallRequest, build
    from bp_studio.rivals import _size, blueprints, decode

    names = ["quality-module", "assembling-machine-2", "storage-tank", "burner-inserter", "combat-shotgun", "refined-hazard-concrete",
             "productivity-module", "selector-combinator", "construction-robot", "energy-shield-equipment", "light-armor",
             "constant-combinator", "fluid-wagon", "landfill", "beacon"]  # fmt: skip
    out = build(MallRequest(products=[{"recipe": n, "slots": 1} for n in names], search_sec=0, layout="strip", rows=2,
                            belt="fast-transport-belt", machine="assembling-machine-2", fill_minutes=120.0, segment_machines=40,
                            target_minutes=0))  # fmt: skip
    assert out["ok"]
    for _name, bp in blueprints(decode(out["book"])):
        taken: set[tuple[int, int]] = set()
        for e in bp["entities"]:
            w, h = (int(n) for n in _size(e["name"], e.get("direction", 0)))
            left, top = round(e["position"]["x"] - w / 2), round(e["position"]["y"] - h / 2)
            for tile in ((left + i, top + j) for i in range(w) for j in range(h)):
                assert tile not in taken, (e["name"], tile)
                taken.add(tile)


def test_a_mall_with_two_things_on_one_tile_is_not_handed_out() -> None:
    import pytest

    from bp_studio.mall import Placed, check_free

    check_free([Placed("transport-belt", 0.5, 0.5), Placed("splitter", 1.5, 1.0, 4)])
    with pytest.raises(ValueError, match="on top of each other"):
        check_free([Placed("transport-belt", 1.5, 0.5), Placed("splitter", 1.5, 1.0, 4)])


def _fake_places(tmp_path: Any, monkeypatch: Any, name: str) -> Any:
    """A build tool whose repository and home folder are made up inside the temporary folder: nothing else is ever
    named to it, and deleting anything outside that folder fails the test instead."""
    import importlib
    import shutil
    import sys
    from pathlib import Path

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "tools"))
    tool = importlib.import_module(name)
    for place in ("work/repo/src", "home"):
        (tmp_path / place).mkdir(parents=True)
    monkeypatch.setattr(tool, "ROOT", (tmp_path / "work" / "repo").resolve())
    monkeypatch.setattr(sys.modules["pathlib"].Path, "home", classmethod(lambda cls: tmp_path / "home"))
    remove, unlink = shutil.rmtree, Path.unlink

    def inside(path: Any) -> None:
        assert tmp_path.resolve() in Path(path).resolve().parents, f"would delete {path}"

    monkeypatch.setattr(shutil, "rmtree", lambda path, *a, **kw: (inside(path), remove(path, *a, **kw))[1])
    monkeypatch.setattr(Path, "unlink", lambda self, *a, **kw: (inside(self), unlink(self, *a, **kw))[1])
    return tool


def test_the_public_copy_never_empties_a_folder_with_other_files(tmp_path: Any, monkeypatch: Any) -> None:
    import pytest

    tool = _fake_places(tmp_path, monkeypatch, "export_public")
    released = tool.ROOT / "public"  # what goes out: one file that tells an earlier copy apart
    (released / "src" / "bp_studio").mkdir(parents=True)
    (released / "src" / "bp_studio" / "__init__.py").write_text("")
    monkeypatch.setattr(tool, "TREES", [])
    monkeypatch.setattr(tool, "FILES", [])
    monkeypatch.setattr(tool, "PUBLIC", released)
    own = tmp_path / "own"
    (own / "photos").mkdir(parents=True)
    (own / "letter.docx").write_text("mine")
    (tmp_path / "home" / "letter.docx").write_text("mine")
    for folder in (own, tmp_path / "home", tool.ROOT, tool.ROOT / "src", tool.ROOT.parent):
        with pytest.raises(SystemExit):
            tool.export(folder)
    assert (own / "letter.docx").read_text() == "mine" and (own / "photos").is_dir() and tool.ROOT.is_dir()
    public = tmp_path / "public"
    tool.export(public)  # a new folder
    (public / "old.txt").write_text("left from the last release")
    tool.export(public)  # its own earlier result
    assert not (public / "old.txt").exists()
    repo = tmp_path / "fresh"  # the folder of a fresh repository
    (repo / ".git").mkdir(parents=True)
    tool.export(repo)
    (public / "HANDOFF_CLAUDE.md").write_text("notes")  # a working copy of this project, not its public copy
    with pytest.raises(SystemExit):
        tool.export(public)


def test_the_page_build_never_empties_a_folder_with_other_files(tmp_path: Any, monkeypatch: Any) -> None:
    import pytest

    tool = _fake_places(tmp_path, monkeypatch, "build_site")
    own = tmp_path / "own"
    own.mkdir()
    (own / "letter.docx").write_text("mine")
    for folder in (own, tmp_path / "home", tool.ROOT, tool.ROOT.parent):
        with pytest.raises(SystemExit):
            tool.clear(folder)
    assert (own / "letter.docx").read_text() == "mine" and tool.ROOT.is_dir()
    page = tool.ROOT / "site"  # the usual place, inside the repository
    (page / "web").mkdir(parents=True)
    (page / ".git").mkdir()
    for name in ("index.html", "sw.js", "web/bridge.js"):
        (page / name).write_text("x")
    tool.clear(page)
    assert [p.name for p in page.iterdir()] == [".git"]


def test_a_mall_with_nothing_to_make_is_told_in_words() -> None:
    for body in ({"products": []}, {"products": [{"recipe": "iron-plate"}]}):
        for what in ("build", "verify"):
            r = client.post(f"/api/mall/{what}", json=body)
            assert r.status_code == 400 and "product" in r.json()["detail"], r.text


def _bp(*entities: Any, **more: Any) -> str:
    from bp_studio.rivals import encode

    return encode({"blueprint": {"item": "blueprint", "version": 2 << 48, "entities": [{"entity_number": i + 1, **e} for i, e in enumerate(entities)], **more}})


def _at(name: str, x: float, y: float, **more: Any) -> dict[str, Any]:
    return {"name": name, "position": {"x": x, "y": y}, **more}


def test_modules_past_the_slots_are_not_counted() -> None:
    from bp_studio import own

    many = [{"id": {"name": "speed-module-3"}, "items": {"in_inventory": [{"inventory": 4, "stack": 0, "count": 40}]}}]
    for items in (many, {"speed-module-3": 100000}):  # 2.0 and 1.1
        o = own.read(_bp(_at("assembling-machine-2", 1.5, 1.5, recipe="iron-gear-wheel", items=items)))
        (machine,) = [e for e in o.entities if e.recipe]
        assert machine.modules == {"speed-module-3": 2} and sum(c for _, _, c in machine.module_list or []) == 2


def _job(text: str, **more: Any) -> Any:
    from bp_studio import own_job

    job = own_job.OwnJob(own_job.OwnRequest(text=text, **more), "t", lambda v, c: {"entities": []})
    job.run()
    return job


def _line(**odd: Any) -> list[dict[str, Any]]:
    """A gear machine between a belt and arm in and an arm and chest out: something the program reads and counts."""
    arm, chest = odd.get("arm", {}), odd.get("chest", {})
    return [*(_at("transport-belt", 0.5, y + 0.5, direction=8) for y in range(3)), _at("inserter", 1.5, 1.5, direction=12, **arm),
            _at("assembling-machine-1", 3.5, 1.5, recipe="iron-gear-wheel"), _at("inserter", 5.5, 1.5, direction=12), {**_at("iron-chest", 6.5, 1.5), **chest},
            _at("medium-electric-pole", 1.5, 0.5), _at("medium-electric-pole", 5.5, 0.5)]  # fmt: skip


def test_a_broken_own_blueprint_is_refused_not_crashed_on() -> None:
    from bp_studio.rivals import encode

    machine = _at("assembling-machine-1", 1.5, 1.5, recipe="iron-gear-wheel")
    broken = {
        "no position": _bp({"name": "transport-belt"}, machine),
        "a number": encode(5),  # type: ignore[arg-type]
        "odd quality": _bp({**machine, "quality": "mythic"}),
        "short wire": _bp(machine, wires=[[1, 2]]),
    }
    for what, text in broken.items():
        job = _job(text)
        assert job.state == "done" and job.refused and job.refused["code"] in ("broken", "not_a_blueprint", "empty"), (what, job.state, job.error, job.refused)
    job = _job(_bp(*_line()), entries={"abc": []})
    assert job.refused == {"code": "broken", "args": {}}, (job.state, job.error)


@pytest.mark.skipif(not simulator.SIM_BIN.is_file(), reason="the simulator is not built")
def test_negative_limits_of_arms_and_chests_do_not_stop_the_count() -> None:
    for odd in ({}, {"arm": {"override_stack_size": -3}}, {"chest": {"bar": -1}}, {"arm": {"override_stack_size": "many"}}):
        job = _job(_bp(*_line(**odd)))
        assert job.state == "done" and not job.refused and job.before, (odd, job.state, job.error, job.refused)


def _saved(tmp_path: Any, monkeypatch: Any) -> str:
    from bp_studio import saves

    monkeypatch.setenv("BP_STUDIO_SAVES", str(tmp_path))
    cfg, module = _module()
    return saves.save(module, SimRequest(config=cfg).model_dump(mode="json"), [], "good")["id"]


def test_a_strange_file_in_saves_does_not_break_the_list(tmp_path: Any, monkeypatch: Any) -> None:
    import json

    good = _saved(tmp_path, monkeypatch)
    data = json.loads((tmp_path / f"{good}.json").read_text(encoding="utf-8"))
    odd = {
        "text-settings": json.dumps({**data, "settings": "x"}),
        "text-config": json.dumps({**data, "settings": {"config": "x"}}),
        "deep": '{"layout": ' + "[" * 100_000 + "]" * 100_000 + "}",
        "not-a-number": json.dumps({**data, "real": float("nan")}),
        "half-a-letter": json.dumps({**data, "name": "\ud800"}),
        "cut": json.dumps(data)[:100],
        "a-list": "[1, 2]",
    }
    for name, text in odd.items():
        (tmp_path / f"{name}.json").write_text(text, encoding="utf-8")
    quiet = TestClient(server.app, base_url="http://127.0.0.1", raise_server_exceptions=False)
    r = quiet.get("/api/saves")
    assert r.status_code == 200 and [s["id"] for s in r.json()["saves"]] == [good], r.text[:300]
    for name in odd:
        if name not in ("not-a-number", "half-a-letter"):
            assert quiet.get(f"/api/saves/{name}").status_code == 404, name
            assert quiet.patch(f"/api/saves/{name}", json={"note": "a"}).status_code == 404, name
            assert quiet.get(f"/api/saves/{name}/test/0").status_code == 404, name


def test_a_name_with_half_a_letter_is_refused(tmp_path: Any, monkeypatch: Any) -> None:
    good = _saved(tmp_path, monkeypatch)
    quiet = TestClient(server.app, base_url="http://127.0.0.1", raise_server_exceptions=False)
    before = (tmp_path / f"{good}.json").read_bytes()
    head = {"content-type": "application/json"}
    for body in (rb'{"name": "\ud800"}', rb'{"note": "a\udfff"}', rb'{"tags": ["\ud800"]}'):
        r = quiet.patch(f"/api/saves/{good}", content=body, headers=head)
        assert r.status_code == 400, (body, r.status_code, r.text[:200])
    assert (tmp_path / f"{good}.json").read_bytes() == before and not list(tmp_path.glob("*.new"))
    cfg, module = _module()
    sim = ContinuousSimJob("named", SimRequest(config=cfg))
    sim.variants = [module.model_copy(update={"tile_width": module.tile_width + 1})]
    server.SESSION_MANAGER._sims["named"] = sim
    r = quiet.post("/api/saves", content=rb'{"sim_id": "named", "name": "\ud800"}', headers=head)
    assert r.status_code == 400, (r.status_code, r.text[:200])


@pytest.mark.skipif(not simulator.SIM_BIN.is_file(), reason="the simulator is not built")
@pytest.mark.parametrize("name, rate", [("advanced-circuit", 1.25), ("low-density-structure", 4.242), ("processing-unit", 3.372)])  # the game: 3.372 (the simulator counted 3.131 until two half lanes from the side filled one)
def test_our_own_export_with_tunnels_is_read_back(name: str, rate: float) -> None:
    """The export leaves out the `type` of a tunnel entrance; these three read as making nothing or too little."""
    from pathlib import Path

    from bp_studio import own

    text = (Path(__file__).resolve().parent / "data" / "exports" / f"{name}.txt").read_text(encoding="utf-8").strip()
    assert own.ask(own.read(text)).rate == pytest.approx(rate, rel=0.02)


def test_the_mcp_tools_refuse_numbers_no_factory_has() -> None:
    from bp_studio.mcp_tools import TOOL_BY_NAME, ToolError, validate

    for tool in ("plan_factory", "design_blueprint"):
        for rate in (10**400, -(10**400), float("inf"), float("nan"), 1e-308, 0):  # the tiny one broke the export later
            with pytest.raises(ToolError, match="rate_per_sec"):
                validate({"recipe": "iron-gear-wheel", "rate_per_sec": rate}, TOOL_BY_NAME[tool]["inputSchema"])
        validate({"recipe": "iron-gear-wheel", "rate_per_sec": 0.0005}, TOOL_BY_NAME[tool]["inputSchema"])  # the least the page offers


def _both_at_once(first: Any, second: Any) -> None:
    import threading

    both = [threading.Thread(target=f) for f in (first, second)]
    for t in both:
        t.start()
    for t in both:
        t.join(20)


def test_two_searches_started_at_once_leave_one_running(monkeypatch: Any) -> None:
    import threading

    from bp_studio import sessions

    cfg, _module_ = _module()
    manager = sessions.StudioSessionManager()
    monkeypatch.setattr(manager, "_run_continuous_sim", lambda sim: None)  # the searches stay "running"
    meet, water = threading.Barrier(2), sessions.water_from_outside

    def together(*args: Any) -> Any:
        meet.wait(10)  # both are between looking for older searches and joining the list
        return water(*args)

    monkeypatch.setattr(sessions, "water_from_outside", together)
    start = lambda: manager.start_simulation(SimRequest(config=cfg.model_copy()))  # noqa: E731
    _both_at_once(start, start)
    assert sorted(s.stop_requested for s in manager._sims.values()) == [False, True]


def test_two_jobs_on_own_blueprints_started_at_once_leave_one_running(monkeypatch: Any) -> None:
    import threading

    from bp_studio import own_job

    meet, jobs = threading.Barrier(2), []

    class Slow:
        def __init__(self, req: Any, job_id: str, draw: Any) -> None:
            self.id, self.stopped = job_id, False
            jobs.append(self)
            try:
                meet.wait(2)  # without a lock both are here, each having seen no older job
            except threading.BrokenBarrierError:
                pass

        def run(self) -> None:
            pass

        def ask_stop(self) -> None:
            self.stopped = True

    monkeypatch.setattr(own_job, "OwnJob", Slow)
    server._OWN_JOB.clear()
    start = lambda: server.api_own_start({"text": "0"})  # noqa: E731
    _both_at_once(start, start)
    assert sorted(j.stopped for j in jobs) == [False, True]
    server._OWN_JOB.clear()


def test_a_game_test_that_takes_too_long_is_said_so(monkeypatch: Any) -> None:
    import subprocess

    cfg, module = _module()
    sim = ContinuousSimJob("slow", SimRequest(config=cfg))
    sim.variants, sim.milestones = [module], {"first": module}
    server.SESSION_MANAGER._sims["slow"] = sim

    def late(*a: Any, **kw: Any) -> Any:
        raise subprocess.TimeoutExpired("factorio", 300)

    monkeypatch.setattr(server, "verify_variants_in_factorio", late)
    monkeypatch.setattr(server, "oracle_available", lambda: True)
    quiet = TestClient(server.app, base_url="http://127.0.0.1", raise_server_exceptions=False)
    for url in ("/api/sim/slow/verify-oracle", "/api/sim/slow/milestone/first/verify-oracle"):
        r = quiet.post(url)
        assert r.status_code == 200 and r.json()["ok"] is False and "too long" in r.json()["error"], (url, r.status_code, r.text)


def test_settings_that_are_busy_for_a_moment_stay_where_they_are(tmp_path: Any, monkeypatch: Any) -> None:
    from pathlib import Path

    from bp_studio import settings

    p = tmp_path / "settings.json"
    p.write_text('{"a": 1}', encoding="utf-8")
    monkeypatch.setenv("BP_STUDIO_SETTINGS", str(p))
    read, busy = Path.read_text, [True]

    def once(self: Any, *a: Any, **kw: Any) -> str:
        if self == p and busy:
            busy.pop()
            raise PermissionError("in use")
        return read(self, *a, **kw)

    monkeypatch.setattr(Path, "read_text", once)
    assert settings.load() == {"a": 1} and p.is_file()


def test_a_line_end_of_windows_in_a_name_does_not_break_the_script_of_the_game() -> None:
    from bp_studio.oracle import _to_lua_value

    assert _to_lua_value({"a\r": "b\r\n"}) == '{["a\\r"]="b\\r\\n"}'


def test_the_windows_package_takes_every_data_file_of_the_program() -> None:
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    pkg, packed = root / "src" / "bp_studio", (root / "tools" / "build_helper.py").read_text(encoding="utf-8")
    data = [f.name for f in pkg.iterdir() if f.is_file() and f.suffix not in (".py", ".pyc")]
    assert "solar_tiles.json" in data and [n for n in data if f'"{n}"' not in packed] == []


def test_the_drawing_comes_before_the_rate_is_counted(monkeypatch: pytest.MonkeyPatch) -> None:
    """A pasted blueprint is drawn as soon as it is read: a large one is counted for a minute."""
    from bp_studio import own, own_job

    seen: list[dict[str, Any]] = []
    count = own.ask

    def slow(o: Any, stop: Any) -> Any:
        seen.append(job.status(-1))
        return count(o, stop)

    monkeypatch.setattr(own, "ask", slow)
    job = own_job.OwnJob(own_job.OwnRequest(text=_bp(*_line())), "t", lambda v, c: {"entities": []})
    job.run()
    assert seen[0]["step"] == "count" and seen[0]["draft"] is not None and seen[0]["before"] is None
    assert job.status(seen[0]["pictures"])["before"] is not None and job.status(-1)["draft"] is None


def test_a_blueprint_just_counted_is_not_counted_again(monkeypatch: pytest.MonkeyPatch) -> None:
    """The page counts it when it is pasted; to improve it the same count will do. Another belt or another text is another count."""
    from bp_studio import own, own_job

    counts: list[str] = []
    count = own.ask
    monkeypatch.setattr(own, "ask", lambda o, stop: counts.append(o.rival.product) or count(o, stop))
    monkeypatch.setattr(own_job, "_LAST_COUNT", {})
    text = _bp(*_line())
    first = _job(text)
    assert first.before and not first.error
    again = _job(text, goal="smaller", product=first.before["product"], seconds=5)
    assert len(counts) == 1 and again.before["rate"] == first.before["rate"] and not again.error
    _job(_bp(*_line(chest={"name": "steel-chest"})))
    assert len(counts) == 2
