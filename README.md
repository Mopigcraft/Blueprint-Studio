# Blueprint Studio

[![Latest release](https://img.shields.io/github/v/release/Mopigcraft/Blueprint-Studio)](https://github.com/Mopigcraft/Blueprint-Studio/releases)
[![Tests](https://github.com/Mopigcraft/Blueprint-Studio/actions/workflows/tests.yml/badge.svg)](https://github.com/Mopigcraft/Blueprint-Studio/actions/workflows/tests.yml)
[![License: AGPL-3.0](https://img.shields.io/github/license/Mopigcraft/Blueprint-Studio)](LICENSE)

Open-source **Factorio blueprint generator, designer and calculator** for **Factorio 2.1 with Space Age** (vanilla, no mods). Give it a product and a rate; it picks the machines, routes belts and pipes, checks the output and gives you a tested blueprint string to paste in the game.

**Open it in your browser: [mopigcraft.github.io/Blueprint-Studio](https://mopigcraft.github.io/Blueprint-Studio/).** Free, nothing to install, runs on your processor (half its threads at first, all if you like), and sends nothing anywhere.

Guides: [How it works](https://mopigcraft.github.io/Blueprint-Studio/guide/en/how.html) · [Power guide](https://mopigcraft.github.io/Blueprint-Studio/guide/en/power.html) · [Building guide](https://mopigcraft.github.io/Blueprint-Studio/guide/en/building.html) · [Measured examples](https://mopigcraft.github.io/Blueprint-Studio/guide/en/examples.html) · [Changelog](CHANGELOG.md)

![Blueprint Studio interface showing iron plates at 15/s in two rows of stone furnaces, measured in Factorio](screenshots/app.jpg)

## What you get

- **Production lines**: 1, 2 or 3 products at a chosen rate, with modules, beacons, lamps and optional roboports.
- **Planet and late-game blocks**: furnaces, Kovarex, coal liquefaction, rocket silos, oil refineries, Gleba, Aquilo, Fulgora scrap, Nauvis science platforms and cargo ships.
- **Malls and power plants**: malls in blocks or around cargo wagons, with planet pages, plus steam, solar, nuclear, fusion, heating tower and solid-fuel blueprints.
- **Your own blueprints**: paste a blueprint to measure rate and bottlenecks, shrink it or upgrade parts in place.
- **Upgrade planners**: from ready sets or your own rules.
- **Local checks and AI tools**: static checks, a built-in simulator, optional Factorio 2.1 tests on Windows and 12 local MCP tools.

For players who want working layouts without hand-routing belts, from early Nauvis to Space Age planets, or anyone tuning existing blueprints.

### How it differs from calculators and blueprint editors

- **Calculators** (FactorioLab, Kirk McDonald) work out ratios, machines and belt loads, but do not place buildings or export a blueprint. Blueprint Studio plans and builds the layout, and imports a product from a FactorioLab CSV export.
- **Blueprint editors and libraries** let you draw, edit or browse blueprints by hand. Blueprint Studio builds layouts from a target rate, or measures, shrinks and upgrades a pasted blueprint.

## Quick start

### In the browser (3 steps)

1. Open [mopigcraft.github.io/Blueprint-Studio](https://mopigcraft.github.io/Blueprint-Studio/) in Chrome, Edge, Firefox or Safari (not private browsing). First visit downloads about 30 MB; later visits load from cache.
2. Pick a mode, set product, rate and gear, and press **Start**.
3. Press **Copy** and paste into Factorio with **Import string**. Saves stay in your browser.

### Windows desktop helper (optional)

Runs locally and measures finished layouts in your copy of Factorio 2.1 + Space Age:

1. Download `BlueprintStudio-<version>-windows.zip` from [Releases](https://github.com/Mopigcraft/Blueprint-Studio/releases) and unzip it.
2. Run `BlueprintStudio.exe`; the page opens at `http://127.0.0.1:8765`. Steam Factorio is found automatically (or set `FACTORIO_EXE`).

Because the file is unsigned, Windows may warn on first run: choose *More info*, then *Run anyway*. Saves stay in `%LOCALAPPDATA%\Blueprint Studio`.

### From source

Needs Python 3.11+ and [Rust](https://rustup.rs):

```powershell
pip install -e ".[dev]"
cargo build --release --manifest-path rust_vlsi/Cargo.toml
cargo build --release --manifest-path rust_sim/Cargo.toml
bp-studio --host 127.0.0.1 --port 8765
```

`tools/build_helper.py` packs the helper (needs PyInstaller); `tools/build_site.py` builds the browser edition (`tools/build_web_data.py` reads icons and names from Factorio).

Languages: English, Polski, Deutsch, Français, Español, Português (Brasil), 日本語, 简体中文. Item, planet and research names come from the game. New parts of the page come in English and Polish first; the other languages show English there.

## What it builds

| Mode or feature | What it creates | Measured in Factorio 2.1 |
|---|---|---|
| **Production lines (1 product)** | Compact lines from ores, plates or molten metal, with modules, beacons, lamps and optional roboports | Chemical science from plates, 2/s: **2.2/s** |
| **Multi-product lines (2 to 3)** | One blueprint with 2 or 3 products and separate exits side by side on the right | Green + red circuits (10/s + 2/s): **11.03/s and 2.00/s** |
| **Furnace rows** | Iron, copper, steel and brick rows in stone, steel or electric furnaces; coal enters once at top | 5 stone-furnace rows (37.5/s plan): **37.57/s** |
| **Uranium and coal liquefaction** | Uranium processing, nuclear fuel, reprocessing, self-feeding Kovarex and coal liquefaction | Kovarex 0.1/s: **0.1/s** |
| **Rocket silo** | Rocket parts from ready ingredients or from plates, counting launch time in the plan | Rocket parts from plates, 1/s plan: **1.043/s** |
| **Malls** | Self-contained blocks, one machine per product, slot-limited chests, robot stations and planet pages | 25-product mall: **25 chests full in 19.2 min** |
| **Malls around cargo wagons** | A standing wagon as the shared chest of up to 8 machines: 20 to 41% less ground than blocks, 1 to 4 belts in; long lists fill more slowly, no fluids | 10-product mall: planned 20.2 min, **full in 21.1 min** |
| **Very large orders** | Factories of many steps with stacks travelling inside (needs stack inserters), copies of one good row for a single recipe | Processing units 8/s: **8.05/s** |
| **Power plants** | Steam, solar, nuclear, fusion, heating towers, Gleba surplus burning, solid fuel belts and Fulgora lightning | Nuclear 5000 MW (34 reactors): **5000 MW** |
| **Oil and molten metal** | Three-product oil refineries and foundries fed by molten pipes or ore melted with calcite | Advanced oil 200/s: **200.0/s** |
| **Fulgora scrap (early demo) and storms** | One blueprint with a sorting loop, logistic robots, line and lightning rods; all Fulgora lines get rods | Electromagnetic science 30/min: **33.2 to 33.6/min** |
| **Space science platform** | Platform over Nauvis making 45 or 75 space science a minute from asteroid chunks, without poles | 75/min over 225 game min: **75.0/min** |
| **Belt balancers** | 132 sizes from 1-1 to 128-128, belts in on the left, out on the right, one by one or as a blueprint book in every colour of belts | 330 layouts, each on one colour: **all split as calculated** |
| **Cargo ship** | Self-feeding ship carrying cargo across five straight inner routes, with 0 to 8 cargo bays | Gleba to Fulgora, 99 flights: **0 buildings lost** |
| **Aquilo** | Blueprint book with one heated page per step; you connect the pages and your heat pipe | 4 full books (18 pages) on Aquilo: **0 frozen buildings** |
| **Gleba** | 21 spoilage recipes with spoilage belts, plus agricultural science that breeds its own pentapod eggs | Agricultural science 3/s: **3.236/s** |
| **Your own blueprint** | Paste up to 5000 entities to measure rate, find bottlenecks, shrink area or upgrade parts | Green circuits upgraded in place: **30/s before, 44.5/s after** |
| **AI agents (MCP)** | Local MCP server with 12 tools, tech-tree filtering and entity chunking for AI assistants | `.mcpb` installer in [Releases](https://github.com/Mopigcraft/Blueprint-Studio/releases), see [docs/mcp.md](docs/mcp.md) |

Also included: zoomed-in sprites for 31 machines, shareable settings links, saved search logs and one-button issue drafts.

<details>
<summary>Limits and more measurements</summary>

- **Lines and loops**: multi-product exits are blocked in turn (others keep 97%+) and 1 yellow coal belt feeds 27 stone-furnace rows. Kovarex needs 80 U-235 placed once per centrifuge; one normal silo caps near 1.86 parts/s (50 per rocket).
- **Malls**: half of a lower-tier chest stays for you; 17 robot stations share one fluid pipe per planet.
- **Power** (one water inlet per plant): steam 1 to 2000 MW (up to 500 boilers/row), 1 to 8 solid-fuel belts, solar 1 to 600 MW for 4 planets plus 50×50 blocks (8.2 MW Nauvis, 34 MW Vulcanus), nuclear 10 MW to 20 GW (20,000 MW: 19,924 MW), fusion 25 MW to 20 GW net (exact cold fluoroketone fill; 100% to 20 GW), heating towers 40 to 500 MW plus Gleba surplus to 240 MW (backup below 800 °C), Fulgora lightning 0.5 to 20,000 MW.
- **Fulgora**: EM science 30/min fits in 52×32 tiles (50 robots; needs scrap, heavy oil if used, robots, Logistic system and grid power). In 30-minute storms, with lightning rods nothing was touched; without rods three lines stopped within 3 minutes and lost 18 to 59% of their things.
- **Space**: Nauvis platforms use 362 tiles (16 launches, 45.0/min) or 529 tiles (20 launches, 75.0/min). Cargo ships fly Nauvis–Vulcanus, Nauvis–Gleba, Nauvis–Fulgora, Vulcanus–Gleba and Gleba–Fulgora (0 bays: 26×46, 40 rockets, 7 slots; 8 bays: 26×61, 49 rockets, 167 slots).
- **Aquilo, Gleba, own blueprints, MCP**: Aquilo heats 181 of 251 single recipes (at 200 °C, 0 frozen). Gleba egg farms had 0 hatched after 75 min blocked. Shrinking cuts 0 to 21% area. MCP supports `tech_stage`, `researched` and 50 to 5000 entity chunks.

</details>

<details>
<summary>Example screenshots (all 10 blueprint strings in examples/)</summary>

All 10 measured examples and one combined blueprint book are in [examples/README.md](examples/README.md).

![Five rows of stone furnaces one under another, coal comes in once at the top](screenshots/example-furnace-rows.jpg)

![A nuclear power plant for 1120 MW](screenshots/example-nuclear.jpg)

![A fusion power plant for 2000 MW: six reactors set like bricks](screenshots/example-fusion.jpg)

![Rocket parts from plates, 39 by 24 tiles](screenshots/example-rocket-from-plates.jpg)

![A mall with 25 products](screenshots/example-mall.jpg)

</details>

## Project status

| Works | Works partly | Not yet |
|---|---|---|
| Single-product lines from ores, plates or molten metal | Gleba: 21 spoilage recipes and agricultural science (not all of Gleba) | Other hatching recipes (biolabs, productivity module 3) |
| Two- and three-product lines (often 4 to 26% larger) | Agricultural science: eggs hatch after 15 min without supply | Quality loops |
| Furnace rows, uranium, Kovarex, coal liquefaction, rocket silos | Your own blueprint: reads 2029 of 3367 tried (60%) | Ship routes beyond the five inner ones |
| Malls with planet pages and 17 robot stations | Your own blueprint: rate within 5% on 35 of 51 | Trains and train stations |
| Steam, solar, nuclear, fusion, heating and lightning tools | Aquilo: heated book per step; no quantum processors | Rocket cargo loading |
| Three-product oil refineries; lightning rods on Fulgora | Fulgora scrap orders (early demo): no quality, bring your own power, small orders warm up slowly | |
| Nauvis science platform, inner cargo ship, browser app, MCP | Big beaconless rocket factories: size varies (3355 to 5698 tiles) | |
| | Cargo ship: built over Nauvis; needs weapon research 5 | |

## How layouts are tested

Static rules check every layout for collisions, power coverage, mixed fluids and lane-by-lane belt flow. A built-in Rust simulator (`rust_sim/`) then runs belts, inserters, machines, fluids and spoilage tick by tick without starting the game. On Windows, the optional helper runs finished layouts in your copy of Factorio 2.1 in a temporary folder (`%APPDATA%\Factorio` is never touched) and measures real output.

- Across **1017** layouts measured in Factorio 2.1.25 (**308** held out), the simulator called **160** held-out layouts working and was wrong once.
- Native and WebAssembly builds match with **0 differences** across all 608 recorded general layouts.
- A layout passes at **97%** of the plan in Factorio, or **98%** when the simulator judges alone (browser or `--no-game`).

**Work put in so far** (31 December 2026):

| Tested in Factorio | Game time simulated | Automated tests | Versions |
|---|---|---|---|
| **1841** games in the last two days alone | **30 days**, played in about 11 hours (about 66 times normal speed) | about **2000** | **60+**, including private ones before 1.0 |

The game counter started on 29 December 2026; the runs before it were not counted.

<details>
<summary>More testing details and benchmark suite</summary>

- **Simulator**: on 608 general layouts (half broken on purpose), 575 were within 3%; 188 held out gave 93 working, 1 wrong. On 409 Gleba spoilage layouts, 120 held out gave 67 working, 0 wrong. Unknown setups stay "not checked".
- **Game checks**: blocked exits on multi-product lines; 75-minute standstill on Gleba egg farms; real Aquilo freezing check (1 frozen entity fails); multi-seed ship flights. Local run counts stay in `game-tests.log`.
- **Fixed suite**: `benchmarks/suite/tasks.json` tracks 25 tasks (23 lines, 1 mall, 1 own blueprint) per release (`python -m bp_studio.suite run`). New 1.6 shapes cut area by 3.8% on average across the 23 lines.

</details>

## Roadmap

Milestones: **1.0** lines and malls, **1.1** browser edition, **1.3** own blueprints, **1.4** furnaces, uranium, silos and power, **1.5** solar, Aquilo books and science platform, **1.6** cargo ships, Fulgora scrap, multi-product lines and storm protection. No dates are promised.

### Being improved now
- **Large factories**: fewer belts in when ingredients come in stacks, and copies of a row for recipes with a fluid.
- **Belt balancers**: balancers inside production lines.
- **Non-rectangular outlines (being studied)**: polygons with right angles instead of rectangles, to cut wasted corners.

### Next
- **More space routes and tighter platforms**: routes beyond the five inner ones (starting with Aquilo) and a narrower 90/min science platform (now 114 tiles wide).
- **Quality loops**: craft-and-recycle loops for one product.
- **More of Gleba and Aquilo**: quantum processors (5 solid inputs) and hatching items (biolabs, productivity module 3).
- **Trains in "Your own blueprint"**: reading blueprints with trains and stations.

### Later (ideas, not promised)
- Precomputed library of common building blocks.
- Splitting a leftover module to fill empty corners.
- Engine research for smaller layouts and faster search.

### Goal: 2.0
An AI agent (Claude) plays Factorio 2.1 + Space Age to the Solar System Edge with Blueprint Studio's MCP tools, with published saves, logs and a full report. No target date.

## FAQ

**Is it free?**
Yes. Both the browser edition and Windows helper are free and open source under AGPL-3.0.

**Do I need Factorio installed?**
No. The browser edition runs locally in WebAssembly. Factorio 2.1 + Space Age is only needed for optional game tests in the Windows helper.

**Does it send my blueprints or data anywhere?**
No. Everything runs locally. "Report a problem" only opens a GitHub issue draft for you to review and send.

**Does it work with mods?**
No. Vanilla Factorio 2.1 + Space Age only. Modded items or filters in pasted blueprints are refused.

**Does it work with Factorio 2.0?**
It uses Factorio 2.1 + Space Age data (including 2.1 recycling speeds), and the helper refuses 2.0 for game tests. Unchanged Nauvis blueprints may still paste into 2.0, and "Your own blueprint" reads 1.1 names, but 2.0 is not supported.

**Can it improve my blueprint?**
Yes. Paste up to 5000 entities to see rate and bottlenecks, then shrink it or upgrade parts in place. Estimates matched Factorio within 5% on 35 of 51 sampled blueprints, so check in your game.

**Can Claude, ChatGPT or other AI assistants use it?**
Yes. Install the `.mcpb` file from [Releases](https://github.com/Mopigcraft/Blueprint-Studio/releases) in Claude Desktop on Windows, or point any MCP client to `BlueprintStudio.exe mcp` or `python -m bp_studio.mcp_server` ([docs/mcp.md](docs/mcp.md)).

## How it works

For an illustrated walkthrough, see [How it works](https://mopigcraft.github.io/Blueprint-Studio/guide/en/how.html).

1. **Planner**: reads game data (`factorio-draftsman`) and counts machines, modules, beacons, belts and inserters.
2. **Search and patterns**: small cells (up to 12 machines) use annealing and A* routing in Rust; larger factories combine cells alongside row, beacon and bus patterns.
3. **Rule-based generators**: furnaces, malls, power plants, refineries, platforms, ships, Aquilo rows and Fulgora scrap rings follow measured templates.
4. **Verification**: static checks and `rust_sim/` filter layouts; on desktop, Factorio 2.1 decides.
5. **Browser build**: Python runs in Pyodide (`src/bp_studio/web.py`, `web/`), Rust in WebAssembly (`rust_vlsi/src/web.rs`), and small MILP models in HiGHS (`src/bp_studio/milp.py`).

<details>
<summary>Where the code is</summary>

| Path | Role |
|---|---|
| `src/bp_studio/planner.py`, `catalog.py` | Recipes and planning |
| `rust_vlsi/src/`, `rust_sim/src/` | Rust engine and simulator |
| `src/bp_studio/sessions.py`, `module_search.py`, `joining.py`, `multi.py` | Search, big factories, multi-product lines |
| `src/bp_studio/patterns.py`, `rows.py`, `smelting.py`, `silo.py`, `refinery.py` | Patterns, furnaces, silos, refineries |
| `src/bp_studio/power_plants.py`, `heat_power.py`, `fuel_factory.py`, `lightning.py` | Power plants, solid fuel, lightning |
| `src/bp_studio/egg_farm.py`, `aquilo_book.py`, `scrap_ring.py`, `platforms.py`, `ships.py` | Gleba, Aquilo, Fulgora, space |
| `src/bp_studio/mall.py`, `own.py`, `flow.py`, `oracle.py`, `mcp_server.py`, `static/`, `web/` | Malls, own blueprints, checks, MCP, UI |

</details>

## Tests

Offline tests check the planner, generators and simulator against recorded Factorio measurements (`benchmarks/sim`):

```powershell
python -m pytest -q tests -m "not game"
```

Tests marked `game` launch Factorio 2.1 and take several minutes.

## Feedback and contributing

Issues and ideas go to [Issues](https://github.com/Mopigcraft/Blueprint-Studio/issues). This is a spare-time project, so replies can take a while and there are no promised dates. Pull requests are welcome; build `rust_vlsi` and `rust_sim` and run offline tests first. Page texts live in `src/bp_studio/static/lang/` (`tools/translate.py`).

## License and credits

AGPL-3.0, see [LICENSE](LICENSE).

Most belt balancers were designed by players and collected from public blueprint books (Raynquist, ChocPaint, dogmaisea, Factorio-SAT, Factorio Prints, FactorioBin, the Factorio forums and others). The page names the source of each. If one is yours and you want it credited differently or removed, open an [issue](https://github.com/Mopigcraft/Blueprint-Studio/issues).

A weekend project that grew. AI helped write the code; the idea and hundreds of fixes and checks in the game are human work. Everything is open source.

Blueprint Studio is an unofficial fan project, not made or endorsed by Wube Software. Factorio is a trademark of Wube Software Ltd.; the icons and names of the game in `web/data` (for the browser edition) are Wube Software's, made from the game by `tools/build_web_data.py`; the desktop helper reads them from your own copy of the game.
