# Requirements

- **REQ-01 (Python 3.14 Env):** Project runs in `C:\Users\abhin\Downloads\ai-controller\.venv` using Python 3.14 with `windows-mcp` installed.
- **REQ-02 (Windows-MCP Core Tools):** Exposes all `Windows-MCP` tools (`Snapshot`, `Click`, `Type`, `Shortcut`, `Scroll`, `Move`, `App`, `Shell`, `Clipboard`, `FileSystem`, `Process`, `Registry`, `ControlStatus`, etc.) through one unified `FastMCP` server (`ai-controller`).
- **REQ-03 (Freefall Safety Gate):** `SafetyGate` supports `dry_run` mode (default configurable; previews actions without injecting OS input) and blocks/requires `confirm=True` for sensitive actions (`delete`, `send`, `pay`, `submit`, destructive shell commands).
- **REQ-04 (Double-Esc Kill Switch):** `KillSwitch` triggers when `Esc` is pressed twice within 1.0s (via `ctypes.windll.user32.GetAsyncKeyState` watcher or explicit `on_escape` call), halting `InstantCommand` / gated execution until reset.
- **REQ-05 (Acting Lock):** Single-agent `msvcrt.locking` lock (`~/.ai-controller/acting.lock`) prevents concurrent live automation runs from colliding.
- **REQ-06 (Instant Command Grammar):** `parse_instant_command()` parses natural voice/dictated commands (`open <app>`, `scroll up|down [N]`, `click`, `double click`, `right click`, `type <text>`, `press <chord>`, `next tab`, `previous tab`, `zoom in|out`, `find`, `back`, `forward`, `reload`, `new tab`, `undo`) and `InstantCommand` executes or dry-runs them cleanly.
- **REQ-07 (Antigravity MCP Wiring):** Registered as `"ai-controller"` in `C:\Users\abhin\.gemini\antigravity\mcp_config.json` without breaking existing servers (`notebooks`, `visualization`).
- **REQ-08 (Verified Evidence):** Unit tests (`pytest`) + live MCP stdio protocol handshake (`initialize` + `tools/list` + `ControllerSafety` / `InstantCommand` dry-run call) pass after final edit.
