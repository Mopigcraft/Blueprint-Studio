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
