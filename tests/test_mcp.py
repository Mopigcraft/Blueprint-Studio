"""The MCP server, talked to as a client does it: a real process, one JSON message a line. It runs without the game."""

import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time

import pytest

from bp_studio import own, paths, simulator
from bp_studio.rivals import decode, encode

SRC = Path(__file__).parent.parent / "src"
needs_tools = pytest.mark.skipif(not (simulator.SIM_BIN.is_file() and paths.ENGINE.is_file()), reason="the engine and the simulator are not built")

# A red-belt, early-game factory: small and quick to search
EC = dict(recipe="electronic-circuit", rate_per_sec=4, modules="none", belt="transport-belt", inserter="fast-inserter",
          machines={"electronics": "assembling-machine-2"})


class Client:
    def __init__(self, folder: Path) -> None:
        env = os.environ | {"PYTHONPATH": str(SRC), "BP_STUDIO_SAVES": str(folder / "saves"), "BP_STUDIO_SETTINGS": str(folder / "settings.json"),
                            "BP_STUDIO_CELLS": str(folder / "cells")}
        self.log = open(folder / "server.log", "wb")  # noqa: SIM115
        self.proc = subprocess.Popen([sys.executable, "-m", "bp_studio.mcp_server", "--no-game", "--threads", "4"],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.log, env=env)
        self.lines: queue.Queue[bytes] = queue.Queue()
        self.n = 0
        threading.Thread(target=lambda: [self.lines.put(x) for x in self.proc.stdout], daemon=True).start()

    def raw(self, data: bytes) -> None:
        self.proc.stdin.write(data + b"\n")
        self.proc.stdin.flush()

    def send(self, method: str, params: dict | None = None, notify: bool = False) -> int:
        self.n += 1
        self.raw(json.dumps({"jsonrpc": "2.0", "method": method, "params": params or {}} | ({} if notify else {"id": self.n})).encode())
        return self.n

    def read(self, timeout: float = 60) -> dict:
        message = json.loads(self.lines.get(timeout=timeout))  # anything else on stdout fails here
        assert message["jsonrpc"] == "2.0"
        return message

    def rpc(self, method: str, params: dict | None = None) -> dict:
        number = self.send(method, params)
        message = self.read(120)
        assert message["id"] == number
        return message

    def tool(self, _tool: str, **args: object) -> dict:
        result = self.rpc("tools/call", {"name": _tool, "arguments": args})["result"]
        assert not result["isError"], result["content"][0]["text"]
        return json.loads(result["content"][0]["text"])

    def refused(self, _tool: str, **args: object) -> str:
        result = self.rpc("tools/call", {"name": _tool, "arguments": args})["result"]
        assert result["isError"], result
        return result["content"][0]["text"]

    def finish(self, job_id: str, seconds: float = 400) -> dict:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            status = self.tool("design_status", job_id=job_id, wait_sec=30)
            if status["state"] not in ("queued", "running"):
                return status
        raise AssertionError("the job did not finish")

    def close(self) -> int:
        self.proc.stdin.close()
        try:
            return self.proc.wait(30)
        finally:
            self.proc.kill()
            self.log.close()


@pytest.fixture
def client(tmp_path: Path):
    c = Client(tmp_path)
    c.folder = tmp_path
    c.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}})
    c.send("notifications/initialized", notify=True)
    yield c
    c.close()


