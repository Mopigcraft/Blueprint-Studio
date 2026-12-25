"""What long tests are doing, written down as they go, for a page that shows them live (`watch/` in the private repository).

Every run is one file of lines in a common folder outside the repository, so the runs of every working copy are seen
together. Nothing is written unless that folder is there (the page makes it), and nothing here may ever stop or slow a
test: a line that cannot be written is left out.

    with progress.Run("suite", "Fixed tasks 1.4.0", [{"id": "plastic", "name": "Plastic"}]) as run:
        run.begin("plastic")
        run.end("plastic", "passed", real=2.1)
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any

FOLDER = Path(os.environ.get("BP_STUDIO_RUNS") or Path.home() / ".blueprint-studio-runs")


class Run:
    """States of an item: passed, failed, skipped. A run without an end line whose process is gone was cut short."""

    def __init__(self, kind: str, title: str, items: list[dict[str, Any]], parts: int = 1, **about: Any) -> None:
        self._lock = threading.Lock()
        self._path: Path | None = None
        self._over = False
        if not FOLDER.is_dir():
            return
        self._path = FOLDER / f"{time.time():.3f}-{os.getpid()}.jsonl"
        self._write({"do": "start", "kind": kind, "title": title, "parts": parts, "pid": os.getpid(), "folder": str(Path.cwd()), "items": items, **about})

    def _write(self, line: dict[str, Any]) -> None:
        if self._path is None:
            return
        try:
            with self._lock, open(self._path, "a", encoding="utf-8") as f:
                f.write(json.dumps({"at": round(time.time(), 2), **line}, ensure_ascii=False, default=str) + "\n")
        except (OSError, ValueError):
            pass

    def begin(self, item: str) -> None:
        self._write({"do": "begin", "id": item})

    def end(self, item: str, state: str, **found: Any) -> None:
        self._write({"do": "end", "id": item, "state": state, **found})

    def say(self, item: str, text: str) -> None:
        """What an item is doing right now, in a line."""
        self._write({"do": "say", "id": item, "text": text})

    def finish(self, state: str = "") -> None:
        """`state`: "stopped" when it did not run to its end."""
        if not self._over:
            self._over = True
            self._write({"do": "finish", "state": state})

    def __enter__(self) -> Run:
        return self

    def __exit__(self, kind: object, *_: object) -> None:
        self.finish("stopped" if kind else "")
