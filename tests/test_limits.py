"""The longest search and the time every step of it gets."""

from __future__ import annotations

from pathlib import Path

from pydantic import ValidationError
import pytest

from bp_studio.models import StudioConfig
from bp_studio.ranking import PATIENCE
from bp_studio.search_state import SimRequest


@pytest.mark.parametrize(("limit", "pace"), [(60, 0.2), (120, 0.4), (300, 1.0)])
def test_a_shorter_limit_gives_every_step_less_time(limit: float, pace: float) -> None:
    assert SimRequest(config=StudioConfig(), max_time_sec=limit).pace == pytest.approx(pace)


def test_the_longest_search_is_five_minutes() -> None:
    with pytest.raises(ValidationError):
        SimRequest(config=StudioConfig(), max_time_sec=600)


def test_the_time_measurement_uses_the_limits_of_the_app() -> None:
    page = (Path(__file__).resolve().parents[1] / "src" / "bp_studio" / "static" / "index.html").read_text(encoding="utf-8")
    limits = [p[3] for p in PATIENCE]
    assert limits == [60.0, 120.0, 300.0]
    assert all(f'<option value="{int(s)}"' in page for s in limits) and '<option value="600"' not in page
