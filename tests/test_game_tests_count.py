"""The page says how many tests ran in Factorio on this computer (1.6.0)."""

from pathlib import Path
import sys

from fastapi.testclient import TestClient

from bp_studio import game_clock
from bp_studio.server import app


def _game(box: Path, tick: str | None) -> None:
    out = box / "script-output"
    out.mkdir(parents=True)
    if tick is not None:
        (out / game_clock.TICK_FILE).write_text(tick, encoding="utf-8")
    game_clock.run_game([sys.executable, "-c", "pass"], box, 100, 30, lambda: False)


def test_every_game_that_ran_is_counted_with_its_time(tmp_path: Path) -> None:
    page = TestClient(app)
    assert page.get("/api/game-tests").json() == {"games": 0, "seconds": 0}
    _game(tmp_path / "a", "7200")
    _game(tmp_path / "b", "3600")
    _game(tmp_path / "never-started", None)
    assert page.get("/api/game-tests").json() == {"games": 2, "seconds": 180}
    with open(game_clock._tests_file(), "a", encoding="utf-8") as f:
        f.write("17985")  # the computer went off in the middle of a line
    assert page.get("/api/game-tests").json() == {"games": 2, "seconds": 180}
