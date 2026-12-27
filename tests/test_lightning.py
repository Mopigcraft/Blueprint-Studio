import json
import math
from pathlib import Path
import shutil
import subprocess

import pytest

from bp_studio import lightning
from bp_studio.catalog import pole_reach
from bp_studio.oracle import oracle_available
from bp_studio.power_plants import PlantError, _networks, blueprint_of

SIZES = (0.5, 2, 5, 20, 60, 200, 1000)


@pytest.mark.parametrize("collector", [False, True])
def test_needs_grow_with_the_wish(collector):
    all_ = [lightning.needs(mw, collector) for mw in SIZES]
    for small, big in zip(all_, all_[1:]):
        assert small.accumulators < big.accumulators and small.attractors <= big.attractors
    for mw, n in zip(SIZES, all_):
        assert 25 <= n.accumulators / mw <= 28 and n.spacing == lightning.APART[lightning.COLLECTOR if collector else lightning.ROD]
    # A small plant needs far more attractors for each megawatt
    assert all_[1].attractors / 2 > 10 * all_[-1].attractors / 1000


@pytest.mark.parametrize("collector", [False, True])
@pytest.mark.parametrize("mw", SIZES)
def test_one_tile_holds_its_share_under_cover(collector, mw):
    p = lightning.build(mw, collector)
    n = p.needs
    attractor = lightning.COLLECTOR if collector else lightning.ROD
    assert p.planned_mw == mw and p.planet == "fulgora" and p.copies == n["pastes"] == n["attractors"]
    assert p.counts[attractor] == 1
    assert p.counts["accumulator"] == n["accumulators_per_tile"]
    assert n["accumulators"] <= p.copies * p.counts["accumulator"] < n["accumulators"] + p.copies
    assert p.summary()["needs"] == n
    at = next(e for e in p.variant.entities if e.name == attractor)
    subs = [e for e in p.variant.entities if e.name == "substation"]
    for e in p.variant.entities:
        assert math.dist((e.x + e.width / 2, e.y + e.height / 2), (at.x + at.width / 2, at.y + at.height / 2)) <= lightning.SAFE[attractor], e
        assert any(abs(e.x + e.width / 2 - s.x - 1) < 9 + e.width / 2 and abs(e.y + e.height / 2 - s.y - 1) < 9 + e.height / 2 for s in subs), e


@pytest.mark.parametrize("collector", [False, True])
def test_tiles_side_by_side_are_one_network(collector):
    p = lightning.field(lightning.build(20, collector), 9)
    poles = [e for e in p.variant.entities if e.name == "substation"]
    assert pole_reach(poles[0])[1] >= 18 and len(_networks(poles)) == 1


def test_string_says_how_often_to_paste():
    p = lightning.build(20)
    assert blueprint_of(p).startswith("0") and p.variant.tile_width == p.variant.tile_height == 36


@pytest.mark.parametrize("mw", [0.4, 20_001, float("nan")])
def test_out_of_range(mw):
    with pytest.raises(PlantError):
        lightning.build(mw)


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_the_page_counts_accumulators_the_same_way_and_back() -> None:
    """The page turns accumulators into megawatts by itself: never more than they carry, and nearly all of it."""
    page = (Path(lightning.__file__).parent / "static" / "power.js").read_text(encoding="utf-8")
    sums = "\n".join(line for line in page.splitlines() if line.startswith(("const pwAccFor", "const pwMwFrom")))
    run = subprocess.run(["node", "-e", sums + "\nconsole.log(JSON.stringify([[0.5,1,7.3,20,48,333,1000].map(pwAccFor),[14,30,100,506,5000,25000].map(pwMwFrom)]))"],
                         capture_output=True, text=True, check=True)
    there, back = json.loads(run.stdout)
    assert there == [lightning.needs(mw).accumulators for mw in (0.5, 1, 7.3, 20, 48, 333, 1000)]
    for have, mw in zip((14, 30, 100, 506, 5000, 25000), back, strict=True):
        assert have - 3 <= lightning.needs(mw).accumulators <= have


@pytest.mark.game
@pytest.mark.skipif(not oracle_available(), reason="needs Factorio")
def test_needs_hold_in_the_game_and_two_thirds_of_the_accumulators_do_not():
    from bp_studio.lightning_test import measure

    plants, loads = [], []
    for collector in (False, True):
        t = lightning.tile(collector, 20)
        fewer = lightning._tile(t.attractor, math.ceil(t.needs["accumulators"] * 0.65 / t.copies))
        short = lightning._plant(fewer, 20, t.attractor, t.variant.tile_width, t.variant.tile_height, t.copies, t.needs)
        plants += [lightning.field(t), lightning.field(short)]
        loads += [20, 20]
    rod, rod_short, collector_, collector_short = measure(plants, loads, warm_days=2, days=12)
    for full, short in ((rod, rod_short), (collector_, collector_short)):
        assert full["worst_moment"] == 1 and not full["failed"] and not full["lost"] and full["networks"] == 1, full
        assert short["share"] < 0.95, short
