"""Pack the helper for Windows (1.0.0): one folder with BlueprintStudio.exe, zipped for GitHub Releases.

    python tools/build_helper.py [out_dir]          # needs PyInstaller and the built engine (cargo build --release)

The package holds the program, the page, the words, the engine and the measured ranking results (people's layouts without
their blueprints, as in the public repository). No game files: icons and recipes come from the player's own Factorio.
Writes out_dir/BlueprintStudio/ and out_dir/BlueprintStudio-<version>-windows.zip.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / "src" / "bp_studio"
ENGINE = ROOT / "rust_vlsi" / "target" / "release" / "factorio-vlsi.exe"
RANKING = ROOT / "benchmarks" / "ranking"
sys.path.insert(0, str(ROOT / "src"))


def _ranking(into: Path) -> None:
    """The measured results that come with the helper; people's layouts keep their numbers and links, not blueprints."""
    for rel in ("versions", "community/results.json", "community/tasks.json", "time-quality.json"):
        src = RANKING / rel
        if src.is_dir():
            shutil.copytree(src, into / rel)
        elif src.is_file():
            (into / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, into / rel)
    people = RANKING / "people.json"
    if people.is_file():
        data = json.loads(people.read_text(encoding="utf-8"))
        rows = data if isinstance(data, list) else data.get("people", data)
        for row in rows if isinstance(rows, list) else []:
            if isinstance(row, dict):
                row.pop("bp", None)
        (into / "people.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


VERSION_INFO = """VSVersionInfo(
  ffi=FixedFileInfo(filevers={nums}, prodvers={nums}, mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[StringFileInfo([StringTable('040904B0', [
    StringStruct('CompanyName', 'Blueprint Studio (open source)'),
    StringStruct('FileDescription', 'Blueprint Studio helper for Factorio'),
    StringStruct('FileVersion', '{version}'),
    StringStruct('InternalName', 'BlueprintStudio'),
    StringStruct('LegalCopyright', 'AGPL-3.0, github.com/Mopigcraft/Blueprint-Studio'),
    StringStruct('OriginalFilename', 'BlueprintStudio.exe'),
    StringStruct('ProductName', 'Blueprint Studio'),
    StringStruct('ProductVersion', '{version}')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])]
)"""


def build(out: Path) -> Path:
    from bp_studio import __version__

    if not ENGINE.is_file():
        sys.exit(f"Build the engine first: cd rust_vlsi && cargo build --release ({ENGINE} is missing)")
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        _ranking(tmp / "ranking")
        # Name, version and author in the file's properties: an unsigned program without them looks more suspicious
        nums = tuple(int(x) for x in (__version__.split(".") + ["0", "0", "0"])[:4])
        (tmp / "version.txt").write_text(VERSION_INFO.format(nums=nums, version=__version__), encoding="utf-8")
        sep = os.pathsep
        data = [(PKG / "static", "bp_studio/static"), (PKG / "rival_control.lua", "bp_studio"), (tmp / "ranking", "benchmarks/ranking")]
        if (PKG / "words").is_dir():
            data.append((PKG / "words", "bp_studio/words"))
        args = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--name", "BlueprintStudio", "--console", "--noupx",
                "--version-file", str(tmp / "version.txt"),
                "--distpath", str(out), "--workpath", str(tmp / "work"), "--specpath", str(tmp),
                "--paths", str(ROOT / "src"), "--collect-data", "draftsman", "--collect-submodules", "uvicorn",
                "--collect-submodules", "bp_studio", "--collect-binaries", "ortools", "--add-binary", f"{ENGINE}{sep}."]
        for src, dst in data:
            args += ["--add-data", f"{src}{sep}{dst}"]
        subprocess.run(args + [str(PKG / "helper.py")], check=True, cwd=ROOT)
    folder = out / "BlueprintStudio"
    zipped = shutil.make_archive(str(out / f"BlueprintStudio-{__version__}-windows"), "zip", out, "BlueprintStudio")
    size = sum(p.stat().st_size for p in folder.rglob("*") if p.is_file()) / 1e6
    print(f"Helper: {folder} ({size:.0f} MB), {zipped} ({Path(zipped).stat().st_size / 1e6:.0f} MB)")
    return folder


if __name__ == "__main__":
    build(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "dist")