def test_handshake_list_and_both_kinds_of_protocol(client: Client) -> None:
    assert client.rpc("initialize", {"protocolVersion": "2025-11-25"})["result"]["protocolVersion"] == "2025-11-25"
    assert client.rpc("initialize", {"protocolVersion": "1999-01-01"})["result"]["protocolVersion"] == "2025-11-25"
    assert client.rpc("ping")["result"] == {}
    tools = client.rpc("tools/list")["result"]["tools"]
    assert [t["name"] for t in tools] == ["plan_factory", "design_blueprint", "design_mall", "design_platform", "design_ship", "design_scrap_order", "design_power_plant", "design_status", "stop_design",
                                          "check_blueprint", "improve_blueprint", "find_recipes"]
    assert all(t["inputSchema"]["additionalProperties"] is False and len(t["description"]) > 80 for t in tools)

    meta = {"_meta": {"io.modelcontextprotocol/protocolVersion": "2026-07-28", "io.modelcontextprotocol/clientCapabilities": {}}}
    found = client.rpc("server/discover", meta)["result"]
    assert found["resultType"] == "complete" and found["supportedVersions"] == ["2026-07-28"]
    listed = client.rpc("tools/list", meta)["result"]
    assert listed["resultType"] == "complete" and listed["cacheScope"] == "public"
    called = client.rpc("tools/call", meta | {"name": "find_recipes", "arguments": {"query": "green circuit"}})["result"]
    assert called["resultType"] == "complete" and "electronic-circuit" in called["content"][0]["text"]
    old = {"_meta": {"io.modelcontextprotocol/protocolVersion": "1900-01-01"}}
    error = client.rpc("tools/list", old)["error"]
    assert error["code"] == -32022 and "2026-07-28" in error["data"]["supported"]


def test_gears_before_logistics(client: Client) -> None:
    """Only layouts with undergrounds were found, and the agent was told not to build them."""
    job = client.tool("design_blueprint", recipe="iron-gear-wheel", rate_per_sec=2, tech_stage="start", max_time_sec=20)["job_id"]
    done = client.finish(job)
    assert done["state"] == "done" and "not_allowed" not in done
    assert set(done["best"]["materials"]) <= {"transport-belt", "inserter", "long-handed-inserter", "small-electric-pole", "assembling-machine-1"}
    assert done["best"]["measured_per_sec"] >= 2


def test_bad_messages_leave_the_server_running(client: Client) -> None:
    for data, code in ((b"{not json", -32700), (b"[1,2]", -32600), (b"[" * 100_000, -32700), (b"x" * 11_000_000, -32700),
                       (b'{"jsonrpc":"2.0","id":{},"method":"ping"}', -32600)):
        client.raw(data)
        assert client.read()["error"]["code"] == code
    assert client.rpc("resources/list")["error"]["code"] == -32601
    assert client.rpc("tools/call", {"name": "rm", "arguments": {}})["error"]["code"] == -32602
    client.send("notifications/unknown", notify=True)
    assert client.rpc("ping")["result"] == {}


def test_recipes_and_plan(client: Client) -> None:
    found = client.tool("find_recipes", query="circuit")
    assert "electronic-circuit" in [r["name"] for r in found["recipes"]]
    bad = client.tool("find_recipes", query="spidertron")["recipes"]
    assert bad and not bad[0]["supported"] and bad[0]["why_not"]
    assert client.tool("find_recipes", query="zzzz")["found"] == 0

    loop = client.tool("plan_factory", recipe="kovarex-enrichment-process", rate_per_sec=0.1)
    assert "'uranium-235': 80" in loop["feeds_itself"] and "uranium-235" not in loop["inputs_per_sec"]
    plan = client.tool("plan_factory", **EC)
    assert "feeds_itself" not in plan
    assert {s["recipe"]: s["machine"] for s in plan["stages"]} == {"copper-cable": "assembling-machine-2", "electronic-circuit": "assembling-machine-2"}
    assert plan["inputs_per_sec"] == {"copper-plate": 6.0, "iron-plate": 4.0} and "nothing was laid out" in plan["basis"]


