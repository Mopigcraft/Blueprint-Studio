# Changelog

## [1.6.2]
- Fixed: the Windows program of 1.6.1 did not start. If you downloaded 1.6.1, take this one; everything new in 1.6.1 is in it.

## [1.6.1]
- **Mall**: 9 to 31% less ground, and "Add to this mall": new things go beside a mall that already stands.
- **Large production lines** take up to 11% less ground; power poles no longer make a layout bigger when they can stand inside.
- **Several products**: under the result you see how much ground separate lines would take.
- **Heating towers**: power in steps of 40 MW, and bought fuel is burned only when it is needed.
- **Balancers** (new tab): 330 layouts in 132 sizes, from 1-1 to 128-128, collected from players (each with its source) or our own. Belts in are side by side on the left, belts out on the right. A layout is left out when another one is no bigger and can do the same. Take one blueprint or a whole blueprint book in every colour of belts. Each layout was checked in the game on one colour (most on green); the page says which colours are not checked yet.

## [1.6.0]
**Two or three products in one line** (new)
- Pick up to three products, each with its own rate: one blueprint, one belt out for each on the right. When one of them is not taken, the others keep going (checked in the game). Separate blueprints are often a little smaller.
- Fixed: in some orders one of the products stood still, because an ingredient took the whole belt and left no room for the parts made inside.
- When one product goes into another (green circuits into red ones), one block makes them for everybody: green and red circuits together took 484 tiles instead of 846.

**Cargo ship** (Spaceships)
- A ship that carries cargo between two planets: pick one of five routes and 0 to 8 cargo bays, copy the blueprint. Flown in the game without losing a building with 0 and 8 bays.

**Order from Fulgora scrap** (new, early demo)
- A lot is still to be improved here, and the page says so when you open it.
- Say what you want and how much a minute: the whole factory in one compact blueprint. One belt goes round and sorts the scrap, logistic robots carry from its chests to the production line.
- You bring scrap on a belt, heavy oil by pipe where needed, logistic robots (research: Logistic system) and power from your own grid. The page says how many and how much before you copy.
- Measured in the game: all seven orders tried make their amount. Very small ones need up to two hours to get going.
- Orders too big for one belt of scrap work too: up to eight equal factories, one under another in one blueprint, each with its own belt of scrap. Electromagnetic science 120 a minute gave 122.7 in the game.
- While it searches you see the best layout so far, as in the production line. The result is checked in the game at the end; with that setting off, the "Check in the game" button does it when you want.

**Lightning on Fulgora**
- Factories for Fulgora come with lightning rods. Without them the night storms broke them within minutes.

**Power plants**
- Fixed advice: steam, nuclear, fusion and heating plants from here have no heat pipes, so they freeze on Aquilo. The page now says so.
- Heating towers can also burn spare yumako and jellynut.

**One pipe in**
- Every blueprint takes each fluid at one place. Nuclear, steam and heating tower plants join their halves and blocks inside, and in the mall the stations that take the same fluid share one pipe.

**Mall**
- New way of building: wagons on rails. A cargo wagon stands still as the shared chest of up to 8 machines around it. A fifth to two fifths less ground than blocks and only 1 to 4 belts in; long lists fill more slowly, and nothing that needs a fluid.
- Fixed: a shared link to a mall built as a long strip opened as blocks.
- When the next tier takes from a chest (assembler 2 for assembler 3), half of the chest stays for you.
- A tip for the time before logistic robots: what is used rarely can go into a chest by hand instead of on one more belt.

