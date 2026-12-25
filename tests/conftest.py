"""Tests keep their blueprints away from those of the user, and the ones that start Factorio can be left out.

`pytest -m "not game"` runs only the quick tests (about 3 minutes); before a release all of them run.
Which tests start the game is not written by hand: a full run with BP_RECORD_GAME_TESTS=1 writes
`tests/game_tests.txt` from what the tests really start.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

GAME_TESTS = Path(__file__).with_name("game_tests.txt")
_started: set[str] = set()
_watched = None  # what the live page of the tests is told (`bp_studio.progress`)
WATCH_FROM = 5  # a run of a few tests is over before anybody looks


@pytest.fixture(autouse=True)
def own_saves(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> Path:
    place = tmp_path_factory.mktemp("saves")
    monkeypatch.setenv("BP_STUDIO_SAVES", str(place))
    monkeypatch.setenv("BP_STUDIO_SETTINGS", str(place / "page" / "settings.json"))
    # what a test itself runs is not shown as a run of its own on the live page
    from bp_studio import progress

    monkeypatch.setattr(progress, "FOLDER", place / "no-runs")
    monkeypatch.setenv("BP_STUDIO_RUNS", str(place / "no-runs"))
    return place


def _is_game(cmd: object) -> bool:
    first = cmd[0] if isinstance(cmd, (list, tuple)) and cmd else cmd
    return isinstance(first, (str, Path)) and Path(first).stem.lower() == "factorio"


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "game: starts Factorio (20 s to a few minutes); left out by -m \"not game\"")
    if os.environ.get("BP_RECORD_GAME_TESTS"):
        real = subprocess.Popen

        class Watched(real):  # type: ignore[misc, valid-type]
            def __init__(self, args, *a, **kw):  # noqa: ANN001
                if _is_game(args):
                    test = os.environ.get("PYTEST_CURRENT_TEST", "").rsplit(" (", 1)[0]
                    if test:
                        _started.add(test)
                super().__init__(args, *a, **kw)

        subprocess.Popen = Watched  # type: ignore[misc]


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    listed = set(GAME_TESTS.read_text(encoding="utf-8").split()) if GAME_TESTS.is_file() else set()
    for item in items:
        if item.nodeid in listed:
            item.add_marker(pytest.mark.game)


def pytest_collection_finish(session: pytest.Session) -> None:
    global _watched
    if len(session.items) < WATCH_FROM or session.config.option.collectonly:
        return
    from bp_studio import progress

    game = sum(i.get_closest_marker("game") is not None for i in session.items)
    _watched = progress.Run("game" if game == len(session.items) else "tests" if game else "quick", "pytest", [
        {"id": i.nodeid, "name": i.name, "group": i.path.stem} for i in session.items], command=" ".join(sys.argv[1:]))


def pytest_runtest_logstart(nodeid: str) -> None:
    if _watched:
        _watched.begin(nodeid)


_worst: dict[str, tuple[str, str]] = {}


def pytest_runtest_logreport(report: pytest.TestReport) -> None:
    if _watched and (report.failed or report.skipped):
        _worst.setdefault(report.nodeid, ("failed" if report.failed else "skipped", "" if report.skipped else report.longreprtext[-2000:]))


def pytest_runtest_logfinish(nodeid: str) -> None:
    if _watched:
        state, why = _worst.get(nodeid, ("passed", ""))
        _watched.end(nodeid, state, error=why)


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    if _watched:
        _watched.finish("" if exitstatus in (0, 1) else "stopped")
    if os.environ.get("BP_RECORD_GAME_TESTS") and _started:
        GAME_TESTS.write_text("\n".join(sorted(_started)) + "\n", encoding="utf-8")
