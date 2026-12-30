"""Blueprints that stay after the app is closed: one readable file per blueprint in the `saves` folder.

The file starts with what can be edited by hand (name, note, tags), then facts about the layout, the settings and the log
of its search with the version of the app, and last the layout itself. Files can be copied, renamed and put into the folder.
Deleted ones go to `saves/trash`.
"""

from __future__ import annotations

import base64
from datetime import datetime
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import threading
from typing import Any
import zlib

from bp_studio import __version__, storms
from bp_studio.catalog import RECIPES
from bp_studio.exporter import export_blueprint_string, to_draftsman_blueprint
from bp_studio.models import BlueprintVariant, StudioConfig
from bp_studio.paths import HOME

EDITABLE = ("name", "note", "tags", "star")
_ID = re.compile(r"[\w.-]{1,120}")
_lock = threading.RLock()
_seen: dict[Path, tuple[int, dict[str, Any]]] = {}  # file -> time of its last change, its facts
# What a file changed by hand raises when it is no save any more
BROKEN = (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError)


def folder() -> Path:
    return Path(os.environ.get("BP_STUDIO_SAVES") or HOME / "saves")


def _path(save_id: str, trash: bool = False) -> Path:
    if not _ID.fullmatch(save_id) or save_id.startswith("."):
        raise KeyError(save_id)
    p = (folder() / "trash" if trash else folder()) / f"{save_id}.json"
    if not p.is_file():
        raise KeyError(save_id)
    return p


def _write(p: Path, data: dict[str, Any]) -> None:
    """One line for every fact, so that the beginning of the file can be read and edited in any editor."""
    lines = [f"  {json.dumps(k)}: {json.dumps(v, ensure_ascii=False, separators=(', ', ': '))}" for k, v in data.items()]
    "".join(lines).encode("utf-8")  # half of a two-part character cannot be written: said before anything is touched
    p.parent.mkdir(parents=True, exist_ok=True)
    new = p.with_suffix(".new")
    new.write_text("{\n" + ",\n".join(lines) + "\n}\n", encoding="utf-8")
    new.replace(p)  # never leaves half a file


SIZES = ((500, "small"), (3000, "medium"), (12_000, "big"))  # tiles below which a layout is called so


def auto_tags(data: dict[str, Any]) -> dict[str, str]:
    """What the app knows about a layout, group -> value. Made anew from the file every time, so older saves have them too."""
    cfg = (data.get("settings") or {}).get("config") or {}
    name, copies, area = str(data["layout"].get("variant_id", "")), int(data.get("copies") or 1), int(data.get("area") or 0)
    recipe = RECIPES.get(str(data.get("recipe")))
    return {k: str(v) for k, v in {
        "kind": recipe.group if recipe else "",
        "way": "parts" if name.startswith("Parts") else "rows" if name.startswith("Long rows") else "single" if copies == 1 else "bus" if " bus" in name else "modules",
        "size": next((word for limit, word in SIZES if area < limit), "huge"),
        "belt": cfg.get("belt_tier"), "modules": "none" if name.startswith("Furnace rows") else cfg.get("module_preset"),
        "supply": (cfg.get("supply") or {}).get("planet_preset"),
        "extra": "byproduct" if data.get("byproducts") else "",
    }.items() if v}


def _facts(p: Path) -> dict[str, Any] | None:
    """Everything but the layout. None for a file that is not a save."""
    try:
        changed = p.stat().st_mtime_ns
        if p not in _seen or _seen[p][0] != changed:
            data = json.loads(p.read_text(encoding="utf-8-sig"))
            BlueprintVariant.model_validate(data["layout"])
            facts = {k: v for k, v in data.items() if k not in ("layout", "blueprint", "book_layouts")}
            facts["tags"] = [str(t) for t in facts.get("tags") or []]
            facts["auto_tags"] = auto_tags(data)
            for key, empty in (("name", p.stem), ("note", ""), ("star", False), ("created", ""), ("version", ""), ("recipe", ""), ("log", [])):
                facts.setdefault(key, empty)
            json.dumps(facts, ensure_ascii=False, allow_nan=False).encode("utf-8")  # else the page cannot be told
            _seen[p] = (changed, facts)
        return {**_seen[p][1], "id": p.stem}
    except BROKEN as exc:
        logging.getLogger(__name__).warning("Not a saved blueprint: %s (%s)", p.name, exc)
        return None


