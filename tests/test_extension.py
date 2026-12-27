"""The program as an extension for AI assistants: its manifest and its entry in the registry of MCP servers."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from build_helper import extension  # noqa: E402

from bp_studio.mcp_tools import TOOLS  # noqa: E402


def test_the_extension_starts_the_packed_program_and_the_registry_knows_its_sum(tmp_path: Path) -> None:
    import hashlib
    import zipfile

    (tmp_path / "BlueprintStudio").mkdir()
    (tmp_path / "BlueprintStudio" / "BlueprintStudio.exe").write_bytes(b"program")
    made = extension(tmp_path, "9.8.7")
    with zipfile.ZipFile(made) as z:
        says = json.loads(z.read("manifest.json"))
        assert says["server"]["entry_point"] in z.namelist()
    assert says["server"]["mcp_config"] == {"command": "${__dirname}/" + says["server"]["entry_point"], "args": ["mcp"], "env": {}}
    assert [t["name"] for t in says["tools"]] == [t["name"] for t in TOOLS]
    entry = json.loads((tmp_path / "server.json").read_text(encoding="utf-8"))
    assert len(entry["description"]) <= 100  # the registry takes no more
    [package] = entry["packages"]
    assert package["fileSha256"] == hashlib.sha256(made.read_bytes()).hexdigest()
    assert package["identifier"].endswith(f"/v9.8.7/{made.name}")
    if (flow := ROOT / "public" / ".github" / "workflows" / "release.yml").is_file():
        assert "dist/blueprint-studio-mcp-*-windows.mcpb" in flow.read_text(encoding="utf-8")


@pytest.mark.parametrize("ask", [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}}])
def test_the_program_speaks_to_an_assistant_when_asked(ask: dict) -> None:
    done = subprocess.run([sys.executable, "-m", "bp_studio.helper", "mcp", "--no-game"], input=json.dumps(ask) + "\n", capture_output=True, text=True, encoding="utf-8",
                          timeout=60, cwd=ROOT, env={**__import__("os").environ, "PYTHONPATH": str(ROOT / "src")})
    [line] = done.stdout.splitlines()  # nothing else on this output
    assert json.loads(line)["result"]["serverInfo"]["name"]