**Production line**
- Big orders of green circuits and transport belts take about a quarter of the ground: 240 circuits a second went from 7416 to about 1600 tiles.
- Very big factories of many steps are smaller: speed modules 3 at 1 a second take about 5000 tiles instead of 6100, processing units at 8 a second about 1300 instead of 1800. Cable and circuits travel inside in stacks (needs stack inserters).
- Fixed: a search for a big factory could, rarely, stand still for good.
- Very big orders of a single recipe are made of copies of one good row: 73 flamethrowers a second take 3256 tiles instead of 6035, 200 display panels a second 468 instead of 980.
- New setting "Ingredients arrive in stacks": when your belts are loaded by stack inserters, big orders need fewer belts in (gears 60 a second: 2 instead of 6).
- The first good layout comes sooner: ready shapes are tried first, and the search stops when it cannot find anything better. "Search on" uses the whole time.
- "Oil / Gas" on Nauvis now really chooses: gas, light and heavy oil by pipe from your refinery, or everything made on the spot from coal. Rocket fuel, lubricant and other oil products need fewer machines with pipes.
- Fewer beacons: where one row can serve the machines on both sides, the second row goes, and beacons that speed up nothing that is short go too. A factory of three products went from 83 to 61 beacons at the same rate.
- New choice for big factories: long rows, one product each. Some factories come out smaller that way, others larger.
- Big factories are ready about a third sooner: modules and long rows are worked out at the same time.
- Fluid recipes such as solid fuel, batteries, plastic and explosives fit on up to a fifth less ground: chemical plants stand side by side without gaps.
- Settings for copies and big factories are folded under "Advanced", and every choice is explained.
- Pick solid fuel and the page offers the generator made for it, which builds whole belts at once. The offer also stays on the empty drawing when the page remembers the fuel from last time.
- "Parameters" and "Saved" are easier to see in the top bar.
- Other ways to make a product open in a small menu at the "+", and the list stays where it is.

**Drawing**
- The same item has the same belt colour everywhere.
- Zoomed out, groups of machines say what they make and how many there are. "Legend" lists everything that goes in and out: point at an item and its belts and machines light up.
- "Simple view" under "Look" keeps plain icons when you zoom in.
- **Upgrades:** a new tab that makes upgrade planners for belts, inserters, machines and modules, with ready-made sets or your own rules.
- Inserters are drawn the way they stand in the game, so you can see where each one takes from without the arrows.
- Rows with beacons can fill both lanes of their exit, so big orders need fewer, longer rows and fewer belts in and out.
- Pipes have the colour of their fluid. Point at a belt to see how full it is.
- Roboports are added only when a side of the layout has at least 40 tiles, and one that sticks out no longer counts as area.
- When a product takes no productivity modules, the settings say that its machines get speed modules.
- Zoomed in, belts show what rides on each of their two lanes. Turn on "Items move on the belts" under "Look" to see them move.
- Click a machine: the belts, pipes and machines it takes from light up blue, those it gives to green.
- Zoomed in, inserter arms and recipe icons get out of the way, so belts and machines stay visible.
- The note on a machine shows what one of them makes, its ingredients and modules. On a phone it opens with a tap.
- Zoomed in, machines show the real picture from the game instead of a blurred icon.

**Own blueprint**
- Blueprints with up to 5000 things can be pasted, before it was 1500.
- The drawing appears as soon as you paste, says what the program is doing, and while it searches how much smaller the best layout is so far.
- Improving starts at once: what was already counted is not counted again.

**The page**
- A greyed out field or button says why it cannot be used, and what to change first lights up.
- With animations turned off nothing flickers any more.
- Error messages are red and appear right beside the field or the controls, not only in the line at the bottom. The wrong entry is marked.
- "Copy" looks the same everywhere, and testing in the game has one name: "Measure in Factorio".
- Solar plants start with ready 50×50 blocks. A plant for a power of your own is a small switch below them.
- Plain words replaced jargon. New texts come in English and Polish first; the other languages show English there.
- The buttons of the view no longer cover the drawing, and on a phone the note that Factorio was not found is gone.

