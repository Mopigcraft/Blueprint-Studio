"""Factorio 2.1 + Space Age Upgrade Planner generator (pure data-driven, no mods).

Exact Factorio 2.1 format established from:
1. Installed Factorio 2.1.28 `doc-html/prototype-api.json` (`UpgradeItemPrototype`, `EntityPrototype.fast_replaceable_group`,
   `EntityPrototype.next_upgrade`) and `doc-html/runtime-api.json` (`UpgradeMapperSource`, `UpgradeMapperDestination`,
   `LuaItemCommon.get_mapper`/`set_mapper`/`mapper_count`, `LuaSurface.upgrade_area`).
2. `factorio-draftsman 4.0.1` (`draftsman/classes/upgrade_planner.py`, `draftsman/data/*.py`).
3. Official Factorio Wiki (`https://wiki.factorio.com/Upgrade_planner`).
4. Direct verification in Factorio 2.1.28 (`LuaItemStack.import_stack`/`export_stack` and `LuaSurface.upgrade_area`):
   - Top-level JSON: `{"upgrade_planner": {"item": "upgrade-planner", "version": ..., "label": ...,
     "settings": {"description": ..., "icons": [...], "mappers": [...]}}}`.
   - Envelope: `"0" + base64(zlib.compress(json_utf8, 9))`.
   - `settings.mappers[*].index` is 0-based (`0..999`); game limit is 1000 mappers (`MAX_MAPPERS = 1000`).
   - CRITICAL 2.1 rule verified in-game: whenever `from` specifies `"quality"`, it MUST also specify `"comparator"`
     (e.g. `"="`, `"<"`, `"<="`, `">"`, `">="`, `"!="`), otherwise `import_stack` rejects the entire string.
   - `to.quality` defaults to `"normal"` when omitted; omitting both `from.quality` and `to.quality` matches any quality
     and downgrades higher-quality entities to Normal (to preserve quality, map each quality tier to itself or restrict
     `from.quality = "normal", comparator = "="`).
   - `settings.icons` uses 1-based `index` (`1..4`) with `{"index": i, "signal": {"name": "..."}}`.
"""

from __future__ import annotations

import base64
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
import json
import zlib
from typing import Any

from draftsman.data import entities as d_entities
from draftsman.data import items as d_items
from draftsman.data import modules as d_modules
from draftsman.data import qualities as d_qualities
from draftsman.data import recipes as d_recipes

# Factorio 2.1.0.0 encoded version: (major << 48) | (minor << 32) | (patch << 16) | dev
FACTORIO_21_VERSION = (2 << 48) | (1 << 32)
MAX_MAPPERS = 1000
MAX_ICONS = 4
COMPARATORS: tuple[str, ...] = ("=", "<", "<=", ">", ">=", "!=")
KEEP_QUALITY = "keep"

# Entities that cannot be upgraded in place (RollingStock + off-grid vehicles per UpgradeItemPrototype)
_UNUPGRADABLE_TYPES = frozenset({
    "locomotive",
    "cargo-wagon",
    "fluid-wagon",
    "artillery-wagon",
    "car",
    "spider-vehicle",
})

# Pairs of entity types forbidden from upgrading to each other despite sharing fast_replaceable_group + collision_box
# (explicit rule in Factorio 2.1 `doc-html/prototype-api.json` -> UpgradeItemPrototype)
_FORBIDDEN_TYPE_PAIRS = frozenset({
    ("transport-belt", "underground-belt"),
    ("underground-belt", "transport-belt"),
})

# Surface property constraints from Space Age `recipes.raw` -> planet name
_PRESSURE_PLANET = {4000: "vulcanus", 2000: "gleba"}
# Planet-exclusive raw materials (for items whose recipe has no surface_conditions, e.g. stack-inserter uses jelly/carbon-fiber)
_PLANET_INGREDIENTS: dict[str, str] = {
    "tungsten-plate": "vulcanus",
    "tungsten-carbide": "vulcanus",
    "tungsten-ore": "vulcanus",
    "calcite": "vulcanus",
    "molten-iron": "vulcanus",
    "molten-copper": "vulcanus",
    "holmium-plate": "fulgora",
    "holmium-solution": "fulgora",
    "superconductor": "fulgora",
    "supercapacitor": "fulgora",
    "electrolyte": "fulgora",
    "scrap": "fulgora",
    "jelly": "gleba",
    "yumako-mash": "gleba",
    "carbon-fiber": "gleba",
    "bioflux": "gleba",
    "pentapod-egg": "gleba",
    "spoilage": "gleba",
    "lithium-plate": "aquilo",
    "lithium": "aquilo",
    "fluoroketone-cold": "aquilo",
    "quantum-processor": "aquilo",
}


