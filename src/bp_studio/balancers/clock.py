"""How long one job of the builder may take, looked at from inside the long calculations.

Without a limit set (the default, and everywhere outside the builder) `left` and `check` do nothing.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
import time

_end: float | None = None


class Slow(Exception):
    """The job has had its time."""


@contextmanager
def limit(seconds: float | None) -> Iterator[None]:
    """`None`: no limit, also inside another one (something found is examined in peace)."""
    global _end
    before, _end = _end, None if seconds is None else time.monotonic() + seconds
    try:
        yield
    finally:
        _end = before


def check() -> None:
    if _end is not None and time.monotonic() >= _end:
        raise Slow


def left(seconds: float) -> float:
    """So many seconds for the next step, or what is left when that is less."""
    check()
    return seconds if _end is None else min(seconds, _end - time.monotonic())
