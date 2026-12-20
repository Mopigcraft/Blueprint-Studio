"""Build the page for GitHub Pages (1.0.0): the same page as the app serves, which talks to the helper on this computer.

    python tools/build_site.py [out_dir] [--helper http://127.0.0.1:8765]

Writes out_dir (default: site/) with index.html, static/ (scripts, styles, language files) and .nojekyll. The page asks the
helper (`/api/boot`) for its settings and version first; without the helper it shows how to get it. No game files and no
icons go into the site: they come from the reader's own game through the helper.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "src" / "bp_studio" / "static"
sys.path.insert(0, str(ROOT / "src"))


def build(out: Path, helper: str) -> Path:
    from bp_studio import __version__

    if out.exists():
        shutil.rmtree(out)
    (out / "static" / "lang").mkdir(parents=True)
    for p in STATIC.glob("*"):
        if p.suffix in (".js", ".css") and p.is_file():
            shutil.copy2(p, out / "static" / p.name)
    for p in (STATIC / "lang").glob("*.js"):
        shutil.copy2(p, out / "static" / "lang" / p.name)
    page = (STATIC / "index.html").read_text(encoding="utf-8")
    a, b = page.index("<!-- scripts:"), page.index("<!-- /scripts -->") + len("<!-- /scripts -->")
    scripts = re.findall(r'<script src="([^"]+)"></script>', page[a:b])
    # Paths relative to the page (GitHub Pages serves it under /Blueprint-Studio/); ranking.js lives with the others
    # a language without its file yet is left out (the page then speaks English for it)
    scripts = [s for s in scripts if "/lang/" not in s or (STATIC / "lang" / s.split("/lang/")[1].split("?")[0]).is_file()]
    scripts = [s.replace("/ranking.js", "/static/ranking.js").lstrip("/").replace("__V__", __version__) for s in scripts]
    boot = (f"<script>window.BP_HELPER = {json.dumps(helper)}; window.BP_VERSION = {json.dumps(__version__)};\n"
            f"window.BP_SCRIPTS = {json.dumps(scripts)};</script>")
    page = page[:a] + "<!-- the scripts load after the helper answers (BP_SCRIPTS) -->" + page[b:]
    page = page.replace("<!-- No app: the page says so", boot + "\n<!-- No app: the page says so", 1)
    page = page.replace('href="/static/', 'href="static/').replace("__V__", __version__)
    page = page.replace("__PREFS__", json.dumps({"file": "", "values": {}}))
    (out / "index.html").write_text(page, encoding="utf-8")
    (out / ".nojekyll").write_text("", encoding="utf-8")  # files are served as they are
    return out


def main() -> None:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    helper = "http://127.0.0.1:8765"
    if "--helper" in sys.argv:
        helper = sys.argv[sys.argv.index("--helper") + 1]
        args = [a for a in args if a != helper]
    out = build(Path(args[0]) if args else ROOT / "site", helper)
    print(f"Page for GitHub Pages: {out} ({sum(1 for _ in out.rglob('*') if _.is_file())} files)")


if __name__ == "__main__":
    main()