@dataclass(frozen=True)
class UpgradeItemInfo:
    name: str
    kind: str  # "entity" or "item" (module)
    family: str
    planet: str | None  # "vulcanus" | "gleba" | "fulgora" | "aquilo" | None
    next_upgrade: str | None
    order: str


def _norm_collision_mask(ent: dict[str, Any]) -> tuple[str, ...]:
    cm = ent.get("collision_mask")
    if isinstance(cm, dict) and "layers" in cm:
        layers = cm["layers"]
        if isinstance(layers, dict):
            return tuple(sorted(k for k, v in layers.items() if v))
        if isinstance(layers, (list, tuple, set)):
            return tuple(sorted(str(x) for x in layers))
    if isinstance(cm, (list, tuple, set)):
        return tuple(sorted(str(x) for x in cm))
    return ()


def _norm_collision_box(ent: dict[str, Any]) -> tuple[tuple[float, float], tuple[float, float]] | None:
    cb = ent.get("collision_box")
    if not cb or len(cb) != 2:
        return None
    return (
        (round(float(cb[0][0]), 4), round(float(cb[0][1]), 4)),
        (round(float(cb[1][0]), 4), round(float(cb[1][1]), 4)),
    )


def _detect_planet(name: str) -> str | None:
    """Derive Space Age planet label from recipe `surface_conditions` or planet-exclusive ingredients."""
    rec = d_recipes.raw.get(name)
    if not rec:
        return None
    for cond in rec.get("surface_conditions") or ():
        prop = cond.get("property")
        lo, hi = cond.get("min"), cond.get("max")
        if prop == "pressure":
            if lo == hi and lo in _PRESSURE_PLANET:
                return _PRESSURE_PLANET[int(lo)]
            if hi is not None and hi <= 600:
                return "aquilo"
        elif prop == "magnetic-field" and lo is not None and lo >= 99:
            return "fulgora"
    found: set[str] = set()
    for ing in rec.get("ingredients") or ():
        ing_name = ing.get("name") if isinstance(ing, dict) else None
        if ing_name in _PLANET_INGREDIENTS:
            found.add(_PLANET_INGREDIENTS[ing_name])
    if len(found) == 1:
        return next(iter(found))
    # Priority if multiple (e.g. cryogenic-plant uses superconductor + lithium-plate -> aquilo)
    for p in ("aquilo", "gleba", "fulgora", "vulcanus"):
        if p in found:
            return p
    return None