@pytest.mark.parametrize(("tool", "args", "says"), [
    ("plan_factory", {"recipe": "electronic-circut", "rate_per_sec": 1}, "electronic-circuit"),
    ("plan_factory", {"recipe": "spidertron", "rate_per_sec": 1}, "not supported"),
    ("plan_factory", {"recipe": "iron-plate"}, "'rate_per_sec' is missing"),
    ("plan_factory", {"recipe": "iron-plate", "rate_per_sec": 1000}, "at most 240"),
    ("plan_factory", {"recipe": "iron-plate", "rate_per_sec": float("nan")}, "type number"),
    ("plan_factory", {"recipe": "iron-plate", "rate_per_sec": True}, "type number"),
    ("plan_factory", {"recipe": "iron-plate", "rate_per_sec": 1, "belt": "gold-belt"}, "must be one of"),
    ("plan_factory", {"recipe": "iron-plate", "rate_per_sec": 1, "external_items": ["unobtainium"]}, "unknown item"),
    ("plan_factory", {"recipe": "iron-plate", "rate_per_sec": 1, "save_to": "C:/x"}, "unknown field 'save_to'"),
    ("design_blueprint", {"recipe": "iron-plate", "rate_per_sec": 1, "max_time_sec": 100_000}, "at most 300"),
    ("design_status", {"job_id": "design_nothing"}, "Unknown job_id"),
    ("stop_design", {"job_id": "x" * 100}, "too long"),
    ("check_blueprint", {"blueprint": "hello"}, "not a blueprint string"),
    ("check_blueprint", {"blueprint": "0" + "A" * 4_000_001}, "too long"),
    ("check_blueprint", {"blueprint": "0eJw=", "path": "C:/secret.txt"}, "unknown field"),
    ("improve_blueprint", {"blueprint": "0eJw=", "goal": "prettier"}, "must be one of"),
    ("find_recipes", {"query": "  "}, "empty"),
    ("plan_factory", {"recipe": "chemical-science-pack", "rate_per_sec": 1, "tech_stage": "early"}, "Not researched"),
    ("design_blueprint", {"recipe": "iron-plate", "rate_per_sec": 1, "tech_stage": "late"}, "must be one of"),
    ("design_blueprint", {"recipe": "iron-plate", "rate_per_sec": 1, "researched": ["no-such-thing"]}, "no-such-thing"),
    ("design_mall", {}, "products"),
    ("design_power_plant", {"kind": "steam"}, "megawatts"),
    ("design_power_plant", {"kind": "steam", "megawatts": 2900}, "from 1 to 2000"),
    ("design_power_plant", {"kind": "wind", "megawatts": 9}, "steam"),
    ("design_mall", {"products": ["inserterr"]}, "inserter"),
    ("design_mall", {"products": ["inserter"], "fill_minutes": 0}, "at least 1"),
    ("design_mall", {"products": ["inserter"], "chest": "wooden-chest-9"}, "must be one of"),
    ("design_mall", {"products": ["inserter"], "max_entities": 10}, "at least 50"),
    ("design_status", {"job_id": "design_nothing", "max_entities": 6000}, "at most 5000"),
])
def test_wrong_input_says_what_to_change(client: Client, tool: str, args: dict, says: str) -> None:
    assert says in client.refused(tool, **args)


@needs_tools
def test_plan_design_check_improve(client: Client) -> None:
    client.tool("plan_factory", **EC)
    job = client.tool("design_blueprint", max_time_sec=30, **EC)["job_id"]
    done = client.finish(job)
    assert done["state"] == "done", done
    best = done["best"]
    assert best["rate_source"] == "simulator" and best["reaches_target"] and best["measured_per_sec"] >= 3.9
    assert {p["item"]: p["way"] for p in best["ports"]} == {"copper-plate": "in", "iron-plate": "in", "electronic-circuit": "out"}
    assert best["materials"]["assembling-machine-2"] >= 7
    blueprint = done["blueprint"]
    assert blueprint.startswith("0") and "blueprint" not in client.tool("design_status", job_id=job, include_blueprint=False)

    checked = client.tool("check_blueprint", blueprint=blueprint, wait_sec=60)
    assert checked["state"] == "done", checked
    result = checked["result"]
    assert result["product"] == "electronic-circuit" and result["rate_source"] == "simulator" and result["inputs"]
    assert result["rate_per_sec"] > 0 and result["limited_by"] and "{" not in result["limited_by"]

    better = client.tool("improve_blueprint", blueprint=blueprint, goal="faster", top_belt="fast-transport-belt", seconds=10)
    answer = client.finish(better["job_id"])
    assert answer["state"] == "done", answer
    if answer["improved"]:
        assert answer["improved"]["rate_per_sec"] > answer["blueprint_now"]["rate_per_sec"] and answer["blueprint"].startswith("0")
    else:
        assert answer["why"]

    # the player's saves and settings are left alone
    assert not (client.folder / "saves").exists() or not list((client.folder / "saves").glob("*.json"))
    assert not (client.folder / "settings.json").exists()


