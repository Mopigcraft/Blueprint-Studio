"""Made at most against taken at most: a layout must not have far more users of a thing than its makers can feed."""

from bp_studio.balance import flows, summary
from bp_studio.models import PlacedEntity, StudioConfig

CFG = StudioConfig(target_recipe="electronic-circuit", target_items_per_sec=6.0, module_preset="none", beacon_strategy="none")


def machines(cables: int, circuits: int) -> list[PlacedEntity]:
    out = []
    for k in range(cables):
        out.append(PlacedEntity(name="assembling-machine-2", x=3 * k, y=0, width=3, height=3, recipe="copper-cable", role="primary"))
    for k in range(circuits):
        out.append(PlacedEntity(name="assembling-machine-2", x=3 * k, y=4, width=3, height=3, recipe="electronic-circuit", role="primary"))
    return out


def test_three_cable_makers_feed_two_circuit_makers() -> None:
    (cable,) = flows(machines(3, 2), CFG)
    assert cable.item == "copper-cable" and abs(cable.made - cable.taken) < 1e-6 and not cable.users_too_many


def test_one_cable_maker_for_five_circuit_makers_is_flagged() -> None:
    # 3 cables a second made, 22.5 a second wanted: the circuit makers would wait most of the time
    (cable,) = flows(machines(1, 5), CFG)
    assert cable.users_too_many and cable.taken > 7 * cable.made
    assert "too many users" in summary(machines(1, 5), CFG)


def test_a_cell_may_need_more_than_a_user_can_ask_for():
    """Turbo undergrounds at 3/s need 327/s of molten iron: reading that cell's settings back failed the search (4.14.1)."""
    from bp_studio.balance import flows
    from bp_studio.models import PlacedEntity, StudioConfig

    cfg = StudioConfig(target_recipe="copper-cable", target_items_per_sec=6.0).model_copy(update={"target_items_per_sec": 327.1})
    cable = PlacedEntity(name="assembling-machine-2", x=0, y=0, width=3, height=3, role="primary", recipe="copper-cable")
    circuit = PlacedEntity(name="assembling-machine-2", x=4, y=0, width=3, height=3, role="primary", recipe="electronic-circuit")
    (flow,) = flows([cable, circuit], cfg)
    assert flow == flows([cable, circuit], cfg.model_copy(update={"target_items_per_sec": 6.0}))[0] and 0 < flow.made < flow.taken


def test_only_the_product_counts_as_made_not_what_goes_round() -> None:
    """Kovarex gives 41 uranium-235 a craft and takes 40 back: it was counted as 36 times faster than it is."""
    cfg = StudioConfig(target_recipe="uranium-fuel-cell", target_items_per_sec=1.0, beacon_strategy="none")
    (uranium,) = flows([PlacedEntity(name="centrifuge", x=0, y=0, width=3, height=3, role="primary", recipe="kovarex-enrichment-process"),
                        PlacedEntity(name="assembling-machine-3", x=4, y=0, width=3, height=3, role="primary", recipe="uranium-fuel-cell")], cfg)
    assert uranium.made < 0.02 and uranium.users_too_many


def test_beacons_count_for_a_machine_that_alone_makes_thousands() -> None:
    from bp_studio.beacons import _output, machine_config
    from bp_studio.models import QualityTier

    config = machine_config(StudioConfig(target_recipe="molten-iron-from-lava", quality=QualityTier.LEGENDARY))
    none, one, four = (_output("molten-iron", "molten-iron-from-lava", config, n) for n in (0, 1, 4))
    assert none < one < four  # four beacons counted as none


def test_a_quality_factory_counts_its_first_steps_as_planned() -> None:
    from bp_studio.beacons import machine_config, stage_output
    from bp_studio.models import ModulePreset
    from bp_studio.planner import solve_production_dag

    cfg = StudioConfig(target_recipe="electronic-circuit", target_items_per_sec=10.0, module_preset=ModulePreset.QUALITY_GRIND)
    cable, circuit = solve_production_dag(cfg).stages
    config = machine_config(cfg)
    for s in (cable, circuit):  # the cable was counted with the slow quality modules of the last step
        assert abs(stage_output(s, config, int(s.beacons_per_machine_est)) - s.output_per_sec_each) < 1e-6
