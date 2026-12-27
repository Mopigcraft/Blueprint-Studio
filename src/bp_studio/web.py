"""Blueprint Studio in the browser (1.1): the same program, run by Pyodide in a Web Worker.

The browser gives Python no threads, no other programs and no game. `install()` puts browser versions in their place
before the program is imported:
- the engine (`factorio-vlsi`) is a JS function: task text in, the engine's output out (WebAssembly, one Web Worker
  per thread, see web/bridge.js);
- the simulator (`factorio-sim`) is a JS function too: request text in, its reports out (WebAssembly, the same workers);
- OR-Tools is `bp_studio.milp` on HiGHS (highs-js);
- a thread started for a search (a production line, a mall) waits in `JOBS` and runs when the request that started it
  has its answer; every other thread and every pool of threads runs its work at once, one piece after another;
- the requests of the page go straight into the FastAPI app (`request()`), with no server and no event loop;
- names and icons of the game come with the page (made from the game when the page is built).
"""

from __future__ import annotations

import collections
import concurrent.futures as cf
import json
import os
import subprocess
import sys
import threading
import types
from pathlib import Path
from typing import Any, Callable

JOBS: collections.deque[threading.Thread] = collections.deque()
ENGINE: Callable[[str], str] | None = None  # task text -> what the engine prints
DATA = Path("/data")  # files made from the game when the page was built (names/<lang>.json, engine_tag.txt)
JOB_THREADS = {"mall-build", "own-blueprint"}  # names of threads that are searches
JOB_TARGETS = {"_run_continuous_sim"}


# ---- threads: searches wait for their turn, everything else runs at once -------------------------------------------

class WebThread(threading.Thread):
    def start(self) -> None:
        target = getattr(self, "_target", None)
        name = getattr(target, "__name__", "")
        if self.name in JOB_THREADS or name in JOB_TARGETS:
            JOBS.append(self)
            return
        self.run()

    def is_alive(self) -> bool:
        return False

    def join(self, timeout: float | None = None) -> None:
        return None


