# MCP: Blueprint Studio dla agentów AI / for AI agents

[Polski](#polski) | [English](#english)

## Polski

Serwer MCP pozwala agentowi (Claude Code, Claude Desktop i inne) zaplanować, zaprojektować, sprawdzić i ulepszyć blueprint na Twoim komputerze. Nic nie wychodzi do sieci, nic nie kosztuje, zapisy i ustawienia aplikacji zostają nietknięte. Agent nie widzi Twoich plików przez te narzędzia: przyjmują tylko liczby, nazwy i tekst blueprintu.

### Co trzeba mieć
- Blueprint Studio z kodu, ze zbudowanym silnikiem i symulatorem (`rust_vlsi`, `rust_sim`: `cargo build --release`).
- Python, na którym działa aplikacja (z venv).
- Factorio 2.1 + Space Age jest opcjonalne. Bez niego (lub z `--no-game`) wszystkie tempa są z symulatora.

### Narzędzia
| Narzędzie | Co robi |
|---|---|
| `plan_factory` | etapy, liczba maszyn, wejścia, szacunek materiałów i liczby elementów; od razu |
| `design_blueprint` | zaczyna szukanie, oddaje `job_id` |
| `design_mall` | zaczyna projekt malla: wiele przedmiotów, po jednej maszynie na każdy, oddaje `job_id` |
| `design_power_plant` | elektrownia na podane MW: parowa, słoneczna, jądrowa, fuzyjna, z wież grzewczych albo z piorunów; od razu, bez szukania |
| `design_platform` | platforma kosmiczna nad Nauvis, która robi naukę kosmiczną (45 albo 75 na minutę); od razu |
| `design_ship` | statek towarowy między dwiema planetami, 0–8 ładowni; od razu |
| `design_scrap_order` | tyle a tyle produktu na minutę ze złomu z Fulgory: pętla i liczby od razu, cała fabryka po ok. 150 s przez `design_status` |
| `design_status` | postęp, najlepszy wynik, na końcu blueprint, lista materiałów i miejsca wejść |
| `stop_design` | przerywa zadanie |
| `check_blueprint` | co robi cudzy blueprint, ile na sekundę, co go ogranicza |
| `improve_blueprint` | mniejszy albo szybszy |
| `find_recipes` | nazwy receptur i co nie jest obsługiwane, z powodem |

Każdy wynik mówi w polu `rate_source`, skąd jest tempo: `game` (prawdziwa gra) albo `simulator`.

### Tylko to, co już masz (`plan_factory`, `design_blueprint`)
| Pole | Co robi |
|---|---|
| `tech_stage` | etap gry: `start` (sama Automatyzacja, bez rozdzielaczy i taśm podziemnych), `early`, `green`, `blue`, `space`, `endgame`. Dobiera maszyny, taśmy, podajniki, słupy, moduły, beacony i premie z badań |
| `researched` | lista zbadanych technologii albo posiadanych przedmiotów. Dokładniejsza niż etap; gdy są oba pola, decyduje ta lista |
| `beacon_strategy`, `allow_belt_weaving`, `allow_long_inserters` | jawne przełączniki: beacony, przeplatanie taśm, długie podajniki |

- Zamówienie, które wymaga czegoś niezbadanego, jest odrzucane, a komunikat podaje brakującą technologię.
- Pola podane wprost (`belt`, `machines`...) mają pierwszeństwo przed sprzętem z etapu, ale też muszą być zbadane.
- Odpowiedź ma pole `gear`: z czego powstanie układ.
- Gdy każdy znaleziony układ zawiera coś niedozwolonego, `design_status` podaje `not_allowed` i ostrzeżenie. Takiego układu nie należy stawiać.

### Metal, lampy i roboporty (`plan_factory`, `design_blueprint`)
- `iron_source`, `copper_source`: skąd metal, np. `plates`, `molten` (gotowy z rury), `melt_ore` (ruda topiona z kalcytem na miejscu, na każdej planecie), `lava`, `ores`.
- `add_roboports`, `add_lamps`: dokładane do gotowego układu, domyślnie wyłączone.

### Elektrownia (`design_power_plant`)
- `kind` (`steam`, `solar`, `nuclear`, `fusion`, `heating`, `lightning`, `fuel`) i `megawatts`. Jądrowa, fuzyjna i z wież są zaokrąglane w górę do całych reaktorów (`next_sizes_mw`: stopień niżej i wyżej). `lightning` podaje w `needs`, ile akumulatorów i odgromników trzeba, a blueprint to jeden kawałek do wklejenia wiele razy. `fuel` to pełne taśmy paliwa stałego (`full_belts`). Słoneczna: `planet` (`nauvis`, `vulcanus`, `gleba`, `fulgora`) albo zamiast mocy `block` (1, 4 lub 9 roboportów w kwadratach 50×50). Opcjonalnie: `fuel` (parowa i wieże: węgiel, drewno, paliwo stałe, rakietowe, jądrowe i inne), `belt` (parowa: taśma na paliwo; szybsza daje dłuższe bloki), `roboports` (słoneczna), `max_entities`.
- `verify_in_game`: uruchamia elektrownię w Factorio pod pełnym obciążeniem i podaje zmierzone MW. Trwa do kilku minut.
- Moc fuzyjnej jest już po odjęciu tego, co zużywa sama elektrownia.

### Liczba elementów, paczki i wolny teren (`design_status`)
- `entities_total` to liczba elementów do postawienia. `materials` to lista zakupów bez modułów, a `modules` podaje moduły osobno. W `plan_factory` liczba elementów jest tylko szacunkiem (zakres w `entities_range`).
- `max_entities` (50–5000): większy blueprint przychodzi też w paczkach, w polu `chunks`. Każda ma `index`, `total`, `entities_count`, `offset`, `width`, `height`, `blueprint` i `materials`. `offset` to liczba pól od lewego górnego rogu całości do lewego górnego rogu paczki. Tunele nie są przecinane. Przewody między paczkami są w `wire_patch`, a gra i tak sama łączy sąsiednie słupy.
- `max_width`, `max_height`: najlepszy znaleziony układ, który się mieści. Gdy żaden się nie mieści, `fits_size` ma wartość `false`, a `size_note` podaje najmniejszy.

### Mall (`design_mall`)
- `products` (nazwy receptur), `preset` (gotowa lista) albo oba pola naraz.
- Opcjonalnie: `belt`, `inserter`, `machine`, `pole`, `chest`, `fill_minutes`, `search_sec`, `max_entities`.
- `add_to`: `job_id` malla, który już stoi. Odpowiedź to same nowe bloki, do postawienia przy jego wschodniej krawędzi.
- `design_status` podaje wymiary, liczbę maszyn, materiały, `entities_total`, co położyć na której taśmie (`inputs`), całość w `blueprint`, każdy blok osobno w `blocks` i paczki w `chunks`.
- `fill_minutes` to szacunek, a nie pomiar w grze. `tech_stage` tu nie działa: sprzęt trzeba podać samemu.

### Najprościej: Claude Desktop, gotowe rozszerzenie (Windows, od 1.5.5)
1. Pobierz `blueprint-studio-mcp-<wersja>-windows.mcpb` z [Releases](https://github.com/Mopigcraft/Blueprint-Studio/releases).
2. Kliknij plik dwa razy i potwierdź instalację w Claude Desktop. Python nie jest potrzebny.

Kto ma już wersję na komputer, może też wskazać innemu asystentowi polecenie `BlueprintStudio.exe mcp`.

### Claude Code (Windows)
W poniższym poleceniu podmień dwie ścieżki: do Pythona i do folderu Blueprint Studio. Wpisz je w PowerShell (jedna linia):

```powershell
claude mcp add --transport stdio --scope user --env PYTHONPATH=C:\sciezka\factorio-bp-studio\src blueprint-studio -- C:\sciezka\.venv\Scripts\python.exe -m bp_studio.mcp_server
```

Sprawdzenie: `claude mcp list` pokazuje `blueprint-studio` jako połączony. W nowej sesji napisz np. „zaprojektuj zielone układy 4 na sekundę, tylko żółte taśmy”. Usunięcie: `claude mcp remove blueprint-studio`.

### Claude Desktop (Windows)
1. Otwórz **Settings** (Ustawienia) w aplikacji.
2. Wejdź w zakładkę **Developer**.
3. Kliknij **Edit Config**. Otworzy się plik `claude_desktop_config.json`.
4. Wpisz (jeśli w pliku są już inne wpisy, dodaj tylko `blueprint-studio` wewnątrz `mcpServers`). W ścieżkach ukośniki są podwójne:

```json
{
  "mcpServers": {
    "blueprint-studio": {
      "command": "C:\\sciezka\\.venv\\Scripts\\python.exe",
      "args": ["-m", "bp_studio.mcp_server"],
      "env": { "PYTHONPATH": "C:\\sciezka\\factorio-bp-studio\\src" }
    }
  }
}
```

5. Zapisz, zamknij Claude całkowicie (także ikonę przy zegarze) i uruchom ponownie. Narzędzia widać przy polu wiadomości, w **Connectors**.

Gdy nie działa: logi są w `%APPDATA%\Claude\logs`, plik `mcp-server-blueprint-studio.log`.

### Opcje
- `--no-game`: nigdy nie uruchamia Factorio.
- `--threads N`: ile wątków może użyć szukanie (domyślnie 8, najwyżej 75% procesora). Dopisz do `args`.
- Zmienne `FACTORIO_EXE`, `BP_STUDIO_CELLS` działają jak w aplikacji.

### Ograniczenia
- Szukania idą po jednym; następne czekają w kolejce (najwyżej 5 niedokończonych zadań).
- Zadania i wyniki znikają po zamknięciu serwera. Blueprint trzeba odebrać wcześniej.
- Domyślne ustawienia są z końca gry (turbo taśmy, moduły 3, beacony). Agent ma podać `tech_stage` albo `researched`.
- `max_width` i `max_height` wybierają spośród znalezionych układów. Szukanie nie celuje w podane wymiary.
- Nie ma jeszcze: wyboru strony wejść i wyjść, stawiania w grze (plan: [etap1-most.md](etap1-most.md)).
- `check_blueprint` zgaduje, co leży na taśmach wejściowych; przy złym zgadnięciu agent może to podać w `entries`.

## English

This MCP server lets an agent (Claude Code, Claude Desktop and others) plan, design, check and improve blueprints on your computer. Nothing goes to the network, it costs nothing, and the app's saves and settings are not touched. The tools take only numbers, names and blueprint text, never file paths.

### The simple way: an extension for Claude Desktop (Windows, since 1.5.5)
Download `blueprint-studio-mcp-<version>-windows.mcpb` from [Releases](https://github.com/Mopigcraft/Blueprint-Studio/releases), double-click it and confirm in Claude Desktop. No Python needed. Other assistants can start `BlueprintStudio.exe mcp` from the desktop version. The rest of this page is for running from source.

### You need
- Blueprint Studio from source, with the engine and simulator built (`rust_vlsi`, `rust_sim`: `cargo build --release`).
- The Python environment the app runs on.
- Factorio 2.1 + Space Age is optional. Without it (or with `--no-game`) every rate comes from the simulator.

### Tools
`plan_factory` (stages, machines, inputs; instant), `design_blueprint` (starts a search, returns `job_id`), `design_mall` (many building items, one machine each; returns `job_id`), `design_power_plant` (a steam, solar, nuclear, fusion, heating tower or lightning plant for the megawatts you ask; instant), `design_platform` (a platform over Nauvis that makes space science; instant), `design_ship` (a cargo ship between two planets, 0 to 8 cargo bays; instant), `design_scrap_order` (so much of a product a minute from Fulgora scrap: the loop and the numbers at once, the whole factory after about 150 s through `design_status`), `design_status` (progress, best result, at the end the blueprint, materials and where inputs come in), `stop_design`, `check_blueprint` (what an existing blueprint does and what limits it), `improve_blueprint` (smaller or faster), `find_recipes` (names, and what is unsupported and why). Every result says in `rate_source` whether a rate is from the `game` or the `simulator`.

### Only what you have (`plan_factory`, `design_blueprint`)
| Field | What it does |
|---|---|
| `tech_stage` | stage of the game: `start` (Automation only, no splitters or undergrounds), `early`, `green`, `blue`, `space`, `endgame`. Picks machines, belts, inserters, poles, modules, beacons and research bonuses |
| `researched` | list of researched technologies or items you have. More exact than a stage; with both fields, this list decides |
| `beacon_strategy`, `allow_belt_weaving`, `allow_long_inserters` | explicit switches: beacons, belt weaving, long-handed inserters |

- An order that needs something not researched is refused, and the message names the missing technology.
- Fields you set yourself (`belt`, `machines`...) win over the gear of the stage, but have to be researched too.
- The answer has `gear`: what the layout will be made with.
- When every layout found has something that is not allowed, `design_status` gives `not_allowed` and a warning. Do not build such a layout.

### Metal, lamps and roboports (`plan_factory`, `design_blueprint`)
- `iron_source`, `copper_source`: where the metal comes from, for example `plates`, `molten` (ready, from a pipe), `melt_ore` (ore melted with calcite on site, on any planet), `lava`, `ores`.
- `add_roboports`, `add_lamps`: added to the finished layout, off by default.

### Power plant (`design_power_plant`)
- `kind` (`steam`, `solar`, `nuclear`, `fusion`, `heating`, `lightning`, `fuel`) and `megawatts`. Nuclear, fusion and heating towers are rounded up to whole reactors or towers of 40 MW (`next_sizes_mw`: one step down and up). Solar: `planet` (`nauvis`, `vulcanus`, `gleba`, `fulgora`), or `block` instead of megawatts (1, 4 or 9 roboports in squares of 50x50). Optional: `fuel` (steam: `wood`, `coal`, `solid-fuel`, `rocket-fuel` or `nuclear-fuel`; heating towers: no `wood`, but also `yumako-seed` and `jellynut-seed`), `belt` (steam: the belt for fuel; a faster one makes longer blocks), `roboports` (solar), `max_entities`.
- `verify_in_game`: runs the plant in Factorio under full load and gives the measured MW. Takes up to a few minutes.
- The power of a fusion plant is what is left after its own use.

### Entity count, pieces and free ground (`design_status`)
- `entities_total` is the number of things to place. `materials` is the shopping list without modules, `modules` lists those apart. In `plan_factory` the count is only an estimate (range in `entities_range`).
- `max_entities` (50–5000): a bigger blueprint also comes in pieces, in `chunks`. Each has `index`, `total`, `entities_count`, `offset`, `width`, `height`, `blueprint` and `materials`. `offset` counts tiles from the top left corner of the whole to the top left corner of the piece. Tunnels are never cut. Wires between pieces are in `wire_patch`; the game joins neighbouring poles by itself anyway.
- `max_width`, `max_height`: the best layout found that fits. When none does, `fits_size` is `false` and `size_note` names the smallest one.

### Mall (`design_mall`)
- `products` (recipe names), `preset` (a ready list), or both.
- Optional: `belt`, `inserter`, `machine`, `pole`, `chest`, `fill_minutes`, `search_sec`, `max_entities`.
- `add_to`: the `job_id` of a mall that stands. The answer is only the new blocks, to be put against its east edge.
- `design_status` gives size, number of machines, materials, `entities_total`, what to put on which belt (`inputs`), the whole in `blueprint`, every block in `blocks`, and pieces in `chunks`.
- `fill_minutes` is an estimate, not measured in the game. `tech_stage` does not work here: set the gear yourself.

### Claude Code on Windows
Replace the two paths (Python and the Blueprint Studio folder), then run in PowerShell, one line:

```powershell
claude mcp add --transport stdio --scope user --env PYTHONPATH=C:\path\factorio-bp-studio\src blueprint-studio -- C:\path\.venv\Scripts\python.exe -m bp_studio.mcp_server
```

Check with `claude mcp list`. Remove with `claude mcp remove blueprint-studio`.

### Claude Desktop on Windows
1. Open **Settings**.
2. Go to **Developer**.
3. Click **Edit Config**; `claude_desktop_config.json` opens.
4. Add (backslashes are doubled):

```json
{
  "mcpServers": {
    "blueprint-studio": {
      "command": "C:\\path\\.venv\\Scripts\\python.exe",
      "args": ["-m", "bp_studio.mcp_server"],
      "env": { "PYTHONPATH": "C:\\path\\factorio-bp-studio\\src" }
    }
  }
}
```

5. Save, quit Claude completely (also the tray icon) and start it again. Logs: `%APPDATA%\Claude\logs\mcp-server-blueprint-studio.log`.

### Options
`--no-game` never starts Factorio. `--threads N` sets the threads of a search (default 8, at most 75% of the processor). `FACTORIO_EXE` and `BP_STUDIO_CELLS` work as in the app.

### Limits
- Searches run one at a time, others wait (at most 5 unfinished jobs). Jobs are lost when the server ends.
- Defaults are end game (turbo belts, tier 3 modules, beacons); the agent has to give `tech_stage` or `researched`.
- `max_width` and `max_height` choose among the layouts found; the search does not aim at a size.
- Not yet: choosing the side of inputs and outputs, building in the game (plan, in Polish: [etap1-most.md](etap1-most.md)).
- `check_blueprint` guesses what lies on entry belts; a wrong guess can be corrected with `entries`.

### Protocol
JSON-RPC 2.0 over stdio, hand written, no extra dependency. Versions with `initialize`: 2024-11-05, 2025-06-18, 2025-11-25; per request: 2026-07-28 (`server/discover`). Code: `src/bp_studio/mcp_server.py` (protocol), `src/bp_studio/mcp_tools.py` (tools), `tech_filter.py` (research), `chunking.py` (pieces). Tests: `tests/test_mcp.py`, `tests/test_tech_filter.py`, `tests/test_chunking.py`.
