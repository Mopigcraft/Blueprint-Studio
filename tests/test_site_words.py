"""The plain pages for search engines and assistants (`tools/site_words.py`)."""

from __future__ import annotations

from pathlib import Path
import re
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

site_words = pytest.importorskip("site_words")


def test_every_language_has_its_guides_and_the_map_lists_them(tmp_path: Path) -> None:
    pages = site_words.add_words(tmp_path)
    assert (tmp_path / "google55598478e2e6e93b.html").read_text(encoding="utf-8") == "google-site-verification: google55598478e2e6e93b.html"  # without it Google forgets whose page it is
    assert len(pages) == 1 + 2 * 8 + 1 == len(set(pages))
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
