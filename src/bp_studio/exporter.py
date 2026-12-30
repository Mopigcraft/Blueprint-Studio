"""Factorio 2.1 + Space Age Draftsman 4.0.1 exporter (blueprint icons, grid snapping, display panels with amounts)."""

from __future__ import annotations

import math
from collections import Counter

import attrs
from draftsman.blueprintable import Blueprint, BlueprintBook
from draftsman.classes.mixins.circuit_enable import CircuitEnableMixin
from draftsman.constants import Direction
from draftsman.entity import new_entity
from draftsman.prototypes.pump import Pump
from draftsman.signatures import Condition, Icon, ItemFilter, SignalID

from bp_studio import __version__, aquilo, heat
from bp_studio.catalog import ALL_POLES, BELTS, get_recipe, pole_reach
from bp_studio.loops import self_feeding
from bp_studio.models import BlueprintVariant, Direction21, PlacedEntity, StudioConfig, TileMode
from bp_studio.multi import is_multi, orders_of
from bp_studio.scoring import measured_rate

UNDERGROUND_NAMES = {s.underground_name for s in BELTS.values()}
DIRECTIONAL_ROLES = {"in_belt", "out_belt", "inserter"}


@attrs.define
class GatedPump(CircuitEnableMixin, Pump):
    """A pump with a condition: Draftsman's own leaves out that the condition is switched on."""

    __hash__ = Pump.__hash__


def pole_wires(entities: list[PlacedEntity]) -> list[tuple[int, int]]:
    """Index pairs of poles to join with copper wire: the shortest wires that make one grid, at most 5 per pole.

    Factorio joins poles by itself only when a player places them one by one, never in a pasted blueprint.
    """
    poles = [(i, e.x + e.width / 2, e.y + e.height / 2, pole_reach(e)[1]) for i, e in enumerate(entities) if e.name in ALL_POLES]
    near = []
    for n, (i, ax, ay, ar) in enumerate(poles):
        for j, bx, by, br in poles[:n]:
            d = math.hypot(ax - bx, ay - by)
            if d <= min(ar, br) + 1e-6:
                near.append((d, j, i))
    group = {i: i for i, *_ in poles}

    def root(i: int) -> int:
        while group[i] != i:
            i = group[i]
        return i

    degree = dict.fromkeys(group, 0)
    wires = []
    for _, a, b in sorted(near):
        if root(a) != root(b) and degree[a] < 5 and degree[b] < 5:
            group[root(a)] = root(b)
            degree[a] += 1
            degree[b] += 1
            wires.append((a, b))
    return wires


def panel_texts(v: BlueprintVariant) -> dict[int, str]:
    """`id(panel)` -> amount per second and, for belts, how full the belt is.

    The product's panels say what was measured; while nothing was, they say the plan and that it is one.
    """
    flows = {**v.byproducts_per_sec, **v.raw_inputs_per_sec}
    marked = [e for e in v.entities if e.icon_name]  # a belt may stand in for a panel that found no room
    # One end, one amount: a belt marked like the panel right beside it is the same end, not a second one (it halved
    # the amount and drew two badges, "2 belts", for one belt)
    signs = {(e.x, e.y): e.icon_name for e in marked if e.name == "display-panel" or e.role == "signpost"}
    panels = [
        e for e in marked
        if (e.x, e.y) in signs or not any(signs.get((e.x + dx, e.y + dy)) == e.icon_name for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)))
    ]
    count = Counter(e.icon_name for e in panels)
    speeds = {name: b.items_per_sec for b in BELTS.values() for name in (b.belt_name, b.underground_name, b.splitter_name)}
    belt = max((speeds[e.name] for e in v.entities if e.name in speeds), default=0.0)
    by_prod = {p.item: p for p in v.products}
    texts = {}
    for e in panels:
        assert e.icon_name
        # Whatever is neither brought in nor a byproduct is the product
        if e.icon_name in by_prod and e.icon_name not in v.raw_inputs_per_sec:
            p = by_prod[e.icon_name]
            flow = e.flow_per_sec if e.flow_per_sec is not None else p.planned
            got = p.measured if p.measured is not None else p.simulated
            note = ""
            if got is None:
                note = " planned"
            elif p.planned > 0:
                flow *= got / p.planned
        else:
            flow = e.flow_per_sec if e.flow_per_sec is not None else flows.get(e.icon_name, v.items_per_sec) / count[e.icon_name]
            note = ""
            if e.icon_name not in flows and "|" not in e.icon_name:  # the product
                got = measured_rate(v)
                if got is None:
                    note = " planned"
                elif v.items_per_sec > 0:
                    flow *= got / v.items_per_sec
        text = f"{flow:.1f}/s" if flow >= 1 else f"{flow:.2g}/s"
        if e.icon_type == "item" and belt:
            high = min((v.stacks.get(n, 1) for n in e.icon_name.split("|") if n), default=1) if e.role != "out_belt" else 1
            text += f" = {max(1, math.ceil(flow / (belt * high) * 100 - 0.05))}%"
        texts[id(e)] = text + note
    return texts


