"""Messages of the checks come with a code, so the page can say them in Polish too."""

from __future__ import annotations

import ast
from pathlib import Path
import re

from bp_studio.catalog import MODULE_PRESET_INFO
from bp_studio.models import BeaconStrategy, ModulePreset, Say, StudioConfig, SupplyChoices
from bp_studio.server import _serialize_variant
from bp_studio.rows_engine import _build_variant_from_params

SRC = Path(__file__).parent.parent / "src" / "bp_studio"


def _variant():
    cfg = StudioConfig(
        target_recipe="advanced-circuit", target_items_per_sec=8.0, supply=SupplyChoices(planet_preset="nauvis_main_bus"),
        module_preset=ModulePreset.MAX_PROD_SPEED_BEACONS, inserter_tier="stack-inserter",
    )
    v, _ = _build_variant_from_params(
        cfg=cfg, beacon_strategy=BeaconStrategy.COMPACT, pack_mode="vertical_spine", use_substation=True,
        beacon_stride=4, beacon_offset=0, machine_gap=0, path_name="Test", path_tagline="Test", variant_id="msg_test",
    )
    assert v is not None
    return v, cfg


def test_every_message_has_its_code() -> None:
    v, cfg = _variant()
    assert len(v.audit.passed_say) == len(v.audit.passed) > 0
    assert all(isinstance(s, Say) for s in v.audit.passed_say)
    assert all(f.say is not None for f in v.audit.findings)
    assert len(v.ai_diagnosis_say) == len(v.ai_diagnosis) > 0
    out = _serialize_variant(v, cfg)
    assert out["ai_diagnosis_say"][0]["code"]
    assert out["audit"]["passed_say"][0]["code"]


def test_old_texts_are_gone() -> None:
    v, _ = _variant()
    text = " ".join([*v.audit.passed, *(f.message for f in v.audit.findings), *v.ai_diagnosis])
    assert "icon-only" not in text and "next round" not in text
    assert not any("Eff-" in p["label"] for p in MODULE_PRESET_INFO)


def test_page_knows_every_code() -> None:
    """Each code the server can send has words in every language file that has messages (Polish at least)."""
    codes: set[str] = set()
    for name, arg_at in (("auditor.py", None), ("search_state.py", None)):
        tree = ast.parse((SRC / name).read_text(encoding="utf-8"))
        for n in ast.walk(tree):
            if not isinstance(n, ast.Call):
                continue
            fn = n.func.id if isinstance(n.func, ast.Name) else getattr(n.func, "attr", "")
            if fn == "ok" and len(n.args) >= 2 and isinstance(n.args[1], ast.Constant):
                codes.add(n.args[1].value)
            elif fn == "find" and len(n.args) >= 5 and isinstance(n.args[4], ast.Constant):
                codes.add(n.args[4].value)
            elif fn == "Say":
                for kw in n.keywords:
                    if kw.arg == "code" and isinstance(kw.value, ast.Constant):
                        codes.add(kw.value.value)
    assert len(codes) >= 25
    # 1.0.0: every language file that has messages with code has all of them (a language without them says English)
    for path in sorted((SRC / "static" / "lang").glob("*.js")):
        page = path.read_text(encoding="utf-8")
        if path.stem == "en" or not re.search(r"^\s+say: \{", page, re.M):
            continue
        missing = [c for c in sorted(codes) if not re.search(rf"^\s+{c}: \(?a?\)? =>", page, re.M)]
        assert not missing, (path.name, missing)
    assert re.search(r"^\s+say: \{", (SRC / "static" / "lang" / "pl.js").read_text(encoding="utf-8"), re.M)


def test_page_files_are_served_with_the_version() -> None:
    from fastapi.testclient import TestClient

    from bp_studio import __version__
    from bp_studio.server import app

    client = TestClient(app)
    page = client.get("/").text
    assert "__V__" not in page and f"app.js?v={__version__}" in page
    for name in ("app.css", "i18n.js", "canvas.js", "app.js"):
        assert client.get(f"/static/{name}").status_code == 200
    assert client.get("/static/server.py").status_code == 404
