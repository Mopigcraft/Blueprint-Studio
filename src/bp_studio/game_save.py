"""What is already unlocked in a saved game, read from a copy of it.

Only the game itself can read its saves. A copy of the save and of the mods goes into a folder of its own, the game opens it
there without a window, answers one question and is ended. The saves, mods and settings of the user are only read.
"""

from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import struct
import subprocess
import tempfile
import threading
import time
from typing import Any

from bp_studio.catalog import RECIPES, RESEARCH
from bp_studio.oracle import find_factorio_exe
from bp_studio.procs import kill_tree, remove_dir

OPEN_SEC = 240.0  # many mods take a minute or two
_one = threading.Lock()  # the game takes a few GB of memory

QUESTION = """/silent-command local f = game.forces.player
local on = {}
for name, r in pairs(f.recipes) do if r.enabled then on[#on + 1] = name end end
rcon.print(helpers.table_to_json({recipes = on, hand = f.inserter_stack_size_bonus, bulk = f.bulk_inserter_capacity_bonus, belt = f.belt_stack_size_bonus}))"""


class SaveError(RuntimeError):
    """`code` goes to the page, which has the words for it."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(detail or code)
        self.code = code


def user_folder() -> Path:
    return Path(os.environ.get("FACTORIO_USER_DIR") or Path(os.environ.get("APPDATA", "")) / "Factorio")


def saved_games() -> list[dict[str, Any]]:
    """Newest first."""
    found = []
    for p in (user_folder() / "saves").glob("*.zip"):
        try:
            found.append((p.stat().st_mtime, p.stem))
        except OSError:
            continue  # the game is just replacing it
    return [{"name": name, "time": datetime.fromtimestamp(t).isoformat(timespec="minutes")} for t, name in sorted(found, reverse=True)]


class Rcon:
    """Remote console of the game (Source RCON), as much as one question needs."""

    def __init__(self, port: int, password: str) -> None:
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=30)
        if self.ask(password, kind=3)[0] == -1:
            raise SaveError("gs_failed", "the console refused the password")

    def ask(self, text: str, kind: int = 2) -> tuple[int, str]:
        data = struct.pack("<ii", 7, kind) + text.encode("utf-8") + b"\0\0"
        self.sock.sendall(struct.pack("<i", len(data)) + data)
        body = self._take(struct.unpack("<i", self._take(4))[0])
        return struct.unpack("<i", body[:4])[0], body[8:-2].decode("utf-8", "replace")

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass

    def _take(self, n: int) -> bytes:
        got = b""
        while len(got) < n:
            part = self.sock.recv(n - len(got))
            if not part:
                raise ConnectionError("the game closed the console")
            got += part
        return got


def _free_port(kind: socket.SocketKind) -> int:
    with socket.socket(socket.AF_INET, kind) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _copy_mods(src: Path, dst: Path) -> None:
    """The user's mods for the copy of the game, without copying gigabytes: mod archives get a hard link (a second name for
    the same file, instant and without space; the game only reads them), everything else a real copy, so that what the game
    writes (mod-list.json, mod-settings.dat) never reaches the user's folder. Another drive: a copy as before."""
    dst.mkdir(parents=True, exist_ok=True)
    for f in src.iterdir():
        target = dst / f.name
        if f.is_dir():
            shutil.copytree(f, target)
        elif f.suffix.lower() == ".zip":
            try:
                os.link(f, target)
            except OSError:
                shutil.copy2(f, target)
        else:
            shutil.copy2(f, target)