## [1.5.7]
**Aquilo**
- A whole production line now comes as a blueprint book with one heated page for every step. You join the pages with belts and pipes, and your own heat pipe.
- Each page says what it takes and from which page, what it gives, and how much heat it needs. What cannot be made on Aquilo is listed as something to bring.
- Heated layouts for most things you can make there, not just six. A new setting, "Aquilo heating", turns them on or off.

**Production line**
- New source: Fulgora. The factory takes what recyclers make from scrap, heavy oil from the sea and water from the ice.
- Lamps are on by default, and two fields in the settings now say what they do.

**Mall**
- Each tier of a building or module (assembler 1, 2, 3) stands next to the one before and takes it straight from its chest.
- Ingredients are listed from plates to the most advanced parts.

**Power plants**
- No more flash of a strange drawing when you click quickly through the kinds of plants.
- The fuel added to Gleba's surplus says when it is taken: only when a tower is colder than 800 degrees.
- Fusion plants say how much cold fluoroketone to pour in, and where. You need it once, and far less than we said before.

**Page**
- On a phone the panel with the result scrolls as one, and notes are not cut any more.
- "Report a problem" works again. In 1.5.6 it closed the options and opened nothing.
- Many fixes on phones: one finger scrolls the page and two move the drawing (mall, own blueprint, power plants, platform), scrolling no longer changes the sources of a mall, and no list or window leaves the screen.

## [1.5.6]
**Space platform**
- New mode: a platform over Nauvis that makes 45 or 75 space science a minute from asteroid chunks, with the list of materials and rocket launches. Measured in the game.

**Power plants**
- New: heating towers burn what Gleba has too much of. Enter what is left over a second, bring it mixed on one belt, and add fuel when there is too little.
- Nuclear and heating plants are symmetric, and a bar shows how well a size uses its reactors.
- Full belts of solid fuel take less space.
- The list of fuels for steam plants is shorter: wood, coal, solid, rocket and nuclear fuel (carbon and seeds are gone). Each belt says how big a row it allows.
- Rows of boilers can be five times longer. All the water comes in at the start and pumps push it on. Steam plants go up to 2000 MW.
- The calculator for lightning on Fulgora is simpler and works both ways: from power to accumulators and from accumulators to power, up to 20,000 MW.

**Mall**
- The space list has the 7 products a platform needs, instead of 21.
- Malls with belts fill much faster: three colours of belts in 13 minutes instead of 31, and the time shown is closer to the game.
- 17 more things, such as turbo belts, concrete, tesla and railgun weapons and fusion. Each has a station of its own, and robots bring the ingredients. The ready list "Late game" adds them all.
- Things you can make only on Vulcanus, Fulgora or Aquilo have one page of the book for each planet.
- The mall is always built of blocks; the choice of a long strip is gone.
- Long lists are built up to five times faster, and a counter shows how it goes.

**Page**
- The link to your settings now works for the mall, the power plants and the space platform too.
- New page "How it works": from a wish to a tested blueprint.
- The tips are new: 17 short ones, each opened from the field it is about.
- Keyboard shortcuts moved to the options.
- Pictures of planets, and the version is shown on phones too.

## [1.5.5]
**Power plants**
- New: full belts of solid fuel from light oil. Choose the colour and the number of belts.
- Steam plants burn wood, coal, carbon, seeds, solid fuel, rocket fuel or nuclear fuel.
- One click gives the longest row of boilers your belt and fuel can feed.
- Lightning on Fulgora is now a calculator: how many accumulators and rods or collectors your load needs, with the luck of the storms counted in, and one piece to paste many times.
- Nuclear, fusion and heating plants get enough exchangers, turbines and generators for all the power of their reactors, and show one step down and up.
- A sign shows that a big plant is still being drawn.

**Mall**
- New ready list: Space, with 21 products for rockets and platforms.

**AI assistants**
- New download: an extension that Claude Desktop installs with a double click. No Python needed.

**Page**
- Lists of belts, fuels, planets and modules show pictures.
- Two new tips: where solar power pays, and why fusion reactors stand like bricks.
- The mode "First base" is gone.

