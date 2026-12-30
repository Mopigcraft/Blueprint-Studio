"""Tests for the Factorio 2.1 + Space Age Upgrade Planner generator (`bp_studio.upgrades`).

Covers format round-trip, data-driven valid/invalid pairs, presets, FastAPI & browser (Pyodide) API,
all 8 languages, share links, and a real Factorio 2.1 in-game verification (`@pytest.mark.game`).
"""

from __future__ import annotations

import json
from pathlib import Path
import re
import subprocess
import tempfile

from fastapi.testclient import TestClient
import pytest

from bp_studio import upgrades
from bp_studio.oracle import find_factorio_exe
from bp_studio.procs import remove_dir
from bp_studio.server import app
from test_page import LANGS, STATIC, _node, _part, _read


# ---- Format & round-trip -------------------------------------------------------------------------------------------

def test_upgrade_planner_format_and_round_trip() -> None:
    built = upgrades.build_upgrade_planner(
        [
            {"from_name": "transport-belt", "to_name": "express-transport-belt", "from_quality": None, "to_quality": "normal"},
            {"from_name": "assembling-machine-2", "to_name": "assembling-machine-3", "from_quality": "normal", "from_comparator": "=", "to_quality": "rare"},
            {"from_name": "speed-module", "to_name": "speed-module-3", "from_quality": "normal", "from_comparator": "=", "to_quality": "uncommon"},
        ],
        label="Mid to Late",
        description="Belts, assemblers and modules",
    )
    assert built["ok"] is True
    assert built["mapper_count"] == 3
    assert built["max_mappers"] == upgrades.MAX_MAPPERS == 1000
    assert built["blueprint"].startswith("0")

    decoded = upgrades.decode_upgrade_planner(built["blueprint"])
    assert decoded["item"] == "upgrade-planner"
    assert decoded["version"] == upgrades.FACTORIO_21_VERSION
    assert decoded["label"] == "Mid to Late"
    assert decoded["settings"]["description"] == "Belts, assemblers and modules"
    assert [ic["index"] for ic in decoded["settings"]["icons"]] == [1, 2, 3]

    mappers = decoded["settings"]["mappers"]
    assert [m["index"] for m in mappers] == [0, 1, 2]
    assert mappers[0]["from"] == {"type": "entity", "name": "transport-belt"}
    assert mappers[0]["to"] == {"type": "entity", "name": "express-transport-belt"}
    # Factorio 2.1 requires comparator whenever from.quality is present
    assert mappers[1]["from"] == {"type": "entity", "name": "assembling-machine-2", "quality": "normal", "comparator": "="}
    assert mappers[1]["to"] == {"type": "entity", "name": "assembling-machine-3", "quality": "rare"}
    assert mappers[2]["from"] == {"type": "item", "name": "speed-module", "quality": "normal", "comparator": "="}
    assert mappers[2]["to"] == {"type": "item", "name": "speed-module-3", "quality": "uncommon"}


def test_keep_quality_expands_all_five_tiers() -> None:
    built = upgrades.build_upgrade_planner(
        [{"from_name": "transport-belt", "to_name": "express-transport-belt", "to_quality": "keep"}]
    )
    assert built["mapper_count"] == 5
    decoded = upgrades.decode_upgrade_planner(built["blueprint"])
    mappers = decoded["settings"]["mappers"]
    assert [m["from"]["quality"] for m in mappers] == ["normal", "uncommon", "rare", "epic", "legendary"]
    assert all(m["from"]["comparator"] == "=" for m in mappers)
    assert [m["to"].get("quality", "normal") for m in mappers] == ["normal", "uncommon", "rare", "epic", "legendary"]


