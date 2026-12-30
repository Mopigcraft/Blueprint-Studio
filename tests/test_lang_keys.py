"""The words of the page: a key written twice in one file silently takes the later text."""

from __future__ import annotations

from collections import Counter
from pathlib import Path
import re

import pytest

LANG = Path(__file__).parents[1] / "src" / "bp_studio" / "static" / "lang"


@pytest.mark.parametrize("path", sorted(LANG.glob("*.js")), ids=lambda p: p.stem)
def test_no_key_of_the_page_is_written_twice(path: Path) -> None:
    """The scrap page took `sc_power` and `sc_measured` of the score breakdown: the breakdown showed its sentence."""
    keys = Counter(re.findall(r"^  (\w+): [\"'`]", path.read_text(encoding="utf-8"), re.M))
    assert not [k for k, n in keys.items() if n > 1]
