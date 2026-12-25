"""Blueprints with parameters: the game asks for them when the blueprint is built, the page asks before it counts.

A parameter stands in the blueprint as a name such as `parameter-0`. The player's answer is written over it everywhere.
A parameter that is an ingredient of another one follows from that answer.
"""

from __future__ import annotations

import json
import re
from typing import Any

from bp_studio.catalog import MACHINES, RECIPES

NAME = re.compile(r"parameter-\d+")


def _places(bp: dict[str, Any]) -> tuple[dict[str, set[str]], set[str]]:
    """Parameter -> the machines it is a recipe in; and every parameter that stands anywhere in the entities."""
    recipes: dict[str, set[str]] = {}
    for e in bp.get("entities") or []:
        if NAME.fullmatch(str(e.get("recipe") or "")):
            recipes.setdefault(e["recipe"], set()).add(e["name"])
    return recipes, set(re.findall(r'"(parameter-\d+)"', json.dumps(bp.get("entities") or [])))


def options(machines: set[str]) -> list[str]:
    """Recipes that every one of these machines can make."""
    known = [MACHINES[m] for m in machines if m in MACHINES]
    if len(known) < len(machines):
        return []
    return sorted(
        n for n, r in RECIPES.items()
        if all(set(r.categories) & set(m.categories) and (m.supports_fluid or all(k == "item" for _, _, k in r.ingredients)) for m in known)
    )


def asked(bp: dict[str, Any]) -> list[dict[str, Any]]:
    """What the player has to choose: [{id, name (the author's words), options}]."""
    recipes, _ = _places(bp)
    said = {p.get("id"): str(p.get("name") or "") for p in bp.get("parameters") or [] if p.get("type") == "id"}
    return [{"id": i, "name": said.get(i, ""), "options": options(recipes[i])} for i in sorted(recipes, key=lambda i: int(i.split("-")[1]))]


def fill(bp: dict[str, Any], answers: dict[str, str]) -> dict[str, Any]:
    """The blueprint with the answers written in. Settings that name a parameter nobody answered are taken out."""
    recipes, found = _places(bp)
    if not found:
        return bp
    names = {i: n for i, n in answers.items() if i in recipes and n in options(recipes[i])}
    parts: dict[str, list[str]] = {}
    for p in bp.get("parameters") or []:
        if p.get("ingredient-of"):
            parts.setdefault(p["ingredient-of"], []).append(p.get("id") or "")
    for _ in range(len(parts) + 1):  # an ingredient may have ingredients of its own
        for whole, ids in parts.items():
            if names.get(whole) in RECIPES:
                for i, (item, _, _) in zip(ids, RECIPES[names[whole]].ingredients):
                    names.setdefault(i, item)

    def clean(v: Any) -> Any:
        if isinstance(v, dict):
            out = {}
            for k, x in v.items():
                k = names.get(k, k)
                if NAME.fullmatch(k) or isinstance(x, str) and NAME.fullmatch(x) and x not in names:
                    if k in ("name", "id"):
                        return None  # a filter, a request or a module without a name says nothing
                    continue
                x = clean(x)
                if x is not None:
                    out[k] = x
            return out
        if isinstance(v, list):
            return [x for x in map(clean, v) if x is not None]
        return names.get(v, v) if isinstance(v, str) else v

    return {**{k: v for k, v in bp.items() if k != "parameters"}, "entities": [clean(e) for e in bp["entities"]]}