def test_empty_and_over_limit_rejected() -> None:
    with pytest.raises(ValueError, match="at least one"):
        upgrades.build_upgrade_planner([])

    # Build >1000 distinct mappers (e.g. 201 rules * 5 qualities = 1005)
    opts = upgrades.options()
    all_pairs = []
    for fam in opts["families"]:
        for it in fam["items"]:
            for tgt in it["targets"]:
                if tgt != it["name"]:
                    all_pairs.append({"from_name": it["name"], "to_name": tgt, "to_quality": "keep"})
    # Ensure we have enough pairs; duplicate with comparators if needed
    rules = list(all_pairs)
    for fam in opts["families"]:
        for it in fam["items"]:
            for q1 in opts["qualities"]:
                for q2 in opts["qualities"]:
                    if q1 != q2:
                        rules.append({"from_name": it["name"], "to_name": it["name"], "from_quality": q1, "from_comparator": "=", "to_quality": q2})
                    if len(rules) > 1005:
                        break
                if len(rules) > 1005:
                    break
            if len(rules) > 1005:
                break
    with pytest.raises(ValueError, match="1000"):
        upgrades.build_upgrade_planner(rules[:1005])


# ---- Data-driven valid and invalid pairs ---------------------------------------------------------------------------

@pytest.mark.parametrize(("src", "dst"), [
    ("transport-belt", "fast-transport-belt"),
    ("transport-belt", "express-transport-belt"),
    ("transport-belt", "turbo-transport-belt"),
    ("underground-belt", "turbo-underground-belt"),
    ("splitter", "express-splitter"),
    ("inserter", "bulk-inserter"),
    ("fast-inserter", "stack-inserter"),
    ("assembling-machine-1", "assembling-machine-3"),
    ("stone-furnace", "steel-furnace"),
    ("wooden-chest", "steel-chest"),
    ("steel-chest", "requester-chest"),
    ("small-electric-pole", "medium-electric-pole"),
    ("steam-engine", "steam-turbine"),
    ("rail-signal", "rail-chain-signal"),
    ("speed-module", "speed-module-3"),
    ("productivity-module-2", "speed-module-3"),
    # Same-entity quality upgrades (including singletons and frg=None entities)
    ("electric-furnace", "electric-furnace"),
    ("beacon", "beacon"),
    ("foundry", "foundry"),
    ("biolab", "biolab"),
    ("lightning-collector", "lightning-collector"),
])
def test_valid_pairs_accepted(src: str, dst: str) -> None:
    assert upgrades.is_valid_pair(src, dst)
    assert dst in upgrades.valid_targets(src)


@pytest.mark.parametrize(("src", "dst"), [
    # Explicit UpgradeItemPrototype prohibition despite same fast_replaceable_group & collision_box
    ("transport-belt", "underground-belt"),
    ("underground-belt", "transport-belt"),
    ("fast-transport-belt", "fast-underground-belt"),
    # Different collision_box / size
    ("transport-belt", "splitter"),
    ("stone-furnace", "electric-furnace"),
    ("small-electric-pole", "big-electric-pole"),
    ("medium-electric-pole", "substation"),
    # Different fast_replaceable_group
    ("inserter", "long-handed-inserter"),
    ("assembling-machine-3", "foundry"),
    ("assembling-machine-3", "electromagnetic-plant"),
    ("solar-panel", "accumulator"),
    # Entity vs module mismatch
    ("transport-belt", "speed-module"),
    ("speed-module", "transport-belt"),
    # Vehicles / rolling stock / nonexistent
    ("car", "car"),
    ("locomotive", "locomotive"),
    ("not-a-real-entity", "transport-belt"),
])
def test_invalid_pairs_rejected(src: str, dst: str) -> None:
    assert not upgrades.is_valid_pair(src, dst)
    with pytest.raises(ValueError):
        upgrades.build_upgrade_planner([{"from_name": src, "to_name": dst, "from_quality": "normal", "to_quality": "rare"}])


def test_noop_same_entity_same_quality_rejected() -> None:
    with pytest.raises(ValueError, match="no effect"):
        upgrades.build_upgrade_planner([
            {"from_name": "assembling-machine-3", "to_name": "assembling-machine-3", "from_quality": "normal", "from_comparator": "=", "to_quality": "normal"}
        ])
    with pytest.raises(ValueError, match="no effect"):
        upgrades.build_upgrade_planner([
            {"from_name": "assembling-machine-3", "to_name": "assembling-machine-3", "to_quality": "keep"}
        ])


