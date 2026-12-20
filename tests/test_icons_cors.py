"""Pictures drawn on a canvas must stay savable when the page comes from GitHub Pages and the icons from the helper."""
import re
from pathlib import Path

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