def first_fill_note(v: BlueprintVariant) -> str:
    """A loop stands still until it was filled once: whoever pastes the blueprint has to read that."""
    f = self_feeding(v)
    if not f:
        return ""
    if f.get("farm"):
        return (f"\nTo start: bioflux, water, power; then by hand 1 {f['item']} into each of the {f['total']} egg machines and {f['nutrients_each']} nutrients as fuel "
                f"into each nutrient machine ({f['feeders']}). 15 minutes without any of the three and the eggs hatch.")
    if f.get("fluid"):
        return (f"\nThis block feeds itself: no {f['item']} comes in from outside. To start it, pour {f['each']} {f['item']} into every storage tank "
                f"(or the pipes on it), once ({f['total']} in all). The pump lets out only what the loop has over; the first of it leaves after about {f['minutes']} minutes.")
    return (f"\nThis block feeds itself: no {f['item']} comes in from outside. To start it, put {f['each']} {f['item']} into every {f['machine']} by hand, "
            f"once ({f['total']} in all). It fills its own loop first; the surplus usually starts to leave within about {f['minutes']} minutes.")


def shared_belts(v: BlueprintVariant) -> str:
    """Entry belts with a thing of its own on each lane: the drawing in the game cannot show that both must be brought."""
    count = Counter(e.icon_name for e in v.entities if e.icon_name and "|" in e.icon_name and all(e.icon_name.split("|")) and e.role != "out_belt")
    return "".join(f"\nBelts in: {n} with {' on one lane and '.join(name.split('|'))} on the other" for name, n in count.items())