def test_space_age_planet_labels_derived_from_data() -> None:
    opts = upgrades.options()
    by_name = {it["name"]: it for fam in opts["families"] for it in fam["items"]}
    assert by_name["turbo-transport-belt"]["planet"] == "vulcanus"
    assert by_name["turbo-underground-belt"]["planet"] == "vulcanus"
    assert by_name["turbo-splitter"]["planet"] == "vulcanus"
    assert by_name["foundry"]["planet"] == "vulcanus"
    assert by_name["stack-inserter"]["planet"] == "gleba"
    assert by_name["biochamber"]["planet"] == "gleba"
    assert by_name["electromagnetic-plant"]["planet"] == "fulgora"
    assert by_name["cryogenic-plant"]["planet"] == "aquilo"
    assert by_name["transport-belt"]["planet"] is None


# ---- Presets -------------------------------------------------------------------------------------------------------

def test_all_presets_build_cleanly_and_yellow_to_blue_works_in_one_go() -> None:
    presets = upgrades.presets()
    ids = {p["id"] for p in presets}
    assert {"yellow_red", "yellow_blue", "red_blue", "blue_turbo", "everything_best", "quality_up"} <= ids

    for p in presets:
        built = upgrades.build_upgrade_planner(p["rules"], label=p["id"])
        assert built["ok"] is True
        assert 0 < built["mapper_count"] <= upgrades.MAX_MAPPERS
        decoded = upgrades.decode_upgrade_planner(built["blueprint"])
        assert len(decoded["settings"]["mappers"]) == built["mapper_count"]

    yb = next(p for p in presets if p["id"] == "yellow_blue")
    pairs = {(r["from_name"], r["to_name"]) for r in yb["rules"]}
    assert pairs == {
        ("transport-belt", "express-transport-belt"),
        ("underground-belt", "express-underground-belt"),
        ("splitter", "express-splitter"),
    }


# ---- API & Browser (Pyodide) path ----------------------------------------------------------------------------------

def test_api_options_and_build() -> None:
    client = TestClient(app)
    assert client.get("/static/upgrades.js").status_code == 200
    r_opt = client.get("/api/upgrades/options")
    assert r_opt.status_code == 200
    opts = r_opt.json()
    assert opts["max_mappers"] == 1000
    assert opts["qualities"] == ["normal", "uncommon", "rare", "epic", "legendary"]
    fam_ids = [f["id"] for f in opts["families"]]
    assert {"belts", "undergrounds", "splitters", "inserters", "machines", "furnaces", "chests", "poles", "modules", "quality_only"} <= set(fam_ids)

    r_ok = client.post("/api/upgrades/build", json={
        "label": "Yellow to Blue",
        "description": "Fast upgrade",
        "rules": [{"from_name": "transport-belt", "to_name": "express-transport-belt", "to_quality": "keep"}],
    })
    assert r_ok.status_code == 200
    body = r_ok.json()
    assert body["ok"] is True and body["mapper_count"] == 5 and body["blueprint"].startswith("0")

    r_bad = client.post("/api/upgrades/build", json={
        "rules": [{"from_name": "transport-belt", "to_name": "underground-belt"}],
    })
    assert r_bad.status_code == 400

    r_empty = client.post("/api/upgrades/build", json={"rules": []})
    assert r_empty.status_code == 400


def test_pyodide_web_request_supports_upgrades_endpoints(tmp_path: Path) -> None:
    """In the browser version (`web.py`), `web.install` patches FastAPI/anyio and invokes routes via `web.request`."""
    import os
    import sys

    root = Path(__file__).resolve().parents[1]
    code = """
import json, sys
from bp_studio import web
web.install(lambda task: "", sys.argv[1], 2, lambda lp, options: "{}")
r1 = web.request("GET", "/api/upgrades/options")
assert r1["status"] == 200, r1
opts = json.loads(r1["body"])
payload = json.dumps({
    "label": "Web test",
    "rules": [{"from_name": "transport-belt", "to_name": "express-transport-belt", "to_quality": "keep"}],
}).encode("utf-8")
r2 = web.request("POST", "/api/upgrades/build", body=payload, headers={"content-type": "application/json"})
assert r2["status"] == 200, r2
got = json.loads(r2["body"])
print(json.dumps({"max": opts["max_mappers"], "presets": len(opts["presets"]), "ok": got["ok"], "mappers": got["mapper_count"]}))
"""
    env = {**os.environ, "PYTHONPATH": str(root / "src"), "PYTHONUTF8": "1"}
    done = subprocess.run([sys.executable, "-c", code, str(tmp_path / "home")], capture_output=True, text=True, env=env, timeout=120)
    assert done.returncode == 0, done.stderr[-2000:]
    out = json.loads(done.stdout.strip().splitlines()[-1])
    assert out["max"] == 1000 and out["presets"] >= 8 and out["ok"] is True and out["mappers"] == 5


