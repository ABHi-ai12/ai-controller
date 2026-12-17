# Phase 1 UAT (`01-UAT.md`)

| # | Deliverable | Expected Behavior | Automated / Observed Status |
|---|---|---|---|
| 1 | Python 3.14 `.venv` & `ai-controller` package | `ai_controller` & `windows_mcp` importable in Python 3.14 | PASS (`pytest` + live server) |
| 2 | 24-tool MCP surface | `tools/list` exposes all 21 Windows-MCP tools + `ControllerSafety`, `SafePreflight`, `InstantCommand` | PASS (`tools_count: 24`) |
| 3 | Freefall `KillSwitch` + `SafetyGate` | Double-`Esc` stops mutating calls; dangerous shell commands denied; sensitive actions require confirm; `dry_run` previews | PASS (unit + middleware + `SafePreflight` RPC) |
| 4 | Antigravity MCP registration | `C:\Users\abhin\.gemini\antigravity\mcp_config.json` includes `"ai-controller"` alongside `notebooks` & `visualization` | PASS (parsed & invoked directly) |
| 5 | Live Windows desktop probe | `DisplayInventory` reads real Windows display metadata over stdio MCP | PASS (`2880x1800` `DISPLAY1`) |