## [1.5.4]
More power plants, crushers for space platforms, and solid fuel straight from oil.

**Power plants**
- New: heating towers, 40 to 500 MW on coal, solid fuel or rocket fuel.
- New: lightning on Fulgora, 1 to 200 MW day and night, with rods or collectors.
- Choose a steam plant on solid fuel and get a second blueprint that makes that fuel from light oil: any belt, modules, with or without beacons.
- It has its own small power plant on a separate network, so a power shortage elsewhere cannot stop the fuel.
- Chests keep a stock for 5 to 30 minutes. They give it back even when there is no power.

**First base**
- New: a row of crushers for a space platform. Choose the kind of asteroid and how much iron ore, carbon or ice a second. Chunks that come back are crushed again.
- New: solid fuel straight from crude oil, up to 45 a second. All three oils are used up, so nothing clogs.
- All of this was run in Factorio 2.1 and gave what the plan says.

**Your own blueprints**
- Blueprints with a rocket silo can now be read.

**Page**
- Four new tips: when scrap jams, a stock without circuits, which fuel to choose, and why one lane of a belt fills first.
- The Parameters window has two even columns. On a phone, nothing is cut off any more.

**Fixes**
- Layouts with other modules can be saved.
- The mall test counts what lies in the chest correctly for recipes that give several items.
- The power of beacons takes their quality into account.

## [1.5.3]
Scrap recycling on Fulgora.

- New kind under "First base": say how much scrap a second (5 to 60) and choose what you want to keep. Each chosen thing leaves on its own belt, everything else is destroyed inside, and lightning rods are included.
- A full belt does not stop it. The one exception is holmium ore, which is never destroyed: when its belt is full, the block waits.
- Run on Fulgora in Factorio 2.1 with every belt left full in turn. It needs power from outside, bulk inserters with the capacity research of red and green science, and above 45 a second turbo belts.

## [1.5.2]
A faster start in the browser, a better page on phones, and many fixes.

**In the browser**
- The page opens almost at once. You can choose what to build while the program loads in the background.
- On a phone the first window scrolls, the drawing of a power plant is above the settings instead of below them, and the product list no longer opens the keyboard.

**Steam power**
- Choose the longest row of boilers. The limit is what the fuel belt can feed at full load.
- New tips: why a long row of boilers fails only at full load, and how a power shortage feeds itself.
- Solar power has a tip with proportions and where panels are worth it.

**Fixes**
- "No beacons" now really means no beacons.
- Stop is quick while pieces of a factory are being laid out.
- Pasted blueprints: switches that are off, filters of inserters and chests are read correctly in more cases.
- More than 40 smaller mistakes found by a full review of the code, and more than 100 corrected words in six languages.

## [1.5.1]
Your first base, solar fields for four planets, agricultural science, and heated layouts for Aquilo. (There is no 1.5.0: the page showed that number for a few hours before 1.4.2.)

**First base**
- New mode for the start of the game: a mine for the rate you want, laboratories for up to four kinds of science packs, or a whole starter kit with mines, steam power, furnaces, red science and laboratories.
- Nothing in it needs splitters or underground belts. Whole kits were run in Factorio 2.1 on their own power plant and made the plan.
- New stage of the game, before Logistics: production lines from plain belts only.

**Solar power**
- Choose Nauvis, Vulcanus, Gleba or Fulgora and get the mix of panels and accumulators that planet needs. On Fulgora lightning rods guard the field.
- New square blocks with 1, 4 or 9 roboports. Copies snap to the grid of the map and join, both power and robots.

**Gleba and Aquilo**
- Agricultural science from bioflux and water: the block breeds its own pentapod eggs and burns the spare ones. It needs its bioflux, water and power all the time: about 15 minutes without them and eggs hatch.
- Aquilo: rows with heat pipes for cryogenic science, fluoroketone (hot and cold), lithium, lithium plates and rocket fuel. This is the last step only, ingredients come from outside. Run on the planet itself, nothing froze.

