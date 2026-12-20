"""Every recipe goes to a building that can make it in the game (1.0.2).

The Space Age buildings make only the recipes of their own crafting category (data/space-age/prototypes/entity/entities.lua).
The cryogenic plant was listed with "chemistry" as well: on Vulcanus with cryogenic plants the cracking stood still
("no recipe" in Factorio) and red circuits came out at 0/s.
"""

import pytest

from bp_studio.catalog import MACHINES, RECIPES, select_machine
from bp_studio.models import MachinePreferences

GAME = {"electromagnetic-plant": {"electromagnetics"}, "foundry": {"metallurgy"}, "biochamber": {"organic"}, "cryogenic-plant": {"cryogenics"}}


@pytest.mark.parametrize("machine", sorted(GAME))
def test_a_space_age_building_takes_only_recipes_of_its_category(machine: str) -> None:
    ours = set(MACHINES[machine].categories)
    wrong = sorted(r.name for r in RECIPES.values() if set(r.categories) & ours and not set(r.categories) & GAME[machine])
    assert not wrong, wrong


def test_cracking_and_lubricant_go_to_the_chemical_plant_when_cryogenic_plants_are_chosen() -> None:
    prefs = MachinePreferences(chemistry="cryogenic-plant")
    for name in ("heavy-oil-cracking", "light-oil-cracking", "lubricant", "holmium-solution"):
        assert select_machine(RECIPES[name], prefs).name == "chemical-plant", name
    for name in ("plastic-bar", "sulfuric-acid", "battery", "acid-neutralisation"):
        assert select_machine(RECIPES[name], prefs).name == "cryogenic-plant", name
