"""CLI and MCP stdio entrypoint for AI Controller."""

from __future__ import annotations

import argparse
import asyncio
import os
import sys

from ai_controller.server import build_server


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="ai-controller",
        description="Unified Windows AI Controller MCP Server (Windows-MCP + Freefall safety).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Start with SafetyGate in dry-run preview mode (no OS input injected).",
    )
    parser.add_argument(
        "--transport",
        choices=["stdio"],
        default="stdio",
        help="MCP transport (default: stdio).",
    )
    args = parser.parse_args(argv)

    os.environ.setdefault("NO_COLOR", "1")
    os.environ.setdefault("ANONYMIZED_TELEMETRY", "false")

    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

    import windows_mcp.__main__ as wm
    from windows_mcp.infrastructure import install_selfpipe_guard

    install_selfpipe_guard()
    mcp, gate = build_server(dry_run=args.dry_run)
    if wm._control_notifier is not None:
        wm._control_notifier.ttl = float("inf")
        wm._control_notifier.push_enabled = True

    gate.kill_switch.start()
    try:
        mcp.run(transport=args.transport, show_banner=False)
    finally:
        gate.kill_switch.stop()


if __name__ == "__main__":
    main()
