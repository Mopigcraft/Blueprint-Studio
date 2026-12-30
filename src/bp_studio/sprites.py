"""Large pictures of machines for the drawing: the machine as it stands in the game, seen from above.

An icon of the game has 64 pixels. That is enough for a chest, but a rocket silo is 9 tiles wide and its icon came out
blurred. The game's own pictures of machines have 64 pixels for every tile, so they are put together here: the parts
lie on each other as in the game, shadows and lights left out. `BIG_PICTURES` says which machines have one, and which look
different when turned (the page then asks for the way they stand, 0, 4, 8 or 12).

Inserters are put together the same way, whatever the size on the screen: the arm reaches over the tile it takes from, so
the drawing says which way they stand without any arrows.

A name for the page is "big--rocket-silo", or "big--steam-turbine--4" for one that is turned.
"""

from __future__ import annotations

from collections.abc import Iterator
from functools import lru_cache
import io
import re
from typing import Any

from draftsman.data import entities as d_entities
from PIL import Image

from bp_studio.icons import _resolve_mod_path

TILE = 64  # pixels of the game's pictures for one tile
MARGIN = 1  # tiles around the machine: chimneys and antennas stick out
WAYS = {0: "north", 4: "east", 8: "south", 12: "west"}
# Where a machine keeps the parts that are always seen, from the ground up; "/" goes a level down. {way}: north, east, south
# or west; {end}: only north or east, for machines that are the same at both ends
_SET = ("graphics_set/idle_animation", "graphics_set/animation")
_PARTS: dict[str, tuple[str, ...]] = {
    "rocket-silo": ("hole_sprite", "door_back_sprite", "door_front_sprite", "base_day_sprite", "arm_01_back_animation",
                    "arm_02_right_animation", "arm_03_front_animation", "base_front_sprite"),
    **dict.fromkeys(("foundry", "cryogenic-plant", "biochamber", "oil-refinery", "chemical-plant", "centrifuge", "assembling-machine-1",
                     "assembling-machine-2", "assembling-machine-3", "electric-furnace", "recycler", "crusher"), _SET),
    "electromagnetic-plant": ("graphics_set/working_visualisations/0/animation",),
    "biolab": ("off_animation",), "lab": ("off_animation",),
    "nuclear-reactor": ("lower_layer_picture", "picture"),
    "heating-tower": ("lower_layer_picture", "picture"),
    "fusion-reactor": ("graphics_set/structure",),
    "roboport": ("base", "base_patch", "door_animation_up", "door_animation_down"),
    "beacon": ("graphics_set/animation_list/0/animation", "graphics_set/animation_list/1/animation"),
    "solar-panel": ("picture",), "accumulator": ("chargable_graphics/picture",), "storage-tank": ("pictures/picture",),
    "steam-engine": ("pictures/{end}/animation",), "steam-turbine": ("pictures/{end}/animation",),
    "space-platform-hub": ("graphics_set/picture",), "cargo-landing-pad": ("graphics_set/picture",), "cargo-bay": ("graphics_set/picture",),
    "thruster": ("graphics_set/animation",),
    "fusion-generator": ("graphics_set/{way}_graphics_set/animation",),
}
# These stand a tile above the ground in the game; on a flat drawing they belong into their own tiles
_RAISED = ("space-platform-hub", "cargo-landing-pad", "cargo-bay")
_INSERTERS = ("burner-inserter", "inserter", "long-handed-inserter", "fast-inserter", "bulk-inserter", "stack-inserter")
_NUMBER = r"\s*(-?[\d.]+)\s*"


def _beside(path: str) -> tuple[str, dict[str, Any]]:
    """A picture whose size and place stand in a small Lua file next to it (newer machines): the real file and those numbers."""
    lua = _resolve_mod_path(path[:-4] + ".lua")
    if lua is None:
        return path, {}
    text = lua.read_text(encoding="utf-8", errors="ignore")
    out: dict[str, Any] = {k: int(m.group(1)) for k in ("width", "height") if (m := re.search(rf"\b{k}\s*=\s*(\d+)", text))}
    if m := re.search(rf"shift\s*=\s*util\.by_pixel\({_NUMBER},{_NUMBER}\)", text):
        out["shift"] = (float(m.group(1)) / 32, float(m.group(2)) / 32)
    if m := re.search(r'filenames\s*=\s*\{\s*"([^"]+)"', text):
        path = path[:-4] + m.group(1)
    return path, out


def _parts(node: Any, way: str) -> Iterator[dict[str, Any]]:
    """The single pictures below `node`, from the ground up, for a machine that stands `way`."""
    if isinstance(node, list):
        for x in node:
            yield from _parts(x, way)
    elif isinstance(node, dict):
        if node.get("draw_as_shadow") or node.get("draw_as_glow") or node.get("draw_as_light") or node.get("blend_mode", "normal") != "normal":
            return
        for key in ("layers", "sheets", "sheet"):
            if key in node:
                yield from _parts(node[key], way)
                return
        if "north" in node:
            yield from _parts(node.get(way) or node["north"], way)
        elif node.get("filename") or node.get("filenames"):
            yield node


