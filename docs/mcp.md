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
| `plan_factory` | etapy, liczba maszyn, wejścia; od razu |
| `design_blueprint` | zaczyna szukanie, oddaje `job_id` |
| `design_status` | postęp, najlepszy wynik, na końcu blueprint, lista materiałów i miejsca wejść |
| `stop_design` | przerywa zadanie |
| `check_blueprint` | co robi cudzy blueprint, ile na sekundę, co go ogranicza |
| `improve_blueprint` | mniejszy albo szybszy |
| `find_recipes` | nazwy receptur i co nie jest obsługiwane, z powodem |

Każdy wynik mówi w polu `rate_source`, skąd jest tempo: `game` (prawdziwa gra) albo `simulator`.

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
- Domyślne ustawienia są z końca gry (turbo taśmy, moduły 3, beacony). Agent ma je dopasować do tego, co masz.
- Nie ma jeszcze: układów pod wymiary wolnego terenu, księgi z bardzo dużej fabryki, mallu, stawiania w grze.
- `check_blueprint` zgaduje, co leży na taśmach wejściowych; przy złym zgadnięciu agent może to podać w `entries`.

## English

This MCP server lets an agent (Claude Code, Claude Desktop and others) plan, design, check and improve blueprints on your computer. Nothing goes to the network, it costs nothing, and the app's saves and settings are not touched. The tools take only numbers, names and blueprint text, never file paths.

### You need
- Blueprint Studio from source, with the engine and simulator built (`rust_vlsi`, `rust_sim`: `cargo build --release`).
- The Python environment the app runs on.
- Factorio 2.1 + Space Age is optional. Without it (or with `--no-game`) every rate comes from the simulator.

### Tools
`plan_factory` (stages, machines, inputs; instant), `design_blueprint` (starts a search, returns `job_id`), `design_status` (progress, best result, at the end the blueprint, materials and where inputs come in), `stop_design`, `check_blueprint` (what an existing blueprint does and what limits it), `improve_blueprint` (smaller or faster), `find_recipes` (names, and what is unsupported and why). Every result says in `rate_source` whether a rate is from the `game` or the `simulator`.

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
- Defaults are end game (turbo belts, tier 3 modules, beacons); the agent has to set what the player has.
- Not yet: fitting a given free area, books for very big factories, the mall, building in the game.
- `check_blueprint` guesses what lies on entry belts; a wrong guess can be corrected with `entries`.

### Protocol
JSON-RPC 2.0 over stdio, hand written, no extra dependency. Versions with `initialize`: 2024-11-05, 2025-06-18, 2025-11-25; per request: 2026-07-28 (`server/discover`). Code: `src/bp_studio/mcp_server.py` (protocol), `src/bp_studio/mcp_tools.py` (tools). Tests: `tests/test_mcp.py`.