**On the page**
- Tests in Factorio show how many seconds they have run and about how many are left (desktop version).
- Number fields understand 5k, 1.5M, 5 GW and simple sums.

**AI assistants (MCP)**
- New tool `design_first_base`; `design_power_plant` takes a planet and a block with roboports.

**Fixes**
- A block that is turned keeps its power wires.

## [1.4.3]

**Power plants**
- Nuclear is one long block with the best neighbour bonus instead of several small ones, up to 20 GW. 5 GW takes 34 reactors instead of 40.
- Steam: choose the fuel belt; a faster one makes longer blocks. Every boiler always has two engines.
- Fusion is one block too, up to 20 GW, with reactors set like bricks for a much better neighbour bonus: 5 GW takes 12 reactors instead of 20.
- Every kind and size was run in real Factorio 2.1 again.
- The drawing shows machines undistorted and heat pipes as real pipes. Water says how many offshore pumps it takes.

## [1.4.2]
Power plants, roboports, molten metal on any planet, three-product refineries, and a new look. (The page showed this work as 1.5.0 for a short time; 1.4.2 is newer.)

**A new look**
- The page now looks like the windows of Factorio: warm steel, sunken fields, a green Start. Text and edges are easier to see, and buttons on a phone are bigger.

**Power plants**
- New mode on the start page: choose steam, solar, nuclear or fusion and the megawatts you need, and get the whole plant as one blueprint.
- Every kind was run in real Factorio 2.1 under full load and gave at least 99% of the planned power.

**Roboports**
- New **Roboports** option (off by default): adds powered roboports joined into one network. If there is no free place inside, the layout grows by one strip.

**Molten metal away from Vulcanus**
- New preset **Nauvis Molten Bus**: molten iron and copper from pipes, with ordinary water and oil.
- Ore can also be melted with calcite inside the factory. The program no longer says such a factory can stand only on Vulcanus.

**AI assistants (MCP)**
- New tool `design_power_plant`, and new fields for metal sources, roboports and lamps.

**3-product oil refinery (`advanced-oil-processing`)**
- Advanced oil processing is now unlocked and built with a dedicated row layout: water and crude oil on the left, heavy oil, light oil and petroleum gas on three separate lines on the right, with optional modules and beacons.
- Verified in real Factorio 2.1 at 50/s and 200/s with and without beacons (100%+ of planned rate, zero fluid mixing).

**Lamps & UI**
- New **Lamps in free tiles** option (off by default): places small lamps in free powered 1×1 tiles inside the factory without increasing its area or blocking inputs/outputs.
- Translated into all 8 languages and hardened mall live status rendering without `innerHTML`.

**Browser version fix**
- Fixed a startup error in the browser edition (`cannot import name 'sentinel' from 'typing_extensions'`) with Pyodide and `anyio 4.16`.

**Simulator, "Your own blueprint" & MCP**
- Catalyst (`ignored_by_productivity`) support now applies to all recipes in the simulator, and inserters sharing the same belt tile take turns fairly.
- Improved accuracy in "Your own blueprint" (mirrored fluidboxes, substation-only layouts, mixed machine tiers, and configurable research level) and fixed `beacon_strategy=none` in searches.
- MCP server now supports `design_mall`, technology-stage filtering (`tech_stage` / `researched`), and splitting large blueprints into `max_entities` chunks.

**Fixes**
- Small factories that made a little too little now get the extra machine they need.

## [1.4.1]
A maintenance release with fixes for the browser page, FactorioLab imports, MCP, and reliability.