def _picture(part: dict[str, Any]) -> tuple[Image.Image, float, float] | None:
    """The first frame of a part at 64 pixels a tile, and how far its middle lies from the machine's, in tiles."""
    path = str(part.get("filename") or part["filenames"][0])
    numbers = part
    if not part.get("width") and not part.get("size"):
        path, beside = _beside(path)
        (x0, y0), (x1, y1) = part.get("shift") or (0, 0), beside.get("shift", (0, 0))
        numbers = {**part, **beside, "shift": (x0 + x1, y0 + y1)}  # the game adds the two
    file = _resolve_mod_path(path)
    if file is None:
        return None
    size = numbers.get("size") or 0
    wide, high = size if isinstance(size, (list, tuple)) else (size, size)
    with Image.open(file) as im:
        w, h = int(numbers.get("width") or wide or im.width), int(numbers.get("height") or high or im.height)
        x, y = int(part.get("x", 0)), int(part.get("y", 0))
        frame = im.convert("RGBA").crop((x, y, min(im.width, x + w), min(im.height, y + h)))
    k = float(part.get("scale", 1)) * 2
    if k != 1:
        frame = frame.resize((max(1, round(frame.width * k)), max(1, round(frame.height * k))), Image.Resampling.LANCZOS)
    dx, dy = numbers.get("shift") or (0, 0)
    return frame, float(dx), float(dy)


def _inserter(proto: dict[str, Any], way: int) -> Image.Image | None:
    """An inserter that waits as in the game: its hand is over the place it takes from. The arm is a little shorter than
    there, so that the belt beside it stays visible."""
    base = proto["platform_picture"]["sheet"]
    foot = _picture({**base, "x": int(base["width"]) * (way // 4)})
    hand = _picture(proto["hand_open_picture"])
    if foot is None or hand is None:
        return None
    side = (1 + 2 * MARGIN) * TILE
    out = Image.new("RGBA", (side, side))
    frame, dx, dy = foot
    for x, y in ((x, y) for x in range(frame.width) for y in range(frame.height)):  # the shadow is part of this one picture
        r, g, b, a = frame.getpixel((x, y))
        if a < 200 and max(r, g, b) < 40:
            frame.putpixel((x, y), (0, 0, 0, 0))
    out.alpha_composite(frame, (round(side / 2 + dx * TILE - frame.width / 2), round(side / 2 + dy * TILE - frame.height / 2 - 6)))
    arm = hand[0]
    long = round(TILE * (1.65 if abs(proto["pickup_position"][1]) > 1.5 else 0.88))
    arm = arm.resize((round(arm.width * (0.88 * TILE / arm.height)), long), Image.Resampling.LANCZOS)
    turned = Image.new("RGBA", (side, side))
    turned.alpha_composite(arm, (round(side / 2 - arm.width / 2), round(side / 2 + TILE * 0.2) - long))
    out.alpha_composite(turned.rotate(-22.5 * way, resample=Image.Resampling.BICUBIC))
    return out


def _png(im: Image.Image) -> bytes:
    buf = io.BytesIO()
    # 256 colours: a third of the weight, and no difference to be seen
    im.quantize(256, method=Image.Quantize.FASTOCTREE, dither=Image.Dither.NONE).save(buf, format="PNG", optimize=True)
    return buf.getvalue()


@lru_cache(maxsize=256)
def get_big_png(name: str) -> bytes | None:
    """The large picture of a machine by its name for the page, or None. It is wider than the machine by `MARGIN` on every side."""
    m = re.fullmatch(r"big--([a-z0-9-]+?)(?:--(0|4|8|12))?", name)
    if not m or m.group(1) not in BIG_PICTURES:
        return None
    machine, way = m.group(1), int(m.group(2) or 0)
    proto = d_entities.raw.get(machine)
    if not proto:
        return None
    if machine in _INSERTERS:
        arm = _inserter(proto, way)
        return _png(arm) if arm else None
    (left, top), (right, low) = proto["collision_box"]
    wide, high = round(right - left + 0.4), round(low - top + 0.4)
    if way in (4, 12):
        wide, high = high, wide
    out = Image.new("RGBA", ((wide + 2 * MARGIN) * TILE, (high + 2 * MARGIN) * TILE))
    drawn = 0
    for path in _PARTS[machine]:
        node: Any = proto
        for key in path.format(way=WAYS[way], end=WAYS[way % 8]).split("/"):
            node = node[int(key)] if isinstance(node, list) and len(node) > int(key) else node.get(key) if isinstance(node, dict) else None
        if path == _SET[1] and drawn:
            break  # the idle machine was drawn already
        for part in _parts(node, WAYS[way]):
            if got := _picture(part):
                frame, dx, dy = got
                dy += machine in _RAISED
                at = (round(out.width / 2 + dx * TILE - frame.width / 2), round(out.height / 2 + dy * TILE - frame.height / 2))
                whole = Image.new("RGBA", out.size)
                whole.paste(frame, at)  # may stick out of the canvas, which is cut
                out.alpha_composite(whole)
                drawn += 1
    if not drawn:
        return None
    return _png(out)


# Machines with a large picture; True: it has to be turned the way the machine stands
BIG_PICTURES: dict[str, bool] = {n: n in ("steam-engine", "steam-turbine", "recycler", "crusher", "fusion-generator") for n in _PARTS} | dict.fromkeys(_INSERTERS, True)
