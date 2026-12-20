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
    assert flows([cable, circuit], cfg)