@lru_cache(maxsize=1)
def _build_catalog() -> dict[str, Any]:
    """Derive every eligible entity, module, quality tier, and valid upgrade graph from Factorio 2.1 data.raw."""
    # 1. Qualities from `qualities.raw` (excluding hidden like `quality-unknown`), sorted by level
    qualities: list[str] = [
        name
        for name, q in sorted(
            d_qualities.raw.items(),
            key=lambda kv: (int(kv[1].get("level", 0)), kv[0]),
        )
        if not q.get("hidden")
    ]

    # 2. Placeable items map: entity_name -> non-hidden regular item prototype
    place_item: dict[str, dict[str, Any]] = {}
    for iname, item in d_items.raw.items():
        pr = item.get("place_result")
        if not pr or item.get("hidden") or "hidden" in (item.get("flags") or ()):
            continue
        if item.get("type", "item") != "item":
            continue
        # Prefer item with same name as entity if several items place it
        if pr not in place_item or iname == pr:
            place_item[pr] = item

    # 3. Eligible entities per `UpgradeItemPrototype` rules in doc-html/prototype-api.json
    eligible_entities: dict[str, dict[str, Any]] = {}
    for name, ent in d_entities.raw.items():
        if ent.get("hidden") or "hidden" in (ent.get("flags") or ()):
            continue
        if "not-upgradable" in (ent.get("flags") or ()):
            continue
        if ent.get("type") in _UNUPGRADABLE_TYPES:
            continue
        minable = ent.get("minable")
        if not minable:
            continue
        if name not in place_item:
            continue
        # Mining results must not contain hidden item products
        if "results" in minable:
            mined = [r["name"] for r in minable["results"] if isinstance(r, dict) and r.get("type", "item") == "item"]
        elif minable.get("result"):
            mined = [minable["result"]]
        else:
            mined = []
        if any(
            d_items.raw.get(m, {}).get("hidden") or "hidden" in (d_items.raw.get(m, {}).get("flags") or ())
            for m in mined
        ):
            continue
        eligible_entities[name] = ent

    # 4. Partition eligible entities into exact compatibility buckets:
    #    same non-None fast_replaceable_group + same collision_box + same collision_mask,
    #    and split transport-belt vs underground-belt per UpgradeItemPrototype.
    buckets: dict[tuple[Any, ...], list[str]] = defaultdict(list)
    for name, ent in eligible_entities.items():
        frg = ent.get("fast_replaceable_group")
        if not frg:
            continue
        etype = ent.get("type", "")
        belt_split = etype if etype in ("transport-belt", "underground-belt") else ""
        key = (frg, _norm_collision_box(ent), _norm_collision_mask(ent), belt_split)
        buckets[key].append(name)

    _SUBGROUP_RANK = {
        "belt": "01",
        "inserter": "02",
        "storage": "03",
        "logistic-network": "04",
        "production-machine": "05",
        "smelting-machine": "06",
        "module": "07",
        "extraction-machine": "08",
        "energy": "09",
        "energy-pipe-distribution": "10",
        "agriculture": "11",
        "space-platform": "12",
        "space-interactors": "13",
        "train-transport": "14",
        "turret": "15",
        "defensive-structure": "16",
        "circuit-network": "17",
    }

    def _item_order(name: str) -> str:
        it = place_item.get(name) or d_items.raw.get(name) or {}
        sub = str(it.get("subgroup", "zzz"))
        return f"{_SUBGROUP_RANK.get(sub, '99')}|{sub}|{it.get('order', name)}|{name}"

    def _sort_tier_chain(names: list[str]) -> list[str]:
        """Order a family along `next_upgrade` chains first, then by Factorio's item order."""
        by_order = sorted(names, key=_item_order)
        name_set = set(names)
        incoming = {eligible_entities[n].get("next_upgrade") for n in names}
        heads = [n for n in by_order if n not in incoming]
        ordered: list[str] = []
        seen: set[str] = set()
        for h in heads + by_order:
            cur = h
            while cur and cur in name_set and cur not in seen:
                ordered.append(cur)
                seen.add(cur)
                cur = eligible_entities[cur].get("next_upgrade")
        return ordered

    # Assign human-friendly family IDs to multi-entity upgrade buckets (derived from data!)
    _FAMILY_BY_FRG = {
        ("transport-belt", "transport-belt"): "belts",
        ("transport-belt", "underground-belt"): "undergrounds",
        ("transport-belt", ""): "splitters",
        ("inserter", ""): "inserters",
        ("assembling-machine", ""): "machines",
        ("furnace", ""): "furnaces",
        ("container", ""): "chests",
        ("electric-pole", ""): "poles",
        ("steam-engine", ""): "power",
        ("rail-signal", ""): "rails",
    }
    _FAMILY_ORDER = [
        "belts",
        "undergrounds",
        "splitters",
        "inserters",
        "machines",
        "furnaces",
        "chests",
        "poles",
        "power",
        "rails",
        "modules",
        "quality_only",
    ]

    entity_targets: dict[str, list[str]] = {}
    family_members: dict[str, list[str]] = defaultdict(list)
    assigned_multi: set[str] = set()

    for key, members in buckets.items():
        if len(members) < 2:
            continue
        frg, _cb, _cm, belt_split = key
        ordered = _sort_tier_chain(members)
        fam = _FAMILY_BY_FRG.get((frg, belt_split), f"group_{frg}")
        family_members[fam].extend(ordered)
        assigned_multi.update(ordered)
        for m in ordered:
            # Valid targets for m: every member in its compatibility bucket (including itself for quality changes)
            entity_targets[m] = list(ordered)

    # Singleton eligible entities: can only upgrade to themselves with a different quality
    singletons = sorted(
        (n for n in eligible_entities if n not in assigned_multi),
        key=_item_order,
    )
    for n in singletons:
        entity_targets[n] = [n]
        family_members["quality_only"].append(n)

    # 5. Modules from `modules.raw` (type="item", any module -> any module)
    mod_names = [
        name
        for name, m in sorted(
            d_modules.raw.items(),
            key=lambda kv: (str(kv[1].get("order", kv[0])), kv[0]),
        )
        if not m.get("hidden")
    ]
    family_members["modules"] = list(mod_names)
    module_targets: dict[str, list[str]] = {m: list(mod_names) for m in mod_names}

    # Build item metadata map
    entries: dict[str, UpgradeItemInfo] = {}
    for fam, members in family_members.items():
        for name in members:
            if fam == "modules":
                m = d_modules.raw[name]
                entries[name] = UpgradeItemInfo(
                    name=name,
                    kind="item",
                    family="modules",
                    planet=_detect_planet(name),
                    next_upgrade=None,
                    order=str(m.get("order", name)),
                )
            else:
                ent = eligible_entities[name]
                entries[name] = UpgradeItemInfo(
                    name=name,
                    kind="entity",
                    family=fam,
                    planet=_detect_planet(name),
                    next_upgrade=ent.get("next_upgrade"),
                    order=_item_order(name),
                )

    ordered_families = [f for f in _FAMILY_ORDER if family_members.get(f)] + [
        f for f in sorted(family_members) if f not in _FAMILY_ORDER and family_members[f]
    ]

    families_list = [
        {
            "id": fam,
            "kind": "item" if fam == "modules" else "entity",
            "quality_only": fam == "quality_only",
            "items": [
                {
                    "name": n,
                    "kind": entries[n].kind,
                    "planet": entries[n].planet,
                    "next_upgrade": entries[n].next_upgrade,
                    "targets": module_targets[n] if fam == "modules" else entity_targets[n],
                }
                for n in family_members[fam]
            ],
        }
        for fam in ordered_families
    ]

    return {
        "qualities": qualities,
        "comparators": list(COMPARATORS),
        "max_mappers": MAX_MAPPERS,
        "families": families_list,
        "entries": entries,
        "entity_targets": entity_targets,
        "module_targets": module_targets,
    }


