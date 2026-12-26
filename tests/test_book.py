"""A very big factory as a book of blocks (idea 92): the instructions, and when the mode steps aside."""

from bp_studio.book import LIMIT, block_label, block_text, book_text
from bp_studio.models import StudioConfig
from bp_studio.search_state import ContinuousSimJob, SimRequest
from bp_studio.sessions import SESSION_MANAGER


def _blocks() -> list[dict]:
    green = {
        "number": 1, "item": "electronic-circuit", "variant_id": "a", "copies": 3, "width": 20, "height": 30,
        "per_copy": 10.0, "total": 30.0, "real": 30.6, "last": False,
        "needs": [{"name": "iron-plate", "kind": "item", "tiles": [[0, 4]], "per_copy": 10.0, "from": None}],
        "gives": [{"name": "electronic-circuit", "kind": "item", "tiles": [[19, 12]], "per_copy": 10.0, "to": [2]}],
    }
    red = {
        "number": 2, "item": "advanced-circuit", "variant_id": "b", "copies": 1, "width": 25, "height": 25,
        "per_copy": 2.5, "total": 2.5, "real": None, "last": True,
        "needs": [{"name": "electronic-circuit", "kind": "item", "tiles": [[0, 3]], "per_copy": 5.0, "from": 1},
                  {"name": "petroleum-gas", "kind": "fluid", "tiles": [], "per_copy": 12.5, "from": None}],
        "gives": [{"name": "advanced-circuit", "kind": "item", "tiles": [[24, 9]], "per_copy": 2.5, "to": []}],
    }
    return [green, red]


def test_a_block_says_where_its_inputs_come_from_and_where_its_outputs_go() -> None:
    green, red = _blocks()
    text = block_text(green, 2, "pl")
    assert text.startswith("Blok 1/2: [item=electronic-circuit] ×3, każda 20×30\nPotrzeba 30/s, Factorio 30,6/s")
    assert "[item=iron-plate] 10/s z zewn. (0,4)" in text
    assert "[item=electronic-circuit] 10/s → 2 (19,12)" in text
    text = block_text(red, 2, "en")
    assert "Block 2/2: [item=advanced-circuit] 25×25" in text and "not measured" in text
    assert "[fluid=petroleum-gas] 12.5/s from outside" in text
    assert "[item=electronic-circuit] 5/s from block 1 (0,3)" in text and "2.5/s goal" in text
    assert block_label(green) == "1. [item=electronic-circuit] ×3 20x30"


def test_descriptions_fit_the_limit_of_the_game() -> None:
    green = _blocks()[0]
    many = [{"name": f"item-number-{k}", "kind": "item", "tiles": [[0, k], [0, k + 1]], "per_copy": 1.25, "from": None} for k in range(30)]
    text = block_text({**green, "needs": many}, 2, "pl")
    assert len(text.encode()) <= LIMIT and text.endswith("…")
    few = block_text({**green, "needs": many[:9]}, 2, "pl")
    assert len(few.encode()) <= LIMIT and "(0," not in few  # the tiles go first


def test_the_book_lists_everything_from_outside() -> None:
    cfg = StudioConfig(target_recipe="advanced-circuit", target_items_per_sec=2.5)
    green, red = _blocks()
    text = book_text([{**green, "needs": [{**green["needs"][0], "need": 27.0}]}, red], cfg, "pl")
    assert text.startswith("Fabryka z 2 bloków: [item=advanced-circuit] 2,5/s.")
    assert "[item=iron-plate] 27/s" in text  # what is needed, not what three copies could take
    assert "[fluid=petroleum-gas] 12,5/s" in text
    assert len(text.encode()) <= LIMIT


def test_a_small_factory_is_built_as_one_even_with_blocks_on() -> None:
    cfg = StudioConfig(target_recipe="electronic-circuit", target_items_per_sec=5.0, cpu_workers=2)
    sim = ContinuousSimJob("sim_book_small", SimRequest(config=cfg, book=True, auto_verify_oracle=False))
    assert SESSION_MANAGER._run_book(sim, cfg) is False
    assert sim.book is None and "too small or too simple for blocks" in sim.event_log[-1]


def _layout(recipe: str, rate: float):  # type: ignore[no-untyped-def]
    import time

    cfg = StudioConfig(target_recipe=recipe, target_items_per_sec=rate, cpu_workers=2)
    sid = SESSION_MANAGER.start_simulation(SimRequest(config=cfg, max_time_sec=10, save_result=False, warm_start=False, seed=3, auto_verify_oracle=False))
    while SESSION_MANAGER.get_sim(sid).status in ("running", "verifying"):
        time.sleep(0.5)
    return cfg, SESSION_MANAGER.get_sim(sid).variants[0]


def test_a_test_copy_feeds_every_input_and_empties_every_output() -> None:
    import warnings

    from draftsman.blueprintable import get_blueprintable_from_string

    from bp_studio.book import test_copy
    from bp_studio.oracle import _detect_io_ports

    cfg, v = _layout("iron-gear-wheel", 2.0)
    into, out = _detect_io_ports(v, cfg)
    with warnings.catch_warnings():
        warnings.simplefilter("error")  # draftsman warns when two things stand on one tile
        bp = get_blueprintable_from_string(test_copy(v, cfg))
    names = [e.name for e in bp.entities]
    assert out and sum(bool(getattr(e, "remove_unfiltered_items", False)) for e in bp.entities if e.name == "infinity-chest") == len(out)
    assert names.count("infinity-chest") == len(into) + len(out) and names.count("turbo-loader") == len(into) + len(out)
    assert len(bp.entities) == len(v.entities) + 2 * (len(into) + len(out)) and bp.label.endswith("(test)")


def test_a_book_is_saved_and_opened_whole(tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from types import SimpleNamespace

    from bp_studio import saves
    from bp_studio.book import bundle

    monkeypatch.setenv("BP_STUDIO_SAVES", str(tmp_path))
    cg, gear = _layout("iron-gear-wheel", 2.0)
    cc, cable = _layout("copper-cable", 6.0)
    green, red = _blocks()
    blocks = [{**green, "variant_id": cable.variant_id}, {**red, "variant_id": gear.variant_id}]
    sim = SimpleNamespace(req=SimRequest(config=cg, book=True), book=blocks, variants=[cable, gear], block_cfgs={cable.variant_id: cc, gear.variant_id: cg})
    kept = saves.save(cable, sim.req.model_dump(mode="json"), ["log"], book=bundle(sim))
    assert not kept["existed"] and kept["book"][1]["number"] == 2 and "book_layouts" not in kept
    assert saves.save(cable, sim.req.model_dump(mode="json"), [], book=bundle(sim))["existed"]  # the same book is not kept twice
    facts, first, _ = saves.load(kept["id"])
    assert first.variant_id == cable.variant_id and [b["layout"]["variant_id"] for b in facts["book_layouts"]] == [cable.variant_id, gear.variant_id]
    assert facts["book_layouts"][1]["config"]["target_recipe"] == "iron-gear-wheel"
