"""How far a test in Factorio has come: seconds so far, and how many are left at the speed the game runs now.

The game itself says at which tick it is, by a file it writes about once in five seconds of its own time. Whoever starts a
test for the page does it inside `watch("power")`; the page then asks `status("power")` once a second. A test nobody
watches writes the same file and nothing else happens.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
import subprocess
import threading
import time
from typing import Any

from bp_studio.procs import GAMES, run_stoppable

TICK_FILE = "bp_tick.txt"
EVERY = 307  # ticks; no test uses this number for an event of its own
LUA = f'\nscript.on_nth_tick({EVERY}, function(ev) helpers.write_file("{TICK_FILE}", tostring(ev.tick), false) end)\n'
RECENT_SEC = 6.0  # the speed is taken from so long: a factory that fills up runs slower than an empty one


@dataclass
class Watch:
    """One test of the page. It may start the game more than once; the numbers are of the one that runs now."""

    started: float = field(default_factory=lambda: time.monotonic())
    ticks: int = 0  # the game ends at this tick at the latest
    file: Path | None = None
    games: int = 0
    seen: list[tuple[float, int]] = field(default_factory=list)  # when, tick
    lock: threading.Lock = field(default_factory=threading.Lock)

    def begin(self, sandbox: Path, ticks: int) -> None:
        with self.lock:
            self.file, self.ticks, self.seen, self.games = sandbox / "script-output" / TICK_FILE, ticks, [], self.games + 1

    def status(self) -> dict[str, Any]:
        with self.lock:
            now = time.monotonic()
            try:
                tick = int(self.file.read_text(encoding="utf-8")) if self.file else 0
            except (OSError, ValueError):  # not written yet, or being written at this moment
                tick = 0
            if tick > (self.seen[-1][1] if self.seen else 0):
                self.seen.append((now, tick))
            out: dict[str, Any] = {"running": True, "elapsed": round(now - self.started, 1), "games": self.games, "share": 0.0, "left": None}
            if self.seen:
                at, tick = self.seen[-1]
                before = [s for s in self.seen if at - s[0] <= RECENT_SEC]
                first = before[0] if len(before) > 1 else self.seen[0]
                out["share"] = round(min(1.0, tick / self.ticks), 4)
                if tick > first[1]:
                    speed = (tick - first[1]) / (at - first[0])
                    out["left"] = round(max(0.0, (self.ticks - tick) / speed - (now - at)), 1)
            return out


_now: ContextVar[Watch | None] = ContextVar("game_watch", default=None)
_all: dict[str, Watch] = {}


@contextmanager
def watch(name: str) -> Iterator[Watch]:
    mine = _all[name] = Watch()  # a newer test of the same page takes the place of the old one
    token = _now.set(mine)
    try:
        yield mine
    finally:
        _now.reset(token)
        if _all.get(name) is mine:
            del _all[name]


def status(name: str) -> dict[str, Any]:
    w = _all.get(name)
    return w.status() if w else {"running": False}


def run_game(cmd: list[str], sandbox: Path, ticks: int, timeout: float, done: Callable[[], bool]) -> subprocess.CompletedProcess[str] | None:
    """The game with one of our scenarios, which ends with `LUA`. None = `done` said so and the game was closed."""
    if mine := _now.get():
        mine.begin(sandbox, ticks)
    try:
        return run_stoppable(cmd, timeout, done, limit=GAMES)
    finally:
        _remember(sandbox / "script-output" / TICK_FILE)


def _tests_file() -> Path:
    from bp_studio import settings

    return settings.path().with_name("game-tests.log")


def _remember(tick_file: Path) -> None:
    """One line for a game that ran: when it ended and its last known tick. Only on this computer, and never in the way of a test."""
    try:
        tick = int(tick_file.read_text(encoding="utf-8"))
        if tick > 0:
            place = _tests_file()
            place.parent.mkdir(parents=True, exist_ok=True)
            with open(place, "a", encoding="utf-8") as f:  # a line at a time: several programs may test at once
                f.write(f"{time.time():.0f} {tick}\n")
    except (OSError, ValueError):
        pass  # closed before it wrote a tick, or the folder cannot be written


def tests_so_far() -> dict[str, int]:
    """All games of the tests on this computer: how many, and the seconds of game time that passed in them."""
    try:
        lines = _tests_file().read_text(encoding="utf-8").splitlines()
    except OSError:
        return {"games": 0, "seconds": 0}
    ticks = [int(p[1]) for p in map(str.split, lines) if len(p) == 2 and p[1].isdigit()]
    return {"games": len(ticks), "seconds": round(sum(ticks) / 60)}
