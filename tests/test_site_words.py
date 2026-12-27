"""The plain pages for search engines and assistants (`tools/site_words.py`)."""

from __future__ import annotations

from pathlib import Path
import re
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

site_words = pytest.importorskip("site_words")
import how_page  # noqa: E402
from bp_studio.models import BeaconStrategy, MachinePreferences, ModulePreset, StudioConfig  # noqa: E402
from bp_studio.planner import solve_production_dag  # noqa: E402


def test_every_language_has_its_guides_and_the_map_lists_them(tmp_path: Path) -> None:
    pages = site_words.add_words(tmp_path)
    assert (tmp_path / "google55598478e2e6e93b.html").read_text(encoding="utf-8") == "google-site-verification: google55598478e2e6e93b.html"  # without it Google forgets whose page it is
    assert len(pages) == 1 + 3 * 8 + 1 == len(set(pages))
    in_map = re.findall(r"<loc>(.*?)</loc>", (tmp_path / "sitemap.xml").read_text(encoding="utf-8"))
    assert in_map == pages
    for address in pages[1:]:
        text = (tmp_path / address.removeprefix(site_words.SITE)).read_text(encoding="utf-8")
        assert text.count("<h1>") == 1 and 'rel="canonical"' in text and len(re.sub(r"<[^>]+>", "", text)) > 2000, address
        for link in re.findall(r'(?:href|src)="(\.\./[^"]+)"', text):
            target = (tmp_path / address.removeprefix(site_words.SITE)).parent / link
            assert target.exists() or link == "../../", (address, link)
    power = (tmp_path / "guide" / "en" / "power.html").read_text(encoding="utf-8")
    assert "<th>Coal</th><td>33</td><td>66</td><td>100</td>" in power and "<th>4</th><td>480</td>" in power


def test_the_page_says_what_it_is_without_javascript() -> None:
    page = site_words.head((ROOT / "src" / "bp_studio" / "static" / "index.html").read_text(encoding="utf-8"))
    assert page.split("</head>")[0].count("<title>") == 1 and "Factorio 2.1" in page.split("</title>")[0]
    assert "<noscript><h1>" in page and "application/ld+json" in page


def test_how_it_works_says_the_same_in_every_language(tmp_path: Path) -> None:
    pages = site_words.add_words(tmp_path)
    codes = sorted(p.stem for p in (ROOT / "src" / "bp_studio" / "static" / "lang").glob("*.js"))
    assert sorted(p.stem for p in how_page.WORDS.glob("*.json")) == codes
    english, shapes = how_page.load("en"), set()
    for code in codes:
        assert f"{site_words.SITE}guide/{code}/how.html" in pages
        words = how_page.load(code)
        assert words.keys() == english.keys() and words["drawings"].keys() == english["drawings"].keys()
        assert [(k, len(v["p"])) for k, v in words["sections"].items()] == [(k, len(v["p"])) for k, v in english["sections"].items()]
        text = (tmp_path / "guide" / code / "how.html").read_text(encoding="utf-8")
        shapes.add((text.count("<h2 "), text.count("<svg "), text.count("<tr>")))
        for other in ("power", "building"):  # the guides lead to it, and it leads to them
            assert f'href="{other}.html"' in text
            assert 'href="how.html"' in (tmp_path / "guide" / code / f"{other}.html").read_text(encoding="utf-8")
        for link in re.findall(r'href="(\w+\.html)"', text):
            assert (tmp_path / "guide" / code / link).exists(), (code, link)
    assert shapes == {(9, 5, 5)}
    assert "guide/en/how.html" in (tmp_path / "llms.txt").read_text(encoding="utf-8")
    assert 'href="guide/en/how.html"' in site_words.head((ROOT / "src" / "bp_studio" / "static" / "index.html").read_text(encoding="utf-8"))


def test_the_numbers_of_how_it_works_are_the_programs_own() -> None:
    cfg = StudioConfig(target_recipe="electronic-circuit", target_items_per_sec=8.0, module_preset=ModulePreset.NONE,
                       beacon_strategy=BeaconStrategy.NONE, machines=MachinePreferences(electronics="assembling-machine-2"))
    plan = solve_production_dag(cfg)
    assert [s.machine_count for s in plan.stages] == [how_page.CABLE_MACHINES, how_page.CIRCUIT_MACHINES]
    assert plan.raw_inputs_per_sec == {"copper-plate": how_page.COPPER_PER_SEC, "iron-plate": how_page.IRON_PER_SEC}
    table = (ROOT / "examples" / "README.md").read_text(encoding="utf-8")
    for name, planned, measured in how_page.MEASURED:
        row = next(line for line in table.splitlines() if f"[{name}.txt]" in line)
        assert f"{planned:g}/s" in row and f"{measured:g}/s" in row, row
    assert f"after {how_page.MALL_MINUTES[1]} min" in table
