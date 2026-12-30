"""Core English Pydantic v2 data models for Blueprint Studio (Factorio 2.1 + Space Age)."""

from __future__ import annotations

from enum import Enum
from typing import Any, Literal
from pydantic import BaseModel, Field, model_validator


class QualityTier(str, Enum):
    NORMAL = "normal"
    UNCOMMON = "uncommon"
    RARE = "rare"
    EPIC = "epic"
    LEGENDARY = "legendary"


class TileMode(str, Enum):
    TILE_X = "tile_x"
    TILE_Y = "tile_y"
    TILE_XY = "tile_xy"
    NONE = "none"


class BeaconStrategy(str, Enum):
    AUTO = "auto"
    COMPACT = "compact"
    SANDWICH = "sandwich"
    NONE = "none"


class ModulePreset(str, Enum):
    MAX_PROD_SPEED_BEACONS = "max_prod_speed_beacons"
    ECO_LOW_POWER = "eco_low_power"
    MAX_SPEED = "max_speed"
    QUALITY_GRIND = "quality_grind"
    MIDGAME_TIER2 = "midgame_tier2"
    NAUVIS_TIER1 = "nauvis_tier1"
    NONE = "none"


class Direction21(int, Enum):
    NORTH = 0
    EAST = 4
    SOUTH = 8
    WEST = 12

    def dx_dy(self) -> tuple[int, int]:
        if self == Direction21.NORTH:
            return (0, -1)
        if self == Direction21.EAST:
            return (1, 0)
        if self == Direction21.SOUTH:
            return (0, 1)
        return (-1, 0)


class MachinePreferences(BaseModel):
    """Explicit user choice of machine buildings per crafting domain."""

    # Assembler 2 and 1: as in a person's layout of the ranking
    electronics: Literal["electromagnetic-plant", "assembling-machine-3", "assembling-machine-2", "assembling-machine-1"] = "electromagnetic-plant"
    metallurgy: Literal["foundry", "electric-furnace", "assembling-machine-3", "assembling-machine-2", "assembling-machine-1"] = "foundry"
    chemistry: Literal["chemical-plant", "cryogenic-plant"] = "chemical-plant"
    assembling: Literal["assembling-machine-3", "assembling-machine-2", "assembling-machine-1"] = "assembling-machine-3"
    # Only for a product that comes straight out of a furnace (`smelting`); furnaces inside a bigger factory stay electric
    furnace: Literal["electric-furnace", "steel-furnace", "stone-furnace"] = "electric-furnace"


class SupplyChoices(BaseModel):
    """Per-material source choices derived from planet preset + interactive user overrides."""

    planet_preset: Literal[
        "direct_only",
        "nauvis_main_bus",
        "nauvis_molten_bus",
        "vulcanus_raw_planet",
        "vulcanus_molten_bus",
        "fulgora_scrap_bus",
        "nauvis_raw_ores",
        "exact",  # only `external_items` come in: the ranking gives us what a person's layout gets
    ] = "nauvis_main_bus"
    iron_source: Literal["auto", "plates", "molten", "melt_ore", "lava", "ores"] = "auto"
    copper_source: Literal["auto", "plates", "molten", "melt_ore", "lava", "ores"] = "auto"
    water_source: Literal["auto", "water_pipe", "vulcanus_acid_steam"] = "auto"
    oil_source: Literal["auto", "gas_pipe", "vulcanus_coal_liquefaction"] = "auto"
    plastic_source: Literal["auto", "ready_belt", "craft_on_site"] = "auto"
    external_items: list[str] = Field(
        default_factory=list,
        description="Intermediate items supplied externally rather than crafted on-site.",
    )


class MoreProduct(BaseModel):
    """One more product of the same production line, with its own rate."""

    recipe: str
    items_per_sec: float = Field(gt=0.0, le=240.0)


class ProductResult(BaseModel):
    """What one product of a line with several was planned to make and what it made, items per second."""

    recipe: str
    item: str
    planned: float
    measured: float | None = None
    simulated: float | None = None


