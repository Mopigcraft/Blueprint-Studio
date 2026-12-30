"""Finished cells are kept on disk, so the next search starts with them and can look further."""

from __future__ import annotations

from functools import cache
import hashlib
import json
import os
from pathlib import Path
import re
import threading
import time

from bp_studio.flow import check_flow, check_fluids
from bp_studio.models import BeaconStrategy, BlueprintVariant, StudioConfig
from bp_studio.judge import available
from bp_studio.oracle import _detect_io_ports
from bp_studio.simulator import SIM_BIN
from bp_studio.vlsi_bridge import RUST_BIN
from bp_studio.paths import HOME

VERSION = 11  # raise it when the cells should be forgotten for a reason the engine code does not show
MAX_LAYOUTS = 4
STORE = Path(os.environ.get("BP_STUDIO_CELLS") or HOME / "cache" / "cells")  # a measurement gives each run its own, empty folder


def store_folder() -> Path:
    """The cell folder now: BP_STUDIO_CELLS is read again, so a ranking can give every case its own empty one."""
    return Path(os.environ.get("BP_STUDIO_CELLS") or STORE)
SHAPING = (  # the sources that shape cells: when one changes, kept cells may be different now
    "patterns", "cells", "strips", "pieces", "compact", "fold", "trim", "beacons", "planner", "catalog", "layout", "flow",
    "feeders", "sandwich", "chains", "towers", "silo", "loops", "liquefaction", "two_results", "chance", "fluid_pieces", "fluid_rows", "pair_beacons",
    "balance", "rows", "assemble", "vlsi_bridge", "oracle", "simulator", "sim_gates", "judge",
)
FORGET_AFTER_SEC = 30 * 86400  # files of an older engine are removed when they are this old
_KEPT = re.compile(r".*-[0-9a-f]{16}\.json$|.*\.part$")  # the names the store makes


@cache
def engine_tag() -> str:
    """Names the engine that makes cells: `VERSION`, the sources in `SHAPING` and the Rust program. Computed once."""
    digest = hashlib.sha1()
    from bp_studio import __version__

    for name in SHAPING:
        src = Path(__file__).parent / f"{name}.py"
        # the packed helper has no sources: its version names them (it does not change between runs)
        digest.update(src.read_bytes() if src.is_file() else f"{name}@{__version__}".encode())
    for program in (RUST_BIN, *([SIM_BIN] if available() else [])):  # what the simulator let through counts only for that simulator
        try:
            with program.open("rb") as f:
                while chunk := f.read(1 << 20):
                    digest.update(chunk)
        except OSError:
            pass  # a search without the engine has no cells from it either
    return f"v{VERSION}e{digest.hexdigest()[:8]}"


def layout_hash(v: BlueprintVariant) -> str:
    """Names a layout by what is in it: what it is, where, which way, with which recipe and modules."""
    things = sorted((e.name, e.x, e.y, e.direction.value, e.recipe or "", sorted(e.modules.items()), e.io_type or "", e.quality.value) for e in v.entities)
    return hashlib.sha1(json.dumps(things).encode()).hexdigest()[:16]


def works_with_one_lane(v: BlueprintVariant, cfg: StudioConfig) -> bool:
    """Does it run when only one lane of its input belts is filled? A machine in another cell may fill just one.

    Pipes that mix fluids are refused too: the endless source of a test hides them, a factory stops.
    """
    if check_fluids(v.entities):
        return False
    entries: dict[str, list[tuple[int, int]]] = {}
    for p in _detect_io_ports(v, cfg)[0]:
        if p["kind"] == "item":
            entries.setdefault(p["name"], []).append((p["x"], p["y"]))
    return all(check_flow(v.entities, entries, True, lanes)[0] == 1.0 for lanes in ((0,), (1,)))


class CellStore:
    def __init__(self, folder: Path | None = None) -> None:
        self.folder = folder or store_folder()
        self._tidied = False

    def _forget_old(self) -> None:
        """Remove the files of earlier engines that nobody asked for in 30 days. Only files of this folder, made by the store."""
        self._tidied = True
        tag, now = f"-{engine_tag()}-", time.time()
        try:
            for f in self.folder.iterdir():
                try:
                    if f.is_file() and _KEPT.match(f.name) and tag not in f.name and now - f.stat().st_mtime > FORGET_AFTER_SEC:
                        f.unlink()
                except OSError:
                    pass  # in use or gone
        except OSError:
            pass

    def _file(self, cfg: StudioConfig, beacons: BeaconStrategy, tag: str = "") -> Path:
        # Neither the goal of the whole search nor the number of threads changes what a cell looks like
        key = cfg.model_dump(mode="json", exclude={"cpu_workers": True, "time_limit_sec": True, "beacon_strategy": True, "tile_mode": True, "machines": {"furnace"}})
        key["target_items_per_sec"] = round(cfg.target_items_per_sec, 5)
        if not key["stacked"]:
            del key["stacked"]
        if not key["speed_recipes"]:
            del key["speed_recipes"]  # cells kept by older versions stay valid
        else:
            key["speed_recipes"] = sorted(key["speed_recipes"])
        if not key.get("more_products"):
            key.pop("more_products", None)
        if key["headroom"] == 1.0:
            del key["headroom"]
        text = json.dumps([engine_tag(), beacons.value, key, tag], sort_keys=True)
        return self.folder / f"{cfg.target_recipe}-{engine_tag()}-{hashlib.sha1(text.encode()).hexdigest()[:16]}.json"

    def load(self, cfg: StudioConfig, beacons: BeaconStrategy, tag: str = "") -> tuple[list[BlueprintVariant], float | None] | None:
        """Layouts, smallest first, and the rate of the first one in Factorio if it was measured."""
        try:
            data = json.loads(self._file(cfg, beacons, tag).read_text(encoding="utf-8"))
            layouts = [BlueprintVariant.model_validate(v) for v in data["layouts"]]
            good = [v for v in layouts if works_with_one_lane(v, cfg)]
            return good, data["real"] if good[:1] == layouts[:1] else None
        except (OSError, ValueError, KeyError):
            return None

    def save(self, cfg: StudioConfig, beacons: BeaconStrategy, layouts: list[BlueprintVariant], real: float | None, tag: str = "") -> None:
        """`tag` tells apart what the settings do not: rows, for example, are named by their layout."""
        part: Path | None = None
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            if not self._tidied:
                self._forget_old()
            data = {"layouts": [v.model_dump(mode="json") for v in layouts[:MAX_LAYOUTS]], "real": real}
            file = self._file(cfg, beacons, tag)
            part = file.with_name(f"{file.name}.{os.getpid()}.{threading.get_ident()}.part")  # threads may save the same cell
            part.write_text(json.dumps(data), encoding="utf-8")
            part.replace(file)
        except OSError:
            pass  # only a shortcut for the next search
        finally:
            if part is not None:
                part.unlink(missing_ok=True)  # when it was not moved
