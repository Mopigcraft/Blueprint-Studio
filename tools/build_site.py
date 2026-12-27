"""Build the page for GitHub Pages (1.1): Blueprint Studio running whole in the browser, on every thread of the computer.

    python tools/build_site.py [out_dir]       # needs: pip, the WebAssembly engine (see below) and web/data

The simulator (it checks what layouts make): in rust_sim:
    RUSTFLAGS="-C link-arg=--export=alloc -C link-arg=--export=dealloc -C link-arg=--export=out_ptr
               -C link-arg=--export=simulate" cargo build --release --target wasm32-unknown-unknown
The engine: rustup target add wasm32-unknown-unknown, then in rust_vlsi:
    RUSTFLAGS="-C link-arg=--export=alloc -C link-arg=--export=dealloc -C link-arg=--export=out_ptr
               -C link-arg=--export=run_part -C link-arg=--export=merge" cargo build --release --target wasm32-unknown-unknown

Writes out_dir (default: site/):
- guide/, sitemap.xml, llms.txt: plain pages for search engines and assistants (site_words.py);
- index.html and static/: the same page as the desktop app serves;
- sw.js: makes the page isolated (needed for memory shared between threads) and serves the icons;
- web/: bridge.js, py-worker.js, engine-worker.js, engine.wasm, simulator.wasm, bundle.zip (the program, its libraries, the game's names)
  and data/icons (made from the game by tools/build_web_data.py).
Python (Pyodide) and HiGHS come from jsDelivr.
"""

from __future__ import annotations

import json
import os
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
PY_VERSION = (3, 14)  # of that Pyodide
HIGHS = "https://cdn.jsdelivr.net/npm/highs@1.16.1/build/"
sys.path.insert(0, str(ROOT / "src"))

from site_words import add_words, head  # noqa: E402


def python_for_bytecode() -> list[str] | None:
    """A Python of the same version as the page's (Pyodide): only its bytecode is of use there. None when there is none here."""
    ask = "import sys, importlib.util as u; print(*sys.version_info[:2], u.MAGIC_NUMBER.hex())"
    for cmd in ([sys.executable], [f"python{PY_VERSION[0]}.{PY_VERSION[1]}"], ["py", f"-{PY_VERSION[0]}.{PY_VERSION[1]}"],
                ["uv", "run", "--no-project", "--python", f"{PY_VERSION[0]}.{PY_VERSION[1]}", "python"]):
        try:
            got = subprocess.run([*cmd, "-c", ask], capture_output=True, text=True, timeout=120)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if got.returncode == 0 and got.stdout.split()[:2] == [str(n) for n in PY_VERSION]:
            return cmd
    return None


def bundle(path: Path) -> None:
    """The program (src), its pure-Python libraries (lib) and the game's names (data) in one zip."""
    with tempfile.TemporaryDirectory() as tmp:
        lib, src = Path(tmp) / "lib", Path(tmp) / "src"
        subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--no-deps", "--no-compile", "--target", str(lib),
                        "-r", str(WEB / "requirements.txt")], check=True)
        shutil.copytree(ROOT / "src" / "bp_studio", src / "bp_studio",
                        ignore=lambda d, names: [n for n in names if n in ("__pycache__", "static")])
        # Compiled ahead: without it the browser compiles every file anew at every opening of the page
        cmd = python_for_bytecode()
        if cmd is None:
            if "--no-bytecode" not in sys.argv:
                sys.exit("Python %d.%d is needed to compile the program for the browser (or --no-bytecode: a slow start)" % PY_VERSION)
        else:
            for root, inside in ((src, "/bundle/src"), (lib, "/bundle/lib")):
                # unchecked: the browser unpacks the files with new times and would throw bytecode with a time away
                subprocess.run([*cmd, "-m", "compileall", "-q", "-j", "4", "--invalidation-mode", "unchecked-hash",
                                "-s", str(root), "-p", inside, str(root)], check=False)
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
            for f in sorted(src.rglob("*")):
                if f.is_file():
                    z.write(f, "src/" + f.relative_to(src).as_posix())
            for f in sorted(lib.rglob("*")):
                # factorio-data: what draftsman's own tables were made from, only its updater reads it
                if f.is_file() and ".dist-info" not in str(f.parent) and "/bin/" not in f.as_posix() and "factorio-data" not in f.parts:
                    z.write(f, "lib/" + f.relative_to(lib).as_posix())
            for f in (WEB / "data" / "names").glob("*.json"):
                z.write(f, "data/names/" + f.name)


def first_answers(path: Path) -> None:
    """What the page asks at its start, answered here by the program set up as in the browser: the page need not wait for Python."""
    code = """
import json, sys
from pathlib import Path
from bp_studio import web
web.DATA = Path(sys.argv[1])
web.install(lambda task: "", sys.argv[2], 4, lambda text, options: "{}", lambda task: "[]")
import bp_studio.server as server
server.oracle_available = lambda: False  # there is a game on this computer, not in the browser
out = {}
for p in ("/api/catalog", "/api/mall/options"):
    r = web.request("GET", p)
    if r["status"] != 200:
        sys.exit(f"{p}: {r['status']}")
    out[p] = json.loads(r["body"])
out["/api/catalog"]["gpu_name"] = "No dedicated NVIDIA GPU detected"  # what the program says in the browser; not the card of this computer
Path(sys.argv[3]).write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
"""
    with tempfile.TemporaryDirectory() as home:
        env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "PYTHONIOENCODING": "utf-8", "FACTORIO_EXE": str(Path(home) / "no-game")}
        got = subprocess.run([sys.executable, "-c", code, str(WEB / "data"), home, str(path.resolve())], env=env, cwd=home,
                             capture_output=True, text=True, encoding="utf-8", errors="replace")
        if got.returncode:
            sys.exit(f"The first answers of the page could not be made: {got.stderr[-1500:]}")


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
    shutil.copytree(WEB / "data" / "names", out / "web" / "names")
    first_answers(out / "web" / "first.json")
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
    (out / "index.html").write_text(head(page), encoding="utf-8")
    add_words(out)
    (out / ".nojekyll").write_text("", encoding="utf-8")  # files are served as they are
    return out


def main() -> None:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    out = build(Path(args[0]) if args else ROOT / "site")
    files = [f for f in out.rglob("*") if f.is_file()]
    print(f"Page for GitHub Pages: {out} ({len(files)} files, {sum(f.stat().st_size for f in files) / 1e6:.1f} MB)")


if __name__ == "__main__":
    try:
        main()
    except BaseException as exc:
        why = exc.code if isinstance(exc, SystemExit) else repr(exc)
        if why and os.environ.get("GITHUB_ACTIONS"):  # the reason on the page of the run, which anyone can read without the log
            print("::error::" + str(why).replace("%", "%25").replace("\r", "").replace("\n", "%0A"))
        raise
