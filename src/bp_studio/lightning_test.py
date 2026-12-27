"""Lightning plants in the real game, on Fulgora itself.

The same scenario as `power_test`, changed in one thing: all plants stand on the one Fulgora of the game, far apart, each
with its own load. So one run measures several sizes and loads under the same storms.
"""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
from typing import Any

from bp_studio import game_clock
from bp_studio.game_clock import run_game
from bp_studio.oracle import _settled, _to_lua_value, find_factorio_exe
from bp_studio.power_plants import PowerPlant, blueprint_of
from bp_studio.power_test import _CONTROL, _MOD_DATA
from bp_studio.procs import remove_dir

DAY = 180 * 60  # ticks of a day on Fulgora
APART = 640  # tiles between two plants: no attractor reaches the lightning of another


def _control(warm: int, measure: int) -> str:
    text = _CONTROL
    for old, new in (
        ("local ox, oy = -math.floor(p.width / 2), -math.floor(p.height / 2)", "local ox, oy = p.at - math.floor(p.width / 2), -math.floor(p.height / 2)"),
        ("request_to_generate_chunks({0, 0},", "request_to_generate_chunks({p.at, 0},"),
        ("surf.find_entities()) do", "surf.find_entities({{p.at - 300, -300}, {p.at + 300, 300}})) do"),
        ("position = {0, 0}, build_mode", "position = {p.at, 0}, build_mode"),
    ):
        assert old in text, old
        text = text.replace(old, new)
    return text % {"warm": warm, "measure": measure, "kick": 0} + game_clock.LUA


def measure(plants: list[PowerPlant], loads_mw: list[float], warm_days: int = 2, days: int = 8, timeout_sec: float = 600.0) -> list[dict[str, Any]]:
    """Per plant: megawatts that reached its load, their share of the load, and the worst moment (1 = never short)."""
    exe = find_factorio_exe()
    if exe is None:
        raise RuntimeError("Factorio.exe not found on this machine.")
    warm, ticks = warm_days * DAY, days * DAY
    payload = [
        {"width": p.variant.tile_width, "height": p.variant.tile_height, "watts": load * 1e6, "ports": [], "at": i * APART,
         "blueprint": blueprint_of(p), "count": len(p.variant.entities), "planet": "fulgora", "grid": False}
        for i, (p, load) in enumerate(zip(plants, loads_mw, strict=True))
    ]
    sandbox = Path(tempfile.mkdtemp(prefix="bp_oracle_"))
    try:
        mod = sandbox / "mods" / "bp-load"
        mod.mkdir(parents=True)
        names = ("base", "elevated-rails", "quality", "space-age", "bp-load")
        (sandbox / "mods" / "mod-list.json").write_text(json.dumps({"mods": [{"name": n, "enabled": True} for n in names]}), encoding="utf-8")
        info = {"name": "bp-load", "version": "1.0.0", "title": "load", "author": "bp-studio", "factorio_version": "2.1", "dependencies": ["base", "space-age"]}
        (mod / "info.json").write_text(json.dumps(info), encoding="utf-8")
        (mod / "data.lua").write_text(_MOD_DATA, encoding="utf-8")
        scenario = sandbox / "scenarios" / "bp_power"
        scenario.mkdir(parents=True)
        (scenario / "plants_data.lua").write_text("return " + _to_lua_value(payload) + "\n", encoding="utf-8")
        (scenario / "control.lua").write_text(_control(warm, ticks), encoding="utf-8")
        ini = sandbox / "config.ini"
        ini.write_text(f"[path]\nread-data=__PATH__executable__\\..\\..\\data\nwrite-data={sandbox.as_posix()}\n", encoding="utf-8")
        out = sandbox / "script-output" / "power_result.json"
        cmd = [str(exe), "--config", str(ini), "--mod-directory", str(sandbox / "mods"), "--disable-audio", "--test-scenario", "bp_power",
               "--test-ticks", str(warm + ticks + 5)]
        proc = run_game(cmd, sandbox, warm + ticks, timeout_sec, lambda: out.is_file() and _settled(out))
        if not out.is_file():
            raise RuntimeError((proc.stdout or proc.stderr or "")[-1800:] if proc else "stopped")
        results = []
        for load, r in zip(loads_mw, json.loads(out.read_text(encoding="utf-8")), strict=True):
            real = max(r["joules_in"], r["joules_out"]) / r["seconds"] / 1e6
            results.append({"load_mw": load, "real_mw": round(real, 3), "share": round(real / load, 4), "worst_moment": round(r["worst"], 3),
                            "failed": list(r["failed"] or []), "networks": r["networks"], "lost": r["lost"]})
        return results
    finally:
        remove_dir(sandbox)
