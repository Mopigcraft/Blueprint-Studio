"""More mistakes found by reading the code, each shown by a script before it was fixed."""
from __future__ import annotations

from typing import Any

import pytest

from bp_studio import mall, rival_measure


@pytest.mark.parametrize("layout", ["blocks", "strip"])
def test_a_chest_of_a_recipe_that_gives_two_is_full_only_when_it_holds_all(monkeypatch: pytest.MonkeyPatch, layout: str) -> None:
    built = mall.build(mall.MallRequest(products=[mall.MallProduct(recipe="transport-belt")], layout=layout, search_sec=0, target_minutes=0))
    at = next((m["x"] + 1, m["y"] + 1) for piece in built["segments"] for m in piece["machines"] if m["recipe"] == "transport-belt" and not m["head"] and not m["helper"])

    def measure(items: list[dict[str, Any]], **how: Any) -> dict[str, Any]:
        # 25 crafts of two belts: 50 of the 100 its one slot holds, and no iron since
        machine = {"x": at[0], "y": at[1], "made": 25, "short": {"iron-plate": 1}}
        return {"ok": True, "results": [{"machines": [machine]}]}

    monkeypatch.setattr(rival_measure, "measure", measure)
    got = next(m for m in mall.verify(built)["machines"] if m["recipe"] == "transport-belt" and not m["head"] and not m["helper"])
    assert got["made"] == 50
    assert not got["full"] and not got["ok"]