**The page and browser version**
- **Faster repeat visits in the browser:** the service worker now keeps versioned program files and icons in the browser's cache across visits, and worker scripts are versioned with each release.
- **Rockets per minute:** when designing rocket parts, you can now enter the rate in rockets/min (50 parts per rocket).
- **Materials list in Details:** every layout now shows a "To build" list of buildings, belts, inserters and modules with counts and icons.
- **FactorioLab imports:** Space Age 2.1 exports (`2x1`/`2q1`/`2.1`) are no longer treated as mods, and planet/flight entries are recognized as space. Tested on a real export from FactorioLab.
- **Translations:** item and machine names in the production diagram, stages table and inputs summary now use your chosen language instead of internal English IDs.
- Fixed: "Your own blueprint" settings are now saved between visits, loading a saved layout restores the chosen furnace, editing saved layouts from GitHub Pages works over CORS (`PATCH`), and switching languages updates all modes reliably.

**MCP and desktop reliability**
- `plan_factory` now counts stone and steel furnaces accurately (including coal), and `design_blueprint` with `verify_in_game=false` strictly uses the simulator without launching Factorio.
- Fixed UTF-8 subprocess decoding on Windows, `cells_dir` isolation on the local HTTP API, and reproducible seeds in cell search.
- Added Kovarex, uranium processing, coal liquefaction and rocket silo to the benchmark suite (`benchmarks/suite/tasks.json`), plus automated WebAssembly simulator checks in the GitHub Pages workflow.

## [1.4.0]
This version is for new players, and it goes all the way to the rocket.

**Furnaces** (iron plates, copper plates, steel plates, stone bricks)
- Pick stone, steel or electric furnaces. You get full rows that stand one under another: paste the same row below for more.
- Coal comes in once, at the top left, and runs through every row. One yellow belt of coal feeds 27 rows of stone furnaces.
- Every furnace and product was built in the game as 1 and as 5 pasted rows, and stopped and started again: 5 rows of stone furnaces make 37.57 iron plates/s, planned 37.5.
- Rows are always full, so you can get more than you asked for. The page says how much.

**Uranium**
- **Kovarex enrichment that feeds itself.** Only uranium-238 comes in, uranium-235 goes round inside, and only the surplus leaves. You put 80 uranium-235 into every centrifuge by hand, once; the page and the blueprint say so. Asked for 1/s, the game made 0.992/s.
- Uranium processing with both products on their own belts, nuclear fuel, and reprocessing of used fuel cells.
- **Coal liquefaction** feeds itself with heavy oil in the same way: fill the tank once.

**Rocket silo**
- From ready ingredients, or a whole factory from plates. The rate is rocket parts; a rocket takes 50.
- The plan knows that a launch takes time: one normal silo makes at most about 1.86 parts/s, whatever beacons you add.
- With beacons, 1 part/s from plates came out at 1.03 to 1.04/s in the game, 3/s at 3.03/s. Rockets have to be launched, or the silo stops. Cargo is not handled.

**The page**
- **A link to your settings:** one button copies it, and whoever opens it gets the same settings. Nothing starts by itself.
- **Report a problem:** opens a filled-in issue on GitHub. You read it and send it yourself, the page sends nothing.
- **From FactorioLab:** paste its CSV and pick one product; rate, machine, belt and modules are filled in. This was made from FactorioLab's own code and not yet tried on many real files, so tell me if yours is not read.

**Your own blueprint**
- It also reads recyclers, labs, biolabs, crushers and Kovarex loops: 2029 of the same 3367 blueprints instead of 1880. Crushers were not checked in the game.
- The count is **not** more exact than in 1.3: in a newly drawn sample 35 of 51 are within 5% of the game. Check the result before you build a lot of it.
- A filter with a thing from a mod is refused now, because the game does not place that part.

**Smaller things**
- Utility science with beacons takes about 895 tiles on average instead of 1040.
- Very small rates can be asked for (down to 0.0005/s), as uranium needs them.
- For AI agents: an MCP server, so that Claude and others can plan, design and check blueprints on your computer (only from the code, see `docs/mcp.md`).

