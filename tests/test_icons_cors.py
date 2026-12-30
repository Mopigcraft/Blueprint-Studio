"""Pictures drawn on a canvas must stay savable when the page comes from GitHub Pages and the icons from the helper."""
import re
import io
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parents[1] / "src" / "bp_studio" / "static"


def test_every_icon_drawn_on_a_canvas_asks_for_cors():
    # An image from another address without crossOrigin "taints" the canvas: toBlob then throws SecurityError
    # and "Picture" said "Copying failed" on mopigcraft.github.io (1.0.2).
    for js in STATIC.glob("*.js"):
        for n, line in enumerate(js.read_text(encoding="utf-8").splitlines(), 1):
            if "new Image(" in line:
                near = "\n".join(js.read_text(encoding="utf-8").splitlines()[n - 1:n + 2])
                assert re.search(r"crossOrigin", near), f"{js.name}:{n} loads an image without crossOrigin"


def test_icons_with_leave_have_their_own_address_and_the_answer_says_it_depends_on_the_page():
    # 1.0.3: the page's own icons were kept for a day without leave; the same address asked with leave then failed
    # and the drawing on mopigcraft.github.io had no icons. "?cors=1" is a separate entry in the browser's memory.
    for js in STATIC.glob("*.js"):
        lines = js.read_text(encoding="utf-8").splitlines()
        for n, line in enumerate(lines, 1):
            if "crossOrigin" in line and "removeAttribute" not in line and "//" not in line.split("crossOrigin")[0]:
                near = "\n".join(lines[n - 1:n + 15])  # up to where the address is set
                assert "cors=1" in near, f"{js.name}:{n} asks with leave on the address of the page's own icons"
    from fastapi.testclient import TestClient
    from bp_studio.server import app
    r = TestClient(app, base_url="http://127.0.0.1").get("/api/boot")
    assert "Origin" in r.headers.get("vary", "")


def test_big_pictures_of_machines_fit_their_tiles() -> None:
    from PIL import Image

    from bp_studio.icons import icons_available
    from bp_studio.sprites import BIG_PICTURES, MARGIN, TILE, get_big_png

    assert get_big_png("big--no-such-machine") is None and get_big_png("big--../foundry") is None
    if not icons_available():
        pytest.skip("the game is not installed")
    size = {"rocket-silo": (9, 9), "foundry": (5, 5), "steam-turbine": (3, 5), "recycler": (2, 4)}
    for name, turned in BIG_PICTURES.items():
        for way in (0, 4, 8, 12) if turned else (0,):
            png = get_big_png(f"big--{name}--{way}")
            assert png, name
            with Image.open(io.BytesIO(png)) as im:
                if name in size:
                    w, h = size[name] if way in (0, 8) else size[name][::-1]
                    assert im.size == ((w + 2 * MARGIN) * TILE, (h + 2 * MARGIN) * TILE), name
                box = im.convert("RGBA").getbbox()
                assert box and box[2] - box[0] > im.width / 4 and box[3] - box[1] > im.height / 4, name  # not one stray part


def test_the_page_is_told_which_machines_have_a_big_picture() -> None:
    from bp_studio.server import api_catalog

    told = api_catalog()["big_pictures"]
    assert told["rocket-silo"] is False and told["steam-turbine"] is True  # True: ask for the way it stands
