"""Runs a program that the user may want to stop: Stop must end it within a moment, not when it is done."""

from __future__ import annotations

from collections.abc import Callable
import subprocess
import threading
import time
from typing import Any

import psutil

POLL_SEC = 0.2  # how often `stop` is asked
# Games of Factorio at the same time, for the whole program: five cells measured at once plus a click on "Measure in Factorio"
# fit; ten clicks would start ten games and fill the memory (review 2026-12-19, point 9)
GAMES = threading.BoundedSemaphore(6)


class Stopped(RuntimeError):
    """The user stopped the search while a measurement was running. A RuntimeError, so that callers of measurements already cope."""


def kill_tree(proc: subprocess.Popen[Any]) -> None:
    """End the program and everything it started, then collect it so that no pipe or handle is left."""
    try:
        for child in psutil.Process(proc.pid).children(recursive=True):
            try:
                child.kill()
            except psutil.Error:
                pass
    except psutil.Error:
        pass  # it is gone already
    try:
        proc.kill()
    except OSError:
        pass
    try:
        proc.communicate(timeout=5.0)  # empties the pipes and waits for the end
    except (subprocess.TimeoutExpired, OSError, ValueError):
        pass


def remove_dir(path: Any, tries: int = 10, pause: float = 0.3) -> bool:
    """Remove a folder of our own. Windows lets go of the files of an ended program a moment later: try again a few times.

    True = gone. A folder that cannot be removed is left; `clean_old_temp` takes it at the next start."""
    import shutil
    from pathlib import Path

    folder = Path(path)
    for _ in range(tries):
        shutil.rmtree(folder, ignore_errors=True)
        if not folder.exists():
            return True
        time.sleep(pause)
    return False


TEMP_PREFIXES = ("bp_oracle_", "bp_rivals_", "bp-rank-", "bp-curve-", "bp_save_", "bp-tune-")
TEMP_OLD_SEC = 6 * 3600  # older than any measurement: nothing uses it any more


def clean_old_temp() -> int:
    """Remove our temporary folders left by earlier runs (a killed program, a file Windows held). How many went."""
    import tempfile
    from pathlib import Path

    gone = 0
    now = time.time()
    for p in Path(tempfile.gettempdir()).iterdir():
        try:
            if p.is_dir() and p.name.startswith(TEMP_PREFIXES) and now - p.stat().st_mtime > TEMP_OLD_SEC:
                gone += remove_dir(p, tries=2, pause=0.1)
        except OSError:
            continue
    return gone


def run_stoppable(
    cmd: list[str], timeout: float, stop: Callable[[], bool] | None = None, input: str | None = None,
    limit: threading.BoundedSemaphore | None = None, **kwargs: Any
) -> subprocess.CompletedProcess[str] | None:
    """Like `subprocess.run` with text output captured. None = `stop` said so and the program was killed.

    Output is read all the time, so a lot of it cannot block the program. Too slow: the program is killed and
    `subprocess.TimeoutExpired` is raised, as `subprocess.run` does.
    """
    if stop is not None and stop():
        return None
    if limit is not None:
        # Wait for a free place, and still listen to Stop meanwhile
        while not limit.acquire(timeout=POLL_SEC):
            if stop is not None and stop():
                return None
        try:
            return run_stoppable(cmd, timeout, stop, input, **kwargs)
        finally:
            limit.release()
    proc = subprocess.Popen(
        cmd, stdin=subprocess.PIPE if input is not None else None, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", errors="replace", **kwargs
    )
    end = time.monotonic() + timeout
    try:
        sent = input
        while True:
            try:
                out, err = proc.communicate(sent, timeout=max(0.01, min(POLL_SEC, end - time.monotonic())))
                return subprocess.CompletedProcess(cmd, proc.returncode, out, err)
            except subprocess.TimeoutExpired:
                sent = None  # it is written already
                if stop is not None and stop():
                    kill_tree(proc)
                    return None
                if time.monotonic() >= end:
                    kill_tree(proc)
                    raise subprocess.TimeoutExpired(cmd, timeout) from None
    except BaseException:
        if proc.poll() is None:
            kill_tree(proc)
        raise
