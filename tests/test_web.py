"""Blueprint Studio in the browser (1.1): the parts that can be checked without a browser."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

from bp_studio import milp, web

ROOT = Path(__file__).resolve().parents[1]


def test_models_are_written_as_lp_with_whole_numbers_and_yes_no() -> None:
    m = milp.CpModel()
    x = m.new_int_var(0, 10, "x")
    a, b = m.new_bool_var("a"), m.NewBoolVar("b")
    m.add(x + 2 * a <= 7)
    m.add(x - b >= 1)
    m.add(x == 3)
    m.add_bool_or([a, b])
    m.minimize(10 * x + sum([a, b]))
    lp = m.lp()
    assert lp.startswith("Minimize\n obj: + 10 x0 + 1 x1 + 1 x2")
    assert " c0: + 1 x0 + 2 x1 <= 7" in lp and " c1: + 1 x0 - 1 x2 >= 1" in lp and " c2: + 1 x0 = 3" in lp
    assert " c3: + 1 x1 + 1 x2 >= 1" in lp
    assert "Bounds\n 0 <= x0 <= 10" in lp and "General\n x0" in lp and "Binary\n x1 x2" in lp and lp.endswith("End")


def test_the_answer_of_highs_is_read_like_or_tools() -> None:
    seen = {}

    def solve(text: str, options: str) -> str:
        seen["lp"], seen["options"] = text, json.loads(options)
        return json.dumps({"Status": "Optimal", "ObjectiveValue": 3, "Columns": {"x0": {"Primal": 2.9999999}, "x1": {"Primal": 1}}})

    milp.SOLVE = solve
    try:
        m = milp.CpModel()
        x, used = m.new_int_var(0, 5), m.new_bool_var()
        m.add(x >= 3)
        m.minimize(x)
        s = milp.CpSolver()
        s.parameters.max_time_in_seconds = 0.5
        assert s.solve(m) == milp.OPTIMAL
        assert s.value(x) == 3 and s.Value(used) == 1 and s.value(x + 2 * used) == 5
        assert seen["options"]["time_limit"] == 0.5
    finally:
        milp.SOLVE = None


def test_no_answer_and_time_out_without_a_solution_count_as_no_solution() -> None:
    for answer, status in (({"Status": "Infeasible"}, milp.INFEASIBLE), ({"Status": "Time limit reached", "Columns": {}}, milp.UNKNOWN),
                           ({"Status": "Time limit reached", "ObjectiveValue": 4, "Columns": {"x0": {"Primal": 4}}}, milp.FEASIBLE)):
        milp.SOLVE = lambda text, options, a=answer: json.dumps(a)
        try:
            m = milp.CpModel()
            m.new_int_var(0, 9)
            assert milp.CpSolver().solve(m) == status
        finally:
            milp.SOLVE = None


def test_the_program_uses_only_what_milp_has() -> None:
    """Every call on an OR-Tools model in the program must exist in the stand-in, or the browser loses that model."""
    used: set[str] = set()
    for f in ("layout.py", "patterns.py", "compact.py", "own.py"):
        text = (ROOT / "src" / "bp_studio" / f).read_text(encoding="utf-8")
        used |= set(re.findall(r"\b(?:model|m|solver|s)\.((?:[a-z]+_)*[a-z]+|[A-Z][A-Za-z]+)\(", text[text.index("cp_model"):]))
        used |= set(re.findall(r"cp_model\.([A-Za-z_]+)", text))
    known = set(dir(milp.CpModel)) | set(dir(milp.CpSolver)) | set(dir(milp))
    missing = sorted(n for n in used if n not in known and not n.startswith(("model_", "e")))
    assert not missing, missing


def test_pools_run_their_work_at_once_and_keep_errors_in_the_future() -> None:
    pool = web.SyncExecutor(4)
    ok = pool.submit(lambda a, b: a + b, 2, 3)
    bad = pool.submit(lambda: 1 / 0)
    assert ok.done() and ok.result() == 5
    assert bad.done() and isinstance(bad.exception(), ZeroDivisionError)
    assert list(pool.map(lambda v: v * 2, [1, 2, 3])) == [2, 4, 6]


def test_only_the_engine_runs_and_its_streaming_answer_is_read_like_a_program(monkeypatch) -> None:
    monkeypatch.setattr(web, "ENGINE", lambda task: json.dumps({"type": "done", "task": json.loads(task)["n"]}) + "\n")
    out = web.run_stoppable([r"C:\x\factorio-vlsi.exe"], 5.0, None, json.dumps({"n": 7}) + "\n")
    assert out is not None and json.loads(out.stdout)["task"] == 7
    try:
        web.run_stoppable(["factorio.exe", "--benchmark"], 5.0, None, "")
        raise AssertionError("the game cannot run in the browser")
    except FileNotFoundError:
        pass
    proc = web.EnginePopen(["/x/factorio-vlsi"])
    proc.stdin.write(json.dumps({"n": 3}) + "\n")
    proc.stdin.flush()
    lines = list(proc.stdout)
    assert json.loads(lines[0])["task"] == 3 and proc.poll() == 0 and list(proc.stderr) == []


def test_searches_wait_their_turn_and_other_threads_run_at_once() -> None:
    ran: list[str] = []
    web.WebThread(target=lambda: ran.append("now")).start()
    t = web.WebThread(target=lambda: ran.append("search"), name="mall-build")
    t.start()
    assert ran == ["now"] and t in web.JOBS
    assert web.run_jobs() == 1 and ran == ["now", "search"] and not web.JOBS


def test_the_site_has_what_the_browser_needs() -> None:
    page = (ROOT / "tools" / "build_site.py").read_text(encoding="utf-8")
    for name in ("bridge.js", "py-worker.js", "engine-worker.js", "sw.js", "engine.wasm", "simulator.wasm", "bundle.zip"):
        assert name in page
    worker = (ROOT / "web" / "py-worker.js").read_text(encoding="utf-8")
    assert "pyodide.mjs" in worker and "importScripts" not in worker  # Pyodide runs only in a module worker
    bridge = (ROOT / "web" / "bridge.js").read_text(encoding="utf-8")
    assert '{ type: "module" }' in bridge
    for lang in ("en", "pl", "de", "fr", "es", "pt", "ja", "zh"):  # the box shown before the language files load
        assert re.search(rf"\n    {lang}: {{ title:", bridge), lang


def test_the_browser_version_knows_every_core(tmp_path: Path) -> None:
    """1.1 searched on one thread: Python in the browser says it has one core, and only psutil was told the truth."""
    code = ("import os, sys; from bp_studio import web; web.install(lambda task: '', sys.argv[1], 7, lambda lp, options: '{}');"
            "from bp_studio import server; print('CORES', os.cpu_count(), server.api_catalog()['cpu_count'])")
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    done = subprocess.run([sys.executable, "-c", code, str(tmp_path / "home")], capture_output=True, text=True, env=env, timeout=120)
    assert "CORES 7 7" in done.stdout, done.stderr[-2000:]


def test_the_page_starts_without_waiting_for_python(tmp_path: Path, monkeypatch) -> None:
    """The first answers are made with the page, from the same program: the bridge gives them before Python runs."""
    sys.path.insert(0, str(ROOT / "tools"))
    import build_site

    monkeypatch.chdir(tmp_path)
    build_site.first_answers(Path("first.json"))  # GitHub builds into "site", a path from where it stands
    first = json.loads((tmp_path / "first.json").read_text(encoding="utf-8"))
    bridge = (ROOT / "web" / "bridge.js").read_text(encoding="utf-8")
    assert set(first) == {"/api/catalog", "/api/mall/options"} and all(f'"{p}"' in bridge for p in first)
    assert first["/api/catalog"]["game_check"] == {"problem": "browser"} and first["/api/mall/options"]["game"] is False
    assert len(first["/api/catalog"]["recipes"]) > 200 and "cpu_count" in first["/api/catalog"]
    assert str(tmp_path) not in json.dumps(first) and str(Path.home().name) not in json.dumps(first)