**Not there yet**
- Silos in your own blueprint, and cargo for rockets.
- A big rocket factory without beacons varies a lot in size: the same 1 part/s gave 3355 to 5698 tiles. Let it search longer, or allow beacons.
- Things that hatch (biolabs, productivity module 3), loops that raise quality, space platforms.

## [1.3.0]
This version is about blueprints you already have.

**Paste your own blueprint** (the third mode on the first screen)
- The page says what it makes per second, what holds it back, what comes in and how busy the machines are.
- **Smaller:** the same rate on fewer tiles. Machines, modules and inserters stay the same, only places and belts change. Entries keep their tiles, the exit keeps its line. Examples from Factorio Prints, before and after measured in the game: chemical science 392 to 308 tiles, green circuits 364 to 312.
- **More production:** the same places, better parts. You say which belts, inserters, assembling machines and modules you have and whether beacons may be added; it changes only what helps and lists every change, with the power it takes.
- **Most blueprints have something besides machines and belts**, so it reads roboports, chests, circuit wires, combinators, furnaces, tanks, pumps, mirrored machines, better quality, several products, names from Factorio 1.1 and blueprints with parameters (it asks what they should make).
- What lies on each belt is not written in a blueprint, so the program works it out. If it guessed wrong, you can set it.
- **How far to trust it.** Of 3367 blueprints from Factorio Prints (up to 1500 things each) it reads 1880, a bit more than half. I drew 60 of those by lot: 58 could be measured in Factorio and 47 make something. For 36 of the 47 the count is within 5% of the game, for the other 11 it can be far off. Check the result in your game before you build a lot of it. The desktop version measures before and after in your own Factorio.
- Not read yet: trains, recyclers, centrifuges, crushers, labs, rocket silos, and recipes from mods. The page says why.

**More of Gleba**
- 11 more recipes: nutrients from yumako mash, spoilage and fish, rocket fuel from jelly, biolubricant, biosulfur, burnt spoilage, both artificial soils, copper and iron bacteria. Each was measured in the game, also after a standstill. That makes 21.

**Big factories**
- Entries lie next to each other now, one row each. Before, every second row was empty. In 128 factories built both ways the area is 9% smaller on average.

**The page**
- It works on a phone, also lying down.
- The first visit asks what you already have in the game.
- It says on which planet a factory can stand, and offers only sources that work there.
- A second tab no longer wipes the settings of the first one.
- Malls: every chest gets filled, the page says what to bring each second, and the time until full is much nearer the game.

**Fixed**
- I went through every recipe in the game. With the main bus 257 of 261 worked; what I found on the way is fixed: factories with lava and stone made 0/s, nutrients searched forever, very small rates gave an error.
- Basic oil processing was joined at the wrong openings of the refinery, so sulfur and coal chains could make 0/s.
- Quality modules in the middle of a factory stopped it. They stand only in the last stage now.
- The power pole you pick is the only one used.
- A layout that misses its rate says so and is listed last.

**Not there yet**
- Things that hatch (biolabs, productivity module 3), and malls with things that spoil.
- Loops that raise quality, and space platforms.

## [1.2.0]
This version is mostly an answer to what people wrote on Reddit.

**"Too many input belts, this would fit on fewer"**
- Copies share their belts now. A factory made of several copies used to ask for a belt of iron, one of copper and an exit for every copy. Green circuits at 45/s: 1.1 showed 559 tiles with 12 belts in and out, 1.2 shows 644 tiles with 3: two in, each with iron on one lane and copper on the other, and one out. The 559 are still in the list.
- The program counts every belt beyond what the amounts need as a cost, so layouts with fewer belts go to the top of the list. Fewer belts can cost some tiles: green circuits at 90/s and batteries got 7% bigger and need two belts fewer.
- Not every layout can be joined yet: in the 12 test tasks 6 belts too many became 2.