def all_saves(trash: bool = False) -> list[dict[str, Any]]:
    """Newest first."""
    with _lock:
        where = folder() / "trash" if trash else folder()
        found = [f for p in where.glob("*.json") if (f := _facts(p)) is not None]
    return sorted(found, key=lambda f: str(f["created"]), reverse=True)


def _page(text: str) -> dict[str, Any]:
    return json.loads(zlib.decompress(base64.b64decode(text[1:])))


def _text(data: dict[str, Any]) -> str:
    return "0" + base64.b64encode(zlib.compress(json.dumps(data, separators=(",", ":")).encode(), 9)).decode()


def _guarded(layout: BlueprintVariant, cfg: StudioConfig, text: str) -> tuple[BlueprintVariant, str]:
    """A layout for Fulgora saved without lightning rods (before 1.6.0) gets them, in its blueprint too: the same
    name and description as before."""
    new = storms.with_rods(layout) if storms.on_fulgora(cfg) else layout
    if new is layout:
        return layout, text
    old = _page(text)["blueprint"]
    bp = to_draftsman_blueprint(new, cfg, old.get("description"))
    bp.label = old.get("label")
    return new, bp.to_string()


def load(save_id: str) -> tuple[dict[str, Any], BlueprintVariant, StudioConfig]:
    """KeyError also for a file that is no save (any more)."""
    with _lock:
        p = _path(save_id)
        try:
            data = json.loads(p.read_text(encoding="utf-8-sig"))
            layout = BlueprintVariant.model_validate(data.pop("layout"))
            changed: dict[str, str] = {}  # the old blueprint of a block -> the one with rods
            for b in data.get("book_layouts") or []:
                one, cfg = BlueprintVariant.model_validate(b["layout"]), StudioConfig.model_validate(b["config"])
                new, text = _guarded(one, cfg, b["blueprint"])
                if new is not one:
                    changed[b["blueprint"]] = text
                    b["layout"], b["blueprint"] = new.model_dump(mode="json"), text
            cfg = StudioConfig.model_validate(data["settings"]["config"])
            data["blueprint"]
            if not data.get("book_layouts"):
                layout, data["blueprint"] = _guarded(layout, cfg, data["blueprint"])
            elif changed:
                book = _page(data["blueprint"])
                pages = {json.dumps(_page(old)["blueprint"]["entities"], sort_keys=True): _page(new)["blueprint"] for old, new in changed.items()}
                for page in book["blueprint_book"]["blueprints"]:
                    if fresh := pages.get(json.dumps(page["blueprint"].get("entities"), sort_keys=True)):
                        page["blueprint"].update({k: fresh[k] for k in ("entities", "wires") if k in fresh})
                data["blueprint"] = _text(book)
                layout = BlueprintVariant.model_validate(data["book_layouts"][0]["layout"])
            return {**data, "id": save_id}, layout, cfg
        except BROKEN as exc:
            raise KeyError(save_id) from exc


def _print_of(v: BlueprintVariant) -> str:
    """The same layout always has the same one."""
    things = sorted(
        (e.name, e.x, e.y, e.direction.value, e.recipe or "")
        # only when there is something to say: the files saved before keep their print
        + ((sorted(e.modules.items()), e.quality.value) if e.modules or e.quality.value != "normal" else ())
        for e in v.entities
    )
    return hashlib.sha256(json.dumps(things).encode()).hexdigest()[:16]


