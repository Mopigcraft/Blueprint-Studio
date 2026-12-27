"""The helper (1.0.0): Blueprint Studio packed as one program for Windows. It starts the app on this computer, opens the
page in the browser and stays in a small window; closing the window stops it. `BlueprintStudio.exe mcp` is the server for AI
assistants instead (docs/mcp.md). Built by tools/build_helper.py."""

from __future__ import annotations

import http.client
import json
import os
import multiprocessing
import socket
import sys
import threading
import urllib.request
import webbrowser

PORT = int(os.environ.get("BP_STUDIO_PORT") or 8765)  # another port for a second copy (tests)
PAGE = f"http://127.0.0.1:{PORT}/"


def _ours() -> str | None:
    """The version of a Blueprint Studio already answering on the port, else None."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/api/boot", timeout=2) as r:
            return json.load(r).get("version") or None
    except (OSError, ValueError, AttributeError, http.client.HTTPException):  # something else answers there
        return None


def _busy() -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", PORT)) == 0


def main() -> None:
    multiprocessing.freeze_support()  # the search runs parts in other processes of this same program
    if sys.argv[1:2] == ["mcp"]:  # nothing may be printed: the assistant reads this output
        from bp_studio.mcp_server import main as assistant

        del sys.argv[1]
        assistant()
        return
    from bp_studio import __version__

    print(f"Blueprint Studio {__version__}\n")
    running = _ours()
    if running:
        print(f"Blueprint Studio {running} is already running: opening the page.")
        webbrowser.open(PAGE)
        return
    if _busy():
        print(f"Another program uses port {PORT}. Close it and start Blueprint Studio again.")
        input("Press Enter to close this window.")
        sys.exit(1)
    print(f"Running at {PAGE}")
    print("The page opens in your browser. Keep this window open while you use Blueprint Studio; close it to stop.\n")
    threading.Timer(1.5, lambda: webbrowser.open(PAGE)).start()
    from bp_studio.server import main as serve

    serve(["--port", str(PORT)])


if __name__ == "__main__":
    main()
