"""Build the page for GitHub Pages (1.1): Blueprint Studio running whole in the browser, on every thread of the computer.

    python tools/build_site.py [out_dir]       # needs: pip, the WebAssembly engine (see below) and web/data

The simulator (it checks what layouts make): in rust_sim:
    RUSTFLAGS="-C link-arg=--export=alloc -C link-arg=--export=dealloc -C link-arg=--export=out_ptr
               -C link-arg=--export=simulate" cargo build --release --target wasm32-unknown-unknown
The engine: rustup target add wasm32-unknown-unknown, then in rust_vlsi:
    RUSTFLAGS="-C link-arg=--export=alloc -C link-arg=--export=dealloc -C link-arg=--export=out_ptr
               -C link-arg=--export=run_part -C link-arg=--export=merge" cargo build --release --target wasm32-unknown-unknown

Writes out_dir (default: site/):
- index.html and static/: the same page as the desktop app serves;
- sw.js: makes the page isolated (needed for memory shared between threads) and serves the icons;
- web/: bridge.js, py-worker.js, engine-worker.js, engine.wasm, simulator.wasm, bundle.zip (the program, its libraries, the game's names)
  and data/icons (made from the game by tools/build_web_data.py).
Python (Pyodide) and HiGHS come from jsDelivr.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

from safe_folder import refusal

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "src" / "bp_studio" / "static"
WEB = ROOT / "web"
WASM = ROOT / "rust_vlsi" / "target" / "wasm32-unknown-unknown" / "release" / "factorio-vlsi.wasm"
SIM_WASM = ROOT / "rust_sim" / "target" / "wasm32-unknown-unknown" / "release" / "factorio-sim.wasm"
PYODIDE = "https://cdn.jsdelivr.net/pyodide/v314.0.8/full/"
HIGHS = "https://cdn.jsdelivr.net/npm/highs@1.16.1/build/"
sys.path.insert(0, str(ROOT / "src"))


def bundle(path: Path) -> None:
    """The program (src), its pure-Python libraries (lib) and the game's names (data) in one zip."""
    with tempfile.TemporaryDirectory() as tmp:
        lib = Path(tmp) / "lib"
        subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--no-deps", "--no-compile", "--target", str(lib),
                        "-r", str(WEB / "requirements.txt")], check=True)
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
            pkg = ROOT / "src" / "bp_studio"
            for f in pkg.rglob("*"):
                if f.is_file() and "__pycache__" not in f.parts and "static" not in f.relative_to(pkg).parts:
                    z.write(f, "src/" + f.relative_to(ROOT / "src").as_posix())
            for f in lib.rglob("*"):
                if f.is_file() and "__pycache__" not in f.parts and ".dist-info" not in str(f.parent) and "/bin/" not in f.as_posix():
                    z.write(f, "lib/" + f.relative_to(lib).as_posix())
            for f in (WEB / "data" / "names").glob("*.json"):
                z.write(f, "data/names/" + f.name)


def clear(out: Path) -> None:
    """An empty folder for the page: an earlier page is deleted (its .git stays), anything else is left alone."""
    why = refusal(out, ROOT, lambda d: all((d / n).is_file() for n in ("index.html", "sw.js", "web/bridge.js")))
    if why:
        sys.exit(why)
    if out.exists():
        for child in out.iterdir():
            if child.name != ".git":
                shutil.rmtree(child) if child.is_dir() else child.unlink()


def build(out: Path) -> Path:
    from bp_studio import __version__

    for wasm, what in ((WASM, "engine"), (SIM_WASM, "simulator")):
        if not wasm.is_file():
            sys.exit(f"Build the WebAssembly {what} first ({wasm} is missing); see this file's notes")
    if not (WEB / "data" / "icons").is_dir():
        sys.exit("web/data is missing: python tools/build_web_data.py (needs the game)")
    clear(out)
    (out / "static" / "lang").mkdir(parents=True)
    for p in STATIC.glob("*"):
        if p.suffix in (".js", ".css") and p.is_file():
            shutil.copy2(p, out / "static" / p.name)
    for p in (STATIC / "lang").glob("*.js"):
        shutil.copy2(p, out / "static" / "lang" / p.name)
    (out / "web").mkdir()
    for name in ("bridge.js", "py-worker.js", "engine-worker.js"):
        shutil.copy2(WEB / name, out / "web" / name)
    shutil.copy2(WEB / "sw.js", out / "sw.js")  # at the top: a service worker only looks after pages below it
    shutil.copy2(WASM, out / "web" / "engine.wasm")
    shutil.copy2(SIM_WASM, out / "web" / "simulator.wasm")
    shutil.copytree(WEB / "data" / "icons", out / "web" / "data" / "icons")
    bundle(out / "web" / "bundle.zip")

    page = (STATIC / "index.html").read_text(encoding="utf-8")
    a, b = page.index("<!-- scripts:"), page.index("<!-- /scripts -->") + len("<!-- /scripts -->")
    scripts = re.findall(r'<script src="([^"]+)"></script>', page[a:b])
    # a language without its file yet is left out (the page then speaks English for it)
    scripts = [s for s in scripts if "/lang/" not in s or (STATIC / "lang" / s.split("/lang/")[1].split("?")[0]).is_file()]
    scripts = [s.lstrip("/").replace("__V__", __version__) for s in scripts]
    web = {"pyodide": PYODIDE, "highs": HIGHS, "version": __version__}
    boot = (f'<script>window.BP_HELPER = "."; window.BP_WEB = {json.dumps(web)}; window.BP_VERSION = {json.dumps(__version__)};\n'
            f"window.BP_SCRIPTS = {json.dumps(scripts)};</script>\n"
            f'<script src="web/bridge.js?v={__version__}"></script>')
    page = page[:a] + "<!-- the scripts load when the program in the browser answers (BP_SCRIPTS) -->" + page[b:]
    page = page.replace("<!-- No app: the page says so", boot + "\n<!-- No app: the page says so", 1)
    page = page.replace('href="/static/', 'href="static/').replace("__V__", __version__)
    page = page.replace("__PREFS__", json.dumps({"file": "", "values": {}}))
    (out / "index.html").write_text(page, encoding="utf-8")
    (out / ".nojekyll").write_text("", encoding="utf-8")  # files are served as they are
    return out


def main() -> None:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    out = build(Path(args[0]) if args else ROOT / "site")
    files = [f for f in out.rglob("*") if f.is_file()]
    print(f"Page for GitHub Pages: {out} ({len(files)} files, {sum(f.stat().st_size for f in files) / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
