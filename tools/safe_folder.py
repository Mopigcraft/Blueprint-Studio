"""May a build tool write a folder anew? It deletes what is there, so only what it can tell apart from someone's own files."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path


def refusal(dst: Path, root: Path, made_before: Callable[[Path], bool]) -> str | None:
    """Why `dst` must not be emptied, or None. `made_before`: does it look like the tool's own earlier result."""
    dst, root, home = dst.resolve(), root.resolve(), Path.home().resolve()
    if dst == root or dst in root.parents:
        return f"{dst} holds this repository."
    if dst == home or dst in home.parents:
        return f"{dst} holds your own files (home folder)."
    if not dst.exists():
        return None
    if not dst.is_dir():
        return f"{dst} is not a folder."
    if all(p.name == ".git" for p in dst.iterdir()) or made_before(dst):
        return None
    return f"{dst} is not empty and was not made by this tool: nothing was deleted. Name an empty folder."
