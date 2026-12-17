# Phase 3 Before/After Performance Benchmark (`03-BENCHMARK.md`)

Measured on live Windows desktop (`2880x1800` primary display, Python 3.14.0, `.venv`).

| Metric | Baseline (Before) | Optimized (After) | Improvement |
|---|---|---|---|
| `get_screenshot #2` (default full screen) | `176.2 ms` (`pillow`) | **`65.5 ms`** (`dxcam`) | **2.69× faster** |
| `get_state(full, vision=True)` | `4400.0 ms` (`497` nodes, `trunc=True`) | **`1084.9 ms`** (`130` nodes, `trunc=False`) | **4.06× faster, 0 truncation** |
| `get_state(full, vision=False)` | `3623.5 ms` (`497` nodes, `trunc=True`) | **`968.7 ms`** (`130` nodes, `trunc=False`) | **3.74× faster, 0 truncation** |
| `get_state(region, vision=True)` | `4033.9 ms` (`178` nodes) / `7442.7 ms` (`trunc=True`) | **`917.9 ms`** (`40` nodes, `trunc=False`) | **4.39×–8.11× faster, 0 truncation** |
| `capture_desktop_state` (region + annotation + PNG) | N/A | **`819.7 ms`** (`329,264` bytes) | End-to-end under 1s |
| `build_unicode_chunks` (`190` mixed EN+Hindi chars) | `~90 ms/char` (`SendKeys` loop) | **`1.90 ms`** (4 chunks) | Batch `SendInput` + UIPI check |
| Peak Bench RSS Memory | `339.0 MB` | **`311.3 MB`** | **-27.7 MB** |
| `idle_timeout_seconds` (`USER_CONTROL`) | `10.0 s` | **`2.0 s`** | **5× faster recovery** |