def qualities() -> list[str]:
    return list(_build_catalog()["qualities"])


def valid_targets(name: str) -> list[str]:
    """Return all valid upgrade target names for `name` (including `name` itself for quality changes)."""
    cat = _build_catalog()
    if name in cat["entity_targets"]:
        return list(cat["entity_targets"][name])
    if name in cat["module_targets"]:
        return list(cat["module_targets"][name])
    return []


def item_kind(name: str) -> str | None:
    """Return `'entity'` or `'item'` (module) for an eligible name, or None if not upgradable."""
    info = _build_catalog()["entries"].get(name)
    return info.kind if info else None


def is_valid_pair(from_name: str, to_name: str) -> bool:
    """True if Factorio 2.1 allows upgrading `from_name` to `to_name` (either tier swap or quality change)."""
    cat = _build_catalog()
    if from_name in cat["entity_targets"]:
        if to_name not in cat["entity_targets"][from_name]:
            return False
        if from_name != to_name:
            t_from = d_entities.raw[from_name].get("type", "")
            t_to = d_entities.raw[to_name].get("type", "")
            if (t_from, t_to) in _FORBIDDEN_TYPE_PAIRS:
                return False
        return True
    if from_name in cat["module_targets"]:
        return to_name in cat["module_targets"][from_name]
    return False