class SyncExecutor(cf.Executor):
    """A pool of threads that does every piece at once; the engine behind it still uses every core of the computer."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        pass

    def submit(self, fn: Callable[..., Any], /, *args: Any, **kwargs: Any) -> cf.Future:
        f: cf.Future = cf.Future()
        try:
            f.set_result(fn(*args, **kwargs))
        except BaseException as exc:  # noqa: BLE001  the caller reads it from the future, as from a thread
            f.set_exception(exc)
        return f

    def shutdown(self, wait: bool = True, *, cancel_futures: bool = False) -> None:
        return None


def run_jobs() -> int:
    """Runs the searches that wait; returns how many ran."""
    n = 0
    while JOBS:
        JOBS.popleft().run()
        n += 1
    return n


# ---- answering the page while a search runs ------------------------------------------------------------------------
# A search is one long call of Python. Searches look at the clock often (time limits, patience), so every look at the
# clock, at most every 0.15 s, lets the worker answer the page's waiting requests (progress, Stop, the drawing).

SERVE: Callable[[], Any] | None = None  # set by the worker: answers one waiting request of the page, if any
_serving = False
_last = 0.0


def _serve_now() -> None:
    global _serving, _last
    if SERVE is None or _serving:
        return
    now = _perf()
    if now - _last < 0.15:
        return
    _last, _serving = now, True
    try:
        while SERVE():
            pass
    finally:
        _serving = False


_perf = __import__("time").perf_counter


def _clock(fn: Callable[[], float]) -> Callable[[], float]:
    def look() -> float:
        _serve_now()
        return fn()

    return look


# ---- the engine ----------------------------------------------------------------------------------------------------

def _is_engine(cmd: Any) -> bool:
    first = cmd[0] if isinstance(cmd, (list, tuple)) and cmd else cmd
    return str(first).replace("\\", "/").rsplit("/", 1)[-1].startswith("factorio-vlsi")


def run_stoppable(cmd: list[str], timeout: float, stop: Callable[[], bool] | None = None, input: str | None = None,
                  limit: Any = None, **kwargs: Any) -> subprocess.CompletedProcess[str] | None:
    if stop is not None and stop():
        return None
    if not _is_engine(cmd) or ENGINE is None:
        raise FileNotFoundError(f"{cmd[0]}: other programs cannot run in the browser")
    out = ENGINE(input or "")
    if stop is not None and stop():
        return None
    return subprocess.CompletedProcess(cmd, 0, out, "")


class _Lines(list):
    def close(self) -> None:
        pass


class EnginePopen:
    """`subprocess.Popen` of the engine for the streaming search: the task goes in through stdin, the answer comes
    out when stdout is read. Live commands (stop, workers) are let go: the browser engine stops at its time limit."""

    def __init__(self, cmd: Any, *args: Any, **kwargs: Any) -> None:
        if not _is_engine(cmd) or ENGINE is None:
            raise FileNotFoundError(f"{cmd}: other programs cannot run in the browser")
        self.args, self.returncode, self._task, self._out = cmd, None, "", None
        self.stdin = self
        self.stderr = _Lines()

    def write(self, text: str) -> int:
        if not self._task:
            self._task = text.split("\n", 1)[0]
        return len(text)

    def flush(self) -> None:
        pass

    def close(self) -> None:
        pass

    @property
    def stdout(self) -> _Lines:
        if self._out is None:
            self._out = _Lines((ENGINE(self._task) if self._task else "").splitlines(keepends=True))
            self.returncode = 0
        return self._out

    def poll(self) -> int | None:
        return self.returncode

    def wait(self, timeout: float | None = None) -> int:
        return self.returncode or 0

    def terminate(self) -> None:
        self.returncode = self.returncode if self.returncode is not None else -15

    kill = terminate

    def communicate(self, input: str | None = None, timeout: float | None = None) -> tuple[str, str]:
        if input:
            self.write(input)
        return "".join(self.stdout), ""


# ---- modules the browser has not got -------------------------------------------------------------------------------

def _stub_modules(cores: int) -> None:
    from bp_studio import milp

    for name in ("ortools", "ortools.sat", "ortools.sat.python"):
        sys.modules.setdefault(name, types.ModuleType(name))
    sys.modules["ortools.sat.python.cp_model"] = milp
    sys.modules["ortools.sat.python"].cp_model = milp  # type: ignore[attr-defined]

    for name in ("lupa", "lupa.lua52", "git", "uvicorn"):  # uvicorn: only to start the desktop server
        sys.modules.setdefault(name, types.ModuleType(name))
    # Pillow draws icons from the game's files; the page brings its icons ready, so it is never called here
    pil, image = types.ModuleType("PIL"), types.ModuleType("PIL.Image")
    pil.Image = image  # type: ignore[attr-defined]
    sys.modules.setdefault("PIL", pil)
    sys.modules.setdefault("PIL.Image", image)
    fuzz = types.ModuleType("thefuzz")
    process = types.ModuleType("thefuzz.process")
    process.extractOne = lambda query, choices, *a, **k: None  # type: ignore[attr-defined]  # only for hints in errors
    process.extract = lambda query, choices, *a, **k: []  # type: ignore[attr-defined]
    fuzz.process = process  # type: ignore[attr-defined]
    sys.modules["thefuzz"], sys.modules["thefuzz.process"] = fuzz, process

    ps = types.ModuleType("psutil")
    memory = types.SimpleNamespace(total=8 << 30, available=4 << 30, percent=50.0, used=4 << 30)

    class Process:
        def __init__(self, pid: int | None = None) -> None:
            self.pid = pid or 1

        def memory_info(self) -> Any:
            return types.SimpleNamespace(rss=0, vms=0)

        def cpu_percent(self, interval: float | None = None) -> float:
            return 0.0

        def children(self, recursive: bool = False) -> list[Any]:
            return []

        def nice(self, *a: Any) -> int:
            return 0

        def cpu_affinity(self, *a: Any) -> list[int]:
            return list(range(cores))

        def is_running(self) -> bool:
            return True

    ps.Process = Process  # type: ignore[attr-defined]
    ps.cpu_count = lambda logical=True: cores  # type: ignore[attr-defined]
    ps.cpu_percent = lambda interval=None, percpu=False: [0.0] * cores if percpu else 0.0  # type: ignore[attr-defined]
    ps.virtual_memory = lambda: memory  # type: ignore[attr-defined]
    ps.NoSuchProcess = ps.AccessDenied = ps.Error = type("PsError", (Exception,), {})  # type: ignore[attr-defined]
    ps.BELOW_NORMAL_PRIORITY_CLASS = ps.IDLE_PRIORITY_CLASS = 0  # type: ignore[attr-defined]
    sys.modules["psutil"] = ps


def _plain_fastapi() -> None:
    """FastAPI runs ordinary functions in threads (anyio); here they run in place."""
    import typing_extensions

    # Pyodide v314.0.8 ships an older typing_extensions with `Sentinel` but not `sentinel` (needed by anyio 4.16+)
    if not hasattr(typing_extensions, "sentinel"):
        typing_extensions.sentinel = getattr(typing_extensions, "Sentinel", lambda _name: object())  # type: ignore[attr-defined]

    import fastapi.concurrency
    import fastapi.routing
    import starlette.concurrency

    async def run_in_threadpool(func: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        return func(*args, **kwargs)

    for mod in (starlette.concurrency, fastapi.concurrency, fastapi.routing):
        if hasattr(mod, "run_in_threadpool"):
            mod.run_in_threadpool = run_in_threadpool  # type: ignore[attr-defined]
    try:
        import fastapi.dependencies.utils as deps

        if hasattr(deps, "run_in_threadpool"):
            deps.run_in_threadpool = run_in_threadpool  # type: ignore[attr-defined]
    except ImportError:
        pass


def install(
    engine: Callable[[str], str], home: str, cores: int, solve_lp: Callable[[str, str], str],
    simulate: Callable[[str], str] | None = None,
) -> None:
    """Call once, before anything of the program is imported."""
    global ENGINE
    ENGINE = engine
    os.environ["BP_STUDIO_HOME"] = home
    Path(home).mkdir(parents=True, exist_ok=True)
    threading.Thread = WebThread  # type: ignore[misc]
    import time

    time.time, time.monotonic, time.perf_counter = _clock(time.time), _clock(time.monotonic), _clock(time.perf_counter)
    for mod in (cf, sys.modules.get("concurrent.futures.thread"), sys.modules.get("concurrent.futures.process")):
        if mod is not None:
            mod.ThreadPoolExecutor = SyncExecutor  # type: ignore[attr-defined]
            mod.ProcessPoolExecutor = SyncExecutor  # type: ignore[attr-defined]
    _stub_modules(cores)
    os.cpu_count = lambda: cores  # Python in the browser says 1: searches then ran on one thread (1.1)
    from bp_studio import milp

    milp.SOLVE = solve_lp
    _plain_fastapi()

    from bp_studio import paths

    # The program checks that the engine is there before it searches: an empty file stands for it
    Path(paths.ENGINE).parent.mkdir(parents=True, exist_ok=True)
    Path(paths.ENGINE).touch()
    import bp_studio.procs as procs
    import bp_studio.vlsi_bridge as vb

    procs.run_stoppable = run_stoppable
    vb.run_stoppable = run_stoppable
    vb.subprocess = types.SimpleNamespace(**{**{k: getattr(subprocess, k) for k in dir(subprocess) if not k.startswith("_")},
                                             "Popen": EnginePopen})
    import bp_studio.assemble as assemble

    assemble.run_stoppable = run_stoppable
    import bp_studio.simulator as simulator

    simulator.IN_PAGE = simulate  # without it the program has nothing to check a layout with

    import bp_studio.cell_store as cell_store

    tag_file = DATA / "engine_tag.txt"
    if tag_file.is_file():  # the cells that come with the page were made by the desktop engine of this version
        tag = tag_file.read_text(encoding="utf-8").strip()
        cell_store.engine_tag = lambda: tag  # type: ignore[assignment]

    import bp_studio.locale_names as locale_names

    def names(lang: str) -> dict[str, str]:
        f = DATA / "names" / f"{lang}.json"
        return json.loads(f.read_text(encoding="utf-8")) if f.is_file() else {}

    locale_names.names = names  # type: ignore[assignment]

    import bp_studio.server as server
    from bp_studio.server import app

    server.game_check = lambda: {"problem": None}  # no game here and nothing missing: no notice above the drawing
    server.icons_available = lambda: True  # the icons came with the page (the service worker serves api/icon/<name>)
    app.user_middleware = [m for m in app.user_middleware if "BaseHTTPMiddleware" not in repr(m.cls)]
    app.middleware_stack = None  # built again without the check of origins: there is no server to protect


# ---- the page's requests -------------------------------------------------------------------------------------------

def _drive(coro: Any) -> None:
    """Runs a coroutine that never has to wait (no network, no threads) to its end."""
    try:
        while True:
            coro.send(None)
    except StopIteration:
        return


def request(method: str, path: str, query: str = "", body: bytes = b"", headers: dict[str, str] | None = None) -> dict[str, Any]:
    """One request of the page, answered by the app: {"status", "headers", "body" (bytes)}."""
    from bp_studio.server import app

    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method.upper(), "scheme": "http",
        "path": path, "raw_path": path.encode(), "query_string": query.encode(), "root_path": "",
        "headers": [(k.lower().encode(), str(v).encode()) for k, v in (headers or {}).items()],
        "client": ("127.0.0.1", 0), "server": ("127.0.0.1", 80),
    }
    sent = False
    out: dict[str, Any] = {"status": 500, "headers": {}, "body": b""}
    parts: list[bytes] = []

    async def receive() -> dict[str, Any]:
        nonlocal sent
        if sent:
            return {"type": "http.disconnect"}
        sent = True
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(message: dict[str, Any]) -> None:
        if message["type"] == "http.response.start":
            out["status"] = message["status"]
            out["headers"] = {k.decode(): v.decode() for k, v in message.get("headers", [])}
        elif message["type"] == "http.response.body":
            parts.append(message.get("body", b""))

    _drive(app(scope, receive, send))
    out["body"] = b"".join(parts)
    return out


def request_js(method: str, path: str, query: str, body: Any, headers_json: str) -> tuple[int, str, bytes]:
    """`request` for the worker's JS: the body comes as a JS Uint8Array (or None)."""
    raw = b"" if body is None or type(body).__name__ == "JsNull" else bytes(body.to_py()) if hasattr(body, "to_py") else bytes(body)
    r = request(method, path, query, raw, json.loads(headers_json or "{}"))
    return r["status"], json.dumps(r["headers"]), r["body"]


# ---- what the program wrote: kept by the page in the browser's own storage (IndexedDB) -----------------------------

_SEEN: dict[str, tuple[float, int]] = {}
KEEP_LARGEST = 32 << 20  # bigger files (none expected) are not kept between visits


def changed_files(home: str) -> tuple[list[tuple[str, bytes]], list[str]]:
    """Files under `home` written or removed since the last call: (path, content) and removed paths."""
    now: dict[str, tuple[float, int]] = {}
    for root, _dirs, files in os.walk(home):
        for f in files:
            p = os.path.join(root, f)
            try:
                st = os.stat(p)
            except OSError:
                continue
            if st.st_size <= KEEP_LARGEST:
                now[p] = (st.st_mtime, st.st_size)
    put = [(p, Path(p).read_bytes()) for p, s in now.items() if _SEEN.get(p) != s]
    gone = [p for p in _SEEN if p not in now]
    _SEEN.clear()
    _SEEN.update(now)
    return put, gone
