"""Keeps a search inside its share of the processor, whatever it starts (workers, the Rust engine, test games).

Counting tasks is not enough: a pool of processes loads the processor while it starts, and every test game uses several
threads. Processes inherit the cores of the one that started them, so the limit is set there.

Which cores: the first few stay free for the rest of the computer (on a processor with two kinds of cores they are the
fast ones, and a game wants them). A search takes the next ones in order and goes back to the first ones only when it
wants more than is left. When the last search ends, the process gets all its cores back.

Several programs can search at once (the app, the MCP server, measurements). Each writes down which cores it took, and the
next one takes others: before, all of them sat on the same first ones, and a test game ran at a fifth of its speed.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import threading
import time

import psutil

KEPT_FREE = 4  # logical cores (two fast ones with hyper-threading) left to the rest of the computer


def _usable_cores() -> list[int]:
    me = psutil.Process()
    return sorted(me.cpu_affinity()) if hasattr(me, "cpu_affinity") else []


USABLE = _usable_cores()
_wanted: dict[str, int] = {}  # threads asked for by every search that is running
_lock = threading.Lock()
TAKEN = Path(tempfile.gettempdir()) / "bp-cores"  # one small file for every program that searches now
_mine: list[int] = []  # the cores this process has now


def _taken_by_others() -> dict[int, int]:
    """How many other programs have each core. Files of ended programs are removed."""
    out: dict[int, int] = {}
    for f in TAKEN.glob("*.json"):
        try:
            pid = int(f.stem)
            if pid == os.getpid():
                continue
            said = json.loads(f.read_text(encoding="utf-8"))
            if psutil.Process(pid).create_time() > said["at"] + 1:  # Windows gives numbers of ended processes out again
                raise psutil.NoSuchProcess(pid)
            for c in said["cores"]:
                out[c] = out.get(c, 0) + 1
        except psutil.NoSuchProcess:
            f.unlink(missing_ok=True)
        except (OSError, ValueError, KeyError, TypeError, psutil.Error):
            continue
    return out


def _alone(do: object) -> None:
    """Two programs that start in the same moment must not take the same cores: one after the other. A program that hangs
    here is not waited for, sharing cores is only slower."""
    door = TAKEN / "door"
    for _ in range(100):
        try:
            door.mkdir(parents=True)
            break
        except OSError:
            try:
                if time.time() - door.stat().st_mtime > 5:
                    door.rmdir()
            except OSError:
                pass
            time.sleep(0.02)
    try:
        do()  # type: ignore[operator]
    finally:
        try:
            door.rmdir()
        except OSError:
            pass


def _choose(threads: int) -> list[int]:
    """The usual cores, but first those that no other program has. What this one has already it keeps."""
    order = cores_for(len(USABLE))
    n = len(cores_for(threads))
    rest = len(USABLE) - (KEPT_FREE if len(USABLE) >= 3 * KEPT_FREE else len(USABLE) // 4)  # the kept ones stay the last
    others = _taken_by_others()
    best = sorted(range(len(order)), key=lambda i: (i >= rest, others.get(order[i], 0), order[i] not in _mine, i))[:n]
    return [order[i] for i in sorted(best)]


def _take(threads: int) -> list[int]:
    global _mine
    chosen: list[int] = []

    def do() -> None:
        chosen.extend(_choose(threads))
        (TAKEN / f"{os.getpid()}.json").write_text(json.dumps({"at": time.time(), "cores": chosen}), encoding="utf-8")

    try:
        _alone(do)
    except OSError:  # nowhere to write: as if this were the only program
        chosen = chosen or cores_for(threads)
    _mine = chosen
    return chosen


def _give_back() -> None:
    global _mine
    _mine = []
    try:
        (TAKEN / f"{os.getpid()}.json").unlink(missing_ok=True)
    except OSError:
        pass  # being read just now; the next program sees that this one ended


def cores_for(threads: int, usable: list[int] | None = None) -> list[int]:
    """The cores for this many threads: the first ones stay free, small machines keep a quarter of theirs free."""
    usable = USABLE if usable is None else usable
    if not usable:
        return []
    free = KEPT_FREE if len(usable) >= 3 * KEPT_FREE else len(usable) // 4
    order = usable[free:] + usable[:free]  # the free ones come last: only a search wanting everything gets them
    return order[: max(1, min(threads, len(order)))]


def _apply(cores: list[int]) -> None:
    me = psutil.Process()
    me.cpu_affinity(cores)  # first, so that anything started meanwhile already inherits it
    for p in me.children(recursive=True):
        try:
            p.cpu_affinity(cores)
        except psutil.Error:
            pass  # ended meanwhile


def limit_cores(threads: int, owner: str = "") -> list[int]:
    """Use only `threads` logical cores from now on, also for what is already running.

    Several searches can run: `owner` names the search, and the one that wants the most threads decides.
    """
    if not USABLE:
        return []
    with _lock:
        _wanted[owner] = threads
        cores = _take(max(_wanted.values()))
        _apply(cores)
    return cores


def release_cores(owner: str = "") -> None:
    """A search has ended. When it was the last one, all cores of the process come back."""
    if not USABLE:
        return
    with _lock:
        if _wanted.pop(owner, None) is not None:
            if _wanted:
                _apply(_take(max(_wanted.values())))
            else:
                _give_back()
                _apply(USABLE)
