"""Make the public copy of Blueprint Studio: the files people get on GitHub, without the history of this repository.

Only what is on the list below goes out. The working notes (docs, reviews, handoffs, settings, saves, the cache) stay
here, and so does the old ranking against other people's layouts (from 1.1 the program is measured on its own fixed
tasks, `benchmarks/suite`).

    python tools/export_public.py <folder of the public repository>

The folder may hold a git repository: its .git stays, everything else is written anew, so a run after a release only
changes what changed. The files in `public/` (README, LICENSE, CHANGELOG) take the place of the ones of this repository.
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

from safe_folder import refusal

ROOT = Path(__file__).resolve().parents[1]

# Folders that go out whole (but not their caches), and single files
TREES = ["src", "tests", "tools", "rust_vlsi/src", "rust_sim/src", "benchmarks/sim", "benchmarks/suite", "examples", "web", "screenshots"]
FILES = ["pyproject.toml", ".gitignore", "rust_vlsi/Cargo.toml", "rust_vlsi/Cargo.lock", "rust_sim/Cargo.toml", "rust_sim/Cargo.lock", "docs/mcp.md"]
# These need the layouts of other people, or the live page of the tests (`watch/`), which stay here
SKIP_FILES = {"tests/test_ranking.py", "tests/test_own.py", "tests/data/own-entries.json", "tests/test_watch.py"}
PUBLIC = ROOT / "public"  # README.md, LICENSE, CHANGELOG.md of the public repository
SKIP_PARTS = {"__pycache__", ".pytest_cache", "target"}
SKIP_SUFFIXES = {".pyc", ".log"}


def _copy(src: Path, dst: Path) -> None:
    if str(src.relative_to(ROOT)).replace("\\", "/") in SKIP_FILES:
        return
    if any(part in SKIP_PARTS or part.endswith(".egg-info") for part in src.parts) or src.suffix in SKIP_SUFFIXES:
        return
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)


def _made_before(dst: Path) -> bool:
    """A repository or an earlier public copy, never a working copy of this project (it has notes that stay here)."""
    if (dst / "HANDOFF_CLAUDE.md").exists() or (dst / ".git").is_file():
        return False
    return (dst / ".git").is_dir() or (dst / "src" / "bp_studio" / "__init__.py").is_file()


def export(dst: Path) -> list[str]:
    why = refusal(dst, ROOT, _made_before)
    if why or ROOT in dst.resolve().parents:
        sys.exit(why or "The public copy goes to a folder outside this repository.")
    dst.mkdir(parents=True, exist_ok=True)
    for child in dst.iterdir():  # a clean tree, the git repository stays
        if child.name == ".git":
            continue
        shutil.rmtree(child) if child.is_dir() else child.unlink()
    for tree in TREES:
        for f in (ROOT / tree).rglob("*"):
            if f.is_file():
                _copy(f, dst / f.relative_to(ROOT))
    for name in FILES:
        _copy(ROOT / name, dst / name)
    for f in PUBLIC.rglob("*"):  # README, LICENSE, CHANGELOG and .github/workflows
        if f.is_file():
            _copy(f, dst / f.relative_to(PUBLIC))
    return sorted(str(f.relative_to(dst)).replace("\\", "/") for f in dst.rglob("*") if f.is_file() and ".git" not in f.parts)


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    dst = Path(sys.argv[1]).resolve()
    files = export(dst)
    print(f"{len(files)} files in {dst}")


if __name__ == "__main__":
    main()
