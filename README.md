# Blueprint Studio

Blueprint Studio designs compact blueprints for **Factorio 2.1 with Space Age** (no mods). You pick a product and a rate; it chooses the machines, lays them out, routes belts and pipes, checks what the layout really makes and gives you a blueprint string to paste.

**Open it in your browser: [mopigcraft.github.io/Blueprint-Studio](https://mopigcraft.github.io/Blueprint-Studio/)**. Nothing to install: the whole program runs in the page, on your own processor (half of its threads at first, all of them if you like), and nothing is sent anywhere.

**[How it works](https://mopigcraft.github.io/Blueprint-Studio/guide/en/how.html)**: from "8 green circuits a second" to a tested blueprint, in plain words with drawings.

## Where the project is

| Works | Works partly | Not yet |
|---|---|---|
| Production lines and whole factories from ores or plates | Gleba: 21 recipes with things that spoil and agricultural science, not all of the planet | Other things that hatch (biolabs, productivity module 3) |
| Rows of furnaces that stack one under another | Your own blueprint: reads 2029 of 3367 tried (60%) | Quality loops, space platforms that fly, trains |
| Uranium: centrifuges, and Kovarex that feeds itself | Aquilo: a book with a heated page for every step; you join the pages and bring the heat. No quantum processors yet | Cargo for rockets, silos in your own blueprint |
| Rocket silo, from ready ingredients or from plates | Big rocket factories without beacons: the size varies a lot | |
| Malls, also with things from other planets | | |
| A space platform over Nauvis that makes space science | | |
| Power plants: steam, solar, nuclear, fusion, heating towers | | |
| Oil refineries with all three products | | |
| The simulator, and the whole program in the browser | | |

The way so far and ahead: **1.0** lines and malls, **1.1** the whole program in the browser, **1.3** your own blueprints, **1.4** what a new player needs first (furnaces, uranium, the rocket silo) and power plants, **1.5** solar fields for four planets, heated layouts for Aquilo, a space platform for science, **1.6** (next) platforms that fly and scrap from Fulgora, **2.0** an AI (Claude) plays the game to the end with these tools. 2.0 is a goal, with no date.

It also **improves blueprints you already have**: paste one, see what it makes and what holds it back, then get the same rate on fewer tiles or more production in the same place. And it builds **malls**: rows of machines that keep chests of buildings full, from one list of products.

![Blueprint Studio: iron plates at 15/s in two rows of stone furnaces, measured in Factorio](screenshots/app.jpg)

## Examples
Every one was run in Factorio; plan, measured rate and the blueprint to paste are in [examples/](examples/README.md).

| Example | Plan | Measured in Factorio |
|---|---|---|
| Furnace rows: 5 rows of stone furnaces, iron plates | 37.5/s | 37.57/s |
| Kovarex enrichment that feeds itself | 0.1/s | 0.1/s |
| Rocket silo with ready ingredients, rocket parts | 1/s | 1.852/s |
| Rocket parts from plates, all in one factory | 1/s | 1.043/s |
| Bioflux on Gleba | 10/s | 10/s |
| Low density structure in foundries on Vulcanus | 5/s | 5.129/s |
| Mall with 25 products | 25 chests full in 16 min | 25 chests full in 19.2 min |
| Chemical science from plates, 135 machines | 2/s | 2.2/s |
| Your own blueprint: green circuits with better parts | 45/s | 30/s before, 44.5/s after |
| Green circuits | 30/s | 30/s |

![Five rows of stone furnaces one under another, coal comes in once at the top](screenshots/example-furnace-rows.jpg)

![Kovarex enrichment that feeds itself: only uranium-238 comes in](screenshots/example-kovarex.jpg)

![A nuclear power plant for 1120 MW](screenshots/example-nuclear.jpg)

![A fusion power plant for 2000 MW: six reactors set like bricks](screenshots/example-fusion.jpg)

![Rocket parts from plates, 39×24 tiles](screenshots/example-rocket-from-plates.jpg)

![Chemical science from plates, 133×38 tiles](screenshots/example-big-factory.jpg)

![A mall with 25 products](screenshots/example-mall.jpg)

> A weekend project that grew. AI helped write the code; the idea and hundreds of fixes and checks in the game are human work. Everything is open source.

## What it does
- **Furnace rows**: iron plates, copper plates, steel plates and stone bricks in stone, steel or electric furnaces, as full rows that stand one under another; coal comes in once, at the top.
- **Uranium**: ore into both kinds, nuclear fuel, reprocessing, and Kovarex enrichment that feeds itself after one fill by hand. Coal liquefaction works the same way.
- **Rocket silo**: rocket parts from ready ingredients or from plates, with the time of the launches in the plan.
- **Plans the whole production**: recipes, machines, modules, beacons, belt and inserter throughput, straight from the game data (`factorio-draftsman`).
- **Searches for the smallest layout** at the rate you ask for, on many threads at once, with a live chart of the search. Stop it whenever you like.
- **Checks every layout**: collisions, power, mixed fluids and the flow of each ingredient on both lanes of every belt. Then a simulator of the game works it through tick by tick and says what it makes per second. The desktop version (below) also runs the finished layouts in your own Factorio and measures them there.
- **Your own blueprint**: reads more than half of the blueprints people share (2029 of 3367 tried), with roboports, chests, circuits, furnaces, recyclers, labs and several products. In a newly drawn sample its count was within 5% of the game for 35 of 51, so check the result in your game.
- **Gleba**: 21 recipes with things that spoil, among them bioflux and carbon fiber, and agricultural science that breeds its own eggs. Spoilage leaves on its own belt, and the factory comes back to its rate after a standstill.
- **Power plants**: say how many megawatts you need and get a whole steam, solar, nuclear or fusion plant, nuclear and fusion as one block up to 20 GW. Heating towers also burn what Gleba has too much of, and full belts of solid fuel are made from light oil. Every kind was measured in Factorio under full load. For lightning on Fulgora there is a calculator of accumulators and rods. Solar fields fit Nauvis, Vulcanus, Gleba or Fulgora, also as square blocks with 1, 4 or 9 roboports.
- **Space platform**: 45 or 75 space science a minute from asteroid chunks over Nauvis, with the list of things to send up and the number of rockets.
- **Aquilo**: a blueprint book with a heated page for every step of a line. Each page says what it takes, what it gives and how much heat it needs; you join the pages and your own heat pipe. Single pages are tested on the planet itself.
- **Oil and molten metal**: refineries with all three products, and foundries fed from pipes or from ore melted with calcite, on any planet.
- **Lamps and roboports**: added to a finished layout. Lamps are on from the start, roboports are a switch; a layout with roboports is measured again.
- **Knows the planets**: when a product cannot be made where your sources are, the page says so and offers sources that fit. On Fulgora that is what recyclers make from scrap.
- **Malls**: blocks that work on their own, one machine per product, chests with a slot limit, a bus of plates, and a time until every chest is full, measured in the game. Things made only on Vulcanus, Fulgora or Aquilo come on a page of their own for each planet.
- **Saved layouts** with notes, settings and the log of the search, kept on your computer.
- **Tests**: a fixed set of tasks (`benchmarks/suite/tasks.json`), each measured in the game with every version: area against the floor (the machines alone), rate measured against the plan, power. Run it with `python -m bp_studio.suite run`.
- **For AI agents**: an MCP server lets Claude and others plan, design, check and improve blueprints on your computer; on Windows download the `.mcpb` extension from [Releases](https://github.com/Mopigcraft/Blueprint-Studio/releases) and double-click it (Claude Desktop), or see [docs/mcp.md](docs/mcp.md).
- **Links and reports**: copy a link to your settings (production line, mall, power plant or space platform), report a problem with one button, or take a product from a FactorioLab list.
- **Example blueprints**: measured in the game, ready to paste: [examples/](examples/README.md) (also as one blueprint book).

## How to use it
**In the browser** (Chrome, Edge, Firefox or Safari, current versions, not in a private window): open [the page](https://mopigcraft.github.io/Blueprint-Studio/). The first visit downloads about 30 MB (Python, the program, the engine); later visits start from the browser's memory. Saved layouts and settings stay in your browser.

**With tests in your game** (Windows, optional): the desktop version (the helper) is the same program on your computer, and it also runs the finished layouts in your copy of Factorio.
1. Download `BlueprintStudio-<version>-windows.zip` from [Releases](https://github.com/Mopigcraft/Blueprint-Studio/releases) and unzip it anywhere.
2. Start `BlueprintStudio.exe`; the page opens at `http://127.0.0.1:8765`. Factorio 2.1 with Space Age from Steam is found on its own; anywhere else, set `FACTORIO_EXE` to the game's executable.

Windows may warn about an unknown program the first time (the helper is not signed): choose *More info*, then *Run anyway*. The helper keeps your saves and settings in `%LOCALAPPDATA%\Blueprint Studio`.

Languages: English, Polski, Deutsch, Français, Español, Português (Brasil), 日本語, 简体中文. Item names come from the game's own translation.

### From the code
You need Python 3.11+ and [Rust](https://rustup.rs).

```powershell
pip install -e ".[dev]"
```
```powershell
cargo build --release --manifest-path rust_vlsi/Cargo.toml
cargo build --release --manifest-path rust_sim/Cargo.toml
```
```powershell
bp-studio --host 127.0.0.1 --port 8765
```
`python tools/build_helper.py` packs the helper (needs PyInstaller); `python tools/build_site.py` builds the page for the browser (the engine and the simulator as WebAssembly, see the notes in that file; icons and names from `python tools/build_web_data.py`, which needs the game). Words of the page are in `src/bp_studio/static/lang/`; `python tools/translate.py <codes> --missing` fills new words in the other languages.

## How it works
1. **The planner** splits the product into steps and counts the machines.
2. **The layout.** Small factories are laid out by an engine in Rust (simulated annealing and A* routing). Bigger ones are split into cells, each checked by the simulator, put together like a puzzle and tightened. Shapes people build (rows of machines of any size, rows between beacons, science towers, chains) are tried as a whole. Very big factories are made of equal modules around a shared bus.
3. **Checks**: collisions, power, mixed fluids, and the flow of every ingredient on both lanes of each belt.
4. **The simulator** (`rust_sim/`) is our own copy of the rules of the game: belts, inserters, machines, fluids and spoilage, tick by tick. It was compared with 1017 layouts measured in Factorio, about half of them broken on purpose. On the 308 kept aside for the final check it said "works" 153 times and was wrong once. What it does not know stays "not checked".
5. **The test in Factorio** decides (desktop version): a layout that makes less than planned gets more machines or loses.
6. **In the browser** the same Python runs in Pyodide (`src/bp_studio/web.py`, `web/`), the engine and the simulator run as WebAssembly with one Web Worker per thread (`rust_vlsi/src/web.rs`), and OR-Tools' small models are solved by HiGHS (`src/bp_studio/milp.py`).

| Where | What |
|---|---|
| `src/bp_studio/planner.py` | production planning |
| `rust_vlsi/` | the layout engine in Rust |
| `src/bp_studio/sessions.py`, `module_search.py`, `joining.py` | the search, from cells to the whole factory |
| `rust_sim/`, `src/bp_studio/simulator.py`, `judge.py` | the simulator of the game, and when it decides |
| `src/bp_studio/patterns.py`, `rows.py`, `sandwich.py`, `chains.py`, `towers.py` | shapes people build |
| `src/bp_studio/smelting.py`, `loops.py`, `liquefaction.py`, `silo.py` | furnace rows, Kovarex, coal liquefaction, rocket silos |
| `src/bp_studio/power_plants.py`, `egg_farm.py`, `aquilo.py` | power plants, agricultural science, heated rows |
| `src/bp_studio/flow.py` | the flow check, lane by lane |
| `src/bp_studio/oracle.py`, `rival_measure.py` | runs and measures layouts in Factorio |
| `src/bp_studio/mall.py`, `mall_blocks.py`, `mall_stations.py` | malls |
| `src/bp_studio/platforms.py` | the space platform |
| `src/bp_studio/own.py`, `own_more.py`, `shift.py` | your own blueprint: reading, more production, less ground |
| `src/bp_studio/static/` | the page (no build step) |

## Tests
The simulator is checked against recorded measurements of the game (`benchmarks/sim`), without starting it.
```powershell
python -m pytest -q tests -m "not game"
```
The tests marked `game` start Factorio and take several minutes.

## Feedback
Problems and ideas: [Issues](https://github.com/Mopigcraft/Blueprint-Studio/issues). This is a project made in spare time, so answers can take a while and there are no promised dates.

## License and credits
AGPL-3.0, see [LICENSE](LICENSE).

Blueprint Studio is an unofficial fan project, not made or endorsed by Wube Software. Factorio is a trademark of Wube Software Ltd.; the icons and names of the game in `web/data` (for the page in the browser) are Wube Software's, made from the game by `tools/build_web_data.py`; the desktop helper reads them from your own copy of the game.
