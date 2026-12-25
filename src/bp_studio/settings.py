"""Settings of the page that stay after the app is closed: one readable file, `settings.json`, next to the `saves` folder.

The page sends all of them after every change. The file can be edited by hand while the page is closed: values that
do not exist are ignored, and a file that cannot be read is put aside instead of being written over.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import threading
import time
from typing import Any

from bp_studio.saves import folder

MAX_BYTES = 200_000
_lock = threading.Lock()


def path() -> Path:
    return Path(os.environ.get("BP_STUDIO_SETTINGS") or folder().parent / "settings.json")


def _read(p: Path) -> str:
    """A file that another program (a virus scanner) holds for a moment is read a little later, not put aside."""
    for _ in range(4):
        try:
            return p.read_text(encoding="utf-8-sig")
        except FileNotFoundError:
            raise
        except OSError:
            time.sleep(0.1)
    return p.read_text(encoding="utf-8-sig")


def load() -> dict[str, Any]:
    p = path()
    with _lock:
        try:
            data = json.loads(_read(p))
            if isinstance(data, dict):
                return data
            raise ValueError("not a set of settings")
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as exc:
            logging.getLogger(__name__).warning("The settings cannot be read (%s): %s", p, exc)
            try:
                p.replace(p.with_suffix(".unreadable.json"))
            except OSError:
                pass
            return {}


def store(data: dict[str, Any]) -> None:
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    if len(text.encode("utf-8")) > MAX_BYTES:
        raise ValueError("too many settings")
    p = path()
    with _lock:
        p.parent.mkdir(parents=True, exist_ok=True)
        new = p.with_suffix(".new")
        new.write_text(text, encoding="utf-8")
        new.replace(p)  # never leaves half a file


def for_page() -> str:
    """The settings as text that is safe inside a script element."""
    return json.dumps({"file": str(path()), "values": load()}, ensure_ascii=False).replace("<", "\\u003c").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
