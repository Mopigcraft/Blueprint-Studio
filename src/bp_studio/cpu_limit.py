"""Keeps a search inside its share of the processor, whatever it starts (workers, the Rust engine, test games).

Counting tasks is not enough: a pool of processes loads the processor while it starts, and every test game uses several
threads. Processes inherit the cores of the one that started them, so the limit is set there.

Which cores: the first few stay free for the rest of the computer (on a processor with two kinds of cores they are the
fast ones, and a game wants them). A search takes the next ones in order and goes back to the first ones only when it
wants more than is left. When the last search ends, the process gets all its cores back.
"""

from __future__ import annotations

import threading

import psutil

KEPT_FREE = 4  # logical cores (two fast ones with hyper-threading) left to the rest of the computer


def _usable_cores() -> list[int]:
    me = psutil.Process()
    return sorted(me.cpu_affinity()) if hasattr(me, "cpu_affinity") else []


USABLE = _usable_cores()
_wanted: dict[str, int] = {}  # threads asked for by every search that is running
_lock = threading.Lock()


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
        cores = cores_for(max(_wanted.values()))
        _apply(cores)
    return cores


def release_cores(owner: str = "") -> None:
    """A search has ended. When it was the last one, all cores of the process come back."""
    if not USABLE:
        return
    with _lock:
        if _wanted.pop(owner, None) is not None:
            _apply(cores_for(max(_wanted.values())) if _wanted else USABLE)
