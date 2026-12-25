"""Rows of furnaces, made to stand one under another.

      0 1 2 3 4 ...
    0   F     # #   # #      F: fuel, from the top edge straight down to the next row
    1   S S   # #   # #      S: splitter, it gives this row its share
    2   F > v i o p i o      i, o: arms in and out, p: pole
    3   F   > > > > > >      ore on the right lane, fuel on the left one
    4 > F > ^ > > > > >      ore dives under the fuel; the plates leave on the right
    5   F     i o p i o
    6   F     # #   # #
    7   F     # #   # #

Ore and fuel both join the common belt from the side, one from below and one from above. A belt that joins from the side
fills the near lane only, so neither can take the room of the other, also when the player brings ore on both lanes.
Every furnace reaches the further one of the two belts with a long-handed inserter: 8 tiles instead of 11.

Electric furnaces stand the same way without the left part: ore on both lanes, a pole between the arms, 10 tiles high.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from bp_studio.catalog import BELTS, BURNERS, MACHINES, POLES, MachineSpec, PoleSpec, RecipeSpec, get_recipe, inserter_speed
from bp_studio.layout import gap_pole
from bp_studio.models import BlueprintVariant, Direction21, MachinePreferences, ModulePreset, PlacedEntity, QualityTier, StageReport, StudioConfig
from bp_studio.planner import settled, solve_production_dag

NORTH, EAST, SOUTH = Direction21.NORTH, Direction21.EAST, Direction21.SOUTH
FUEL_X = 1  # the column of the fuel belt
FIRST_X = 4  # the first furnace that burns fuel
FURNACES = ("stone-furnace", "steel-furnace", "electric-furnace")
FUEL_KJ = {"coal": 4_000.0, "solid-fuel": 12_000.0}
RECIPES = ("iron-plate", "copper-plate", "steel-plate", "stone-brick")  # measured in the game with every furnace
LONG = "long-handed-inserter"
ARMS = ("inserter", "fast-inserter", "bulk-inserter", "stack-inserter")  # slowest first


@dataclass(frozen=True)
class Row:
    """What one row does. Every row of a layout is the same."""

    recipe: RecipeSpec
    furnace: MachineSpec
    fuel: str  # "" for electric furnaces
    furnaces: int
    per_sec: float  # of the product
    ore_per_sec: float
    fuel_per_sec: float
    arm: str  # the short one; the other one is always long-handed

    @property
    def height(self) -> int:
        """Also from one row to the next."""
        return 2 * self.furnace.height + 4

    @property
    def ore_at(self) -> tuple[int, int]:
        return 0, 4


def _furnace_speed(recipe: RecipeSpec, furnace: MachineSpec, fuel: str, cfg: StudioConfig) -> tuple[float, str]:
    """(crafts a second of one furnace with the arms the player has, the slowest short arm that keeps up)."""
    crafts = furnace.crafting_speed / recipe.energy_required
    into = recipe.ingredients[0][1] * crafts + (furnace.power_kw / FUEL_KJ[fuel] if fuel else 0.0)
    out = recipe.results[0][1] * crafts
    mine = ARMS[: ARMS.index(cfg.inserter_tier) + 1]
    arm = next((a for a in mine if inserter_speed(a, cfg) >= max(into, out)), mine[-1])
    slowest = min(inserter_speed(arm, cfg), inserter_speed(LONG, cfg))
    return crafts * min(1.0, slowest / max(into, out)), arm


def full_row(recipe_name: str, furnace: str, cfg: StudioConfig, fuel: str = "coal", per_sec: float | None = None) -> Row:
    """The longest row its ore belt can feed (one lane of it beside fuel) and one belt can carry away, or a shorter one for `per_sec`."""
    recipe, spec = get_recipe(recipe_name), BURNERS.get(furnace) or MACHINES[furnace]
    fuel = fuel if furnace in BURNERS else ""
    speed, arm = _furnace_speed(recipe, spec, fuel, cfg)
    ore, made = recipe.ingredients[0][1], recipe.results[0][1]
    lane = BELTS[cfg.belt_tier].items_per_sec / 2
    most = min((lane if fuel else 2 * lane) / ore, 2 * lane / made)  # crafts a second
    crafts = most if per_sec is None else min(most, per_sec / made)
    count = max(1, math.ceil(crafts / speed - 1e-6))
    return Row(recipe, spec, fuel, count, crafts * made, crafts * ore,
               crafts * recipe.energy_required / spec.crafting_speed * spec.power_kw / FUEL_KJ[fuel] if fuel else 0.0, arm)


def _columns(count: int, pole: PoleSpec) -> tuple[list[int], list[int]]:
    """Where the furnaces of one side stand, and the gaps between them for poles that reach every arm."""
    reach = (pole.supply_area_size - pole.width) // 2  # columns on each side of the pole
    xs, poles, x, room = [], [], FIRST_X, reach // 2
    for _ in range(count):
        if room == 0:
            poles.append(x)
            x, room = x + pole.width, reach  # as many furnaces of two tiles as both poles reach together
        xs.append(x)
        x, room = x + 2, room - 1
    if not poles or x - poles[-1] - pole.width > reach:
        poles.append(x)  # the last furnaces need one behind them
    return xs, poles


def entities_of(row: Row, cfg: StudioConfig) -> list[PlacedEntity]:
    """The things of one row. Raises ValueError for electric furnaces when only substations are allowed: they do not fit between the arms."""
    pole = gap_pole(cfg.pole_type) or POLES["substation"]
    belt = BELTS[cfg.belt_tier]
    out: list[PlacedEntity] = []

    def put(name: str, x: int, y: int, way: Direction21, role: str, **more: object) -> None:
        out.append(PlacedEntity(name=name, x=x, y=y, direction=way, role=role, **more))  # type: ignore[arg-type]

    if not row.fuel:
        if pole.width > 1:
            raise ValueError("a row of electric furnaces needs small or medium poles")
        columns = math.ceil(row.furnaces / 2)
        for x in range(3 * columns):
            put(belt.belt_name, x, 4, EAST, "in_belt")
            put(belt.belt_name, x, 5, EAST, "out_belt")
        for k in range(row.furnaces):
            x, lower = 3 * (k // 2), k % 2 == 1
            put(row.furnace.name, x, 7 if lower else 0, NORTH, "primary", width=3, height=3, recipe=row.recipe.name)
            put(LONG if lower else row.arm, x, 6 if lower else 3, NORTH if lower else SOUTH, "inserter")
            put(row.arm if lower else LONG, x + 2, 6 if lower else 3, SOUTH if lower else NORTH, "inserter")
        for c in sorted({*range(0, columns, 2), columns - 1}):  # each reaches the near arms of the next furnaces too
            for y in (3, 6):
                put(pole.name, 3 * c + 1, y, NORTH, "pole")
        return out

    # the fuel: through the whole row, and a share of it to the common belt
    for y in (0, *range(2, row.height)):
        put(belt.belt_name, FUEL_X, y, SOUTH, "in_belt")
    put(belt.splitter_name, FUEL_X, 1, SOUTH, "in_belt", width=2)
    put(belt.belt_name, 2, 2, EAST, "in_belt")
    put(belt.belt_name, 3, 2, SOUTH, "in_belt")
    # the ore: under the fuel, then onto the common belt from below
    put(belt.underground_name, 0, 4, EAST, "in_belt", io_type="input")
    put(belt.underground_name, 2, 4, EAST, "in_belt", io_type="output")
    put(belt.belt_name, 3, 4, NORTH, "in_belt")

    xs, poles = _columns(math.ceil(row.furnaces / 2), pole)
    end = max(xs[-1] + 2, poles[-1] + pole.width)
    for x in range(3, xs[-1] + 2):
        put(belt.belt_name, x, 3, EAST, "in_belt")
    for x in range(FIRST_X, end):
        put(belt.belt_name, x, 4, EAST, "out_belt")
    for k in range(row.furnaces):
        x, lower = xs[k // 2], k % 2 == 1
        put(row.furnace.name, x, 6 if lower else 0, NORTH, "primary", width=2, height=2, recipe=row.recipe.name)
        # an arm points to where it takes from
        put(LONG if lower else row.arm, x, 5 if lower else 2, NORTH if lower else SOUTH, "inserter")
        put(row.arm if lower else LONG, x + 1, 5 if lower else 2, SOUTH if lower else NORTH, "inserter")
    for x in poles:
        for y in {5: (2, 5), 7: (2,), 18: (1,)}[pole.supply_area_size]:  # small ones reach the arms of one side only
            put(pole.name, x, y, NORTH, "pole", width=pole.width, height=pole.height)
    return out


def stacked(row: Row, rows: int, cfg: StudioConfig) -> BlueprintVariant:
    """So many rows one under another. The fuel comes in once, at the top; every row has its own ore and its own exit."""
    one = entities_of(row, cfg)
    wide = max(e.x2 for e in one)
    ore, made = row.recipe.ingredients[0][0], row.recipe.results[0][0]
    entities = []
    for k in range(rows):
        for e in one:
            mark: tuple[str, float] | None = None
            if (e.x, e.y) == row.ore_at:
                mark = ore, row.ore_per_sec
            elif row.fuel and (e.x, e.y) == (FUEL_X, 0) and k == 0:
                mark = row.fuel, row.fuel_per_sec * rows
            elif (e.x, e.y) == (wide - 1, row.height // 2):
                mark = made, row.per_sec
            entities.append(e.model_copy(update={"y": e.y + k * row.height, **({"icon_name": mark[0], "flow_per_sec": round(mark[1], 4)} if mark else {})}))
    belt = BELTS[cfg.belt_tier].items_per_sec
    arms = sum({"inserter": 13.0, LONG: 18.0, "fast-inserter": 46.0, "bulk-inserter": 132.0, "stack-inserter": 160.0}[e.name] for e in one if e.role == "inserter")
    crafts = row.per_sec / row.recipe.results[0][1]
    exact = crafts * row.recipe.energy_required / row.furnace.crafting_speed
    power = (arms + (0.0 if row.fuel else exact * row.furnace.power_kw)) * rows / 1000
    load = max(row.ore_per_sec / (belt / 2 if row.fuel else belt), row.per_sec / belt, row.fuel_per_sec * rows / belt) * 100
    name = f"Furnace rows {rows}x{row.furnaces}"
    return BlueprintVariant(
        variant_id=name, path_name=name, path_tagline="rows of furnaces, one under another", strategy_tag="auto|bare|med|s4",
        entities=entities, tile_width=wide, tile_height=row.height * rows, occupied_tiles=sum(e.width * e.height for e in entities),
        items_per_sec=round(row.per_sec * rows, 4), power_mw=round(power, 3), beacons_avg=0.0, max_belt_load_pct=round(load, 1), copies=rows,
        raw_inputs_per_sec={ore: round(row.ore_per_sec * rows, 4), **({row.fuel: round(row.fuel_per_sec * rows, 4)} if row.fuel else {})},
        stages=[StageReport(
            stage_index=1, item_name=made, recipe_name=row.recipe.name, machine_name=row.furnace.name, required_per_sec=round(row.per_sec * rows, 2),
            actual_per_sec=round(row.per_sec * rows, 2), exact_machines=exact * rows, machine_count=row.furnaces * rows, parallel_rows=rows,
            utilization_pct=round(min(100.0, exact / row.furnaces * 100), 1), effective_productivity=0.0, power_mw=round(power, 3),
            max_belt_load_pct=round(load, 1), stage_width=wide, stage_height=row.height * rows)],
    )


def split_into_rows(per_sec: float, most: float) -> tuple[int, float]:
    """(how many rows, what each of them makes a second) for a player who wants `per_sec`; one full row makes `most`.

    Rows are always full (the user's choice, 2026-12-25): some may be spare, but one blueprint serves every rate.
    """
    return max(1, math.ceil(per_sec / most - 1e-6)), most


def burns(recipe_name: str, machines: MachinePreferences) -> bool:
    """The player wants this product from furnaces that burn fuel: only these rows make it, no other part of the search."""
    return recipe_name in RECIPES and machines.furnace in BURNERS


def rows_for(cfg: StudioConfig) -> BlueprintVariant | None:
    """The rows for these settings, or None when they have no place here: another product, electric furnaces with
    modules or beacons (the search makes those), or poles that do not fit.

    What goes into the furnaces comes from outside, also plates for steel; an electric row is no answer when the player
    wants those plates made inside. Raises ValueError when one belt of
    fuel cannot feed so many rows.
    """
    burner = burns(cfg.target_recipe, cfg.machines)
    if cfg.target_recipe not in RECIPES or cfg.quality != QualityTier.NORMAL and not burner or cfg.module_preset != ModulePreset.NONE and not burner:
        return None
    if not burner and not cfg.allow_long_inserters:
        return None
    if not burner and len(solve_production_dag(settled(cfg)).stages) > 1:
        return None
    if burner and cfg.quality != QualityTier.NORMAL:
        cfg = cfg.model_copy(update={"quality": QualityTier.NORMAL})
    row = full_row(cfg.target_recipe, cfg.machines.furnace, cfg)
    rows, _ = split_into_rows(cfg.target_items_per_sec, row.per_sec)
    belt = BELTS[cfg.belt_tier].items_per_sec
    if row.fuel and row.fuel_per_sec * rows > belt:
        most = math.floor(belt / row.fuel_per_sec)
        raise ValueError(f"One belt of fuel feeds {most} rows of furnaces, {most * row.per_sec:g} a second. Ask for less or choose faster belts.")
    try:
        return stacked(row, rows, cfg)
    except ValueError:  # substations do not fit between the arms of electric furnaces
        return None


def preview(recipe_name: str, machines: MachinePreferences) -> dict[str, object]:
    """For the page: is this made in a furnace the player can choose, and what comes in when it burns fuel."""
    if recipe_name not in RECIPES:
        return {"furnaces": []}
    out: dict[str, object] = {"furnaces": list(FURNACES)}
    if burns(recipe_name, machines):
        out |= {"preview_external_inputs": sorted([get_recipe(recipe_name).ingredients[0][0], "coal"]), "preview_stage_count": 1,
                "preview_stages": [recipe_name], "intermediates": []}
    return out
