"""Where the program finds its files (1.0.0). Run from the code, everything stays in the repository as before. As the
packed helper (PyInstaller), the files that come with it are read from the package, and what the program writes (saves,
settings, remembered cells, the ranking) goes to a folder of the user: BP_STUDIO_HOME, else %LOCALAPPDATA%/Blueprint Studio."""

from __future__ import annotations

import os
from pathlib import Path
import sys

FROZEN = bool(getattr(sys, "frozen", False))
CODE = Path(__file__).resolve().parents[2]  # the repository, when run from the code
BUNDLE = Path(getattr(sys, "_MEIPASS", CODE))  # files that come with the program (read only)
_local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share")
HOME = Path(os.environ.get("BP_STUDIO_HOME") or (_local / "Blueprint Studio" if FROZEN else CODE))
SIMULATOR = BUNDLE / "factorio-sim.exe" if FROZEN else CODE / "rust_sim" / "target" / "release" / "factorio-sim.exe"
ENGINE = BUNDLE / "factorio-vlsi.exe" if FROZEN else CODE / "rust_vlsi" / "target" / "release" / "factorio-vlsi.exe"