def _question(save: Path, exe: Path) -> dict[str, Any]:
    work = Path(tempfile.mkdtemp(prefix="bp_save_"))
    proc: subprocess.Popen[Any] | None = None
    console: Rcon | None = None
    try:
        mods = user_folder() / "mods"
        if mods.is_dir():
            _copy_mods(mods, work / "mods")
        else:
            (work / "mods").mkdir()
        shutil.copy2(save, work / "copy.zip")
        (work / "config.ini").write_text(f"[path]\nread-data=__PATH__executable__/../../data\nwrite-data={work.as_posix()}\n", encoding="utf-8")
        settings = {"name": "copy", "description": "", "visibility": {"public": False, "lan": False}, "require_user_verification": False, "auto_pause": False, "autosave_interval": 100000}
        (work / "server.json").write_text(json.dumps(settings), encoding="utf-8")
        port, password = _free_port(socket.SOCK_STREAM), secrets.token_hex(12)
        with open(work / "out.txt", "wb") as out:
            proc = subprocess.Popen(
                [str(exe), "--config", str(work / "config.ini"), "--mod-directory", str(work / "mods"), "--start-server", str(work / "copy.zip"),
                 "--server-settings", str(work / "server.json"), "--bind", f"127.0.0.1:{_free_port(socket.SOCK_DGRAM)}", "--rcon-bind", f"127.0.0.1:{port}", "--rcon-password", password],
                stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )  # fmt: skip
            end = time.monotonic() + OPEN_SEC
            while True:
                if proc.poll() is not None:
                    raise SaveError("gs_failed", (work / "out.txt").read_text(encoding="utf-8", errors="replace")[-600:])
                if time.monotonic() > end:
                    raise SaveError("gs_slow")
                try:
                    console = Rcon(port, password)
                    break
                except OSError:
                    time.sleep(0.5)
            for _ in range(3):  # the first command in a save only brings a warning about achievements
                answer = console.ask(QUESTION)[1].strip()
                if answer.startswith("{"):
                    return dict(json.loads(answer))
            raise SaveError("gs_failed", answer[:300])
    except (OSError, ValueError) as exc:
        raise SaveError("gs_failed", str(exc)) from exc
    finally:
        if console is not None:
            console.close()
        if proc is not None:
            kill_tree(proc)
        remove_dir(work)


BELT_ORDER = ["turbo-transport-belt", "express-transport-belt", "fast-transport-belt", "transport-belt"]


def equipment(answer: dict[str, Any]) -> dict[str, Any]:
    """The best equipment that is unlocked. Of belts and inserters the best pair whose bonuses are researched, too: the plan and the
    test count with them (`catalog.research_of`), so with less the factory would be slower in that game."""
    on = set(answer["recipes"])
    hand, bulk, belt_stack = (int(answer.get(k) or 0) for k in ("hand", "bulk", "belt"))

    def best(*names: str) -> str:
        return next((n for n in names if n in on), names[-1])

    def covered(stage: str) -> bool:
        r = RESEARCH[stage]
        return hand >= r.stack and bulk >= r.bulk and belt_stack >= r.belt_stack

    belts = [b for b in BELT_ORDER if b in on] or ["transport-belt"]
    pairs = [("stack-inserter", b, "space") for b in belts] + [("bulk-inserter", b, "green" if b in BELT_ORDER[2:] else "blue") for b in belts]
    inserter, belt = next(((i, b) for i, b, stage in pairs if i in on and covered(stage)), (best("fast-inserter", "inserter"), belts[0]))
    tier = next((t for t in (3, 2, 1) if {f"productivity-module{'' if t == 1 else f'-{t}'}", f"speed-module{'' if t == 1 else f'-{t}'}"} <= on), 0)
    if tier > 1 and "beacon" not in on:
        tier = 1
    return {
        "gear": {
            "selModulePreset": {3: "max_prod_speed_beacons", 2: "midgame_tier2", 1: "nauvis_tier1", 0: "none"}[tier],
            "selMachElec": best("electromagnetic-plant", "assembling-machine-3", "assembling-machine-2"),
            "selMachMetal": best("foundry", "electric-furnace"),
            "selMachChem": best("cryogenic-plant", "chemical-plant"),
            "selMachAsm": best("assembling-machine-3", "assembling-machine-2", "assembling-machine-1"),
            "selBelt": belt,
            "selInserter": inserter,
            "selPole": "auto_substation" if "substation" in on else best("medium-electric-pole", "small-electric-pole"),
            "selFurnace": best("electric-furnace", "steel-furnace", "stone-furnace"),
        },
        "recipes": sorted(n for n in RECIPES if n in on),
        "bonus": {"hand": hand, "bulk": bulk, "belt": belt_stack},
        "held_back": next((i for i in ("stack-inserter", "bulk-inserter") if i in on and i != inserter and inserter != "stack-inserter"), None),
    }


def read(name: str) -> dict[str, Any]:
    exe = find_factorio_exe()
    if exe is None:
        raise SaveError("gs_no_game")
    if name not in {g["name"] for g in saved_games()}:  # never a path from outside
        raise SaveError("gs_gone")
    if not _one.acquire(blocking=False):
        raise SaveError("gs_busy")
    try:
        return {"save": name, **equipment(_question(user_folder() / "saves" / f"{name}.zip", exe))}
    finally:
        _one.release()
