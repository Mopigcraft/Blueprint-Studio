"""What the app draws besides the entities: the production diagram, fluids and module slots of machines."""

from __future__ import annotations

from typing import Any

from bp_studio.catalog import MACHINES, get_fluidbox_ports, get_recipe, made_per_craft, pipe_openings, port_fluids
from bp_studio.models import BlueprintVariant


def production_graph(v: BlueprintVariant) -> dict[str, list[dict[str, Any]]]:
    """Nodes (inputs, stages, byproducts) with their column, and edges with the amount per second."""
    nodes: dict[str, dict[str, Any]] = {}
    made: dict[str, str] = {}  # item -> node that makes it
    use: list[tuple[str, str, float]] = []
    extra: list[tuple[str, str, float]] = []
    for s in v.stages:
        key = f"stage:{s.item_name}:{s.machine_name}"
        nodes[key] = {
            "id": key, "kind": "stage", "item": s.item_name, "rate": s.required_per_sec, "machine": s.machine_name,
            "machines": s.machine_count, "busy": s.utilization_pct,
        }
        made.setdefault(s.item_name, key)
        rec = get_recipe(s.recipe_name)
        made_each = made_per_craft(rec, s.item_name, s.effective_productivity) if any(n == s.item_name for n, _, _ in rec.results) else s.effective_productivity
        crafts = s.required_per_sec / max(1e-9, made_each)
        use += [(key, name, crafts * a) for name, a, _ in rec.ingredients]
        extra += [(key, name, crafts * made_per_craft(rec, name, s.effective_productivity)) for name, _, _ in rec.results if name != s.item_name]
    # What furnaces burn is no ingredient of any recipe, and it comes in all the same
    coal = v.raw_inputs_per_sec.get("coal")
    if coal and not any(item == "coal" for _, item, _ in use):
        use += [(f"stage:{s.item_name}:{s.machine_name}", "coal", coal) for s in v.stages if s.machine_name in ("stone-furnace", "steel-furnace")]
    # The same for what biochambers burn
    food = v.raw_inputs_per_sec.get("nutrients")
    if food and not any(item == "nutrients" for _, item, _ in use):
        use += [(f"stage:{s.item_name}:{s.machine_name}", "nutrients", food * s.machine_count) for s in v.stages if s.machine_name == "biochamber"]
    edges = []
    for key, item, rate in use:
        if made.get(item) == key:  # it needs its own product (fish, asteroids): what comes from outside, no way back to itself
            if item not in v.raw_inputs_per_sec:
                continue
            nodes.setdefault(f"in:{item}", {"id": f"in:{item}", "kind": "input", "item": item, "rate": 0.0})["rate"] += rate
            edges.append({"from": f"in:{item}", "to": key, "item": item, "rate": round(rate, 3)})
            continue
        if item not in made:
            made[item] = f"in:{item}"
            nodes[made[item]] = {"id": made[item], "kind": "input", "item": item, "rate": 0.0}
        source = nodes[made[item]]
        if source["kind"] == "input":
            source["rate"] += rate
        edges.append({"from": source["id"], "to": key, "item": item, "rate": round(rate, 3)})
    for key, item, rate in extra:
        if item in v.byproducts_per_sec:
            node = nodes.setdefault(f"out:{item}", {"id": f"out:{item}", "kind": "waste", "item": item, "rate": 0.0})
            node["rate"] += rate
            edges.append({"from": key, "to": node["id"], "item": item, "rate": round(rate, 3)})
    # The planner knows exactly what comes in and goes out, so the diagram says the same as the panels
    for node in nodes.values():
        exact = {"input": v.raw_inputs_per_sec, "waste": v.byproducts_per_sec}.get(node["kind"], {}).get(node["item"])
        if exact and node["rate"]:
            for e in edges:
                if node["id"] in (e["from"], e["to"]):
                    e["rate"] = round(e["rate"] * exact / node["rate"], 3)
            node["rate"] = exact
    # A node stands one column to the right of everything it needs
    column = dict.fromkeys(nodes, 0)
    for _ in nodes:
        for e in edges:
            column[e["to"]] = max(column[e["to"]], min(len(nodes), column[e["from"]] + 1))
    for e in edges:  # inputs stand right before the first stage that takes them
        if nodes[e["from"]]["kind"] == "input":
            column[e["from"]] = min(column[o["to"]] for o in edges if o["from"] == e["from"]) - 1
    for key, node in nodes.items():
        node["column"] = column[key]
        node["rate"] = round(node["rate"], 3)
    return {"nodes": list(nodes.values()), "edges": edges}


def drawing_extras(v: BlueprintVariant) -> list[dict[str, Any]]:
    """Per entity: where fluids enter and leave a machine, and how many modules it can take."""
    pipes = {(e.x, e.y): e.fluid_name for e in v.entities if e.role == "pipe"}
    out: list[dict[str, Any]] = []
    for e in v.entities:
        info: dict[str, Any] = {}
        if e.role == "beacon":
            info["slots"] = 2
        elif e.recipe and e.name in MACHINES:
            info["slots"] = MACHINES[e.name].module_slots
            fluids = []
            for kind in ("input", "output"):
                carried = port_fluids(e.recipe, kind)
                names = set(carried.values())
                first = {n: k for k, n in reversed(sorted(carried.items()))}  # joined to the next machine without a pipe
                if names:
                    for k, (x, y, d) in enumerate(get_fluidbox_ports(e.name, e.x, e.y, e.direction.value, kind, getattr(e, "mirror", False))):
                        item = (pipes.get((x, y)) or (carried[k] if first[carried[k]] == k else None)) if k in carried else None
                        if item in names:
                            fluids.append({"x": x, "y": y, "d": d, "item": item, "out": kind == "output"})
            if fluids:
                info["fluids"] = fluids
        elif e.name in ("storage-tank", "pump"):
            info["openings"] = pipe_openings(e.name, e.x, e.y, e.direction.value)
        out.append(info)
    return out