def things(blueprint: str, dx: float = 0, dy: float = 0) -> list[tuple]:
    """Every entity of a blueprint, moved so that its top left tile is (dx, dy)."""
    found = decode(blueprint)["blueprint"]["entities"]
    return [(e["name"], e["position"]["x"] + dx, e["position"]["y"] + dy, e.get("direction", 0), e.get("recipe")) for e in found]


def same_when_put_together(status: dict, most: int) -> None:
    """The pieces with their offsets are the whole layout: nothing twice, nothing lost."""
    pieces = status["chunks"]
    assert len(pieces) > 1 and [p["index"] for p in pieces] == list(range(1, len(pieces) + 1))
    assert all(p["total"] == len(pieces) and p["entities_count"] <= most for p in pieces)
    assert sum(p["entities_count"] for p in pieces) == status["best"]["entities_total"]
    whole = sorted((n, d, r or "") for n, _, _, d, r in things(status["blueprint"]))
    assert sorted((n, d, r or "") for p in pieces for n, _, _, d, r in things(p["blueprint"])) == whole
    bought: dict[str, int] = {}
    for p in pieces:
        for name, count in p["materials"].items():
            bought[name] = bought.get(name, 0) + count
    assert bought == status["best"]["materials"]


@needs_tools
def test_design_for_a_young_base_in_pieces_and_on_small_ground(client: Client) -> None:
    order = dict(recipe="automation-science-pack", rate_per_sec=1, tech_stage="early")
    plan = client.tool("plan_factory", **order)
    assert plan["gear"]["belt"] == "transport-belt" and plan["gear"]["modules"] == "none" and plan["entities_total"] > 0
    started = client.tool("design_blueprint", max_time_sec=15, **order)
    assert started["gear"] == plan["gear"]
    done = client.finish(started["job_id"])
    best = done["best"]
    assert done["state"] == "done" and best["reaches_target"] and "chunks" not in done and "not_allowed" not in done
    assert best["entities_total"] == sum(best["materials"].values()) == len(things(done["blueprint"])) and "modules" not in best
    assert not {"fast-transport-belt", "assembling-machine-2", "beacon", "stack-inserter"} & set(best["materials"])

    cut = client.tool("design_status", job_id=started["job_id"], max_entities=50)
    same_when_put_together(cut, 50)
    assert "chunks" not in client.tool("design_status", job_id=started["job_id"], max_entities=5000)

    small = client.tool("design_status", job_id=started["job_id"], max_width=3, max_height=3)
    assert small["fits_size"] is False and "smallest is" in small["size_note"]
    assert client.tool("design_status", job_id=started["job_id"], max_width=500)["fits_size"] is True


@needs_tools
def test_mall_with_stations_says_which_pipe_to_connect(client: Client) -> None:
    started = client.tool("design_mall", products=["inserter", "turbo-splitter", "fusion-reactor"], search_sec=0, max_entities=60)
    assert "left_out" not in started
    done = client.finish(started["job_id"])
    best = done["best"]
    assert best["products"] == 3
    assert best["other_planets"] == {"turbo-splitter": "vulcanus", "fusion-reactor": "aquilo"} and best["fluid_inputs"] == []
    split = next(b for b in done["blocks"] if b.get("build_on") == "vulcanus")
    assert [(f["item"], f["station_of"]) for f in split["fluid_inputs"]] == [("lubricant", "turbo-splitter")]
    assert {"tungsten-plate", "quantum-processor"} <= set(best["requester_items"])
    assert [b.get("station", False) for b in done["blocks"]][-2:] == [True, True]
    assert not {"foundry", "cryogenic-plant"} & set(best["materials"])  # they stand on the page of their planet