class StudioConfig(BaseModel):
    """Complete user-configured blueprint specification."""

    target_recipe: str = "electronic-circuit"
    target_items_per_sec: float = Field(default=8.0, gt=0.0, le=240.0)  # a module makes only a part of it
    more_products: list[MoreProduct] = Field(default_factory=list, max_length=2)  # besides the target, on the same line
    supply: SupplyChoices = Field(default_factory=SupplyChoices)
    machines: MachinePreferences = Field(default_factory=MachinePreferences)
    module_preset: ModulePreset = ModulePreset.MAX_PROD_SPEED_BEACONS
    speed_recipes: list[str] = Field(default_factory=list)  # speed modules here even where productivity is allowed
    headroom: float = Field(default=1.0, ge=1.0, le=8.0)  # more machines than the plan needs, when Factorio showed that they are fed too slowly
    quality: QualityTier = QualityTier.NORMAL
    beacon_strategy: BeaconStrategy = BeaconStrategy.AUTO
    belt_tier: Literal[
        "transport-belt",
        "fast-transport-belt",
        "express-transport-belt",
        "turbo-transport-belt",
    ] = "turbo-transport-belt"
    inserter_tier: Literal["inserter", "fast-inserter", "bulk-inserter", "stack-inserter"] = "stack-inserter"
    # Inserter and belt research: "auto" goes with the chosen belts and inserters (`catalog.research_of`)
    research: Literal["auto", "early", "green", "blue", "space"] = "auto"
    stacked_inputs: bool = False  # what comes in lies in stacks on its belts, as stack inserters of the factory before leave it
    loose: list[str] = Field(default_factory=list)  # for a part of a factory: what other parts send it, which never lies in stacks
    # For a part of a factory: what it hands to other parts or takes from them in stacks, put on the belt by stack inserters
    stacked: list[str] = Field(default_factory=list)
    pole_type: Literal["auto_substation", "substation", "medium-electric-pole", "small-electric-pole"] = "auto_substation"
    tile_mode: TileMode = TileMode.TILE_X
    allow_long_inserters: bool = True
    allow_direct_insertion: bool = True
    allow_belt_weaving: bool = True  # Interleave 2 underground belt tiers on 1 row (saves 1 tile height & brings beacons closer!)
    allow_logistics: bool = True  # False: before that technology, no underground belts and no splitters
    add_io_signposts: bool = True  # Icon-only Factorio 2.1 display-panel (zero text!)
    add_lamps: bool = False  # Place small-lamps in free powered 1x1 tiles inside the bounding box
    add_roboports: bool = False  # Roboports in one powered network; the factory grows by a strip only when nothing inside is free
    # Heat pipes in the layout, for Aquilo: "auto" = when the product can only be made there
    aquilo_heating: Literal["auto", "yes", "no"] = "auto"
    time_limit_sec: float = Field(default=4.0, ge=0.5, le=300.0)
    cpu_workers: int = Field(default=8, ge=1, le=64)

    @model_validator(mode="after")
    def _unique_recipes(self) -> StudioConfig:
        if not self.more_products:
            return self
        seen = {self.target_recipe}
        for p in self.more_products:
            if p.recipe in seen:
                raise ValueError(f"Recipe '{p.recipe}' is listed more than once.")
            seen.add(p.recipe)
        return self


class PlacedEntity(BaseModel):
    name: str
    x: int
    y: int
    width: int = 1
    height: int = 1
    direction: Direction21 = Direction21.NORTH
    quality: QualityTier = QualityTier.NORMAL
    recipe: str | None = None
    modules: dict[str, int] = Field(default_factory=dict)
    io_type: Literal["input", "output"] | None = None
    role: str = ""
    icon_name: str | None = None
    icon_type: Literal["item", "fluid"] = "item"
    fluid_name: str | None = None
    filters: list[str] = Field(default_factory=list)  # arms that take these things only
    filter_from: str | None = None  # ... and of them only this quality or better; None: normal quality
    filter_but: bool = False  # the arm takes everything but `filters`
    # A splitter as it stands in a blueprint: "input_priority" and "output_priority" ("left" or "right", seen along the
    # way it runs) and "filter": this item alone leaves on the side of the output priority, everything else on the other
    splitter: dict[str, Any] | None = None
    start: dict[str, int] = Field(default_factory=dict)  # what the player puts into this machine by hand before it can start; on a belt: the tests fill a loop here during the run-up
    # A pump that runs only while the tank wired to it (`tank`: tiles from the pump) holds more than `above` of `fluid`
    # Or a red wire from an inserter to other things (`wire`: tiles to each), over which it hears of a chest: it works only
    # while there is less than `below` of everything
    # Or an inserter wired to a heating tower (`tower`: tiles to its corner): it works only while that is colder than `below` degrees
    condition: dict[str, Any] | None = None
    slots: int | None = None  # a chest that is filled up to so many slots only
    requests: dict[str, int] = Field(default_factory=dict)  # a requester chest: so many of each thing it asks the robots for
    hand: int | None = None  # an inserter that carries at most so many at a time
    flow_per_sec: float | None = None  # panels: what has to come in, or be taken away, here

    @property
    def x2(self) -> int:
        return self.x + self.width

    @property
    def y2(self) -> int:
        return self.y + self.height


class BeltLoadInfo(BaseModel):
    item_name: str
    flow_per_sec: float
    belt_capacity: float
    lanes_needed: int
    belts_needed: int
    utilization_pct: float
    overloaded: bool = False


