# Phase 1 Research: `01-ai-controller-core`

## Grounded Findings (Observed in Session)
1. **Python 3.14:** Installed at `C:\Users\abhin\AppData\Local\Programs\Python\Python314\python.exe`.
2. **Windows-MCP (`C:\Users\abhin\.gemini\antigravity\scratch\Windows-MCP`):**
   - `requires-python = ">=3.14"`, uses `fastmcp>=3.0`, `comtypes`, `dxcam`, `pywin32`, `psutil`, `pillow`, `click`, etc.
   - `windows_mcp.__main__._build_mcp()` builds the `FastMCP` server with `Desktop`, `ControlCoordinator`, `PostHogAnalytics`, and `windows_mcp.tools.register_all(mcp, get_desktop=..., get_analytics=...)`.
   -Note: `_build_mcp()` uses module globals in `windows_mcp.__main__` (`desktop`, `analytics`, `screen_size`, `_mcp`) and attaches a FastMCP `lifespan` that initializes `Desktop()`, `ControlCoordinator`, and `WatchDog`.
   - Ponytail insight: Instead of re-implementing `Desktop` or `register_all`, we can call `windows_mcp.__main__._build_mcp()` (or import its `Desktop` + `register_all` / `_build_mcp()` directly) and register our extra `ai-controller` tools (`ControllerSafety`, `InstantCommand`, `SafePreflight`) onto that exact `FastMCP` instance!
3. **Freefall (`C:\Users\abhin\.gemini\antigravity\scratch\freefall`):**
   - `freefall/safety/killswitch.py`: pure 31-line `KillSwitch` class (`on_escape(t)` within `window_s=1.0`, `trigger(reason)`, `stopped`).
   - `freefall/safety/acting.py`: Windows `msvcrt.locking(..., LK_NBLCK, 1)` single-agent file lock.
   - `freefall/instant.py`: regex-based instant command grammar (`open`, `scroll`, `click`, `double click`, `right click`, `type`, `press`, `next/prev tab`, `zoom in/out`, `find`, `back`, `forward`, `reload`, `new tab`, `undo`).
   - `freefall/safety/gate.py`: deny dangerous shell patterns (`curl | sh`, `iex`, `Remove-Item -Recurse -Force` etc.) and require confirmation for risky words (`delete`, `send`, `pay`, `submit`, `remove`, `format`).
4. **Wispr Flow (`wispr-flow_wispr-flow`):**
   - Connected and working in Antigravity (`search_scratchpad_notes`, `search_meetings` returned valid JSON).
   - Dictated voice text / scratchpad instructions passed into Antigravity can invoke `InstantCommand` directly without extra OAuth/API duplication in `ai-controller`.
5. **Antigravity `mcp_config.json` (`C:\Users\abhin\.gemini\antigravity\mcp_config.json`):**
   - Currently contains `notebooks` and `visualization` under `"mcpServers"`. We will preserve both and add `"ai-controller"`.
