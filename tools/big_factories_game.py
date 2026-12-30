"""The layouts kept by `tools/big_factories.py`, measured in Factorio: plan, simulator, game.

    python watch/turn.py "Name" -- python tools/big_factories_game.py out/one.json [more.json]
"""
from __future__ import annotations

import json
from pathlib import Path
import sys


def main() -> None:
    from bp_studio.models import BlueprintVariant, StudioConfig
    from bp_studio.oracle import ticks_for_rate, verify_variants_in_factorio
    from bp_studio.search_state import LONG_WARMUP_TICKS, PROOF_TICKS

    for f in sys.argv[1:]:
        kept = json.loads(Path(f).read_text(encoding="utf-8"))
        cfg, v = StudioConfig(**kept["config"]), BlueprintVariant(**kept["variant"])
        rep = verify_variants_in_factorio([v], cfg, measure_ticks=max(PROOF_TICKS, ticks_for_rate(cfg.target_items_per_sec)), warmup=LONG_WARMUP_TICKS, timeout_sec=600.0)
        real = rep["results"][0]["real_items_per_sec"] if rep["results"] else rep.get("error")
        print(f"{Path(f).stem}: {v.tile_width}x{v.tile_height}={v.area}, plan {cfg.target_items_per_sec}/s, simulator {v.simulated_items_per_sec}, Factorio {real}", flush=True)


if __name__ == "__main__":
    main()