# ---- UI code invariants, share links, and all 8 languages ----------------------------------------------------------

def test_upgrades_js_has_no_innerhtml_or_raw_disabled() -> None:
    code = _read("upgrades.js")
    assert "innerHTML" not in code
    assert not re.findall(r"\w\)?\.disabled\s*=", code)
    assert "offFor(" in code


@pytest.mark.parametrize("lang", LANGS)
def test_every_language_has_all_upgrades_keys_and_tips(lang: str) -> None:
    words = _read(f"lang/{lang}.js")
    used = set(re.findall(r'"((?:up_|why_up_|md_upgrades)\w*)"', _read("upgrades.js") + _read("index.html")))
    for p in upgrades.presets():
        used.add(f"up_pre_{p['id']}")
    for fam in upgrades.options()["families"]:
        used.add(f"up_fam_{fam['id']}")
    used |= {"tips_g_upgrades", "tip_upgrade_quality_t", "tip_upgrade_quality_b", "tip_upgrade_blueprint_t", "tip_upgrade_blueprint_b"}
    missing = [k for k in sorted(used) if not re.search(rf"^\s*{k}:", words, re.M)]
    assert not missing, (lang, missing)


def test_upgrades_share_link_round_trip_and_safety() -> None:
    code = _part("share.js", "a link to the settings") + """
const known = {
  products: new Set(), items: new Set(), options: {}, rate: [0.05, 240],
  upgrades: {
    targets: {
      "transport-belt": ["transport-belt", "fast-transport-belt", "express-transport-belt"],
      "assembling-machine-2": ["assembling-machine-2", "assembling-machine-3"],
      "biolab": ["biolab"],
    },
    qualities: ["normal", "uncommon", "rare", "epic", "legendary"],
  },
};
const src = {
  label: "My Plan",
  description: "Belts + Bio",
  rules: [
    {from_name: "transport-belt", from_quality: "any", from_comparator: "=", to_name: "express-transport-belt", to_quality: "keep"},
    {from_name: "assembling-machine-2", from_quality: "rare", from_comparator: "<", to_name: "assembling-machine-3", to_quality: "rare"},
    {from_name: "biolab", from_quality: "normal", from_comparator: "=", to_name: "biolab", to_quality: "epic"},
  ],
};
const encoded = encodeLink(upgradesLink(src), LINK_NEWEST);
const decoded = decodeLink("#" + encoded, known);
const bad = decodeLink("#set=2&mode=upgrades&r=transport-belt~any~eq~underground-belt~keep_biolab~any~eq~biolab~keep_constructor~any~eq~biolab~rare&end=1", known);
console.log(JSON.stringify({decoded, bad, clean: ({}).polluted === undefined}));
"""
    res = _node(code)
    assert res["decoded"] == {"mode": "upgrades", "values": {
        "rules": [
            {"from_name": "transport-belt", "from_quality": "any", "from_comparator": "=", "to_name": "express-transport-belt", "to_quality": "keep"},
            {"from_name": "assembling-machine-2", "from_quality": "rare", "from_comparator": "<", "to_name": "assembling-machine-3", "to_quality": "rare"},
            {"from_name": "biolab", "from_quality": "normal", "from_comparator": "=", "to_name": "biolab", "to_quality": "epic"},
        ],
        "label": "My Plan",
        "description": "Belts + Bio",
    }, "skipped": 0}
    assert res["bad"] == {"mode": "upgrades", "values": {"rules": [], "label": "", "description": ""}, "skipped": 3}
    assert res["clean"] is True


# ---- Real Factorio 2.1 in-game verification ------------------------------------------------------------------------