class StageReport(BaseModel):
    stage_index: int
    item_name: str
    recipe_name: str
    machine_name: str
    required_per_sec: float
    actual_per_sec: float
    exact_machines: float
    machine_count: int
    parallel_rows: int = 1
    utilization_pct: float
    effective_productivity: float
    power_mw: float
    beacons_avg: float = 0.0
    max_belt_load_pct: float = 0.0
    inserter_status: str = "OK"
    inserter_out_count: int = 1
    dual_lane_output: bool = False
    stage_width: int = 0
    stage_height: int = 0


class Say(BaseModel):
    """A message as a code with its numbers and names, so the page can say it in the reader's language."""

    code: str
    args: dict[str, Any] = Field(default_factory=dict)


class AuditFinding(BaseModel):
    severity: Literal["critical", "warning", "tip"]
    rule: str
    message: str
    gain: str
    say: Say | None = None  # `message` and `gain` as a code; the English text stays for old saves


class AuditReport(BaseModel):
    passed: list[str] = Field(default_factory=list)
    passed_say: list[Say | None] = Field(default_factory=list)  # one per entry of `passed`
    findings: list[AuditFinding] = Field(default_factory=list)
    score_pct: int = 100


class ScoreTerm(BaseModel):
    key: Literal["area", "aspect", "transport", "power", "belts", "shortfall"]
    value: float  # raw measurement: tiles, ratio, MW or missing share of the target
    tiles: float  # weighted cost in tile-equivalents


class ScoreBreakdown(BaseModel):
    """Why a blueprint ranks where it does. See `bp_studio.scoring`."""

    objective: str
    target_per_sec: float
    counted_per_sec: float
    capped: bool
    rate_exponent: float = 1.0
    terms: list[ScoreTerm]
    total_tiles: float
    score: float
    efficiency: float


Algorithm = Literal["block", "rows", "puzzle"]


class CellInfo(BaseModel):
    """One kind of cell in a puzzle and the engine that laid it out."""

    item_name: str
    copies: int
    machine_count: int
    made_by: Literal["block", "strip"]


class Repeat(BaseModel):
    """A piece that can be placed again and again, side by side."""

    most: int  # as many fit on the belts
    pitch: int  # tiles from one to the next
    shares: dict[str, float] = Field(default_factory=dict)  # part of a belt (for a product: of its lane) that one piece uses


class BlueprintVariant(BaseModel):
    variant_id: str
    path_name: str
    path_tagline: str
    strategy_tag: str
    entities: list[PlacedEntity]
    tile_width: int
    tile_height: int
    occupied_tiles: int
    items_per_sec: float
    real_items_per_sec: float | None = None  # measured in Factorio
    simulated_items_per_sec: float | None = None  # only without a game: what the simulator says (`judge`)
    power_mw: float
    beacons_avg: float
    max_belt_load_pct: float
    redundant_poles_pruned: int = 0
    copies: int = 1  # identical modules, one above the other
    # "aquilo": made to be heated, so the game tests it on the planet itself, where what has no heat freezes
    planet: str = ""
    heat_inputs: list[tuple[int, int]] = Field(default_factory=list)  # heat pipes on the edge where the heat comes in
    heat_mw: float = 0.0  # what keeping it from freezing takes
    joining_share: float = 0.0  # area spent on joining the modules, as a share of their own
    repeat: Repeat | None = None
    products: list[ProductResult] = Field(default_factory=list)  # empty with one product; else all, in the order chosen
    stages: list[StageReport] = Field(default_factory=list)
    cells: list[CellInfo] = Field(default_factory=list)  # only for puzzles
    raw_inputs_per_sec: dict[str, float] = Field(default_factory=dict)
    stacks: dict[str, int] = Field(default_factory=dict)  # what comes in lying in stacks, and how high; the rest lies singly
    byproducts_per_sec: dict[str, float] = Field(default_factory=dict)
    belt_loads: list[BeltLoadInfo] = Field(default_factory=list)
    flow_problems: list[str] = Field(default_factory=list)  # machines that can never run, see `bp_studio.flow`
    audit: AuditReport = Field(default_factory=AuditReport)
    ai_diagnosis: list[str] = Field(default_factory=list)
    ai_diagnosis_say: list[Say | None] = Field(default_factory=list)  # one per entry of `ai_diagnosis`
    score: float = 1e9
    score_breakdown: ScoreBreakdown | None = None

    roboport_strip: int = 0  # tiles the factory grew by for its roboports: they stick out of its shape and do not count as its area

    @property
    def area(self) -> int:
        return self.tile_width * self.tile_height - self.roboport_strip

    @property
    def algorithm(self) -> Algorithm:
        if self.variant_id.startswith("Furnace rows"):
            return "rows"
        layout = self.strategy_tag.split("|")[1]
        # A shape people build in one piece ("bare") is a cell of the puzzle's kind
        return {"vlsi_2d": "block", "cells": "puzzle", "bare": "puzzle"}.get(layout, "rows")  # type: ignore[return-value]

    @property
    def packing_density(self) -> float:
        return self.occupied_tiles / max(1, self.area)
