"""How long a test in Factorio still takes: the game writes its tick, the page asks."""

from __future__ import annotations

from pathlib import Path

import pytest

from bp_studio import game_clock


def test_the_clock_says_how_much_is_left(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    now = [100.0]
    monkeypatch.setattr(game_clock.time, "monotonic", lambda: now[0])
    file = tmp_path / "script-output" / game_clock.TICK_FILE
    file.parent.mkdir()
    assert game_clock.status("power") == {"running": False}
    with game_clock.watch("power") as w:
        w.begin(tmp_path, 10_000)
        now[0] = 104.0
        assert game_clock.status("power")["left"] is None  # the game is still starting
        file.write_text("1000")
        assert game_clock.status("power")["share"] == 0.1
        now[0] = 106.0
        file.write_text("3000")
        got = game_clock.status("power")
        assert (got["elapsed"], got["share"], got["left"]) == (6.0, 0.3, 7.0)  # 1000 ticks a second
        now[0] = 108.0
        file.write_text("")  # the game writes it at this moment
        assert game_clock.status("power")["left"] == 5.0
    assert game_clock.status("power") == {"running": False}


def test_every_test_in_the_game_writes_its_tick() -> None:
    src = Path(game_clock.__file__).parent
    for name in ("oracle", "rival_measure", "power_test", "base_test"):
        text = (src / f"{name}.py").read_text(encoding="utf-8")
        assert "game_clock.LUA" in text and "run_game(cmd, sandbox," in text, name