def _validate_quality(q: str | None, *, allow_keep: bool = False) -> str | None:
    if q is None or q == "" or q == "any":
        return None
    if allow_keep and q == KEEP_QUALITY:
        return KEEP_QUALITY
    qs = _build_catalog()["qualities"]
    if q not in qs:
        raise ValueError(f"Unknown quality: {q!r}")
    return q


def _validate_comparator(c: str | None) -> str:
    if not c:
        return "="
    if c not in COMPARATORS:
        raise ValueError(f"Unknown quality comparator: {c!r}")
    return c


def _expand_rule(raw: dict[str, Any]) -> list[dict[str, Any]]:
    """Validate one mapping rule and expand `to_quality='keep'` into per-quality mappers if requested."""
    from_name = str(raw.get("from_name") or raw.get("from") or "").strip()
    to_name = str(raw.get("to_name") or raw.get("to") or "").strip()
    if not from_name or not to_name:
        raise ValueError("Each upgrade rule must specify both 'from' and 'to'.")
    kind = item_kind(from_name)
    if kind is None:
        raise ValueError(f"'{from_name}' cannot be upgraded in Factorio.")
    to_kind = item_kind(to_name)
    if to_kind is None:
        raise ValueError(f"'{to_name}' is not a valid upgrade target in Factorio.")
    if kind != to_kind:
        raise ValueError(f"Cannot upgrade '{from_name}' ({kind}) to '{to_name}' ({to_kind}).")
    if not is_valid_pair(from_name, to_name):
        raise ValueError(f"Factorio does not allow upgrading '{from_name}' to '{to_name}'.")

    fq = _validate_quality(raw.get("from_quality"))
    tq = _validate_quality(raw.get("to_quality"), allow_keep=True)
    comp = _validate_comparator(raw.get("from_comparator") or raw.get("comparator"))

    # "keep" preserves every entity's own quality while changing its tier (avoids Factorio's silent downgrade to Normal)
    if tq == KEEP_QUALITY:
        if from_name == to_name:
            raise ValueError(f"Keeping quality while mapping '{from_name}' to itself has no effect.")
        if fq is not None:
            # Specific source quality -> same quality on target
            return [_make_mapper_dict(kind, from_name, to_name, fq, comp, fq)]
        return [
            _make_mapper_dict(kind, from_name, to_name, q, "=", q)
            for q in _build_catalog()["qualities"]
        ]

    # Reject pure no-ops: identical entity/item and identical effective quality
    if from_name == to_name:
        eff_to = tq or "normal"
        if fq is None and eff_to == "normal":
            # Any -> Normal on same entity IS meaningful (downgrades higher qualities to normal)!
            pass
        elif fq == eff_to and comp == "=":
            raise ValueError(f"Mapping '{from_name}' ({eff_to}) to itself has no effect.")

    return [_make_mapper_dict(kind, from_name, to_name, fq, comp, tq)]


def _make_mapper_dict(
    kind: str,
    from_name: str,
    to_name: str,
    from_quality: str | None,
    from_comparator: str,
    to_quality: str | None,
) -> dict[str, Any]:
    src: dict[str, Any] = {"type": kind, "name": from_name}
    if from_quality is not None:
        # Factorio 2.1.28 requires `comparator` whenever `quality` is present on `from`!
        src["quality"] = from_quality
        src["comparator"] = from_comparator
    dst: dict[str, Any] = {"type": kind, "name": to_name}
    if to_quality is not None and to_quality != "normal":
        dst["quality"] = to_quality
    return {"from": src, "to": dst}


