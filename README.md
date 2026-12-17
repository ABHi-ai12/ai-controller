# AI Controller (`ai-controller`)

Unified Windows Desktop AI Controller MCP server combining:
- **CursorTouch/Windows-MCP** — Windows UI Automation tree, screenshots, mouse/keyboard input, app launch/switch, clipboard, PowerShell, filesystem, process, and registry tools.
- **Freefall** safety & speed primitives — `dry_run` preview mode, double-`Esc` emergency kill switch, sensitive-action confirmation gate, Windows `acting.lock`, and `<1ms` `InstantCommand` grammar.
- **Wispr Flow + Antigravity** — voice/dictated commands from Wispr Flow or Antigravity chat can run directly through `InstantCommand` or the full desktop toolset.

## Project Layout

```text
C:\Users\abhin\Downloads\ai-controller\
├── pyproject.toml
├── README.md
├── .planning\                 # GSD project, requirements, roadmap, plans, verification & UAT
├── src\ai_controller\
│   ├── __init__.py
│   ├── __main__.py            # Stdio MCP entrypoint + KillSwitch lifecycle
│   ├── safety.py              # KillSwitch (Esc+Esc), acting_lock (msvcrt), SafetyGate
│   ├── instant.py             # Freefall-style instant command parser
│   └── server.py              # Unified FastMCP server + SafetyMiddleware
└── tests\
    └── test_ai_controller.py
```

## Safety & Emergency Controls

- **Emergency Stop (`Esc` x2):** Pressing `Esc` twice within 1.0 second halts all mutating desktop/system tools until `ControllerSafety(action="reset_killswitch")` is called.
- **Dry-Run Mode:** Call `ControllerSafety(action="set_dry_run", dry_run=True)` or start with `--dry-run` to preview planned actions without injecting OS input.
- **Sensitive Action Gate:** Destructive/irreversible patterns (deleting files, registry writes, process kills, sending/submitting/paying) require `SafePreflight(..., confirm=True)` or `InstantCommand(..., confirm=True)`.
- **Hard-Deny Rules:** Piped remote script execution (`curl | sh`, `iex`), disk `format`, `bcdedit`, and recursive root deletes are blocked.

## Run & Test

```powershell
# Run unit & MCP integration tests
.\.venv\Scripts\python.exe -m pytest -v

# Start MCP stdio server
.\.venv\Scripts\python.exe -m ai_controller

# Start in dry-run mode
.\.venv\Scripts\python.exe -m ai_controller --dry-run
```
