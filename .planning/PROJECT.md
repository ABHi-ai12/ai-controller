# AI Controller (`ai-controller`)

## Goal
A unified, safety-gated Windows Desktop AI Controller MCP server in `C:\Users\abhin\Downloads\ai-controller` built with Python 3.14, combining:
- **CursorTouch/Windows-MCP** (UIA tree, screenshots, mouse/keyboard input, app/window control, clipboard, PowerShell, filesystem, process, registry).
- **Freefall** safety & speed primitives (dry-run mode, double-`Esc` emergency kill switch, sensitive-action confirmation gate, single-agent `acting.lock`, <1ms instant command grammar).
- **Wispr Flow** compatibility (voice-dictated / scratchpad commands routed into `InstantCommand` via Antigravity).
- **Antigravity MCP integration** registered in `C:\Users\abhin\.gemini\antigravity\mcp_config.json`.

## Design Constraints
- `/gravitas`: Ground before mutating, stay in scope, executable evidence (`VERDICT: PASS` / `FAIL`).
- `/ponytail` (`full`): Minimum that works; reuse `Windows-MCP` and Python stdlib (`ctypes`, `msvcrt`, `re`, `threading`) without duplicating engines. Mark deliberate ceilings with `ponytail:` comments.
