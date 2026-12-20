# Changelog

## [1.1.0]
After feedback from players (mostly: "do not make me download a program"), Blueprint Studio was rebuilt to run whole in the browser. Open the page and it works: nothing to install, nothing sent anywhere, the search runs on every thread of your computer.

- The program itself (Python) runs in the page (Pyodide, in a Web Worker); the search engine (Rust) runs as WebAssembly, one Web Worker per thread of your computer, joined the same way as the threads of the desktop engine. Measured against the desktop engine on the same tasks: 74–98% of its speed, the same layouts.
- OR-Tools does not run in a browser: its four small models (beacons, inserters, poles, packing) are solved by HiGHS (highs-js).
- Saved layouts and settings stay in your browser (IndexedDB) between visits. Icons and names of the game come with the page.
- **No tests in the game in this version.** In the browser, layouts are checked by the program's own flow check on both lanes of every belt, not run in Factorio. I still test every change in the real game on my side; running layouts in your own game will come back in a later version (the desktop helper of 1.0 keeps doing it meanwhile).
- The comparison with other players' layouts is gone (it compared against popular blueprints, which is not a fair yardstick). Instead: a fixed set of tasks (`benchmarks/suite/tasks.json`, `python -m bp_studio.suite run`), each measured in the game, with the area set against its floor (the machines alone).

## [1.0.4]
- The icons on the drawing are back on the page from GitHub Pages (1.0.3 lost them while fixing "Picture").
- If icons still do not load, a window says why and what to check.

## [1.0.3]
- "Picture" works on the page from GitHub Pages (it said "Copying failed": icons from the helper made the browser refuse to save the drawing).

## [1.0.2]
- Cryogenic plants get only the recipes they can make in the game: oil cracking, lubricant, holmium solution and solid fuel go to chemical plants. On Vulcanus with molten metal, red circuits made 0/s in the game; now 1.44/s of 1.25/s.

## [1.0.1]
- Algorithms: four stations on a belt (count the machines, the ways race, the smallest wins, the test in Factorio) and a race of the ways of building, one bar per way, the shortest wins.
- Progress chart: every test in Factorio is a mark (tick or cross), the end names the result and whether the game confirmed it, a note says why the line can go up.

## [1.0.0]
The first public release.

- Production lines for Factorio 2.1 with Space Age: planning, the search for the smallest layout (cells and a puzzle, shapes people build, modules around a bus, long rows), a flow check on both lanes of every belt, and a test of every result in the real game.
- Malls of blocks that work on their own, with a time until every chest is full, measured in the game.
- Saved layouts, a ranking against layouts of people from Factorio Prints, Ctrl+F on every drawing, tips for the studio and for Factorio.
- A helper for Windows (`BlueprintStudio.exe`) and a page on GitHub Pages that talks to it: the work runs on your computer, nothing is sent anywhere.
- Eight languages: English, Polski, Deutsch, Français, Español, Português (Brasil), 日本語, 简体中文; item names from the game's own translation.

The history before 1.0.0 (versions 1 to 4.14) stays in the private repository where the program was made.
