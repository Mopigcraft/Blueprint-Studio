"""Make the public copy of Blueprint Studio: the files people get on GitHub, without the history of this repository.

Only what is on the list below goes out. The working notes (docs, reviews, handoffs, settings, saves, the cache) stay
here, and the layouts of other people from Factorio Prints go out without their blueprints: the ranking keeps the
author, the link and the measured numbers, the blueprint itself stays on Factorio Prints.

    python tools/export_public.py <folder of the public repository>

The folder may hold a git repository: its .git stays, everything else is written anew, so a run after a release only
changes what changed. The files in `public/` (README, LICENSE, CHANGELOG) take the place of the ones of this repository.
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Folders that go out whole (but not their caches), and single files
TREES = ["src", "tests", "tools", "rust_vlsi/src", "benchmarks/ranking/versions", "examples"]
FILES = ["pyproject.toml", ".gitignore", "rust_vlsi/Cargo.toml", "rust_vlsi/Cargo.lock",
         "benchmarks/ranking/community/results.json", "benchmarks/ranking/community/tasks.json",
         "benchmarks/ranking/time-quality.json"]
PUBLIC = ROOT / "public"  # README.md, LICENSE, CHANGELOG.md of the public repository
SKIP_PARTS = {"__pycache__", ".pytest_cache", "target"}
SKIP_SUFFIXES = {".pyc", ".log"}


def _people(dst: Path) -> None:
    """The layouts of people, without the blueprints themselves: they belong to their authors."""
    people = json.loads((ROOT / "benchmarks/ranking/people.json").read_text(encoding="utf-8"))
    for p in people:
        p.pop("bp", None)
    out = dst / "benchmarks/ranking/people.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(people, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


def _copy(src: Path, dst: Path) -> None:
    if any(part in SKIP_PARTS or part.endswith(".egg-info") for part in src.parts) or src.suffix in SKIP_SUFFIXES:
        return
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)


def export(dst: Path) -> list[str]:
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
    _people(dst)
    return sorted(str(f.relative_to(dst)).replace("\\", "/") for f in dst.rglob("*") if f.is_file() and ".git" not in f.parts)


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    dst = Path(sys.argv[1]).resolve()
    if dst == ROOT or ROOT in dst.parents:
        sys.exit("The public copy goes to a folder outside this repository.")
    files = export(dst)
    print(f"{len(files)} files in {dst}")


if __name__ == "__main__":
    main()
