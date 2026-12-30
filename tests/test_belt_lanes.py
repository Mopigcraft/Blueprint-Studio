"""What the drawing shows on each lane of a belt is what the engine says rides there (`flow.check_flow`)."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
from typing import Any

import pytest

from bp_studio.catalog import RECIPES
from bp_studio.flow import check_flow
from bp_studio.models import BlueprintVariant, StudioConfig
from bp_studio.module_search import whole_patterns

STATIC = Path(__file__).parents[1] / "src" / "bp_studio" / "static"


def _drawn(v: BlueprintVariant, say: str = "belts.lanes].map(([e, l]) => [`${e.x},${e.y}`, l.lanes]") -> dict[str, Any]:
    """`beltLanes` of the page for a layout: tile -> what is on the left and on the right lane; or what `say` picks."""
    canvas, reading = ((STATIC / f).read_text(encoding="utf-8") for f in ("canvas.js", "reading.js"))
    nets = canvas[canvas.index("const isBelt ="):canvas.index("// Colours of the page")] + canvas[canvas.index("const BELT_COLORS"):canvas.index("function drawSvg(")]
    ends = reading[reading.index("function inserterEnds("):reading.index("// ---- what the belts carry ----")]
    lanes = reading[reading.index("function beltLanes("):reading.index("// Small pictures of the items")]
    made = {s.recipe_name: [s.item_name] for s in v.stages}
    book = {n: {"ingredients": [{"name": i, "amount": a} for i, a, _ in r.ingredients], "results": [{"name": i, "amount": a} for i, a, _ in r.results]}
            for n, r in RECIPES.items() if n in made}
    script = f"""
const DIR_VEC = {{0: [0, -1], 4: [1, 0], 8: [0, 1], 12: [-1, 0]}}, BP_CELL = 30, MADE = {json.dumps(made)};
class Path2D {{ moveTo() {{}} lineTo() {{}} quadraticCurveTo() {{}} addPath() {{}} }}
const BOOK = {json.dumps(book)}, recipeOf = n => BOOK[n];
const madeBy = (v, r) => MADE[r] || [], v = JSON.parse(require("fs").readFileSync(0, "utf8"));
{nets}{ends}{lanes}
const grid = new Map(), pairs = new Map(), under = v.entities.filter(e => e.name.includes("underground-belt"));
for (const e of v.entities) for (let x = e.x; x < e.x + e.width; x++) for (let y = e.y; y < e.y + e.height; y++) grid.set(`${{x}},${{y}}`, e);
for (const a of under.filter(e => e.io_type === "input")) {{
  const [dx, dy] = DIR_VEC[a.direction];
  for (let k = 1; k < 12; k++) {{ const b = under.find(e => e.x === a.x + dx * k && e.y === a.y + dy * k && e.name === a.name && e.direction === a.direction); if (b) {{ if (b.io_type === "output") pairs.set(a, b); break; }} }}
}}
const belts = buildBeltNetworks(v.entities, pairs);
beltLanes(v, belts, grid);
console.log(JSON.stringify(Object.fromEntries([...{say}))));
"""
    out = subprocess.run(["node", "-e", script], input=v.model_dump_json(), capture_output=True, text=True, encoding="utf-8", check=True)
    return json.loads(out.stdout)


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
@pytest.mark.parametrize("recipe,rate", [("automation-science-pack", 2.0), ("advanced-circuit", 2.0), ("low-density-structure", 1.0), ("grenade", 2.0), ("electronic-circuit", 10.0)])
def test_the_drawing_and_the_engine_agree_on_every_lane(recipe: str, rate: float) -> None:
    cfg = StudioConfig(target_recipe=recipe, target_items_per_sec=rate)
    layouts = whole_patterns(cfg)[:3]
    assert layouts
    told = 0
    for v in layouts:
        made: dict[tuple[int, int, int], dict[str, float]] = {}
        check_flow(v.entities, {}, True, made=made)
        drawn = _drawn(v)
        for (x, y, lane), items in made.items():
            if f"{x},{y}" in drawn and items:
                assert set(items) <= set(drawn[f"{x},{y}"][lane]), (v.variant_id, x, y, lane)
                other = made.get((x, y, 1 - lane), {})
                assert not (set(items) - set(other)) & set(drawn[f"{x},{y}"][1 - lane]), ("also on the wrong lane", v.variant_id, x, y)
                told += 1
    assert told > 5


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
@pytest.mark.parametrize("recipe,rate", [("automation-science-pack", 2.0), ("advanced-circuit", 2.0), ("low-density-structure", 1.0), ("grenade", 2.0), ("electronic-circuit", 10.0)])
def test_what_is_said_to_leave_on_the_belts_is_the_plan(recipe: str, rate: float) -> None:
    for v in whole_patterns(StudioConfig(target_recipe=recipe, target_items_per_sec=rate))[:3]:
        out = _drawn(v, "beltFlows(v, belts, grid)].filter(([e, f]) => f).map(([e, f]) => [`${e.x},${e.y}`, {end: belts.lanes.get(e).ends, start: belts.lanes.get(e).starts, f: [...f]}]")
        left = sum(n for t in out.values() if t["end"] for item, n in t["f"] if item == recipe)
        made = next(s.actual_per_sec for s in v.stages if s.recipe_name == recipe)
        assert left == pytest.approx(made, rel=0.02), v.variant_id


def test_longer_rows_fill_both_lanes_of_their_exit_and_need_fewer_belts() -> None:
    """90 green circuits a second stood in four rows, each with one lane of its exit empty; three longer ones do (97.65/s in Factorio)."""
    cfg = StudioConfig(target_recipe="electronic-circuit", target_items_per_sec=90.0, belt_tier="turbo-transport-belt", inserter_tier="bulk-inserter",
                       module_preset="midgame_tier2", machines={"electronics": "assembling-machine-3"}, supply={"planet_preset": "nauvis_main_bus"})
    v = whole_patterns(cfg)[0]
    entries = [e for e in v.entities if e.role == "in_belt" and e.icon_name]
    exits = [e for e in v.entities if e.role == "signpost" and e.icon_name == "electronic-circuit"] or [e for e in v.entities if e.role == "out_belt" and e.icon_name]
    assert len(entries) == 3 and len(exits) == 3
    assert (v.tile_width, v.tile_height) == (35, 33)
    drawn = _drawn(v)
    ends = [lanes for t, lanes in drawn.items() if t.startswith(f"{v.tile_width - 1},")]
    assert len(ends) == 3 and all(lanes == [["electronic-circuit"], ["electronic-circuit"]] for lanes in ends)
