"""Recipes that share one throw of the dice between their products: uranium processing gives U-235 once in 143 crafts.

The number of such a product that comes out in a test is chance. All products together are one per craft, so the rate is
counted from them and multiplied by the chance of the product.
"""

from __future__ import annotations

from bp_studio.catalog import get_recipe


def one_throw(recipe_name: str) -> tuple[list[str], float] | None:
    """(every product, the chance of the first one), or None for a recipe that gives what it says every time."""
    results = get_recipe(recipe_name).results
    if len(results) < 2 or any(k != "item" or not 0.0 < a < 1.0 for _, a, k in results) or abs(sum(a for _, a, _ in results) - 1.0) > 1e-6:
        return None
    return [n for n, _, _ in results], results[0][1]
