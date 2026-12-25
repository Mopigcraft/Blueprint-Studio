# Example blueprints

10 layouts made by Blueprint Studio. Each was built and run in Factorio 2.1 + Space Age; "measured" is what the game counted, not a plan.

**All of them in one book:** open [book.txt](book.txt), copy all of its text, then in the game click **Import string** (next to the blueprint library button) and paste it. A single example works the same way.

| Example | Plan | Measured in Factorio | Size in tiles | String |
|---|---|---|---|---|
| Furnace rows: iron plates | 37.5/s | 37.57/s | 34×40 (1360) | [furnace-rows.txt](furnace-rows.txt) |
| Bioflux on Gleba | 10/s | 10/s | 17×9 (153) | [bioflux.txt](bioflux.txt) |
| Foundries on Vulcanus: low density structure | 5/s | 5.129/s | 48×34 (1632) | [foundries.txt](foundries.txt) |
| Mall: 25 buildings and parts | 25 of 25 products | 25 chests full after 19.2 min | 72×21 (1512) | [mall.txt](mall.txt) |
| Big factory: chemical science from plates | 2/s | 2.2/s | 133×38 (5054) | [big-factory.txt](big-factory.txt) |
| Kovarex enrichment that feeds itself | 0.1/s | 0.1/s | 14×10 (140) | [kovarex.txt](kovarex.txt) |
| Rocket silo with ready ingredients | 1/s | 1.852/s | 17×12 (204) | [rocket-silo.txt](rocket-silo.txt) |
| Rocket parts from plates | 1/s | 1.043/s | 39×24 (936) | [rocket-from-plates.txt](rocket-from-plates.txt) |
| Your own blueprint, before and after | 45/s after | 30/s before, 44.5/s after | 45×22 (990) | [own-before-after.txt](own-before-after.txt) |
| Small one: green circuits | 30/s | 30/s | 45×22 (990) | [green-circuits.txt](green-circuits.txt) |

## Furnace rows: iron plates

5 rows of stone furnaces, yellow belts, plain inserters, small poles. Ore comes into every row, coal once at the top. Plan: 37.5/s. Measured in Factorio: 37.57/s. Size: 34×40 (1360).

Measured as the string of one row pasted 5 times, each copy under the one before. 37.57/s from a cold start, 37.47/s after the coal stopped for a while, 37.4/s after the ore stopped.

![Furnace rows: iron plates](../screenshots/example-furnace-rows.jpg)

Blueprint: [furnace-rows.txt](furnace-rows.txt)

## Bioflux on Gleba

Biochambers, no modules, blue belts, bulk inserters. Plan: 10/s. Measured in Factorio: 10/s. Size: 17×9 (153).

![Bioflux on Gleba](../screenshots/example-bioflux.jpg)

Blueprint: [bioflux.txt](bioflux.txt)

## Foundries on Vulcanus: low density structure

Foundries, modules and beacons, turbo belts, bulk inserters; lava, calcite, coal and acid from the planet. Plan: 5/s. Measured in Factorio: 5.129/s. Size: 48×34 (1632).

![Foundries on Vulcanus: low density structure](../screenshots/example-foundries.jpg)

Blueprint: [foundries.txt](foundries.txt)

## Mall: 25 buildings and parts

One machine per product, chests with a slot limit, fed by a bus. Plan: 25 of 25 products. Measured in Factorio: 25 chests full after 19.2 min. Size: 72×21 (1512).

![Mall: 25 buildings and parts](../screenshots/example-mall.jpg)

Blueprint: [mall.txt](mall.txt)

## Big factory: chemical science from plates

Assembling machine 2, no modules, red belts, fast inserters. Plan: 2/s. Measured in Factorio: 2.2/s. Size: 133×38 (5054).

![Big factory: chemical science from plates](../screenshots/example-big-factory.jpg)

Blueprint: [big-factory.txt](big-factory.txt)

## Kovarex enrichment that feeds itself

Centrifuges, no modules, red belts, fast inserters. Only uranium-238 comes in; uranium-235 goes round inside and only what is over leaves. **Put 80 uranium-235 into every centrifuge by hand once**, then it runs on its own. Plan: 0.1/s. Measured in Factorio: 0.1/s. Size: 14×10 (140).

![Kovarex enrichment that feeds itself](../screenshots/example-kovarex.jpg)

Blueprint: [kovarex.txt](kovarex.txt)

## Rocket silo with ready ingredients

One silo, modules and beacons, blue belts, bulk inserters. The rate is rocket parts; a rocket takes 50. Nothing leaves by belt, and rockets have to be launched or the silo stops. Plan: 1/s. Measured in Factorio: 1.852/s. Size: 17×12 (204).

![Rocket silo with ready ingredients](../screenshots/example-rocket-silo.jpg)

Blueprint: [rocket-silo.txt](rocket-silo.txt)

## Rocket parts from plates

The silo and everything it needs in one factory: modules and beacons, blue belts, bulk inserters. The rate is rocket parts; a rocket takes 50. Plan: 1/s. Measured in Factorio: 1.043/s. Size: 39×24 (936).

![Rocket parts from plates](../screenshots/example-rocket-from-plates.jpg)

Blueprint: [rocket-from-plates.txt](rocket-from-plates.txt)

## Your own blueprint, before and after

The small green circuits from the end of this page, pasted back as your own blueprint ([own-before.txt](own-before.txt)) and asked for more production: blue belts, bulk inserters, assembling machine 3 and level 3 modules allowed. Everything stays in its place; it changed 172 belt pieces and 38 machines, and the power went from 13.28 to 21.83 MW. Plan: 45/s after. Measured in Factorio: 30/s before, 44.5/s after. Size: 45×22 (990).

![Your own blueprint, before and after](../screenshots/example-own-before.jpg)

![Your own blueprint, before and after](../screenshots/example-own-after.jpg)

Blueprint: [own-before-after.txt](own-before-after.txt)

## Small one: green circuits

Assembling machine 2, no modules, red belts, fast inserters. Plan: 30/s. Measured in Factorio: 30/s. Size: 45×22 (990).

![Small one: green circuits](../screenshots/example-green-circuits.jpg)

Blueprint: [green-circuits.txt](green-circuits.txt)