@needs_tools
def test_mall_from_order_to_blueprint(client: Client) -> None:
    products = ["transport-belt", "underground-belt", "splitter", "inserter", "long-handed-inserter", "assembling-machine-1", "pipe"]
    started = client.tool("design_mall", products=[*products, "sulfuric-acid"], machine="assembling-machine-1", pole="small-electric-pole",
                          fill_minutes=20, search_sec=2, max_entities=60)
    assert started["job_id"].startswith("mall_") and "sulfuric-acid" in started["left_out"]
    done = client.finish(started["job_id"])
    assert done["state"] == "done" and done["kind"] == "mall", done
    best = done["best"]
    assert best["products"] == len(products) <= best["machines"] and best["fill_minutes"] > 0 and "not measured" in best["fill_minutes_source"]
    assert best["width"] * best["height"] == best["area"] and best["inputs"]
    placed = things(done["blueprint"])
    assert best["entities_total"] == len(placed) == sum(best["materials"].values())
    assert {r for *_, r in placed if r} >= set(products)
    assert not {"assembling-machine-2", "medium-electric-pole", "fast-transport-belt"} & set(best["materials"])
    assert done["blocks"] and {p for b in done["blocks"] for p in b["products"]} == set(products)
    assert all(len(things(b["blueprint"])) == b["entities_total"] for b in done["blocks"])
    same_when_put_together(done, 60)
    assert "blueprint" not in client.tool("design_status", job_id=started["job_id"], include_blueprint=False)


@needs_tools
def test_a_mall_waits_in_the_queue_and_can_be_stopped(client: Client) -> None:
    first = client.tool("design_mall", preset="early", search_sec=60)["job_id"]
    second = client.tool("design_mall", products=["inserter"], search_sec=0)["job_id"]
    assert client.tool("design_status", job_id=second)["jobs_ahead"] == 1
    assert client.tool("stop_design", job_id=first)["state"] in ("stopped", "stopping")
    assert client.finish(second, 60)["best"]["products"] == 1
    assert client.tool("design_status", job_id=first)["state"] == "stopped"


@needs_tools
def test_two_jobs_at_once_and_stopping(client: Client) -> None:
    big = dict(recipe="electronic-circuit", rate_per_sec=30, max_time_sec=300)
    first = client.tool("design_blueprint", **big)["job_id"]
    second = client.tool("design_blueprint", max_time_sec=30, **EC)["job_id"]
    third = client.tool("design_blueprint", **big)["job_id"]
    waiting = client.tool("design_status", job_id=second)
    assert waiting["state"] == "queued" and waiting["jobs_ahead"] == 1
    assert client.tool("stop_design", job_id=third)["state"] == "stopped"
    assert client.tool("stop_design", job_id=first)["state"] in ("stopping", "stopped")  # a busy computer needs a moment
    deadline = time.monotonic() + 30
    while (state := client.tool("design_status", job_id=first)["state"]) == "stopping" and time.monotonic() < deadline:
        time.sleep(0.2)
    assert state == "stopped"
    assert client.finish(second)["best"]["reaches_target"]
    assert "already finished" in client.tool("stop_design", job_id=second)["note"]
    assert client.tool("design_status", job_id=third)["state"] == "stopped"


@needs_tools
def test_too_many_jobs_a_cancelled_call_and_the_end(client: Client) -> None:
    big = dict(recipe="electronic-circuit", rate_per_sec=30, max_time_sec=300)
    first = client.tool("design_blueprint", **big)["job_id"]
    for _ in range(4):
        client.tool("design_blueprint", **big)
    assert "not finished" in client.refused("design_blueprint", **big)

    waiting = client.send("tools/call", {"name": "design_status", "arguments": {"job_id": first, "wait_sec": 60}})
    client.send("notifications/cancelled", {"requestId": waiting}, notify=True)
    assert client.rpc("ping")["result"] == {}  # answered while another call waits
    with pytest.raises(queue.Empty):  # a cancelled call gets no answer
        client.read(timeout=2)

    started = time.monotonic()
    assert client.close() == 0  # closing stdin with a search running ends everything
    assert time.monotonic() - started < 20


