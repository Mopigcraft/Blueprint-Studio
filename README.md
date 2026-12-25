# Blueprint Studio

Blueprint Studio designs compact blueprints for **Factorio 2.1 with Space Age** (no mods). You pick a product and a rate; it chooses the machines, lays them out, routes belts and pipes, checks what the layout really makes and gives you a blueprint string to paste.

**Open it in your browser: [mopigcraft.github.io/Blueprint-Studio](https://mopigcraft.github.io/Blueprint-Studio/)**. Nothing to install: the whole program runs in the page, on your own processor (half of its threads at first, all of them if you like), and nothing is sent anywhere.

It also **improves blueprints you already have**: paste one, see what it makes and what holds it back, then get the same rate on fewer tiles or more production in the same place. And it builds **malls**: rows of machines that keep chests of buildings full, from one list of products.

![Blueprint Studio in the browser: green circuits at 45/s, 644 tiles, two belts in with iron on one lane and copper on the other, one belt out](screenshots/app.jpg)

Green circuits at 45/s on 644 tiles: two belts in (iron on one lane, copper on the other), one out. The simulator in the browser says 46.63/s, and so does Factorio.

![Bioflux at 8/s on Gleba: 180 tiles, spoilage leaves on its own belt](screenshots/bioflux.jpg)

Bioflux at 8/s on 180 tiles: 8.33/s in the simulator and in Factorio, and 8.27/s after everything stood still until things rotted.

<details><summary>The same layout as a full-size picture (Copy blueprint → Save picture)</summary>

![Green circuits at 45/s with beacons: 28×23 tiles](screenshots/electronic-circuit-45s.png)

</details>

> A weekend project that grew. AI helped write the code; the idea and hundreds of fixes and checks in the game are human work. Everything is open source.

## What it does
- **Plans the whole production**: recipes, machines, modules, beacons, belt and inserter throughput, straight from the game data (`factorio-draftsman`).
- **Searches for the smallest layout** at the rate you ask for, on many threads at once, with a live chart of the search. Stop it whenever you like.
- **Checks every layout**: collisions, power, mixed fluids and the flow of each ingredient on both lanes of every belt. Then a simulator of the game works it through tick by tick and says what it makes per second. The desktop version (below) also runs the finished layouts in your own Factorio and measures them there.
- **Your own blueprint**: reads more than half of the blueprints people share (1880 of 3367 tried), with roboports, chests, circuits, furnaces and several products. In a drawn sample its count was within 5% of the game for 36 of 47 working ones.
- **Gleba**: 21 recipes with things that spoil, among them bioflux and carbon fiber. Spoilage leaves on its own belt, and the factory comes back to its rate after a standstill.
- **Knows the planets**: when a product cannot be made where your sources are, the page says so and offers sources that fit.
- **Malls**: blocks that work on their own, one machine per product, chests with a slot limit, a bus of plates, and a time until every chest is full, measured in the game.
- **Saved layouts** with notes, settings and the log of the search, kept on your computer.
- **Tests**: a fixed set of tasks (`benchmarks/suite/tasks.json`), each measured in the game with every version: area against the floor (the machines alone), rate measured against the plan, power. Run it with `python -m bp_studio.suite run`.
- **Example blueprints**: 10 layouts, each measured in the game, ready to paste: [examples/](examples/README.md) (also as one blueprint book).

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
| `src/bp_studio/flow.py` | the flow check, lane by lane |
| `src/bp_studio/oracle.py`, `rival_measure.py` | runs and measures layouts in Factorio |
| `src/bp_studio/mall.py`, `mall_blocks.py` | malls |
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