def save(
    v: BlueprintVariant, settings: dict[str, Any], log: list[str], name: str = "", auto: bool = False, book: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Keep a layout. One that is already there is not saved twice. `settings`: the request of its search.
    `book`: a book of blocks (`book.bundle`): `v` is its first block, and the file keeps all of them with their instructions."""
    cfg = StudioConfig.model_validate(settings["config"])
    fingerprint = _print_of(v) if book is None else hashlib.sha256("".join(_print_of(b["layout"]) for b in book["layouts"]).encode()).hexdigest()[:16]
    more_key = [(p.recipe, p.items_per_sec) for p in cfg.more_products]
    with _lock:
        old = next(
            (
                f for f in all_saves()
                if f.get("fingerprint") == fingerprint
                and f["recipe"] == cfg.target_recipe
                and [(p["recipe"], p["items_per_sec"]) for p in ((f.get("settings") or {}).get("config") or {}).get("more_products") or []] == more_key
            ),
            None,
        )
        if old:
            return {**old, "existed": True}
        now = datetime.now()
        if cfg.more_products:
            tag = "_".join([cfg.target_recipe, *(p.recipe for p in cfg.more_products)])[:60]  # only what `_ID` takes, else it cannot be opened
            stem = f"{now:%Y-%m-%d_%H%M%S}_{tag}"
            default_name = " + ".join([f"{cfg.target_recipe} {cfg.target_items_per_sec:g}/s", *(f"{p.recipe} {p.items_per_sec:g}/s" for p in cfg.more_products)])
        else:
            stem = f"{now:%Y-%m-%d_%H%M%S}_{cfg.target_recipe}_{cfg.target_items_per_sec:g}s"
            default_name = f"{cfg.target_recipe} {cfg.target_items_per_sec:g}/s"
        p, n = folder() / f"{stem}.json", 1
        while p.exists():
            n += 1
            p = folder() / f"{stem}_{n}.json"
        data = {
            "name": name.strip()[:120] or default_name, "note": "", "tags": [], "star": False,
            "version": __version__, "created": now.isoformat(timespec="seconds"), "auto": auto,
            "recipe": cfg.target_recipe, "goal": cfg.target_items_per_sec, "real": v.real_items_per_sec, "simulated": v.simulated_items_per_sec,
            **({"products": [pr.model_dump() for pr in v.products]} if v.products else {}),
            "width": v.tile_width, "height": v.tile_height, "area": v.area, "copies": v.copies, "power_mw": v.power_mw,
            "inputs": v.raw_inputs_per_sec, "byproducts": v.byproducts_per_sec, "fingerprint": fingerprint,
            "settings": settings, "log": log, "blueprint": export_blueprint_string(v, cfg), "layout": v.model_dump(mode="json"),
        }
        if book is not None:
            k = sum(b["copies"] for b in book["blocks"])
            data.update(
                name=name.strip()[:120] or f"{cfg.target_recipe} {cfg.target_items_per_sec:g}/s, {len(book['blocks'])} bl.",
                area=sum(b["width"] * b["height"] * b["copies"] for b in book["blocks"]), copies=k, real=book["blocks"][-1]["real"],
                book=book["blocks"], blueprint=book["string"],
                book_layouts=[{"layout": b["layout"].model_dump(mode="json"), "config": b["config"].model_dump(mode="json"), "blueprint": b["blueprint"]} for b in book["layouts"]],
            )
            data["layout"] = data.pop("layout")  # the layouts stay at the end of the file
            data["book_layouts"] = data.pop("book_layouts")
        _write(p, data)
        facts = _facts(p)
    if facts is None:
        raise OSError(f"{p.name} could not be read back")
    return {**facts, "existed": False}


def edit(save_id: str, changes: dict[str, Any]) -> dict[str, Any]:
    with _lock:
        p = _path(save_id)
        if _facts(p) is None:  # not a save: nothing is written over it
            raise KeyError(save_id)
        data = json.loads(p.read_text(encoding="utf-8-sig"))
        data.update({k: v for k, v in changes.items() if k in EDITABLE})
        _write(p, data)
        facts = _facts(p)
    if facts is None:
        raise OSError(f"{p.name} could not be read back")
    return facts


def _move(p: Path, to: Path) -> None:
    to.mkdir(parents=True, exist_ok=True)
    target, n = to / p.name, 1
    while target.exists():
        n += 1
        target = to / f"{p.stem}_{n}.json"
    p.replace(target)


def delete(save_id: str) -> None:
    """To the trash folder, from where it can come back."""
    with _lock:
        _move(_path(save_id), folder() / "trash")


def restore(save_id: str) -> None:
    with _lock:
        _move(_path(save_id, trash=True), folder())