def test_a_tunnel_entrance_without_a_type_is_an_entrance() -> None:
    """The game (and so our own export) leaves "input" out; read as no kind, the app misread its own layouts."""
    belt = {"name": "underground-belt", "direction": 4}
    text = encode({"blueprint": {"item": "blueprint", "version": 2 << 48, "entities": [
        {"entity_number": 1, "position": {"x": 0.5, "y": 0.5}, **belt},
        {"entity_number": 2, "position": {"x": 3.5, "y": 0.5}, "type": "output", **belt},
        {"entity_number": 3, "position": {"x": 0.5, "y": 2.5}, "name": "assembling-machine-2", "recipe": "iron-gear-wheel"},
    ]}})
    kinds = [e.io_type for e in own.read(text).entities if e.name == "underground-belt"]
    assert kinds == ["input", "output"]


@pytest.mark.parametrize("recipe,rate", [("electronic-circuit", 4), ("inserter", 2), ("concrete", 8), ("uranium-processing", 0.01), ("coal-liquefaction", 60), ("rocket-part", 1)])
def test_every_entry_and_exit_is_told(recipe, rate) -> None:
    """A tight layout has no panels, its belts carry the names: one entry was missing from the answer."""
    from bp_studio.mcp_tools import _ports
    from bp_studio.models import StudioConfig
    from bp_studio.module_search import whole_patterns

    cfg = StudioConfig(target_recipe=recipe, target_items_per_sec=rate, beacon_strategy="none", module_preset="none", supply={"planet_preset": "direct_only"})
    for v in whole_patterns(cfg):
        told = _ports(v, cfg)
        assert {p["item"] for p in told if p["way"] == "in"} == set(v.raw_inputs_per_sec)
        assert {p["item"] for p in told if p["way"] == "out"} == ({v.stages[-1].item_name, *v.byproducts_per_sec} - {"rocket-part"})
        assert all(0 <= p["x"] and 0 <= p["y"] for p in told)


def test_plan_factory_uses_burner_furnace_and_coal() -> None:
    import threading
    from bp_studio.mcp_tools import Studio

    tools = Studio(threads=1)
    plan = tools.plan_factory(
        {"recipe": "iron-plate", "rate_per_sec": 15, "machines": {"furnace": "stone-furnace"}, "belt": "transport-belt", "inserter": "inserter"},
        threading.Event(),
    )
    assert plan["stages"][0]["machine"] == "stone-furnace"
    assert plan["stages"][0]["machines"] == 48
    assert "coal" in plan["inputs_per_sec"] and plan["inputs_per_sec"]["coal"] > 0
    assert plan["furnace_rows"]["rows"] == 2


def test_verify_in_game_false_forces_simulator_only(monkeypatch) -> None:
    import threading
    from bp_studio import judge, mcp_tools

    seen = {}

    def fake_start(req):
        seen["auto_verify_oracle"] = req.auto_verify_oracle
        seen["simulator_only"] = req.simulator_only
        return "fake-id"

    monkeypatch.setattr(mcp_tools, "oracle_available", lambda: True)
    monkeypatch.setattr(mcp_tools, "checked", lambda: True)
    monkeypatch.setattr(mcp_tools.SESSION_MANAGER, "start_simulation", fake_start)
    monkeypatch.setattr(mcp_tools.SESSION_MANAGER, "get_sim", lambda _: type("S", (), {"status": "converged", "error": None})())

    tools = mcp_tools.Studio(threads=1)
    ans = tools.design_blueprint({"recipe": "electronic-circuit", "rate_per_sec": 4, "verify_in_game": False}, threading.Event())
    assert ans["checked_by"] == "simulator only"
    job = tools.job(ans["job_id"])
    tools.wait(job, 5, threading.Event())
    assert seen == {"auto_verify_oracle": False, "simulator_only": True}
    with judge.simulator_only(True):
        assert judge.is_simulator_only()
    assert not judge.is_simulator_only()
