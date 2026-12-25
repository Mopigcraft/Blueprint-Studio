"""MCP server of Blueprint Studio over stdio: `python -m bp_studio.mcp_server`. Instructions: docs/mcp.md.

Written by hand (no new dependency): JSON-RPC 2.0, one message a line. It speaks both kinds of the Model Context
Protocol: with `initialize` (2024-11-05 to 2025-11-25, what clients use today) and with the version in every request
(2026-07-28). Only protocol messages go to stdout; everything else goes to stderr.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import threading
from typing import Any, BinaryIO

LEGACY = ("2025-11-25", "2025-06-18", "2024-11-05")  # newest first
MODERN = ("2026-07-28",)
VERSION_KEY = "io.modelcontextprotocol/protocolVersion"
MAX_LINE = 10_000_000  # bytes; the longest blueprint string is 4 million characters
MOST_CALLS = 16  # tool calls at the same time
INSTRUCTIONS = (
    "Blueprint Studio designs, checks and improves Factorio 2.1 + Space Age blueprints on this computer. "
    "Typical use: find_recipes (exact name) -> plan_factory -> design_blueprint -> design_status until done -> give the player "
    "the blueprint string. Defaults are end game: say what the player has with tech_stage or researched. "
    "design_mall makes a mall (many building items in small amounts). With max_entities, design_status cuts a big layout into pieces. "
    "Always say whether a rate was measured in the game or only in the simulator."
)


class Server:
    def __init__(self, studio: Any, out: BinaryIO) -> None:
        self.studio, self.out = studio, out
        self.writing = threading.Lock()
        self.calls: dict[Any, threading.Event] = {}  # request id -> it was cancelled
        self.calls_lock = threading.Lock()

    def send(self, message: dict[str, Any]) -> None:
        line = json.dumps(message, ensure_ascii=True, separators=(",", ":")).encode("ascii") + b"\n"
        with self.writing:
            try:
                self.out.write(line)
                self.out.flush()
            except OSError:
                logging.warning("The client is gone.")

    def error(self, request_id: Any, code: int, text: str, data: Any = None) -> None:
        self.send({"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": text, **({"data": data} if data else {})}})

    def result(self, request_id: Any, result: dict[str, Any], modern: bool) -> None:
        if modern:
            result = {"resultType": "complete", **result}
        self.send({"jsonrpc": "2.0", "id": request_id, "result": result})

    def line(self, raw: bytes) -> None:
        try:
            message = json.loads(raw.decode("utf-8-sig"))
        except (ValueError, RecursionError):
            return self.error(None, -32700, "Parse error: a message is one line of JSON.")
        if not isinstance(message, dict):
            return self.error(None, -32600, "Invalid request: one JSON object a line (no batches).")
        method, request_id = message.get("method"), message.get("id")
        params = message.get("params") if isinstance(message.get("params"), dict) else {}
        if not isinstance(method, str):
            return None  # a response: this server asks nothing
        if "id" not in message:
            if method == "notifications/cancelled" and isinstance(params.get("requestId"), (str, int)):
                with self.calls_lock:
                    if cancelled := self.calls.get(params["requestId"]):
                        cancelled.set()
            return None
        if not isinstance(request_id, (str, int)):
            return self.error(None, -32600, "Invalid request: id must be a string or a number.")
        meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
        version = meta.get(VERSION_KEY)
        if version is not None and version not in MODERN:
            return self.error(request_id, -32022, "Unsupported protocol version", {"supported": [*MODERN, *LEGACY], "requested": version})
        try:
            self.request(request_id, method, params, version is not None)
        except Exception as exc:  # noqa: BLE001 - one bad request must not end the server
            logging.exception("Request %s failed", method)
            self.error(request_id, -32603, f"Internal error: {type(exc).__name__}")
        return None

    def request(self, request_id: Any, method: str, params: dict[str, Any], modern: bool) -> None:
        from bp_studio import __version__
        from bp_studio.mcp_tools import TOOL_BY_NAME, TOOLS

        info = {"name": "blueprint-studio", "title": "Blueprint Studio", "version": __version__}
        if method == "initialize":
            asked = params.get("protocolVersion")
            self.result(request_id, {"protocolVersion": asked if asked in LEGACY else LEGACY[0], "capabilities": {"tools": {}},
                                     "serverInfo": info, "instructions": INSTRUCTIONS}, False)
        elif method == "server/discover":
            self.result(request_id, {"supportedVersions": list(MODERN), "capabilities": {"tools": {}}, "instructions": INSTRUCTIONS,
                                     "ttlMs": 3_600_000, "cacheScope": "public",
                                     "_meta": {"io.modelcontextprotocol/serverInfo": info}}, True)
        elif method == "ping":
            self.result(request_id, {}, modern)
        elif method == "tools/list":
            self.result(request_id, {"tools": TOOLS, **({"ttlMs": 3_600_000, "cacheScope": "public"} if modern else {})}, modern)
        elif method == "tools/call":
            name, args = params.get("name"), params.get("arguments", {})
            if not isinstance(name, str) or name not in TOOL_BY_NAME:
                return self.error(request_id, -32602, f"Unknown tool. There are: {', '.join(TOOL_BY_NAME)}.")
            cancelled = threading.Event()
            with self.calls_lock:
                if len(self.calls) >= MOST_CALLS or request_id in self.calls:
                    return self.error(request_id, -32600, "Too many calls at once, or this id is in use.")
                self.calls[request_id] = cancelled
            threading.Thread(target=self.call, args=(request_id, name, args, cancelled, modern), daemon=True).start()
        else:
            self.error(request_id, -32601, f"Method not found: {method[:80]}")

    def call(self, request_id: Any, name: str, args: Any, cancelled: threading.Event, modern: bool) -> None:
        from bp_studio.mcp_tools import ToolError

        try:
            try:
                answer, bad = json.dumps(self.studio.call(name, args, cancelled), ensure_ascii=False, separators=(",", ":")), False
            except ToolError as exc:
                answer, bad = str(exc), True
            except ValueError as exc:  # what the app itself refuses
                answer, bad = str(exc)[:500], True
            except Exception as exc:  # noqa: BLE001 - the agent is told, the server goes on
                logging.exception("Tool %s failed", name)
                answer, bad = f"{name} failed inside Blueprint Studio: {type(exc).__name__}: {str(exc)[:300]}", True
            if not cancelled.is_set():  # a cancelled request gets no answer
                self.result(request_id, {"content": [{"type": "text", "text": answer}], "isError": bad}, modern)
        finally:
            with self.calls_lock:
                self.calls.pop(request_id, None)

    def serve(self, inp: BinaryIO) -> None:
        while raw := inp.readline(MAX_LINE):
            if len(raw) >= MAX_LINE and not raw.endswith(b"\n"):
                while raw and not raw.endswith(b"\n"):
                    raw = inp.readline(MAX_LINE)
                self.error(None, -32700, "Parse error: the message is too long.")
            elif raw.strip():
                self.line(raw)


def _take_the_streams() -> tuple[BinaryIO, BinaryIO]:
    """Keep the real stdin and stdout for the protocol. Whatever else prints (the app, a library, a program it starts)
    goes to stderr, and no program it starts can read the messages of the client."""
    inp = os.fdopen(os.dup(0), "rb")
    out = os.fdopen(os.dup(1), "wb")
    nothing = os.open(os.devnull, os.O_RDONLY)
    os.dup2(nothing, 0)
    os.close(nothing)
    os.dup2(2, 1)
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    sys.stdin = open(os.devnull, encoding="utf-8")  # noqa: SIM115
    sys.stdout = sys.stderr
    return inp, out


def _end_children() -> None:
    import psutil

    for child in psutil.Process().children(recursive=True):
        try:
            child.kill()
        except psutil.Error:
            pass


def main() -> None:
    ap = argparse.ArgumentParser(description="Blueprint Studio as an MCP server (stdio).")
    ap.add_argument("--no-game", action="store_true", help="never start Factorio: every rate comes from the simulator")
    ap.add_argument("--threads", type=int, default=0, help="processor threads a search may use (default 8, at most 75%% of them)")
    args = ap.parse_args()
    if args.no_game:
        os.environ["BP_STUDIO_NO_GAME"] = "1"
    inp, out = _take_the_streams()
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(asctime)s %(name)s: %(message)s")

    from bp_studio.mcp_tools import DEFAULT_THREADS, Studio

    studio = Studio(args.threads or DEFAULT_THREADS)
    logging.info("Blueprint Studio MCP server ready.")
    try:
        Server(studio, out).serve(inp)
    except KeyboardInterrupt:
        pass
    finally:
        studio.stop_all()  # the client closed stdin: nothing may keep running
        _end_children()


if __name__ == "__main__":
    main()
