"""Pack the helper for Windows (1.0.0): one folder with BlueprintStudio.exe, zipped for GitHub Releases.

    python tools/build_helper.py [out_dir]          # needs PyInstaller and the built engine (cargo build --release)

The package holds the program, the page, the words and the engine. No game files: icons and recipes come from the player's own Factorio.
Writes out_dir/BlueprintStudio/, out_dir/BlueprintStudio-<version>-windows.zip, the same program as an extension for AI
assistants (blueprint-studio-mcp-<version>-windows.mcpb: Claude Desktop installs it with a double click) and server.json, its
entry for the registry of MCP servers.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / "src" / "bp_studio"
ENGINE = ROOT / "rust_vlsi" / "target" / "release" / "factorio-vlsi.exe"
SIMULATOR = ROOT / "rust_sim" / "target" / "release" / "factorio-sim.exe"
sys.path.insert(0, str(ROOT / "src"))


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


REPO = "https://github.com/Mopigcraft/Blueprint-Studio"
MCP_NAME = "io.github.Mopigcraft/blueprint-studio"  # the registry lets only the owner of the GitHub account use this prefix
MCP_SAYS = "Design Factorio 2.1 + Space Age blueprints, malls and power plants, and test them in the game."  # at most 100 letters


def manifest(version: str) -> dict:
    """What the extension says about itself (MCPB 0.3)."""
    from bp_studio.mcp_tools import TOOLS

    program = "BlueprintStudio/BlueprintStudio.exe"
    return {
        "manifest_version": "0.3", "name": "blueprint-studio", "display_name": "Blueprint Studio for Factorio", "version": version, "description": MCP_SAYS,
        "author": {"name": "Mopigcraft", "url": "https://github.com/Mopigcraft"}, "repository": {"type": "git", "url": REPO + ".git"},
        "homepage": "https://mopigcraft.github.io/Blueprint-Studio/", "documentation": REPO + "/blob/main/docs/mcp.md", "support": REPO + "/issues",
        "server": {"type": "binary", "entry_point": program, "mcp_config": {"command": "${__dirname}/" + program, "args": ["mcp"], "env": {}}},
        "tools": [{"name": t["name"], "description": t["title"]} for t in TOOLS],
        "keywords": ["factorio", "blueprint", "space-age", "games"], "license": "AGPL-3.0", "compatibility": {"platforms": ["win32"]},
    }


def registry_entry(version: str, sha256: str) -> dict:
    return {
        "$schema": "https://static.modelcontextprotocol.io/schemas/2025-12-11/server.schema.json", "name": MCP_NAME, "title": "Blueprint Studio for Factorio",
        "description": MCP_SAYS, "version": version, "websiteUrl": "https://mopigcraft.github.io/Blueprint-Studio/", "repository": {"url": REPO, "source": "github"},
        "packages": [{"registryType": "mcpb", "identifier": f"{REPO}/releases/download/v{version}/blueprint-studio-mcp-{version}-windows.mcpb", "version": version,
                      "fileSha256": sha256, "transport": {"type": "stdio"}}],
    }


def extension(out: Path, version: str) -> Path:
    """The packed program with its manifest, and the entry for the registry."""
    made = out / f"blueprint-studio-mcp-{version}-windows.mcpb"
    with zipfile.ZipFile(made, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json", json.dumps(manifest(version), indent=2))
        for p in sorted((out / "BlueprintStudio").rglob("*")):
            if p.is_file():
                z.write(p, p.relative_to(out).as_posix())
    (out / "server.json").write_text(json.dumps(registry_entry(version, hashlib.sha256(made.read_bytes()).hexdigest()), indent=2), encoding="utf-8")
    return made


def starts(folder: Path) -> None:
    """The finished program is started once, with saves of its own, and must answer: 1.6.1 went out and did not start."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        env = {**os.environ, "BP_STUDIO_PORT": str(port), "BP_STUDIO_SAVES": f"{tmp}/saves", "BP_STUDIO_SETTINGS": f"{tmp}/settings.json", "BP_STUDIO_CELLS": f"{tmp}/cells",
               "BROWSER": "where.exe %s"}  # no page is opened
        env.pop("PYTHONPATH", None)
        with open(Path(tmp) / "said.txt", "w+", encoding="utf-8", errors="replace") as said:
            p = subprocess.Popen([str(folder / "BlueprintStudio.exe")], env=env, stdin=subprocess.DEVNULL, stdout=said, stderr=subprocess.STDOUT)
            try:
                for _ in range(90):
                    try:
                        for page in ("api/boot", "api/balancers/options"):
                            with urllib.request.urlopen(f"http://127.0.0.1:{port}/{page}", timeout=10) as r:
                                json.load(r)
                        print("The finished program starts and answers")
                        return
                    except OSError:
                        if p.poll() is not None:
                            break
                        time.sleep(1)
                said.seek(0)
                sys.exit(f"The finished program does not start:\n{said.read()[-3000:]}")
            finally:
                p.kill()
                p.wait()


def build(out: Path) -> Path:
    from bp_studio import __version__

    if not ENGINE.is_file():
        sys.exit(f"Build the engine first: cd rust_vlsi && cargo build --release ({ENGINE} is missing)")
    if not SIMULATOR.is_file():
        sys.exit(f"Build the simulator first: cd rust_sim && cargo build --release ({SIMULATOR} is missing)")
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        # Name, version and author in the file's properties: an unsigned program without them looks more suspicious
        nums = tuple(int(x) for x in (__version__.split(".") + ["0", "0", "0"])[:4])
        (tmp / "version.txt").write_text(VERSION_INFO.format(nums=nums, version=__version__), encoding="utf-8")
        sep = os.pathsep
        data = [(PKG / "static", "bp_studio/static"), (PKG / "rival_control.lua", "bp_studio"), (PKG / "solar_tiles.json", "bp_studio"), *((PKG / "balancers" / name, "bp_studio/balancers") for name in ("base.json", "known.json"))]
        if (PKG / "words").is_dir():
            data.append((PKG / "words", "bp_studio/words"))
        args = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--name", "BlueprintStudio", "--console", "--noupx",
                "--version-file", str(tmp / "version.txt"),
                "--distpath", str(out), "--workpath", str(tmp / "work"), "--specpath", str(tmp),
                "--paths", str(ROOT / "src"), "--collect-data", "draftsman", "--collect-submodules", "uvicorn",
                "--collect-submodules", "bp_studio",
                "--collect-submodules", "attr", "--collect-submodules", "attrs",  # from 26.2 they are imported only when used, which PyInstaller does not see
                "--collect-binaries", "ortools", "--add-binary", f"{ENGINE}{sep}.", "--add-binary", f"{SIMULATOR}{sep}."]
        for src, dst in data:
            args += ["--add-data", f"{src}{sep}{dst}"]
        subprocess.run(args + [str(PKG / "helper.py")], check=True, cwd=ROOT)
    folder = out / "BlueprintStudio"
    starts(folder)
    zipped = shutil.make_archive(str(out / f"BlueprintStudio-{__version__}-windows"), "zip", out, "BlueprintStudio")
    print(f"For AI assistants: {extension(out, __version__)}")
    size = sum(p.stat().st_size for p in folder.rglob("*") if p.is_file()) / 1e6
    print(f"Helper: {folder} ({size:.0f} MB), {zipped} ({Path(zipped).stat().st_size / 1e6:.0f} MB)")
    return folder


if __name__ == "__main__":
    build(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "dist")