def auto_icons(mappers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Pick up to 4 distinct destination icons from the mappers (1-based index, Factorio 2.1 format)."""
    seen: list[str] = []
    for m in mappers:
        name = m["to"]["name"]
        if name not in seen:
            seen.append(name)
        if len(seen) >= MAX_ICONS:
            break
    return [{"index": i + 1, "signal": {"name": name}} for i, name in enumerate(seen)]


def encode_blueprint_dict(obj: dict[str, Any]) -> str:
    raw = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return "0" + base64.b64encode(zlib.compress(raw, 9)).decode("ascii")


def decode_upgrade_planner(bp_string: str) -> dict[str, Any]:
    """Decode a Factorio blueprint string and return its `upgrade_planner` object."""
    s = bp_string.strip()
    if not s.startswith("0"):
        raise ValueError("Not a Factorio blueprint string (must start with '0').")
    try:
        data = json.loads(zlib.decompress(base64.b64decode(s[1:])).decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"Could not decode blueprint string: {exc}") from exc
    if not isinstance(data, dict) or "upgrade_planner" not in data:
        raise ValueError("Blueprint string does not contain an upgrade_planner.")
    return data["upgrade_planner"]


def build_upgrade_planner(
    rules: list[dict[str, Any]],
    *,
    label: str = "",
    description: str = "",
    icons: list[str] | None = None,
) -> dict[str, Any]:
    """Validate rules and build a Factorio 2.1 upgrade planner string + metadata."""
    if not rules:
        raise ValueError("Add at least one upgrade rule.")

    expanded: list[dict[str, Any]] = []
    seen_keys: set[tuple[Any, ...]] = set()
    for r in rules:
        for m in _expand_rule(r):
            src, dst = m["from"], m["to"]
            dedup = (
                src["type"],
                src["name"],
                src.get("quality"),
                src.get("comparator"),
                dst["name"],
                dst.get("quality"),
            )
            if dedup in seen_keys:
                continue
            seen_keys.add(dedup)
            expanded.append(m)

    if not expanded:
        raise ValueError("Add at least one upgrade rule.")
    if len(expanded) > MAX_MAPPERS:
        raise ValueError(f"Too many rules: {len(expanded)} exceeds Factorio's limit of {MAX_MAPPERS}.")

    mappers_json = [{"index": i, "from": m["from"], "to": m["to"]} for i, m in enumerate(expanded)]

    icon_objs: list[dict[str, Any]]
    if icons is not None:
        valid_icons = [n for n in icons[:MAX_ICONS] if n and (n in d_items.raw or n in d_entities.raw or n in d_modules.raw)]
        icon_objs = [{"index": i + 1, "signal": {"name": n}} for i, n in enumerate(valid_icons)]
    else:
        icon_objs = auto_icons(expanded)

    settings: dict[str, Any] = {"mappers": mappers_json}
    clean_desc = str(description or "").strip()
    if clean_desc:
        settings["description"] = clean_desc
    if icon_objs:
        settings["icons"] = icon_objs

    planner_obj: dict[str, Any] = {
        "item": "upgrade-planner",
        "version": FACTORIO_21_VERSION,
        "settings": settings,
    }
    clean_label = str(label or "").strip()
    if clean_label:
        planner_obj["label"] = clean_label

    bp_string = encode_blueprint_dict({"upgrade_planner": planner_obj})
    return {
        "ok": True,
        "blueprint": bp_string,
        "mapper_count": len(mappers_json),
        "max_mappers": MAX_MAPPERS,
        "label": clean_label,
        "description": clean_desc,
        "icons": [ic["signal"]["name"] for ic in icon_objs],
        "mappers": mappers_json,
    }


def _belt_rules(src_prefix: str, dst_prefix: str) -> list[dict[str, Any]]:
    """Rules for belt + underground + splitter for a tier pair (e.g. '' -> 'express-')."""
    return [
        {"from_name": f"{src_prefix}transport-belt", "to_name": f"{dst_prefix}transport-belt", "to_quality": KEEP_QUALITY},
        {"from_name": f"{src_prefix}underground-belt", "to_name": f"{dst_prefix}underground-belt", "to_quality": KEEP_QUALITY},
        {"from_name": f"{src_prefix}splitter", "to_name": f"{dst_prefix}splitter", "to_quality": KEEP_QUALITY},
    ]


def _quality_step_rules() -> list[dict[str, Any]]:
    """One quality step up (Normal->Uncommon, ..., Epic->Legendary) for key machines, beacons, and tier-3 modules."""
    qs = _build_catalog()["qualities"]
    targets = [
        "assembling-machine-3",
        "electric-furnace",
        "chemical-plant",
        "foundry",
        "electromagnetic-plant",
        "biochamber",
        "cryogenic-plant",
        "beacon",
        "speed-module-3",
        "productivity-module-3",
        "efficiency-module-3",
        "quality-module-3",
    ]
    cat = _build_catalog()["entries"]
    rules: list[dict[str, Any]] = []
    for name in targets:
        if name not in cat:
            continue
        for a, b in zip(qs, qs[1:]):
            rules.append({"from_name": name, "to_name": name, "from_quality": a, "from_comparator": "=", "to_quality": b})
    return rules


def presets() -> list[dict[str, Any]]:
    """Ready-to-use upgrade planner presets (all rules validated against Factorio 2.1 data)."""
    module_kinds = ("speed", "productivity", "efficiency", "quality")
    mod_to_3 = [
        {"from_name": f"{k}-module{suf}", "to_name": f"{k}-module-3", "to_quality": KEEP_QUALITY}
        for k in module_kinds
        for suf in ("", "-2")
    ]
    all_belts_turbo = [
        *_belt_rules("", "turbo-"),
        *_belt_rules("fast-", "turbo-"),
        *_belt_rules("express-", "turbo-"),
    ]
    all_inserters_stack = [
        {"from_name": src, "to_name": "stack-inserter", "to_quality": KEEP_QUALITY}
        for src in ("burner-inserter", "inserter", "fast-inserter", "bulk-inserter")
    ]
    machines_best = [
        {"from_name": "assembling-machine-1", "to_name": "assembling-machine-3", "to_quality": KEEP_QUALITY},
        {"from_name": "assembling-machine-2", "to_name": "assembling-machine-3", "to_quality": KEEP_QUALITY},
        {"from_name": "stone-furnace", "to_name": "steel-furnace", "to_quality": KEEP_QUALITY},
    ]
    return [
        {
            "id": "yellow_red",
            "icon": "fast-transport-belt",
            "planet": None,
            "rules": _belt_rules("", "fast-"),
        },
        {
            "id": "yellow_blue",
            "icon": "express-transport-belt",
            "planet": None,
            "rules": _belt_rules("", "express-"),
        },
        {
            "id": "red_blue",
            "icon": "express-transport-belt",
            "planet": None,
            "rules": _belt_rules("fast-", "express-"),
        },
        {
            "id": "blue_turbo",
            "icon": "turbo-transport-belt",
            "planet": "vulcanus",
            "rules": _belt_rules("express-", "turbo-"),
        },
        {
            "id": "all_belts_turbo",
            "icon": "turbo-transport-belt",
            "planet": "vulcanus",
            "rules": all_belts_turbo,
        },
        {
            "id": "inserters",
            "icon": "bulk-inserter",
            "planet": None,
            "rules": [
                {"from_name": "burner-inserter", "to_name": "fast-inserter", "to_quality": KEEP_QUALITY},
                {"from_name": "inserter", "to_name": "fast-inserter", "to_quality": KEEP_QUALITY},
                {"from_name": "fast-inserter", "to_name": "bulk-inserter", "to_quality": KEEP_QUALITY},
            ],
        },
        {
            "id": "machines",
            "icon": "assembling-machine-3",
            "planet": None,
            "rules": machines_best,
        },
        {
            "id": "modules",
            "icon": "speed-module-3",
            "planet": None,
            "rules": mod_to_3,
        },
        {
            "id": "everything_best",
            "icon": "upgrade-planner",
            "planet": None,
            "rules": [
                *all_belts_turbo,
                *all_inserters_stack,
                *machines_best,
                {"from_name": "small-electric-pole", "to_name": "medium-electric-pole", "to_quality": KEEP_QUALITY},
                *mod_to_3,
            ],
        },
        {
            "id": "quality_up",
            "icon": "quality-module-3",
            "planet": None,
            "rules": _quality_step_rules(),
        },
    ]


def options() -> dict[str, Any]:
    """Full data payload for `/api/upgrades/options`."""
    cat = _build_catalog()
    return {
        "max_mappers": cat["max_mappers"],
        "qualities": cat["qualities"],
        "comparators": cat["comparators"],
        "families": cat["families"],
        "presets": presets(),
    }