@pytest.mark.game
def test_upgrade_planner_imports_and_marks_entities_in_real_factorio() -> None:
    """Prove in the real sandboxed Factorio 2.1 game (isolated --config; NEVER touches %APPDATA%\\Factorio):
    1. Generated upgrade planner string imports cleanly (`import_stack == 0`).
    2. All mappers, label and icons read back identically via `get_mapper`.
    3. Applying it with `surface.upgrade_area` marks placed belts (preserving quality!), undergrounds,
       assembling machines (upgrading tier + quality), frg-less biolabs (quality), and modules inside machines."""
    exe = find_factorio_exe()
    if exe is None:
        pytest.skip("Factorio executable not installed")

    built = upgrades.build_upgrade_planner(
        [
            {"from_name": "transport-belt", "to_name": "express-transport-belt", "to_quality": "keep"},
            {"from_name": "fast-underground-belt", "to_name": "turbo-underground-belt", "from_quality": "normal", "from_comparator": "=", "to_quality": "normal"},
            {"from_name": "assembling-machine-2", "to_name": "assembling-machine-3", "from_quality": "normal", "from_comparator": "=", "to_quality": "rare"},
            {"from_name": "biolab", "to_name": "biolab", "from_quality": "normal", "from_comparator": "=", "to_quality": "epic"},
            {"from_name": "speed-module", "to_name": "speed-module-3", "from_quality": "normal", "from_comparator": "=", "to_quality": "uncommon"},
        ],
        label="Studio 1.7 Proof",
        description="Verified in Factorio 2.1",
    )
    assert built["mapper_count"] == 9  # 5 belt quality tiers + 4 single rules
    bp_str = built["blueprint"]

    lua = f"""
local BP = "{bp_str}"
script.on_init(function()
  local res = {{}}
  local force = game.forces["player"]
  for _, q in ipairs({{"uncommon", "rare", "epic", "legendary"}}) do force.unlock_quality(q) end

  local inv = game.create_inventory(2)
  local slot = inv[1]
  local ret = slot.import_stack(BP)
  res.import_ret = ret
  res.valid = slot.valid_for_read
  res.is_upgrade_item = slot.valid_for_read and slot.is_upgrade_item or false
  if res.is_upgrade_item then
    res.label = slot.label
    res.mapper_count = slot.mapper_count
    res.mappers = {{}}
    for i = 1, slot.mapper_count do
      res.mappers[i] = {{from = slot.get_mapper(i, "from"), to = slot.get_mapper(i, "to")}}
    end
  end

  local surf = game.surfaces["nauvis"]
  surf.request_to_generate_chunks({{0, 0}}, 2)
  surf.force_generate_chunk_requests()
  for _, e in ipairs(surf.find_entities_filtered({{area = {{{{-12, -12}}, {{12, 12}}}}}})) do e.destroy() end
  local tiles = {{}}
  for y = -12, 12 do for x = -12, 12 do tiles[#tiles + 1] = {{name = "lab-dark-1", position = {{x, y}}}} end end
  surf.set_tiles(tiles)

  local belt_norm = surf.create_entity{{name = "transport-belt", position = {{0.5, 0.5}}, force = force, quality = "normal"}}
  local belt_rare = surf.create_entity{{name = "transport-belt", position = {{1.5, 0.5}}, force = force, quality = "rare"}}
  local ug_red = surf.create_entity{{name = "fast-underground-belt", position = {{2.5, 0.5}}, direction = defines.direction.east, type = "input", force = force, quality = "normal"}}
  local asm2 = surf.create_entity{{name = "assembling-machine-2", position = {{6.5, 0.5}}, force = force, quality = "normal"}}
  asm2.get_module_inventory().insert({{name = "speed-module", count = 2, quality = "normal"}})
  local biolab = surf.create_entity{{name = "biolab", position = {{0.5, 6.5}}, force = force, quality = "normal"}}
  -- Control entity that must NOT be upgraded
  local pole = surf.create_entity{{name = "small-electric-pole", position = {{-3.5, 0.5}}, force = force, quality = "normal"}}

  surf.upgrade_area{{area = {{{{-6, -6}}, {{12, 12}}}}, force = force, item = slot}}

  local function read_up(e)
    local p, q = e.get_upgrade_target()
    return {{marked = e.to_be_upgraded(), target = p and p.name or nil, quality = q and q.name or nil}}
  end

  res.entities = {{
    belt_norm = read_up(belt_norm),
    belt_rare = read_up(belt_rare),
    ug_red = read_up(ug_red),
    asm2 = read_up(asm2),
    biolab = read_up(biolab),
    pole = read_up(pole),
  }}

  local proxies = surf.find_entities_filtered{{name = "item-request-proxy"}}
  res.proxy_count = #proxies
  if #proxies > 0 then
    res.proxy_insert = proxies[1].insert_plan
    res.proxy_remove = proxies[1].removal_plan
  end

  helpers.write_file("upgrade_proof.json", helpers.table_to_json(res), false)
  inv.destroy()
end)
"""
    sandbox = Path(tempfile.mkdtemp(prefix="bp_up_test_"))
    try:
        mods_dir = sandbox / "mods"
        mods_dir.mkdir(parents=True)
        (mods_dir / "mod-list.json").write_text(
            json.dumps({
                "mods": [
                    {"name": "base", "enabled": True},
                    {"name": "elevated-rails", "enabled": True},
                    {"name": "quality", "enabled": True},
                    {"name": "space-age", "enabled": True},
                ]
            }),
            encoding="utf-8",
        )
        scen = sandbox / "scenarios" / "up_proof"
        scen.mkdir(parents=True)
        (scen / "control.lua").write_text(lua, encoding="utf-8")
        cfg = sandbox / "config.ini"
        cfg.write_text(
            "[path]\n"
            "read-data=__PATH__executable__\\..\\..\\data\n"
            f"write-data={str(sandbox).replace(chr(92), '/')}\n",
            encoding="utf-8",
        )
        proc = subprocess.run(
            [
                str(exe),
                "--config", str(cfg),
                "--mod-directory", str(mods_dir),
                "--disable-audio",
                "--test-scenario", "up_proof",
                "--test-ticks", "5",
            ],
            capture_output=True,
            text=True,
            timeout=90,
        )
        out = sandbox / "script-output" / "upgrade_proof.json"
        assert out.is_file(), f"Factorio produced no output (rc={proc.returncode}): {proc.stdout[-800:]} {proc.stderr[-800:]}"
        got = json.loads(out.read_text(encoding="utf-8"))

        assert got["import_ret"] == 0
        assert got["valid"] is True and got["is_upgrade_item"] is True
        assert got["label"] == "Studio 1.7 Proof"
        assert got["mapper_count"] == len(built["mappers"]) == 9

        # Every mapper read back from Factorio matches what we generated
        for expected, actual in zip(built["mappers"], got["mappers"]):
            assert actual["from"]["type"] == expected["from"]["type"]
            assert actual["from"]["name"] == expected["from"]["name"]
            assert actual["from"].get("quality") == expected["from"].get("quality")
            assert actual["to"]["type"] == expected["to"]["type"]
            assert actual["to"]["name"] == expected["to"]["name"]
            assert (actual["to"].get("quality") or "normal") == (expected["to"].get("quality") or "normal")

        # Every placed entity is marked for the exact expected upgrade target & quality
        ents = got["entities"]
        assert ents["belt_norm"] == {"marked": True, "target": "express-transport-belt", "quality": "normal"}
        assert ents["belt_rare"] == {"marked": True, "target": "express-transport-belt", "quality": "rare"}
        assert ents["ug_red"] == {"marked": True, "target": "turbo-underground-belt", "quality": "normal"}
        assert ents["asm2"] == {"marked": True, "target": "assembling-machine-3", "quality": "rare"}
        assert ents["biolab"] == {"marked": True, "target": "biolab", "quality": "epic"}
        assert ents["pole"] == {"marked": False}

        # Module upgrade inside assembling-machine-2
        assert got["proxy_count"] == 1
        assert got["proxy_insert"][0]["id"] == {"name": "speed-module-3", "quality": "uncommon"}
        assert len(got["proxy_insert"][0]["items"]["in_inventory"]) == 2
        assert got["proxy_remove"][0]["id"]["name"] == "speed-module"
        assert len(got["proxy_remove"][0]["items"]["in_inventory"]) == 2
    finally:
        remove_dir(sandbox)