def to_draftsman_blueprint(variant: BlueprintVariant, config: StudioConfig, description: str | None = None) -> Blueprint:
    bp = Blueprint()
    bp.version = (2, 1)
    rec = get_recipe(config.target_recipe)
    got, plan = measured_rate(variant), variant.items_per_sec
    if is_multi(config):
        orders = orders_of(config)
        names = " + ".join(get_recipe(o.recipe).display_name for o in orders)
        bp.label = f"{names} [{variant.tile_width}x{variant.tile_height}]"
        where = "in Factorio" if variant.real_items_per_sec is not None else "in the simulator"
        if variant.products:
            parts = []
            for p in variant.products:
                g = p.measured if p.measured is not None else p.simulated
                parts.append(f"{p.item}: {p.planned:.2f}/s planned" if g is None else f"{p.item}: {g:.2f}/s {where} (plan {p.planned:.2f}/s)")
            output = "; ".join(parts)
        else:
            output = "; ".join(f"{o.recipe}: {o.items_per_sec:.2f}/s planned" for o in orders)
    else:
        shown = f"{plan:.1f}/s planned" if got is None else f"{got:.1f}/s"
        bp.label = f"{rec.display_name} [{variant.tile_width}x{variant.tile_height} | {shown}]"
        where = "in Factorio" if variant.real_items_per_sec is not None else "in the simulator"
        output = f"{plan:.2f}/s planned" if got is None else f"{got:.2f}/s measured {where} (planned {plan:.2f}/s)"
    bp.description = (
        f"Blueprint Studio {__version__} (Vanilla Factorio 2.1 + Space Age)\n"
        f"Path: {variant.path_name} | Area: {variant.area} ({variant.tile_width}x{variant.tile_height})\n"
        f"Output: {output} | Power: {variant.power_mw:.2f} MW | Fill: {variant.packing_density*100:.1f}%"
        + (aquilo.description(variant) if variant.heat_inputs else "")
        + shared_belts(variant) + first_fill_note(variant)
    )
    if variant.planet == heat.AQUILO and variant.heat_inputs:
        for x in range(variant.tile_width):  # nothing can be built on the ice itself
            for y in range(variant.tile_height):
                bp.tiles.append("concrete", position=(x, y))
    if description is not None:  # a block of a book: how it joins the others
        bp.label = variant.path_name
        bp.description = description

    if is_multi(config):
        icons = []
        for idx, o in enumerate(orders_of(config)[:4]):
            r = get_recipe(o.recipe)
            if r.results:
                r_name, _, r_type = r.results[0]
                icons.append(Icon(index=idx, signal=SignalID(name=r_name, type="fluid" if r_type == "fluid" else "item")))
        if icons:
            bp.icons = icons
    elif rec.results:
        r_name, _, r_type = rec.results[0]
        bp.icons = [Icon(index=0, signal=SignalID(name=r_name, type="fluid" if r_type == "fluid" else "item"))]

    if variant.repeat:
        bp.snapping_grid_size = (variant.repeat.pitch, variant.tile_height)
        bp.absolute_snapping = False
    elif config.tile_mode != TileMode.NONE:
        bp.snapping_grid_size = (variant.tile_width, variant.tile_height)
        bp.absolute_snapping = False

    texts = panel_texts(variant)
    # The layout itself keeps its panels: they tell the game test what comes in where
    placed = [e for e in variant.entities if config.add_io_signposts or e.name != "display-panel"]
    for e in placed:
        kwargs: dict[str, object] = {"tile_position": (e.x, e.y)}
        if e.quality.value != "normal":
            kwargs["quality"] = e.quality.value

        if (
            e.role in DIRECTIONAL_ROLES
            or e.name in UNDERGROUND_NAMES
            or e.splitter
            or e.name in ("pipe-to-ground", "pump")
            or (e.role in ("primary", "sub_craft") and e.direction != Direction21.NORTH)
        ):
            kwargs["direction"] = Direction(e.direction.value)

        if e.name in UNDERGROUND_NAMES and e.io_type is not None:
            kwargs["io_type"] = e.io_type

        if e.name == "display-panel":
            # Every panel says how much passes here
            if e.icon_name:
                kwargs["icon"] = {"name": e.icon_name, "type": e.icon_type}
            if id(e) in texts:
                kwargs["text"] = texts[id(e)]
                kwargs["always_show_in_alt_mode"] = True

        dent = GatedPump(e.name, **kwargs) if e.condition and e.name == "pump" else new_entity(e.name, **kwargs)
        if e.filters:
            dent.use_filters = True
            if e.filter_but:
                dent.filter_mode = "blacklist"
            least = {"quality": e.filter_from, "comparator": "≥"} if e.filter_from else {}
            dent.filters = [ItemFilter(index=i, name=name, **least) for i, name in enumerate(e.filters)]
        for key, value in (e.splitter or {}).items():
            setattr(dent, key, value)
        # In Draftsman 4.0.1 (attrs), `recipe` is an instance attribute (not class attribute),
        # and Furnace instances do not have `recipe` — set it directly on the instance!
        if e.recipe is not None and e.role in ("primary", "sub_craft") and "furnace" not in e.name and hasattr(dent, "recipe"):
            dent.recipe = e.recipe
        if e.modules and hasattr(dent, "request_modules"):
            slot_idx = 0
            for mn, cnt in e.modules.items():
                if cnt > 0:
                    # Modules are quality of the config everywhere (planner, scoring), whatever the machine is
                    dent.request_modules(mn, range(slot_idx, slot_idx + cnt), quality=config.quality.value)
                    slot_idx += cnt
        if e.slots is not None:
            dent.bar = e.slots
        if e.hand:
            dent.override_stack_size = e.hand
        if e.requests:
            section = dent.add_section()
            section.index = 1
            for k, (item, n) in enumerate(e.requests.items()):
                section.set_signal(k, item, n)
        if e.condition and "sum" in e.condition:  # a combinator: all that lies on the belt it is wired to, as one number
            dent.first_operand, dent.operation, dent.second_operand, dent.output_signal = "signal-each", "+", 0, "signal-S"
        elif e.condition and "count" in e.condition:  # a belt that stands while that number is too large
            dent.circuit_enabled = True
            dent.circuit_condition = Condition(first_signal=SignalID(name="signal-S", type="virtual"), comparator="<", constant=e.condition["below"])
        elif e.condition and "wire" in e.condition:
            dent.circuit_enabled = True
            dent.circuit_condition = Condition(first_signal=SignalID(name="signal-everything", type="virtual"), comparator="<", constant=e.condition["below"])
        elif e.condition and "tower" in e.condition:
            dent.circuit_enabled = True
            dent.circuit_condition = Condition(first_signal=SignalID(name="signal-T", type="virtual"), comparator="<", constant=e.condition["below"])
        elif e.condition:
            dent.circuit_enabled = True
            dent.circuit_condition = Condition(first_signal=SignalID(name=e.condition["fluid"], type="fluid"), comparator=">", constant=e.condition["above"])
        bp.entities.append(dent)

    for a, b in pole_wires(placed):
        bp.add_power_connection(bp.entities[a], bp.entities[b])
    for i, e in enumerate(placed):
        if e.condition and "sum" in e.condition:
            dx, dy = e.condition["sum"]
            loop = bp.entities[next(k for k, t in enumerate(placed) if (t.x, t.y) == (e.x + dx, e.y + dy))]
            loop.read_contents, loop.read_mode = True, 2  # everything on the whole belt, held
            bp.add_circuit_connection("red", loop, bp.entities[i], side_2="input")
        elif e.condition and "count" in e.condition:
            dx, dy = e.condition["count"]
            counter = bp.entities[next(k for k, t in enumerate(placed) if (t.x, t.y) == (e.x + dx, e.y + dy))]
            bp.add_circuit_connection("red", counter, bp.entities[i], side_1="output")
        elif e.condition and "wire" in e.condition:
            for dx, dy in e.condition["wire"]:
                bp.add_circuit_connection("red", bp.entities[next(k for k, t in enumerate(placed) if (t.x, t.y) == (e.x + dx, e.y + dy))], bp.entities[i])
        elif e.condition and "tower" in e.condition:
            tower = bp.entities[next(k for k, t in enumerate(placed) if (t.x, t.y) == (e.x + e.condition["tower"][0], e.y + e.condition["tower"][1]))]
            tower.read_temperature, tower.temperature_signal = True, SignalID(name="signal-T", type="virtual")
            bp.add_circuit_connection("red", tower, bp.entities[i])
        elif e.condition and "tank" in e.condition:
            tank = (e.x + e.condition["tank"][0], e.y + e.condition["tank"][1])
            bp.add_circuit_connection("red", bp.entities[next(k for k, t in enumerate(placed) if (t.x, t.y) == tank and t.name == "storage-tank")], bp.entities[i])
    return bp


def export_blueprint_string(variant: BlueprintVariant, config: StudioConfig, description: str | None = None) -> str:
    return to_draftsman_blueprint(variant, config, description).to_string()


def export_book_string(
    variants: list[BlueprintVariant],
    config: StudioConfig,
    label: str = "Studio Pareto Book",
    description: str | None = None,
    own: list[tuple[StudioConfig, str]] | None = None,
) -> str:
    """`own`: for the blocks of one factory, the plan and the description of every blueprint, in the same order."""
    book = BlueprintBook()
    book.version = (2, 1)
    book.label = label
    if description is not None:
        book.description = description
    for k, v in enumerate(variants):
        c, text = own[k] if own else (config, None)
        book.blueprints.append(to_draftsman_blueprint(v, c, text))
    return book.to_string()