**"I will not download an .exe"**
- Since 1.1 the whole program runs in your browser. It is not a cloud service: your own computer does the work, there is no account and nothing is sent anywhere.
- **It uses your whole processor now.** I wrote that 1.1 does, and it did not: the page searched on one thread. Now it takes half of your threads at first, and you can set it up to all of them.
- What was still missing was a real check of the layouts, because a browser cannot start Factorio. This version adds it:

**You no longer need the game to check a layout**
- A simulator works every layout through tick by tick: belts, inserters, machines, fluids, spoilage. The page says "checked by the simulator" with the rate, or "too slow in the simulator".
- How far to trust it: I compared it with 1017 layouts measured in Factorio, about half of them broken on purpose. On the 308 kept aside for the final check it said "works" 153 times and was wrong once.
- It is written for this program, from recordings of what the game does. The idea of a tick by tick simulator compared with the game is not new: see [clock-generator](https://github.com/abucnasty/clock-generator) by abucnasty.
- The desktop version still runs the finished layouts in your own Factorio, if you want that. It starts the game less often: 23 times instead of 64 in 12 test tasks.

**"Show something harder than green circuits"**
- **Gleba, first part: 10 recipes with things that spoil**, among them bioflux, carbon fiber, bioplastic, yumako and jellynut processing. Spoilage leaves on its own belt, nutrients come in from outside and the page says how many. Each recipe was also stopped in the game until things rotted, to see that it comes back to its rate.
- **Aquilo**: fusion reactors and generators, cryogenic plants and cryogenic science work. From the raw materials of Vulcanus they made 0/s before.
- **Machines of any size**: foundries, electromagnetic plants and cryogenic plants get rows of their own, not only the shapes made for 3×3 machines. With the default machines, 235 of 251 recipes get a shape that passes the program's checks, before it was 184.
- **A warning about planets**: a fusion reactor (Aquilo only) made from lava (Vulcanus only) cannot be built anywhere. The page says so and offers sources that fit, with one click.

**Smaller layouts**
12 fixed tasks, both versions with one minute and 4 threads, the layout the program shows first. All 24 layouts were built in Factorio and reach their rate. Eight are smaller, one is the same, three are bigger; two of the bigger ones need two belts fewer for it. It was one run per task, and the same version can differ by several percent between runs.

| Tiles | 1.1.0 | 1.2.0 | Change |
|---|---|---|---|
| Blue circuits, 2/s | 273 | 170 | -38% |
| Red circuits in Space Age machines, 10/s | 448 | 336 | -25% |
| Logistic science, 1/s | 378 | 320 | -15% |
| Chemical science, 1/s | 340 | 300 | -12% |
| Utility science, 1/s | 520 | 468 | -10% |
| Red circuits, 5/s | 384 | 351 | -9% |
| Low density structures, 3/s | 320 | 297 | -7% |
| Engines, 1/s | 308 | 294 | -5% |
| Green circuits, 30/s, no beacons | 990 | 990 | same |
| Plastic, 20/s | 204 | 208 | +2% |
| Green circuits, 90/s | 795 | 848 | +7% |
| Batteries, 15/s | 429 | 460 | +7% |

**Fixed**
- A belt that carries two things, one on each lane, showed the picture of only one of them. Now it shows both, and the description of the blueprint says it too.
- The plan used a recipe that works only on Vulcanus for products of Aquilo (that was the 0/s above).
- Leftover stone or ammonia had no way out, filled its belt or pipe and stopped the factory. It has its own exit now.
- The second fluid of a cryogenic plant came to an inlet the machine does not use for it.
- Two different things could end up on one lane when belts were shortened.
- Yumako and jellynut seeds were counted as certain; the chance is 2%.

**Not there yet**
- Things that hatch (biolabs, productivity module 3), and malls with things that spoil.
- Things from biochambers come in from outside; the factory does not make them itself.
- The simulator does not know pumps, storage tanks or a lack of power; it says "not checked" instead of guessing.
- Loops that raise quality, and space platforms.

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
